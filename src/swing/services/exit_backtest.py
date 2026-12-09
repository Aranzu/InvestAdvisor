"""Orquestacion del backtest de salidas: carga las barras en cache, corre las variantes en paralelo y arma el informe.

La logica (simulacion, metricas, bootstrap) vive en ``core/exit_backtest.py``; aca solo hay I/O y formato.
"""

from __future__ import annotations

import datetime as dt
import itertools
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import pandas as pd

from swing.adapters.cache import BarsCache
from swing.core import exit_backtest as bt
from swing.core.indicators import atr, highest, lowest, sma
from swing.core.models import V11Config

if TYPE_CHECKING:
    from swing.services.universo_historico import HistoricalUniverse

#: Variantes del informe principal (``sin_stop`` es el benchmark de mantener sin ninguna regla de salida).
MAIN_VARIANTS = ("sin_stop", "solo_stop_inicial", "original_v11", "actual", "moderada", "amplia", "adoptada")
REFERENCE = "solo_stop_inicial"
STRESS_YEARS = (2008, 2020, 2022)
LABELS = {
    "sin_stop": "Sin stop (mantener)",
    "solo_stop_inicial": "Solo stop inicial (R2)",
    "original_v11": "Original v11",
    "actual": "Actual",
    "moderada": "Moderada",
    "amplia": "Amplia",
    "adoptada": "Adoptada: stop y Chandelier 5 x ATR",
}


def load_bars(
    cache_dir: Path, tickers: Sequence[str], universe: HistoricalUniverse | None = None
) -> tuple[list[bt.Bars], list[str]]:
    """Barras diarias de la cache como arreglos con ATR14, maximo de 20 ruedas y SMA200. Devuelve (series, faltantes).

    Con ``universe`` cada serie trae ``eligible``: solo se generan entradas los dias en que era miembro del indice.
    """
    cache = BarsCache(cache_dir)
    out: list[bt.Bars] = []
    missing: list[str] = []
    for ticker in tickers:
        path = cache.path_for(ticker)
        if not path.is_file():
            missing.append(ticker)
            continue
        frame = pd.read_csv(path, parse_dates=["date"]).dropna(subset=["open", "high", "low", "close"])
        frame = frame[(frame["close"] > 0) & (frame["open"] > 0) & (frame["high"] >= frame["low"])]
        frame = frame.sort_values("date").drop_duplicates("date").reset_index(drop=True)
        if len(frame) < bt.MIN_HISTORY + 100:
            missing.append(ticker)
            continue
        high, low, close = frame["high"], frame["low"], frame["close"]
        out.append(
            bt.Bars(
                ticker=ticker,
                dates=np.array([d.toordinal() for d in frame["date"].dt.date], dtype=np.int64),
                open=frame["open"].to_numpy(float),
                high=high.to_numpy(float),
                low=low.to_numpy(float),
                close=close.to_numpy(float),
                atr=atr(high, low, close, 14).to_numpy(float),
                high_20=highest(high, 20).to_numpy(float),
                sma200=sma(close, 200).to_numpy(float),
                sma50=sma(close, 50).to_numpy(float),
                low_10=lowest(low, 10).to_numpy(float),
                low_20=lowest(low, 20).to_numpy(float),
                eligible=None
                if universe is None or ticker == "SPY"
                else universe.mask(pd.DatetimeIndex(frame["date"]), [ticker])[:, 0],
            )
        )
    return out, missing


def _run(args: tuple[bt.Bars, list[tuple[str, V11Config | None]], int, int, bool]) -> tuple[str, dict[str, Any]]:
    bars, variants, step, horizon, trend = args
    return bars.ticker, bt.run_ticker(bars, variants, step, horizon, trend_filter=trend)


def collect(
    series: Sequence[bt.Bars],
    variants: Sequence[tuple[str, V11Config | None]],
    *,
    step: int,
    horizon: int,
    trend_filter: bool,
    workers: int,
) -> dict[str, Any]:
    """Corre todas las variantes sobre todos los tickers y concatena las operaciones (pareadas por senal)."""
    jobs = [(bars, list(variants), step, horizon, trend_filter) for bars in series]
    if workers > 1:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(_run, jobs, chunksize=4))
    else:
        results = [_run(job) for job in jobs]
    names = [name for name, _ in variants]
    tickers: list[str] = []
    signal: list[np.ndarray] = []
    atr_pct: list[np.ndarray] = []
    columns: dict[str, dict[str, list[np.ndarray]]] = {
        n: {k: [] for k in ("ret", "held", "mfe", "kind", "after")} for n in names
    }
    for ticker, data in results:
        count = len(data["signal"])
        if count == 0:
            continue
        tickers += [ticker] * count
        signal.append(data["signal"])
        atr_pct.append(data["atr_pct"])
        for name in names:
            for key in columns[name]:
                columns[name][key].append(data[name][key])
    if not signal:
        return {"n": 0, "variants": names}
    return {
        "n": int(sum(len(s) for s in signal)),
        "variants": names,
        "tickers": np.array(tickers),
        "signal": np.concatenate(signal),
        "atr_pct": np.concatenate(atr_pct),
        "columns": {n: {k: np.concatenate(v) for k, v in cols.items()} for n, cols in columns.items()},
    }


def _regime(series: Sequence[bt.Bars], signal: np.ndarray) -> np.ndarray:
    """``True`` si SPY cerraba sobre su SMA200 en la rueda de la senal (``False`` sin dato)."""
    spy = next((b for b in series if b.ticker == "SPY"), None)
    if spy is None:
        return np.ones(len(signal), dtype=bool)
    idx = np.searchsorted(spy.dates, signal, side="right") - 1
    idx = np.clip(idx, 0, len(spy.dates) - 1)
    return np.asarray(spy.close[idx] > spy.sma200[idx])


def _months(signal: np.ndarray) -> np.ndarray:
    epoch_days = signal - dt.date(1970, 1, 1).toordinal()
    return epoch_days.astype("datetime64[D]").astype("datetime64[M]").astype(np.int64)


def _years(signal: np.ndarray) -> np.ndarray:
    epoch_days = signal - dt.date(1970, 1, 1).toordinal()
    return epoch_days.astype("datetime64[D]").astype("datetime64[Y]").astype(np.int64) + 1970


def _pct(value: float, digits: int = 1, signed: bool = False) -> str:
    if value != value:
        return "-"
    return f"{value * 100:+.{digits}f} %" if signed else f"{value * 100:.{digits}f} %"


def _tail_ratio(stats: dict[str, float]) -> str:
    """Retorno medio por unidad de riesgo de cola (|percentil 5|): cuanto se gana por cada punto que se arriesga."""
    return f"{stats['mean'] / abs(stats['p5']):.2f}" if stats["p5"] < 0 else "-"


def _pf(value: float) -> str:
    return "inf" if value == float("inf") else f"{value:.2f}"


def _summary_table(stats: dict[str, dict[str, float]], names: Sequence[str]) -> list[str]:
    lines = [
        "| Variante | Operaciones | Retorno medio | Mediana | Aciertos | Factor de beneficio | Peor 5 % | Perdidas > 20 % | "
        "Retorno / mes en mercado | Retorno / cola | Dias en mercado | Salidas por stop | Salidas prematuras |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name in names:
        s = stats[name]
        if not s.get("n"):
            continue
        lines.append(
            f"| {LABELS.get(name, name)} | {int(s['n']):,} | {_pct(s['mean'], signed=True)} | {_pct(s['median'], signed=True)} | "
            f"{_pct(s['win_rate'], 0)} | {_pf(s['profit_factor'])} | {_pct(s['p5'], signed=True)} | "
            f"{_pct(s['loss_over_20'], 1)} | {_pct(s['per_month'], 2, True)} | {_tail_ratio(s)} | {s['mean_held']:.0f} | "
            f"{_pct(s['exited'], 0)} | {_pct(s['premature'], 0)} |"
        )
    return lines


def _diff_table(data: dict[str, Any], names: Sequence[str], references: Sequence[str]) -> list[str]:
    cols = data["columns"]
    cluster = _months(data["signal"])
    lines = [
        "| Variante | " + " | ".join(f"vs {LABELS[r]}" for r in references) + " |",
        "|---|" + "---:|" * len(references),
    ]
    for name in names:
        cells = []
        for ref in references:
            if name == ref:
                cells.append("-")
                continue
            point, lo, hi = bt.cluster_bootstrap_diff(cols[name]["ret"], cols[ref]["ret"], cluster)
            mark = " **" if (lo > 0 or hi < 0) else ""
            cells.append(f"{_pct(point, 2, True)} [{_pct(lo, 2, True)}; {_pct(hi, 2, True)}]{mark}")
        lines.append(f"| {LABELS[name]} | " + " | ".join(cells) + " |")
    return lines


def _segment_table(data: dict[str, Any], names: Sequence[str], masks: dict[str, np.ndarray], metric: str) -> list[str]:
    cols = data["columns"]
    header = "| Segmento | Operaciones | " + " | ".join(LABELS[n] for n in names) + " |"
    lines = [header, "|---|---:|" + "---:|" * len(names)]
    for label, mask in masks.items():
        count = int(mask.sum())
        if count < 30:
            continue
        stats = bt.split_summary({n: cols[n] for n in names}, mask)
        cells = [
            _pct(stats[n][metric], 2, True) if metric in ("mean", "per_month") else _pct(stats[n][metric], 1)
            for n in names
        ]
        lines.append(f"| {label} | {count:,} | " + " | ".join(cells) + " |")
    return lines


def _grid(
    series: Sequence[bt.Bars], base: V11Config, *, step: int, horizon: int, trend: bool, workers: int
) -> list[str]:
    """Sensibilidad: umbral del break-even x fraccion asegurada, con el resto de la variante ``moderada`` fijo."""
    breakevens = (0.5, 0.67, 1.0, 1.5, bt.UNREACHABLE_R)
    fractions = (0.0, 0.33, 0.5, 0.75)
    variants: list[tuple[str, V11Config | None]] = []
    for be, frac in itertools.product(breakevens, fractions):
        cfg = bt.variant_config(base, "moderada").model_copy(update={"breakeven_r": be, "lock_fraction": frac})
        variants.append((f"be{be:g}_f{frac:g}", cfg))
    data = collect(series, variants, step=step, horizon=horizon, trend_filter=trend, workers=workers)
    if not data["n"]:
        return ["Sin operaciones."]
    stats = {n: bt.summarize(**data["columns"][n]) for n in data["variants"]}
    lines = [
        "| Break-even desde | " + " | ".join(f"asegura {int(f * 100)} %" for f in fractions) + " |",
        "|---|" + "---:|" * len(fractions),
    ]
    for be in breakevens:
        label = "nunca" if be >= bt.UNREACHABLE_R else f"+{be:g}R"
        cells = []
        for f in fractions:
            s = stats[f"be{be:g}_f{f:g}"]
            cells.append(
                f"media {_pct(s['mean'], 2, True)} / mediana {_pct(s['median'], 1, True)} / aciertos {_pct(s['win_rate'], 0)}"
            )
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    return lines


def _chandelier_family(
    series: Sequence[bt.Bars], base: V11Config, *, step: int, horizon: int, trend: bool, workers: int
) -> list[str]:
    """Sin break-even ni asegurar ganancia: solo el stop inicial y un Chandelier mas o menos holgado."""
    none = {
        "breakeven_r": bt.UNREACHABLE_R,
        "lock_start_r": bt.UNREACHABLE_R,
        "lock_fraction": 0.0,
        "chandelier_high": "high_20",
    }
    variants: list[tuple[str, V11Config | None]] = [("sin_stop", None)]
    labels = {"sin_stop": "Sin stop (mantener)"}
    for initial in (3.0, 4.0, 5.0):
        name = f"inicial{initial:g}"
        variants.append(
            (
                name,
                base.model_copy(update={**none, "hard_stop_atr_mult": initial, "trailing_start_r": bt.UNREACHABLE_R}),
            )
        )
        labels[name] = f"Solo stop inicial {initial:g} x ATR"
    for mult in (3.0, 4.0, 5.0):
        for start in (1.0, 2.0):
            name = f"chand{mult:g}_{start:g}"
            variants.append(
                (
                    name,
                    base.model_copy(
                        update={**none, "hard_stop_atr_mult": 3.0, "trailing_atr_mult": mult, "trailing_start_r": start}
                    ),
                )
            )
            labels[name] = f"Stop 3 x ATR + Chandelier {mult:g} x ATR desde +{start:g}R"
    for mult in (4.0, 5.0):
        name = f"ambos{mult:g}"
        variants.append(
            (
                name,
                base.model_copy(
                    update={**none, "hard_stop_atr_mult": mult, "trailing_atr_mult": mult, "trailing_start_r": 1.0}
                ),
            )
        )
        labels[name] = f"Stop y Chandelier {mult:g} x ATR (desde +1R)"
    for preset in ("original_v11", "amplia"):
        variants.append((preset, bt.variant_config(base, preset)))
        labels[preset] = LABELS[preset]
    data = collect(series, variants, step=step, horizon=horizon, trend_filter=trend, workers=workers)
    if not data["n"]:
        return ["Sin operaciones."]
    stats = {n: bt.summarize(**data["columns"][n]) for n in data["variants"]}
    lines = [
        "| Variante | Retorno medio | Mediana | Aciertos | Peor 5 % | Perdidas > 20 % | Retorno / mes en mercado | Retorno / cola | Dias en mercado | Salidas prematuras |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name in data["variants"]:
        s = stats[name]
        lines.append(
            f"| {labels[name]} | {_pct(s['mean'], 2, True)} | {_pct(s['median'], 1, True)} | {_pct(s['win_rate'], 0)} | "
            f"{_pct(s['p5'], 1, True)} | {_pct(s['loss_over_20'], 1)} | {_pct(s['per_month'], 2, True)} | {_tail_ratio(s)} | "
            f"{s['mean_held']:.0f} | {_pct(s['premature'], 0)} |"
        )
    # Robustez 1: diferencia pareada con IC contra el stop inicial de 3 x ATR y contra la variante amplia.
    cols, cluster = data["columns"], _months(data["signal"])
    lines += [
        "",
        "**Diferencia de retorno medio por operacion** (pareada; IC 95 % por mes de senal; ** = no incluye 0):",
        "",
    ]
    lines += ["| Variante | vs Solo stop inicial 3 x ATR | vs Amplia |", "|---|---:|---:|"]
    for name in data["variants"]:
        cells = []
        for ref in ("inicial3", "amplia"):
            if name == ref:
                cells.append("-")
                continue
            point, lo, hi = bt.cluster_bootstrap_diff(cols[name]["ret"], cols[ref]["ret"], cluster)
            cells.append(
                f"{_pct(point, 2, True)} [{_pct(lo, 2, True)}; {_pct(hi, 2, True)}]"
                + (" **" if (lo > 0 or hi < 0) else "")
            )
        lines.append(f"| {labels[name]} | " + " | ".join(cells) + " |")
    # Robustez 2: retorno medio y aciertos por epoca (que el patron no dependa de un solo periodo).
    years = _years(data["signal"])
    eras = (("2009-2013", 2009, 2013), ("2014-2018", 2014, 2018), ("2019-2022", 2019, 2022), ("2023-2026", 2023, 2026))
    lines += ["", "**Por epoca de entrada** (retorno medio / aciertos):", ""]
    lines += ["| Variante | " + " | ".join(label for label, _, _ in eras) + " |", "|---|" + "---:|" * len(eras)]
    for name in data["variants"]:
        cells = []
        for _, lo_year, hi_year in eras:
            mask = (years >= lo_year) & (years <= hi_year)
            st = bt.summarize(*(cols[name][k][mask] for k in ("ret", "held", "mfe", "kind", "after")))
            cells.append(f"{_pct(st['mean'], 2, True)} / {_pct(st['win_rate'], 0)}" if st.get("n") else "-")
        lines.append(f"| {labels[name]} | " + " | ".join(cells) + " |")
    return lines


def run_report(
    *,
    cache_dir: Path,
    tickers: Sequence[str],
    universe: HistoricalUniverse | None = None,
    base: V11Config,
    horizons: Sequence[int] = (126,),
    step: int = 21,
    trend_filter: bool = True,
    workers: int = 8,
    grid: bool = False,
) -> str:
    """Informe Markdown del backtest de salidas."""
    series, missing = load_bars(cache_dir, [*tickers, "SPY"], universe)
    stock_series = [b for b in series if b.ticker != "SPY"]
    variants: list[tuple[str, V11Config | None]] = [
        (name, None if name == "sin_stop" else bt.variant_config(base, name)) for name in MAIN_VARIANTS
    ]
    first, last = min(int(b.dates[0]) for b in stock_series), max(int(b.dates[-1]) for b in stock_series)
    out = [
        "# Backtest de las reglas de salida (estrategia v11)",
        "",
        f"Generado {dt.datetime.now():%Y-%m-%d %H:%M}. Datos diarios {dt.date.fromordinal(first)} a {dt.date.fromordinal(last)}; "
        f"{len(stock_series)} tickers (faltan o con poca historia: {len(missing)}).",
        "",
        "## Que mide y que no",
        "",
        f"- **Mide solo las salidas.** Una entrada neutral por ticker cada {step} ruedas"
        + (" (solo con el cierre sobre su SMA200, como pide la seleccion)" if trend_filter else "")
        + ", sin mirar fundamentales ni momentum. No dice si la seleccion funciona.",
        "- **Mismo codigo que `review`:** el stop de cada rueda sale de `v11.protective_stop`. La entrada es a la apertura "
        "siguiente a la senal; el stop se evalua al cierre y, si se rompe, se vende a la apertura siguiente (los gaps cuentan).",
        "- **Sin costos, comisiones ni impuestos.** Tras la salida el capital queda en caja sin rendir; por eso se muestra "
        "tambien el retorno por mes en mercado.",
        (
            f"- **Universo:** {universe.note()} Las diferencias entre variantes (mismas entradas) dependen poco del sesgo."
            if universe is not None
            else "- **Sesgo de supervivencia:** el universo son los tickers de la watchlist y la cartera, que subieron mas "
            "que el promedio historico. Eleva todos los niveles; las diferencias entre variantes se afectan menos."
        ),
        "- **Las entradas se solapan en el tiempo**, asi que los intervalos de confianza remuestrean por mes de senal "
        "(1.000+ operaciones no son 1.000 observaciones independientes).",
        "- **Salida prematura:** salida sin perdida tras la cual el precio subio otro "
        f"{bt.PREMATURE_UPSIDE * 100:.0f} % en las {bt.AFTER_SESSIONS} ruedas siguientes.",
        "",
        "## Variantes",
        "",
        "| Variante | Break-even desde | Asegurar ganancia | Chandelier |",
        "|---|---|---|---|",
        "| Sin stop (mantener) | - | - | - |",
        "| Solo stop inicial (R2) | - | - | - |",
        "| Original v11 | +1,5R (sobre el ancla) | no | maximo de 20 ruedas, desde +1,5R |",
        "| Actual | +0,5R | 50 % desde +1R | maximo de 20 ruedas, desde +1R |",
        "| Moderada | +0,67R | 33 % desde +1R | maximo desde la entrada (20 ruedas), desde +1R |",
        "| Amplia | +1R | 33 % desde +1,5R | maximo desde la entrada (20 ruedas), desde +1R |",
        "| Adoptada | - | - | 5 x ATR desde +1R (el stop inicial tambien es 5 x ATR) |",
        "",
        "R = distancia de la entrada a su stop inicial = min(30 %, N x ATR14), con N = 3 salvo en la variante adoptada (N = 5).",
        "",
    ]
    for index, horizon in enumerate(horizons):
        data = collect(stock_series, variants, step=step, horizon=horizon, trend_filter=trend_filter, workers=workers)
        out += [f"## Horizonte de {horizon} ruedas (~{horizon / 21:.0f} meses)", ""]
        if not data["n"]:
            out += ["Sin operaciones.", ""]
            continue
        cols = data["columns"]
        stats = {n: bt.summarize(**cols[n]) for n in data["variants"]}
        out += [f"{data['n']:,} entradas pareadas ({len(set(data['tickers']))} tickers).", ""]
        out += _summary_table(stats, MAIN_VARIANTS)
        out += [
            "",
            "**Diferencia de retorno medio por operacion** (pareada, IC 95 % por mes de senal; ** = el intervalo no incluye 0):",
            "",
        ]
        out += _diff_table(data, [n for n in MAIN_VARIANTS if n != "sin_stop"], [REFERENCE, "original_v11", "actual"])
        if index == 0:
            signal = data["signal"]
            bull = _regime(series, signal)
            vol = data["atr_pct"]
            terciles = np.percentile(vol, [33.3, 66.7])
            years = _years(signal)
            names = [n for n in MAIN_VARIANTS if n != "sin_stop"]
            masks = {"Mercado alcista (SPY sobre su SMA200)": bull, "Mercado bajista (SPY bajo su SMA200)": ~bull}
            out += ["", "### Por regimen de mercado: retorno medio", "", *_segment_table(data, names, masks, "mean")]
            masks = {
                f"ATR bajo (< {terciles[0]:.1f} % del precio)": vol < terciles[0],
                f"ATR medio ({terciles[0]:.1f}-{terciles[1]:.1f} %)": (vol >= terciles[0]) & (vol < terciles[1]),
                f"ATR alto (> {terciles[1]:.1f} %)": vol >= terciles[1],
            }
            out += ["", "### Por volatilidad: retorno medio", "", *_segment_table(data, names, masks, "mean")]
            out += ["", "### Por volatilidad: salidas prematuras", "", *_segment_table(data, names, masks, "premature")]
            masks = {f"Entradas de {year}": years == year for year in STRESS_YEARS}
            out += ["", "### Anios de estres: retorno medio", "", *_segment_table(data, names, masks, "mean")]
            masks = {f"Entradas de {year}": years == year for year in sorted(set(years.tolist()))}
            out += ["", "### Por anio de entrada: retorno medio", "", *_segment_table(data, names, masks, "mean")]
        out.append("")
    if grid:
        out += [
            "## Sensibilidad: break-even x porcentaje asegurado",
            "",
            f"Variante moderada con el break-even y la fraccion asegurada cambiados, horizonte {horizons[0]} ruedas. "
            "Cada celda: retorno por mes en mercado / percentil 5 de la operacion. **Es exploratorio**: mirar 15 "
            "combinaciones y quedarse con la mejor sobreajusta; sirve para ver la forma de la respuesta, no para elegir un decimal.",
            "",
        ]
        out += _grid(stock_series, base, step=step, horizon=horizons[0], trend=trend_filter, workers=workers)
        out += [
            "",
            "## Sensibilidad: stop inicial y Chandelier mas holgados (sin break-even ni asegurar ganancia)",
            "",
            f"Horizonte {horizons[0]} ruedas. ¿Un stop mas ancho o un trailing mas holgado se queda con mas de la subida? "
            "Tambien exploratorio: son pocas combinaciones, pero se mira la tendencia, no el mejor valor.",
            "",
        ]
        out += _chandelier_family(
            stock_series, base, step=step, horizon=horizons[0], trend=trend_filter, workers=workers
        )
        out.append("")
    return "\n".join(out)


SOLUTIONS_LABELS = {
    "adoptada": "Adoptada (Chandelier desde +1R)",
    "t60_0": "Stop de tiempo: 60 ruedas, retorno < 0 %",
    "t60_5": "Stop de tiempo: 60 ruedas, retorno < +5 %",
    "t90_5": "Stop de tiempo: 90 ruedas, retorno < +5 %",
    "sma50_1": "Cierre bajo SMA50",
    "sma50_2": "2 cierres bajo SMA50",
    "sma200_1": "Cierre bajo SMA200",
    "don10": "Canal: cierre bajo el minimo de 10 ruedas",
    "don20": "Canal: cierre bajo el minimo de 20 ruedas",
    "apretar_40": "Endurecer: tras 40 ruedas en perdida, 3 x ATR bajo el maximo de 20",
    "combo_t60_don20": "Combo: stop de tiempo 60/+5 % + canal de 20",
}


def run_solutions_report(
    *,
    cache_dir: Path,
    tickers: Sequence[str],
    universe: HistoricalUniverse | None = None,
    base: V11Config,
    horizon: int = 126,
    step: int = 21,
    trend_filter: bool = True,
    workers: int = 8,
) -> str:
    """Informe de reglas de salida para posiciones que **no despegan** (el Chandelier solo actua desde +1R)."""
    series, missing = load_bars(cache_dir, [*tickers, "SPY"], universe)
    stock_series = [b for b in series if b.ticker != "SPY"]
    names = ["adoptada", *bt.OVERLAYS]
    variants: list[tuple[str, V11Config | None]] = [(name, bt.variant_config(base, name)) for name in names]
    data = collect(stock_series, variants, step=step, horizon=horizon, trend_filter=trend_filter, workers=workers)
    out = [
        "# Salidas para posiciones que no despegan",
        "",
        f"Generado {dt.datetime.now():%Y-%m-%d %H:%M}. {len(stock_series)} tickers (faltan: {len(missing)}), horizonte "
        f"{horizon} ruedas, una entrada por ticker cada {step} ruedas sobre su SMA200, misma base que `backtest-exits`.",
        "",
        "El Chandelier de la estrategia solo actua desde +1R; una posicion que nunca sube queda con el stop inicial (5 x ATR, hasta 30 %). "
        "Aqui se mide que reglas extra la sacan antes **sin dañar** el resto. Misma simulacion: se evalua al cierre y se vende a la "
        "apertura siguiente. Sin costos; universo con sesgo de supervivencia; exploratorio.",
        "",
    ]
    if not data["n"]:
        return "\n".join([*out, "Sin operaciones."])
    cols = data["columns"]
    labels = {n: SOLUTIONS_LABELS.get(n, n) for n in names}
    never = cols["adoptada"]["mfe"] < 0.10  # nunca subio +10 % a cierre en el caso base
    cluster = _months(data["signal"])
    n_never = int(never.sum())
    out += [
        f"{data['n']:,} entradas pareadas; **{n_never:,} ({n_never / data['n'] * 100:.0f} %) nunca subieron +10 %** en el caso base "
        "(el grupo que el Chandelier no protege).",
        "",
        "## Todas las operaciones",
        "",
        "| Variante | Retorno medio | Mediana | Aciertos | Peor 5 % | Perdidas > 20 % | Ruedas en mercado | Salidas por la regla extra | "
        "Dif. vs adoptada (IC 95 %) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name in names:
        c = cols[name]
        s = bt.summarize(**c)
        extra = float((c["kind"] == bt.EXIT_OVERLAY).mean())
        if name == "adoptada":
            diff = "-"
        else:
            point, lo, hi = bt.cluster_bootstrap_diff(c["ret"], cols["adoptada"]["ret"], cluster)
            diff = f"{_pct(point, 2, True)} [{_pct(lo, 2, True)}; {_pct(hi, 2, True)}]" + (
                " **" if lo > 0 or hi < 0 else ""
            )
        out.append(
            f"| {labels[name]} | {_pct(s['mean'], signed=True)} | {_pct(s['median'], signed=True)} | {_pct(s['win_rate'], 0)} | "
            f"{_pct(s['p5'], signed=True)} | {_pct(s['loss_over_20'], 1)} | {s['mean_held']:.0f} | {_pct(extra, 0)} | {diff} |"
        )
    out += [
        "",
        "## Solo las posiciones que nunca subieron +10 %",
        "",
        "| Variante | Retorno medio | Mediana | Aciertos | Peor 5 % | Perdidas > 20 % | Ruedas en mercado |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for name in names:
        c = {k: v[never] for k, v in cols[name].items()}
        s = bt.summarize(**c)
        out.append(
            f"| {labels[name]} | {_pct(s['mean'], signed=True)} | {_pct(s['median'], signed=True)} | {_pct(s['win_rate'], 0)} | "
            f"{_pct(s['p5'], signed=True)} | {_pct(s['loss_over_20'], 1)} | {s['mean_held']:.0f} |"
        )
    out += [
        "",
        "## Las que si despegan (mfe >= +10 %): lo que cuesta la regla extra",
        "",
        "| Variante | Retorno medio | Mediana | Aciertos |",
        "|---|---:|---:|---:|",
    ]
    for name in names:
        c = {k: v[~never] for k, v in cols[name].items()}
        s = bt.summarize(**c)
        out.append(
            f"| {labels[name]} | {_pct(s['mean'], signed=True)} | {_pct(s['median'], signed=True)} | {_pct(s['win_rate'], 0)} |"
        )
    out += ["", "_No es asesoria financiera personalizada._"]
    return "\n".join(out)


def default_universe(watchlist: Sequence[str], extra: Sequence[str] = ()) -> list[str]:
    seen: dict[str, None] = {}
    for ticker in [*watchlist, *extra]:
        seen.setdefault(ticker, None)
    return list(seen)
