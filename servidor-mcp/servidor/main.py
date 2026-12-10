"""Entrypoint do servidor MCP: Streamable HTTP no endpoint /mcp, porta 7301.

Fase 2: subir o transporte Streamable HTTP do SDK (mcp==2.3.0), declarar as
capabilities de tools e resources, e registrar as tres tools (listar_salas,
consultar_disponibilidade, reservar_sala) + o resource politica://uso.

Notas de protocolo (cobertas pelo SDK, conferidas no validador):
  - sem `io.modelcontextprotocol/protocolVersion` ou sem
    `io.modelcontextprotocol/clientCapabilities` no `_meta` -> -32602 + HTTP 400
    (classificador `classify_inbound_request` do transporte);
  - headers espelhados que divergem do corpo -> -32020;
  - `io.modelcontextprotocol/serverInfo` e carimbado em todo result 2026-07-28.
"""

from __future__ import annotations

import sys
from collections.abc import Awaitable, Callable
from typing import Any

from mcp.server.mcpserver import MCPServer

from . import dados, regras

HOST = "127.0.0.1"
PORTA = 7301
PATH = "/mcp"
NOME_SERVIDOR = "central-de-salas"
VERSAO = "1.0.0"


async def _log_requests(ctx: Any, call_next: Callable[[Any], Awaitable[Any]]) -> Any:
    """Registra em stderr cada request: metodo, id e traceparent (quando houver)."""
    params = ctx.params or {}
    meta = params.get("_meta") if isinstance(params, dict) else None
    traceparent = meta.get("traceparent") if isinstance(meta, dict) else None
    print(
        f"mcp request: method={ctx.method} id={ctx.request_id} traceparent={traceparent or '-'}",
        file=sys.stderr,
        flush=True,
    )
    return await call_next(ctx)


server = MCPServer(
    name=NOME_SERVIDOR,
    version=VERSAO,
    middleware=[_log_requests],
)


@server.tool(structured_output=True)
def listar_salas() -> dados.ListaDeSalas:
    """Lista todas as salas com capacidade e recursos."""
    return dados.ListaDeSalas(salas=dados.carregar_salas())


@server.tool(structured_output=True)
def consultar_disponibilidade(sala: str, inicio: str, fim: str) -> dados.Disponibilidade:
    """Diz se uma sala esta livre no intervalo, e quais reservas conflitam."""
    conflitos = regras.reservas_conflitantes(dados.reservas(), sala, inicio, fim)
    return dados.Disponibilidade(
        sala=sala,
        livre=not conflitos,
        conflitos=[
            dados.ConflitoOut(
                id=reserva["id"],
                inicio=reserva["inicio"],
                fim=reserva["fim"],
                responsavel=reserva["responsavel"],
            )
            for reserva in conflitos
        ],
    )


@server.tool(structured_output=True)
def reservar_sala(sala: str, inicio: str, fim: str, responsavel: str) -> dados.ReservaOut:
    """Reserva uma sala. Se o intervalo estiver ocupado, pergunta qual alternativa usar."""
    reserva = dados.adicionar_reserva(sala, inicio, fim, responsavel)
    return dados.ReservaOut(
        reserva=reserva["id"],
        reservado=True,
        sala=sala,
        inicio=inicio,
        fim=fim,
        responsavel=responsavel,
        politica=dados.versao_politica(),
        motivo=None,
    )


@server.resource("politica://uso", name="Politica de uso", mime_type="text/markdown")
def politica_uso() -> str:
    """Politica de uso das salas (Markdown)."""
    return dados.carregar_politica()


def main() -> None:
    server.run(
        transport="streamable-http",
        host=HOST,
        port=PORTA,
        streamable_http_path=PATH,
    )


if __name__ == "__main__":
    main()
