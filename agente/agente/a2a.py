"""Binding JSON-RPC 2.0 sobre HTTP: SendMessage e GetTask.

Fase 6: maquina de estados da Task (SUBMITTED -> WORKING -> terminal), parsing do
pedido fixo ``reservar sala=... inicio=... fim=... responsavel=...`` e construcao
do artifact ``reserva`` no sucesso.

Fase 7 (ponte): ao receber ``input_required`` do MCP, pausa a Task em
``TASK_STATE_INPUT_REQUIRED`` com a linha exata ``alternativas: ...`` (mesma ordem
do enum da elicitation); guarda o ``requestState`` por Task; na continuacao
``escolha=<valor>`` repete o ``tools/call`` com id JSON-RPC novo levando o
``requestState`` ecoado sem modificacao.
"""

from __future__ import annotations

import json
import re
import secrets
from typing import Any

from .mcp_client import ClienteMCP, EscolhaRequerida, ReservaFalhou, SalaReservada
from .task_store import ESTADO_WORKING, Task, TaskStore

# Pedido fixo (nao e linguagem natural): item 6.8.
_PEDIDO = re.compile(
    r"^reservar\s+sala=(?P<sala>\S+)\s+inicio=(?P<inicio>\S+)\s+fim=(?P<fim>\S+)\s+responsavel=(?P<responsavel>\S+)$"
)

# Continuacao da ponte: ``escolha=<valor>`` (valor = sala alternativa ou "recusar").
_PREFIXO_ESCOLHA = "escolha="


def _para_dict(valor: Any) -> dict[str, Any]:
    """Normaliza um valor (modelo pydantic ou dict) para dict."""
    if isinstance(valor, dict):
        return valor
    dump = getattr(valor, "model_dump", None)
    if callable(dump):
        return dump(by_alias=True, mode="json")
    return {}


def parse_pedido(texto: str) -> dict[str, str] | None:
    """Extrai sala/inicio/fim/responsavel do pedido fixo (item 6.8)."""
    m = _PEDIDO.match(texto.strip())
    return m.groupdict() if m else None


def parse_escolha(texto: str) -> str | None:
    """Extrai o valor de ``escolha=<valor>``, ou None se nao for uma escolha."""
    t = texto.strip()
    if not t.startswith(_PREFIXO_ESCOLHA):
        return None
    valor = t[len(_PREFIXO_ESCOLHA):].strip()
    return valor or None


def _erro_jsonrpc(rid: Any, codigo: int, mensagem: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": codigo, "message": mensagem}}


def _resposta_jsonrpc(rid: Any, task: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rid, "result": {"task": task}}


class ServidorA2A:
    """Logica do servidor A2A: interpreta SendMessage/GetTask e dirige a Task."""

    def __init__(self, cliente: ClienteMCP) -> None:
        self._cliente = cliente
        self._store = TaskStore()

    async def handle(self, corpo: dict[str, Any], traceparent: str | None) -> dict[str, Any]:
        metodo = corpo.get("method")
        rid = corpo.get("id")
        params = corpo.get("params") or {}
        if metodo == "SendMessage":
            return await self._send_message(rid, params, traceparent)
        if metodo == "GetTask":
            return self._get_task(rid, params)
        return _erro_jsonrpc(rid, -32601, f"metodo desconhecido: {metodo}")

    # --- SendMessage -------------------------------------------------------

    async def _send_message(self, rid: Any, params: dict[str, Any], traceparent: str | None) -> dict[str, Any]:
        mensagem = params.get("message") or {}
        texto = " ".join(p.get("text", "") for p in mensagem.get("parts", []))
        message_id = mensagem.get("messageId") or f"msg-{secrets.token_hex(6)}"
        task_id = mensagem.get("taskId")

        if task_id:
            task = self._store.obter(task_id)
            if task is None:
                return _erro_jsonrpc(rid, -32602, f"Task inexistente: {task_id}")
            if task.terminada():
                # Item 6.7: estado terminal e definitivo.
                return _erro_jsonrpc(rid, -32602, f"Task {task.id} ja esta em estado terminal ({task.estado})")
            return await self._continuar(rid, task, texto, message_id, traceparent)

        return await self._nova(rid, texto, message_id, traceparent)

    async def _nova(self, rid: Any, texto: str, message_id: str, traceparent: str | None) -> dict[str, Any]:
        task = self._store.criar()  # SUBMITTED, com id e contextId proprios (item 6.4).
        self._store.mensagem_usuario(task, message_id, texto, task_id=None)

        pedido = parse_pedido(texto)
        if pedido is None:
            self._store.falhar(task, "Pedido invalido: use 'reservar sala=<id> inicio=<iso8601> fim=<iso8601> responsavel=<nome>'")
            return _resposta_jsonrpc(rid, task.para_dict())

        task.estado = ESTADO_WORKING
        resultado = await self._cliente.reservar_sala(
            pedido["sala"], pedido["inicio"], pedido["fim"], pedido["responsavel"],
            traceparent=traceparent,
        )
        self._aplicar_resultado(task, resultado, pedido)
        return _resposta_jsonrpc(rid, task.para_dict())

    async def _continuar(self, rid: Any, task: Task, texto: str, message_id: str, traceparent: str | None) -> dict[str, Any]:
        self._store.mensagem_usuario(task, message_id, texto, task_id=task.id)
        escolha = parse_escolha(texto)

        # Fora do formato escolha= ou escolha fora do enum: mantem a pausa e
        # repete a linha de alternativas (item 7.8).
        if escolha is None or (escolha != "recusar" and escolha not in task.alternativas):
            self._store.pausar(task, self._texto_alternativas(task))
            return _resposta_jsonrpc(rid, task.para_dict())

        if escolha == "recusar":
            # Item 7.7: decline encerra a Task em CANCELED.
            resultado = await self._continuar_mcp(task, "decline", traceparent=traceparent)
            if isinstance(resultado, ReservaFalhou):
                self._store.falhar(task, resultado.mensagem)
            else:
                self._store.cancelar(task, "Reserva recusada.")
            return _resposta_jsonrpc(rid, task.para_dict())

        # Item 7.6: accept com a sala escolhida conclui a reserva.
        resultado = await self._continuar_mcp(task, "accept", sala_escolhida=escolha, traceparent=traceparent)
        self._aplicar_resultado(task, resultado, task.args or {})
        return _resposta_jsonrpc(rid, task.para_dict())

    async def _continuar_mcp(
        self,
        task: Task,
        acao: str,
        *,
        sala_escolhida: str | None = None,
        traceparent: str | None,
    ) -> Any:
        assert task.args is not None and task.input_requests_key is not None and task.request_state is not None
        return await self._cliente.continuar_reserva(
            task.args["sala"], task.args["inicio"], task.args["fim"], task.args["responsavel"],
            chave=task.input_requests_key,
            request_state=task.request_state,
            acao=acao,
            sala_escolhida=sala_escolhida,
            traceparent=traceparent,
        )

    # --- Transicao de estado a partir do resultado MCP ----------------------

    def _aplicar_resultado(self, task: Task, resultado: Any, pedido: dict[str, str]) -> None:
        if isinstance(resultado, SalaReservada):
            self._concluir_reserva(task, _para_dict(resultado.dados))
        elif isinstance(resultado, EscolhaRequerida):
            # Ponte: guarda o necessario para o retry e pausa a Task.
            task.request_state = resultado.request_state
            task.input_requests_key = resultado.chave
            task.args = dict(pedido)
            task.alternativas = list(resultado.alternativas)
            self._store.pausar(task, self._texto_alternativas(task))
        elif isinstance(resultado, ReservaFalhou):
            self._store.falhar(task, resultado.mensagem)
        else:  # pragma: no cover - defesa
            self._store.falhar(task, "Resposta inesperada do servidor MCP")

    def _concluir_reserva(self, task: Task, dados: dict[str, Any]) -> None:
        # Item 6.6: artifact ``reserva`` com as 6 chaves do wire 10.
        artifact = {
            "artifactId": f"art-{secrets.token_hex(6)}",
            "name": "reserva",
            "parts": [{
                "text": json.dumps({
                    "reserva": dados.get("reserva"),
                    "sala": dados.get("sala"),
                    "inicio": dados.get("inicio"),
                    "fim": dados.get("fim"),
                    "responsavel": dados.get("responsavel"),
                    # Item 5.2: a versão vem do resource que o agente leu
                    # (não do structuredContent devolvido pelo servidor).
                    "politica": self._cliente.versao_politica_lida or dados.get("politica"),
                })
            }],
        }
        texto = f"Reserva {dados.get('reserva')} confirmada na {dados.get('sala')}."
        self._store.completar(task, texto, artifact)

    @staticmethod
    def _texto_alternativas(task: Task) -> str:
        # Item 7.1: exatamente ``alternativas: <ids separados por virgula e espaco>``.
        return "alternativas: " + ", ".join(task.alternativas)

    # --- GetTask -----------------------------------------------------------

    def _get_task(self, rid: Any, params: dict[str, Any]) -> dict[str, Any]:
        task_id = params.get("id")
        task = self._store.obter(task_id)
        if task is None:
            return _erro_jsonrpc(rid, -32602, f"Task inexistente: {task_id}")
        return _resposta_jsonrpc(rid, task.para_dict())
