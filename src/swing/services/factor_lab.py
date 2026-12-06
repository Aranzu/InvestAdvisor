"""Laboratorio de factores y backtest del screen por factores (``swing validar --factores``).

1. Arma un **panel mensual** (ultimo cierre de cada mes): para cada ticker del universo amplio (S&P 500 + S&P 400) los
   factores de ``core.factores`` con lo publicado a esa fecha y el retorno de los 1, 3, 6 y 12 meses siguientes.
2. **Laboratorio:** por factor y horizonte, la correlacion de rangos (IC) entre el percentil del factor dentro de su
   sector y el retorno futuro, con IC 95 % por bootstrap de bloques, y la diferencia entre el quintil alto y el bajo.
3. **Backtest del score:** con los pesos de ``config/strategy.yaml`` (``factores``) arma cada mes el top N que pasa los
   filtros de riesgo, lo mantiene ``hold_months`` (carteras superpuestas, Jegadeesh-Titman) y lo compara con el
   universo, el SPY y el MDY (medianas).
"""

from __future__ import annotations

import datetime as dt
import itertools
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from swing.adapters.cache import BarsCache
from swing.adapters.data_yahoo import provider_from_project as bars_provider
from swing.adapters.data_yahoo import to_yahoo_symbol
from swing.adapters.dividends import DividendsCache, total_return_index
from swing.adapters.parallel import parallel_map
from swing.adapters.sec_edgar import SecEdgarProvider
from swing.adapters.universe import Member, broad_members, index_changes
from swing.core.factores import (
    FACTORS,
    LABELS,
    PriceView,
    XbrlData,
    composite,
    is_balance_sheet_financial,
    neutral_percentiles,
    snapshot,
    spearman,
)
from swing.core.membership import members_on, same_company, sector_from_sic
from swing.core.models import FactorScreenConfig
from swing.core.seleccion_backtest import bootstrap_ci, group_stats

Progress = Callable[[str], None]
HORIZONS = (1, 3, 6, 12)


@dataclass(slots=True)
class Prices:
    dates: list[dt.date]
    close: np.ndarray
    high: np.ndarray
    volume: np.ndarray
    total: np.ndarray
    """Indice de retorno total (dividendos reinvertidos); igual a ``close`` si no hay dividendos."""

    def index_on(self, day: dt.date) -> int | None:
        """Ultima vela en o antes de ``day`` (a lo mas 7 dias antes)."""
        lo, hi = 0, len(self.dates)
        while lo < hi:
            mid = (lo + hi) // 2
            if self.dates[mid] <= day:
                lo = mid + 1
            else:
                hi = mid
        i = lo - 1
        if i < 0 or (day - self.dates[i]).days > 7:
            return None
        return i

    def view(self, i: int) -> PriceView | None:
        if i < 260:
            return None
        close = self.close
        returns = np.diff(np.log(close[i - 60 : i + 1]))
        return PriceView(
            close=float(close[i]),
            close_21=float(close[i - 21]),
            close_252=float(close[i - 252]),
            high_252=float(self.high[i - 251 : i + 1].max()),
            sma50=float(close[i - 49 : i + 1].mean()),
            vol_60=float(returns.std() * math.sqrt(252.0)),
        )

    def sma200(self, i: int) -> float | None:
        return float(self.close[i - 199 : i + 1].mean()) if i >= 199 else None

    def adv_usd(self, i: int) -> float | None:
        if i < 20:
            return None
        return float((self.close[i - 19 : i + 1] * self.volume[i - 19 : i + 1]).mean())


def load_prices(bars: BarsCache, ticker: str, dividends: DividendsCache | None = None) -> Prices | None:
    series = bars.read(to_yahoo_symbol(ticker))
    if series.is_empty:
        return None
    rows = series.bars
    dates = [b.date for b in rows]
    closes = [b.close for b in rows]
    divs = dividends.get(ticker) if dividends is not None else None
    return Prices(
        dates=dates,
        close=np.array(closes, dtype=float),
        high=np.array([b.high for b in rows], dtype=float),
        volume=np.array([float(b.volume) for b in rows], dtype=float),
        total=np.array(total_return_index(dates, closes, divs) if divs else closes, dtype=float),
    )


def month_ends(dates: Sequence[dt.date], start: dt.date, end: dt.date) -> list[dt.date]:
    return [a for a, b in itertools.pairwise(dates) if a.month != b.month and start <= a <= end]


@dataclass(slots=True)
class MonthPanel:
    day: dt.date
    factors: dict[str, dict[str, float | None]] = field(default_factory=dict)
    base: dict[str, dict[str, float | None]] = field(default_factory=dict)
    close: dict[str, float] = field(default_factory=dict)
    passes: dict[str, bool] = field(default_factory=dict)
    adv: dict[str, float] = field(default_factory=dict)


def risk_gates(
    base: Mapping[str, float | None], view: PriceView, sma200: float | None, adv: float | None, cfg: FactorScreenConfig
) -> bool:
    """Filtros de riesgo (no de "calidad" ni de precio): utilidades y caja positivas, tendencia, liquidez y tamano.

    En bancos y aseguradoras (``base["financial"]``) la utilidad operativa y el FCF no miden lo mismo: se exige utilidad
    neta positiva en su lugar.
    """
    if base.get("financial"):
        if (cfg.require_positive_operating_income or cfg.require_positive_fcf) and not (
            (base.get("net_income") or 0.0) > 0.0
        ):
            return False
    else:
        if cfg.require_positive_operating_income and not ((base.get("operating_income") or 0.0) > 0.0):
            return False
        if cfg.require_positive_fcf and not ((base.get("fcf") or 0.0) > 0.0):
            return False
    if cfg.require_above_sma200 and (sma200 is None or view.close < sma200):
        return False
    if adv is None or adv < cfg.min_adv_usd or view.close < cfg.min_price:
        return False
    mcap = base.get("market_cap")
    return mcap is not None and mcap >= cfg.min_market_cap


def build_panel(
    members: Sequence[Member],
    prices: Mapping[str, Prices],
    ciks: Mapping[str, int],
    data: XbrlData,
    days: Sequence[dt.date],
    cfg: FactorScreenConfig,
    progress: Progress,
    include: Sequence[set[str]] | None = None,
) -> list[MonthPanel]:
    """Panel mensual; con ``include[k]`` solo calcula los tickers de ese conjunto en el mes ``k``."""
    panel: list[MonthPanel] = []
    ey_hist: dict[str, list[float]] = {}
    financial = {m.ticker: is_balance_sheet_financial(m.industry) for m in members}
    for k, day in enumerate(days):
        month = MonthPanel(day=day)
        for member in members:
            if include is not None and member.ticker not in include[k]:
                continue
            series = prices.get(member.ticker)
            cik = ciks.get(member.ticker)
            if series is None:
                continue
            i = series.index_on(day)
            if i is None:
                continue
            month.close[member.ticker] = float(series.total[i])  # retorno total: los dividendos cuentan
            view = series.view(i)
            if view is None or cik is None:
                continue
            history = ey_hist.setdefault(member.ticker, [])
            factors, base = snapshot(data, cik, day, view, history[-60:], financial=financial[member.ticker])
            if base.get("ey") is not None:
                history.append(float(base["ey"]))  # type: ignore[arg-type]
            month.factors[member.ticker] = factors
            month.base[member.ticker] = base
            adv = series.adv_usd(i)
            month.adv[member.ticker] = adv or 0.0
            month.passes[member.ticker] = risk_gates(base, view, series.sma200(i), adv, cfg)
        panel.append(month)
        if (k + 1) % 24 == 0:
            progress(f"  panel {day}: {len(month.factors)} con factores, {sum(month.passes.values())} pasan los filtros")
    return panel


def _forward(panel: Sequence[MonthPanel], k: int, h: int) -> dict[str, float]:
    if k + h >= len(panel):
        return {}
    now, later = panel[k].close, panel[k + h].close
    return {t: later[t] / now[t] - 1.0 for t in now if t in later and now[t] > 0.0}


def _percentiles(
    month: MonthPanel, factor: str, sectors: Mapping[str, str], industries: Mapping[str, str]
) -> dict[str, float]:
    values = {t: f.get(factor) for t, f in month.factors.items()}
    return neutral_percentiles(values, industries, min_group=8, fallback=sectors)


@dataclass(frozen=True, slots=True)
class FactorResult:
    factor: str
    horizon: int
    months: int
    mean_ic: float
    ic_ci: tuple[float, float]
    ic_positive: float
    spread: float
    """Retorno medio del quintil alto menos el bajo, por periodo de ``horizon`` meses."""
    coverage: float
    ic_halves: tuple[float, float] = (math.nan, math.nan)
    """IC medio de la primera y la segunda mitad de los meses (estabilidad)."""


WALK_HORIZON = 6
WALK_MIN_MONTHS = 36
WALK_MIN_T = 2.0


def lab(
    panel: Sequence[MonthPanel], sectors: Mapping[str, str], industries: Mapping[str, str], factors: Sequence[str]
) -> tuple[list[FactorResult], dict[str, list[float | None]]]:
    """IC por factor y horizonte, y la serie mensual del IC a ``WALK_HORIZON`` meses (para el walk-forward)."""
    results: list[FactorResult] = []
    series: dict[str, list[float | None]] = {}
    forwards = {h: [_forward(panel, k, h) for k in range(len(panel))] for h in HORIZONS}
    for factor in factors:
        pcts = [_percentiles(month, factor, sectors, industries) for month in panel]
        for h in HORIZONS:
            ics: list[float] = []
            spreads: list[float] = []
            coverage: list[float] = []
            by_month: list[float | None] = [None] * len(panel)
            for k, month in enumerate(panel):
                fwd = forwards[h][k]
                common = [t for t in pcts[k] if t in fwd]
                if len(common) < 50:
                    continue
                ic = spearman([pcts[k][t] for t in common], [fwd[t] for t in common])
                if ic is None:
                    continue
                by_month[k] = ic
                ics.append(ic)
                top = [fwd[t] for t in common if pcts[k][t] >= 0.8]
                bottom = [fwd[t] for t in common if pcts[k][t] <= 0.2]
                if top and bottom:
                    spreads.append(sum(top) / len(top) - sum(bottom) / len(bottom))
                coverage.append(len(common) / max(1, len(month.factors)))
            if h == WALK_HORIZON:
                series[factor] = by_month
            if len(ics) < 24:
                continue
            half = len(ics) // 2
            results.append(
                FactorResult(
                    factor=factor,
                    horizon=h,
                    months=len(ics),
                    mean_ic=sum(ics) / len(ics),
                    ic_ci=bootstrap_ci(ics, block=max(3, h)),
                    ic_positive=sum(1 for v in ics if v > 0) / len(ics),
                    spread=sum(spreads) / len(spreads) if spreads else math.nan,
                    coverage=sum(coverage) / len(coverage),
                    ic_halves=(sum(ics[:half]) / half, sum(ics[half:]) / (len(ics) - half)),
                )
            )
    return results, series


def walk_forward_weights(series: Mapping[str, Sequence[float | None]], k: int) -> dict[str, float]:
    """Pesos del mes ``k`` aprendidos solo con el pasado: IC a ``WALK_HORIZON`` meses ya observable (mes + horizonte
    <= k), al menos ``WALK_MIN_MONTHS`` meses y t >= ``WALK_MIN_T`` con errores corregidos por solapamiento. Solo
    factores con IC positivo (no se invierte ninguno: comprar lo peor de un factor no es "buen precio")."""
    weights: dict[str, float] = {}
    for factor, values in series.items():
        past = [v for v in values[: max(0, k - WALK_HORIZON + 1)] if v is not None]
        if len(past) < WALK_MIN_MONTHS:
            continue
        mean = sum(past) / len(past)
        std = float(np.std(past, ddof=1))
        if mean <= 0.0 or std <= 0.0:
            continue
        t = mean / (std / math.sqrt(len(past) / WALK_HORIZON))
        if t >= WALK_MIN_T:
            weights[factor] = round(mean, 4)
    return weights


def screen_month(
    month: MonthPanel,
    weights: Mapping[str, float],
    sectors: Mapping[str, str],
    industries: Mapping[str, str],
    cfg: FactorScreenConfig,
) -> list[str]:
    """Top N del mes: filtros de riesgo, score compuesto y tope por sector."""
    pcts = {f: _percentiles(month, f, sectors, industries) for f in weights}
    scores, _ = composite(pcts, weights, min_weight_share=cfg.min_weight_share)
    ranked = sorted((t for t in scores if month.passes.get(t)), key=lambda t: -scores[t])
    picks: list[str] = []
    per_sector: dict[str, int] = {}
    for ticker in ranked:
        sector = sectors.get(ticker, "?")
        if per_sector.get(sector, 0) >= cfg.max_per_sector:
            continue
        picks.append(ticker)
        per_sector[sector] = per_sector.get(sector, 0) + 1
        if len(picks) >= cfg.top:
            break
    return picks


def overlapping_returns(panel: Sequence[MonthPanel], cohorts: Sequence[Sequence[str]], hold: int) -> list[float]:
    """Retorno mensual de mantener cada cohorte ``hold`` meses (promedio de las cohortes vivas)."""
    out: list[float] = []
    for k in range(len(panel) - 1):
        nxt = _forward(panel, k, 1)
        legs: list[float] = []
        for j in range(max(0, k - hold + 1), k + 1):
            values = [nxt[t] for t in cohorts[j] if t in nxt]
            if values:
                legs.append(sum(values) / len(values))
        out.append(sum(legs) / len(legs) if legs else math.nan)
    return out


def _restrict(panel: Sequence[MonthPanel], allowed: Sequence[set[str]]) -> list[MonthPanel]:
    """El mismo panel con solo los tickers permitidos cada mes (los precios quedan para medir retornos)."""
    return [
        MonthPanel(
            day=m.day,
            factors={t: v for t, v in m.factors.items() if t in allowed[k]},
            base=m.base,
            close=m.close,
            passes={t: v for t, v in m.passes.items() if t in allowed[k]},
            adv=m.adv,
        )
        for k, m in enumerate(panel)
    ]


@dataclass(slots=True)
class History:
    """Membresia historica: miembros activos por mes y cobertura de datos."""

    active: list[dict[str, str]]
    recovered: list[Member]
    lost: list[str]
    known_until: dict[str, str]


def historical_membership(
    members: Sequence[Member], days: Sequence[dt.date], cache_root: Path, sec: SecEdgarProvider, progress: Progress
) -> History | None:
    """Miembros de cada mes y las empresas que salieron y siguen cotizando (mismo nombre en la SEC, sector por SIC)."""
    changes, known = index_changes(cache_root)
    if not changes:
        return None
    current: dict[str, dict[str, dt.date | None]] = {}
    for m in members:
        current.setdefault(m.index, {})[m.ticker] = dt.date.fromisoformat(m.added) if m.added else None
    active = [members_on(day, current, changes) for day in days]
    today_set = {m.ticker for m in members}
    removed = sorted({t for month in active for t in month} - today_set)
    names: dict[str, str] = {}
    for change in sorted(changes, key=lambda c: c.day):
        if change.removed:
            names[change.removed] = change.removed_name
    ciks, titles = sec.ticker_ciks(), sec.ticker_titles()
    recovered: list[Member] = []
    lost: list[str] = []
    progress(f"factores: {len(removed)} empresas salieron de los indices desde {days[0]}; verificando cuales siguen cotizando...")
    for ticker in removed:
        cik = ciks.get(ticker) or ciks.get(ticker.replace("-", "."))
        profile = sec.profile(cik) if cik is not None else None
        sec_names = [titles.get(ticker, ""), *(([profile["name"], *profile["former"]]) if profile else [])]
        if profile is None or not same_company(names.get(ticker, ""), [n for n in sec_names if n]):
            lost.append(ticker)  # adquirida, quebrada o ticker reutilizado por otra empresa: sin precios fiables
            continue
        index = next((month[ticker] for month in reversed(active) if ticker in month), "sp400")
        recovered.append(
            Member(ticker, sector_from_sic(int(profile["sic"])), str(profile["sic_description"]).title(), index)
        )
    return History(active=active, recovered=recovered, lost=lost, known_until=known)


def run(
    cfg: FactorScreenConfig,
    cache_root: Path,
    sec: SecEdgarProvider,
    *,
    today: dt.date,
    start: dt.date,
    progress: Progress = print,
) -> str:
    from swing.services import xbrl_data
    from swing.services.market_data import collect_series

    members = broad_members(cache_root, offline=True) or broad_members(cache_root)
    if not members:
        return "# Laboratorio de factores\n\nSin universo amplio en cache/universe/amplio.json.\n"
    bars = BarsCache(cache_root / "bars")
    spy_bars = load_prices(bars, "SPY")
    if spy_bars is None:
        return "# Laboratorio de factores\n\nSin velas de SPY.\n"
    days = month_ends(spy_bars.dates, start, today)
    history = historical_membership(members, days, cache_root, sec, progress)
    universe_members = list(members) + (history.recovered if history else [])
    if history and history.recovered:
        provider = bars_provider(cache_root / "bars")
        got, _ = collect_series(
            provider, [m.ticker for m in history.recovered], dt.date(2008, 1, 1), today - dt.timedelta(days=1)
        )
        progress(f"factores: {len(history.recovered)} recuperadas (siguen cotizando), {len(got)} con velas")
    dividends = DividendsCache(cache_root / "dividends")
    tickers = [m.ticker for m in universe_members] + ["SPY", "MDY"]
    progress(f"factores: dividendos de {len(tickers)} tickers (cache de 7 dias)...")
    parallel_map(dividends.get, tickers)
    prices = {m.ticker: p for m in universe_members if (p := load_prices(bars, m.ticker, dividends)) is not None}
    spy, mdy = load_prices(bars, "SPY", dividends), load_prices(bars, "MDY", dividends)
    all_ciks = sec.ticker_ciks()
    ciks = {
        m.ticker: c
        for m in universe_members
        if (c := all_ciks.get(m.ticker) or all_ciks.get(m.ticker.replace("-", ".")))
    }
    progress(f"factores: {len(prices)} de {len(universe_members)} tickers con velas, {len(ciks)} con CIK; cargando XBRL...")
    data, missing = xbrl_data.load(sec, start.year - 3, today, progress)
    sectors = {m.ticker: m.sector for m in universe_members}
    industries = {m.ticker: m.industry for m in universe_members}
    today_set = {m.ticker for m in members}
    active = [set(month) for month in history.active] if history else [today_set] * len(days)
    full = build_panel(universe_members, prices, ciks, data, days, cfg, progress, [a | today_set for a in active])
    panel = _restrict(full, active)  # point-in-time: solo los miembros de cada mes
    panel_today = _restrict(full, [today_set] * len(days))  # el universo de hoy (con sesgo), para comparar
    progress("factores: laboratorio...")
    results, series = lab(panel, sectors, industries, list(FACTORS))

    def bench(series: Prices | None) -> list[float]:
        if series is None:
            return [math.nan] * (len(days) - 1)
        out = []
        for a, b in itertools.pairwise(days):
            i, j = series.index_on(a), series.index_on(b)
            out.append(float(series.total[j] / series.total[i] - 1.0) if i is not None and j is not None else math.nan)
        return out

    spy_ret, mdy_ret = bench(spy), bench(mdy)
    weights = dict(cfg.weights)
    cohorts = [screen_month(month, weights, sectors, industries, cfg) for month in panel]
    cohorts_today = [screen_month(month, weights, sectors, industries, cfg) for month in panel_today]
    sp500_by_month = (
        [{t for t, idx in month.items() if idx == "sp500"} for month in history.active]
        if history
        else [{m.ticker for m in members if m.index == "sp500"}] * len(days)
    )
    cohorts_sp500 = [
        screen_month(month, weights, sectors, industries, cfg) for month in _restrict(panel, sp500_by_month)
    ]
    walk_cohorts: list[list[str]] = []
    walk_used: dict[str, int] = {}
    for k, month in enumerate(panel):
        learned = walk_forward_weights(series, k)
        for factor in learned:
            walk_used[factor] = walk_used.get(factor, 0) + 1
        walk_cohorts.append(screen_month(month, learned, sectors, industries, cfg) if learned else [])
    gates_all = [[t for t, ok in month.passes.items() if ok] for month in panel]
    universe = [list(month.factors) for month in panel]
    universe_today = [list(month.factors) for month in panel_today]
    hold = cfg.hold_months
    groups: dict[str, tuple[list[float], list[int]]] = {
        f"Screen por factores (top {cfg.top}, {hold} meses)": (
            overlapping_returns(panel, cohorts, hold),
            [len(c) for c in cohorts],
        ),
        "Walk-forward (pesos aprendidos solo con el pasado)": (
            overlapping_returns(panel, walk_cohorts, hold),
            [len(c) for c in walk_cohorts if c],
        ),
        f"Igual, solo S&P 500 (top {cfg.top})": (
            overlapping_returns(panel, cohorts_sp500, hold),
            [len(c) for c in cohorts_sp500],
        ),
        "Screen, mantener 1 mes": (overlapping_returns(panel, cohorts, 1), [len(c) for c in cohorts]),
        "Pasan los filtros de riesgo (todos)": (overlapping_returns(panel, gates_all, 1), [len(c) for c in gates_all]),
        "Universo amplio de cada mes (todos)": (overlapping_returns(panel, universe, 1), [len(c) for c in universe]),
        "Comparacion: screen con el universo de HOY (sesgo)": (
            overlapping_returns(panel_today, cohorts_today, hold),
            [len(c) for c in cohorts_today],
        ),
        "Comparacion: universo de HOY (todos, sesgo)": (
            overlapping_returns(panel_today, universe_today, 1),
            [len(c) for c in universe_today],
        ),
        "MDY (medianas)": (mdy_ret, [1]),
        "SPY": (spy_ret, [1]),
    }
    stats = []
    for name, (rets, counts) in groups.items():
        item = group_stats(name, rets, spy_ret, counts)
        if item is not None:
            stats.append(item)
    first_walk = next((panel[k].day for k, c in enumerate(walk_cohorts) if c), None)
    walk_note = (
        f"El walk-forward empieza en {first_walk} (necesita {WALK_MIN_MONTHS} meses de IC a {WALK_HORIZON} meses ya "
        f"observables, t >= {WALK_MIN_T:g}); cubre menos meses que las demas filas. Factores que eligio (meses): "
        + (", ".join(f"{LABELS.get(f, f)} {n}" for f, n in sorted(walk_used.items(), key=lambda kv: -kv[1])) or "ninguno")
        + f"; en el ultimo mes: {', '.join(walk_forward_weights(series, len(panel) - 1)) or 'ninguno'}."
        if first_walk
        else "El walk-forward no encontro factores con evidencia suficiente en ningun mes."
    )
    with_div = sum(1 for p in prices.values() if p.total[-1] != p.close[-1])
    coverage = [len(m.factors) / len(a) for m, a in zip(panel, active, strict=True) if a]
    membership_note = (
        "**Universo point-in-time:** cada mes cuentan solo los miembros del S&P 500 y del S&P 400 de esa fecha (tablas de "
        f"altas y bajas de Wikipedia; la del S&P 500 completa hasta {history.known_until.get('sp500', '?')}, despues por "
        f"fecha de ingreso). De las {len(history.recovered) + len(history.lost)} empresas que salieron, "
        f"{len(history.recovered)} siguen cotizando con el mismo nombre (se incluyen, sector por codigo SIC) y "
        f"{len(history.lost)} fueron adquiridas, quebraron o su ticker es hoy de otra empresa: sin precios gratuitos, "
        f"quedan fuera (sesgo residual). Cobertura media de los miembros de cada mes con factores: "
        f"{sum(coverage) / len(coverage) * 100:.0f} %."
        if history and coverage
        else "**Sin membresia historica** (no se pudo leer la tabla de cambios): universo de hoy, con sesgo de supervivencia."
    )
    dividend_note = (
        f"**Retornos totales:** dividendos reinvertidos el dia ex ({with_div} de {len(prices)} tickers con dividendos, "
        "tambien el SPY y el MDY)."
    )
    return render(
        results,
        stats,
        cfg,
        days,
        len(prices),
        missing,
        cohorts[-1],
        panel[-1].day,
        walk_note,
        notes=[membership_note, dividend_note],
    )


def suggested_weights(results: Sequence[FactorResult]) -> dict[str, float]:
    """Factores cuyo IC a 6 o 12 meses tiene el IC 95 % sobre 0: peso = IC medio (los demas, 0)."""
    out: dict[str, float] = {}
    for r in results:
        if r.horizon in (6, 12) and r.ic_ci[0] > 0.0:
            out[r.factor] = max(out.get(r.factor, 0.0), round(r.mean_ic, 3))
    return out


def render(
    results: Sequence[FactorResult],
    stats: Sequence[object],
    cfg: FactorScreenConfig,
    days: Sequence[dt.date],
    tickers: int,
    missing: int,
    last_picks: Sequence[str],
    last_day: dt.date,
    walk_note: str = "",
    notes: Sequence[str] = (),
) -> str:
    def pct(x: float) -> str:
        return "-" if math.isnan(x) else f"{x * 100:+.1f} %"

    lines = [
        "# Laboratorio de factores y backtest del screen por factores",
        "",
        f"Universo amplio (S&P 500 + S&P 400): {tickers} tickers con velas; meses {days[0]} a {days[-1]}. "
        "Factores con lo publicado a cada fecha (SEC XBRL), en percentil dentro de su sub-industria GICS (o su sector "
        "con menos de 8 pares).",
        "",
        *[line for note in notes for line in (note, "")],
        "## 1. Que factores predicen (IC = correlacion de rangos con el retorno siguiente)",
        "",
        "| Factor | Bloque | Horizonte | Meses | IC medio | IC 95 % | 1a / 2a mitad | Meses con IC > 0 | Quintil alto - bajo | Cobertura |",
        "|---|---|---:|---:|---:|---|---|---:|---:|---:|",
    ]
    for r in results:
        mark = " **" if r.ic_ci[0] > 0 else (" (-)" if r.ic_ci[1] < 0 else "")
        lines.append(
            f"| {LABELS.get(r.factor, r.factor)} | {FACTORS.get(r.factor)} | {r.horizon} m | {r.months} | "
            f"{r.mean_ic:+.3f}{mark} | [{r.ic_ci[0]:+.3f}; {r.ic_ci[1]:+.3f}] | "
            f"{r.ic_halves[0]:+.3f} / {r.ic_halves[1]:+.3f} | {r.ic_positive * 100:.0f} % | "
            f"{pct(r.spread)} | {r.coverage * 100:.0f} % |"
        )
    suggestion = suggested_weights(results)
    lines += [
        "",
        "`**` = IC 95 % sobre 0 (predice en esa direccion); `(-)` = bajo 0 (predice al reves). Un IC de 0,02-0,05 es "
        "tipico de un factor util; la diferencia entre quintiles es por periodo (no anualizada).",
        "",
        "**Pesos que sugiere la evidencia** (IC a 6 o 12 meses con IC 95 % > 0): "
        + (", ".join(f"`{k}: {v}`" for k, v in sorted(suggestion.items(), key=lambda kv: -kv[1])) or "ninguno")
        + ".",
        "",
        "## 2. Backtest del screen con los pesos vigentes",
        "",
        "Pesos (`config/strategy.yaml`, `factores.weights`): "
        + ", ".join(f"{k} {v:g}" for k, v in cfg.weights.items())
        + f". Filtros de riesgo: utilidad operativa y FCF > 0, sobre la SMA200 = {cfg.require_above_sma200}, "
        f"liquidez >= {cfg.min_adv_usd / 1e6:.0f} MUSD/dia, capitalizacion >= {cfg.min_market_cap / 1e9:.1f} MMUSD; "
        f"maximo {cfg.max_per_sector} por sector.",
        "",
        "| Grupo | Meses | Nombres | CAGR | Volatilidad | Sharpe | Caida maxima | Exceso mensual vs SPY | IC 95 % | Meses que le gana al SPY |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---|---:|",
    ]
    for s in stats:
        lines.append(
            f"| {s.name} | {s.months} | {s.avg_names:.1f} | {pct(s.cagr)} | {s.vol * 100:.1f} % | {s.sharpe:.2f} | "  # type: ignore[attr-defined]
            f"{s.max_dd * 100:.1f} % | {pct(s.mean_excess)} | [{pct(s.excess_ci[0])}; {pct(s.excess_ci[1])}] | "  # type: ignore[attr-defined]
            f"{s.beat_share * 100:.0f} % |"  # type: ignore[attr-defined]
        )
    lines += [
        "",
        walk_note,
        "",
        f"Seleccion del ultimo mes ({last_day}): {', '.join(last_picks) or '-'}.",
        "",
        "**Limites:** las empresas adquiridas o quebradas siguen fuera (sin precios gratuitos); la SEC entrega el ultimo valor "
        "presentado (reexpresiones); disponibilidad aproximada (45 dias tras el trimestre, 90 tras el ano); bancos y "
        "aseguradoras se miden sin los factores de flujo de caja y margen (FCF, devengos, EBIT, ROIC, F-Score), que en "
        "ellos no miden lo mismo; sin costos ni impuestos."
        + (f" {missing} tablas XBRL sin respuesta." if missing else ""),
        "",
        "Resultado: **evidencia, no prueba**. Un factor cuenta si su IC 95 % no cruza 0 y se repite en varios horizontes.",
    ]
    return "\n".join(lines) + "\n"
