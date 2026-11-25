"""Seguimiento hacia adelante del screen: que paso despues con los candidatos que propuso.

Cada corrida guarda el top (fecha de los datos, ticker, cierre, score, puesto). Con el tiempo ``outcomes`` mide el retorno
desde esa fecha, a ``horizons`` sesiones, contra el SPY. Es la unica forma de validar la **seleccion** sin fundamentales
historicos: evidencia propia, que se acumula despacio.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from swing.core.calendar import SessionCalendar
from swing.core.discovery import DiscoveredCandidate


def make_entries(day: dt.date, candidates: Sequence[DiscoveredCandidate]) -> list[dict[str, Any]]:
    """Una linea por candidato propuesto, con su puesto (1 = primero)."""
    return [
        {
            "date": day.isoformat(),
            "ticker": c.ticker,
            "rank": rank,
            "close": c.close,
            "score": None if c.composite is None else round(c.composite, 2),
        }
        for rank, c in enumerate(candidates, start=1)
    ]


def merge(existing: Sequence[Mapping[str, Any]], new: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Reemplaza las lineas de las fechas que trae ``new`` (varias corridas el mismo dia cuentan una vez)."""
    dates = {str(e.get("date")) for e in new}
    kept = [dict(e) for e in existing if str(e.get("date")) not in dates]
    return sorted([*kept, *(dict(e) for e in new)], key=lambda e: (str(e.get("date")), int(e.get("rank") or 0)))


@dataclass(frozen=True, slots=True)
class HorizonSummary:
    horizon: int
    picks: int
    mean_return: float
    mean_excess: float
    beat_share: float
    """Fraccion de candidatos que le gano al SPY."""


def _close_on(series: Mapping[dt.date, float], day: dt.date) -> float | None:
    return series.get(day)


def _nth_session_close(series: Mapping[dt.date, float], day: dt.date, horizon: int) -> float | None:
    later = sorted(d for d in series if d > day)
    return series[later[horizon - 1]] if len(later) >= horizon else None


def outcomes(
    entries: Sequence[Mapping[str, Any]],
    prices: Mapping[str, Mapping[dt.date, float]],
    *,
    horizons: Sequence[int],
    today: dt.date,
    benchmark: str = "SPY",
) -> list[HorizonSummary]:
    """Resumen por horizonte (en sesiones) de los candidatos que ya cumplieron ese plazo.

    ``prices[ticker][fecha]`` = cierre ajustado (splits incluidos); la entrada se toma del mismo historial para que un split
    posterior no distorsione el retorno. Sin precio en la fecha, o sin SPY, la linea no cuenta.
    """
    calendar = SessionCalendar.us()
    out: list[HorizonSummary] = []
    spy = prices.get(benchmark, {})
    for horizon in horizons:
        returns: list[float] = []
        excess: list[float] = []
        for entry in entries:
            try:
                day = dt.date.fromisoformat(str(entry.get("date")))
            except ValueError:
                continue
            if calendar.sessions_between(day, today) < horizon:
                continue
            series = prices.get(str(entry.get("ticker")), {})
            start, end = _close_on(series, day), _nth_session_close(series, day, horizon)
            base, last = _close_on(spy, day), _nth_session_close(spy, day, horizon)
            if not start or end is None or not base or last is None:
                continue
            ret = end / start - 1.0
            returns.append(ret)
            excess.append(ret - (last / base - 1.0))
        if returns:
            out.append(
                HorizonSummary(
                    horizon=horizon,
                    picks=len(returns),
                    mean_return=sum(returns) / len(returns),
                    mean_excess=sum(excess) / len(excess),
                    beat_share=sum(1 for value in excess if value > 0) / len(excess),
                )
            )
    return out
