"""Calibra los golpes de estres (peores caidas historicas) del factor IA, del resto del S&P 500 y de SPY: ``swing validar``.

Canastas con igual ponderacion y rebalanceo diario; el factor usa los tickers de ``config/factors.yaml`` con datos en el
cache. El "resto" usa el universo historico comun (miembros del S&P 500 y S&P 400 de cada mes, con las que salieron y
siguen cotizando); sin el, todo lo que haya en ``cache/bars`` (sesgo de supervivencia).
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pandas as pd
import yaml

if TYPE_CHECKING:
    from swing.services.universo_historico import HistoricalUniverse

_EXCLUDED = {"SPY", "QQQ", "SOXX", "GLD", "IAU"}
_MY_OTHERS = ("GROY", "MELI", "GOOGL", "MUX", "NU", "DXCM")


def _close(bars_dir: Path, ticker: str) -> pd.Series | None:
    path = bars_dir / f"{ticker}.csv"
    if not path.is_file():
        return None
    data = pd.read_csv(path, parse_dates=["date"]).set_index("date")["close"]
    return data[~data.index.duplicated()]


def _basket(ret: pd.DataFrame, names: list[str]) -> pd.Series:
    present = [n for n in names if n in ret.columns]
    return ret[present].mean(axis=1, skipna=True).fillna(0.0)


def _row(label: str, ret: pd.Series) -> str:
    eq = (1 + ret).cumprod()
    dd = (eq / eq.cummax() - 1).min() * 100
    dd60 = (eq / eq.rolling(60).max() - 1).min() * 100
    worst20 = (eq / eq.shift(20) - 1).min() * 100
    y22 = eq[eq.index.year == 2022]
    d22 = f"{(y22 / y22.cummax() - 1).min() * 100:.1f}" if len(y22) else "-"
    return f"| {label} | {dd:.1f} | {dd60:.1f} | {worst20:.1f} | {d22} |"


def run(bars_dir: Path, factors_path: Path, universe: HistoricalUniverse | None = None) -> str:
    """Informe Markdown con las peores caidas por canasta."""
    cfg = yaml.safe_load(factors_path.read_text(encoding="utf-8"))
    factor = [str(t) for t in cfg["factors"]["ia_ampliada"]["tickers"]]
    spy = _close(bars_dir, "SPY")
    if spy is None:
        return "# Calibracion de estres\n\nSin SPY en el cache de velas."
    prices: dict[str, pd.Series] = {}
    for path in sorted(bars_dir.glob("*.csv")):
        name = path.stem
        if name in _EXCLUDED or name.startswith("^") or "=" in name:
            continue
        series = _close(bars_dir, name)
        if series is not None and series.count() > 400:
            prices[name] = series.reindex(spy.index)
    ret = pd.DataFrame(prices).pct_change(fill_method=None)
    if universe is not None:
        others = [t for t in universe.tickers if t in ret.columns and t not in factor]
        member = pd.DataFrame(universe.mask(ret.index, others), index=ret.index, columns=others)
        rest = ret[others].where(member)
        rest_label = "Resto (miembros S&P 500/400 de cada mes)"
    else:
        others = [t for t in ret.columns if t not in factor]
        rest, rest_label = ret, "Resto del cache (sesgo de supervivencia)"
    baskets = {
        "Factor IA (igual ponderado)": _basket(ret, factor),
        rest_label: _basket(rest, others),
        "SPY": spy.pct_change().fillna(0.0),
    }
    lines = [
        "# Calibracion de los golpes de estres",
        "",
        "| Canasta | Caida max % | Peor 60 ruedas (pico a fondo) % | Peor 20 ruedas % | 2022 % |",
        "|---|---:|---:|---:|---:|",
    ]
    for label, series in baskets.items():
        lines.append(_row(label, series))
        lines.append(_row(label + " (2009+)", series["2009":]))
    lines.append(
        _row("Tus otras (" + ", ".join(t for t in _MY_OTHERS if t in ret.columns) + ")", _basket(ret, list(_MY_OTHERS)))
    )
    lines += ["", "Desde el ultimo maximo del 2026-10-06:"]
    for label, series in baskets.items():
        curve = (1 + series["2026-10-06":]).cumprod()
        if len(curve):
            lines.append(f"- {label}: {(curve.iloc[-1] - 1) * 100:.1f} % (minimo {(curve.min() - 1) * 100:.1f} %)")
    lines += [
        "",
        "Los golpes vigentes (factor IA, resto, nucleo, oro, renta fija) estan en `config/v11.yaml`; oro y renta fija son supuestos.",
    ]
    return "\n".join(lines)
