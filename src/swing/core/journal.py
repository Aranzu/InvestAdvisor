"""Diario de decisiones para validar la estrategia hacia adelante (sin backtest).

Cada ``review`` guarda una foto por posicion (precio, stop duro, estado, orden). Con los dias, ``outcomes``
compara esa foto con el precio de hoy: retorno desde la recomendacion y si el precio quedo bajo el stop de
entonces. Es una aproximacion (no sigue el camino intermedio) pero acumula evidencia propia desde ya.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from typing import Any

from swing.core.calendar import SessionCalendar

#: Si el cierre ajustado de la fecha de la foto sale de esta banda respecto del precio guardado, hubo un split despues.
SPLIT_BAND = (0.67, 1.5)


def make_entries(
    today: dt.date,
    rows: Sequence[Mapping[str, Any]],
    orders: Mapping[str, str],
) -> list[dict[str, Any]]:
    """Una linea por posicion del panel v11; ``orders`` = ticker -> causa de la orden de esa corrida."""
    return [
        {
            "date": today.isoformat(),
            "ticker": str(row["ticker"]),
            "price": row.get("price"),
            "hard_stop": row.get("hard_stop"),
            "status": row.get("status"),
            "weight_pct": row.get("weight_equity_pct"),
            "ret_entry_pct": row.get("ret_entry_pct"),
            "order": orders.get(str(row["ticker"])),
        }
        for row in rows
        if row.get("ticker") and row.get("price") is not None
    ]


def merge(existing: Sequence[Mapping[str, Any]], new: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Reemplaza las lineas de las fechas que trae ``new`` (corrida repetida el mismo dia = 1 foto)."""
    dates = {str(entry.get("date")) for entry in new}
    kept = [dict(entry) for entry in existing if str(entry.get("date")) not in dates]
    return sorted([*kept, *(dict(entry) for entry in new)], key=lambda e: (str(e.get("date")), str(e.get("ticker"))))


def outcomes(
    entries: Sequence[Mapping[str, Any]],
    prices: Mapping[str, float],
    today: dt.date,
    *,
    min_sessions: int = 5,
    adjusted: Mapping[tuple[str, str], float] | None = None,
    benchmark: Mapping[dt.date, float] | None = None,
) -> list[dict[str, Any]]:
    """Resultado aproximado de cada foto con al menos ``min_sessions`` sesiones de antiguedad.

    ``adjusted`` = cierre ajustado por splits de cada ``(ticker, fecha)``: si difiere mucho del precio guardado en la
    foto (un split posterior), se usa el ajustado y el stop de entonces se reescala en la misma proporcion.
    ``benchmark`` = cierres del SPY por fecha: agrega su retorno en el mismo tramo (``spy_pct``).
    """
    calendar = SessionCalendar.us()
    out: list[dict[str, Any]] = []
    for entry in entries:
        ticker = str(entry.get("ticker"))
        then = entry.get("price")
        now = prices.get(ticker)
        if not isinstance(then, (int, float)) or then <= 0 or now is None:
            continue
        try:
            day = dt.date.fromisoformat(str(entry.get("date")))
        except ValueError:
            continue
        sessions = calendar.sessions_between(day, today)
        if sessions < min_sessions:
            continue
        stop = entry.get("hard_stop")
        reference = adjusted.get((ticker, day.isoformat())) if adjusted else None
        if reference is not None and reference > 0.0 and not SPLIT_BAND[0] <= reference / float(then) <= SPLIT_BAND[1]:
            if isinstance(stop, (int, float)):
                stop = float(stop) * reference / float(then)
            then = reference
        spy_then, spy_now = _close_on(benchmark, day), _close_on(benchmark, today)
        out.append(
            {
                "date": day.isoformat(),
                "ticker": ticker,
                "sessions": sessions,
                "ret_pct": (now / float(then) - 1.0) * 100.0,
                "spy_pct": (spy_now / spy_then - 1.0) * 100.0 if spy_then and spy_now else None,
                "below_stop": isinstance(stop, (int, float)) and now <= float(stop),
                "order": entry.get("order"),
                "status": entry.get("status"),
            }
        )
    return out


def _close_on(closes: Mapping[dt.date, float] | None, day: dt.date) -> float | None:
    """Ultimo cierre en ``day`` o antes (hasta 7 dias atras)."""
    if not closes:
        return None
    for back in range(8):
        value = closes.get(day - dt.timedelta(days=back))
        if value:
            return value
    return None


def summary_lines(items: Sequence[Mapping[str, Any]], *, max_tickers: int = 15) -> list[str]:
    """Diario agrupado: un total, uno por tipo de recomendacion (con orden / sin orden) y uno por ticker vs SPY.

    Las fotos de un mismo ticker se solapan (no son independientes): el promedio describe, no prueba nada.
    """
    if not items:
        return []

    def describe(group: Sequence[Mapping[str, Any]]) -> str:
        rets = [float(i["ret_pct"]) for i in group]
        excess = [float(i["ret_pct"]) - float(i["spy_pct"]) for i in group if i.get("spy_pct") is not None]
        below = sum(1 for i in group if i.get("below_stop"))
        text = f"{len(group)} fotos, retorno medio {sum(rets) / len(rets):+.1f} %"
        if excess:
            beat = sum(1 for e in excess if e > 0.0) / len(excess) * 100.0
            text += f", vs SPY {sum(excess) / len(excess):+.1f} pp (le gana en {beat:.0f} %)"
        return text + (f", {below} bajo el stop de entonces" if below else "")

    lines = [f"**Total:** {describe(items)}."]
    with_order = [i for i in items if i.get("order")]
    without = [i for i in items if not i.get("order")]
    if with_order:
        lines.append(f"**Con orden del motor:** {describe(with_order)}.")
    if without and with_order:
        lines.append(f"**Sin orden (mantener):** {describe(without)}.")
    by_ticker: dict[str, list[Mapping[str, Any]]] = {}
    for item in items:
        by_ticker.setdefault(str(item["ticker"]), []).append(item)
    ranked = sorted(by_ticker.items(), key=lambda kv: -len(kv[1]))[:max_tickers]
    for ticker, group in sorted(ranked):
        oldest = min(group, key=lambda i: str(i["date"]))
        spy = f" (SPY {float(oldest['spy_pct']):+.1f} %)" if oldest.get("spy_pct") is not None else ""
        lines.append(
            f"{ticker}: {describe(group)}; desde la foto mas antigua ({oldest['date']}) "
            f"{float(oldest['ret_pct']):+.1f} % en {oldest['sessions']} ses.{spy}."
        )
    lines.append("_Fotos solapadas de las mismas posiciones: describe lo ocurrido, no valida las reglas._")
    return lines
