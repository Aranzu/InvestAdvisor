"""Backtest de la TRANSICION desde una cartera concentrada a la estructura objetivo (``swing validar``).

Pregunta: partiendo de una cartera 100 % en acciones individuales concentradas (como la del usuario en 2026-12), que
camino hasta nucleo 60 / defensivo 30 / satelite 10 deja mas patrimonio y menos caida: no vender (solo aportes y stops), la
regla actual (recorte de ~2 %/mes del satelite solo en rebotes sobre la SMA20 y la mitad del aporte a caja en modo defensivo),
recortar el exceso en 3 o 6 tramos mensuales, o venderlo de una vez.

Metodo: en cada inicio de mes desde que hay 260 sesiones de historia se arma una canasta de ``n`` acciones (dos tipos:
las de mayor momentum 12-1 entre los miembros del indice de ese mes, y las de mayor momentum dentro del sector con mayor
momentum mediano, que imita una cartera tematica) y se sigue ``horizon`` meses con los mismos stops para todos los
caminos (5 x ATR con tope de 30 % y Chandelier desde +1R; lo que sale por stop no se reemplaza). Las ventas y los aportes
van 2/3 al nucleo (SPY con dividendos) y 1/3 al defensivo (caja al 4 % anual). Costos de XTB por lado en ventas y compras
del nucleo. Ejecucion a la apertura siguiente.

Limites: los inicios mensuales se solapan (no son muestras independientes); el sector es la clasificacion de hoy; el
defensivo es caja al 4 % (sin oro); sin impuestos chilenos; la escalera de ordenes limite no se simula (en la cartera real
casi no se ejecuta).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pandas as pd

from swing.services import cartera_backtest as cb

if TYPE_CHECKING:
    from swing.services.universo_historico import HistoricalUniverse

TARGET_SAT = 0.10
CORE_SHARE = 2.0 / 3.0  # del dinero que sale del satelite o entra por aporte: nucleo 60 / (60 + 30)
TRIM_MONTHLY = 0.02  # regla actual: % del valor del satelite por mes
DEFENSIVE_DD = 0.15  # regla actual: modo defensivo (mitad del aporte a caja)
SESSIONS_PER_MONTH = 21


@dataclass(frozen=True)
class Path_:
    name: str
    kind: str  # "none" | "rule" | "tranches" | "now"
    tranches: int = 1


PATHS = (
    Path_("Sin ventas (solo aportes y stops)", "none"),
    Path_("Regla actual (2 %/mes en rebotes, mitad del aporte a caja en modo defensivo)", "rule"),
    Path_("Exceso en 6 tramos mensuales", "tranches", 6),
    Path_("Exceso en 3 tramos mensuales", "tranches", 3),
    Path_("Exceso de una vez", "now"),
)


@dataclass
class Basket:
    cols: np.ndarray  # columnas de las acciones
    exit_day: np.ndarray  # sesion (relativa al inicio) en que se vende por stop a la apertura; -1 = no sale


def total_return_prices(data: dict[str, pd.DataFrame]) -> np.ndarray:
    """Precio con dividendos reinvertidos (netos de retencion), con el ultimo valor arrastrado tras la ultima vela."""
    close = data["close"]
    div = data["div"] if "div" in data else pd.DataFrame(0.0, index=close.index, columns=close.columns)
    factor = (1.0 + (div * (1.0 - cb.DIVIDEND_WITHHOLDING) / close).fillna(0.0)).cumprod()
    return (close * factor).ffill().to_numpy()


def pick_baskets(
    day: int,
    mom: np.ndarray,
    ok: np.ndarray,
    sectors: np.ndarray | None,
    n: int,
) -> dict[str, np.ndarray]:
    """Columnas de cada tipo de canasta el dia ``day`` (vacio si no alcanza)."""
    out: dict[str, np.ndarray] = {}
    idx = np.flatnonzero(ok)
    if len(idx) < n:
        return out
    order = idx[np.argsort(-mom[day, idx])]
    out["Momentum amplio"] = order[:n]
    if sectors is not None:
        frame = pd.DataFrame({"s": sectors[idx], "m": mom[day, idx]})
        frame = frame[frame["s"] != ""]
        counts = frame.groupby("s")["m"].count()
        medians = frame.groupby("s")["m"].median()[counts >= n]
        if len(medians):
            best = medians.idxmax()
            inside = order[sectors[order] == best]
            out["Un sector (tematica)"] = inside[:n]
    return out


def stop_exits(
    cols: np.ndarray,
    start: int,
    days: int,
    close: np.ndarray,
    high20: np.ndarray,
    atr: np.ndarray,
) -> np.ndarray:
    """Sesion relativa de la venta por stop (apertura siguiente al cierre bajo el stop); ultima vela si deja de cotizar."""
    exits = np.full(len(cols), -1, dtype=int)
    for k, c in enumerate(cols):
        anchor = close[start, c]
        frac = min(cb.STOP_MAX, cb.STOP_MULT * atr[start, c] / anchor)
        stop = anchor * (1.0 - frac)
        r = anchor - stop
        last_valid = start
        for d in range(1, days):
            t = start + d
            px = close[t, c]
            if not np.isfinite(px):
                if t - last_valid > 5:  # dejo de cotizar: se vende al ultimo precio
                    exits[k] = last_valid - start + 1
                    break
                continue
            last_valid = t
            if px >= anchor + cb.CHANDELIER_START_R * r and np.isfinite(high20[t, c]) and np.isfinite(atr[t, c]):
                level = high20[t, c] - cb.STOP_MULT * atr[t, c]
                if stop < level < px:
                    stop = level
            if px <= stop:
                exits[k] = d + 1
                break
    return exits


def simulate_path(
    path: Path_,
    basket: Basket,
    start: int,
    days: int,
    tr: np.ndarray,
    close: np.ndarray,
    sma20: np.ndarray,
    spy: np.ndarray,
    *,
    contrib: float,
    cost: float,
) -> tuple[np.ndarray, np.ndarray, int]:
    """Valor diario, indice de retorno (sin aportes) y sesion en que el satelite llega a <= 12 % (-1 si no)."""
    cols = basket.cols
    n = len(cols)
    px0 = tr[start, cols]
    units = 1.0 / n / px0  # cartera ya comprada: sin costo de entrada
    core = 0.0  # unidades de SPY
    defensive = 0.0
    daily = (1 + cb.CASH_YIELD) ** (1 / 252) - 1
    value = np.empty(days)
    twr = np.empty(days)
    reached = -1
    pending: np.ndarray | None = None  # unidades a vender en la proxima apertura
    peak_twr, cur_twr = 1.0, 1.0
    budget = 0.0
    for d in range(days):
        t = start + d
        defensive *= 1 + daily
        prices = tr[t, cols]
        prices = np.where(np.isfinite(prices), prices, tr[start, cols])
        flow = 0.0
        # stops: se vende a la apertura (aprox. el precio total del dia)
        stopped = basket.exit_day == d
        sold_cash = float((units[stopped] * prices[stopped]).sum()) * (1 - cost)
        units[stopped] = 0.0
        if pending is not None:
            take = np.minimum(pending, units)
            sold_cash += float((take * prices).sum()) * (1 - cost)
            units = units - take
            pending = None
        new_month = d > 0 and d % SESSIONS_PER_MONTH == 0
        to_core_share = CORE_SHARE
        contrib_cash = 0.0
        if new_month:
            contrib_cash = contrib
            flow = contrib
        if sold_cash or contrib_cash:
            in_defensive_mode = path.kind == "rule" and cur_twr / peak_twr - 1 <= -DEFENSIVE_DD
            contrib_core = contrib_cash * (0.5 * CORE_SHARE if in_defensive_mode else CORE_SHARE)
            core += (sold_cash * to_core_share + contrib_core) * (1 - cost) / spy[t]
            defensive += sold_cash * (1 - to_core_share) + (contrib_cash - contrib_core)
        sat = float((units * prices).sum())
        total = sat + core * spy[t] + defensive
        if d > 0:
            r = (total - flow) / value[d - 1]
            cur_twr *= r
            peak_twr = max(peak_twr, cur_twr)
        value[d] = total
        twr[d] = cur_twr
        if reached < 0 and sat <= 0.12 * total:
            reached = d
        # decisiones al cierre (se ejecutan en la apertura siguiente)
        excess = sat - TARGET_SAT * total
        if excess <= 1e-9 or path.kind == "none":
            continue
        if path.kind == "now" and d == 0:
            pending = units * (excess / sat)
        elif path.kind == "tranches" and d % SESSIONS_PER_MONTH == 0:
            k = d // SESSIONS_PER_MONTH
            if k < path.tranches:
                pending = units * (excess / (path.tranches - k) / sat)
        elif path.kind == "rule":
            if d % SESSIONS_PER_MONTH == 0:
                budget = TRIM_MONTHLY * sat
            if d % 5 == 0 and budget > 1e-9:
                up = (close[t, cols] > sma20[t, cols]) & (units > 0)
                if up.any():
                    val_up = units[up] * prices[up]
                    amount = min(budget, excess, float(val_up.sum()))
                    sell = np.zeros(n)
                    sell[up] = units[up] * (amount / float(val_up.sum()))
                    pending = sell
                    budget -= amount
    return value, twr, reached


def _max_dd(series: np.ndarray) -> float:
    return float((series / np.maximum.accumulate(series) - 1).min())


def run(
    bars_dir: Path,
    universe: HistoricalUniverse | None = None,
    dividends: Callable[[str], Sequence[tuple[dt.date, float]] | None] | None = None,
    *,
    n: int = 12,
    horizon_months: int = 36,
    contrib: float = 0.035,
    cost: float = cb.COST_PER_SIDE,
) -> str:
    """Informe Markdown: cada camino contra vender de una vez, por tipo de canasta y en arranques tras una caida."""
    data = cb.load(bars_dir, universe.tickers if universe is not None else None, dividends)
    ind = cb.indicators(data)
    close_df = data["close"]
    columns = list(close_df.columns)
    close = close_df.to_numpy()
    tr = total_return_prices(data)
    sma20 = close_df.rolling(20).mean().to_numpy()
    high20, atr, mom = ind["high20"].to_numpy(), ind["atr"].to_numpy(), ind["mom"].to_numpy()
    spy = data["spy_tr"]["close"].to_numpy()
    dates = pd.DatetimeIndex(close_df.index)
    member = universe.mask(dates, columns) if universe is not None else None
    sectors = None
    if universe is not None and universe.sectors:
        sectors = np.array([universe.sectors.get(t, "") for t in columns])
    days = horizon_months * SESSIONS_PER_MONTH
    months = dates.to_period("M")
    firsts = [i for i in range(261, len(dates) - days) if months[i] != months[i - 1]]
    rows: list[dict[str, object]] = []
    for s in firsts:
        ok = np.isfinite(mom[s]) & np.isfinite(atr[s]) & np.isfinite(close[s])
        if member is not None:
            ok &= member[s]
        for kind, cols in pick_baskets(s, mom, ok, sectors, n).items():
            exits = stop_exits(cols, s, days, close, high20, atr)
            basket = Basket(cols, exits)
            ew = np.nanmean(tr[s - 63 : s + 1, cols] / tr[s - 63, cols], axis=1)
            fell = float(ew[-1] / np.nanmax(ew) - 1) <= -0.15
            for path in PATHS:
                value, twr, reached = simulate_path(
                    path, basket, s, days, tr, close, sma20, spy, contrib=contrib, cost=cost
                )
                rows.append(
                    {
                        "start": dates[s].date(),
                        "basket": kind,
                        "fell": fell,
                        "path": path.name,
                        "v12": value[12 * SESSIONS_PER_MONTH - 1],
                        "v36": value[-1],
                        "dd": _max_dd(twr),
                        "reached": reached / SESSIONS_PER_MONTH if reached >= 0 else np.nan,
                    }
                )
    if not rows:
        return "# Transicion desde una cartera concentrada\n\nSin datos suficientes (faltan velas en cache/bars)."
    frame = pd.DataFrame(rows)
    ref = frame[frame["path"] == PATHS[-1].name].set_index(["start", "basket"])
    frame = frame.join(ref[["v12", "v36"]].rename(columns={"v12": "r12", "v36": "r36"}), on=["start", "basket"])
    frame["d12"] = (frame["v12"] / frame["r12"] - 1) * 100
    frame["d36"] = (frame["v36"] / frame["r36"] - 1) * 100
    lines = [
        f"# Transicion desde una cartera concentrada ({frame['start'].min()} a {frame['start'].max()}, {horizon_months} meses)",
        "",
        f"Canastas de {n} acciones (100 % del patrimonio) llevadas a nucleo 60 / defensivo 30 / satelite 10; aporte mensual de "
        f"{contrib * 100:g} % del patrimonio inicial. Diferencia = patrimonio del camino contra vender el exceso de una vez "
        "(mismos aportes). 'Gana a vender ya' = % de inicios en que el camino lento termino con mas patrimonio.",
    ]
    for label, part in (
        ("Todos los inicios", frame),
        ("Inicios tras caer >= 15 % en 3 meses (como hoy)", frame[frame["fell"]]),
    ):
        for kind in sorted(part["basket"].unique()):
            sub = part[part["basket"] == kind]
            starts = sub["start"].nunique()
            lines += [
                "",
                f"## {label}: {kind} ({starts} inicios)",
                "",
                "| Camino | Dif. 12m mediana % | Dif. 36m mediana % | Dif. 36m peor 10 % | Gana a vender ya (36m) % | "
                "Caida max mediana % | Caida max peor 10 % | Meses hasta satelite <= 12 % |",
                "|---|---:|---:|---:|---:|---:|---:|---:|",
            ]
            for path in PATHS:
                p = sub[sub["path"] == path.name]
                if p.empty:
                    continue
                win = float((p["d36"] > 0).mean() * 100) if path.kind != "now" else float("nan")
                lines.append(
                    f"| {path.name} | {p['d12'].median():.1f} | {p['d36'].median():.1f} | {p['d36'].quantile(0.1):.1f} | "
                    f"{'-' if win != win else f'{win:.0f}'} | {p['dd'].median() * 100:.1f} | {p['dd'].quantile(0.1) * 100:.1f} | "
                    f"{_months(p['reached'])} |"
                )
    lines += [
        "",
        "Stops iguales en todos los caminos (5 x ATR, tope 30 %, Chandelier desde +1R); lo que sale por stop va a nucleo y "
        "defensivo. Costos de XTB "
        f"{cost * 100:.2f} % por lado en ventas y compras del nucleo. Defensivo = caja al {cb.CASH_YIELD * 100:g} % anual.",
        universe.note() if universe is not None else "Universo: cache/bars (sesgo de supervivencia).",
        "Limites: inicios mensuales solapados (no independientes); sector con la clasificacion de hoy; sin oro ni impuestos; "
        "la escalera de ordenes limite no se simula. Un solo camino historico.",
    ]
    return "\n".join(lines)


def _months(series: pd.Series) -> str:
    done = series.dropna()
    if done.empty:
        return "no llega"
    share = len(done) / len(series) * 100
    return f"{done.median():.0f} ({share:.0f} % llega)"
