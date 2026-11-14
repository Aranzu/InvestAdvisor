"""Descarga HTTP de texto con reintentos para las fuentes que se leen como pagina (Finviz, TE).

Un 429/5xx o un corte de red se reintentan con espera creciente; un 403/404 no (reintentar un
bloqueo solo lo agrava). Devuelve ``None`` cuando no hay dato, como antes, pero ahora un fallo
transitorio no se confunde con "sin dato" en la primera respuesta.
"""

from __future__ import annotations

import time
import urllib.error
import urllib.request
from collections.abc import Callable

RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


def fetch_text(
    url: str,
    *,
    user_agent: str,
    timeout: float,
    attempts: int = 3,
    backoff_s: float = 1.0,
    pause_s: float = 0.0,
    sleep: Callable[[float], None] = time.sleep,
) -> str | None:
    """HTML/texto de ``url``, o ``None`` sin dato. ``pause_s`` espera antes de cada pedido."""
    request = urllib.request.Request(
        url,
        headers={"User-Agent": user_agent, "Accept-Language": "en-US,en;q=0.9"},
    )
    for attempt in range(attempts):
        if pause_s > 0.0:
            sleep(pause_s)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return bytes(response.read()).decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            if exc.code not in RETRYABLE_STATUS:
                return None
        except (urllib.error.URLError, OSError):
            pass
        if attempt < attempts - 1:
            sleep(backoff_s * (2**attempt))
    return None
