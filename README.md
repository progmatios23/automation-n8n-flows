# automation-n8n-flows

[![CI](https://github.com/progmatios23/automation-n8n-flows/actions/workflows/ci.yml/badge.svg)](https://github.com/progmatios23/automation-n8n-flows/actions/workflows/ci.yml)

Três workflows n8n prontos para importar — lead do WhatsApp no Google Sheets,
pedido pago disparando e-mail/CRM/Slack e relatório diário de vendas — mais um
validador em Python que roda no CI e recusa workflow quebrado ou com segredo
embutido. 80 testes.

## Problema

Exportar workflow do n8n é um clique; manter o JSON importável em outra instância
não é. O arquivo exportado costuma vir com `credentials.id`, conexão para nó que
foi renomeado, webhook sem `path` e expressão apontando para nó que não existe. O
import falha ou, pior, importa e falha no primeiro evento real.

Aqui os três fluxos são versionados sem credencial, com IDs fixos, fuso explícito
e um validador que barra o resto antes do import.

## Os fluxos

### 1. WhatsApp Cloud -> Google Sheets (lead)

```
POST /webhook/whatsapp-lead
        │
        ▼
[Webhook] -> [Code: extrai messages[0] e contacts[0]]
                    │
                    ▼
             [IF tem telefone?] --não--> [Responde 400]
                    │sim
                    ▼
        [Google Sheets: append em Leads] -> [Responde 200 {"ok":true}]
```

Telefone, nome do contato, texto, `message_id` e data ISO vão para a planilha. A
resposta usa `responseMode: responseNode`, então o WhatsApp recebe 200 só depois
de gravar — útil quando o provedor reenvia em caso de erro.

### 2. Pedido pago -> e-mail + CRM + Slack

```
POST /webhook/pedido-pago  (responde 200 na hora)
        │
        ▼
[Code: valida order_id, normaliza status/total]
        │
        ▼
   [IF status == paid] --não--> [NoOp: fim sem pagamento]
        │sim
        ▼
[Gmail: confirmação ao cliente] -> [HTTP POST: negócio no CRM] -> [Slack: avisa o time]
```

`responseMode: onReceived` responde antes de qualquer chamada externa, para o
gateway de pagamento não reenviar por timeout. O e-mail usa o total formatado; o
CRM recebe JSON com `event`, `order_id`, `total` e `paid_at`.

### 3. Relatório diário de vendas

```
[Schedule 08:00 America/Sao_Paulo]
        │
        ▼
[HTTP GET /orders?status=paid&date=hoje] -> [Code: conta pedidos, soma receita, ticket médio]
        │
        ▼
[Google Sheets: append em Historico] -> [Gmail: envia fechamento]
```

## Como importar

Pela interface:

1. n8n → **Workflows** → **Import from File**;
2. escolha o JSON em `flows/`;
3. abra cada nó que usa serviço externo e selecione a credencial da sua conta;
4. ajuste as variáveis de ambiente (tabela abaixo) ou troque `$env.X` pelo valor
   direto no nó;
5. salve e teste com o botão **Execute Workflow** usando um payload de exemplo;
6. só então ative o workflow.

Pela CLI (self-hosted):

```bash
n8n import:workflow --input=flows/01-whatsapp-lead-sheets.json
n8n import:workflow --input=flows/02-pedido-pago-email-crm.json
n8n import:workflow --input=flows/03-relatorio-diario.json
```

Os três vêm com `"active": false`. Importar não dispara nada até você ativar.

Payload de teste para o fluxo 1:

```bash
curl -X POST http://localhost:5678/webhook/whatsapp-lead \
  -H 'Content-Type: application/json' \
  -d '{"entry":[{"changes":[{"value":{"messages":[{"from":"5511999998888","id":"wamid.TESTE","timestamp":"1700000000","text":{"body":"quero um orçamento"}}],"contacts":[{"profile":{"name":"Teste"}}]}}]}]}'
```

## Credenciais e variáveis

Nenhuma credencial está no JSON. Depois do import, cada nó precisa da credencial
da sua conta n8n.

| Fluxo | Credencial no n8n | Variáveis de ambiente |
| :--- | :--- | :--- |
| 01 WhatsApp | Google Sheets OAuth2 | `GOOGLE_SHEET_LEAD_ID`, `GOOGLE_SHEET_LEAD_TAB` |
| 02 Pedido pago | Gmail OAuth2, Slack OAuth2 | `CRM_WEBHOOK_URL`, `SLACK_CHANNEL_ID` |
| 03 Relatório | Google Sheets OAuth2, Gmail OAuth2 | `GOOGLE_SHEET_REPORT_ID`, `ORDERS_API_URL`, `ORDERS_API_TOKEN`, `REPORT_EMAIL` |

`$env` só funciona em n8n self-hosted e com acesso a variável liberado
(`N8N_BLOCK_ENV_ACCESS_IN_NODE=false`). No n8n Cloud não há `$env`: substitua
cada expressão pelo valor fixo ou por uma credencial do nó. Nesse caso o
validador continua aceitando o arquivo, porque ele proíbe apenas segredo
literal — e você vai colocar o valor no nó, não no JSON versionado.

Os nomes das variáveis estão em `.env.example`, com placeholders. O `.env` real
não é versionado (está no `.gitignore`).

Credenciais sugeridas:

- **Google Sheets OAuth2** — escopo `spreadsheets`; a planilha precisa estar
  compartilhada com a conta que autorizou o n8n;
- **Gmail OAuth2** — escopo `gmail.send` basta para os dois fluxos;
- **Slack OAuth2** — escopo `chat:write` e o bot adicionado ao canal.

## Validador

```bash
python -m n8n_flows.validate flows/          # ou: n8n-validate flows/
python -m n8n_flows.validate flows/ --json
```

Saída quando está tudo certo:

```
ok     flows/01-whatsapp-lead-sheets.json
ok     flows/02-pedido-pago-email-crm.json
ok     flows/03-relatorio-diario.json

3 arquivo(s), 0 com erro
```

O que ele checa:

- JSON válido e chaves de topo conhecidas (`name`, `nodes`, `connections`,
  `settings`, `active`, `pinData`, `meta`, `tags`);
- `id` UUID único, `name` único, `type` nativo do n8n, `typeVersion` > 0 e
  `position` numérica;
- toda conexão aponta para nó existente; nenhum nó fora do caminho do gatilho;
- webhook com `path` minúsculo e único, método HTTP válido;
- Schedule Trigger com `rule.interval` e hora dentro de 0..23;
- `settings.timezone` IANA válido;
- expressões `{{ }}` balanceadas e `$node["X"]` apontando para nó existente;
- zero credencial embutida, zero token com prefixo conhecido (`Bearer`, `ghp_`,
  `sk-`, `nvapi-`, `AIza`, `AQ.`) e nenhum campo `password`/`token`/`apiKey` com
  valor literal;
- requisitos de cada fluxo: tipos de nó obrigatórios e ligações obrigatórias
  (por exemplo, fluxo 2 só passa se existir `gmail -> httpRequest -> slack`).

O CI roda `pytest` e o validador em Python 3.11 e 3.12.

## Testes

```bash
pytest -q      # 80 testes
```

Os testes carregam os três JSONs reais e quebram cópias em memória: nó órfão,
conexão para nó inexistente, nome/id duplicado, webhook sem path, path repetido,
schedule sem regra, hora 25, expressão desbalanceada, `$node` inexistente, token
literal, credencial embutida, requisito de tipo/aresta ausente, JSON inválido e
arquivo sem manifesto.

## Erros comuns ao importar

| Sintoma | Causa | Correção |
| :--- | :--- | :--- |
| nó vermelho "Could not find property option" | versão do n8n anterior ao `typeVersion` do nó | atualize o n8n ou reduza `typeVersion` para a versão instalada |
| "Credentials not found" | JSON importado de outra instância | selecione a credencial local em cada nó |
| webhook 404 | workflow inativo | ative o workflow e confira o path |
| webhook 409 | path já usado por outro workflow ativo | use path único; o validador barra path repetido dentro do mesmo arquivo |
| planilha vazia | conta do OAuth2 sem acesso ao arquivo | compartilhe a planilha com a conta que autorizou |
| `$env` retorna vazio | instância com `N8N_BLOCK_ENV_ACCESS_IN_NODE=true` ou Cloud | troque por valor fixo ou credencial |
| relatório com hora errada | fuso do container diferente | `settings.timezone` está em `America/Sao_Paulo`; confirme `GENERIC_TIMEZONE` |
| pedido duplicado no CRM | reenvio do gateway | o fluxo não deduplica; use Error Trigger + idempotência no CRM |

## Limitações

- O CI valida estrutura, não importa em uma instância n8n de verdade (seria
  preciso subir n8n com banco e licença no runner). O import foi conferido à mão
  nas versões de nó declaradas.
- Nenhum fluxo foi executado contra WhatsApp, Gmail, Slack ou CRM reais neste
  repositório. Sem credencial, a automação não funciona.
- O webhook do WhatsApp é só POST. A verificação `hub.challenge` do GET fica no
  repositório `chatbot-whatsapp-cloud`, que trata HMAC e fila.
- Não há deduplicação nem retry explícito nos fluxos: use as configurações de
  retry do nó e um Error Trigger se o volume justificar.
- O fluxo 3 assume que sua API responde `{"orders": [...]}`; outro formato exige
  ajuste no nó Code.
- Fluxos são independentes entre si; não compartilham sub-workflow.

## Estrutura

```
flows/            os três workflows importáveis
n8n_flows/        validador (estrutura, conexões, segredo, requisitos)
tests/            80 testes sobre os JSONs reais
.github/workflows CI com pytest + validador
```

Licença MIT.
