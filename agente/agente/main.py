"""Entrypoint do agente A2A: JSON-RPC em /a2a e card em /.well-known/, porta 7300.

Fase 6: subir o servidor HTTP (Starlette + uvicorn), publicar o Agent Card no
well-known e rotear SendMessage/GetTask para o ServidorA2A, propagando o
``traceparent`` do header A2A para os requests MCP daquela Task (item 5.5).
"""

from __future__ import annotations

import json
import os
from contextlib import asynccontextmanager

from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

from . import card
from .a2a import ServidorA2A, _erro_jsonrpc
from .mcp_client import ClienteMCP

HOST = os.environ.get("A2A_HOST", "127.0.0.1")
PORTA = int(os.environ.get("A2A_PORT", "7300"))
MCP_URL = os.environ.get("MCP_URL", "http://127.0.0.1:7301/mcp")


def _app() -> Starlette:
    @asynccontextmanager
    async def lifespan(app: Starlette):
        async with ClienteMCP(MCP_URL) as cliente:
            app.state.a2a = ServidorA2A(cliente)
            yield

    async def agent_card(request) -> JSONResponse:
        return JSONResponse(card.carta_agente(f"http://{HOST}:{PORTA}/a2a"))

    async def a2a(request) -> JSONResponse:
        try:
            corpo = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JSONResponse(_erro_jsonrpc(None, -32700, "Parse error"), status_code=400)
        if not isinstance(corpo, dict):
            return JSONResponse(_erro_jsonrpc(None, -32600, "Request invalido"), status_code=400)
        traceparent = request.headers.get("traceparent")
        resposta = await request.app.state.a2a.handle(corpo, traceparent)
        return JSONResponse(resposta)

    return Starlette(
        routes=[
            Route("/.well-known/agent-card.json", agent_card, methods=["GET"]),
            Route("/a2a", a2a, methods=["POST"]),
        ],
        lifespan=lifespan,
    )


app = _app()


def main() -> None:
    import uvicorn

    uvicorn.run(app, host=HOST, port=PORTA)


if __name__ == "__main__":
    main()
