"""Estado das Tasks em memoria (id, contextId, estado, historico, artifact).

Fase 6: a maquina de estados da Task (SUBMITTED -> WORKING -> terminal) e a
serializacao para o formato A2A v1.0.

Fase 7 (ponte): tambem guarda por Task o requestState, a chave do inputRequests
e os argumentos originais para o retry. Esses campos nunca sao serializados no
``para_dict`` (o validador varre todas as respostas A2A atras do requestState).
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from typing import Any

ESTADO_SUBMITTED = "TASK_STATE_SUBMITTED"
ESTADO_WORKING = "TASK_STATE_WORKING"
ESTADO_INPUT_REQUIRED = "TASK_STATE_INPUT_REQUIRED"
ESTADO_COMPLETED = "TASK_STATE_COMPLETED"
ESTADO_CANCELED = "TASK_STATE_CANCELED"
ESTADO_FAILED = "TASK_STATE_FAILED"

ESTADOS_TERMINAIS = {ESTADO_COMPLETED, ESTADO_CANCELED, ESTADO_FAILED}


def _token(prefixo: str) -> str:
    """Id opaco no formato dos exemplos wire (``<prefixo>-<12 hex>``)."""
    return f"{prefixo}-{secrets.token_hex(6)}"


def _mensagem(
    message_id: str,
    role: str,
    texto: str,
    *,
    task_id: str | None = None,
    context_id: str | None = None,
) -> dict[str, Any]:
    """Monta uma mensagem A2A v1.0 (``parts`` com um bloco de texto)."""
    msg: dict[str, Any] = {"messageId": message_id, "role": role, "parts": [{"text": texto}]}
    if task_id is not None:
        msg["taskId"] = task_id
    if context_id is not None:
        msg["contextId"] = context_id
    return msg


@dataclass
class Task:
    """Uma Task A2A com historico, artifact e o estado da ponte (Fase 7)."""

    id: str
    context_id: str
    estado: str = ESTADO_SUBMITTED
    historico: list[dict[str, Any]] = field(default_factory=list)
    artifacts: list[dict[str, Any]] = field(default_factory=list)
    mensagem_status: dict[str, Any] | None = None

    # Ponte (Fase 7): estado opaco do MCP + o necessario para o retry. Guardados
    # por Task, jamais expostos ao cliente A2A.
    request_state: str | None = None
    input_requests_key: str | None = None
    args: dict[str, str] | None = None
    alternativas: list[str] = field(default_factory=list)

    def terminada(self) -> bool:
        return self.estado in ESTADOS_TERMINAIS

    def pausada(self) -> bool:
        return self.estado == ESTADO_INPUT_REQUIRED

    def para_dict(self) -> dict[str, Any]:
        """Serializa a Task para o wire A2A v1.0 (sem o requestState)."""
        status: dict[str, Any] = {"state": self.estado}
        if self.mensagem_status is not None:
            status["message"] = self.mensagem_status
        return {
            "id": self.id,
            "contextId": self.context_id,
            "status": status,
            "history": list(self.historico),
            "artifacts": list(self.artifacts),
        }


class TaskStore:
    """Guarda as Tasks em memoria, indexadas por id."""

    def __init__(self) -> None:
        self._tasks: dict[str, Task] = {}

    def criar(self) -> Task:
        task = Task(id=_token("task"), context_id=_token("ctx"))
        self._tasks[task.id] = task
        return task

    def obter(self, task_id: str) -> Task | None:
        return self._tasks.get(task_id)

    def mensagem_usuario(self, task: Task, message_id: str, texto: str, *, task_id: str | None) -> None:
        """Acrescenta uma mensagem do usuario ao historico (com taskId so na continuacao)."""
        task.historico.append(_mensagem(message_id, "ROLE_USER", texto, task_id=task_id))

    def mensagem_agente(self, task: Task, texto: str) -> dict[str, Any]:
        """Acrescenta a mensagem do agente e a registra como ``status.message``."""
        msg = _mensagem(_token("msg"), "ROLE_AGENT", texto, task_id=task.id, context_id=task.context_id)
        task.historico.append(msg)
        task.mensagem_status = msg
        return msg

    def completar(self, task: Task, texto: str, artifact: dict[str, Any]) -> None:
        self.mensagem_agente(task, texto)
        task.artifacts.append(artifact)
        task.estado = ESTADO_COMPLETED

    def pausar(self, task: Task, texto: str) -> None:
        self.mensagem_agente(task, texto)
        task.estado = ESTADO_INPUT_REQUIRED

    def cancelar(self, task: Task, texto: str) -> None:
        self.mensagem_agente(task, texto)
        task.estado = ESTADO_CANCELED

    def falhar(self, task: Task, texto: str) -> None:
        self.mensagem_agente(task, texto)
        task.estado = ESTADO_FAILED
