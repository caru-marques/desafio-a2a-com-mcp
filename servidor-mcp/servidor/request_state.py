"""Integridade do requestState (MRTR).

O requestState volta pelas maos do cliente, entao e entrada controlada por
atacante: precisa ser autenticado (criptografia/integridade) e expirar. A chave
vem de REQUEST_STATE_SECRET, nunca do codigo.

Fase 4 (item 4.10, investigado no SDK): o mcp==2.3.0 ja traz o utilitario
pronto, entao nao ha HMAC manual aqui. O MCPServer instala o
`RequestStateBoundary` (middleware que sela na saida e verifica na entrada de
todo result `input_required`) e o `RequestStateSecurity` define a politica:

  - `AESGCMRequestStateCodec` (AES-256-GCM, chave derivada por HKDF-SHA256)
    criptografa o payload: o cliente nao consegue ler o estado (4.3);
  - expiracao embutida no envelope (claim `exp`), verificada a cada retry (4.3);
  - binding de request: o token so vale para o mesmo `tools/call` (mesmos
    arguments) que o gerou, entao args adulterados no retry sao rejeitados com
    -32602 (4.7) sem que o servidor precise comparar nada manualmente.

A chave vem do ambiente, entao um retry com requestState valido conclui mesmo
apos reiniciar o processo (4.11); o estado nao e guardado em memoria entre o
`input_required` e o retry (4.4).
"""

import os

from mcp.server.mcpserver import RequestStateSecurity

_MIN_BYTES = 32
# Expiracao do requestState (4.3: entre 5 e 30 min). 10 min = 600 s.
_TTL_SEGUNDOS = 600.0


def obter_secret() -> bytes:
    """Le a chave de integridade de REQUEST_STATE_SECRET (minimo 32 bytes)."""
    valor = os.environ.get("REQUEST_STATE_SECRET", "")
    if len(valor.encode("utf-8")) < _MIN_BYTES:
        raise RuntimeError(
            "REQUEST_STATE_SECRET ausente ou curto demais (minimo 32 bytes). "
            'Gere com: python3 -c "import secrets; print(secrets.token_hex(32))"'
        )
    return valor.encode("utf-8")


def seguranca_request_state() -> RequestStateSecurity:
    """Politica de protecao do requestState: chave do ambiente + expiracao.

    A chave e compartilhada entre processos (via env), entao o estado minted
    por um processo e valido em outro (retry apos restart, 4.11).
    """
    return RequestStateSecurity(keys=[obter_secret()], ttl=_TTL_SEGUNDOS)
