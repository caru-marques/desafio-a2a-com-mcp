"""Integridade do requestState (MRTR).

O requestState volta pelas maos do cliente, entao e entrada controlada por
atacante: precisa ser assinado (HMAC/AEAD) e expirar. A chave vem de
REQUEST_STATE_SECRET, nunca do codigo.

Fase 4: implementar o selo/verificacao (HMAC) e a expiracao embutida no payload.
"""

import os

_MIN_BYTES = 32


def obter_secret() -> bytes:
    """Le a chave de integridade de REQUEST_STATE_SECRET (minimo 32 bytes)."""
    valor = os.environ.get("REQUEST_STATE_SECRET", "")
    if len(valor.encode("utf-8")) < _MIN_BYTES:
        raise RuntimeError(
            "REQUEST_STATE_SECRET ausente ou curto demais (minimo 32 bytes). "
            'Gere com: python3 -c "import secrets; print(secrets.token_hex(32))"'
        )
    return valor.encode("utf-8")
