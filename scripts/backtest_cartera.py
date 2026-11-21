"""Backtest de CARTERA de las reglas v11 vs la reforma v12 (offline, desde ``cache/bars``).

Uso: ``.venv\\Scripts\\python.exe scripts/backtest_cartera.py [salida.md]``

Mide el satelite (acciones del S&P 500 elegidas por momentum 12-1 y tendencia, con tamano por riesgo, stop de
5 x ATR y trailing Chandelier) y la mezcla nucleo + satelite + defensivo contra comprar y mantener SPY.

Limites (se imprimen en el informe): universo = constituyentes ACTUALES del S&P 500 (sesgo de supervivencia, favorece
al satelite); sin F-Score (no hay fundamentales con su fecha original); sin costos ni impuestos; en USD; un solo
camino historico y parametros no optimizados.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

BARS = Path(__file__).resolve().parents[1] / "cache" / "bars"
CASH_YIELD = 0.04  # rendimiento anual de la caja y del bloque defensivo
STOP_MULT = 5.0
STOP_MAX = 0.30
CHANDELIER_START_R = 1.0


@dataclass(frozen=True)
class Variant:
    name: str
    risk: float  # riesgo por posicion al abrir
    max_pos: int
    weight_cap: float  # peso maximo al abrir
    open_risk_cap: float  # riesgo abierto total maximo
    regime: str  # "blocks" (solo bloquea compras) | "halve" (ademas reduce a la mitad) | "scale" (compra a medio riesgo) | "none"


def load() -> dict[str, pd.DataFrame]:
    spy = pd.read_csv(BARS / "SPY.csv", parse_dates=["date"]).set_index("date")
    index = spy.index
    fields: dict[str, dict[str, pd.Series]] = {k: {} for k in ("open", "high", "low", "close")}
    for path in sorted(BARS.glob("*.csv")):
        name = path.stem
        if name in {"SPY", "QQQ", "SOXX", "IAU", "GLD"} or name.startswith("^") or "=" in name:
            continue
        df = pd.read_csv(path, parse_dates=["date"]).set_index("date")
        df = df[~df.index.duplicated()].reindex(index)
        if df["close"].count() < 400:
            continue
        for key in fields:
            fields[key][name] = df[key]
    return {key: pd.DataFrame(val) for key, val in fields.items()} | {"spy": spy}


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


def simulate(data: dict[str, pd.DataFrame], ind: dict[str, pd.DataFrame], var: Variant) -> pd.Series:
    close, open_ = data["close"].to_numpy(), data["open"].to_numpy()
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
            cash += sold * px
            p["shares"] -= sold
            if frac >= 0.999 or p["shares"] <= 1e-12:
                del pos[t]
        pending_sell.clear()
        eq_open = cash + sum(p["shares"] * (open_[i, t] if np.isfinite(open_[i, t]) else p["last"]) for t, p in pos.items())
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
                "shares": notional / px,
                "entry": px,
                "stop": px * (1 - stop_frac),
                "r": px * stop_frac,
                "risk": weight * stop_frac,
                "last": px,
                "halved": 0.0,
            }
            cash -= notional
        pending_buy = []
        # 2) marcar al cierre, actualizar stops y programar salidas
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
                if ok.any():
                    ranks = pd.Series(mom[i]).rank(pct=True).to_numpy()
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
        "calmar": cagr / abs(dd.min()),
        "peor_12m": roll.min() * 100,
        "dd_2022": (eq["2022"] / eq["2022"].cummax() - 1).min() * 100 if "2022" in eq.index.year.astype(str) else float("nan"),
    }


def mix(parts: list[tuple[pd.Series, float]]) -> pd.Series:
    """Mezcla con rebalanceo mensual de retornos diarios."""
    frame = pd.concat({i: s.pct_change() for i, (s, _) in enumerate(parts)}, axis=1).dropna()
    weights = np.array([w for _, w in parts])
    out = []
    cur = weights.copy()
    month = None
    value = 1.0
    for dt, row in frame.iterrows():
        if month != (dt.year, dt.month):
            cur = weights.copy()
            month = (dt.year, dt.month)
        growth = cur * (1 + row.to_numpy())
        total = growth.sum()
        value *= total / cur.sum()
        cur = growth
        out.append(value)
    return pd.Series(out, index=frame.index)


def main() -> None:
    data = load()
    ind = indicators(data)
    spy = data["spy"]["close"]
    variants = [
        Variant("v11 actual (2 %, 15 pos, 12 % peso, regimen bloquea)", 0.02, 15, 0.12, 0.12, "blocks"),
        Variant("v12 satelite (1 %, 12 pos, 8 % peso, regimen bloquea)", 0.01, 12, 0.08, 0.12, "blocks"),
        Variant("v12 satelite + reduce 50 % bajo SMA200", 0.01, 12, 0.08, 0.12, "halve"),
        Variant("v11 + reduce 50 % bajo SMA200", 0.02, 15, 0.12, 0.12, "halve"),
        Variant("v12 sin regimen", 0.01, 12, 0.08, 0.12, "none"),
        Variant("v12 compra a medio riesgo bajo SMA200", 0.01, 12, 0.08, 0.12, "scale"),
        Variant("v11 sin regimen", 0.02, 15, 0.12, 0.12, "none"),
        Variant("1,5 %, 12 pos, 10 % peso, sin regimen", 0.015, 12, 0.10, 0.18, "none"),
    ]
    curves = {v.name: simulate(data, ind, v) for v in variants}
    start = next(iter(curves.values())).index[0]
    spy_eq = (spy.loc[start:] / spy.loc[start]).rename("SPY")
    cash_eq = pd.Series((1 + CASH_YIELD) ** (np.arange(len(spy_eq)) / 252), index=spy_eq.index)
    rows = {"SPY comprar y mantener": stats(spy_eq)}
    for name, eq in curves.items():
        rows["Satelite: " + name] = stats(eq)
    adopted = curves["v12 compra a medio riesgo bajo SMA200"]
    plain = curves["v12 sin regimen"]
    for label, sat in (("v12 adoptada: medio riesgo bajo SMA200", adopted), ("v12 sin regimen", plain)):
        for core, sat_w, defen in ((0.35, 0.30, 0.35), (0.4, 0.4, 0.2), (0.5, 0.3, 0.2), (0.6, 0.2, 0.2)):
            eq = mix([(spy_eq, core), (sat.reindex(spy_eq.index).ffill() / sat.iloc[0], sat_w), (cash_eq, defen)])
            rows[f"Mezcla {int(core*100)} nucleo / {int(sat_w*100)} satelite ({label}) / {int(defen*100)} defensivo"] = stats(eq)
    table = pd.DataFrame(rows).T[["cagr", "vol", "maxdd", "calmar", "peor_12m"]].round(2)
    lines = [
        f"# Backtest de cartera ({start.date()} a {spy.index[-1].date()})",
        "",
        "| Estrategia | CAGR % | Vol % | Caida max % | Calmar | Peor 12m % |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for name, r in table.iterrows():
        lines.append(f"| {name} | {r.cagr} | {r.vol} | {r.maxdd} | {r.calmar} | {r.peor_12m} |")
    lines += [
        "",
        f"Satelite por momentum 12-1 (tercio superior) sobre SMA200, extension SMA50 <= 20 %, stop {STOP_MULT:g} x ATR (tope 30 %),",
        f"Chandelier desde +1R. Caja y defensivo al {CASH_YIELD*100:g} % anual. Mensual, ejecucion a la apertura siguiente.",
        "Limites: universo = S&P 500 actual (sesgo de supervivencia), sin F-Score, sin costos ni impuestos, en USD, un solo camino.",
    ]
    text = "\n".join(lines)
    print(text)
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
