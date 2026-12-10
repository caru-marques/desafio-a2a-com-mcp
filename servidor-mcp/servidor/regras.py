"""Regras de negocio e mensagens de erro exatas.

Fase 3 (pendente): validacoes (sala existente, janela 08:00-20:00 em -03:00,
duracao <= 2h, intervalo `fim > inicio`) com as mensagens exatas do validador, e
o calculo das alternativas (capacidade >=, no maximo 3, ordenadas por capacidade
crescente e, em empate, por id alfabetico).

Fase 2 (minimo): deteccao de conflito por sobreposicao, compartilhada por
consultar_disponibilidade. Reservar no passado e permitido; nenhuma regra
depende da data de hoje, entao a comparacao usa apenas as strings ISO-8601.
"""

from __future__ import annotations

from datetime import datetime


def _iso(valor: str) -> datetime:
    # Todas as entradas (dados/ e validador) usam o mesmo formato/offset
    # (YYYY-MM-DDTHH:MM:SS-03:00), entao a comparacao e consistente.
    return datetime.fromisoformat(valor)


def reservas_conflitantes(reservas: list[dict], sala: str, inicio: str, fim: str) -> list[dict]:
    """Reservas da `sala` que sobrepoem o intervalo [inicio, fim)."""
    i, f = _iso(inicio), _iso(fim)
    return [
        reserva
        for reserva in reservas
        if reserva["sala"] == sala and _iso(reserva["inicio"]) < f and i < _iso(reserva["fim"])
    ]
