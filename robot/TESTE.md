# Testes do robô — Radar da Câmara de Pilar do Sul

Data dos testes: 24–25/12/2026. Todos os comandos rodados a partir de
`robot/`, com cópias de trabalho em `/tmp/radar-robot-test/` (o arquivo
publicado e o artefato ao vivo nunca foram tocados).

## 1. Teste de ida e volta (round-trip) — dados de 24/12/2026

Reconstruir o `index.html` a partir dos dados coletados em 23–24/12/2026
e comparar com o arquivo publicado na mesma data. O esperado: o arquivo
reconstruído é idêntico ao publicado, exceto pelos itens documentados
abaixo.

```bash
python3 reconstruir.py --data-dir data --html ../publish/index.html \
    --data-coleta 2026-12-24 --hora-coleta 2026-12-24T09:05-03:00 \
    --out /tmp/radar-robot-test/index-roundtrip.html
python3 validar.py --data-dir data \
    --html /tmp/radar-robot-test/index-roundtrip.html --data-coleta 2026-12-24 \
    --hora-coleta 2026-12-24T09:05-03:00
```

**Resultado: 44 checagens, todas OK.**

Resumo da reconstrução (idêntico ao publicado):
- 3.841 proposituras (1.930 propostas + 1.911 ofícios/pareceres)
- Grupos: 1.366 pedidos, 172 perguntas, 100 homenagens, 209 de lei, 83 outros
- 101 sessões (89 ordinárias, 12 extraordinárias), 1 sem tabela, 16 tabelas com menos de 11 nomes
- 14 vereadores, 12 situações, 2.569.750 bytes

**Diferenças encontradas (só as documentadas):**

1. **Correção dos 4 autores duplicados** (intencional, ver README):
   `AUTORES` 68 → 64 entradas. Removidos os duplicados
   `DANILO ROGÉRIO APARECIDO DE JESUS`, `CLÁUDIO DE GOIS VIEIRA JÚNIOR`,
   `LAÉRCIO VIEIRA MAIA` e `MARCOS FÁBIO MIGUEL DOS SANTOS`.
   2.133 das 3.841 propostas mudam de índice de autor — verificado que
   **só** o campo de autores muda (índices 15→2, 16→1, 18→5, 66→8) e
   que a remapagem é consistente em todas as propostas (0 inconsistências).
   Totais por vereador, fotos e todo o resto: idênticos.
2. **Frases de "atualização manual" → "robô"** (intencional): a nota do
   hero, o item "Coleta:" e o item "Atualização:" da transparência.
3. **Data da coleta**: "23–24 de dezembro de 2026" → "24 de dezembro de
   2026" (a coleta do robô é de um único dia; a de 23–24/12 foi manual,
   em dois dias). O selo do topo e o rodapé mudam junto.
4. **Junção de linhas** em 4 frases (intro dos vereadores, lead das
   sessões, aviso de sessão sem tabela, legenda do gráfico): o texto
   renderizado é idêntico; só some uma quebra de linha do código-fonte.

**Bugs achados pelo teste e corrigidos:**
- O validador acusava "NaN" no arquivo: eram as letras "NaN" por acaso
  dentro de uma foto em base64. A checagem agora ignora as data URIs.
- O validador quebrava no total da tabela ("1.993" com separador de
  milhar): corrigido o parse.
- O reconstrutor trocava só a primeira coluna do gráfico mensal (a
  regex parava no primeiro `</div>` aninhado): agora usa troca de div
  com contagem de profundidade (mesmo para a tabela de Indicações).
- A frase da presença contava 14 sessões para quem entrou em
  06/10/2026 (incluía a 0006ª Extraordinária de 28/12/2026, que ainda
  não tem tabela) e 100 sessões no total (cortava na data da coleta).
  O publicado conta 13 e 101: os números são os das tabelas dentro de
  cada mandato, e "de N sessões" conta todas as sessões do dataset
  (a Câmara publica sessões futuras com antecedência).

## 2. Teste do coletor ao vivo — dados de 25/12/2026

```bash
python3 coletar.py --data-dir /tmp/radar-robot-test/data \
    --raw-dir /tmp/radar-robot-test/raw \
    --resumo /tmp/radar-robot-test/resumo.json --pausa 60 --tentativas 4
```

Rodada iniciada 24/12/2026 23:28 (horário de Brasília), contra o site
real da Câmara, só com fetches de leitura. Durou 42 minutos
(23:28–00:10) e terminou com **exit 1** — exatamente o comportamento
projetado para falha.

**Comportamento do servidor observado:** respostas vazias frequentes
(curl rc=52, "Empty reply from server") — o mesmo que na coleta
original. O coletor retentou com espera crescente (45 s, 90 s, 135 s)
e se recuperou na maioria das vezes (ex.: o CSV de Indicações de
novembro/2026 falhou 2 vezes e passou na 3ª tentativa; a página 4 das
frequências falhou 1 vez e passou na 2ª).

**Resultado (resumo-coleta.json):**
- 0 proposituras novas, 0 alteradas (total continua 3.841)
- 0 sessões novas (total continua 101)
- 0 tabelas de frequência novas (total continua 100)
- Nenhum nome novo nas tabelas (nenhuma troca de cadeira)
- **1 falha:** o CSV de Projetos de Lei 2026 (código 10) falhou nas
  4 tentativas (resposta vazia do servidor em todas, entre 23:43 e
  23:47). Como o projeto manda, a rodada **não escreveu nada** nos
  dados — o `dataset.json` da cópia de teste ficou byte a byte
  idêntico ao original (mesmo MD5) — e saiu com exit 1. No workflow,
  isso abre uma issue e o site ao vivo fica intacto; a próxima rodada
  diária tenta de novo.

**Checagem extra do endpoint que falhou:** minutos depois do fim da
rodada, um curl manual no mesmo CSV de PL 2026 retornou **200 com
16.804 bytes** (68 linhas) — era uma instabilidade passageira do
servidor, não um bloqueio. Comparado com o dataset, o CSV traz
**exatamente os mesmos 68 PLs de 2026** (nenhum a mais, nenhum a
menos). Ou seja: mesmo que a rodada tivesse passado, ela **não
mudaria nada no site** — os dados de hoje são idênticos aos de ontem.

## 3. Teste da reconstrução com os dados novos

Como a coleta ao vivo encontrou **zero mudanças** (e o CSV que falhou
foi verificado à parte como idêntico ao dataset), os dados de hoje são
os mesmos de 24/12 — e a reconstrução com eles é exatamente o teste de
ida e volta da seção 1: **44 checagens, todas OK**, e o arquivo
reconstruído difere do publicado só nos itens documentados lá
(correção dos 4 autores duplicados + frases do robô + data da coleta).
Não há nenhuma mudança de conteúdo a publicar hoje: o workflow, numa
rodada limpa, terminaria sem commitar ("Sem mudanças — nada para
publicar").

## 4. O que NÃO foi testado aqui

- O workflow do GitHub Actions em si (`.github/workflows/atualizar.yml`)
  só roda de verdade depois de subir os arquivos ao repositório e
  habilitar o Actions. A primeira rodada manual (na aba Actions) é o
  teste dele — o resumo da execução mostra o `resumo-coleta.json`.
- O push para o GitHub Pages: o robô nunca empurra nada por conta
  própria neste ambiente (proibido pela tarefa). A publicação real
  acontece na primeira rodada do workflow.

## 5. Selo "Ao vivo" (26/12/2026)

A pedido do Fabiano, o selo do topo virou o formato do radarptlandia.org:
"Ao vivo · dados conferidos há X horas" (JS calcula a partir de
`data-ultima-coleta`, com a hora absoluta como texto sem JS). A hora da
coleta viaja assim: `coletar.py` grava `hora_coleta` no resumo e
`ultima_coleta_iso` no `estado.json`; o workflow passa `--hora-coleta`
(a hora do runner, TZ America/Sao_Paulo) ao `reconstruir.py` e ao
`validar.py`. O `reconstruir.py` sem `--hora-coleta` usa meia-noite da
data da coleta (determinístico, para testes). O round-trip da seção 1
só é idêntico ao molde quando passa a mesma `--hora-coleta` do molde.
O `validar.py` exige o selo ao vivo, o JS (`atualizarVivo`) e a hora na
nota do hero; e o `coletar.py`/`validar.py` não aceitam a string "NaN"
no HTML (o JS usa `!(t.getTime()>0)` em vez de `isNaN`).
Também corrigido junto: o texto do robô dizia "todo dia de manhã" —
o robô rodava três vezes por dia (9h, 14h e 19h) desde 25/12 — em 26/12
o cron mudou para 09:17, 14:17 e 19:17 (minuto 17: o GitHub descarta
rodadas agendadas em minuto zero sob carga; três delas nunca começaram).
Em 27/12 a rodada da manhã foi retirada (09:17 nunca começou em 3
tentativas — 0 de 3) e o robô passou a rodar duas vezes por dia
(14h17 e 19h17); o `reconstruir.py` aceita o texto "duas vezes por dia"
no hero, senão a próxima rodada quebra.
Em 01/01/2027 a rodada da tarde foi retirada (14:17 nunca começou em 4
tentativas seguidas — 0 de 4) e o robô passou a rodar uma vez por dia
(19h17); o `reconstruir.py` aceita o texto "uma vez por dia" no hero.

**Incidente na publicação do selo (26/12, ~08:00):** a primeira versão
do `index.html` com o selo subiu ao repositório com o segundo bloco
`<script>` quebrado — ao inserir o JS do selo, o fechamento `})();`
da função que envolve o código da página foi removido por engano, e
o `node --check` acusou "Unexpected end of input". O site ao vivo
ficou com a busca, os filtros e as abas sem funcionar (o contador de
salário, que vive no primeiro script, continuou). A checagem do
construtor do espaço achou o erro; o `index.html` foi corrigido no
mesmo dia (fechamento restaurado) e o `validar.py` ganhou uma checagem
de sintaxe JS (`node --check` nos blocos `<script>`, pulada com aviso
quando não há node) — o validador agora tem 48 checagens, e o arquivo
quebrado reprova nele. Lição: o round-trip compara texto, não roda o
JS — toda mudança no script precisa do `node --check` antes de subir.
