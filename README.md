# bluray-monitor 💿

Monitora o preço de **todos os Blu-rays originais (1080p e 4K UHD)** à venda no Brasil, guarda o histórico de cada filme e avisa no **Telegram** quando algo fica barato. Não precisa de lista de filmes.

## Como funciona

1. **Varredura:** a cada execução percorre várias páginas de busca de Blu-ray e 4K na Amazon BR, no Mercado Livre e no Enjoei.
   Como a busca genérica só alcança as primeiras páginas de cada loja, há também um **rodízio por título**: a cada execução, os filmes do catálogo há mais tempo sem busca são procurados pelo nome em cada loja (`buscas_por_titulo`).
2. **Antipirataria:** descarta termos como *personalizado, bd-r, bdr, menu oficial, box azul, printada*, vendedores na blacklist (ex.: `4KULTRAHD`), estoque "novo" suspeito e itens que não são filme (TVs, players, cases).
3. **Catálogo canônico (fonte da verdade):** cada anúncio é limpo (sem "blu-ray", "lacrado", "dublado", "luva", "steelbook"...) e ligado a um filme no TMDb ou no Wikidata, com título PT-BR, título original, ano e IDs. Título em português e em inglês caem no mesmo filme. Os títulos são comparados por semelhança com o rapidfuzz, que agrupa variações de digitação sem misturar continuações ("Toy Story 2" ≠ "Toy Story 3").
4. **Trava de 4K falso:** um "4K" no Mercado Livre ou no Enjoei para um filme **sem 4K oficial** é descartado como BD-R pirata (ex.: *Sangue Negro*, *Millennium*, *Estrada para Perdição*). Edições de selos especializados (Criterion, Arrow, Kino...) passam.
5. **Teto técnico:** filme com 4K oficial tem o **4K como alvo**. O 1080p só alerta se nenhuma edição 4K conhecida tiver PT-BR, ou se o 4K custar o dobro. Filme sem 4K tem o 1080p como teto definitivo.
6. **Idiomas:** para cada edição da Amazon lê **idioma, dublagens, legendas, estúdio, data, nº de discos e se foi descontinuada**. Isso aparece no alerta e entra na regra do teto técnico.
7. **Histórico** por `(filme, formato, condição)`, separando novo e usado, com **preço + frete**. Na Amazon, cada edição de um resultado de busca (DVD, Blu-ray, 4K) é lida separadamente, com o preço e a entrega dela. No Enjoei o frete só aparece no checkout, então soma-se uma estimativa (`frete_estimado_enjoei`, R$ 20).
8. **Alertas:** um resumo no Telegram com as melhores ofertas quando o preço:
   - entra na **faixa de oportunidade**: 1080p ≤ R$ 25 ou 4K ≤ R$ 100, **ou**
   - bate uma **nova mínima histórica** (depois de 3 coletas), **ou**
   - fica **≥ 25% abaixo da mediana dos últimos 30 dias** daquele filme/formato/condição.

   O mesmo anúncio só volta a alertar se o preço cair mais.

## Instalação

Precisa de Python 3.9 ou mais novo.

```bash
cd bluray-monitor
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m playwright install chromium
cp .env.example .env   # preencha as variáveis (veja abaixo)
```

### Primeira carga do catálogo de 4K (recomendado)

```bash
.venv/bin/python -m bluray_monitor.catalog.sync --seed-4k
```

Depois, importe os filmes mais conhecidos e mais bem avaliados do TMDb (precisa de `TMDB_API_KEY`), para o rodízio procurá-los nas lojas:

```bash
.venv/bin/python -m bluray_monitor.catalog.sync --seed-tmdb
```

O `--seed-4k` varre as buscas de 4K UHD da Amazon EUA e Brasil (varejo oficial) e marca esses filmes com `tem_4k_oficial`. Com o TMDb configurado, as datas de lançamento físico do TMDb também contam. **A trava de 4K falso só liga depois que o catálogo tiver pelo menos 300 filmes 4K** (`min_catalogo_4k_para_bloquear`). Antes disso ela descartaria 4K legítimos.

Outros comandos do catálogo:

```bash
.venv/bin/python -m bluray_monitor.catalog.sync --detalhes 200            # idiomas de 200 edições
.venv/bin/python -m bluray_monitor.catalog.sync --resolver-pendentes 200  # liga filmes provisórios ao TMDb/Wikidata
.venv/bin/python -m bluray_monitor.catalog.sync --resumo
```

### TMDb (recomendado)

Sem chave, o catálogo usa o Wikidata, que é lento (~5 s por título, até 80 por execução) e tem menos títulos brasileiros. Com o TMDb fica rápido e mais preciso:

1. Crie uma conta grátis em <https://www.themoviedb.org/signup>.
2. Em <https://www.themoviedb.org/settings/api>, peça uma chave de API (uso pessoal).
3. Cole a "Chave da API" no `.env`, em `TMDB_API_KEY=`.

### Telegram

1. Fale com o [@BotFather](https://t.me/BotFather), rode `/newbot` e copie o token para `TELEGRAM_BOT_TOKEN`.
2. Mande uma mensagem para o seu bot e abra `https://api.telegram.org/bot<TOKEN>/getUpdates`. O `chat.id` vai em `TELEGRAM_CHAT_ID`.
3. Teste com `.venv/bin/python -m bluray_monitor testar-telegram`.

### Mercado Livre

A busca da API responde **403 sem autenticação**. Crie um app em <https://developers.mercadolivre.com.br/devcenter> e coloque `ML_CLIENT_ID` e `ML_CLIENT_SECRET` no `.env`. Opcional: `CEP_DESTINO` calcula o frete das buscas de prioridades. Sem credenciais, o Mercado Livre é pulado com um aviso.

## Uso

```bash
.venv/bin/python -m bluray_monitor run                   # varre, grava o histórico, manda ofertas
.venv/bin/python -m bluray_monitor run --dry-run         # não grava histórico nem envia
.venv/bin/python -m bluray_monitor painel                # abre o painel no navegador
.venv/bin/python -m bluray_monitor -v run --dry-run      # mostra cada descarte e o motivo
.venv/bin/python -m bluray_monitor catalogo              # filmes, menor preço 4K/BD e PT-BR
.venv/bin/python -m bluray_monitor catalogo --4k iluminado
.venv/bin/python -m bluray_monitor historico "Cidade de Deus"
```

Logs em `logs/monitor.log`; banco em `data/precos.db`.

### Painel

Cada coleta refaz `data/painel.html`: uma página que abre direto no navegador (sem servidor) com o
menor preço atual de cada filme/formato/condição. Dá para buscar pelo título (PT ou original), filtrar
por 4K UHD/Blu-ray, novo/usado, loja, "só com PT-BR confirmado", "só oportunidades" e preço máximo, e
ordenar por qualquer coluna (preço, % contra a mediana de 30 dias, mínima anterior...). Clicar numa
linha mostra o histórico, idiomas e os outros anúncios daquela coleta.

## Configuração (`config.yaml`)

Tudo é opcional. Principais chaves:

| chave | padrão | o que faz |
|---|---|---|
| `teto_barato` | `{1080p: 25, 4k: 100}` | faixa de oportunidade absoluta |
| `queda_percentual_alerta` | 25 | % abaixo da mediana de 30 dias |
| `min_coletas_minima` / `min_amostras_media` | 3 | coletas antes de usar mínima/mediana |
| `max_ofertas_por_execucao` | 25 | tamanho do resumo no Telegram |
| `bloquear_4k_nao_oficial` | true | trava de 4K falso |
| `fallback_1080p_se_4k_sem_ptbr` / `fallback_1080p_razao_preco` | true / 2.0 | teto técnico |
| `descoberta_amazon`, `descoberta_enjoei`, `descoberta_mercadolivre` | — | buscas da varredura |
| `paginas_amazon`, `paginas_enjoei`, `paginas_mercadolivre` | 10 / 20 / 10 | páginas por busca |
| `buscas_por_titulo` | amazon 60, enjoei 100, mercadolivre 60 | filmes do catálogo buscados pelo nome por execução |
| `frete_estimado_enjoei` | 20 | frete somado aos anúncios do Enjoei |
| `detalhes_por_execucao` | 20 | edições com idiomas lidos por execução |
| `prioridades` | `[]` | filmes com preço-alvo e busca dedicada (opcional) |

## Agendar a cada 4 horas

### macOS (launchd)

```bash
sed "s#__PROJECT_DIR__#$(pwd)#g" scripts/com.bluraymonitor.plist > ~/Library/LaunchAgents/com.bluraymonitor.plist
launchctl load ~/Library/LaunchAgents/com.bluraymonitor.plist
# parar: launchctl unload ~/Library/LaunchAgents/com.bluraymonitor.plist
```

O plist chama o Python do `.venv` direto, porque o macOS bloqueia scripts bash iniciados pelo launchd dentro da pasta Documentos. As execuções perdidas com o Mac dormindo rodam quando ele acorda.

### Linux (cron)

```bash
0 */4 * * * /caminho/bluray-monitor/scripts/run.sh >> /caminho/bluray-monitor/logs/cron.log 2>&1
```

## Banco de dados

| tabela | conteúdo |
|---|---|
| `catalogo_canonico` | tmdb_id, imdb_id, wikidata_id, título PT-BR, título original, ano, `tem_bluray_oficial`, `tem_4k_oficial`, origem do 4K, preço-alvo das prioridades |
| `aliases` | título normalizado → filme (agrupa anúncios entre lojas e idiomas) |
| `edicoes` | edição física (ASIN), formato, idioma, **dublagens**, **legendas**, `tem_ptbr`, estúdio, lançamento, discos, descontinuada |
| `historico_precos` | filme, formato, condição, loja, título do anúncio, preço, frete, url, data |
| `alertas_enviados` | o que já foi alertado (não repete no mesmo dia nem pelo mesmo preço) |

Filmes que nem o TMDb nem o Wikidata reconhecem entram como **provisórios** e continuam agrupados pelo título limpo. Cada execução tenta resolvê-los de novo e os junta ao filme certo quando acha.

## Fontes de dados e limitações

- **blu-ray.com não é usado.** O `robots.txt` do site proíbe robôs na busca e bloqueia agentes de IA. O flatpanelshd fica atrás de uma proteção anti-robô. A lista de 4K oficiais vem de varejo oficial (Amazon) e do TMDb, então pode faltar algum título raro. Edições de selos especializados passam pela trava de 4K mesmo assim.
- Idiomas só existem para edições vistas na Amazon. Mercado Livre e Enjoei não informam de forma estruturada.
- O Enjoei só mostra o frete no checkout (depende do CEP): o preço inclui uma estimativa.
- Amazon e Enjoei mudam o HTML com frequência. Se um coletor parar de trazer resultados, rode `-v run --dry-run` e ajuste os seletores em `bluray_monitor/collectors/`.

## Testes

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```
