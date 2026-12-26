#!/usr/bin/env python3
"""Coletor incremental diario do Radar da Camara de Pilar do Sul (SP).

Roda uma vez por dia (GitHub Actions) e busca SO o que pode ter mudado
desde a ultima coleta: os arquivos do ano corrente e do mes anterior.
Anos anteriores sao tratados como congelados (a Camara raramente corrige
registros antigos; uma recoleta completa continua sendo manual).

Fontes (todas oficiais, do proprio site da Camara):
- CSV de relatorios: /downloadRelatorioDocumentos (completo ate 500
  registros; acima disso, fatiar por mes com dataInicial/dataFinal)
- Listas de sessoes: /listaSessoes/1/{ano} (ordinarias) e /2/{ano}
  (extraordinarias), paginadas
- Frequencia: /frequenciasSessoes/{ano}?page=N (tabelas por sessao)
- Paginas dos vereadores: /vereador/{id}?idLeg=20 (SO para conferir os
  contadores oficiais quando houve mudanca nas proposituras)

Ritmo: o servidor da Camara e instavel sob requisicoes em rajada
(respostas vazias, 403 breve). Pausa de 60 s entre requisicoes e ate 4
tentativas com backoff. Nada aqui escreve no site da Camara: so leitura.

Uso:
  python3 coletar.py --data-dir data --raw-dir /tmp/radar-raw --resumo resumo.json
  python3 coletar.py --data-dir data --raw-dir /tmp/radar-raw --somente propostas
  python3 coletar.py --data-dir data --raw-dir /tmp/radar-raw --ano 2027 --mes 1

Saida: atualiza data/dataset.json, data/sessoes.json, data/frequencia.json
e data/estado.json no --data-dir, e escreve o resumo JSON com o que mudou.
Codigos de saida: 0 = coleta OK (com ou sem mudanca); 1 = falha
(servidor, validacao ou mudanca estrutural que exige humano). Em caso
de falha, NADA e escrito nos JSONs de dados.
"""
import argparse
import csv
import json
import os
import re
import subprocess
import sys
import time
import unicodedata
from datetime import date, timedelta

BASE = "https://camarapilardosul.sp.gov.br"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

# codigo -> (nome do tipo no dataset, slug do arquivo)
# (os 15 tipos do Dados Abertos + Oficios, codigo 53, que so existe
# na busca e no CSV — nao na API)
TYPES = {
    1: ("Emenda", "emendas"),
    3: ("Requerimento", "requerimentos"),
    4: ("Moção", "mocoes"),
    5: ("Indicação", "indicacoes"),
    6: ("Redação Final", "redacao-final"),
    7: ("Recurso", "recursos"),
    8: ("Parecer", "pareceres"),
    10: ("Projeto de Lei", "projeto-de-lei"),
    11: ("Projeto de Lei Complementar", "projeto-de-lei-complementar"),
    12: ("Projeto de Resolução", "projeto-de-resolucao"),
    13: ("Projeto de Decreto Legislativo", "projeto-de-decreto-legislativo"),
    14: ("Proposta de Emenda à LOM", "proposta-de-emenda-a-lom"),
    15: ("Substitutivo", "substitutivo"),
    16: ("Veto", "veto"),
    17: ("Parecer do Tribunal de Contas", "parecer-do-tribunal-de-contas"),
    53: ("Ofício Enviado", "oficios"),
}
# nome do tipo no dataset -> codigo (para montar fonte_url)
CODIGO_TIPO = {
    'Emenda': 1, 'Requerimento': 3, 'Moção': 4, 'Indicação': 5,
    'Redação Final': 6, 'Recurso': 7, 'Parecer': 8, 'Projeto de Lei': 10,
    'Projeto de Lei Complementar': 11, 'Projeto de Resolução': 12,
    'Projeto de Decreto Legislativo': 13, 'Proposta de Emenda à LOM': 14,
    'Substitutivo': 15, 'Veto': 16, 'Parecer do Tribunal de Contas': 17,
    'Ofício Enviado': 53,
}
# id -> nome normalizado (sem acento, maiusculas), como em parse.py
VEREADORES_NORM = {
    8: "KARLA TATHIANE NISHI PADULA PAGIANOTTO",
    9: "LUIZ ANTONIO BRISOLA",
    12: "MARCOS FABIO MIGUEL DOS SANTOS",
    123: "MIGUEL GUEDES DE CARVALHO",
    133: "ANDERSON TOMIO MAEDA",
    134: "CLAUDIO DE GOIS VIEIRA JUNIOR",
    135: "DANILO ROGERIO APARECIDO DE JESUS",
    136: "ISABEL TAVARES DE CARVALHO RUGINE",
    138: "LAERCIO VIEIRA MAIA",
    139: "LURIAN GABRIEL RIBEIRO DA SILVA",
    798: "VALDECI RIBEIRO DOS SANTOS",
}
NOME2ID = {v: k for k, v in VEREADORES_NORM.items()}


def norm(s):
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s).strip().upper()


def log(msg):
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}", flush=True)


class Coletor:
    def __init__(self, data_dir, raw_dir, pause=60, tries=4, timeout=60):
        self.data_dir = data_dir
        self.raw_dir = raw_dir
        self.pause = pause
        self.tries = tries
        self.timeout = timeout
        self.falhas = []
        os.makedirs(raw_dir, exist_ok=True)
        os.makedirs(os.path.join(raw_dir, "csv"), exist_ok=True)

    # ---------------------------------------------------------------- fetch
    def fetch(self, url, dest):
        """Baixa url para dest com curl + retries. Retorna True se OK (200)."""
        for attempt in range(1, self.tries + 1):
            cmd = ["curl", "-sS", "-L", "--http1.1", "--max-time", str(self.timeout),
                   "-A", UA,
                   "-H", "Accept: text/html,application/xhtml+xml,application/xml;q=0.9,text/csv,*/*;q=0.8",
                   "-H", "Accept-Language: pt-BR,pt;q=0.9",
                   "-H", f"Referer: {BASE}/",
                   "-o", dest, "-w", "%{http_code} %{size_download}", url]
            r = subprocess.run(cmd, capture_output=True, text=True)
            out = (r.stdout or "").strip()
            if r.returncode == 0 and out.startswith("200"):
                log(f"OK 200 {out.split()[-1]} bytes <- {url}")
                return True
            log(f"TENTATIVA {attempt}/{self.tries} falhou (rc={r.returncode} "
                f"{(r.stderr or '').strip()[:150]} {out}) <- {url}")
            if os.path.exists(dest):
                os.remove(dest)
            if attempt < self.tries:
                wait = 45 * attempt
                log(f"  aguardando {wait}s antes de retentar...")
                time.sleep(wait)
        log(f"FALHOU apos {self.tries} tentativas <- {url}")
        self.falhas.append(url)
        return False

    def pausa(self):
        log(f"pausa de {self.pause}s...")
        time.sleep(self.pause)

    # ------------------------------------------------------------------ CSV
    @staticmethod
    def csv_over500(path):
        try:
            txt = open(path, encoding="utf-8", errors="ignore").read(500)
            return "ultrapassou 500 registros" in txt
        except Exception:
            return False

    @staticmethod
    def parse_csv_rows(path):
        rows = []
        with open(path, encoding="utf-8-sig", errors="ignore", newline="") as f:
            reader = csv.DictReader(f, delimiter=";")
            for r in reader:
                rows.append({(k or "").strip(): (v or "").strip()
                             for k, v in r.items()})
        return rows

    @staticmethod
    def split_autores(raw):
        raw = (raw or "").strip()
        if not raw:
            return []
        if raw.upper() == "EXECUTIVO":
            return ["Executivo"]
        parts = re.split(r",\s*|\s+e\s+", raw)
        return [p.strip() for p in parts if p.strip()]

    @staticmethod
    def parse_documento(doc):
        m = re.match(r"(.+?)\s+(\d+)-(\d{4})(?:\s*-\s*.*)?$", (doc or "").strip())
        if not m:
            return None, None, None
        return m.group(1).strip(), m.group(2), int(m.group(3))

    def csv_para_registros(self, path, code, fname):
        """Converte um CSV baixado em registros no formato do dataset."""
        recs = []
        for r in self.parse_csv_rows(path):
            doc = (r.get("Documento") or "").strip()
            if not doc or "ultrapassou 500" in doc:
                continue
            t, numero, a = self.parse_documento(doc)
            if not t:
                continue
            autores = self.split_autores(r.get("Autor", ""))
            _vistos, _unicos = set(), []
            for _a in autores:
                if norm(_a) not in _vistos:
                    _vistos.add(norm(_a))
                    _unicos.append(_a)
            autores = _unicos
            autor_ids = [NOME2ID[norm(a)] for a in autores if norm(a) in NOME2ID]
            recs.append({
                "tipo": t, "numero": numero, "ano": a,
                "data": (r.get("Data") or "").strip(),
                "autores": autores, "autor_ids": autor_ids,
                "autor_tipo": ("executivo" if autores == ["Executivo"]
                               else "vereador" if autor_ids else "outros"),
                "ementa": (r.get("Ementa") or "").strip(),
                "situacao": (r.get("Situação") or r.get("Situacao") or "").strip(),
                "fonte_url": (f"{BASE}/listaProposituras?tiposBusca%5B0%5D={code}"
                              f"&ano={a}&numero={numero}"),
                "fonte_arquivo": fname,
            })
        return recs

    def coletar_proposituras(self, ano, meses_alvo, estado):
        """Busca os CSVs do ano corrente (+ mes anterior, que pode cruzar o ano).
        Retorna (registros_novos, arquivos_baixados)."""
        novos = []
        csv_dir = os.path.join(self.raw_dir, "csv")
        # meses que podem ter mudado: o mes corrente e o anterior
        for code, (tnome, slug) in sorted(TYPES.items()):
            fname_anual = f"{code:02d}-{slug}-{ano}.csv"
            dest = os.path.join(csv_dir, fname_anual)
            url = (f"{BASE}/downloadRelatorioDocumentos?tiposBusca%5B0%5D={code}"
                   f"&ano={ano}&ativo=1&tipoRel=csv")
            if not self.fetch(url, dest):
                continue
            self.pausa()
            if not self.csv_over500(dest):
                novos += self.csv_para_registros(dest, code, fname_anual)
                continue
            # >500: fatiar por mes. Baixar os meses que faltam no estado
            # e, sempre, o mes corrente e o anterior.
            log(f"{tnome} {ano}: >500 registros -> fatiando por mes")
            os.remove(dest)
            feitos = set(estado.get("fatias_mensais", {}).get(f"{slug}-{ano}", []))
            for m in range(1, 13):
                if m not in meses_alvo and m in feitos:
                    continue
                first = date(ano, m, 1)
                last = (date(ano, 12, 31) if m == 12
                        else date(ano, m + 1, 1) - timedelta(days=1))
                mname = f"{code:02d}-{slug}-{ano}-{m:02d}.csv"
                mpath = os.path.join(csv_dir, mname)
                murl = (f"{BASE}/downloadRelatorioDocumentos?tiposBusca%5B0%5D={code}"
                        f"&ano={ano}&dataInicial={first.isoformat()}&dataFinal={last.isoformat()}"
                        f"&ativo=1&tipoRel=csv")
                if not self.fetch(murl, mpath):
                    continue
                self.pausa()
                if self.csv_over500(mpath):
                    log(f"AVISO: {tnome} {ano}-{m:02d} ainda >500 no mes! "
                        f"Sera preciso fatiar por quinzena (intervencao humana).")
                    self.falhas.append(murl + " (>500 no mes)")
                    continue
                novos += self.csv_para_registros(mpath, code, mname)
                feitos.add(m)
            estado.setdefault("fatias_mensais", {})[f"{slug}-{ano}"] = sorted(feitos)
        return novos

    # ------------------------------------------------------- sessoes/frequencia
    @staticmethod
    def parse_sessoes_html(html, ano):
        out = []
        for mm in re.finditer(
                r'href="https?://camarapilardosul\.sp\.gov\.br/sessao/(\d+)">\s*'
                r'(\d+)ª Sessão (Ordinária|Extraordinária).*?'
                r'(\d{2}/\d{2}/\d{4})\s+(\d{2}:\d{2})',
                html, re.S):
            sid, numero, t, data, hora = mm.groups()
            out.append({"id": int(sid), "numero": numero, "tipo": t,
                        "data": data, "hora": hora, "ano": ano,
                        "url": f"{BASE}/sessao/{sid}"})
        return out

    @staticmethod
    def parse_frequencia_html(html, ano):
        out = []
        for tm in re.finditer(
                r'(\d+)ª Sessão (Ordinária|Extraordinária)\s*-\s*(\d{2}/\d{2}/\d{4})'
                r'(.*?)</table>', html, re.S):
            numero, tipo, data, body = tm.groups()
            regs, vistos = [], set()
            for row in re.findall(r'<tr[^>]*>(.*?)</tr>', body, re.S):
                cells = [re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', c)).strip()
                         for c in re.findall(r'<t[dh][^>]*>(.*?)</t[dh]>', row, re.S)]
                if len(cells) >= 2 and cells[1] in ("Presente", "Ausente"):
                    if cells[0] in vistos:
                        continue
                    vistos.add(cells[0])
                    regs.append({"nome": cells[0], "situacao": cells[1]})
            if regs:
                out.append({"sessao_numero": numero, "sessao_tipo": tipo,
                            "data": data, "ano": ano, "registros": regs})
        return out

    def coletar_sessoes(self, ano):
        """Listas de sessoes do ano corrente (ordinarias + extraordinarias)."""
        achadas = []
        for tipo_lista, tname in ((1, "ordinarias"), (2, "extraordinarias")):
            page = 1
            while page <= 10:
                dest = os.path.join(
                    self.raw_dir, f"sessoes-{tname}-{ano}-p{page}.html")
                url = f"{BASE}/listaSessoes/{tipo_lista}/{ano}"
                if page > 1:
                    url += f"?page={page}"
                if not self.fetch(url, dest):
                    break
                self.pausa()
                html = open(dest, encoding="utf-8", errors="ignore").read()
                novas = self.parse_sessoes_html(html, ano)
                achadas += novas
                tem_prox = (f"listaSessoes/{tipo_lista}/{ano}?page={page + 1}" in html
                            or f"listaSessoes/{tipo_lista}/{ano}?temAtas=&amp;page={page + 1}" in html
                            or f"listaSessoes/{tipo_lista}/{ano}?temAtas=&page={page + 1}" in html)
                if not novas or not tem_prox:
                    break
                page += 1
        return achadas

    def coletar_frequencia(self, ano):
        """Tabelas de frequencia do ano corrente."""
        achadas = []
        page = 1
        while page <= 10:
            dest = os.path.join(self.raw_dir, f"frequencias-{ano}-p{page}.html")
            url = f"{BASE}/frequenciasSessoes/{ano}"
            if page > 1:
                url += f"?page={page}"
            if not self.fetch(url, dest):
                break
            self.pausa()
            html = open(dest, encoding="utf-8", errors="ignore").read()
            novas = self.parse_frequencia_html(html, ano)
            achadas += novas
            tem_prox = (f"frequenciasSessoes/{ano}?page={page + 1}" in html)
            if not novas or not tem_prox:
                break
            page += 1
        return achadas

    # ------------------------------------------------------------ vereadores
    @staticmethod
    def parse_contagens_vereador(html):
        labels = ["Emendas", "Indicações", "Moções", "Ofícios Enviados",
                  "Projetos", "Requerimentos", "Pareceres", "Recursos",
                  "Redação Final", "Substitutivo", "Veto"]
        text = re.sub(r'<script.*?</script>', ' ', html, flags=re.S)
        text = re.sub(r'<style.*?</style>', ' ', text, flags=re.S)
        text = re.sub(r'<[^>]+>', '\n', text)
        text = re.sub(r'\n\s*\n+', '\n', text)
        lines = [l.strip() for l in text.split('\n') if l.strip()]
        contagens = {}
        for i, l in enumerate(lines):
            for lab in labels:
                if l == lab and i + 1 < len(lines) and re.fullmatch(r'\d+', lines[i + 1]):
                    contagens[lab] = int(lines[i + 1])
        return contagens

    def conferir_contadores(self, dataset):
        """Baixa as 11 paginas de vereadores e confere as contagens do
        dataset contra os contadores oficiais. Retorna lista de divergencias
        alem da tolerancia de 1 item (a conhecida defasagem de horario)."""
        from collections import Counter, defaultdict
        por_autor_tipo = defaultdict(Counter)
        for p in dataset["proposituras"]:
            for i in p["autor_ids"]:
                por_autor_tipo[i][p["tipo"]] += 1
        ex = {"JOAO ANTONIO BRISOLA", "JOSE PEDRO DA CRUZ",
              "VAGNER BATISTA DE OLIVEIRA MACHADO"}
        for p in dataset["proposituras"]:
            for a in p["autores"]:
                if norm(a) in ex:
                    por_autor_tipo[a][p["tipo"]] += 1
        proj = ['Projeto de Lei', 'Projeto de Lei Complementar',
                'Projeto de Resolução', 'Projeto de Decreto Legislativo',
                'Proposta de Emenda à LOM', 'Redação Final', 'Substitutivo',
                'Veto', 'Parecer do Tribunal de Contas', 'Emenda']
        mapa = {'Emendas': 'Emenda', 'Indicações': 'Indicação',
                'Moções': 'Moção', 'Ofícios Enviados': 'Ofício Enviado',
                'Requerimentos': 'Requerimento'}
        diverg = []
        contagens_frescas = {}
        for vid in sorted(VEREADORES_NORM):
            dest = os.path.join(self.raw_dir, f"vereador-{vid}.html")
            if not self.fetch(f"{BASE}/vereador/{vid}?idLeg=20", dest):
                continue
            self.pausa()
            html = open(dest, encoding="utf-8", errors="ignore").read()
            site = self.parse_contagens_vereador(html)
            contagens_frescas[vid] = site
            c = por_autor_tipo[vid]
            for rot, tipo in mapa.items():
                if rot in site and abs(c[tipo] - site[rot]) > 1:
                    diverg.append((vid, tipo, c[tipo], site[rot]))
            if "Projetos" in site:
                tot = sum(c[t] for t in proj)
                if abs(tot - site["Projetos"]) > 1:
                    diverg.append((vid, "Projetos", tot, site["Projetos"]))
        return diverg, contagens_frescas


def mes_anterior(ano, mes):
    if mes == 1:
        return ano - 1, 12
    return ano, mes - 1


def main():
    ap = argparse.ArgumentParser(description="Coletor incremental do Radar")
    ap.add_argument("--data-dir", default="data")
    ap.add_argument("--raw-dir", default="/tmp/radar-raw")
    ap.add_argument("--resumo", default="resumo-coleta.json")
    ap.add_argument("--ano", type=int, default=None)
    ap.add_argument("--mes", type=int, default=None)
    ap.add_argument("--pausa", type=int, default=60)
    ap.add_argument("--tentativas", type=int, default=4)
    ap.add_argument("--somente", choices=["propostas", "sessoes", "frequencia"],
                    default=None)
    ap.add_argument("--sem-conferencia", action="store_true",
                    help="pula a conferencia dos contadores dos vereadores")
    args = ap.parse_args()

    # "hoje" em America/Sao_Paulo (UTC-3 o ano todo; sem horario de verao)
    from datetime import datetime, timezone
    agora_sp = datetime.now(timezone.utc) - timedelta(hours=3)
    ano = args.ano or agora_sp.year
    mes = args.mes or agora_sp.month
    ano_ant, mes_ant = mes_anterior(ano, mes)
    meses_alvo = {mes} | ({mes_ant} if ano_ant == ano else set())
    meses_alvo_ant = {mes_ant} if ano_ant != ano else set()
    log(f"Coleta incremental: ano corrente {ano}, mes {mes} "
        f"(+ mes anterior {ano_ant}-{mes_ant:02d})")

    data_dir = args.data_dir
    with open(os.path.join(data_dir, "dataset.json"), encoding="utf-8") as f:
        dataset = json.load(f)
    with open(os.path.join(data_dir, "sessoes.json"), encoding="utf-8") as f:
        sessoes = json.load(f)
    with open(os.path.join(data_dir, "frequencia.json"), encoding="utf-8") as f:
        freq = json.load(f)
    estado_path = os.path.join(data_dir, "estado.json")
    estado = json.load(open(estado_path, encoding="utf-8")) if os.path.exists(estado_path) else {}

    c = Coletor(data_dir, args.raw_dir, pause=args.pausa, tries=args.tentativas)
    # hora da coleta com fuso (-03:00 o ano todo, sem horário de verão):
    # é ela que alimenta o selo "Ao vivo" do site.
    hora_coleta = agora_sp.isoformat(timespec="minutes") + "-03:00"
    resumo = {"data_coleta": agora_sp.date().isoformat(),
              "hora_coleta": hora_coleta, "ano": ano, "mes": mes,
              "novos": 0, "alterados": 0, "novas_sessoes": 0,
              "novas_tabelas_frequencia": 0, "mudanca": False,
              "falhas": [], "novos_nomes": [], "divergencias_contadores": []}

    # ---------------------------------------------------------- proposituras
    if args.somente in (None, "propostas"):
        novos = c.coletar_proposituras(ano, meses_alvo, estado)
        if meses_alvo_ant:
            # mes anterior cruzou o ano: buscar a fatia dele tambem
            novos += c.coletar_proposituras(ano_ant, meses_alvo_ant, estado)
        # merge por (tipo, numero, ano, autores) — a mesma chave do parse.py
        # (tipo, numero, ano, autor bruto); o autor bruto nao sobrevive no
        # registro parseado, entao a lista de autores serializada cumpre
        # o mesmo papel: o mesmo numero de Parecer aparece 2x (Assessoria
        # + Comissao) e nao pode ser colapsado.
        def chave2(r):
            return (r["tipo"], r["numero"], r["ano"], "|".join(r["autores"]))
        base = {chave2(r): r for r in dataset["proposituras"]}
        n_novos = n_alt = 0
        for r in novos:
            k = chave2(r)
            if k not in base:
                base[k] = r
                n_novos += 1
            elif base[k] != r:
                base[k] = r  # a Camara corrigiu o registro: vale o novo
                n_alt += 1
        dataset["proposituras"] = sorted(
            base.values(), key=lambda r: (r["ano"], r["tipo"], r["numero"]))
        resumo["novos"] = n_novos
        resumo["alterados"] = n_alt
        log(f"Proposituras: {n_novos} novas, {n_alt} alteradas "
            f"(total no dataset: {len(dataset['proposituras'])})")

    # --------------------------------------------------------------- sessoes
    if args.somente in (None, "sessoes"):
        achadas = c.coletar_sessoes(ano)
        por_id = {s["id"]: s for s in sessoes}
        n = 0
        for s in achadas:
            if s["id"] not in por_id:
                por_id[s["id"]] = s
                n += 1
            elif por_id[s["id"]] != s:
                por_id[s["id"]] = s
        sessoes = sorted(por_id.values(),
                         key=lambda s: (s["ano"], s["tipo"], s["numero"]))
        resumo["novas_sessoes"] = n
        log(f"Sessoes: {n} novas (total: {len(sessoes)})")

    # ------------------------------------------------------------ frequencia
    if args.somente in (None, "frequencia"):
        achadas = c.coletar_frequencia(ano)
        chave_f = {(t["sessao_numero"], t["sessao_tipo"], t["data"]): t
                   for t in freq}
        n = 0
        for t in achadas:
            k = (t["sessao_numero"], t["sessao_tipo"], t["data"])
            if k not in chave_f:
                chave_f[k] = t
                n += 1
            elif chave_f[k] != t:
                chave_f[k] = t
        freq = sorted(chave_f.values(), key=lambda s: (s["ano"], s["data"]))
        resumo["novas_tabelas_frequencia"] = n
        log(f"Frequencia: {n} tabelas novas (total: {len(freq)})")

    # ------------------------------------------- nomes novos (troca de cadeira?)
    nomes_conhecidos = {norm(n) for n in VEREADORES_NORM.values()}
    nomes_conhecidos |= {"JOAO ANTONIO BRISOLA", "JOSE PEDRO DA CRUZ",
                         "VAGNER BATISTA DE OLIVEIRA MACHADO"}
    novos_nomes = set()
    for t in freq:
        for r in t["registros"]:
            if norm(r["nome"]) not in nomes_conhecidos:
                novos_nomes.add(r["nome"])
    resumo["novos_nomes"] = sorted(novos_nomes)
    if novos_nomes:
        log(f"ATENCAO: nomes novos nas tabelas de frequencia: {sorted(novos_nomes)}")
        log("Provavel troca de cadeira — exige intervencao humana "
            "(mandato, partido, votos, foto). Nada sera escrito.")
        resumo["falhas"].append("novos_nomes_na_frequencia")
        c.falhas.append("novos_nomes_na_frequencia")

    # --------------------------------- conferencia dos contadores (se mudou algo)
    # Só vale a pena conferir (11 páginas, ~12 min) se a rodada ainda não
    # falhou: com qualquer falha, nada será persistido mesmo.
    mudou = (resumo["novos"] or resumo["alterados"] or resumo["novas_sessoes"]
             or resumo["novas_tabelas_frequencia"])
    contagens_frescas = {}
    if mudou and not c.falhas and not args.sem_conferencia \
            and args.somente in (None, "propostas"):
        diverg, contagens_frescas = c.conferir_contadores(dataset)
        resumo["divergencias_contadores"] = [
            {"vereador_id": v, "tipo": t, "dataset": a, "site": b}
            for v, t, a, b in diverg]
        if diverg:
            log(f"ATENCAO: contadores divergentes alem da tolerancia: {diverg}")
            resumo["falhas"].append("divergencia_contadores")
            c.falhas.append("divergencia_contadores")

    resumo["falhas"] += c.falhas
    resumo["mudanca"] = bool(mudou)

    if c.falhas:
        log(f"FALHA: {c.falhas} — nada sera escrito nos dados.")
        with open(args.resumo, "w", encoding="utf-8") as f:
            json.dump(resumo, f, ensure_ascii=False, indent=2)
        sys.exit(1)

    # ------------------------------------------------------------- persistir
    with open(os.path.join(data_dir, "dataset.json"), "w", encoding="utf-8") as f:
        json.dump(dataset, f, ensure_ascii=False, indent=2)
    with open(os.path.join(data_dir, "sessoes.json"), "w", encoding="utf-8") as f:
        json.dump(sessoes, f, ensure_ascii=False, indent=2)
    with open(os.path.join(data_dir, "frequencia.json"), "w", encoding="utf-8") as f:
        json.dump(freq, f, ensure_ascii=False, indent=2)
    # contadores frescos em vereadores.json: é deles que o reconstrutor
    # tira a comparação do item do Laércio (e de qualquer outra
    # divergência de 1 item) na próxima rodada. Só persiste numa rodada
    # sem falhas, junto com o resto.
    if contagens_frescas:
        with open(os.path.join(data_dir, "vereadores.json"),
                  encoding="utf-8") as f:
            vj = json.load(f)
        for v in vj:
            if v["id"] in contagens_frescas:
                v["contagens_site"] = contagens_frescas[v["id"]]
        with open(os.path.join(data_dir, "vereadores.json"), "w",
                  encoding="utf-8") as f:
            json.dump(vj, f, ensure_ascii=False, indent=2)
        log(f"Contadores frescos salvos em vereadores.json "
            f"({len(contagens_frescas)} vereadores)")
    estado["ultima_coleta"] = resumo["data_coleta"]
    estado["ultima_coleta_iso"] = resumo["hora_coleta"]
    estado["ultima_coleta_ok"] = True
    estado["total_proposituras"] = len(dataset["proposituras"])
    estado["total_sessoes"] = len(sessoes)
    estado["sessoes_com_tabela"] = len(freq)
    with open(estado_path, "w", encoding="utf-8") as f:
        json.dump(estado, f, ensure_ascii=False, indent=2)
    with open(args.resumo, "w", encoding="utf-8") as f:
        json.dump(resumo, f, ensure_ascii=False, indent=2)
    log(f"OK. Mudanca: {'sim' if mudou else 'nao'}. Resumo em {args.resumo}")
    sys.exit(0)


if __name__ == "__main__":
    main()
