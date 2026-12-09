"""Backtest de CARTERA de la reforma v11 (offline, desde ``cache/bars``): ``swing validar``.

Mide el satelite (acciones elegidas por momentum 12-1 y tendencia, con tamano por riesgo, stop de 5 x ATR y trailing
Chandelier) y la mezcla nucleo + satelite + defensivo contra comprar y mantener SPY.

Universo: el historico comun (``universo_historico``): en cada mes solo se compran miembros del S&P 500 o S&P 400 de ese
mes, con las empresas que salieron y siguen cotizando. Dividendos cobrados (netos de una retencion estimada) y costos
estimados de XTB para una cuenta en CLP (conversion de moneda y diferencial en cada compra y venta). Sin universo
historico cae a todo lo que haya en ``cache/bars`` (sesgo de supervivencia) y lo dice.

Limites (se imprimen en el informe): sin F-Score (no hay fundamentales con su fecha original en este backtest); sin
impuestos chilenos; en USD; un solo camino historico y parametros no optimizados.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pandas as pd

if TYPE_CHECKING:
    from swing.services.universo_historico import HistoricalUniverse

CASH_YIELD = 0.04  # rendimiento anual de la caja y del bloque defensivo
STOP_MULT = 5.0
STOP_MAX = 0.30
CHANDELIER_START_R = 1.0
#: Costos estimados por operacion (cada compra y cada venta) en una cuenta de XTB en CLP: conversion de moneda 0,5 %
#: (tarifa publicada de XTB) y 0,05 % de diferencial y deslizamiento. Comision 0 % bajo 100.000 EUR de volumen mensual.
FX_FEE = 0.005
SPREAD = 0.0005
COST_PER_SIDE = FX_FEE + SPREAD
#: Retencion estimada sobre dividendos de EE. UU. para un residente en Chile (convenio vigente desde 2023, con W-8BEN).
DIVIDEND_WITHHOLDING = 0.15
_ETF_AND_INDEX = {"SPY", "QQQ", "SOXX", "IAU", "GLD", "MDY"}


@dataclass(frozen=True)
class Variant:
    name: str
    risk: float  # riesgo por posicion al abrir
    max_pos: int
    weight_cap: float  # peso maximo al abrir
    open_risk_cap: float  # riesgo abierto total maximo
    regime: str  # "blocks" (solo bloquea compras) | "halve" (ademas reduce a la mitad) | "scale" (compra a medio riesgo) | "none"


def load(
    bars_dir: Path,
    tickers: list[str] | None = None,
    dividends: Callable[[str], Sequence[tuple[dt.date, float]] | None] | None = None,
) -> dict[str, pd.DataFrame]:
    """Velas alineadas al calendario del SPY; ``tickers`` fija la lista (sin ella, todo ``cache/bars`` menos ETF).

    ``dividends(ticker)`` -> ``[(fecha ex, monto)]``: arma la matriz ``div`` (monto por accion el dia ex o el siguiente
    con mercado) y el indice de retorno total del SPY (``spy_tr``).
    """
    spy = pd.read_csv(bars_dir / "SPY.csv", parse_dates=["date"]).set_index("date")
    spy = spy[~spy.index.duplicated()].sort_index()
    index = spy.index
    if tickers is None:
        tickers = [
            p.stem
            for p in sorted(bars_dir.glob("*.csv"))
            if p.stem not in _ETF_AND_INDEX and not p.stem.startswith("^") and "=" not in p.stem
        ]
    fields: dict[str, dict[str, pd.Series]] = {k: {} for k in ("open", "high", "low", "close")}
    paid: dict[str, pd.Series] = {}
    for name in tickers:
        path = bars_dir / f"{name.replace('.', '-')}.csv"
        if name in _ETF_AND_INDEX or not path.is_file():
            continue
        df = pd.read_csv(path, parse_dates=["date"]).set_index("date")
        df = df[~df.index.duplicated()].reindex(index)
        if df["close"].count() < 400:
            continue
        for key in fields:
            fields[key][name] = df[key]
        if dividends is not None:
            paid[name] = _on_sessions(index, dividends(name))
    out = {key: pd.DataFrame(val) for key, val in fields.items()} | {"spy": spy}
    columns = out["close"].columns
    out["div"] = pd.DataFrame(paid).reindex(index=index, columns=columns).fillna(0.0)
    spy_div = _on_sessions(index, dividends("SPY")) if dividends is not None else pd.Series(0.0, index=index)
    close = spy["close"]
    growth = (close + spy_div * (1.0 - DIVIDEND_WITHHOLDING)) / close.shift(1)
    out["spy_tr"] = pd.DataFrame({"close": growth.fillna(1.0).cumprod() * close.iloc[0]})
    out["has_dividends"] = pd.DataFrame({"ok": [dividends is not None]})
    return out


def _on_sessions(index: pd.DatetimeIndex, items: Sequence[tuple[dt.date, float]] | None) -> pd.Series:
    """Montos por fecha ex llevados a la primera sesion igual o posterior."""
    series = pd.Series(0.0, index=index)
    for day, amount in items or []:
        k = int(index.searchsorted(pd.Timestamp(day)))  # type: ignore[arg-type]
        if 0 <= k < len(index):
            series.iloc[k] += float(amount)
    return series


def indicators(data: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    close, high, low = data["close"], data["high"], data["low"]
    prev = close.shift(1)
    tr = pd.concat([(high - low), (high - prev).abs(), (low - prev).abs()]).groupby(level=0).max()
    atr = tr.rolling(14).mean()
    return {
        "atr": atr,
        "sma200": close.rolling(200).mean(),
        "sma50": close.rolling(50).mean(),
        "mom": close.shift(21) / close.shift(252) - 1.0,
        "high20": high.rolling(20).max(),
    }


def simulate(
    data: dict[str, pd.DataFrame],
    ind: dict[str, pd.DataFrame],
    var: Variant,
    *,
    member: np.ndarray | None = None,
    cost: float = 0.0,
) -> pd.Series:
    """Curva del satelite. ``member[i, t]``: el ticker se puede comprar ese dia (miembro del indice); ``cost``: por lado."""
    close, open_ = data["close"].to_numpy(), data["open"].to_numpy()
    div = data["div"].to_numpy() if "div" in data else np.zeros_like(close)
    dates = data["close"].index
    atr, sma200, sma50 = ind["atr"].to_numpy(), ind["sma200"].to_numpy(), ind["sma50"].to_numpy()
    mom, high20 = ind["mom"].to_numpy(), ind["high20"].to_numpy()
    spy_close = data["spy"]["close"]
    spy_on = (spy_close > spy_close.rolling(200).mean()).to_numpy()
    month_end = np.zeros(len(dates), dtype=bool)
    months = dates.to_period("M")
    month_end[:-1] = months[:-1] != months[1:]

    cash = 1.0
    pos: dict[int, dict[str, float]] = {}
    equity = np.full(len(dates), np.nan)
    pending_sell: dict[int, float] = {}  # ticker -> fraccion a vender
    pending_buy: list[tuple[int, float, float]] = []  # (ticker, fraccion de stop, escala de riesgo)
    daily_cash = (1 + CASH_YIELD) ** (1 / 252) - 1
    start = 260
    for i in range(start, len(dates)):
        cash *= 1 + daily_cash
        # 1) ejecutar ordenes a la apertura
        for t, frac in list(pending_sell.items()):
            p = pos.get(t)
            px = open_[i, t]
            if p is None or not np.isfinite(px):
                continue
            sold = p["shares"] * frac
            cash += sold * px * (1.0 - cost)
            p["shares"] -= sold
            if frac >= 0.999 or p["shares"] <= 1e-12:
                del pos[t]
        pending_sell.clear()
        eq_open = cash + sum(
            p["shares"] * (open_[i, t] if np.isfinite(open_[i, t]) else p["last"]) for t, p in pos.items()
        )
        for t, stop_frac, scale in pending_buy:
            px = open_[i, t]
            if t in pos or not np.isfinite(px) or stop_frac <= 0:
                continue
            if len(pos) >= var.max_pos:
                break
            weight = min(var.risk * scale / stop_frac, var.weight_cap)
            open_risk = sum(p["risk"] for p in pos.values())
            if open_risk + weight * stop_frac > var.open_risk_cap + 1e-9:
                continue
            notional = min(weight * eq_open, cash)
            if notional <= 0:
                continue
            pos[t] = {
                "shares": notional * (1.0 - cost) / px,
                "entry": px,
                "stop": px * (1 - stop_frac),
                "r": px * stop_frac,
                "risk": weight * stop_frac,
                "last": px,
                "halved": 0.0,
            }
            cash -= notional
        pending_buy = []
        # 2) dividendos (netos de retencion), marcar al cierre, actualizar stops y programar salidas
        for t, p in pos.items():
            if div[i, t] > 0.0:
                cash += p["shares"] * div[i, t] * (1.0 - DIVIDEND_WITHHOLDING)
        value = cash
        for t, p in list(pos.items()):
            c = close[i, t]
            if not np.isfinite(c):
                value += p["shares"] * p["last"]
                continue
            p["last"] = c
            value += p["shares"] * c
            if c >= p["entry"] + CHANDELIER_START_R * p["r"] and np.isfinite(high20[i, t]) and np.isfinite(atr[i, t]):
                level = high20[i, t] - STOP_MULT * atr[i, t]
                if level > p["stop"] and level < c:
                    p["stop"] = level
            if c <= p["stop"]:
                pending_sell[t] = 1.0
        equity[i] = value
        # 3) senal de fin de mes
        if month_end[i]:
            on = bool(spy_on[i]) if np.isfinite(spy_on[i]) else True
            regime_off = var.regime != "none" and not on
            if regime_off and var.regime == "halve":
                for t, p in pos.items():
                    if t not in pending_sell and p["halved"] == 0.0:
                        pending_sell[t] = 0.5
                        p["halved"] = 1.0
            if on or var.regime in {"none", "scale"}:
                ok = (
                    (close[i] > sma200[i])
                    & (close[i] / sma50[i] - 1.0 <= 0.20)
                    & np.isfinite(mom[i])
                    & np.isfinite(atr[i])
                )
                if member is not None:
                    ok &= member[i]
                if ok.any():
                    eligible_mom = mom[i] if member is None else np.where(member[i], mom[i], np.nan)
                    ranks = pd.Series(eligible_mom).rank(pct=True).to_numpy()  # tercio superior entre los elegibles
                    ok &= ranks >= 0.67
                    idx = np.flatnonzero(ok)
                    idx = idx[np.argsort(-mom[i][idx])]
                    for t in idx:
                        if t in pos:
                            continue
                        stop_frac = min(STOP_MAX, STOP_MULT * atr[i, t] / close[i, t])
                        pending_buy.append((int(t), float(stop_frac), 1.0 if on or var.regime != "scale" else 0.5))
                        if len(pending_buy) + len(pos) >= var.max_pos + 3:
                            break
    return pd.Series(equity, index=dates).dropna()


def stats(eq: pd.Series) -> dict[str, float]:
    ret = eq.pct_change().dropna()
    years = (eq.index[-1] - eq.index[0]).days / 365.25
    cagr = (eq.iloc[-1] / eq.iloc[0]) ** (1 / years) - 1
    dd = eq / eq.cummax() - 1
    vol = ret.std() * np.sqrt(252)
    roll = eq / eq.shift(252) - 1
    return {
        "cagr": cagr * 100,
        "vol": vol * 100,
        "maxdd": dd.min() * 100,
        "calmar": cagr / abs(dd.min()) if dd.min() < 0 else float("nan"),
        "peor_12m": roll.min() * 100,
        "dd_2008": _window_drawdown(eq, "2007-10-01", "2009-12-31"),
        "dd_2022": _window_drawdown(eq, "2022-01-01", "2022-12-31"),
    }


def _window_drawdown(eq: pd.Series, start: str, end: str) -> float:
    part = eq.loc[start:end]  # type: ignore[misc]
    if len(part) < 60:
        return float("nan")
    return float((part / part.cummax() - 1).min() * 100)


def mix(parts: list[tuple[pd.Series, float]]) -> pd.Series:
    """Mezcla con rebalanceo mensual de retornos diarios."""
    frame = pd.concat({i: s.pct_change() for i, (s, _) in enumerate(parts)}, axis=1).dropna()
    weights = np.array([w for _, w in parts])
    out = []
    cur = weights.copy()
    month = None
    value = 1.0
    for day, row in frame.iterrows():
        if month != (day.year, day.month):
            cur = weights.copy()
            month = (day.year, day.month)
        growth = cur * (1 + row.to_numpy())
        total = growth.sum()
        value *= total / cur.sum()
        cur = growth
        out.append(value)
    return pd.Series(out, index=frame.index)


def run(
    bars_dir: Path,
    universe: HistoricalUniverse | None = None,
    dividends: Callable[[str], Sequence[tuple[dt.date, float]] | None] | None = None,
    cost: float = COST_PER_SIDE,
) -> str:
    """Informe Markdown del backtest de cartera."""
    data = load(bars_dir, universe.tickers if universe is not None else None, dividends)
    ind = indicators(data)
    columns = list(data["close"].columns)
    member = universe.mask(data["close"].index, columns) if universe is not None else None
    spy = data["spy_tr"]["close"]
    variants = [
        Variant("v11 actual (2 %, 15 pos, 12 % peso, regimen bloquea)", 0.02, 15, 0.12, 0.12, "blocks"),
        Variant("v12 satelite (1 %, 12 pos, 8 % peso, regimen bloquea)", 0.01, 12, 0.08, 0.12, "blocks"),
        Variant("v12 satelite + reduce 50 % bajo SMA200", 0.01, 12, 0.08, 0.12, "halve"),
        Variant("v12 sin regimen", 0.01, 12, 0.08, 0.12, "none"),
        Variant("v12 compra a medio riesgo bajo SMA200", 0.01, 12, 0.08, 0.12, "scale"),
        Variant("1,5 %, 12 pos, 10 % peso, sin regimen", 0.015, 12, 0.10, 0.18, "none"),
    ]
    curves = {v.name: simulate(data, ind, v, member=member, cost=cost) for v in variants}
    adopted_variant = variants[4]
    start = next(iter(curves.values())).index[0]
    spy_eq = (spy.loc[start:] / spy.loc[start]).rename("SPY")
    cash_eq = pd.Series((1 + CASH_YIELD) ** (np.arange(len(spy_eq)) / 252), index=spy_eq.index)
    rows = {"SPY comprar y mantener (con dividendos)": stats(spy_eq)}
    for name, eq in curves.items():
        rows["Satelite: " + name] = stats(eq)
    # Referencias: cuanto pesan los costos y cuanto inflaba el universo de hoy (mismas reglas, adoptada).
    rows["Referencia: adoptada sin costos"] = stats(simulate(data, ind, adopted_variant, member=member, cost=0.0))
    if universe is not None and universe.active:
        today_set = universe.active[-1]
        today_only = np.broadcast_to(np.array([t in today_set for t in columns]), data["close"].shape)
        rows["Referencia: adoptada con el indice de HOY (sesgo de supervivencia)"] = stats(
            simulate(data, ind, adopted_variant, member=today_only, cost=cost)
        )
    adopted = curves[adopted_variant.name]
    for core, sat_w, defen in ((0.35, 0.30, 0.35), (0.4, 0.4, 0.2), (0.5, 0.3, 0.2), (0.6, 0.2, 0.2)):
        eq = mix([(spy_eq, core), (adopted.reindex(spy_eq.index).ffill() / adopted.iloc[0], sat_w), (cash_eq, defen)])
        rows[f"Mezcla {int(core * 100)} nucleo / {int(sat_w * 100)} satelite (adoptada) / {int(defen * 100)} defensivo"] = (
            stats(eq)
        )
    table = pd.DataFrame(rows).T[["cagr", "vol", "maxdd", "calmar", "peor_12m", "dd_2008", "dd_2022"]].round(2)
    lines = [
        f"# Backtest de cartera ({start.date()} a {spy.index[-1].date()})",
        "",
        "| Estrategia | CAGR % | Vol % | Caida max % | Calmar | Peor 12m % | Caida 2008-09 % | Caida 2022 % |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, r in table.iterrows():
        lines.append(
            f"| {name} | {r.cagr} | {r.vol} | {r.maxdd} | {r.calmar} | {r.peor_12m} | {_cell(r.dd_2008)} | {_cell(r.dd_2022)} |"
        )
    with_div = dividends is not None
    lines += [
        "",
        f"Satelite por momentum 12-1 (tercio superior de los elegibles) sobre SMA200, extension SMA50 <= 20 %, stop "
        f"{STOP_MULT:g} x ATR (tope 30 %), Chandelier desde +1R. Caja y defensivo al {CASH_YIELD * 100:g} % anual. Mensual, "
        "ejecucion a la apertura siguiente.",
        f"Costos: {cost * 100:.2f} % por compra y por venta (conversion de moneda de XTB {FX_FEE * 100:g} % + diferencial "
        f"{SPREAD * 100:g} %); el nucleo se compra una vez y los rebalanceos de la mezcla no se cobran. "
        + (
            f"Dividendos cobrados netos de {DIVIDEND_WITHHOLDING * 100:g} % de retencion (tambien en el SPY)."
            if with_div
            else "Sin dividendos (no habia cache): el SPY y el satelite rinden de menos."
        ),
        universe.note()
        if universe is not None
        else "Universo: todo lo que hay en cache/bars (sesgo de supervivencia: favorece al satelite).",
        "Limites: sin F-Score, sin impuestos chilenos, en USD, un solo camino historico.",
    ]
    return "\n".join(lines)


def _cell(value: float) -> str:
    return "-" if value != value else f"{value}"
