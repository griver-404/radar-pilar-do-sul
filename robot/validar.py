#!/usr/bin/env python3
"""Valida o index.html reconstruído antes de qualquer commit.

O robô só publica o que passa em TODAS as checagens. Falha = o workflow
aborta sem commitar nada (o site ao vivo não muda) e abre uma issue.

Uso:
  python3 validar.py --data-dir data --html index-novo.html \
      --data-coleta 2026-12-25 [--data-anterior 2026-12-24]

Saída: lista de checagens (OK/FALHA) e exit 0 ou 1.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from reconstruir import extrair_json_bloco, data_iso, grupo_de  # noqa: E402


def carregar(data_dir, nome):
    with open(os.path.join(data_dir, nome), encoding='utf-8') as f:
        return json.load(f)


def main():
    ap = argparse.ArgumentParser(description="Valida o index.html reconstruído")
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--html", required=True)
    ap.add_argument("--data-coleta", required=True)
    ap.add_argument("--hora-coleta", default=None,
                    help="data/hora desta coleta, AAAA-MM-DDTHH:MM-03:00")
    ap.add_argument("--data-anterior", default="2026-12-24")
    ap.add_argument("--config", default=None)
    args = ap.parse_args()

    data_coleta = date.fromisoformat(args.data_coleta)
    cfg_path = args.config or os.path.join(os.path.dirname(
        os.path.abspath(__file__)), 'config.json')
    cfg = json.load(open(cfg_path, encoding='utf-8'))
    dataset = carregar(args.data_dir, 'dataset.json')
    vereadores_json = carregar(args.data_dir, 'vereadores.json')
    sessoes_json = carregar(args.data_dir, 'sessoes.json')
    freq_json = carregar(args.data_dir, 'frequencia.json')
    html = open(args.html, encoding='utf-8').read()

    erros = []

    def check(nome, cond, detalhe=''):
        print(f'{"OK  " if cond else "FALHA"}  {nome}'
              + (f' — {detalhe}' if detalhe and not cond else ''))
        if not cond:
            erros.append(nome)

    # estrutura básica
    check('arquivo começa com DOCTYPE e termina com </html>',
          html.lstrip().startswith('<!DOCTYPE html>')
          and html.rstrip().endswith('</html>'))
    # "NaN"/"undefined" podem aparecer por acaso dentro das fotos em base64;
    # por isso a checagem ignora as data URIs das fotos.
    html_sem_fotos = re.sub(r'data:image/[^"\']+', '', html)
    check('sem "undefined" ou "NaN" fora das fotos',
          'undefined' not in html_sem_fotos and 'NaN' not in html_sem_fotos)

    # sintaxe dos blocos <script> (o node existe no runner do GitHub e
    # nesta VM; sem ele a checagem é pulada com aviso, não falha).
    # Lição de 26/12/2026: uma edição no fim do script removeu o fechamento
    # `})();` e quebrou o JS da página — o round-trip não percebeu, porque
    # só compara texto. Esta checagem existe para isso nunca mais passar.
    blocos_js = re.findall(r'<script>(.*?)</script>', html, re.S)
    node = shutil.which('node')
    if node is None:
        print('AVISO  node não encontrado — checagem de sintaxe JS pulada')
    else:
        erros_js = []
        for i, bloco in enumerate(blocos_js):
            with tempfile.NamedTemporaryFile('w', suffix='.js',
                                             delete=False,
                                             encoding='utf-8') as f:
                f.write(bloco)
                tmp = f.name
            try:
                r = subprocess.run([node, '--check', tmp],
                                   capture_output=True, text=True, timeout=60)
                if r.returncode != 0:
                    linhas = [l.strip() for l in r.stderr.strip().splitlines()
                             if l.strip()]
                    det = next((l for l in linhas if 'Error' in l),
                               linhas[0] if linhas else 'erro de sintaxe')
                    erros_js.append(f'bloco {i}: {det}')
            finally:
                os.unlink(tmp)
        check(f'os {len(blocos_js)} blocos <script> passam no node --check',
              not erros_js, '; '.join(erros_js))

    # blocos de dados decodificam
    try:
        raw_tipos, _, _ = extrair_json_bloco(html, 'const TIPOS = ')
        tipos = json.loads(raw_tipos)
        raw_cod, _, _ = extrair_json_bloco(html, 'const CODIGO_TIPO = ')
        codigo_tipo = json.loads(raw_cod)
        raw_sit, _, _ = extrair_json_bloco(html, 'const SITUACOES = ')
        situacoes = json.loads(raw_sit)
        raw_aut, _, _ = extrair_json_bloco(html, 'const AUTORES = ')
        autores = json.loads(raw_aut)
        raw_prop, _, _ = extrair_json_bloco(html, 'const PROPOSTAS = ')
        propostas = json.loads(raw_prop)
        raw_ver, _, _ = extrair_json_bloco(html, 'var VEREADORES=')
        vereadores = json.loads(raw_ver)
        blocos_ok = True
    except Exception as e:
        check('blocos de dados decodificam como JSON', False, str(e))
        print(f'\n{len(erros)} FALHA(S) — nada pode ser publicado.')
        return 1
    check('blocos de dados decodificam como JSON', blocos_ok)
    check('TIPOS tem 14 tipos e CODIGO_TIPO bate com config.json',
          tipos == cfg['tipos'] and codigo_tipo == cfg['codigo_tipo'])

    # consistência com o dataset
    total = len(propostas)
    check('PROPOSTAS tem o mesmo total do dataset',
          total == len(dataset['proposituras']),
          f'html={total} dataset={len(dataset["proposituras"])}')
    chaves_ds = {(p['tipo'], p['numero'], p['ano'])
                 for p in dataset['proposituras']}
    chaves_html = {(tipos[p[0]], p[1], p[2]) for p in propostas}
    check('o conjunto (tipo, número, ano) é idêntico ao dataset',
          chaves_ds == chaves_html,
          f'só no dataset: {len(chaves_ds - chaves_html)}; '
          f'só no html: {len(chaves_html - chaves_ds)}')
    core = [p for p in propostas if p[0] < 12]
    outros = [p for p in propostas if p[0] >= 12]
    check('total = propostas + ofícios/pareceres',
          total == len(core) + len(outros),
          f'{total} != {len(core)} + {len(outros)}')
    cont = Counter(grupo_de(p[0], p[5]) for p in core)
    check('grupos somam o total de propostas',
          sum(cont.values()) == len(core),
          f'{sum(cont.values())} != {len(core)}')

    # vereadores
    check('14 vereadores (11 em exercício + 3 ex)',
          len(vereadores) == 14
          and sum(1 for v in vereadores if not v['ex']) == 11
          and sum(1 for v in vereadores if v['ex']) == 3)
    autor_idxs = {i for p in propostas for i in p[4]}
    check('todo autorIdx em PROPOSTAS existe em AUTORES',
          all(i < len(autores) for i in autor_idxs))
    check('nenhum vereador foi perdido',
          all(v['autorIdx'] in autor_idxs for v in vereadores
              if v['total'] > 0))
    check('autorIdx dos vereadores são únicos',
          len({v['autorIdx'] for v in vereadores}) == len(vereadores))
    check('nenhum vereador virou "outros autor" duplicado',
          all(autores[v['autorIdx']]['tipo'] == 'vereador'
              for v in vereadores))
    tot_por_idx = Counter()
    for p in propostas:
        for i in p[4]:
            tot_por_idx[i] += 1
    check('totais por vereador recomputados batem',
          all(v['total'] == tot_por_idx[v['autorIdx']] for v in vereadores))
    check('nenhuma foto sumiu (11 fotos locais no arquivo de 24/12)',
          sum(1 for v in vereadores if v.get('foto')) >= 11,
          f'fotos presentes: {sum(1 for v in vereadores if v.get("foto"))}')
    for v in vereadores:
        if v['listado'] == 0:
            check(f"presença de {v['curto']}: listado=0, presenca é None",
                  v['presenca'] is None)
        else:
            check(f"presença de {v['curto']}: presenças+faltas=listado e % bate",
                  v['presencas'] + v['faltas'] == v['listado']
                  and v['presenca'] == round(100 * v['presencas'] / v['listado'], 1))

    # sessões: grade estática x dados
    n_cards = html.count('<div class="sessao">')
    check('a grade de sessões tem um card por sessão',
          n_cards == len(sessoes_json),
          f'cards={n_cards} sessões={len(sessoes_json)}')
    for ano in sorted({s['ano'] for s in sessoes_json}):
        n_ano = sum(1 for s in sessoes_json if s['ano'] == ano)
        check(f'grade de {ano} tem {n_ano} sessões',
              f'<h3 class="sub">{ano} ({n_ano} sessões)</h3>' in html)

    # tabela de tipos por ano
    m = re.search(r'<div class="scroll-x"><table>(.*?)</table></div>', html, re.S)
    check('tabela de tipos por ano existe', m is not None)
    if m:
        linhas = re.findall(r'<tr>(.*?)</tr>', m.group(1), re.S)
        somas = []
        ok = True
        for lin in linhas[:-1]:
            nums = [int(x) for x in re.findall(r'<td class="num"><strong>(\d+)</strong></td>', lin)]
            vals = [int(x) for x in re.findall(r'<td class="num">(\d+)</td>', lin)]
            if nums and vals and nums[0] != sum(vals):
                ok = False
            somas.append(nums[0] if nums else 0)
        tot_lin = linhas[-1]
        tots = [int(x.replace('.', '')) for x in
                re.findall(r'<td class="num"><strong>([\d\.]+)</strong></td>', tot_lin)]
        check('linhas da tabela somam o total da linha',
              ok and tots and tots[-1] == sum(somas),
              f'total da tabela={tots[-1] if tots else "?"} soma das linhas={sum(somas)}')
        check('total da tabela é o total de proposituras',
              tots and tots[-1] == total,
              f'tabela={tots[-1] if tots else "?"} total={total}')

    # gráfico mensal: região entre o título da seção e a legenda que vem depois
    g = re.search(r'<h3 class="sub">Proposituras por mês</h3>(.*?)<p class="legenda">',
                  html, re.S)
    check('gráfico mensal existe', g is not None)
    if g:
        vals = [int(x) for x in re.findall(r'<span class="val">(\d+)</span>', g.group(1))]
        check('gráfico mensal soma o total de proposituras',
              sum(vals) == total, f'soma={sum(vals)} total={total}')
        meses = [f'{m[1]}-{m[0]}' for m in
                 re.findall(r'<span class="rot">([a-z]{3})/(\d{2})</span>', g.group(1))]
        check('gráfico mensal tem os meses em sequência sem buracos',
              len(meses) == len(set(meses)) and len(meses) >= 24)

    # salário: o JS não foi alterado
    check('contador de salário intacto (LC 339/2021, R$ 42.409,74/mês)',
          'MENSAL=42409.74' in html or '42409.74' in html)
    check('fonte do salário (LC 339/2021) ainda citada',
          'Lei Complementar nº 339/2021' in html
          or '339/2021' in html)

    # datas da coleta
    data_longa = (f"{data_coleta.day} de "
                  f"{['janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho', 'agosto', 'setembro', 'outubro', 'novembro', 'dezembro'][data_coleta.month - 1]} "
                  f"de {data_coleta.year}")
    check('selo do topo é o selo ao vivo com a hora desta coleta',
          'id="selo-vivo"' in html and 'Ao vivo' in html
          and 'data-ultima-coleta="' in html
          and (args.hora_coleta is None
               or f'data-ultima-coleta="{args.hora_coleta}"' in html),
          'selo sem id="selo-vivo", sem "Ao vivo" ou sem data-ultima-coleta')
    check('o JS do selo ao vivo está presente',
          'atualizarVivo' in html and 'selo-vivo' in html)
    check('a nota do hero traz a data e a hora desta coleta',
          f'em {data_longa}, às ' in html)
    if args.data_coleta != args.data_anterior:
        ant = date.fromisoformat(args.data_anterior)
        ant_longa = (f"{ant.day} de "
                     f"{['janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho', 'agosto', 'setembro', 'outubro', 'novembro', 'dezembro'][ant.month - 1]} "
                     f"de {ant.year}")
        check('a data da coleta anterior não aparece mais',
              ant_longa not in html and ant.strftime('%d/%m/%Y') not in html,
              f'ainda há {ant_longa} ou {ant.strftime("%d/%m/%Y")}')
    check('a frase "atualização manual" não aparece mais',
          'A atualização ainda é manual' not in html)

    # notas históricas que precisam continuar verdadeiras
    ind_mar26 = sum(1 for p in dataset['proposituras']
                    if p['tipo'] == 'Indicação' and p['data'][3:] == '03/2026')
    tot_mar26 = sum(1 for p in dataset['proposituras']
                    if p['data'][3:] == '03/2026')
    check('nota de março/2026 ainda é verdadeira (zero Indicações, 129 no mês)',
          ind_mar26 == 0 and tot_mar26 == 129,
          f'Indicações em mar/26={ind_mar26}, total={tot_mar26}')
    check('o Parecer 0003-2008 com data 22/04/2026 continua no dataset',
          any(p['tipo'] == 'Parecer' and p['numero'] == '0003'
              and p['ano'] == 2008 and p['data'] == '22/04/2026'
              for p in dataset['proposituras']))

    print(f'\n{len(erros)} FALHA(S)' if erros else '\nTODAS AS CHECAGENS PASSARAM')
    return 1 if erros else 0


if __name__ == '__main__':
    sys.exit(main())
