"""Regras de negocio e mensagens de erro exatas.

Fase 3: validacoes (sala existente, janela 08:00-20:00 em -03:00, duracao <= 2h,
intervalo `fim > inicio`) com as mensagens exatas do validador, e o calculo das
alternativas (capacidade >=, no maximo 3, ordenadas por capacidade crescente e,
em empate, por id alfabetico).

Fase 2 (mantido): deteccao de conflito por sobreposicao, compartilhada por
consultar_disponibilidade. Reservar no passado e permitido; nenhuma regra
depende da data de hoje, entao a comparacao usa apenas as strings ISO-8601.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .dados import SalaOut

# Limites da politica de uso (dados/politica-de-uso.md): reservas entre 08:00 e
# 20:00 (inclusive) e duracao maxima de 2 horas.
_JANELA_INICIO = time(8, 0)
_JANELA_FIM = time(20, 0)
_DURACAO_MAXIMA = timedelta(hours=2)

# Mensagens exatas — fonte unica de verdade do validador. Ele faz `in` no texto
# do resultado, entao o prefixo "Error executing tool ...:" do SDK e tolerado.
MSG_SALA_INEXISTENTE = "Sala inexistente: {sala}"
MSG_FORA_DA_JANELA = "Fora da janela de uso: a politica permite reservas entre 08:00 e 20:00"
MSG_DURACAO_ACIMA = "Duracao acima do limite: a politica permite no maximo 2 horas"
MSG_INTERVALO_INVALIDO = "Intervalo invalido: fim deve ser posterior a inicio"
MSG_SEM_ALTERNATIVA = "Sem alternativas disponiveis no intervalo"


class RegraError(Exception):
    """Violacao de regra de negocio, carregando a mensagem exata para o cliente."""


def _iso(valor: str) -> datetime:
    # Todas as entradas (dados/ e validador) usam o mesmo formato/offset
    # (YYYY-MM-DDTHH:MM:SS-03:00), entao a comparacao e consistente.
    return datetime.fromisoformat(valor)


def _na_janela(dt: datetime) -> bool:
    # O offset -03:00 e fixo (Sao Paulo sem horario de verao), entao o horario
    # local do datetime ja e o da politica; `.time()` descarta data e offset.
    return _JANELA_INICIO <= dt.time() <= _JANELA_FIM


def validar_reserva(sala: str, inicio: str, fim: str, salas: list["SalaOut"]) -> None:
    """Valida sala, intervalo, janela e duracao; levanta RegraError na primeira violacao.

    Reservar no passado nao e violacao: nenhuma regra depende da data de hoje.
    """
    if not any(s.id == sala for s in salas):
        raise RegraError(MSG_SALA_INEXISTENTE.format(sala=sala))

    i, f = _iso(inicio), _iso(fim)
    if f <= i:
        raise RegraError(MSG_INTERVALO_INVALIDO)
    if not (_na_janela(i) and _na_janela(f)):
        raise RegraError(MSG_FORA_DA_JANELA)
    if f - i > _DURACAO_MAXIMA:
        raise RegraError(MSG_DURACAO_ACIMA)


def reservas_conflitantes(reservas: list[dict], sala: str, inicio: str, fim: str) -> list[dict]:
    """Reservas da `sala` que sobrepoem o intervalo [inicio, fim)."""
    i, f = _iso(inicio), _iso(fim)
    return [
        reserva
        for reserva in reservas
        if reserva["sala"] == sala and _iso(reserva["inicio"]) < f and i < _iso(reserva["fim"])
    ]


def alternativas(sala: str, inicio: str, fim: str, salas: list["SalaOut"], reservas: list[dict]) -> list[str]:
    """Salas livres no intervalo com capacidade >= a da sala pedida, ate 3.

    Ordenadas por capacidade crescente; empate por id alfabetico (regra 3.7).
    A sala pedida esta em conflito por construcao, entao sai do filtro sozinha
    (nao esta livre no intervalo).
    """
    capacidade_pedida = next(s.capacidade for s in salas if s.id == sala)
    candidatas = [
        s
        for s in salas
        if s.capacidade >= capacidade_pedida
        and not reservas_conflitantes(reservas, s.id, inicio, fim)
    ]
    candidatas.sort(key=lambda s: (s.capacidade, s.id))
    return [s.id for s in candidatas[:3]]
