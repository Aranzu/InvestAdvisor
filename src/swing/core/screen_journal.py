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


def make_entries(
    day: dt.date,
    candidates: Sequence[DiscoveredCandidate],
    revisions: Mapping[str, float | None] | None = None,
    *,
    extras: Mapping[str, Mapping[str, Any]] | None = None,
    control: Sequence[str] = (),
    mode: str | None = None,
) -> list[dict[str, Any]]:
    """Una linea por candidato propuesto, con su puesto (1 = primero) y la revision de EPS a 60 dias (fraccion).

    ``extras[ticker]`` agrega datos del candidato (p. ej. los percentiles de sus factores). ``control`` = todo lo que paso
    los filtros ese dia, sin ordenar: se guarda en una linea aparte (``kind: control``) para medir si el **orden** del
    screen agrega algo sobre simplemente filtrar.
    """
    revisions = revisions or {}
    extras = extras or {}
    rows: list[dict[str, Any]] = []
    for rank, c in enumerate(candidates, start=1):
        row: dict[str, Any] = {
            "date": day.isoformat(),
            "ticker": c.ticker,
            "rank": rank,
            "close": c.close,
            "score": None if c.composite is None else round(c.composite, 2),
            "revision": None if revisions.get(c.ticker) is None else round(float(revisions[c.ticker] or 0.0), 4),
        }
        if mode:
            row["mode"] = mode
        row.update(extras.get(c.ticker, {}))
        rows.append(row)
    if control:
        rows.append({"date": day.isoformat(), "kind": "control", "rank": 0, "mode": mode, "tickers": sorted(set(control))})
    return rows


def _is_control(entry: Mapping[str, Any]) -> bool:
    return entry.get("kind") == "control"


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
            if _is_control(entry):
                continue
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


#: Tramos de puesto del seguimiento: si el orden sirve, el 1-3 deberia ganarle al 7+.
RANK_BUCKETS: tuple[tuple[str, int, int], ...] = (("puestos 1-3", 1, 3), ("puestos 4-6", 4, 6), ("puestos 7+", 7, 10_000))


@dataclass(frozen=True, slots=True)
class GroupSummary:
    group: str
    summaries: tuple[HorizonSummary, ...]


def outcomes_by_rank(
    entries: Sequence[Mapping[str, Any]],
    prices: Mapping[str, Mapping[dt.date, float]],
    *,
    horizons: Sequence[int],
    today: dt.date,
) -> list[GroupSummary]:
    """El seguimiento separado por tramo de puesto: mide si el **orden** del ranking agrega algo."""
    out: list[GroupSummary] = []
    for label, low, high in RANK_BUCKETS:
        subset = [e for e in entries if isinstance(e.get("rank"), int) and low <= int(e["rank"]) <= high]
        result = outcomes(subset, prices, horizons=horizons, today=today)
        if result:
            out.append(GroupSummary(label, tuple(result)))
    return out


def outcomes_by_revision(
    entries: Sequence[Mapping[str, Any]],
    prices: Mapping[str, Mapping[dt.date, float]],
    *,
    horizons: Sequence[int],
    today: dt.date,
) -> list[GroupSummary]:
    """Candidatos con revision de EPS al alza contra a la baja: la prueba antes de sumar la revision al score."""
    up = [e for e in entries if isinstance(e.get("revision"), (int, float)) and float(e["revision"]) > 0.0]
    down = [e for e in entries if isinstance(e.get("revision"), (int, float)) and float(e["revision"]) <= 0.0]
    out: list[GroupSummary] = []
    for label, subset in (("revision EPS > 0", up), ("revision EPS <= 0", down)):
        result = outcomes(subset, prices, horizons=horizons, today=today)
        if result:
            out.append(GroupSummary(label, tuple(result)))
    return out


def _basket_return(
    tickers: Sequence[str], prices: Mapping[str, Mapping[dt.date, float]], day: dt.date, horizon: int
) -> float | None:
    rets = []
    for ticker in tickers:
        series = prices.get(ticker, {})
        start, end = _close_on(series, day), _nth_session_close(series, day, horizon)
        if start and end is not None:
            rets.append(end / start - 1.0)
    return sum(rets) / len(rets) if rets else None


def _paired_summary(horizon: int, rets: Sequence[float], ref: Sequence[float]) -> HorizonSummary:
    n = len(rets)
    diff = [a - b for a, b in zip(rets, ref, strict=True)]
    return HorizonSummary(
        horizon=horizon,
        picks=n,
        mean_return=sum(rets) / n,
        mean_excess=sum(diff) / n,
        beat_share=sum(1 for d in diff if d > 0) / n,
    )


def outcomes_vs_control(
    entries: Sequence[Mapping[str, Any]],
    prices: Mapping[str, Mapping[dt.date, float]],
    *,
    horizons: Sequence[int],
    today: dt.date,
    benchmark: str = "SPY",
) -> list[GroupSummary]:
    """Por fecha con canasta de control: top del screen contra todo lo que paso los filtros (igual peso) y contra el SPY.

    Cada fecha pesa lo mismo. El grupo "top - filtros" mide lo que agrega el **orden**: su exceso es la diferencia entre
    las dos canastas y "le gano" es la fraccion de fechas en que el top supero a la de control.
    """
    calendar = SessionCalendar.us()
    controls = {str(e.get("date")): [str(t) for t in e.get("tickers") or []] for e in entries if _is_control(e)}
    tops: dict[str, list[str]] = {}
    for e in entries:
        if not _is_control(e) and str(e.get("date")) in controls:
            tops.setdefault(str(e.get("date")), []).append(str(e.get("ticker")))
    spy = prices.get(benchmark, {})
    groups: dict[str, list[HorizonSummary]] = {"top del screen": [], "pasan los filtros (sin ordenar)": [], "top - filtros": []}
    for horizon in horizons:
        top_r: list[float] = []
        ctl_r: list[float] = []
        bench: list[float] = []
        for date_text, control in controls.items():
            try:
                day = dt.date.fromisoformat(date_text)
            except ValueError:
                continue
            if calendar.sessions_between(day, today) < horizon:
                continue
            top = _basket_return(tops.get(date_text, []), prices, day, horizon)
            ctl = _basket_return(control, prices, day, horizon)
            base, last = _close_on(spy, day), _nth_session_close(spy, day, horizon)
            if top is None or ctl is None or not base or last is None:
                continue
            top_r.append(top)
            ctl_r.append(ctl)
            bench.append(last / base - 1.0)
        if not top_r:
            continue
        groups["top del screen"].append(_paired_summary(horizon, top_r, bench))
        groups["pasan los filtros (sin ordenar)"].append(_paired_summary(horizon, ctl_r, bench))
        groups["top - filtros"].append(_paired_summary(horizon, top_r, ctl_r))
    return [GroupSummary(name, tuple(items)) for name, items in groups.items() if items]
