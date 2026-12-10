# Plano de Implementação — A Ponte (A2A + MCP)

> Plano de trabalho para a entrega do desafio. Cada item é um checkbox para acompanhar a evolução.
> Stack escolhida: **Python 3.10+ com o SDK oficial `mcp` (v2, spec 2026-07-28)**.

---

## Resumo da arquitetura

Dois processos separados, sem compartilhar código de negócio:

```
cliente A2A (validador)
        │  JSON-RPC 2.0 sobre HTTP, /a2a, porta 7300
        ▼
  ┌─────────────────────────┐
  │  AGENTE (servidor A2A)  │   interpreta pedido fixo, decide por regra (sem LLM)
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

> Fonte única de verdade do contrato: `exemplos/wire/` (11 pares request/response) e `validador/validar.py` (36 verificações). **Leia os dois inteiros antes de codar.**

---

## Stack e ferramentas

- [x] **0.1** Fixar a stack: Python 3.12 (`.python-version`), SDK `mcp==2.3.0` (v2, spec `2026-07-28`), travado no `pyproject.toml` + `uv.lock`.
- [x] **0.2** Runner: `uv` (venvs criados com Python 3.12.13; `uv.lock` gerado nos dois pacotes).
- [x] **0.3** Servidor MCP: transporte **Streamable HTTP** do SDK (`mcp==2.3.0`), endpoint `/mcp` na porta `7301` (implementação na Fase 2).
- [x] **0.4** Agente: **client** MCP do SDK + `starlette==1.10.0`/`uvicorn==0.56.0` para o A2A na `7300` (implementação nas Fases 5–7). Zero import de domínio do servidor.

---

## Fase 1 — Preparação e estrutura

- [x] **1.1** Fork + clone: `origin` → `github.com/caru-marques/desafio-a2a-com-mcp`, branch `main`.
- [x] **1.2** `dados/`, `validador/` e `exemplos/` intactos (git status limpo).
- [x] **1.3** Estrutura criada em `servidor-mcp/` e `agente/` (`pyproject.toml` + pacotes `servidor/` e `agente/` com esqueletos).
- [x] **1.4** Chave gerada (32 bytes / 64 hex) e comando documentado; valor fora do repo (documentação final no README, Fase 8).
- [x] **1.5** `REQUEST_STATE_SECRET` lido do ambiente via `request_state.obter_secret()` (valida ≥32 bytes; verificado 64 bytes).
- [x] **1.6** `.env` já no `.gitignore`; `.env.example` substituído por documentação no README (o padrão `.env*` é bloqueado pela regra de deny deste repo).

### Estrutura alvo sugerida

```
.
├── README.md               (substituído no final)
├── PLANO.md                (este arquivo)
├── dados/                  (não alterar)
├── validador/              (não alterar)
├── exemplos/               (não alterar)
├── servidor-mcp/
│   ├── pyproject.toml
│   └── servidor/
│       ├── __init__.py
│       ├── main.py         (sobe Streamable HTTP na 7301)
│       ├── dados.py        (lê dados/salas.json, reservas.json, politica-de-uso.md)
│       ├── regras.py       (validações + cálculo de alternativas)
│       └── request_state.py (HMAC/AEAD do requestState)
└── agente/
    ├── pyproject.toml
    └── agente/
        ├── __init__.py
        ├── main.py         (sobe A2A na 7300)
        ├── card.py         (Agent Card)
        ├── a2a.py          (JSON-RPC SendMessage/GetTask)
        ├── task_store.py   (estado das Tasks em memória)
        └── mcp_client.py   (host MCP: tools/list, resources/read, tools/call)
```

---

## Fase 2 — Servidor MCP: base de protocolo

> Cobre verificações 1–8 do validador (descoberta, `_meta`, schemas, erros de protocolo, resource).

- [x] **2.1** Subir servidor Streamable HTTP no endpoint `/mcp`, porta `7301`, declarando capabilities `tools` e `resources`.
- [x] **2.2** Rejeitar request sem `io.modelcontextprotocol/protocolVersion` **ou** sem `io.modelcontextprotocol/clientCapabilities` no `_meta` com `-32602` e HTTP `400` — sem inferir nada de request anterior (sem sessão).
- [x] **2.3** Registrar em **stderr** cada request: no mínimo método, id e valor de `traceparent` quando presente no `_meta` (usar stderr, nunca logging depreciado).
- [x] **2.4** Validar que headers espelhados do transporte batem com o corpo (`MCP-Protocol-Version`, `Mcp-Method`, `Mcp-Name` em `tools/call`/`resources/read`); mismatch → `-32020` (o transporte Streamable HTTP do SDK normalmente já faz isso — conferir).
- [x] **2.5** Registrar `serverInfo` no `_meta` das respostas (ex.: `central-de-salas` v`1.0.0`), como nos exemplos wire.

### Tools (3, todas com `inputSchema` JSON Schema válido)

- [x] **2.6** `listar_salas` — sem parâmetros; devolve `structuredContent` conforme `outputSchema` declarado (objeto com `salas: [SalaOut]`) **e** o mesmo JSON serializado num bloco de texto (`json.loads(texto) == structuredContent` — checagem 3).
- [x] **2.7** `consultar_disponibilidade` — `{sala, inicio, fim}`; devolve `{sala, livre, conflitos}`; aplica as **mesmas** validações da reserva.
- [x] **2.8** `reservar_sala` — `{sala, inicio, fim, responsavel}`; caminho feliz cria a reserva.

### Resource

- [x] **2.9** Resource `politica://uso` devolve o conteúdo de `dados/politica-de-uso.md` com `mimeType: text/markdown`.
- [x] **2.10** `resources/read` de URI inexistente → `-32602` (proibido devolver `contents` vazio).

---

## Fase 3 — Regras de negócio e mensagens de erro

> Mensagens exatas são a fonte única de verdade (o validador faz `in` no texto do resultado; prefixo `Error executing tool ...:` é tolerado).

- [ ] **3.1** Sala inexistente → `isError: true`, mensagem `Sala inexistente: <id informado>`.
- [ ] **3.2** Início ou fim fora de 08:00–20:00 (São Paulo, `-03:00`) → `Fora da janela de uso: a politica permite reservas entre 08:00 e 20:00`.
- [ ] **3.3** Duração > 2h → `Duracao acima do limite: a politica permite no maximo 2 horas`.
- [ ] **3.4** `fim <= inicio` → `Intervalo invalido: fim deve ser posterior a inicio`.
- [ ] **3.5** Conflito sem alternativa possível → `Sem alternativas disponiveis no intervalo` (isError, sem elicitation).
- [ ] **3.6** Tool inexistente é recusada (aceito `-32602` ou `isError: true`).

### Regra de alternativas (já fechada, não interpretar)

- [ ] **3.7** Salas livres no intervalo com `capacidade >= capacidade da sala pedida`; no máximo 3; ordenadas por capacidade crescente; empate por `id` alfabético.
- [ ] **3.8** Reservar no passado é permitido (nenhuma regra depende da data de hoje).

---

## Fase 4 — MRTR na reserva (o coração do servidor)

> Cobre verificações 13–20 do validador.

- [ ] **4.1** Conflito → resposta `resultType: input_required` com `inputRequests` (mapa de **uma** entrada, chave gerada pelo servidor) cujo valor é `elicitation/create` em `mode: form`.
- [ ] **4.2** `requestedSchema` plano, propriedade `sala` (string) restrita às alternativas: `enum` com 2+ alternativas, ou `const` com 1 (ambos aceitos). Preservar a ordem da regra 3.7.
- [ ] **4.3** `requestState` opaco presente na resposta, **protegido por integridade** (HMAC ou AEAD) com **expiração entre 5 e 30 min**.
- [ ] **4.4** `requestState` carrega **tudo** para reconstruir o pedido (args originais selados + expiração). Servidor não guarda nada em memória entre o `input_required` e o retry.
- [ ] **4.5** No retry: ler `inputResponses` e `requestState` de dentro de `params`; reconstruir o pedido a partir do **próprio** `requestState`.
- [ ] **4.6** `requestState` adulterado ou expirado → `-32602` (assinatura inválida ou expiração vencida detectadas).
- [ ] **4.7** Args divergentes no retry não tomam efeito (rejeitar o estado **ou** usar os valores selados — os dois caminhos aceitos).
- [ ] **4.8** `action: decline` ou `cancel` → `complete`, `isError` ausente/false, `structuredContent` com `reservado: false` + `motivo`.
- [ ] **4.9** Cliente que **não** declarou elicitation em form mode (e o caminho exige elicitation) → `-32021` com `data.requiredCapabilities` e HTTP `400`. *(Dica do enunciado: usar o mecanismo de elicitation do SDK faz essa checagem de capability surgir de graça.)*
- [ ] **4.10** **Investigar no SDK**: utilitário pronto de proteção de `requestState` (HMAC/AEAD). Se não existir no Python, implementar com `hmac` + `secrets.compare_digest` e expiração embutida no payload.
- [ ] **4.11** Confirmar que um retry com `requestState` válido conclui **mesmo após reiniciar** o processo do servidor (segredo vem do env, não do código).

> ⚠️ Armadilha nº 1 do enunciado: MRTR **não é callback**. O servidor não chama o cliente; ele termina a resposta pedindo informação e o cliente volta com request novo. Procurar `input_required` no SDK, não uma pergunta síncrona.
> ⚠️ Armadilha nº 2: o id JSON-RPC do retry precisa ser **diferente** do request inicial.

---

## Fase 5 — Agente como host MCP (por dentro)

- [ ] **5.1** Descoberta em runtime: chamar `tools/list` **antes** do primeiro `tools/call` (nunca lista fixa no código).
- [ ] **5.2** Ler o resource `politica://uso` e extrair a versão da primeira linha (`versao: ...`).
- [ ] **5.3** Todo request MCP do agente carrega `_meta` com `protocolVersion` + `clientCapabilities: {"elicitation": {"form": {}}}`.
- [ ] **5.4** Todo request MCP do agente carrega os headers espelhados (`MCP-Protocol-Version`, `Mcp-Method`, e `Mcp-Name` em `tools/call`/`resources/read`).
- [ ] **5.5** Propagação de trace: quando o cliente A2A mandar header `traceparent`, o agente propaga o **mesmo trace-id** no `traceparent` dentro do `_meta` de todos os requests MCP daquela Task (span-id pode ser novo, trace-id não).
- [ ] **5.6** **Investigar no SDK**: como injetar `traceparent` (e `_meta` completo) por request no `ClientSession` do Python (pode exigir wrapper no transporte ou parâmetro de meta).
- [ ] **5.7** Erro de execução da tool (`isError: true`) vira `TASK_STATE_FAILED` com a mensagem exata no histórico da Task.
- [ ] **5.8** O agente **enxerga o `input_required` cru** (sem callback de elicitation que responderia sozinho e fecharia o ciclo sem pausar a Task).

---

## Fase 6 — Agente como servidor A2A (por fora)

- [ ] **6.1** `GET /.well-known/agent-card.json` → 200 com card na forma **v1.0** (campos exatos em `exemplos/wire/07-a2a-agent-card.json`).
- [ ] **6.2** Card declara identidade, `supportedInterfaces[]` com `url` do endpoint, `protocolBinding: JSONRPC`, `protocolVersion: 1.0`, `capabilities`, e skill de `id: reservar-sala`.
- [ ] **6.3** Endpoint `/a2a` (JSON-RPC 2.0) aceita `SendMessage` e `GetTask`.
- [ ] **6.4** `SendMessage` sem `taskId` abre Task nova com `id` e `contextId` próprios.
- [ ] **6.5** Máquina de estados: `TASK_STATE_SUBMITTED` → `TASK_STATE_WORKING` → terminal. `GetTask` reflete o estado corrente a qualquer momento.
- [ ] **6.6** Sucesso → artifact `name: reserva` com JSON contendo `reserva`, `sala`, `inicio`, `fim`, `responsavel` e `politica` (versão lida do resource).
- [ ] **6.7** Estado terminal é definitivo: `SendMessage` referenciando Task `COMPLETED`/`CANCELED`/`FAILED` é recusado com erro JSON-RPC.
- [ ] **6.8** Parsing do pedido fixo: `reservar sala=<id> inicio=<iso8601> fim=<iso8601> responsavel=<nome>` (não é linguagem natural).

---

## Fase 7 — A ponte (o que será avaliado)

- [ ] **7.1** Ao receber `input_required`, agente põe a Task em `TASK_STATE_INPUT_REQUIRED` e devolve como texto da Task exatamente `alternativas: <ids separados por virgula e espaco>` (mesma ordem do `enum` da elicitation; sem prefixo/saudação — o avaliador compara byte a byte).
- [ ] **7.2** Extrair os ids do `requestedSchema.properties.sala.enum` (ou `const`) da elicitation — **sem** recalcular alternativas no agente (o agente não conhece domínio).
- [ ] **7.3** Guardar o `requestState` recebido **associado àquela Task**, nunca exposto no card, artifact ou mensagem A2A.
- [ ] **7.4** Guardar também o `inputRequests` key e os args originais por Task, para o retry.
- [ ] **7.5** Continuação `escolha=<valor>` com `taskId`: repetir `tools/call` original com **id JSON-RPC novo**, levando `inputResponses` com a **mesma chave** e o `requestState` ecoado sem modificação.
- [ ] **7.6** `escolha=<id válido>` → `action: accept` + `content: {sala: <id>}` → Task `TASK_STATE_COMPLETED` com o artifact.
- [ ] **7.7** `escolha=recusar` → `action: decline` → Task `TASK_STATE_CANCELED`.
- [ ] **7.8** `escolha` fora do `enum` → Task permanece `TASK_STATE_INPUT_REQUIRED` e repete a linha de alternativas.
- [ ] **7.9** Estado pausado é **por Task**: duas Tasks em conflito pausadas ao mesmo tempo terminam cada uma com a sua reserva, sem trocar de `requestState`.
- [ ] **7.10** Garantir que `requestState` não aparece em **nenhuma** resposta A2A (o validador varre todas as respostas do agente).

---

## Fase 8 — README, validação e entrega

- [ ] **8.1** Rodar o validador com os dois processos recém-iniciados e corrigir até **exit code 0**:
      `python3 validador/validar.py --agente http://localhost:7300 --mcp http://localhost:7301`
- [ ] **8.2** Conferir no stderr do servidor o `tools/list` anterior ao primeiro `tools/call` e o `traceparent` com o trace-id impresso pelo validador.
- [ ] **8.3** Conferir no stderr o par de `tools/call` da reserva que passou pela pausa: id do retry **diferente** do id inicial.
- [ ] **8.4** Teste manual do fluxo completo (passos 7–13 do "Fluxo do avaliador"): conflito → pausa → retomada → `GetTask` → recusa → sala inexistente → `requestState` adulterado → retry após reinício → `-32021` sem capability.
- [ ] **8.5** Escrever o `README.md` final com as **4 seções obrigatórias**:
      (a) como rodar os dois processos e o validador a partir de clone limpo;
      (b) onde a ponte acontece (ponto do código em que `input_required` vira `TASK_STATE_INPUT_REQUIRED`, e onde o `requestState` volta ao servidor);
      (c) decisões técnicas (proteção do `requestState`, validade, onde guarda o estado das Tasks);
      (d) saída completa da última execução do validador em bloco de código.
- [ ] **8.6** Teste "do zero": matar os processos, clonar o próprio fork em pasta limpa, seguir **só** o README e percorrer os Critérios de Aceite item a item.
- [ ] **8.7** Confirmar determinismo (mesmo pedido duas vezes → mesmo resultado; sem SDK de LLM no `pyproject.toml`).
- [ ] **8.8** Push na branch `main` do fork e entrega do link.

---

## Mapa validador → requisito (para rastrear)

| Checks | Área | O que cobrem |
|---|---|---|
| 1–3 | MCP descoberta | 3 tools, `inputSchema` object, `listar_salas` structuredContent == texto |
| 4–5 | MCP `_meta` | sem `protocolVersion` / `clientCapabilities` → `-32602` + HTTP 400 |
| 6 | MCP erros | tool inexistente recusada |
| 7–8 | MCP resource | `politica://uso` ok; URI inexistente → `-32602` |
| 9–12 | MCP negócio | sala/janela/duração/intervalo com mensagens exatas |
| 13–14 | MRTR | `input_required` + form mode + enum na ordem |
| 15 | MRTR | sem capability elicitation → `-32021` + `requiredCapabilities` + HTTP 400 |
| 16 | MRTR | retry com `inputResponses` + `requestState` conclui |
| 17 | MRTR | `requestState` adulterado → `-32602` |
| 18 | MRTR | args adulterados no retry não tomam efeito |
| 19 | MRTR | `decline` → complete sem reservar, `reservado: false` |
| 20 | MRTR | conflito sem alternativa → `isError` + mensagem exata |
| 21–23 | A2A | Agent Card 200, interface JSON-RPC 1.0, skill `reservar-sala` |
| 24–26 | A2A | sala livre → `COMPLETED`; artifact `reserva` com `politica`; `GetTask` id/contextId/estado |
| 27–28 | A2A/ponte | sala ocupada → `INPUT_REQUIRED`; linha `alternativas:` na ordem |
| 29–32 | Ponte | escolha fora do enum mantém pausa; continuação conclui; terminal recusado; recusa → `CANCELED` |
| 33 | Ponte | duas Tasks pausadas ao mesmo tempo não trocam `requestState` |
| 34 | Ponte | `requestState` não vaza em resposta A2A |
| 35 | Ponte | sala inexistente → `FAILED` com mensagem exata |
| 36 | Ponte | determinismo (mesmo pedido → mesma pausa) |

---

## Riscos e pontos de atenção

1. **MRTR como callback** — o erro mais caro. Não há canal de volta; o servidor termina a resposta pedindo info.
2. **id do retry repetido** — a spec exige id novo; reusar funciona em alguns SDKs e quebra na verificação.
3. **`requestState` sem integridade** — trocar um caractere precisa ser detectado (`-32602`), nunca processado nem explodir com 500.
4. **Callback de elicitation no cliente** — se o agente usar callback, responde sozinho e a Task nunca pausa. O agente precisa ver o `input_required` cru.
5. **Capability de elicitation** — o que se declara é `{"elicitation": {"form": {}}}` (form mode), não elicitation genérica.
6. **Vazamento de `requestState`** — nunca no card, artifact ou mensagem A2A.
7. **Determinismo** — zero LLM no caminho de execução; mesmo pedido, mesmo resultado.
8. **Limitação real de SDK** — se encontrar, documente no README com evidência, em vez de reescrever o protocolo.
