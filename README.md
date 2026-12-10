# bluray-monitor 💿

Monitora preços e guarda o histórico de **Blu-rays originais (1080p e 4K UHD)** no Brasil e avisa no **Telegram** quando aparece uma boa oferta.

- **Lojas:** Mercado Livre (API oficial), Amazon BR / Amazon Global (Playwright) e Enjoei (usados, Playwright)
- **Antipirataria:** descarta anúncios com termos como *personalizado, bd-r, bdr, menu oficial, box azul, printada*, vendedores na blacklist (ex.: `4KULTRAHD`) e itens "novos" com mais de 10 unidades de títulos fora de catálogo
- **Alertas:** o preço total (produto + frete) precisa:
  1. ficar **≤ preço-alvo** do filme, **ou**
  2. **igualar ou bater a mínima histórica** do banco, **ou**
  3. ficar **20% abaixo da média dos últimos 30 dias**
- Um mesmo anúncio não gera dois alertas no mesmo dia (tabela `alertas_enviados`)

## Instalação

Precisa de Python 3.9 ou mais novo.

```bash
cd bluray-monitor
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium

cp .env.example .env   # preencha as variáveis (veja abaixo)
```

### Telegram

1. Fale com o [@BotFather](https://t.me/BotFather), rode `/newbot` e copie o token para `TELEGRAM_BOT_TOKEN`.
2. Mande qualquer mensagem para o seu bot e abra `https://api.telegram.org/bot<TOKEN>/getUpdates`. O `chat.id` que aparece vai em `TELEGRAM_CHAT_ID`.
3. Teste com `python -m bluray_monitor testar-telegram`.

Sem Telegram configurado, os alertas só aparecem no terminal e no log.

### Mercado Livre

A busca `/sites/MLB/search` hoje pode responder **403 sem autenticação**. Nesse caso:

1. Crie um app em <https://developers.mercadolivre.com.br/devcenter>.
2. Coloque `ML_CLIENT_ID` e `ML_CLIENT_SECRET` no `.env` (o token de app é obtido sozinho), ou cole um `ML_ACCESS_TOKEN` válido.
3. Opcional: defina `CEP_DESTINO` para calcular o frete dos anúncios sem frete grátis.

Sem isso, o Mercado Livre é pulado com um aviso e as outras lojas continuam normalmente.

## Uso

```bash
python -m bluray_monitor run                      # coleta tudo e dispara alertas
python -m bluray_monitor run --dry-run            # não grava nem envia (bom para testar)
python -m bluray_monitor run --lojas amazon,enjoei
python -m bluray_monitor -v run --dry-run         # mostra cada anúncio descartado e o motivo
python -m bluray_monitor historico "Cidade de Deus"
```

Os logs ficam em `logs/monitor.log` e o banco em `data/precos.db`.

## Wishlist (`wishlist.yaml`)

O arquivo já vem com Cães de Aluguel 4K, Millennium: Os Homens que Não Amavam as Mulheres, Estrada para Perdição, Cidade de Deus e O Iluminado 4K. Campos de cada filme:

| campo | descrição |
|---|---|
| `titulo_pt`, `titulo_original` | buscados nas lojas e usados para conferir o título do anúncio |
| `formato` | `1080p` ou `4k` |
| `preco_alvo` | alerta quando produto + frete ≤ este valor |
| `fora_de_catalogo` | liga o filtro "novo com mais de 10 unidades = provável cópia" |
| `aliases` | outros nomes aceitos no anúncio |
| `excluir` | termos que descartam o anúncio para este filme (ex.: versão sueca de Millennium) |
| `amazon` | ASINs/URLs a acompanhar: `B0XXXXXXXX` (amazon.com.br), `global:B0XXXXXXXX` (amazon.com, convertido para R$ com frete e *Import Fees Deposit*), ou a URL completa |

Sem ASIN cadastrado, o coletor faz uma busca na categoria "DVD e Blu-Ray" da Amazon BR. Com ASIN, ele lê a página do produto, incluindo frete e impostos de importação, e confia no título.

O bloco `config` controla termos proibidos, blacklist de vendedores, a porcentagem de queda, a janela da média, os delays aleatórios entre páginas e `headless` (use `false` se a Amazon pedir CAPTCHA).

O banco espelha a wishlist a cada execução. Filmes removidos do YAML ficam com `ativo = 0` e o histórico deles é mantido.

## Agendar a cada 4 horas

### macOS (launchd, recomendado)

O launchd roda as execuções perdidas quando o Mac acorda. O plist chama o Python do `.venv` direto, porque o macOS bloqueia scripts bash iniciados pelo launchd dentro da pasta Documentos.

```bash
DIR="$(pwd)"
sed "s#__PROJECT_DIR__#$DIR#g" scripts/com.bluraymonitor.plist > ~/Library/LaunchAgents/com.bluraymonitor.plist
launchctl load ~/Library/LaunchAgents/com.bluraymonitor.plist

# conferir / parar
launchctl list | grep bluraymonitor
launchctl unload ~/Library/LaunchAgents/com.bluraymonitor.plist
```

### Linux / macOS (cron)

```bash
crontab -e
# adicione a linha (ajuste o caminho):
0 */4 * * * /caminho/para/bluray-monitor/scripts/run.sh >> /caminho/para/bluray-monitor/logs/cron.log 2>&1
```

### Windows (Agendador de Tarefas)

```powershell
schtasks /Create /SC HOURLY /MO 4 /TN "bluray-monitor" ^
  /TR "C:\caminho\bluray-monitor\.venv\Scripts\python.exe -m bluray_monitor run" ^
  /ST 00:00
```

`scripts/run.sh` usa o Python do `.venv` e o `.env` do projeto, então não precisa ativar nada. No macOS, se o projeto estiver em Documentos, use o launchd em vez do cron.

## Banco de dados

| tabela | conteúdo |
|---|---|
| `filmes_monitorados` | título PT, título original, formato, preço-alvo, fora de catálogo, ativo |
| `historico_precos` | loja, título do anúncio, preço, frete, url, condição, vendedor, data_coleta (só anúncios aprovados no filtro) |
| `alertas_enviados` | filme, url, motivos, preço total e data, com chave única (filme, url, dia) |

A **média de 30 dias** é calculada sobre o menor preço total de cada coleta, e só entra na conta depois de pelo menos 3 coletas (`min_amostras_media`).

## Limitações

- A Amazon e o Enjoei mudam o HTML com frequência. Se um coletor parar de trazer resultados, rode `-v run --dry-run` e ajuste os seletores em `bluray_monitor/collectors/`.
- O Enjoei não mostra o frete na busca, então o total é só o preço do produto. O mesmo vale para anúncios do Mercado Livre sem frete grátis quando `CEP_DESTINO` não está definido. Nesses casos a mensagem diz "frete a calcular".
- O filtro de "novo com mais de 10 unidades" depende de `available_quantity`, que só o Mercado Livre informa.

## Testes

```bash
pip install -r requirements-dev.txt
pytest
```
