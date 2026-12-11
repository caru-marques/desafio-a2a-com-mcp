# A Ponte: um agente A2A com MCP por dentro

Entrega do desafio **"A Ponte"** — um servidor MCP (Streamable HTTP) que expõe as salas de reunião da Hill Valley Tech, e um agente que é **host MCP por dentro** e **servidor A2A por fora**, costurando o ciclo de MRTR (`input_required` + `requestState`) com o estado da Task A2A.

- **Stack:** Python 3.12, SDK oficial `mcp==2.3.0` (v2, spec `2026-07-28`), `starlette` + `uvicorn` para o A2A.
- **Sem LLM no caminho de execução** — o agente interpreta um pedido fixo e decide por regra, determinístico.
- **Dois processos separados**, sem compartilhar código de negócio.
- **Host MCP:** o agente descobre as tools em runtime (`tools/list`) e lê o resource `politica://uso` para extrair a versão da política usada no artifact.

```
cliente A2A (validador)
        │  JSON-RPC 2.0 sobre HTTP, /a2a, porta 7300
        ▼
  ┌─────────────────────────┐
  │  AGENTE (servidor A2A)  │   interpreta o pedido fixo, decide por regra
  │  host MCP por dentro    │
  └───────────┬─────────────┘
              │  MCP Streamable HTTP, /mcp, porta 7301
              ▼
  ┌─────────────────────────┐
  │  SERVIDOR MCP           │   tools + resource + MRTR (input_required)
  └───────────┬─────────────┘
              │
        dados/ (salas, reservas, política)
```

O coração do desafio é a **ponte**: o `input_required` do MCP (que devolve `requestState`) vira `TASK_STATE_INPUT_REQUIRED` no agente, que guarda o `requestState` por Task e, na continuação, repete o `tools/call` com id JSON-RPC novo.

---

## Como rodar (a partir de um clone limpo)

Pré-requisitos: **Python 3.12** e **[uv](https://docs.astral.sh/uv/)**.

### 1. Gere a chave de integridade do `requestState`

O servidor MCP protege o `requestState` com AES-256-GCM, e a chave vem da variável de ambiente `REQUEST_STATE_SECRET` (nunca do código). Gere uma chave aleatória de 32 bytes e **exporte-a no terminal do servidor**:

```bash
export REQUEST_STATE_SECRET="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
```

> Não comite esse valor — o repositório é público. Use a **mesma** chave ao reiniciar o servidor MCP: é isso que faz um `requestState` continuar válido depois de um restart.

### 2. Suba o servidor MCP (porta 7301)

```bash
cd servidor-mcp
uv sync
uv run servidor-mcp
```

### 3. Suba o agente A2A (porta 7300)

Em **outro terminal** (o agente não precisa do segredo):

```bash
cd agente
uv sync
uv run agente-a2a
```

### 4. Rode o validador

```bash
python3 validador/validar.py --agente http://localhost:7300 --mcp http://localhost:7301
```

> Rode sempre com os dois processos **recém-iniciados**: as reservas criadas por uma execução mudam o resultado da seguinte. Se reiniciar o servidor MCP, mantenha o mesmo `REQUEST_STATE_SECRET`.

---

## Onde a ponte acontece

A ponte é a costura entre o `input_required` do MCP e a pausa da Task A2A. Ela tem dois lados, e os dois vivem no agente.

**1. `input_required` vira `TASK_STATE_INPUT_REQUIRED`** — em [agente/agente/a2a.py](agente/agente/a2a.py#L163-L176), no método `_aplicar_resultado`. Quando o resultado do `tools/call` é um `EscolhaRequerida` (o `InputRequiredResult` que o servidor MCP devolveu no conflito), o agente:

- guarda naquela Task o `requestState`, a chave do `inputRequests` e os argumentos originais;
- extrai os ids das alternativas do `requestedSchema.properties.sala.enum` (ou `const`) — **sem** recalcular nada, porque o agente não conhece o domínio;
- chama `self._store.pausar(...)`, que põe a Task em `TASK_STATE_INPUT_REQUIRED` e escreve exatamente `alternativas: <ids separados por virgula e espaco>`.

O texto da pausa é montado em `_texto_alternativas` ([agente/agente/a2a.py](agente/agente/a2a.py#L197-L200)).

**2. O `requestState` volta ao servidor** — quando chega a continuação `escolha=<valor>`, o método `_continuar_mcp` ([agente/agente/a2a.py](agente/agente/a2a.py#L143-L159)) reúne os dados guardados na Task e chama `ClienteMCP.continuar_reserva` ([agente/agente/mcp_client.py](agente/agente/mcp_client.py#L264-L296)), que reenvia o **mesmo** `tools/call` com id JSON-RPC novo, levando `inputResponses` com a **mesma chave** e o `requestState` ecoado **sem modificação**. O servidor reconstrói o pedido a partir do próprio `requestState` e conclui a reserva.

O ponto central: o agente enxerga o `input_required` **cru**. Ele usa `ClientSession.call_tool(..., allow_input_required=True)`, e não o `Client.call_tool` de alto nível, que dispararia o callback de elicitation e fecharia o ciclo sozinho — a Task nunca pausaria.

---

## Decisões técnicas

**Proteção do `requestState`.** Usei o utilitário pronto do próprio SDK (`mcp==2.3.0`), não um HMAC manual: o `MCPServer` instala o `RequestStateBoundary` (middleware que sela na saída e verifica na entrada de todo resultado `input_required`) e o `RequestStateSecurity` define a política ([servidor-mcp/servidor/request_state.py](servidor-mcp/servidor/request_state.py#L44-L50)). O payload é criptografado com **AES-256-GCM** (chave derivada por HKDF-SHA256 da `REQUEST_STATE_SECRET`), então o cliente não lê o estado, e a expiração viaja num claim `exp` do envelope. Uma adulteração ou um estado expirado é rejeitado com `-32602` ([servidor-mcp/servidor/main.py](servidor-mcp/servidor/main.py#L67-L72)).

**Validade.** O `requestState` vale **10 minutos** (600 s), dentro da janela de 5–30 min exigida. Como a chave vem do ambiente, um retry com `requestState` válido conclui mesmo depois de reiniciar o processo do servidor MCP.

**Estado das Tasks.** Fica **em memória**, num `TaskStore` indexado por id ([agente/agente/task_store.py](agente/agente/task_store.py#L87-L127)). Cada Task guarda também o `requestState`, a chave do `inputRequests` e os args originais para o retry — campos que **nunca** são serializados em `para_dict`, para o `requestState` não vazar em nenhuma resposta A2A.

**Reservas.** Também em memória: o servidor começa com `dados/reservas.json` e acumula as reservas criadas durante a execução ([servidor-mcp/servidor/dados.py](servidor-mcp/servidor/dados.py#L77-L104)). Nenhuma regra depende da data de hoje.

### Nota sobre uma limitação real do SDK

O SDK anuncia a capability de elicitation como `{"form": {}, "url": {}}` — não há parâmetro público para declarar só `form`. Para a capability ser anunciada, o agente registra um callback **defensivo** que nunca responde o MRTR; a chave `url` extra é aceita pelo servidor (a checagem exige `form` presente). Documentado em [agente/agente/mcp_client.py](agente/agente/mcp_client.py#L23-L30).

---

## Saída do validador

Última execução, com os dois processos recém-iniciados (`python3 validador/validar.py --agente http://localhost:7300 --mcp http://localhost:7301`):

```
trace-id desta execucao: 27e4873610a197427727d99868931ac5
procure esse valor no stderr do servidor MCP para conferir a propagacao do traceparent.

PASS 01 tools/list traz as tres tools
PASS 02 toda tool tem inputSchema de objeto
PASS 03 listar_salas devolve structuredContent e o mesmo JSON em texto
PASS 04 _meta sem protocolVersion devolve -32602 e HTTP 400
PASS 05 _meta sem clientCapabilities devolve -32602 e HTTP 400
PASS 06 tool inexistente e recusada, por -32602 ou por isError
PASS 07 resources/read de politica://uso devolve a politica
PASS 08 resources/read de URI inexistente devolve -32602
PASS 09 sala inexistente devolve isError com a mensagem exata
PASS 10 fora da janela devolve isError com a mensagem exata
PASS 11 duracao acima de 2h devolve isError com a mensagem exata
PASS 12 intervalo invertido devolve isError com a mensagem exata
PASS 13 conflito devolve input_required com inputRequests e requestState
PASS 14 a elicitation e form mode e oferece as alternativas na ordem certa
PASS 15 conflito sem a capability elicitation devolve -32021 e HTTP 400
PASS 16 retry com inputResponses e requestState conclui a reserva
PASS 17 requestState adulterado e rejeitado com -32602
PASS 18 argumentos adulterados no retry nao tomam efeito
PASS 19 recusa conclui sem reservar e sem isError
PASS 20 conflito sem alternativa possivel devolve isError com a mensagem exata

PASS 21 agent card responde 200 no well-known com JSON
PASS 22 o card declara a interface JSON-RPC com url e versao 1.0
PASS 23 o card declara a skill reservar-sala
PASS 24 SendMessage com sala livre conclui a Task
PASS 25 o artifact chama reserva e traz a versao da politica
PASS 26 GetTask devolve id, contextId e estado corrente
PASS 27 SendMessage com sala ocupada pausa a Task
PASS 28 a Task pausada lista as alternativas na ordem certa
PASS 29 escolha fora do enum mantem a Task pausada
PASS 30 a continuacao conclui a Task na sala escolhida
PASS 31 SendMessage em Task terminal e recusado
PASS 32 a recusa termina a Task em CANCELED
PASS 33 duas Tasks pausadas ao mesmo tempo concluem cada uma com a sua reserva
PASS 34 nenhuma resposta A2A carrega o requestState
PASS 35 sala inexistente termina a Task em FAILED com a mensagem da tool
PASS 36 o agente e deterministico: o mesmo pedido produz a mesma pausa

resumo: 36 passaram, 0 falharam, de 36 verificacoes
```

---

## Estrutura do repositório

```
.
├── README.md               (este arquivo)
├── dados/                  (não alterar)
├── validador/              (não alterar)
├── exemplos/               (não alterar)
├── servidor-mcp/           (servidor MCP: tools + resource + MRTR)
│   └── servidor/
│       ├── main.py         (Streamable HTTP na 7301, tools e resource)
│       ├── dados.py        (lê dados/ e guarda reservas em memória)
│       ├── regras.py       (validações + alternativas + mensagens exatas)
│       └── request_state.py (política de integridade do requestState)
└── agente/                 (agente A2A + host MCP)
    └── agente/
        ├── main.py         (HTTP na 7300: card + /a2a)
        ├── card.py         (Agent Card v1.0)
        ├── a2a.py          (SendMessage/GetTask + a ponte)
        ├── task_store.py   (estado das Tasks em memória)
        └── mcp_client.py   (host MCP: tools/list, resources/read, tools/call)
```
