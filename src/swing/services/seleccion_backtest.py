"""Backtest point-in-time de la seleccion: datos XBRL de la SEC + velas en cache + el mismo ranking del screen.

La primera corrida descarga ~330 tablas de la SEC (una por concepto y periodo, ~5-10 min); quedan compactadas en
``cache/sec/frames`` y las siguientes corridas tardan ~1-2 min. Cada mes toma el ultimo cierre, arma los
fundamentales con lo publicado hasta ese dia, aplica las puertas y el score del screen y mide el mes siguiente.
"""

from __future__ import annotations

import datetime as dt
import itertools
import json
import math
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

import pandas as pd

from swing.adapters.cache import BarsCache
from swing.adapters.data_yahoo import to_yahoo_symbol
from swing.adapters.sec_edgar import SecEdgarProvider
from swing.core.discovery import rank_candidates, theme_allowed
from swing.core.frame import IndicatorFrame
from swing.core.fundamentals import Fundamentals
from swing.core.models import StrategyConfig
from swing.core.seleccion_backtest import (
    DURATION_CONCEPTS,
    INSTANT_CONCEPTS,
    SHARES_CONCEPT,
    Fact,
    GroupStats,
    group_stats,
    historical_fundamentals,
    render,
    truncate,
)

if TYPE_CHECKING:
    from swing.services.universo_historico import HistoricalUniverse

Progress = Callable[[str], None]


def load_xbrl(
    sec: SecEdgarProvider, first_year: int, last_year: int, today: dt.date, progress: Progress
) -> tuple[dict[int, dict[str, dict[int, Fact]]], dict[int, list[tuple[dt.date, float]]], int]:
    """``annual[cik][concepto][ano]``, acciones de portada por CIK y cuantas tablas faltaron."""
    annual: dict[int, dict[str, dict[int, Fact]]] = {}
    missing = 0
    total = (len(DURATION_CONCEPTS) + len(INSTANT_CONCEPTS)) * (last_year - first_year + 1)
    done = 0
    for kind, concepts in (("duration", DURATION_CONCEPTS), ("instant", INSTANT_CONCEPTS)):
        for logical, (names, unit) in concepts.items():
            for year in range(first_year, last_year + 1):
                period = f"CY{year}" if kind == "duration" else f"CY{year}Q4I"
                for name in names:
                    rows = sec.frame("us-gaap", name, unit, period, today=today)
                    if rows is None:
                        missing += 1
                        continue
                    for row in rows:
                        try:
                            fact = Fact(end=dt.date.fromisoformat(str(row["end"])[:10]), value=float(row["val"]))
                        except (KeyError, ValueError):
                            continue
                        # El primer concepto de la lista manda: ``setdefault`` no pisa lo ya cargado.
                        annual.setdefault(int(row["cik"]), {}).setdefault(logical, {}).setdefault(year, fact)
                done += 1
                if done % 20 == 0:
                    progress(f"  SEC XBRL: {done}/{total} tablas")
    shares: dict[int, list[tuple[dt.date, float]]] = {}
    taxonomy, concept, unit = SHARES_CONCEPT
    for year in range(first_year, last_year + 2):
        for quarter in (1, 2, 3, 4):
            if dt.date(year, quarter * 3, 1) > today:
                continue
            rows = sec.frame(taxonomy, concept, unit, f"CY{year}Q{quarter}I", today=today)
            if rows is None:
                missing += 1
                continue
            for row in rows:
                try:
                    shares.setdefault(int(row["cik"]), []).append(
                        (dt.date.fromisoformat(str(row["end"])[:10]), float(row["val"]))
                    )
                except (KeyError, ValueError):
                    continue
    for cik, points in shares.items():
        shares[cik] = sorted(dict(points).items())
    return annual, shares, missing


def _universe(cache_root: Path) -> list[tuple[str, str]]:
    path = cache_root / "universe" / "sp500.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [(str(t), str(s)) for t, s in raw if t]


def _month_ends(dates: Sequence[dt.date], start: dt.date, end: dt.date) -> list[dt.date]:
    out: list[dt.date] = []
    for current, following in itertools.pairwise(dates):
        if current.month != following.month and start <= current <= end:
            out.append(current)
    return out


def _backtest_strategy(strategy: StrategyConfig) -> StrategyConfig:
    """Sin objetivo de analistas historico: la puerta de potencial y el objetivo obligatorio no aplican."""
    fundamentals = strategy.fundamentals.model_copy(update={"require_target": False, "min_target_upside_pct": None})
    return strategy.model_copy(update={"fundamentals": fundamentals})


def run(
    strategy: StrategyConfig,
    cache_root: Path,
    sec: SecEdgarProvider,
    *,
    today: dt.date,
    start: dt.date,
    top: int,
    progress: Progress = print,
    history: HistoricalUniverse | None = None,
) -> str:
    """Backtest mensual de la seleccion. Con ``history`` cada mes solo compiten los miembros del indice de ese mes."""
    universe = (
        [(t, history.sectors.get(t, "")) for t in history.tickers] if history is not None else _universe(cache_root)
    )
    if not universe:
        return "# Backtest de la seleccion\n\nSin universo en cache/universe/sp500.json: corre `swing screen` primero.\n"
    bars = BarsCache(cache_root / "bars")
    spy_series = bars.read("SPY")
    if spy_series.is_empty:
        return "# Backtest de la seleccion\n\nSin velas de SPY en cache/bars.\n"
    ciks = sec.ticker_ciks()
    progress(f"seleccion: {len(universe)} tickers; cargando estados financieros XBRL de la SEC...")
    from swing.services import xbrl_data

    data, missing = xbrl_data.load(sec, start.year - 3, today, progress, quarterly=False)
    annual, shares = data.annual, data.shares

    strategy_bt = _backtest_strategy(strategy)
    themes = dict(universe)
    frames: dict[str, IndicatorFrame] = {}
    dates_of: dict[str, pd.DatetimeIndex] = {}
    for ticker, _ in universe:
        series = bars.read(to_yahoo_symbol(ticker))
        if series.is_empty:
            series = bars.read(ticker)
        frame = IndicatorFrame.build(series, strategy_bt) if not series.is_empty else None
        if frame is not None:
            frames[ticker] = frame
            dates_of[ticker] = pd.DatetimeIndex(frame.close.index)
    progress(f"seleccion: {len(frames)} tickers con velas; {sum(1 for t in frames if _cik(ciks, t))} con CIK")

    spy_dates = [b.date for b in spy_series.bars]
    spy_close = {b.date: b.close for b in spy_series.bars}
    month_ends = _month_ends(spy_dates, start, today)
    groups = ("Top", "Puestos 1-3", "Puestos 4-6", f"Puestos 7-{top}", "Pasan las puertas", "Universo (todos)", "SPY")
    returns: dict[str, list[float]] = {g: [] for g in groups}
    counts: dict[str, list[int]] = {g: [] for g in groups}
    with_funds: list[int] = []
    for k, day in enumerate(month_ends[:-1]):
        following = month_ends[k + 1]
        stamp, next_stamp = pd.Timestamp(day), pd.Timestamp(following)
        frames_d: dict[str, IndicatorFrame] = {}
        forward: dict[str, float] = {}
        funds: dict[str, Fundamentals] = {}
        for ticker, frame in frames.items():
            if history is not None and not history.is_member(ticker, day):
                continue
            index = dates_of[ticker]
            i = int(index.searchsorted(stamp, side="right")) - 1
            if i < 260 or (stamp - index[i]).days > 7:
                continue
            j = int(index.searchsorted(next_stamp, side="right")) - 1
            close_now = float(frame.close.iloc[i])
            if j <= i or close_now <= 0.0:
                continue
            frames_d[ticker] = truncate(frame, i)
            forward[ticker] = float(frame.close.iloc[j]) / close_now - 1.0
            cik = _cik(ciks, ticker)
            if cik is not None:
                f = historical_fundamentals(
                    ticker, cik, day, close_now, annual, shares.get(cik, []), sector=themes.get(ticker)
                )
                if f is not None:
                    funds[ticker] = f
        with_funds.append(len(funds))
        result = rank_candidates(
            frames_d,
            themes,
            strategy_bt,
            top=len(frames_d) or 1,
            fundamentals=funds,
            min_score=strategy_bt.screener.min_composite_score,
        )
        picks: list[str] = []
        per_theme: dict[str, int] = {}
        for candidate in result.candidates:
            if len(picks) >= top:
                break
            if not theme_allowed(candidate.theme, per_theme, strategy_bt.screener.max_per_theme):
                continue
            picks.append(candidate.ticker)
            per_theme[candidate.theme] = per_theme.get(candidate.theme, 0) + 1
        spy_ret = spy_close[following] / spy_close[day] - 1.0
        buckets = {
            "Top": picks,
            "Puestos 1-3": picks[:3],
            "Puestos 4-6": picks[3:6],
            f"Puestos 7-{top}": picks[6:],
            "Pasan las puertas": [c.ticker for c in result.candidates],
            "Universo (todos)": list(forward),
        }
        for name, members in buckets.items():
            values = [forward[t] for t in members if t in forward]
            returns[name].append(sum(values) / len(values) if values else math.nan)
            counts[name].append(len(values))
        returns["SPY"].append(spy_ret)
        counts["SPY"].append(1)
        if (k + 1) % 12 == 0:
            progress(f"  {day}: {len(picks)} elegidos, {len(result.candidates)} pasan, {len(funds)} con fundamentales")

    benchmark = returns["SPY"]
    stats: list[GroupStats] = []
    for name in groups:
        item = group_stats(name, returns[name], benchmark, [c for c in counts[name] if c])
        if item is not None:
            stats.append(item)
    vs_gates = [
        (t - g) if not (math.isnan(t) or math.isnan(g)) else math.nan
        for t, g in zip(returns["Top"], returns["Pasan las puertas"], strict=True)
    ]
    extra = group_stats("Top menos 'pasan las puertas'", vs_gates, [0.0] * len(vs_gates), [1] * len(vs_gates))
    notes = []
    if extra is not None:
        notes.append(
            f"Top menos 'pasan las puertas' (lo que agrega el orden del score): {extra.mean_excess * 100:+.2f} % al mes, "
            f"IC 95 % [{extra.excess_ci[0] * 100:+.2f} %; {extra.excess_ci[1] * 100:+.2f} %], "
            f"gana {extra.beat_share * 100:.0f} % de los meses."
        )
    if missing:
        notes.append(f"{missing} tablas XBRL sin respuesta (se uso lo que habia en cache).")
    return render(
        stats,
        start=month_ends[0] if month_ends else start,
        end=month_ends[-1] if month_ends else today,
        top=top,
        universe=len(frames),
        with_fundamentals=sum(with_funds) / len(with_funds) if with_funds else 0.0,
        notes=notes,
        universe_note=history.note() if history is not None else "",
    )


def _cik(ciks: Mapping[str, int], ticker: str) -> int | None:
    key = ticker.upper()
    return ciks.get(key) or ciks.get(key.replace(".", "-")) or ciks.get(key.replace(".", ""))
