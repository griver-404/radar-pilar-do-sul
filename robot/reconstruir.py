#!/usr/bin/env python3
"""Reconstrói o index.html do Radar da Câmara de Pilar do Sul a partir dos
dados coletados (data/dataset.json, vereadores.json, sessoes.json,
frequencia.json) e do próprio index.html atual, que serve de molde.

O que ele atualiza:
- os blocos de dados embutidos (TIPOS, CODIGO_TIPO, SITUACOES, AUTORES,
  PROPOSTAS, VEREADORES), no mesmo formato compacto do arquivo publicado;
- as tabelas estáticas (sessões por ano, proposituras por tipo e ano,
  gráfico mensal, Indicações por mês);
- os números da prosa (totais, contagens por grupo, sessões, presença) e
  as datas e a hora da coleta (selo "Ao vivo" no topo, com a hora da
  última conferência; o JS da página mostra "há X horas" e atualiza
  a cada minuto).

O que ele NÃO mexe: o contador de salário (JS client-side, Lei
Complementar 339/2021), o CSS, os classificadores (GRUPOS/TEMAS), os
textos históricos (ex.: a nota de março/2026 sem Indicações) e as fotos
— as fotos (data URIs) são reaproveitadas do arquivo atual, por vereador.

Correção aplicada na primeira rodada do robô (documentada): o arquivo
publicado traz 4 vereadores duplicados como "outros autores" (Cláudio,
Danilo, Laércio e Marcos aparecem com o nome em maiúsculas com acento,
que não casava com o nome sem acento de vereadores.json). O robô casa
os autores pelo nome normalizado (sem acento), então esses 4 passam a
apontar para o índice do vereador — AUTORES cai de 68 para 64 entradas
e os totais por vereador não mudam. O JS da página já canonicalizava
os autores (canon()), então o comportamento visível não muda; só some
a duplicidade e as fotos passam a aparecer também na lista por bairro.

Uso:
  python3 reconstruir.py --data-dir data --html index.html \
      --data-coleta 2026-12-25 --out index-novo.html
  python3 reconstruir.py --data-dir data --html index.html \
      --data-coleta 2026-12-25 --out index.html --substituir

Saída: 0 = reconstruído; 1 = erro (âncora não encontrada, contagem
inconsistente). Em caso de erro, NADA é escrito no --out.
"""
import argparse
import html as _html
import json
import os
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone

TIPOS_CORE = ['Indicação', 'Requerimento', 'Moção', 'Emenda', 'Projeto de Lei',
              'Projeto de Lei Complementar', 'Projeto de Resolução',
              'Projeto de Decreto Legislativo', 'Proposta de Emenda à LOM',
              'Redação Final', 'Parecer do Tribunal de Contas', 'Recurso']
TIPOS_OUTROS = ['Ofício Enviado', 'Parecer']
HOMENAGEM_RE = re.compile(
    r'titulo de cidada|medalha|denominacao|passa a denominar|dia municipal|'
    r'semana municipal|homenage|parabeniza|aplauso|pesar|luto oficial')
MESES_PT = ['jan', 'fev', 'mar', 'abr', 'mai', 'jun',
            'jul', 'ago', 'set', 'out', 'nov', 'dez']
MESES_LONGO = ['janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho',
               'julho', 'agosto', 'setembro', 'outubro', 'novembro', 'dezembro']


def norm(s):
    """Igual ao norm() do JS da página: sem acento, minúsculas."""
    s = unicodedata.normalize('NFD', s or '')
    s = ''.join(c for c in s if not unicodedata.combining(c))
    return s.lower()


def norm_up(s):
    return re.sub(r'\s+', ' ', norm(s)).strip().upper()


def titulo_nome(s):
    minusc = {'de', 'da', 'do', 'dos', 'das', 'e'}
    return ' '.join(p.lower() if p.lower() in minusc else p.capitalize()
                    for p in (s or '').split())


def data_iso(br):
    dd, mm, yy = br.split('/')
    return f'{yy}-{mm}-{dd}'


def d_ano(p):
    """Ano pela DATA do documento (o Parecer 0003-2008 conta em 2026)."""
    return int(p['data'].split('/')[2])


def fmt(n):
    return f'{n:,}'.replace(',', '.')


def fmt_brl(v):
    return ('R$ ' + f'{v:,.2f}'.replace(',', 'X').replace('.', ',')
            .replace('X', '.'))


def esc(s):
    return _html.escape(str(s), quote=True)


def carregar(data_dir, nome):
    with open(os.path.join(data_dir, nome), encoding='utf-8') as f:
        return json.load(f)


def extrair_json_bloco(html, prefixo):
    """Extrai o valor JSON que segue `prefixo` (ex.: 'const TIPOS = '),
    respeitando strings e profundidade de colchetes/chaves."""
    i = html.find(prefixo)
    if i < 0:
        raise ValueError(f'âncora não encontrada: {prefixo!r}')
    start = i + len(prefixo)
    depth, j, instr, esc = 0, start, False, False
    while j < len(html):
        c = html[j]
        if instr:
            if esc:
                esc = False
            elif c == '\\':
                esc = True
            elif c == '"':
                instr = False
        else:
            if c == '"':
                instr = True
            elif c in '[{':
                depth += 1
            elif c in ']}':
                depth -= 1
                if depth == 0:
                    break
        j += 1
    return html[start:j + 1], i, j + 1


def substituir_json_bloco(html, prefixo, novo_json):
    """Substitui o bloco JSON após `prefixo` por novo_json (string pronta).
    O bloco termina no ';' logo após o JSON."""
    _, i, fim_json = extrair_json_bloco(html, prefixo)
    if html[fim_json] != ';':
        raise ValueError(f'esperava ";" após o bloco {prefixo!r}')
    return html[:i + len(prefixo)] + novo_json + html[fim_json:]


def grupo_de(tipo_idx, ementa):
    """Port do grupoDe() do JS da página (TIPOS na ordem de config.json)."""
    if tipo_idx == 0:
        return 'pedidos'
    if tipo_idx == 1:
        return 'perguntas'
    if tipo_idx == 2:
        return 'homenagens'
    if tipo_idx in (7, 4, 5, 6, 8):
        return 'homenagens' if HOMENAGEM_RE.search(norm(ementa)) else 'lei'
    return 'outros'

# ------------------------------------------------------------------ dados
def construir_dados(dataset, vereadores_json, sessoes_json, freq_json,
                    cfg, data_coleta, fotos_atuais):
    props = dataset['proposituras']
    tipos = cfg['tipos']
    tipo_idx = {t: i for i, t in enumerate(tipos)}

    # SITUACOES: primeira aparição na ordem do dataset
    situacoes = []
    for p in props:
        if p['situacao'] not in situacoes:
            situacoes.append(p['situacao'])
    sit_idx = {s: i for i, s in enumerate(situacoes)}

    # nomes oficiais com acento: a tabela de frequência traz a grafia certa
    nome_oficial = {}
    for t in freq_json:
        for r in t['registros']:
            nome_oficial[norm_up(r['nome'])] = titulo_nome(r['nome'])

    # vereadores atuais: id -> {nome canônico, curto, ...}
    ver_atuais = []
    for v in cfg['vereadores_atuais']:
        base = next(x for x in vereadores_json if x['id'] == v['id'])
        nome = nome_oficial.get(norm_up(base['nome']),
                                titulo_nome(base['nome']))
        ver_atuais.append({**v, 'nome': nome, 'partido_full': base['partido'],
                           'votos': base['votos'], 'id': v['id']})
    ex_list = [{**e, 'id': None} for e in cfg['ex_vereadores']]
    ver_todos = sorted(ver_atuais, key=lambda x: norm_up(x['curto'])) + \
        sorted(ex_list, key=lambda x: norm_up(x['curto']))

    # AUTORES: 14 vereadores primeiro (autorIdx 0..13), depois os demais
    # autores em ordem de primeira aparição no dataset. O casamento é
    # pelo nome NORMALIZADO (sem acento) — correção do arquivo publicado.
    autores = []
    autor_idx = {}
    for v in ver_todos:
        key = ('id', v['id']) if v['id'] is not None else ('nome', v['nome'].upper())
        autor_idx[key] = len(autores)
        autores.append({'curto': v['curto'], 'nome': v['nome'],
                        'id': v['id'], 'tipo': 'vereador'})
    ver_por_norm = {}
    for v in ver_todos:
        ver_por_norm[norm_up(v['nome'])] = v
        if v['id'] is not None:
            base = next(x for x in vereadores_json if x['id'] == v['id'])
            ver_por_norm[norm_up(base['nome'])] = v
    for p in props:
        for a in p['autores']:
            v = ver_por_norm.get(norm_up(a))
            if v is not None:
                continue
            key = ('str', a)
            if key not in autor_idx:
                autor_idx[key] = len(autores)
                autores.append({'curto': a.title() if len(a) < 40 else a,
                                'nome': a, 'id': None, 'tipo': 'outros'})

    def idx_autor(a):
        v = ver_por_norm.get(norm_up(a))
        if v is not None:
            key = ('id', v['id']) if v['id'] is not None else ('nome', v['nome'].upper())
            return autor_idx[key]
        return autor_idx[('str', a)]

    compact = []
    for p in props:
        compact.append([tipo_idx[p['tipo']], p['numero'], p['ano'], p['data'],
                        [idx_autor(a) for a in p['autores']],
                        p['ementa'], sit_idx[p['situacao']]])
    compact.sort(key=lambda r: (data_iso(r[3]), r[1]), reverse=True)

    # frequência dentro do mandato
    def frequencia(nome, inicio, fim):
        alvo = norm_up(nome)
        tabelas = listado = presentes = faltas = 0
        for t in freq_json:
            dd, mm, yy = map(int, t['data'].split('/'))
            d = date(yy, mm, dd)
            if not (inicio <= d <= fim):
                continue
            tabelas += 1
            for r in t['registros']:
                if norm_up(r['nome']) == alvo:
                    listado += 1
                    if r['situacao'] == 'Presente':
                        presentes += 1
                    else:
                        faltas += 1
        return listado, presentes, faltas, tabelas

    # totais por vereador (contando coautoria, como a fonte conta)
    total_por_idx = Counter()
    for r in compact:
        for i in r[4]:
            total_por_idx[i] += 1

    vereadores_site = []
    for v in ver_todos:
        inicio = date.fromisoformat(v['inicio'])
        fim = date.fromisoformat(v.get('fim', data_coleta.isoformat()))
        listado, pres, falt, tab = frequencia(v['nome'], inicio, fim)
        pct = round(100 * pres / listado, 1) if listado else None
        partido = v.get('partido')
        if partido is None:
            partido = v['partido_full']
        m = re.search(r'\(([^)]+)\)', partido or '')
        sigla = m.group(1) if m else (partido or '')
        sigla = {'REPUBLICANOS': 'REPUBLICANOS', 'UNIÃO': 'UNIÃO',
                 'PODEMOS': 'PODEMOS'}.get(sigla, sigla)
        key = ('id', v['id']) if v['id'] is not None else ('nome', v['nome'].upper())
        vereadores_site.append({
            'curto': v['curto'], 'nome': v['nome'],
            'autorIdx': autor_idx[key], 'partido': sigla,
            'status': v['status'], 'ex': v['id'] is None,
            'foto': fotos_atuais.get(v['nome']),
            'votos': v['votos'],
            'presenca': pct, 'presencas': pres, 'faltas': falt,
            'listado': listado, 'tabelas': tab,
            'total': total_por_idx[autor_idx[key]],
        })

    return {
        'tipos': tipos, 'codigo_tipo': cfg['codigo_tipo'],
        'situacoes': situacoes, 'autores': autores,
        'propostas': compact, 'vereadores': vereadores_site,
        'props': props,
    }


# ------------------------------------------------------------------ HTML
def meses_serie(props):
    """[(YYYY-MM, total)] de 2025-01 até o último mês com dado."""
    mensal = Counter()
    for p in props:
        mensal[p['data'][3:]] += 1  # MM/AAAA
    if not mensal:
        return []
    ini = min(mensal)
    fim = max(mensal)
    m0 = int(ini[:2]) + 12 * int(ini[3:])
    m1 = int(fim[:2]) + 12 * int(fim[3:])
    serie = []
    for m in range(m0, m1 + 1):
        mm = (m - 1) % 12 + 1
        yy = (m - 1) // 12
        serie.append((f'{yy}-{mm:02d}', mensal.get(f'{mm:02d}/{yy}', 0)))
    return serie


def tabela_tipos(props, anos):
    """HTML da tabela 'Proposituras por tipo e ano' (coluna por ano)."""
    tipos = TIPOS_CORE + TIPOS_OUTROS + ['Substitutivo', 'Veto']
    por = Counter((p['tipo'], d_ano(p)) for p in props)
    linhas = []
    for t in tipos:
        vals = [por[(t, a)] for a in anos]
        linhas.append(
            f'<tr><td>{esc(t)}</td>'
            + ''.join(f'<td class="num">{v}</td>' for v in vals)
            + f'<td class="num"><strong>{sum(vals)}</strong></td></tr>')
    tots = [sum(por[(t, a)] for t in tipos) for a in anos]
    ths = ''.join(f'<th class="num">{a}</th>' for a in anos)
    tot = ''.join(f'<td class="num"><strong>{fmt(v)}</strong></td>' for v in tots)
    return ('<div class="scroll-x"><table><tr><th>Tipo</th>' + ths +
            '<th class="num">Total</th></tr>' + ''.join(linhas) +
            f'<tr><td><strong>Total</strong></td>{tot}'
            f'<td class="num"><strong>{fmt(sum(tots))}</strong></td></tr>'
            '</table></div>')


def grafico_mensal(serie):
    vmax = max((v for _, v in serie), default=0) or 1
    cols = []
    for ym, v in serie:
        yy, mm = ym.split('-')
        h = round(100 * v / vmax)
        cols.append(f'<div class="col"><span class="val">{v}</span>'
                    f'<div class="barra" style="height:{h}%"></div>'
                    f'<span class="rot">{MESES_PT[int(mm) - 1]}/{yy[2:]}</span></div>')
    return '<div class="grafico">' + ''.join(cols) + '</div>'


def tabela_indicacoes_ano(props, ano):
    vals = [0] * 12
    for p in props:
        if p['tipo'] == 'Indicação' and d_ano(p) == ano:
            vals[int(p['data'][3:5]) - 1] += 1
    meses = []
    for i, v in enumerate(vals):
        vv = f'<strong>{v}</strong>' if v == 0 else str(v)
        meses.append(f'<div class="mes"><span class="mes-rot">{MESES_PT[i]}</span>'
                     f'<span class="mes-val">{vv}</span></div>')
    return ''.join(meses)


def grades_sessoes(sessoes_json, freq_json):
    """Blocos <h3>ANO (N sessões)</h3> + grade, anos em ordem decrescente."""
    por_data = {}
    for t in freq_json:
        por_data.setdefault(t['data'], t['registros'])
    por_ano = defaultdict(list)
    for s in sessoes_json:
        por_ano[s['ano']].append(s)
    blocos = []
    for ano in sorted(por_ano, reverse=True):
        lista = sorted(por_ano[ano],
                       key=lambda z: (data_iso(z['data']), z['tipo']),
                       reverse=True)
        cards = []
        for s in lista:
            regs = por_data.get(s['data'])
            if regs is None:
                pres = 'Presença não publicada pela Câmara'
            else:
                pr = sum(1 for r in regs if r['situacao'] == 'Presente')
                au = sum(1 for r in regs if r['situacao'] != 'Presente')
                pres = (f'Presentes: <strong>{pr}</strong> · '
                        f'Ausentes: <strong>{au}</strong>')
            cards.append(
                f'<div class="sessao"><div class="sessao-topo"><strong>{esc(s["numero"])}ª {esc(s["tipo"])}</strong>'
                f'<span class="sessao-data">{esc(s["data"])} · {esc(s["hora"])}</span></div>'
                f'<div class="sessao-pres">{pres}</div>'
                f'<div class="sessao-link"><a href="{esc(s["url"])}" target="_blank" rel="noopener">Ver sessão ↗</a></div></div>')
        blocos.append(f'<h3 class="sub">{ano} ({len(lista)} sessões)</h3>\n'
                      f'<div class="sessoes-grid">{"".join(cards)}</div>')
    return '\n'.join(blocos)


def substituir_div(html, tag_abertura, novo, nome, esperado=1):
    """Substitui um <div ...>...</div> completo (com divs aninhadas) por
    `novo` (a div completa já pronta). Conta profundidade de <div>/</div>."""
    n = html.count(tag_abertura)
    if n != esperado:
        raise ValueError(f'div {nome!r}: encontrada {n}x, esperava {esperado}x')
    i = html.find(tag_abertura)
    depth, j = 0, i
    while j < len(html):
        if html.startswith('<div', j):
            depth += 1
            j = html.find('>', j) + 1
        elif html.startswith('</div>', j):
            depth -= 1
            j += len('</div>')
            if depth == 0:
                break
        else:
            j += 1
    if depth != 0:
        raise ValueError(f'div {nome!r}: fechamento não encontrado')
    return html[:i] + novo + html[j:]


def substituir_regiao(html, inicio_re, fim_re, novo, nome, esperado=1):
    """Substitui o trecho que começa em inicio_re e termina antes de fim_re.
    fim_re é preservado (lookahead). Se fim_re for '', inicio_re já cobre
    o trecho inteiro (ex.: <li>...</li>) e ele é substituído por completo.
    ATENÇÃO: não usar quando o trecho contiver o próprio fim aninhado
    (ex.: </div> dentro de uma div) — para divs, usar substituir_div()."""
    if fim_re:
        padrao = re.compile(inicio_re + r'.*?(?=' + fim_re + r')', re.S)
    else:
        padrao = re.compile(inicio_re, re.S)
    achados = padrao.findall(html)
    if len(achados) != esperado:
        raise ValueError(f'região {nome!r}: encontrada {len(achados)}x, '
                         f'esperava {esperado}x')
    return padrao.sub(lambda _: novo, html, count=esperado)


def trocar(html, antigo, novo, nome, esperado=1):
    n = html.count(antigo)
    if n != esperado:
        raise ValueError(f'texto {nome!r}: encontrado {n}x, esperava {esperado}x '
                         f'(trecho: {antigo[:70]!r})')
    return html.replace(antigo, novo)

# ------------------------------------------------------------------ principal
def main():
    ap = argparse.ArgumentParser(description="Reconstrói o index.html do Radar")
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--html", required=True, help="index.html atual (molde)")
    ap.add_argument("--data-coleta", required=True,
                    help="data desta coleta, AAAA-MM-DD")
    ap.add_argument("--hora-coleta", default=None,
                    help="data/hora desta coleta, AAAA-MM-DDTHH:MM-03:00 "
                         "(selo 'Ao vivo'; se omitido, usa meia-noite da "
                         "data da coleta)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--config", default=None)
    args = ap.parse_args()

    data_coleta = date.fromisoformat(args.data_coleta)
    fuso_sp = timezone(timedelta(hours=-3))
    if args.hora_coleta:
        hora_coleta = datetime.fromisoformat(args.hora_coleta)
        if hora_coleta.tzinfo is None:
            hora_coleta = hora_coleta.replace(tzinfo=fuso_sp)
    else:
        hora_coleta = datetime(data_coleta.year, data_coleta.month,
                               data_coleta.day, tzinfo=fuso_sp)
    hora_iso = hora_coleta.isoformat(timespec="minutes")
    hora_curta = f"{hora_coleta.hour:02d}:{hora_coleta.minute:02d}"
    # texto do selo sem JS (determinístico): a hora absoluta da conferência;
    # o JS da página converte para "há X horas" ao carregar.
    if hora_coleta.date() == data_coleta:
        vivo_server = f"conferido hoje às {hora_curta}"
    elif hora_coleta.date() == data_coleta - timedelta(days=1):
        vivo_server = f"conferido ontem às {hora_curta}"
    else:
        vivo_server = (f"conferido em {hora_coleta.day} de "
                       f"{MESES_LONGO[hora_coleta.month - 1]} às {hora_curta}")
    cfg_path = args.config or os.path.join(os.path.dirname(
        os.path.abspath(__file__)), 'config.json')
    cfg = json.load(open(cfg_path, encoding='utf-8'))
    dataset = carregar(args.data_dir, 'dataset.json')
    vereadores_json = carregar(args.data_dir, 'vereadores.json')
    sessoes_json = carregar(args.data_dir, 'sessoes.json')
    freq_json = carregar(args.data_dir, 'frequencia.json')
    html = open(args.html, encoding='utf-8').read()

    # fotos atuais, por nome de vereador (reaproveitadas)
    fotos_atuais = {}
    try:
        raw_ver, _, _ = extrair_json_bloco(html, 'var VEREADORES=')
        for v in json.loads(raw_ver):
            if v.get('foto'):
                fotos_atuais[v['nome']] = v['foto']
    except ValueError:
        fotos_atuais = {}

    dados = construir_dados(dataset, vereadores_json, sessoes_json, freq_json,
                            cfg, data_coleta, fotos_atuais)
    props = dados['props']
    total = len(props)
    tipo_idx = {t: i for i, t in enumerate(dados['tipos'])}
    core = [p for p in dados['propostas'] if p[0] < 12]
    outros_n = total - len(core)
    cont = Counter(grupo_de(p[0], p[5]) for p in core)
    anos = sorted({d_ano(p) for p in props})
    if len(anos) == 1:
        faixa_curta, faixa_em, faixa_de = (f"{anos[0]}", f"em {anos[0]}",
                                           f"de {anos[0]}")
    elif len(anos) == 2:
        faixa_curta = f"{anos[0]}–{anos[1]}"
        faixa_em = f"em {anos[0]} e {anos[1]}"
        faixa_de = f"de {anos[0]} e {anos[1]}"
    else:
        faixa_curta = f"{anos[0]}–{anos[-1]}"
        faixa_em = f"em {anos[0]} a {anos[-1]}"
        faixa_de = f"de {anos[0]} a {anos[-1]}"
    data_longa = (f"{data_coleta.day} de "
                  f"{MESES_LONGO[data_coleta.month - 1]} de {data_coleta.year}")
    data_curta = data_coleta.strftime('%d/%m/%Y')
    n_atuais = sum(1 for v in dados['vereadores'] if not v['ex'])
    n_ex = sum(1 for v in dados['vereadores'] if v['ex'])

    # ---------------------------------------------------------- blocos de dados
    html = substituir_json_bloco(
        html, 'const TIPOS = ',
        json.dumps(dados['tipos'], ensure_ascii=False, separators=(',', ':')))
    html = substituir_json_bloco(
        html, 'const CODIGO_TIPO = ',
        json.dumps(dados['codigo_tipo'], separators=(',', ':')))
    html = substituir_json_bloco(
        html, 'const SITUACOES = ',
        json.dumps(dados['situacoes'], ensure_ascii=False, separators=(',', ':')))
    html = substituir_json_bloco(
        html, 'const AUTORES = ',
        json.dumps(dados['autores'], ensure_ascii=False, separators=(',', ':')))
    html = substituir_json_bloco(
        html, 'const PROPOSTAS = ',
        json.dumps(dados['propostas'], ensure_ascii=False, separators=(',', ':')))
    html = substituir_json_bloco(
        html, 'var VEREADORES=',
        json.dumps(dados['vereadores'], ensure_ascii=False))

    # ---------------------------------------------------------- regiões HTML
    # sessões: grades por ano
    grades = grades_sessoes(sessoes_json, freq_json)
    html = substituir_regiao(
        html,
        r'<h3 class="sub">\d{4} \(\d+ sess(?:ão|ões)\)</h3>',
        r'\n</section>',
        grades + '\n', 'grades de sessões')
    # tabela de tipos por ano
    html = substituir_regiao(
        html,
        r'<div class="scroll-x"><table><tr><th>Tipo</th>',
        r'</table></div>',
        tabela_tipos(props, anos)[:-len('</table></div>')],
        'tabela de tipos')
    # gráfico mensal (div com colunas aninhadas: precisa de troca balanceada)
    serie = meses_serie(props)
    html = substituir_div(html, '<div class="grafico">', grafico_mensal(serie),
                          'gráfico mensal')
    # tabela de Indicações do ano da nota (2026) — também com divs aninhadas
    ano_ind = 2026
    html = substituir_div(html, '<div class="meses">',
                          '<div class="meses">' +
                          tabela_indicacoes_ano(props, ano_ind) + '</div>',
                          'tabela de Indicações')

    # ---------------------------------------------------------- prosa (números)
    def re_trocar(padrao, novo, nome, flags=0):
        nonlocal html
        rx = re.compile(padrao, flags)
        n = len(rx.findall(html))
        if n != 1:
            raise ValueError(f'texto {nome!r}: encontrado {n}x, esperava 1x '
                             f'(padrão: {padrao[:70]!r})')
        html = rx.sub(lambda _: novo, html, count=1)

    # selo do topo (ao vivo) + nota do hero
    re_trocar(r'data-ultima-coleta="[^"]*"',
              f'data-ultima-coleta="{hora_iso}"', 'selo (data)')
    re_trocar(r'<span id="selo-vivo">[^<]*</span>',
              f'<span id="selo-vivo">Ao vivo · {vivo_server}</span>',
              'selo (texto)')
    re_trocar(r'Proposituras: coleta (manual|automática) no site da Câmara, em [^.]*\.\s*(?:A atualização ainda é manual — não há robô conferindo todo dia\.|A atualização é automática: um robô recoleta os dados oficiais da Câmara todo dia de manhã e atualiza esta página\.|A atualização é automática: um robô recoleta os dados oficiais da Câmara três vezes por dia e atualiza esta página\.|A atualização é automática: um robô recoleta os dados oficiais da Câmara duas vezes por dia e atualiza esta página\.|A atualização é automática: um robô recoleta os dados oficiais da Câmara uma vez por dia e atualiza esta página\.)',
              f'Proposituras: coleta automática no site da Câmara, em {data_longa}, às {hora_curta}.\n{cfg["texto_robo"]}',
              'nota do hero', re.S)
    # subtítulo
    re_trocar(r'O que cada vereador propôs em [^.]*, contado com dados oficiais\.',
              f'O que cada vereador propôs {faixa_em}, contado com dados oficiais.',
              'subtítulo')
    # tiles (valores iniciais; o JS recalcula ao carregar)
    re_trocar(r'id="tile-total">[^<]*<',
              f'id="tile-total">{fmt(total)}<', 'tile total')
    re_trocar(r'id="tile-pedidos">[^<]*<',
              f'id="tile-pedidos">{fmt(cont["pedidos"])}<', 'tile pedidos')
    re_trocar(r'id="tile-homenagens">[^<]*<',
              f'id="tile-homenagens">{fmt(cont["homenagens"])}<', 'tile homenagens')
    re_trocar(r'id="tile-lei">[^<]*<',
              f'id="tile-lei">{fmt(cont["lei"])}<', 'tile lei')
    # bairro: conta das propostas
    re_trocar(r'A conta é das [\d\.]+ propostas \(sem ofícios e pareceres\)\.',
              f'A conta é das {fmt(len(core))} propostas (sem ofícios e pareceres).',
              'nota do bairro')
    # homenagem: totais
    re_trocar(r'São [\d\.]+ propostas em [^.]*\. Toque em um grupo para ler cada uma\.',
              f'São {fmt(len(core))} propostas {faixa_em}. Toque em um grupo para ler cada uma.',
              'intro homenagem')
    re_trocar(r'Ofícios e pareceres \([\d\.]+\) ficam fora desta conta',
              f'Ofícios e pareceres ({fmt(outros_n)}) ficam fora desta conta',
              'intro homenagem (outros)')
    # vereadores: contagens
    re_trocar(r'Os \d+ vereadores', f'Os {len(dados["vereadores"])} vereadores',
              'título vereadores')
    re_trocar(r'\d+ em exercício e \d+ que atuaram nesta legislatura até 29/09/2026, substituídos\s*em 06/10/2026',
              f'{n_atuais} em exercício e {n_ex} que atuaram nesta legislatura até 29/09/2026, substituídos em 06/10/2026',
              'intro vereadores')
    # busca completa: totais e abas
    re_trocar(r'As [\d\.]+ proposituras de [^,]*, com autor, data, ementa e situação\.',
              f'As {fmt(total)} proposituras {faixa_de}, com autor, data, ementa e situação.',
              'intro proposituras')
    re_trocar(r'id="aba-core" onclick="trocarAba\(\'core\'\)">Propostas \([\d\.]+\)',
              f'id="aba-core" onclick="trocarAba(\'core\')">Propostas ({fmt(len(core))})',
              'aba propostas')
    re_trocar(r'id="aba-outros" onclick="trocarAba\(\'outros\'\)">Ofícios e pareceres \([\d\.]+\)',
              f'id="aba-outros" onclick="trocarAba(\'outros\')">Ofícios e pareceres ({fmt(outros_n)})',
              'aba ofícios')
    # sessões: totais
    n_ord = sum(1 for s in sessoes_json if s['tipo'] == 'Ordinária')
    n_ext = sum(1 for s in sessoes_json if s['tipo'] == 'Extraordinária')
    re_trocar(r'Foram <strong>[\d\.]+ sessões</strong> em [^:]*: \d+ ordinárias e \d+\s*extraordinárias\.',
              f'Foram <strong>{fmt(len(sessoes_json))} sessões</strong> {faixa_em}: {n_ord} ordinárias e {n_ext} extraordinárias.',
              'intro sessões')
    # tabelas com menos de 11 nomes (calculado antes do item da transparência)
    n_menos11 = sum(1 for t in freq_json if len(t['registros']) < 11)
    # sessões sem tabela: aviso + item da transparência
    sem_tab = []
    freq_datas = {t['data'] for t in freq_json}
    for s in sessoes_json:
        if s['data'] not in freq_datas:
            sem_tab.append(s)
    com_tab = len(sessoes_json) - len(sem_tab)
    if not sem_tab:
        aviso = (f'<div class="aviso"><strong>Todas as {fmt(len(sessoes_json))} sessões têm '
                 f'tabela de presença publicada pela Câmara.</strong></div>')
        item_transp = (f'<li><strong>Nenhuma sessão sem tabela de presença</strong>; '
                       f'<strong>{n_menos11} tabelas</strong> que listam menos de 11 nomes.</li>')
    else:
        desc_aviso = '; '.join(f'{s["numero"]}ª Sessão {s["tipo"]} de {s["data"]}'
                               for s in sem_tab)
        desc_transp = '; '.join(f'{s["numero"]}ª {s["tipo"]}, {s["data"]}'
                                for s in sem_tab)
        plural = 'sessões' if len(sem_tab) > 1 else 'sessão'
        artigo = 'as seguintes' if len(sem_tab) > 1 else 'a'
        verbo = 'não têm' if len(sem_tab) > 1 else 'não tem'
        aviso = (f'<div class="aviso"><strong>Falta a tabela de presença de {len(sem_tab)} {plural}:</strong> '
                 f'{artigo} {desc_aviso} {verbo} tabela publicada no site da Câmara.\n'
                 f'Por isso a presença é mostrada em {com_tab} das {fmt(len(sessoes_json))} sessões.</div>')
        item_transp = (f'<li><strong>{len(sem_tab)} {plural} sem tabela de presença</strong> '
                       f'({desc_transp}) e <strong>{n_menos11} tabelas</strong> que listam menos de 11 nomes.</li>')
    # o aviso fica dentro da seção de sessões
    html = substituir_regiao(
        html, r'<div class="aviso"><strong>(Falta a tabela de presença|Todas as \d+ sessões têm)',
        r'</div>', aviso[:-len('</div>')], 'aviso de sessões sem tabela')
    re_trocar(r'Em \d+ tabelas de presença a fonte lista menos de 11 nomes',
              f'Em {n_menos11} tabelas de presença a fonte lista menos de 11 nomes',
              'tabelas com menos de 11 (sessões)')
    re_trocar(r'<li><strong>\d+ sess(?:ão|ões) sem tabela de presença</strong> \([^<]*\) e <strong>\d+ tabelas</strong> que listam menos de 11 nomes\.</li>|<li><strong>Nenhuma sessão sem tabela de presença</strong>; <strong>\d+ tabelas</strong> que listam menos de 11 nomes\.</li>',
              item_transp,
              'item transparência (tabelas)')
    # mês com mais proposituras
    ym_max, v_max = max(serie, key=lambda kv: kv[1])
    yy, mm = ym_max.split('-')
    re_trocar(r'O mês com mais\s*proposituras foi [^.]*\.',
              f'O mês com mais proposituras foi {MESES_LONGO[int(mm) - 1]} de {yy}, com {v_max}.',
              'mês com mais proposituras', re.S)
    # presença: frase do "como os números são contados". Os números são
    # os das TABELAS dentro de cada mandato (o publicado conta 13 para
    # quem entrou em 06/10/2026 — são 13 tabelas; a 14ª sessão do
    # período, a 0006ª Extraordinária de 28/12/2026, ainda não tem
    # tabela). "De N sessões" conta TODAS as sessões do dataset no
    # mandato, sem cortar na data da coleta: a Câmara publica sessões
    # futuras com antecedência.
    def n_tabelas(inicio=None, fim=None):
        n = 0
        for t in freq_json:
            d = date.fromisoformat(data_iso(t['data']))
            if inicio and d < inicio:
                continue
            if fim and d > fim:
                continue
            n += 1
        return n

    tab_total = n_tabelas(inicio=date(2025, 1, 16))
    ses_total = sum(1 for s in sessoes_json
                    if date.fromisoformat(data_iso(s['data'])) >= date(2025, 1, 16))
    re_trocar(r'Quem entrou em 06/10/2026 tem \d+ sessões no mandato; quem saiu em 29/09/2026 tem \d+; os demais têm \d+ tabelas \(de \d+ sessões — \d+ sem tabela publicada\)\.',
              f'Quem entrou em 06/10/2026 tem {n_tabelas(inicio=date(2026, 10, 6))} sessões no mandato; '
              f'quem saiu em 29/09/2026 tem {n_tabelas(fim=date(2026, 9, 29))}; '
              f'os demais têm {tab_total} tabelas (de {ses_total} sessões — {ses_total - tab_total} sem tabela publicada).',
              'frase da presença')
    # item do Laércio (divergência conhecida de 1 ofício)
    laercio = next(v for v in vereadores_json if v['id'] == 138)
    of_dataset = sum(1 for p in props
                     if p['tipo'] == 'Ofício Enviado' and 138 in p['autor_ids'])
    of_site = laercio['contagens_site'].get('Ofícios Enviados')
    if of_site is not None and of_dataset != of_site:
        dif = abs(of_dataset - of_site)
        item_laercio = (f'<li><strong>Ofícios do vereador Laércio Maia:</strong> os dados trazem {of_dataset} e '
                        f'a página dele mostra {of_site} — diferença de {dif} '
                        f'{"item" if dif == 1 else "itens"}, '
                        f'provavelmente pela hora da coleta. Será rechecada na próxima atualização.</li>')
    elif of_site is not None:
        item_laercio = (f'<li><strong>Ofícios do vereador Laércio Maia:</strong> os dados e a página dele '
                        f'agora concordam ({of_dataset} ofícios).</li>')
    else:
        item_laercio = ''
    html = substituir_regiao(
        html, r'<li><strong>Ofícios do vereador Laércio Maia:</strong>.*?</li>',
        r'', item_laercio, 'item Laércio')
    # coleta + atualização (transparência) e rodapé
    if len(anos) == 1:
        anos_txt = str(anos[0])
    elif len(anos) == 2:
        anos_txt = f'{anos[0]} e {anos[1]}'
    else:
        anos_txt = ', '.join(str(a) for a in anos[:-1]) + f' e {anos[-1]}'
    html = substituir_regiao(
        html, r'<li><strong>Coleta:</strong>.*?</li>', r'',
        f'<li><strong>Coleta:</strong> {data_curta} às {hora_curta}, automática (robô diário), a partir da exportação de dados da Câmara '
        f'(CSV por tipo e ano), das páginas dos vereadores e das tabelas de frequência das sessões. '
        f'Legislatura 2025–2028; os dados cobrem {anos_txt}.</li>',
        'item coleta')
    html = substituir_regiao(
        html, r'<li><strong>Atualização:</strong>.*?</li>', r'',
        f'<li><strong>Atualização:</strong> {cfg["texto_robo_coleta"]}</li>',
        'item atualização')
    re_trocar(r'Dados coletados em [^·]*· Legislatura',
              f'Dados coletados em {data_curta} · Legislatura', 'rodapé')

    with open(args.out, 'w', encoding='utf-8') as f:
        f.write(html)
    resumo = {
        'data_coleta': args.data_coleta,
        'hora_coleta': hora_iso,
        'total_proposituras': total,
        'core': len(core), 'outros': outros_n,
        'grupos': {g: cont[g] for g in ['pedidos', 'perguntas', 'homenagens', 'lei', 'outros']},
        'anos': anos, 'total_sessoes': len(sessoes_json),
        'ordinarias': n_ord, 'extraordinarias': n_ext,
        'sessoes_sem_tabela': len(sem_tab),
        'tabelas_menos_11': n_menos11,
        'vereadores': len(dados['vereadores']),
        'autores': len(dados['autores']),
        'situacoes': len(dados['situacoes']),
        'bytes': len(html),
    }
    print(json.dumps(resumo, ensure_ascii=False, indent=2))
    sys.exit(0)


if __name__ == '__main__':
    main()
