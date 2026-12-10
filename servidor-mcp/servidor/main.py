"""Entrypoint do servidor MCP: Streamable HTTP no endpoint /mcp, porta 7301.

Fase 2: subir o transporte Streamable HTTP do SDK (mcp==2.3.0), declarar as
capabilities de tools e resources, e registrar as tres tools (listar_salas,
consultar_disponibilidade, reservar_sala) + o resource politica://uso.

Fase 3: regras de negocio (sala existente, janela 08:00-20:00, duracao <= 2h,
intervalo valido) com mensagens de erro exatas, mais o calculo das alternativas
e o caso "conflito sem alternativa". Violacao de regra vira ToolError, que o SDK
entrega como `isError: true` com a mensagem no `content`.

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
from mcp.server.mcpserver.exceptions import ToolError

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


def _validar(sala: str, inicio: str, fim: str, salas: list[dados.SalaOut]) -> None:
    """Valida a reserva e converte violacao de regra em ToolError (isError)."""
    try:
        regras.validar_reserva(sala, inicio, fim, salas)
    except regras.RegraError as exc:
        raise ToolError(str(exc)) from exc


@server.tool(structured_output=True)
def listar_salas() -> dados.ListaDeSalas:
    """Lista todas as salas com capacidade e recursos."""
    return dados.ListaDeSalas(salas=dados.carregar_salas())


@server.tool(structured_output=True)
def consultar_disponibilidade(sala: str, inicio: str, fim: str) -> dados.Disponibilidade:
    """Diz se uma sala esta livre no intervalo, e quais reservas conflitam."""
    _validar(sala, inicio, fim, dados.carregar_salas())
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
    """Reserva uma sala. Conflito sem alternativa recusa; a ponte (input_required)
    para conflito com alternativas entra na Fase 4."""
    salas = dados.carregar_salas()
    reservas = dados.reservas()
    _validar(sala, inicio, fim, salas)

    conflitos = regras.reservas_conflitantes(reservas, sala, inicio, fim)
    if conflitos and not regras.alternativas(sala, inicio, fim, salas, reservas):
        raise ToolError(regras.MSG_SEM_ALTERNATIVA)

    # Fase 4: conflito com alternativas deve responder `input_required` (MRTR),
    # nao reservar por cima. Por ora, o caminho feliz cria a reserva.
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
