"""Apoyos del comando ``screen``: formato de cifras, fechas de earnings de los candidatos y campos de tesis."""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence

from swing.adapters.cache import CacheError
from swing.adapters.data_yahoo import DataUnavailable, YahooDataProvider


def num(value: float | None, ndigits: int = 1) -> str:
    return "-" if value is None else f"{value:.{ndigits}f}"


def pct(value: float | None) -> str:
    return "-" if value is None else f"{value * 100:+.1f}"


def candidate_earnings(provider: YahooDataProvider, tickers: Sequence[str], offline: bool) -> dict[str, dt.date]:
    """Fecha del proximo reporte de los candidatos finales (no de todo el universo).

    Es una consulta por ticker, por eso solo se hace sobre el recorte. Sin red no se pide nada: el
    informe muestra ``-``.
    """
    out: dict[str, dt.date] = {}
    if offline:
        return out
    for ticker in tickers:
        try:
            info = provider.earnings(ticker)
        except (CacheError, DataUnavailable, ValueError):
            continue
        if not info.is_missing and info.date is not None:
            out[ticker] = info.date
    return out


def thesis_fields(thesis_status: str = "disabled") -> dict[str, object]:
    """Campos de tesis de ``candidates.json``: sin IA externa el veredicto queda en ``None``."""
    return {"verdict": None, "thesis_status": thesis_status}
