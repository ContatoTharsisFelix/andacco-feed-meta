# Feed Complementar Meta - Andacco

Projeto automatizado que consolida em **1 unico XML** para o Gerenciador de Comercio da Meta:
1. O catalogo principal da Tray (`id` e `image_link` original);
2. O XML de grade (`custom_label_1`: `grade completa`, `grade furada`, `ponta baixa`, `ponta alta`);
3. A aplicacao automatica da moldura `assets/MolduraBaseAndacco.png` sobre cada foto (`1080x1080` no Modo 1 por padrao).

## Como funciona na pratica

* Todo dia as **06:20 BRT (09:20 UTC)** o GitHub Actions roda `gerar_feed.py` (pegando a grade atualizada antes das 07:00).
* Ele so baixa e gera o `.jpg` de produtos novos ou com foto alterada na Tray (ou se voce alterar a moldura).
* Publica tudo em `docs/feed_complementar.xml` e `docs/imgs/{id}.jpg` via **GitHub Pages**.

## Configuracao no GitHub

1. **Secrets** (`Settings > Secrets and variables > Actions`):
   * `TRAY_XML_URL`: URL completa do XML da Tray para Meta (pai).
   * `GRADE_XML_URL`: URL completa do XML de grade.
   * `MERCHANT_XML_URL`: URL completa do XML da Tray para Google Merchant Center (por variante).
2. **GitHub Pages** (`Settings > Pages`):
   * Source: `Deploy from a branch`
   * Branch: `main` / pasta `/docs`
3. **Primeira execucao** (`Actions > Atualizar Feed Complementar Meta > Run workflow`).

## Configuracao na Meta (Gerenciador de Comercio)

1. Acesse **Gerenciador de Comercio > Catalogo > Fontes de dados**.
2. Caso exista algum feed complementar antigo ligado ao feed da Tray, remova-o (a Meta aceita apenas **1 feed complementar** por feed principal).
3. Clique em **Adicionar feed complementar** -> **Usar uma URL**.
4. Cole a URL gerada pelo GitHub Pages:
   `https://SEU-USUARIO.github.io/SEU-REPO/feed_complementar.xml`
5. Agende a atualizacao diaria na Meta para **07:00 BRT** (sincronizado logo apos o robo das 06:20 BRT e no mesmo horario recomendado para o Merchant Center).

## Configuracao no Google Merchant Center (Fonte Suplementar)

1. Em **Configuracoes > Complementos**, ative **Gerenciamento avancado de fontes de dados**.
2. Em **Configuracoes > Fontes de dados > Fontes complementares**, adicione via URL:
   `https://SEU-USUARIO.github.io/SEU-REPO/feed_merchant_grade.xml`
3. Vincule a fonte principal do Merchant (Tray por variante) e agende a busca diaria para **07:00 BRT**.

## Como trocar o enquadramento ou a moldura depois

* **Trocar a moldura:** substitua `assets/MolduraBaseAndacco.png` mantendo o mesmo nome (`1080x1080` PNG transparente) e faca push. O script detecta a mudanca automaticamente, regera as 371 imagens e atualiza o `?v=...` na URL para furar o cache da Meta.
* **Trocar para Modo 3 (978x978 centralizado):** altere `FIT_SIZE` para `978` em `gerar_feed.py` (ou informe `978` ao rodar manualmente no botao *Run workflow*).
