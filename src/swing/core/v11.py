"""Reglas de la estrategia v11 (``docs/ESTRATEGIA_v11.md``): capa de riesgo de cuenta.

Funcion pura: recibe las filas del panel de cumplimiento ya armadas (en su forma de
diccionario, la misma que va al JSON del ``stats``) y el estado previo, y devuelve el
panel v11 y el estado nuevo. No toca disco ni red.

Alcance: stop duro, break-even, trailing Chandelier, pesos, riesgo (por posicion, total y
del factor IA), alarma de -20 %, promedio a la baja (R9), re-entrada (R11), numero de
posiciones, caja, tope escalonado del factor IA y destino del aporte (R12). La seleccion
(F-Score, momentum) vive en ``screen``.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from swing.core.calendar import SessionCalendar
from swing.core.models import FactorsConfig, V11Config

STATUS_STOP = "STOP_DURO_TOCADO"
STATUS_OVERWEIGHT = "SOBRE_PESO"
STATUS_OVERRISK = "SOBRE_RIESGO"
STATUS_ALARM = "ALARMA_REEVALUAR"
STATUS_AVG_DOWN = "PROMEDIO_A_LA_BAJA"
STATUS_STAGNANT = "ESTANCADA"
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
_SPLIT_PRICE_BAND = 0.4  # el precio puede moverse hasta 40 % ademas del split (un compra/venta no es un split)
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
    # El precio mezcla el split con el movimiento del dia (un split 8:1 con -16 % ese dia da 9,5).
    # El cociente de acciones (precio previo / precio x valor / valor previo) aisla el split.
    shares_ratio = ratio * value / last_value
    for n in STANDARD_SPLITS:
        if abs(shares_ratio / n - 1.0) <= _SPLIT_TOLERANCE and abs(ratio / n - 1.0) <= _SPLIT_PRICE_BAND:
            return float(n)
        if abs(shares_ratio * n - 1.0) <= _SPLIT_TOLERANCE and abs(ratio * n - 1.0) <= _SPLIT_PRICE_BAND:
            return 1.0 / n
    return None


def _split_label(factor: float) -> str:
    return f"{factor:g}:1" if factor >= 1.0 else f"1:{1.0 / factor:g}"


def should_persist(today: dt.date, cfg: V11Config) -> bool:
    """El ledger solo se escribe desde ``start_date``: antes, el panel es una vista previa."""
    return today >= cfg.start_date


@dataclass(frozen=True, slots=True)
class StopResult:
    """Stop vigente de una posicion, con su origen y los umbrales de la escalera de proteccion."""

    stop: float
    source: str
    trailing: float | None
    base: float
    break_even_from: float | None
    lock_from: float | None
    trailing_from: float


#: Ventana del Chandelier (ruedas) y de la regla ``chandelier_high = since_anchor``.
CHANDELIER_WINDOW = 20


def protective_stop(
    cfg: V11Config,
    *,
    price: float,
    anchor_price: float,
    entry: float | None,
    r_unit: float,
    stop_pct: float,
    prior_stop: float,
    peak: float,
    high_20: float | None,
    atr_abs: float | None,
    sessions_held: int | None = None,
) -> StopResult:
    """Stop de hoy: el mayor entre el inicial (R2), el previo y, si estan activos, el break-even, la ganancia asegurada y el Chandelier.

    Funcion pura, compartida por ``evaluate`` (review) y por el backtest de salidas, para que lo que se mide
    sea exactamente lo que se ejecuta. La proteccion se mide desde la **entrada real** (sin entrada, desde el
    ancla) y en multiplos de ``r_unit``; una posicion en perdida no activa nada. ``peak`` es el maximo desde el
    ancla y solo sube, asi que la regla no vende por lo ocurrido antes de la primera sesion v11.
    """
    initial = anchor_price * (1.0 - stop_pct / 100.0)
    levels: list[tuple[float, str]] = [(initial, "inicial")]
    if prior_stop > 0.0:
        levels.append((prior_stop, "previo"))
    base = entry if entry is not None and entry > 0 else anchor_price
    break_even_from = base + cfg.breakeven_r * r_unit if cfg.breakeven_r is not None else None
    lock_from = base + cfg.lock_start_r * r_unit if cfg.lock_start_r is not None else None
    trailing_from = base + cfg.trailing_start_r * r_unit
    # Break-even y asegurar ganancia son opcionales (``null`` en v11.yaml los apaga): el backtest de salidas
    # mostro que cuestan ~2 puntos de retorno por operacion frente a dar holgura (stop y Chandelier mas anchos).
    if break_even_from is not None and peak >= break_even_from:
        levels.append((base, "break-even"))
    # Escalera de ganancia: desde +lock_start_r el stop asegura una fraccion de la ganancia maxima (peak).
    if lock_from is not None and peak >= lock_from and cfg.lock_fraction > 0.0:
        levels.append((base + cfg.lock_fraction * (peak - base), "asegura-ganancia"))
    # Trailing Chandelier (R3): maximo reciente - N x ATR14, solo desde +trailing_start_r sobre la base.
    # ``since_anchor``: mientras la posicion tenga menos de 20 ruedas desde el ancla, el maximo son los cierres
    # desde el ancla (las 20 ruedas incluirian dias anteriores a la posicion o a la primera sesion v11).
    high = high_20
    if cfg.chandelier_high == "since_anchor" and sessions_held is not None and sessions_held < CHANDELIER_WINDOW:
        high = peak
    trailing: float | None = None
    if high is not None and atr_abs is not None and atr_abs > 0.0 and peak >= trailing_from:
        level = high - cfg.trailing_atr_mult * atr_abs
        if level < price:  # un nivel sobre el precio no es colocable
            trailing = level
            levels.append((level, "trailing"))
    stop, source = max(levels, key=lambda pair: pair[0])
    return StopResult(stop, source, trailing, base, break_even_from, lock_from, trailing_from)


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
    equity_clp: float | None = None,
) -> dict[str, Any]:
    """Panel v11 por posicion y resumen, mas el ledger y las salidas (R11) actualizados.

    ``ledger`` vacio = migracion: cada posicion abierta se ancla a su precio de hoy
    (stop nuevo desde hoy). Con ledger no vacio, un ticker nuevo se ancla a su entrada.
    """
    bootstrap = not ledger
    reducing = reduction_target(cfg, today) is not None
    calendar = SessionCalendar.us()
    regime_off = spy_vs_sma200_pct is not None and spy_vs_sma200_pct < 0
    entry_scale = cfg.regime_entry_scale if regime_off and cfg.regime_mode == "scale" else 1.0
    new_ledger: dict[str, dict[str, Any]] = {}
    rows: list[dict[str, Any]] = []
    splits: list[str] = []

    core_set, gold_set, bond_set = set(cfg.core_tickers), set(cfg.gold_tickers), set(cfg.bond_tickers)
    outside = core_set | gold_set | bond_set
    for item in positions:
        ticker = str(item.get("ticker") or "")
        if ticker in outside:
            continue  # nucleo y defensivo: sin stop, alarma ni peso maximo (se cuentan abajo)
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

        sessions_held = calendar.sessions_between(dt.date.fromisoformat(anchor_date), today)
        result = protective_stop(
            cfg,
            price=price,
            anchor_price=anchor_price,
            entry=entry,
            r_unit=r_unit,
            stop_pct=stop_pct,
            prior_stop=prior_stop,
            peak=peak,
            high_20=_num(item.get("high_20")),
            atr_abs=_num(item.get("atr")),
            sessions_held=sessions_held,
        )
        stop, stop_source, trailing = result.stop, result.source, result.trailing
        base, break_even_from = result.base, result.break_even_from
        lock_from, trailing_from = result.lock_from, result.trailing_from

        dist_pct = (price - stop) / price * 100.0
        risk_pct = weight * max(0.0, dist_pct) / 100.0
        ret_entry = (price / entry - 1.0) * 100.0 if entry is not None and entry > 0 else None
        open_cap = cfg.max_weight_open_pct if cfg.max_weight_open_pct is not None else cfg.max_weight_hold_pct
        max_open_weight = min(cfg.risk_per_position_pct * entry_scale / stop_pct * 100.0, open_cap)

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
        first_entry = _first_entry_date(item.get("first_entry"))
        held_sessions = calendar.sessions_between(first_entry, today) if first_entry is not None else None
        stagnant = (
            cfg.stagnation_sessions is not None
            and held_sessions is not None
            and held_sessions >= cfg.stagnation_sessions
            and ret_entry is not None
            and -cfg.alarm_loss_pct < ret_entry < cfg.stagnation_max_ret_pct
            and not touched
        )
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
                (STATUS_STAGNANT, stagnant),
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
                "r_unit": r_unit,
                # Niveles de proteccion (la estrategia no tiene take profit fijo): desde aqui el stop sube.
                "trailing_from": trailing_from,
                "breakeven_from": break_even_from,
                "lock_from": lock_from,
                "protect_base": base,
                "hard_stop": stop,
                "stop_source": stop_source,
                "trailing_stop": trailing,
                "avg_down_lot": avg_lot,
                "stop_dist_pct": dist_pct,
                "risk_pct": risk_pct,
                "max_open_weight_pct": max_open_weight,
                "value_clp": value_clp,
                "held_sessions": held_sessions,
                "take_profit": _take_profit(price, entry, cfg),
                "trim_mode": "order" if cfg.overweight_orders else "suggest",
                "above_sma20": (_num(item.get("price_vs_sma20_pct")) or 0.0) > 0.0
                if item.get("price_vs_sma20_pct") is not None
                else None,
                "trim_to_pct": cfg.max_weight_hold_trim_pct if overweight else None,
                "trim_ladder": [] if reducing else _trim_ladder(price, weight, cfg, ticker, entry),
                "trim_reason": _trim_reason(ticker, overweight, cfg),
                "trim_after_pct": _trim_after(ticker, weight, overweight, cfg),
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
    now_held = {str(item.get("ticker") or "") for item in positions if str(item.get("ticker") or "") not in outside}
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
    factor_risk = sum(r["risk_pct"] for r in rows if r["ticker"] in factor_set)
    cap = factor_cap(today, cfg)
    open_risk = sum(r["risk_pct"] for r in rows)
    count = len(rows)
    defensive = drawdown_pct is not None and abs(drawdown_pct) >= cfg.defensive_drawdown_pct

    other_pct = sum(r["weight_equity_pct"] for r in rows if r["ticker"] not in factor_set)

    def _bucket(names: set[str]) -> float:
        return sum(
            (_num(item.get("weight_equity_pct")) or 0.0) for item in positions if str(item.get("ticker")) in names
        )

    core_pct, gold_pct, bond_pct = _bucket(core_set), _bucket(gold_set), _bucket(bond_set)
    stress_loss = (
        factor_pct * cfg.stress_factor_shock_pct
        + other_pct * cfg.stress_other_shock_pct
        + core_pct * cfg.stress_core_shock_pct
        + gold_pct * cfg.stress_gold_shock_pct
        + bond_pct * cfg.stress_bond_shock_pct
    ) / 100.0
    allocation = {
        "core_pct": core_pct,
        "satellite_pct": factor_pct + other_pct,
        "gold_pct": gold_pct,
        "bond_pct": bond_pct,
        "defensive_pct": gold_pct + bond_pct,
        "cash_pct": cash_pct,
        "core_target_pct": cfg.core_target_pct,
        "defensive_target_pct": cfg.defensive_target_pct,
        "satellite_max_pct": cfg.satellite_max_pct,
    }

    blocks: list[str] = []
    # Bloqueos generales: frenan toda compra, tambien sumar a posiciones abiertas.
    general: list[str] = []
    if cfg.max_open_risk_pct is not None and open_risk > cfg.max_open_risk_pct:
        general.append(f"riesgo abierto {open_risk:.1f}% > {cfg.max_open_risk_pct:g}%")
    if cfg.max_stress_loss_pct is not None and stress_loss > cfg.max_stress_loss_pct:
        general.append(f"perdida en estres {stress_loss:.1f}% > {cfg.max_stress_loss_pct:g}%")
    if defensive:
        general.append("modo defensivo por caida del patrimonio")
    regime_note = (
        f"SPY bajo su SMA200 ({spy_vs_sma200_pct:+.1f} %)" if regime_off and spy_vs_sma200_pct is not None else ""
    )
    if regime_note and cfg.regime_mode == "block":
        general.append(regime_note)
    satellite_pct = factor_pct + other_pct
    satellite_full = cfg.satellite_max_pct is not None and satellite_pct >= cfg.satellite_max_pct
    if satellite_full:
        blocks.append(
            f"satelite {satellite_pct:.1f}% >= tope {cfg.satellite_max_pct:g}% (sin compras de acciones; el aporte va al "
            "nucleo y al defensivo; las posiciones se mantienen hasta su stop o tesis rota)"
        )
    if count > cfg.max_positions:
        blocks.append(f"posiciones {count} > {cfg.max_positions}")
    if factor_pct > cap:
        blocks.append(f"factor {cfg.factor_name} {factor_pct:.1f}% > {cap:g}% (solo compras en el factor)")
    if cfg.max_factor_risk_pct is not None and factor_risk > cfg.max_factor_risk_pct:
        blocks.append(
            f"riesgo del factor {cfg.factor_name} {factor_risk:.1f}% > {cfg.max_factor_risk_pct:g}% "
            "(solo compras en el factor)"
        )
    blocks += general
    reduction = satellite_reduction(rows, cfg=cfg, today=today, satellite_pct=satellite_pct, cash_pct=cash_pct)
    trims = (
        []
        if reduction is not None
        else opportunistic_trims(
            rows,
            cfg=cfg,
            factor_tickers=factor_set,
            reduce_needed=bool(
                (cfg.max_stress_loss_pct is not None and stress_loss > cfg.max_stress_loss_pct)
                or factor_pct > cap
                or any(STATUS_OVERWEIGHT in r["flags"] for r in rows)
            ),
            factor_over=factor_pct > cap,
        )
    )
    # El aporte mensual tambien va a caja con el regimen en contra, aunque no bloquee compras (modo ``scale``).
    contribution_blocks = list(general) + ([regime_note] if regime_note and cfg.regime_mode == "scale" else [])
    contribution = contribution_plan(
        rows,
        cfg=cfg,
        factor_tickers=factor_set,
        cash_pct=cash_pct,
        general_blocks=contribution_blocks,
        positions=count,
        allocation=allocation,
        satellite_full=satellite_full,
        reducing=reduction is not None,
    )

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
        "factor_risk_pct": factor_risk,
        "max_factor_risk_pct": cfg.max_factor_risk_pct,
        "stress_loss_pct": stress_loss,
        "allocation": allocation,
        "opportunistic_trims": trims,
        "satellite_reduction": reduction,
        "convergence": convergence_plan(
            cfg, allocation=allocation, stress_loss=stress_loss, equity_clp=equity_clp, today=today
        ),
        "max_stress_loss_pct": cfg.max_stress_loss_pct,
        "regime_off": regime_off,
        "regime_mode": cfg.regime_mode,
        "entry_risk_scale": entry_scale,
        "contribution": contribution,
        "drawdown_pct": drawdown_pct,
        "defensive": defensive,
        "spy_vs_sma200_pct": spy_vs_sma200_pct,
        "stop_touched": [r["ticker"] for r in rows if STATUS_STOP in r["flags"]],
        "alarms": [r["ticker"] for r in rows if STATUS_ALARM in r["flags"]],
        "overweight": [r["ticker"] for r in rows if STATUS_OVERWEIGHT in r["flags"]],
        "overrisk": [r["ticker"] for r in rows if STATUS_OVERRISK in r["flags"]],
        "stagnant": [r["ticker"] for r in rows if STATUS_STAGNANT in r["flags"]],
        "avg_down": [f"{r['ticker']} ({r['avg_down_lot']})" for r in rows if STATUS_AVG_DOWN in r["flags"]],
        "reentry_wait": [f"{ticker} (faltan {left} sesiones)" for ticker, left in sorted(reentry_wait.items())],
        "buy_blocks": blocks,
        "splits": splits,
        "bootstrap": bootstrap,
        "pending": [],
    }
    return {"positions": rows, "summary": summary, "ledger": new_ledger, "closed": new_closed}


def contribution_plan(
    rows: Sequence[Mapping[str, Any]],
    *,
    cfg: V11Config,
    factor_tickers: Collection[str],
    cash_pct: float | None,
    general_blocks: Sequence[str],
    positions: int,
    allocation: Mapping[str, Any] | None = None,
    satellite_full: bool = False,
    reducing: bool = False,
) -> dict[str, Any]:
    """R12: a donde va el aporte mensual. Diversifica con dinero nuevo, sin vender nada.

    - Con un bloqueo general de compras, el aporte entero queda en caja: la caja sube y, como los pesos
      se miden sobre el patrimonio, el riesgo abierto baja sin cerrar posiciones.
    - Si no, ``contribution_cash_share_pct`` va a caja mientras este bajo su objetivo, y el resto a las
      posiciones **fuera del factor** en estado ``OK`` con cupo (peso bajo su maximo al abrir), las de
      mas cupo primero. Sin candidatas: a caja, o a una compra nueva fuera del factor via ``screen`` si
      hay cupo de posiciones.
    """
    below_target = cash_pct is not None and cash_pct < cfg.cash_target_pct
    # Nucleo y defensivo (si hay objetivos): reciben el aporte aunque el satelite este bloqueado, porque bajan el estres.
    buckets = _bucket_gaps(allocation)
    if buckets:
        # R15: mientras se reduce el satelite, la caja se completa con las ventas del tramo y el aporte va entero al nucleo y
        # al defensivo (el backtest de transicion: mandar la mitad a caja en modo defensivo dejaba la cartera algo peor).
        cash_share = cfg.contribution_cash_share_pct if below_target and not reducing else 0.0
        reason = "nucleo y defensivo bajo su objetivo (el satelite no recibe aportes)"
        if reducing:
            reason += "; la caja se completa con las ventas del tramo"
        if general_blocks:
            reason = "satelite bloqueado (" + "; ".join(general_blocks) + "); " + reason
        return {"cash_share_pct": cash_share, "candidates": [], "buckets": buckets, "reason": reason}
    if general_blocks:
        return {
            "cash_share_pct": 100.0,
            "candidates": [],
            "reason": "compras bloqueadas (" + "; ".join(general_blocks) + "): todo el aporte a caja",
        }
    if satellite_full:
        # Nucleo y defensivo ya en su objetivo y el satelite en su tope: el aporte va al nucleo (el que lleva el retorno).
        cash_share = cfg.contribution_cash_share_pct if below_target else 0.0
        return {
            "cash_share_pct": cash_share,
            "candidates": [],
            "buckets": [{"bucket": "nucleo", "gap_pct": 0.0}],
            "reason": "satelite en su tope: el aporte va al nucleo (sin compras de acciones)",
        }
    cash_share = cfg.contribution_cash_share_pct if below_target else 0.0
    factor_set = set(factor_tickers)
    eligible = [
        row
        for row in rows
        if row["ticker"] not in factor_set
        and row["status"] == STATUS_OK
        and row["weight_equity_pct"] < row["max_open_weight_pct"]
    ]
    eligible.sort(key=lambda row: row["max_open_weight_pct"] - row["weight_equity_pct"], reverse=True)
    candidates = [
        {"ticker": row["ticker"], "room_pct": row["max_open_weight_pct"] - row["weight_equity_pct"]}
        for row in eligible[: cfg.contribution_max_candidates]
    ]
    if candidates:
        reason = "posiciones fuera del factor con cupo"
    elif positions < cfg.max_positions:
        reason = "sin posiciones fuera del factor con cupo: compra nueva fuera del factor via screen, o caja"
    else:
        cash_share = 100.0
        reason = "sin posiciones fuera del factor con cupo ni cupo de posiciones: a caja"
    if below_target and cash_share < 100.0:
        reason += f"; {cash_share:g} % a caja hasta el objetivo de {cfg.cash_target_pct:g} %"
    return {"cash_share_pct": cash_share, "candidates": candidates, "reason": reason}


def _trim_fraction(ticker: str, weight: float, overweight: bool, cfg: V11Config) -> float:
    """Fraccion de la posicion que vende la escalera: la elegida por el usuario o, si no, el exceso de peso."""
    chosen = cfg.reduce_positions_pct.get(ticker)
    if chosen is not None:
        return min(1.0, chosen / 100.0)
    goal = cfg.reduce_to_weight_pct.get(ticker)
    if goal is not None and weight > 0.0:
        return max(0.0, (weight - goal) / weight)
    if overweight and weight > 0.0:
        return max(0.0, (weight - cfg.max_weight_hold_trim_pct) / weight)
    return 0.0


def _trim_reason(ticker: str, overweight: bool, cfg: V11Config) -> str | None:
    if ticker in cfg.reduce_positions_pct:
        return "reduccion elegida"
    if ticker in cfg.reduce_to_weight_pct and not overweight:
        return "peso objetivo"
    return "sobrepeso" if overweight else None


def _trim_after(ticker: str, weight: float, overweight: bool, cfg: V11Config) -> float | None:
    fraction = _trim_fraction(ticker, weight, overweight, cfg)
    return weight * (1.0 - fraction) if fraction > 0.0 else None


def _trim_ladder(
    price: float, weight: float, cfg: V11Config, ticker: str, entry: float | None = None
) -> list[dict[str, float]]:
    """Tramos de venta limite: ``[{price, fraction, step_pct, vs_entry_pct}]``; ``fraction`` es de la posicion entera.

    Cubre el exceso de peso (sobrepeso) o el % que el usuario eligio reducir (``reduce_positions_pct``); nunca mas.
    """
    price_override = cfg.trim_price_steps_overrides.get(ticker)
    anchored = cfg.trim_ladder_anchor == "entry" and entry is not None and entry > 0.0 and not price_override
    steps = price_override or (
        (cfg.trim_entry_steps_overrides.get(ticker) or cfg.trim_entry_steps_pct)
        if anchored
        else cfg.trim_limit_steps_pct
    )
    overweight = weight > cfg.max_weight_hold_pct
    fraction = _trim_fraction(ticker, weight, overweight, cfg)
    if not steps or weight <= 0.0 or fraction <= 0.0:
        return []
    floor = price * (1.0 + cfg.trim_min_above_price_pct / 100.0)
    legs: list[dict[str, float]] = []
    for step in steps:
        level = max(float(entry) * (1.0 + step / 100.0), floor) if anchored and entry else price * (1.0 + step / 100.0)
        vs_entry = (level / entry - 1.0) * 100.0 if entry and entry > 0.0 else float("nan")
        legs.append({"step_pct": step, "price": level, "fraction": fraction / len(steps), "vs_entry_pct": vs_entry})
    return legs


def reduction_target(cfg: V11Config, today: dt.date) -> tuple[int, float] | None:
    """R15: ``(tramo, meta del satelite en % del patrimonio)`` del mes de ``today``; ``None`` si no rige."""
    red = cfg.satellite_reduction
    if red is None or cfg.satellite_max_pct is None or today < red.start:
        return None
    months = (today.year - red.start.year) * 12 + today.month - red.start.month
    if months >= red.tranches:
        return None  # regla terminada: el resto lo hacen los aportes y los stops
    final = _reduction_final(cfg)
    step = months + 1
    target = red.from_pct - (red.from_pct - final) * step / red.tranches
    return step, max(target, final)


def _reduction_final(cfg: V11Config) -> float:
    red = cfg.satellite_reduction
    final = red.to_pct if red is not None and red.to_pct is not None else cfg.satellite_max_pct
    return float(final if final is not None else 0.0)


def _water_fill(weights: Sequence[float], need: float) -> float:
    """Nivel ``L`` tal que la suma de ``max(0, w - L)`` sea ``need`` (recorta primero las mas grandes)."""
    ordered = sorted((w for w in weights if w > 0.0), reverse=True)
    if not ordered or need <= 0.0:
        return ordered[0] if ordered else 0.0
    total = 0.0
    for i, w in enumerate(ordered):
        total += w
        level = (total - need) / (i + 1)
        if i + 1 == len(ordered) or level >= ordered[i + 1]:
            return max(level, 0.0)
    return 0.0


def satellite_reduction(
    rows: Sequence[Mapping[str, Any]],
    *,
    cfg: V11Config,
    today: dt.date,
    satellite_pct: float,
    cash_pct: float | None,
) -> dict[str, Any] | None:
    """R15: ventas del tramo del mes para llevar el satelite a la meta del mes (sin esperar rebotes ni plazo extra).

    Orden: lo que el usuario eligio vender completo (``reduce_positions_pct``), y despues se recorta desde la posicion de mayor
    peso hacia abajo (todas quedan en el mismo peso maximo). Las de stop tocado ya se venden por R10 y cuentan como vendidas.
    Es idempotente: si ya vendiste el tramo, la siguiente corrida del mes no pide mas.
    """
    target = reduction_target(cfg, today)
    if target is None or cfg.satellite_reduction is None:
        return None
    step, goal = target
    need = (
        satellite_pct - goal - sum(float(r.get("weight_equity_pct") or 0.0) for r in rows if STATUS_STOP in r["flags"])
    )
    live = [r for r in rows if STATUS_STOP not in r["flags"] and float(r.get("weight_equity_pct") or 0.0) > 0.0]
    left = {str(r["ticker"]): float(r["weight_equity_pct"]) for r in live}
    sold: dict[str, tuple[float, str]] = {}
    chosen = sorted((r for r in live if r["ticker"] in cfg.reduce_positions_pct), key=lambda r: -left[str(r["ticker"])])
    for r in chosen:
        if need <= 1e-9:
            break
        ticker = str(r["ticker"])
        amount = min(need, left[ticker] * min(1.0, cfg.reduce_positions_pct[ticker] / 100.0))
        sold[ticker] = (amount, "venta completa elegida")
        left[ticker] -= amount
        need -= amount
    if need > 1e-9:
        level = _water_fill(list(left.values()), need)
        for ticker, weight in left.items():
            if weight > level + 1e-9:
                prev = sold.get(ticker, (0.0, ""))[0]
                sold[ticker] = (prev + weight - level, sold.get(ticker, (0.0, f"recorte a {level:.1f} %"))[1])
                left[ticker] = level
    by_ticker = {str(r["ticker"]): r for r in live}
    sales = []
    for ticker, (pp, reason) in sorted(sold.items(), key=lambda kv: -kv[1][0]):
        row = by_ticker[ticker]
        weight = float(row["weight_equity_pct"])
        value = _num(row.get("value_clp")) or 0.0
        if pp <= 0.005:
            continue
        sales.append(
            {
                "ticker": ticker,
                "fraction": min(1.0, pp / weight),
                "value_clp": value * min(1.0, pp / weight),
                "weight_pct": weight,
                "weight_after_pct": max(0.0, weight - pp),
                "reason": reason,
                "ret_entry_pct": row.get("ret_entry_pct"),
            }
        )
    cash_gap = max(0.0, cfg.cash_target_pct - cash_pct) if cash_pct is not None else 0.0
    return {
        "step": step,
        "tranches": cfg.satellite_reduction.tranches,
        "target_pct": goal,
        "satellite_pct": satellite_pct,
        "need_pct": max(0.0, satellite_pct - goal),
        "cash_gap_pct": cash_gap,
        "sales": sales,
    }


def reduction_line(plan: Mapping[str, Any] | None, volumes: Mapping[str, Any] | None = None) -> str:
    """Una linea legible del tramo del mes (stats y review)."""
    if not plan:
        return ""
    head = (
        f"Reduccion del satelite (R15), tramo {plan.get('step')} de {plan.get('tranches')}: meta del mes "
        f"{float(plan.get('target_pct') or 0.0):.1f} % del patrimonio (hoy {float(plan.get('satellite_pct') or 0.0):.1f} %)"
    )
    sales = [s for s in plan.get("sales") or [] if isinstance(s, Mapping)]
    if not sales:
        return head + ": tramo del mes cumplido, nada que vender."
    parts = []
    for sale in sales:
        raw = (volumes or {}).get(str(sale.get("ticker")))
        fraction = float(sale.get("fraction") or 0.0)
        shares = f"~{float(raw) * fraction:.2f} acciones, " if isinstance(raw, (int, float)) else ""
        ret = sale.get("ret_entry_pct")
        vs = f", {float(ret):+.1f} % vs tu entrada" if isinstance(ret, (int, float)) else ""
        parts.append(
            f"{sale.get('ticker')} ({shares}{float(sale.get('value_clp') or 0.0):,.0f} CLP, "
            f"{float(sale.get('weight_pct') or 0.0):.1f} % -> {float(sale.get('weight_after_pct') or 0.0):.1f} %, "
            f"{sale.get('reason')}{vs})"
        )
    gap = float(plan.get("cash_gap_pct") or 0.0)
    tail = (
        f" Lo vendido completa primero la caja (faltan {gap:.1f} pp para su objetivo) y el resto va al defensivo y al nucleo."
        if gap > 0.05
        else " Lo vendido va al defensivo y al nucleo."
    )
    return head + ". Vender este mes (sin esperar rebotes): " + "; ".join(parts) + "." + tail


def opportunistic_trims(
    rows: Sequence[Mapping[str, Any]],
    *,
    cfg: V11Config,
    factor_tickers: Collection[str],
    reduce_needed: bool,
    factor_over: bool,
) -> list[dict[str, Any]]:
    """Recortes oportunistas del satelite (sugerencia semanal, sin plazo ni orden).

    Presupuesto semanal = ``opportunistic_trim_monthly_pct`` % del valor del satelite / 4. Solo posiciones que **cierran sobre su
    SMA20** (rebote) y sin el stop tocado. Prioridad: sobrepeso (un tercio del exceso), luego los miembros del factor si este
    supera su tope (hasta 10 % de la posicion), de mayor peso a menor. Nunca vende en una caida.
    """
    if cfg.opportunistic_trim_monthly_pct is None or not reduce_needed:
        return []
    total = sum(_num(r.get("value_clp")) or 0.0 for r in rows)
    weekly = total * cfg.opportunistic_trim_monthly_pct / 100.0 / 4.0
    if weekly <= 0.0:
        return []
    factor_set = set(factor_tickers)
    candidates: list[tuple[int, float, Mapping[str, Any], float, str]] = []
    for r in rows:
        value = _num(r.get("value_clp")) or 0.0
        weight = float(r.get("weight_equity_pct") or 0.0)
        if r.get("above_sma20") is not True or STATUS_STOP in r["flags"] or value <= 0.0 or weight <= 0.0:
            continue
        if STATUS_OVERWEIGHT in r["flags"] and r.get("trim_to_pct"):
            excess = max(0.0, (weight - float(r["trim_to_pct"])) / weight)
            candidates.append((0, -weight, r, value * excess / 3.0, "sobrepeso"))
        elif factor_over and r["ticker"] in factor_set:
            candidates.append((1, -weight, r, value * 0.10, f"factor {cfg.factor_name} sobre su tope"))
    candidates.sort(key=lambda c: (c[0], c[1]))
    out: list[dict[str, Any]] = []
    left = weekly
    for _, _, r, cap_value, kind in candidates:
        if left <= 0.0:
            break
        amount = min(cap_value, left)
        left -= amount
        out.append(
            {
                "ticker": r["ticker"],
                "value_clp": amount,
                "fraction": amount / float(r["value_clp"]),
                "reason": kind,
                "ret_entry_pct": r.get("ret_entry_pct"),
            }
        )
    return out


def convergence_plan(
    cfg: V11Config,
    *,
    allocation: Mapping[str, Any],
    stress_loss: float,
    equity_clp: float | None,
    today: dt.date | None = None,
) -> dict[str, Any] | None:
    """Meses hasta cumplir el tope de estres y los objetivos de nucleo y defensivo, con precios constantes.

    Cada mes entra ``monthly_contribution_clp`` (defensivo primero, luego nucleo hasta su objetivo). Con recortes
    oportunistas, ademas se vende ``opportunistic_trim_monthly_pct`` % del satelite inicial por mes y va al mismo destino.
    """
    contribution = cfg.monthly_contribution_clp
    if contribution is None or equity_clp is None or equity_clp <= 0.0:
        return None
    if cfg.max_stress_loss_pct is None or cfg.core_target_pct is None or cfg.defensive_target_pct is None:
        return None
    max_stress = cfg.max_stress_loss_pct
    core_target, defensive_target = cfg.core_target_pct / 100.0, cfg.defensive_target_pct / 100.0
    core0 = (_num(allocation.get("core_pct")) or 0.0) / 100.0 * equity_clp
    gold0 = (_num(allocation.get("gold_pct")) or 0.0) / 100.0 * equity_clp
    bond0 = (_num(allocation.get("bond_pct")) or 0.0) / 100.0 * equity_clp
    sat0 = (_num(allocation.get("satellite_pct")) or 0.0) / 100.0 * equity_clp
    if sat0 <= 0.0:
        return None
    other0 = (
        core0 * cfg.stress_core_shock_pct + gold0 * cfg.stress_gold_shock_pct + bond0 * cfg.stress_bond_shock_pct
    ) / 100.0
    per_sat = (stress_loss / 100.0 * equity_clp - other0) / sat0  # perdida en estres por CLP de satelite
    new_shock = (
        cfg.stress_gold_shock_pct + cfg.stress_bond_shock_pct
    ) / 200.0  # defensivo nuevo: mitad oro, mitad bonos
    trim = sat0 * (cfg.opportunistic_trim_monthly_pct or 0.0) / 100.0

    reduction = reduction_target(cfg, today) if today is not None else None
    red = cfg.satellite_reduction

    def goal_pct(month: int) -> float | None:
        """Meta del satelite (% del patrimonio) en el mes ``month`` (1 = este mes) con la reduccion R15."""
        if reduction is None or red is None or cfg.satellite_max_pct is None:
            return None
        step = reduction[0] + month - 1
        if step > red.tranches:
            return None  # tras la regla: solo aportes
        final = _reduction_final(cfg)
        return max(red.from_pct - (red.from_pct - final) * step / red.tranches, final)

    def months(monthly_trim: float, tranches: bool = False) -> dict[str, int | None]:
        core, defensive, sat, total, other = core0, gold0 + bond0, sat0, equity_clp, other0
        first_stress: int | None = None
        first_targets: int | None = None
        for month in range(1, 121):
            goal = goal_pct(month) if tranches else None
            sold = min(max(0.0, sat - goal / 100.0 * total) if goal is not None else monthly_trim, sat)
            sat -= sold
            total += contribution
            flow = contribution + sold
            put = min(flow, max(0.0, defensive_target * total - defensive))
            defensive += put
            other += put * new_shock
            flow -= put
            put = min(flow, max(0.0, core_target * total - core))
            core += put
            other += put * cfg.stress_core_shock_pct / 100.0
            if first_stress is None and (sat * per_sat + other) / total * 100.0 <= max_stress:
                first_stress = month
            if (
                first_targets is None
                and core >= core_target * total - 1.0
                and defensive >= defensive_target * total - 1.0
            ):
                first_targets = month
            if first_stress is not None and first_targets is not None:
                break
        return {"stress": first_stress, "targets": first_targets}

    return {
        "monthly_contribution_clp": contribution,
        "monthly_trim_clp": trim,
        "only_contributions": months(0.0),
        "with_trims": months(trim) if trim > 0.0 and reduction is None else None,
        "with_reduction": months(0.0, tranches=True) if reduction is not None else None,
        "reduction_tranches": red.tranches if red is not None and reduction is not None else None,
    }


def convergence_line(plan: Mapping[str, Any] | None) -> str:
    """Una linea legible de la convergencia (stats y review)."""
    if not plan:
        return ""

    def fmt(entry: Mapping[str, Any] | None) -> str:
        if not entry:
            return "-"

        def one(value: Any) -> str:
            return f"mes {value}" if isinstance(value, int) else "mas de 10 anos"

        return f"estres <= tope en {one(entry.get('stress'))}, objetivos en {one(entry.get('targets'))}"

    contribution = float(plan.get("monthly_contribution_clp") or 0.0)
    trim = float(plan.get("monthly_trim_clp") or 0.0)
    text = (
        f"Convergencia (aporte de {contribution:,.0f} CLP/mes, precios constantes): "
        f"solo aportes: {fmt(plan.get('only_contributions'))}"
    )
    if plan.get("with_trims"):
        text += f"; con recortes de {trim:,.0f} CLP/mes: {fmt(plan.get('with_trims'))}"
    if plan.get("with_reduction"):
        text += (
            f"; con la reduccion en {plan.get('reduction_tranches')} tramos (R15): {fmt(plan.get('with_reduction'))}"
        )
    return text + "."


def _take_profit(price: float, entry: float | None, cfg: V11Config) -> float | None:
    """Take profit sugerido: ``entrada x (1 + margen)``, minimo ``precio x (1 + piso)``; siempre sobre tu entrada.

    Sin entrada usa solo el piso sobre el precio de hoy. ``None`` si el TP esta apagado.
    """
    margin = cfg.take_profit_margin_pct
    if margin is None or price <= 0.0:
        return None
    base = entry * (1.0 + margin / 100.0) if entry is not None and entry > 0.0 else price
    return max(base, price * (1.0 + cfg.take_profit_min_above_price_pct / 100.0))


def _first_entry_date(value: Any) -> dt.date | None:
    """Fecha de la primera entrada (texto ``AAAA-MM-DD`` del stats), o ``None``."""
    if isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _bucket_gaps(allocation: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """Bloques bajo su objetivo, el defensivo primero (es el que mas baja el estres)."""
    if not allocation:
        return []
    out: list[dict[str, Any]] = []
    for name, current_key, target_key in (
        ("defensivo", "defensive_pct", "defensive_target_pct"),
        ("nucleo", "core_pct", "core_target_pct"),
    ):
        target, current = _num(allocation.get(target_key)), _num(allocation.get(current_key)) or 0.0
        if target is not None and current < target:
            out.append({"bucket": name, "gap_pct": target - current})
    return out


def contribution_line(plan: Mapping[str, Any]) -> str:
    """Una linea legible del destino del aporte (R12)."""
    if not plan:
        return ""
    names = ", ".join(
        f"{c.get('ticker')} (cupo {float(c.get('room_pct') or 0.0):.1f} pp)" for c in plan.get("candidates") or []
    )
    share = float(plan.get("cash_share_pct") or 0.0)
    buckets = ", ".join(
        f"{b.get('bucket')} (faltan {float(b.get('gap_pct') or 0.0):.1f} pp)" for b in plan.get("buckets") or []
    )
    head = f"{share:g} % a caja" + (f"; resto a {buckets}" if buckets else f"; resto a {names}" if names else "")
    return f"Destino del aporte (R12): {head}. Motivo: {plan.get('reason')}."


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
