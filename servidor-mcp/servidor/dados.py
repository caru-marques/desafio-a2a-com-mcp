"""Leitura dos dados do dominio (salas, reservas, politica).

Os arquivos em ../dados/ sao a fonte unica de verdade e nao devem ser alterados.

Fase 2: carregar salas.json, reservas.json e politica-de-uso.md, expor os
modelos Pydantic usados como outputSchema das tools, e manter em memoria a
lista de reservas (as criadas por reservar_sala vivem pelo tempo de vida do
processo, como o validador espera).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from pydantic import BaseModel

# Repo layout: servidor-mcp/servidor/dados.py -> dados/ na raiz do repo.
_DADOS_DIR = Path(__file__).resolve().parents[2] / "dados"


class SalaOut(BaseModel):
    id: str
    nome: str
    capacidade: int
    recursos: list[str]


class ListaDeSalas(BaseModel):
    salas: list[SalaOut]


class ConflitoOut(BaseModel):
    id: str
    inicio: str
    fim: str
    responsavel: str


class Disponibilidade(BaseModel):
    sala: str
    livre: bool
    conflitos: list[ConflitoOut]


class ReservaOut(BaseModel):
    reserva: str | None = None
    reservado: bool = True
    sala: str | None = None
    inicio: str | None = None
    fim: str | None = None
    responsavel: str | None = None
    politica: str | None = None
    motivo: str | None = None


def carregar_salas() -> list[SalaOut]:
    """Todas as salas de dados/salas.json, na ordem do arquivo."""
    cru = json.loads((_DADOS_DIR / "salas.json").read_text(encoding="utf-8"))
    return [SalaOut(**sala) for sala in cru]


def carregar_politica() -> str:
    """Conteudo integral de dados/politica-de-uso.md."""
    return (_DADOS_DIR / "politica-de-uso.md").read_text(encoding="utf-8")


def versao_politica() -> str:
    """Versao da politica, lida da primeira linha (`versao: ...`)."""
    primeira = carregar_politica().splitlines()[0]
    return primeira.split(":", 1)[1].strip()


# Reservas em memoria: comeca com dados/reservas.json e cresce com as reservas
# criadas por reservar_sala. Determinista: nada aqui depende da data de hoje.
_reservas: list[dict] = json.loads((_DADOS_DIR / "reservas.json").read_text(encoding="utf-8"))


def reservas() -> list[dict]:
    """Copia da lista corrente de reservas."""
    return list(_reservas)


def adicionar_reserva(sala: str, inicio: str, fim: str, responsavel: str) -> dict:
    """Cria uma reserva nova com id sequencial e a registra em memoria."""
    reserva = {
        "id": _proximo_id(),
        "sala": sala,
        "inicio": inicio,
        "fim": fim,
        "responsavel": responsavel,
    }
    _reservas.append(reserva)
    return reserva


def _proximo_id() -> str:
    maior = 0
    for reserva in _reservas:
        m = re.fullmatch(r"res-(\d+)", reserva["id"])
        if m:
            maior = max(maior, int(m.group(1)))
    return f"res-{maior + 1:04d}"
