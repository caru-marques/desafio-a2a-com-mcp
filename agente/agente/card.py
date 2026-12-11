"""Agent Card (v1.0) publicado em /.well-known/agent-card.json.

Fase 6: campos exatos conforme exemplos/wire/07-a2a-agent-card.json.
"""

from __future__ import annotations

from typing import Any


def carta_agente(url_a2a: str) -> dict[str, Any]:
    """Agent Card v1.0 com identidade, interface JSON-RPC 1.0 e skill reservar-sala.

    O ``url`` de ``supportedInterfaces`` aponta para o endpoint ``/a2a``;
    ``capabilities`` vem com streaming/push/extendedCard em ``false``, como no
    wire 07.
    """
    return {
        "name": "Central de Salas",
        "description": "Reserva salas de reuniao da Hill Valley Tech.",
        "provider": {
            "organization": "Hill Valley Tech",
            "url": "https://hillvalley.example",
        },
        "version": "1.0.0",
        "supportedInterfaces": [
            {
                "url": url_a2a,
                "protocolBinding": "JSONRPC",
                "protocolVersion": "1.0",
            }
        ],
        "capabilities": {
            "streaming": False,
            "pushNotifications": False,
            "extendedAgentCard": False,
        },
        "defaultInputModes": ["text/plain"],
        "defaultOutputModes": ["text/plain"],
        "skills": [
            {
                "id": "reservar-sala",
                "name": "Reservar sala",
                "description": "Reserva uma sala em um intervalo. Se houver conflito, pergunta qual alternativa usar.",
                "tags": ["salas", "agenda"],
                "inputModes": ["text/plain"],
                "outputModes": ["text/plain"],
                "examples": [
                    "reservar sala=sala-garagem inicio=2026-11-03T14:00:00-03:00 fim=2026-11-03T15:00:00-03:00 responsavel=Marty"
                ],
            }
        ],
    }
