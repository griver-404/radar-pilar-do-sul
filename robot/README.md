# Robô de atualização diária — Radar da Câmara de Pilar do Sul

Todo dia de manhã, este robô recoleta os dados oficiais da Câmara
Municipal de Pilar do Sul, reconstrói o `index.html` do site e, **só se
tudo validar**, publica a atualização no GitHub Pages. Em qualquer
falha, **nada é commitado**: o site ao vivo fica intacto e uma issue é
aberta no repositório avisando.

## Arquivos

| Arquivo | O que faz |
| --- | --- |
| `.github/workflows/atualizar.yml` | Workflow do GitHub Actions (agenda, passos, publicação, issue de falha) |
| `robot/coletar.py` | Coleta incremental da Câmara (CSV por tipo/ano, sessões, frequência, contadores) |
| `robot/reconstruir.py` | Reconstrói o `index.html` a partir dos dados + do arquivo atual como molde |
| `robot/validar.py` | Valida o `index.html` novo antes de qualquer commit |
| `robot/config.json` | Mandatos, partidos/votos dos ex-vereadores, ordem dos tipos |
| `robot/data/dataset.json` | As proposituras coletadas (3.841 em 23–24/12/2026) |
| `robot/data/vereadores.json` | Os 14 vereadores + contadores do site (`contagens_site`) |
| `robot/data/sessoes.json` | As 101 sessões (2025–2026) |
| `robot/data/frequencia.json` | As 100 tabelas de presença |
| `robot/data/estado.json` | Estado da coleta: fatias mensais já buscadas, último total |

`robot/data/raw/` (o que foi baixado em cada rodada) **não** vai para o
repositório — só os JSONs consolidados.

## Horário

**14:17 e 19:17 todo dia** (America/Sao_Paulo), via cron `17 17,22 * * *`
no workflow. O fuso de Brasília não tem horário de verão desde 2019,
então o horário em UTC é fixo. Também dá para rodar à mão na aba
Actions → "Atualizar o Radar" → "Run workflow".

A rodada da manhã (09:17) foi retirada em 27/12/2026: nunca começou
em 3 tentativas (25, 26 e 27/12) — o GitHub descarta rodadas agendadas
sob carga, e o minuto 17 não resolveu a manhã.

Uma rodada completa leva cerca de 1 hora: a coleta pausa 90 s
entre requisições (o servidor da Câmara é instável e devolve respostas
vazias com frequência; o coletor tenta até 8 vezes).

## Como funciona

1. **Coleta** (`coletar.py`): baixa só o que pode ter mudado —
   os CSVs anuais do ano corrente para os 16 tipos (15 da API de dados
   abertos + Ofícios, código 53), com fatias mensais quando o ano passa
   de 500 registros; as listas de sessões do ano corrente; as tabelas
   de frequência do ano corrente; e as 11 páginas de vereadores, só
   para conferir os contadores oficiais. Anos encerrados não são
   rebaixados.
2. **Merge**: registros novos entram; registros que a Câmara corrigiu
   são substituídos (vale o dado novo); nada antigo é apagado pelo robô.
   Se aparecer um nome novo nas tabelas de frequência (provável troca
   de cadeira), a coleta **falha de propósito** — o robô não inventa
   mandato, partido, votos nem foto.
3. **Reconstrução** (`reconstruir.py`): regenera os blocos de dados
   embutidos (`TIPOS`, `SITUACOES`, `AUTORES`, `PROPOSTAS`,
   `VEREADORES`), as tabelas estáticas (sessões por ano, tipos por
   ano, gráfico mensal, Indicações por mês), os números da prosa e as
   datas da coleta — usando o `index.html` atual como molde. As fotos
   (data URIs) são reaproveitadas do arquivo atual. O contador de
   salário não é tocado: é JS client-side, calculado a partir da Lei
   Complementar 339/2021.
4. **Validação** (`validar.py`): ~30 checagens — total = propostas +
   ofícios/pareceres; nenhum vereador perdido; totais por vereador
   recomputados; presença (presenças+faltas=listado, % bate); grade
   de sessões com um card por sessão; tabela de tipos soma o total;
   gráfico mensal soma o total; salário intacto; data da coleta
   anterior sumiu; notas históricas (março/2026 sem Indicações, o
   Parecer 0003-2008) continuam verdadeiras.
5. **Publicação**: só se a validação passar E houver mudança — commit
   "Atualização automática: dados de DD/MM/AAAA" com o `index.html` e
   os JSONs. O GitHub Pages republica sozinho em 1–2 minutos.

## O que o robô atualiza sozinho

- Proposituras novas (qualquer tipo, incluindo Ofícios e Pareceres),
  correções que a Câmara fizer em registros existentes, e os totais.
- Sessões novas e tabelas de presença novas, com a presença por
  vereador recalculada dentro do mandato de cada um.
- Contadores por vereador, grupos ("Homenagem ou trabalho?"), bairros
  e ruas (tudo calculado em JS a partir dos dados — atualiza sozinho).
- Gráfico mensal, tabela por tipo/ano, mês com mais proposituras e as
  datas da coleta.

## O que o robô NÃO faz (limites honestos)

- **Como votou**: os votos nominais por vereador não existem em forma
  estruturada no site da Câmara — só o resultado ("Aprovado"). O robô
  não promete nem inventa isso; a seção continua explicando a
  limitação.
- **Troca de cadeira**: se um vereador sair/entrar, o robô para e
  avisa. Alguém precisa atualizar `robot/config.json` (mandato,
  partido, votos de 2024 e foto do novo; data de saída do antigo) e
  `robot/data/vereadores.json` antes da próxima rodada.
- **Mudança de salário**: o subsídio vem da Lei Complementar 339/2021
  e é calculado em JS no navegador. Se a Câmara aprovar outra lei,
  alguém precisa atualizar o valor no `index.html` (constante
  `MENSAL`) — o robô não lê leis.
- **Mudança no site da Câmara**: se o layout dos CSVs, das páginas de
  vereador ou das tabelas de frequência mudar, o coletor falha (e
  avisa) em vez de publicar dados quebrados.
- **Anos encerrados**: 2025 não é rebaixado. Se a Câmara corrigir um
  registro de 2025 depois do ano fechado, a correção só entra se
  alguém rodar o coletor manualmente com `--ano 2025`.

## Ativação (o que falta fazer, uma vez)

1. No repositório `griver-404/radar-pilar-do-sul`, criar a pasta
   `.github/workflows/` e subir `atualizar.yml` (este arquivo, que
   hoje está em `robot/atualizar.yml`).
2. Criar a pasta `robot/` no repositório e subir `coletar.py`,
   `reconstruir.py`, `validar.py`, `config.json` e a pasta
   `robot/data/` (os 5 JSONs).
3. Em **Settings → Actions → General**, confirmar que Actions está
   habilitado (o workflow precisa da permissão `contents: write`,
   que já está declarada no YAML).
4. Rodar uma vez à mão (Actions → "Atualizar o Radar" → "Run
   workflow") e conferir o resumo da execução. Se não houver mudança,
   o workflow termina sem commitar — é o comportamento esperado.

## Rodar localmente (teste)

```bash
cd robot
# 1. coleta (só leitura no site da Câmara; ~30-40 min)
python3 coletar.py --data-dir /tmp/teste/data --raw-dir /tmp/teste/raw \
    --resumo /tmp/teste/resumo.json --pausa 60 --tentativas 4
# 2. reconstrução
python3 reconstruir.py --data-dir /tmp/teste/data --html ../index.html \
    --data-coleta 2026-12-25 --hora-coleta 2026-12-25T09:05-03:00 \
    --out /tmp/teste/index-novo.html
# 3. validação
python3 validar.py --data-dir /tmp/teste/data --html /tmp/teste/index-novo.html \
    --data-coleta 2026-12-25 --hora-coleta 2026-12-25T09:05-03:00
```

O coletor usa só a biblioteca padrão do Python + `curl` (o servidor
da Câmara já recusou conexões diretas do Python em coletas anteriores;
o `curl` com `--http1.1` funciona). Não é preciso instalar nada.

## Correção aplicada na primeira rodada

O `index.html` publicado em 24/12/2026 traz 4 vereadores duplicados
como "outros autores" (Cláudio, Danilo, Laércio e Marcos aparecem com
o nome em maiúsculas com acento, que não casava com o nome sem acento
de `vereadores.json`). O reconstrutor casa os autores pelo nome
normalizado (sem acento), então esses 4 passam a apontar para o
índice do vereador — `AUTORES` cai de 68 para 64 entradas e os totais
por vereador não mudam. O JS da página já canonicalizava os autores
(`canon()`), então o comportamento visível não muda; só some a
duplicidade e as fotos passam a aparecer também na lista por bairro.
O teste de ida e volta (`TESTE.md`) mostra que, fora essa correção e
das frases de "atualização manual" → "robô", o arquivo reconstruído
é idêntico ao publicado.
