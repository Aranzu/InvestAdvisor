"""Reglas de la estrategia v11 (``docs/ESTRATEGIA_v11.md``): capa de riesgo de cuenta.

Funcion pura: recibe las filas del panel de cumplimiento ya armadas (en su forma de
diccionario, la misma que va al JSON del ``stats``) y el estado previo, y devuelve el
panel v11 y el estado nuevo. No toca disco ni red.

Alcance de esta fase: stop duro, break-even, pesos, riesgo, alarma de -20 %, numero de
posiciones, caja y tope escalonado del factor IA. **Pendientes** (necesitan datos que el
panel no trae): F-Score, ranking de momentum, trailing Chandelier, regla de promediar a
la baja (R9) y re-entrada (R11).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from swing.core.calendar import SessionCalendar
from swing.core.models import FactorsConfig, V11Config

STATUS_STOP = "STOP_DURO_TOCADO"
STATUS_OVERWEIGHT = "SOBRE_PESO"
STATUS_OVERRISK = "SOBRE_RIESGO"
STATUS_ALARM = "ALARMA_REEVALUAR"
STATUS_AVG_DOWN = "PROMEDIO_A_LA_BAJA"
STATUS_OK = "OK"

ANCHOR_ENTRY = "entry"
ANCHOR_TRANSITION = "transition"


def hard_stop_pct(atr_pct: float | None, cfg: V11Config) -> float:
    """Distancia del stop duro bajo el ancla: el menor entre el tope y mult x ATR %."""
    if atr_pct is None or atr_pct <= 0:
        return cfg.hard_stop_max_pct
    return min(cfg.hard_stop_max_pct, cfg.hard_stop_atr_mult * atr_pct)


def factor_cap(today: dt.date, cfg: V11Config) -> float:
    """Tope del factor IA vigente hoy (escalon mas reciente con ``since <= today``)."""
    cap = cfg.factor_schedule[0].max_pct
    for step in cfg.factor_schedule:
        if step.since <= today:
            cap = step.max_pct
    return cap


def _num(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if number == number else None  # descarta NaN


#: Razones de split habituales; el inverso (split inverso) tambien se reconoce.
STANDARD_SPLITS = (2, 3, 4, 5, 6, 8, 10, 15, 20, 25, 30, 40, 50)
_SPLIT_TOLERANCE = 0.15
_VALUE_CONTINUITY = (0.7, 1.4)


def detect_split(
    last_price: float | None,
    price: float,
    last_value: float | None,
    value: float | None,
) -> float | None:
    """Factor de un split entre dos corridas, o ``None``.

    Un split cambia el precio por una razon estandar y deja el **valor** de la posicion
    casi igual (n acciones por 1 con precio / n). Un desplome real mueve ambos, asi que la
    continuidad del valor distingue un split de una caida. Devuelve ``n`` (n:1) o ``1/n``
    (split inverso); sin valores previos no se puede confirmar y no detecta nada.
    """
    if last_price is None or last_price <= 0.0 or price <= 0.0:
        return None
    if last_value is None or value is None or last_value <= 0.0 or value <= 0.0:
        return None
    low, high = _VALUE_CONTINUITY
    if not low <= value / last_value <= high:
        return None
    ratio = last_price / price
    for n in STANDARD_SPLITS:
        if abs(ratio / n - 1.0) <= _SPLIT_TOLERANCE:
            return float(n)
        if abs(ratio * n - 1.0) <= _SPLIT_TOLERANCE:
            return 1.0 / n
    return None


def _split_label(factor: float) -> str:
    return f"{factor:g}:1" if factor >= 1.0 else f"1:{1.0 / factor:g}"


def should_persist(today: dt.date, cfg: V11Config) -> bool:
    """El ledger solo se escribe desde ``start_date``: antes, el panel es una vista previa."""
    return today >= cfg.start_date


def evaluate(
    positions: Sequence[Mapping[str, Any]],
    *,
    cfg: V11Config,
    today: dt.date,
    ledger: Mapping[str, Mapping[str, Any]],
    factor_tickers: Collection[str],
    cash_pct: float | None,
    drawdown_pct: float | None,
    closed: Mapping[str, Mapping[str, Any]] | None = None,
    spy_vs_sma200_pct: float | None = None,
) -> dict[str, Any]:
    """Panel v11 por posicion y resumen, mas el ledger y las salidas (R11) actualizados.

    ``ledger`` vacio = migracion: cada posicion abierta se ancla a su precio de hoy
    (stop nuevo desde hoy). Con ledger no vacio, un ticker nuevo se ancla a su entrada.
    """
    bootstrap = not ledger
    calendar = SessionCalendar.us()
    new_ledger: dict[str, dict[str, Any]] = {}
    rows: list[dict[str, Any]] = []
    splits: list[str] = []

    for item in positions:
        ticker = str(item.get("ticker") or "")
        price = _num(item.get("price"))
        entry = _num(item.get("entry"))
        atr_pct = _num(item.get("atr_pct"))
        weight = _num(item.get("weight_equity_pct")) or 0.0
        if not ticker or price is None or price <= 0:
            # Sin precio hoy (fallo de descarga): la posicion sigue abierta, asi que su ancla y
            # su stop se conservan; si se descartaran, el stop "solo sube" se perderia.
            if ticker and ticker in ledger:
                new_ledger[ticker] = dict(ledger[ticker])
            continue

        stop_pct = hard_stop_pct(atr_pct, cfg)
        value_clp = _num(item.get("value_clp"))
        prior = dict(ledger.get(ticker) or {})
        split_factor: float | None = None
        if prior:
            split_factor = detect_split(
                _num(prior.get("last_price")), price, _num(prior.get("last_value_clp")), value_clp
            )
            scale = split_factor or 1.0  # los niveles del ledger estan en precio previo al split
            anchor_kind = str(prior.get("anchor") or ANCHOR_ENTRY)
            anchor_price = float(prior["anchor_price"]) / scale
            anchor_date = str(prior.get("anchor_date") or today.isoformat())
            r_unit = float(prior["r_unit"]) / scale
            prior_stop = float(prior["hard_stop"]) / scale
            peak = max(float(prior.get("peak_price") or prior["anchor_price"]) / scale, price)
            alarm_date = prior.get("alarm_date")
            if split_factor is not None:
                splits.append(f"{ticker} {_split_label(split_factor)}")
        else:
            use_entry = not bootstrap and entry is not None and entry > 0
            anchor_kind = ANCHOR_ENTRY if use_entry else ANCHOR_TRANSITION
            anchor_price = float(entry) if use_entry and entry is not None else price
            anchor_date = today.isoformat()
            r_unit = anchor_price * stop_pct / 100.0
            prior_stop = 0.0
            peak = max(anchor_price, price)
            alarm_date = None

        initial = anchor_price * (1.0 - stop_pct / 100.0)
        levels: list[tuple[float, str]] = [(initial, "inicial")]
        if prior_stop > 0.0:
            levels.append((prior_stop, "previo"))
        break_even = anchor_price + cfg.breakeven_r * r_unit
        if peak >= break_even:
            levels.append((anchor_price, "break-even"))
        # Trailing Chandelier (R3): maximo de 20 ruedas - N x ATR14, solo desde +trailing_start_r.
        high_20 = _num(item.get("high_20"))
        atr_abs = _num(item.get("atr"))
        trailing: float | None = None
        if (
            high_20 is not None
            and atr_abs is not None
            and atr_abs > 0.0
            and peak >= anchor_price + cfg.trailing_start_r * r_unit
        ):
            level = high_20 - cfg.trailing_atr_mult * atr_abs
            if level < price:  # un nivel sobre el precio no es colocable
                trailing = level
                levels.append((level, "trailing"))
        stop, stop_source = max(levels, key=lambda pair: pair[0])

        dist_pct = (price - stop) / price * 100.0
        risk_pct = weight * max(0.0, dist_pct) / 100.0
        ret_entry = (price / entry - 1.0) * 100.0 if entry is not None and entry > 0 else None
        max_open_weight = min(cfg.risk_per_position_pct / stop_pct * 100.0, cfg.max_weight_hold_pct)

        alarm = ret_entry is not None and ret_entry <= -cfg.alarm_loss_pct + 1e-9
        if alarm and not alarm_date:
            alarm_date = today.isoformat()
        elif not alarm:
            alarm_date = None
        alarm_sessions = (
            calendar.sessions_between(dt.date.fromisoformat(str(alarm_date)), today) if alarm_date else None
        )

        averaged = str(item.get("averaged_down") or "").lower() == "si"
        avg_lot = f"{item.get('avg_down_lot_date') or '?'} a {item.get('avg_down_lot_price')}" if averaged else None
        touched = price <= stop
        overweight = weight > cfg.max_weight_hold_pct
        overrisk = risk_pct > cfg.risk_per_position_pct
        flags = [
            flag
            for flag, on in (
                (STATUS_STOP, touched),
                (STATUS_OVERWEIGHT, overweight),
                (STATUS_OVERRISK, overrisk),
                (STATUS_ALARM, alarm),
                (STATUS_AVG_DOWN, averaged),
            )
            if on
        ]
        rows.append(
            {
                "ticker": ticker,
                "price": price,
                "entry": entry,
                "atr_pct": atr_pct,
                "weight_equity_pct": weight,
                "ret_entry_pct": ret_entry,
                "anchor": anchor_kind,
                "anchor_price": anchor_price,
                "stop_pct": stop_pct,
                "hard_stop": stop,
                "stop_source": stop_source,
                "trailing_stop": trailing,
                "avg_down_lot": avg_lot,
                "stop_dist_pct": dist_pct,
                "risk_pct": risk_pct,
                "max_open_weight_pct": max_open_weight,
                "trim_to_pct": cfg.max_weight_hold_trim_pct if overweight else None,
                "alarm_sessions": alarm_sessions,
                "alarm_overdue": alarm_sessions is not None and alarm_sessions > cfg.alarm_review_sessions,
                "flags": flags,
                "status": flags[0] if flags else STATUS_OK,
            }
        )
        new_ledger[ticker] = {
            "anchor": anchor_kind,
            "anchor_price": anchor_price,
            "anchor_date": anchor_date,
            "r_unit": r_unit,
            "hard_stop": stop,
            "peak_price": peak,
            "alarm_date": alarm_date,
            "last_price": price,
            "last_value_clp": value_clp,
        }

    # R11: una posicion que estaba en el ledger y ya no esta se cerro; si su ultimo cierre estaba en o
    # bajo el stop duro, salio por stop y espera ``reentry_cooldown_sessions`` antes de volver.
    now_held = {str(item.get("ticker") or "") for item in positions}
    new_closed: dict[str, dict[str, Any]] = {k: dict(v) for k, v in (closed or {}).items() if k not in now_held}
    for ticker, prior_entry in ledger.items():
        if ticker in now_held:
            continue
        last = _num(prior_entry.get("last_price"))
        stop_before = _num(prior_entry.get("hard_stop"))
        by_stop = last is not None and stop_before is not None and last <= stop_before
        new_closed[ticker] = {"date": today.isoformat(), "reason": "stop" if by_stop else "salida", "last_price": last}
    reentry_wait = reentry_blocked(new_closed, today, cfg)

    factor_set = set(factor_tickers)
    factor_pct = sum(r["weight_equity_pct"] for r in rows if r["ticker"] in factor_set)
    cap = factor_cap(today, cfg)
    open_risk = sum(r["risk_pct"] for r in rows)
    count = len(rows)
    defensive = drawdown_pct is not None and abs(drawdown_pct) >= cfg.defensive_drawdown_pct

    blocks: list[str] = []
    if count > cfg.max_positions:
        blocks.append(f"posiciones {count} > {cfg.max_positions}")
    if factor_pct > cap:
        blocks.append(f"factor {cfg.factor_name} {factor_pct:.1f}% > {cap:g}% (solo compras en el factor)")
    if open_risk > cfg.max_open_risk_pct:
        blocks.append(f"riesgo abierto {open_risk:.1f}% > {cfg.max_open_risk_pct:g}%")
    if defensive:
        blocks.append("modo defensivo por caida del patrimonio")
    if spy_vs_sma200_pct is not None and spy_vs_sma200_pct < 0:
        blocks.append(f"SPY bajo su SMA200 ({spy_vs_sma200_pct:+.1f} %)")

    summary = {
        "positions": count,
        "max_positions": cfg.max_positions,
        "open_risk_pct": open_risk,
        "max_open_risk_pct": cfg.max_open_risk_pct,
        "cash_pct": cash_pct,
        "cash_target_pct": cfg.cash_target_pct,
        "factor_name": cfg.factor_name,
        "factor_pct": factor_pct,
        "factor_cap_pct": cap,
        "drawdown_pct": drawdown_pct,
        "defensive": defensive,
        "spy_vs_sma200_pct": spy_vs_sma200_pct,
        "stop_touched": [r["ticker"] for r in rows if STATUS_STOP in r["flags"]],
        "alarms": [r["ticker"] for r in rows if STATUS_ALARM in r["flags"]],
        "overweight": [r["ticker"] for r in rows if STATUS_OVERWEIGHT in r["flags"]],
        "overrisk": [r["ticker"] for r in rows if STATUS_OVERRISK in r["flags"]],
        "avg_down": [f"{r['ticker']} ({r['avg_down_lot']})" for r in rows if STATUS_AVG_DOWN in r["flags"]],
        "reentry_wait": [f"{ticker} (faltan {left} sesiones)" for ticker, left in sorted(reentry_wait.items())],
        "buy_blocks": blocks,
        "splits": splits,
        "bootstrap": bootstrap,
        "pending": [],
    }
    return {"positions": rows, "summary": summary, "ledger": new_ledger, "closed": new_closed}


def reentry_blocked(closed: Mapping[str, Mapping[str, Any]], today: dt.date, cfg: V11Config) -> dict[str, int]:
    """Tickers que salieron por stop y aun no cumplen la espera (R11): ``{ticker: sesiones que faltan}``."""
    calendar = SessionCalendar.us()
    out: dict[str, int] = {}
    for ticker, event in closed.items():
        if event.get("reason") != "stop":
            continue
        try:
            day = dt.date.fromisoformat(str(event.get("date")))
        except ValueError:
            continue
        left = cfg.reentry_cooldown_sessions - calendar.sessions_between(day, today)
        if left > 0:
            out[ticker] = left
    return out


def factors_with_cap(factors: FactorsConfig, cfg: V11Config, *, today: dt.date) -> FactorsConfig:
    """``factors.yaml`` con el tope escalonado vigente para el factor IA (v11.yaml es la unica fuente)."""
    cap = factor_cap(today, cfg)
    spec = factors.factors.get(cfg.factor_name)
    if spec is None:
        return factors
    new_factors = {**factors.factors, cfg.factor_name: spec.model_copy(update={"max_pct": cap})}
    return factors.model_copy(
        update={
            "factors": new_factors,
            "max_factor_pct": max(cap, factors.max_factor_pct),
            "max_theme_pct": cfg.max_theme_pct,
        }
    )
