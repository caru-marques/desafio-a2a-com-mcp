"""Cliente MCP (host): tools/list, resources/read e tools/call contra o servidor.

Fase 5: descoberta em runtime, ``_meta`` completo com elicitation em form mode,
propagacao do ``traceparent`` e a leitura do ``input_required`` **cru** (sem
callback de elicitation que responderia sozinho e fecharia o ciclo sem pausar a
Task).

Investigações do SDK (``mcp==2.3.0``) registradas aqui — item 5.6 do PLANO:

1. **Injetar ``_meta`` (inclusive ``traceparent``) por request.** ``ClientSession``
   aceita ``meta=`` em ``call_tool``/``read_resource`` e, via
   ``PaginatedRequestParams(meta=...)``, em ``list_tools``. O stamp do SDK
   (``_make_modern_stamp``) faz ``meta[chave_reservada] = valor`` por cima das
   chaves já presentes, então o ``traceparent`` passado por ``meta=`` sobrevive
   e as chaves ``protocolVersion``/``clientInfo``/``clientCapabilities`` são
   acrescentadas pelo próprio SDK.

2. **Headers espelhados.** O mesmo ``_make_modern_stamp`` emite
   ``MCP-Protocol-Version``, ``Mcp-Method`` e ``Mcp-Name`` em toda request
   moderna (``Mcp-Name`` para ``tools/call``/``resources/read`` via
   ``NAME_BEARING_METHODS``). Nada manual aqui — item 5.4 é coberto de graça.

3. **Declarar ``{"elicitation": {"form": {}}}``.** O SDK só anuncia a capability
   de elicitation quando há um ``elicitation_callback`` não-default, e a anuncia
   como ``{"form": {}, "url": {}}`` (``_build_capabilities`` é fixa assim — não
   há parâmetro público para declarar só ``form``). Por isso registramos um
   callback **defensivo** que nunca responde o MRTR: ele só serve para a
   capability ser anunciada. A ``url`` extra é aceita pelo servidor (a checagem
   exige ``form`` presente ou ``url`` ausente) e é uma limitação real do SDK,
   documentada no README (risco 8 do PLANO).

4. **Ver o ``input_required`` cru.** Usar
   ``session.call_tool(..., allow_input_required=True)`` (e o análogo em
   ``read_resource``). O ``Client.call_tool`` de alto nível **não serve**: ele
   aciona ``run_input_required_driver``, que despacha a elicitation para o
   callback e refaz o round-trip sozinho — fechando o ciclo sem pausar a Task.
   Por isso o agente conversa com ``ClientSession`` (``client.session``), nunca
   com os métodos de conveniência de ``Client``.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from typing import Any

import mcp_types as types
from mcp import Client, ClientSession, MCPError

# Identidade do cliente MCP (o "host" dentro do agente), como em
# exemplos/wire/01-tools-list.json.
CLIENTE_NOME = "agente-central-de-salas"
CLIENTE_VERSAO = "1.0.0"

# Resource da politica de uso (exemplos/wire/05-resources-read-politica.json).
POLITICA_URI = "politica://uso"

# Versao de protocolo fixada (stateless, como o validador e os exemplos wire).
# Determinista: sem probe server/discover, sem initialize.
PROTOCOLO = "2026-07-28"


def propagar_traceparent(traceparent: str | None) -> str | None:
    """Gera um ``traceparent`` W3C com o **mesmo trace-id** e um span-id novo.

    Item 5.5: o trace-id não muda ao cruzar o agente; o span-id sim. Formato:
    ``00-<trace-id 32 hex>-<span-id 16 hex>-<flags 2 hex>``.
    """
    if not traceparent:
        return None
    partes = traceparent.split("-")
    if len(partes) != 4 or partes[0] != "00" or len(partes[1]) != 32 or len(partes[3]) != 2:
        return None
    return f"00-{partes[1]}-{secrets.token_hex(8)}-{partes[3]}"


def _meta(traceparent: str | None) -> dict[str, str] | None:
    """``_meta`` extra por request: só o ``traceparent`` propagado (o resto é do SDK)."""
    propagado = propagar_traceparent(traceparent)
    return {"traceparent": propagado} if propagado else None


async def _elicitation_indisponivel(
    _context: Any, _params: Any
) -> types.ErrorData:
    """Callback defensivo: só existe para o SDK anunciar a capability ``form``.

    No fluxo MRTR (2026-07-28) ele nunca é chamado — o ``input_required`` vem
    como ``InputRequiredResult`` de ``tools/call``, tratado manualmente abaixo.
    """
    return types.ErrorData(
        code=types.INVALID_REQUEST,
        message="Elicitation nao suportada: o MRTR e tratado manualmente pelo agente",
    )


@dataclass
class SalaReservada:
    """``tools/call`` concluiu (isError ausente/false): reserva feita ou recusada.

    ``dados`` é o ``structuredContent`` da tool (reserva/sala/inicio/fim/
    responsavel/politica, ou ``reservado: false`` numa recusa).
    """

    dados: Any


@dataclass
class EscolhaRequerida:
    """``tools/call`` respondeu ``input_required`` (MRTR cru, sem auto-responder).

    ``chave`` é a chave do mapa ``inputRequests`` (atribuída pelo servidor);
    ``alternativas`` os ids na ordem do ``enum``/``const``; ``request_state`` o
    estado opaco a ecoar sem modificação no retry.
    """

    chave: str
    alternativas: list[str]
    request_state: str


@dataclass
class ReservaFalhou:
    """``tools/call`` terminou em erro (``isError`` ou erro de protocolo).

    ``mensagem`` carrega o texto exato da regra (o validador faz ``in``).
    """

    mensagem: str


ResultadoReserva = SalaReservada | EscolhaRequerida | ReservaFalhou


def _para_dict(valor: Any) -> dict[str, Any]:
    """Normaliza um valor (modelo pydantic ou dict) para o dict do wire."""
    if isinstance(valor, dict):
        return valor
    dump = getattr(valor, "model_dump", None)
    if callable(dump):
        return dump(by_alias=True, mode="json")
    return {}


def _alternativas_de(pedido: Any) -> list[str]:
    """Ids do ``requestedSchema.properties.sala`` (enum, ou const quando 1).

    Extração igual à do validador (checagem 14): nunca recalcula alternativas
    no agente (item 7.2 — o agente não conhece o domínio).
    """
    cru = _para_dict(pedido)
    params = cru.get("params") or {}
    schema = params.get("requestedSchema") or {}
    campo = (schema.get("properties") or {}).get("sala") or {}
    return campo.get("enum") or ([campo["const"]] if "const" in campo else [])


def _texto_de(resultado: Any) -> str:
    """Junta os blocos de texto de ``content`` (mensagem exata do isError)."""
    blocos = getattr(resultado, "content", None) or []
    return " ".join(getattr(bloco, "text", None) or "" for bloco in blocos)


def _classificar(resultado: Any) -> ResultadoReserva:
    """Converte o resultado do SDK em um dos três casos do agente."""
    if isinstance(resultado, types.InputRequiredResult):
        pedidos = resultado.input_requests or {}
        chave = next(iter(pedidos), None)
        return EscolhaRequerida(
            chave=chave or "",
            alternativas=_alternativas_de(pedidos[chave]) if chave else [],
            request_state=resultado.request_state or "",
        )
    if getattr(resultado, "is_error", False):
        return ReservaFalhou(mensagem=_texto_de(resultado))
    return SalaReservada(dados=getattr(resultado, "structured_content", None))


class ClienteMCP:
    """Host MCP do agente: uma conexão por processo, compartilhada pelas Tasks.

    Fala o protocolo moderno (2026-07-28) de forma stateless, como os exemplos
    wire, e delega ao SDK o stamp do ``_meta`` e dos headers espelhados.
    """

    def __init__(self, url: str) -> None:
        self._client = Client(
            url,
            client_info=types.Implementation(name=CLIENTE_NOME, version=CLIENTE_VERSAO),
            elicitation_callback=_elicitation_indisponivel,
            mode=PROTOCOLO,
            cache=None,
        )
        self._sessao: ClientSession | None = None
        self._descobriu = False
        self._versao_politica: str | None = None

    async def __aenter__(self) -> "ClienteMCP":
        await self._client.__aenter__()
        self._sessao = self._client.session
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        self._sessao = None
        await self._client.__aexit__(*exc_info)

    @property
    def _session(self) -> ClientSession:
        assert self._sessao is not None, "ClienteMCP precisa ser usado dentro de um async with"
        return self._sessao

    async def descobrir(self, traceparent: str | None = None) -> list[str]:
        """Descoberta em runtime: ``tools/list`` (item 5.1 — nunca lista fixa) e,
        na primeira passada, a leitura do resource ``politica://uso`` (item 5.2).
        """
        resultado = await self._session.list_tools(
            params=types.PaginatedRequestParams(meta=_meta(traceparent))
        )
        nomes = [tool.name for tool in resultado.tools]
        await self.versao_politica(traceparent)
        self._descobriu = True
        return nomes

    async def ler_politica(self, traceparent: str | None = None) -> str:
        """Lê o resource ``politica://uso`` e devolve o Markdown integral."""
        resultado = await self._session.read_resource(POLITICA_URI, meta=_meta(traceparent))
        conteudo = resultado.contents[0] if resultado.contents else None
        return getattr(conteudo, "text", "") or ""

    async def versao_politica(self, traceparent: str | None = None) -> str:
        """Versão da política, lida da primeira linha (``versao: ...``) — item 5.2.

        A leitura acontece uma única vez (na descoberta) e fica em cache: a versão
        não muda entre Tasks.
        """
        if self._versao_politica is None:
            primeira = (await self.ler_politica(traceparent)).splitlines()[0]
            self._versao_politica = primeira.split(":", 1)[1].strip()
        return self._versao_politica

    @property
    def versao_politica_lida(self) -> str | None:
        """Versão da política já lida (cache), ou ``None`` antes da descoberta."""
        return self._versao_politica

    async def reservar_sala(
        self,
        sala: str,
        inicio: str,
        fim: str,
        responsavel: str,
        *,
        traceparent: str | None = None,
        input_responses: dict[str, Any] | None = None,
        request_state: str | None = None,
    ) -> ResultadoReserva:
        """``tools/call`` de ``reservar_sala``, enxergando o ``input_required`` cru.

        A descoberta é garantida antes do primeiro ``tools/call`` (item 5.1).
        Os parâmetros opcionais ``input_responses``/``request_state`` reenviam o
        mesmo pedido com id JSON-RPC novo (o SDK gera o id por request), para o
        retry da ponte (Fase 7).
        """
        if not self._descobriu:
            await self.descobrir(traceparent)
        try:
            resultado = await self._session.call_tool(
                "reservar_sala",
                {"sala": sala, "inicio": inicio, "fim": fim, "responsavel": responsavel},
                input_responses=input_responses,
                request_state=request_state,
                meta=_meta(traceparent),
                allow_input_required=True,
            )
        except MCPError as exc:
            return ReservaFalhou(mensagem=str(exc))
        return _classificar(resultado)

    async def continuar_reserva(
        self,
        sala: str,
        inicio: str,
        fim: str,
        responsavel: str,
        chave: str,
        request_state: str,
        acao: str,
        sala_escolhida: str | None = None,
        *,
        traceparent: str | None = None,
    ) -> ResultadoReserva:
        """Retry do ``tools/call`` com ``inputResponses`` + ``requestState`` ecoado.

        ``acao`` é ``accept`` (com ``sala_escolhida``), ``decline`` ou ``cancel``.
        A chave de ``inputRequests`` e o ``requestState`` vêm da Task pausada.
        """
        if acao == "accept":
            resposta = types.ElicitResult(action="accept", content={"sala": sala_escolhida})
        elif acao == "decline":
            resposta = types.ElicitResult(action="decline")
        else:
            resposta = types.ElicitResult(action="cancel")
        return await self.reservar_sala(
            sala,
            inicio,
            fim,
            responsavel,
            traceparent=traceparent,
            input_responses={chave: resposta},
            request_state=request_state,
        )
