"""Backtest *point-in-time* de la seleccion del screen con estados financieros de la SEC (XBRL).

Pieza pura: arma ``Fundamentals`` historicos a una fecha (solo con ejercicios cerrados hace >= ``lag_days``), detecta
splits en las acciones de portada para tener la capitalizacion en la misma base que el precio ajustado, y resume
retornos mensuales por grupo (metricas, intervalo bootstrap). La orquestacion (descargas, velas, ranking) esta en
``services.seleccion_backtest``.

Limites que el informe declara: universo = S&P 500 de **hoy** (sesgo de supervivencia); valores XBRL del ultimo
documento presentado (una reexpresion posterior se filtra hacia atras); sin consenso de analistas (proyecciones
neutras; P/E a futuro = P/E historico); sin blackout de earnings ni correlacion con una cartera.
"""

from __future__ import annotations

import datetime as dt
import itertools
import math
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from swing.core.frame import IndicatorFrame
from swing.core.fundamentals import Fundamentals
from swing.core.piotroski import AnnualInputs, f_score

#: Concepto logico -> conceptos us-gaap en orden de preferencia, unidad y si es de periodo (anual) o instantaneo.
DURATION_CONCEPTS: Mapping[str, tuple[tuple[str, ...], str]] = {
    "revenue": (
        (
            "Revenues",
            "RevenueFromContractWithCustomerExcludingAssessedTax",
            "SalesRevenueNet",
            "RevenueFromContractWithCustomerIncludingAssessedTax",
        ),
        "USD",
    ),
    "net_income": (("NetIncomeLoss",), "USD"),
    "operating_income": (("OperatingIncomeLoss",), "USD"),
    "cfo": (
        ("NetCashProvidedByUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"),
        "USD",
    ),
    "capex": (("PaymentsToAcquirePropertyPlantAndEquipment",), "USD"),
    "gross_profit": (("GrossProfit",), "USD"),
}
INSTANT_CONCEPTS: Mapping[str, tuple[tuple[str, ...], str]] = {
    "assets": (("Assets",), "USD"),
    "current_assets": (("AssetsCurrent",), "USD"),
    "current_liabilities": (("LiabilitiesCurrent",), "USD"),
    "long_term_debt": (("LongTermDebtNoncurrent", "LongTermDebt"), "USD"),
    "equity": (("StockholdersEquity",), "USD"),
    "cash": (("CashAndCashEquivalentsAtCarryingValue", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"), "USD"),
}
#: Acciones en circulacion de la portada de cada 10-K/10-Q (taxonomia ``dei``): nunca se reexpresan.
SHARES_CONCEPT = ("dei", "EntityCommonStockSharesOutstanding", "shares")

#: Razones de split habituales (directos e inversos) para reconocer un salto en las acciones de portada.
_SPLIT_RATIOS = (1.5, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 10.0, 15.0, 20.0, 25.0, 30.0, 40.0, 50.0)


@dataclass(frozen=True, slots=True)
class Fact:
    end: dt.date
    value: float


#: ``annual[cik][concepto][ano] = Fact`` y ``shares[cik] = [(fecha de portada, acciones)]`` ordenado.
Annual = Mapping[int, Mapping[str, Mapping[int, Fact]]]


def detect_splits(points: Sequence[tuple[dt.date, float]], tolerance: float = 0.06) -> list[tuple[dt.date, float]]:
    """``(fecha, razon)`` de cada salto entre portadas consecutivas que calza con un split (o un inverso)."""
    out: list[tuple[dt.date, float]] = []
    for (_, before), (day, after) in itertools.pairwise(points):
        if before <= 0.0 or after <= 0.0:
            continue
        ratio = after / before
        for candidate in _SPLIT_RATIOS:
            for value in (candidate, 1.0 / candidate):
                if abs(ratio / value - 1.0) <= tolerance:
                    out.append((day, value))
                    break
            else:
                continue
            break
    return out


def shares_today_basis(points: Sequence[tuple[dt.date, float]], on: dt.date) -> float | None:
    """Acciones en circulacion conocidas a ``on``, expresadas en la base de hoy (multiplicadas por los splits posteriores)."""
    known = [(d, v) for d, v in points if d <= on]
    if not known:
        return None
    day, value = known[-1]
    factor = 1.0
    for split_day, ratio in detect_splits(points):
        if split_day > day:
            factor *= ratio
    return value * factor


def _fact(annual: Annual, cik: int, concept: str, year: int) -> Fact | None:
    return annual.get(cik, {}).get(concept, {}).get(year)


def latest_year(annual: Annual, cik: int, on: dt.date, lag_days: int) -> int | None:
    """Ultimo ejercicio con utilidad neta cuyo cierre + ``lag_days`` ya paso a ``on`` (lo que se sabia ese dia)."""
    years = annual.get(cik, {}).get("net_income", {})
    usable = [y for y, f in years.items() if f.end + dt.timedelta(days=lag_days) <= on]
    return max(usable) if usable else None


def _value(annual: Annual, cik: int, concept: str, year: int) -> float | None:
    fact = _fact(annual, cik, concept, year)
    return None if fact is None else fact.value


def _ratio(numerator: float | None, denominator: float | None) -> float | None:
    if numerator is None or denominator is None or denominator == 0.0:
        return None
    return numerator / denominator


def _growth(current: float | None, previous: float | None) -> float | None:
    if current is None or previous is None or previous <= 0.0:
        return None
    return current / previous - 1.0


def historical_fundamentals(
    ticker: str,
    cik: int,
    on: dt.date,
    price: float,
    annual: Annual,
    shares: Sequence[tuple[dt.date, float]],
    *,
    lag_days: int = 90,
    sector: str | None = None,
) -> Fundamentals | None:
    """``Fundamentals`` con lo publicado a ``on``; ``None`` sin dos ejercicios consecutivos con utilidad neta."""
    year = latest_year(annual, cik, on, lag_days)
    if year is None or _fact(annual, cik, "net_income", year - 1) is None:
        return None
    current_year: int = year

    def v(concept: str, y: int = current_year) -> float | None:
        return _value(annual, cik, concept, y)

    revenue, net_income = v("revenue"), v("net_income")
    cfo, capex = v("cfo"), v("capex")
    equity = v("equity")
    fcf = None if cfo is None else cfo - (capex or 0.0)
    count = shares_today_basis(shares, on)
    market_cap = price * count if count is not None and price > 0.0 else None
    pe = None
    if market_cap is not None and net_income is not None and net_income != 0.0:
        pe = market_cap / net_income
    score = f_score(_inputs(annual, cik, year, shares), _inputs(annual, cik, year - 1, shares))
    positive_equity = equity is not None and equity > 0.0
    end = _fact(annual, cik, "net_income", year)
    return Fundamentals(
        ticker=ticker,
        as_of=on,
        source="sec-xbrl",
        sector=sector,
        market_cap=market_cap,
        trailing_pe=pe,
        forward_pe=pe,
        return_on_equity=_ratio(net_income, equity) if positive_equity else None,
        profit_margin=_ratio(net_income, revenue),
        operating_margin=_ratio(v("operating_income"), revenue),
        revenue_growth=_growth(revenue, v("revenue", year - 1)),
        earnings_growth=_growth(net_income, v("net_income", year - 1)),
        debt_to_equity=_ratio(v("long_term_debt") or 0.0, equity) if positive_equity else None,
        current_ratio=_ratio(v("current_assets"), v("current_liabilities")),
        fcf_ttm=fcf,
        fcf_last_q=fcf,
        f_score=score.score,
        f_score_computed=score.computed,
        last_report_date=end.end if end is not None else None,
    )


def _inputs(annual: Annual, cik: int, year: int, shares: Sequence[tuple[dt.date, float]]) -> AnnualInputs:
    end = _fact(annual, cik, "net_income", year)
    return AnnualInputs(
        net_income=_value(annual, cik, "net_income", year),
        total_assets=_value(annual, cik, "assets", year),
        operating_cash_flow=_value(annual, cik, "cfo", year),
        long_term_debt=_value(annual, cik, "long_term_debt", year),
        current_assets=_value(annual, cik, "current_assets", year),
        current_liabilities=_value(annual, cik, "current_liabilities", year),
        shares=shares_today_basis(shares, end.end + dt.timedelta(days=60)) if end is not None else None,
        gross_profit=_value(annual, cik, "gross_profit", year),
        revenue=_value(annual, cik, "revenue", year),
    )


def truncate(frame: IndicatorFrame, last: int) -> IndicatorFrame:
    """El frame visto al cierre de la vela ``last`` (los indicadores son causales: cortar = recalcular)."""
    stop = last + 1
    return replace(
        frame,
        close=frame.close.iloc[:stop],
        high=frame.high.iloc[:stop],
        low=frame.low.iloc[:stop],
        volume=frame.volume.iloc[:stop],
        sma200=frame.sma200.iloc[:stop],
        sma50=frame.sma50.iloc[:stop],
        sma20=frame.sma20.iloc[:stop],
        atr=frame.atr.iloc[:stop],
        rsi=frame.rsi.iloc[:stop],
        swing_low10=frame.swing_low10.iloc[:stop],
        high20=frame.high20.iloc[:stop],
        low52=frame.low52.iloc[:stop],
        high52=frame.high52.iloc[:stop],
        adv_usd=frame.adv_usd.iloc[:stop],
        avg_vol20=frame.avg_vol20.iloc[:stop],
    )


# --------------------------------------------------------------------------- metricas


@dataclass(frozen=True, slots=True)
class GroupStats:
    name: str
    months: int
    avg_names: float
    cagr: float
    vol: float
    sharpe: float
    max_dd: float
    mean_excess: float
    excess_ci: tuple[float, float]
    beat_share: float


def _max_drawdown(returns: Sequence[float]) -> float:
    peak, value, worst = 1.0, 1.0, 0.0
    for r in returns:
        value *= 1.0 + r
        peak = max(peak, value)
        worst = min(worst, value / peak - 1.0)
    return worst


def bootstrap_ci(values: Sequence[float], *, samples: int = 2000, seed: int = 7, block: int = 3) -> tuple[float, float]:
    """IC del 95 % de la media por bootstrap de bloques (meses contiguos, por la autocorrelacion)."""
    n = len(values)
    if n < 2:
        return (float("nan"), float("nan"))
    rng = random.Random(seed)
    means: list[float] = []
    for _ in range(samples):
        picked: list[float] = []
        while len(picked) < n:
            start = rng.randrange(n)
            picked.extend(values[(start + k) % n] for k in range(block))
        means.append(sum(picked[:n]) / n)
    means.sort()
    return (means[int(0.025 * samples)], means[int(0.975 * samples) - 1])


def group_stats(
    name: str, returns: Sequence[float], benchmark: Sequence[float], names: Sequence[int]
) -> GroupStats | None:
    """Metricas mensuales de un grupo frente al benchmark (mismas fechas)."""
    pairs = [(r, b) for r, b in zip(returns, benchmark, strict=True) if not math.isnan(r) and not math.isnan(b)]
    if len(pairs) < 3:
        return None
    rets = [r for r, _ in pairs]
    excess = [r - b for r, b in pairs]
    months = len(rets)
    growth = 1.0
    for r in rets:
        growth *= 1.0 + r
    cagr = growth ** (12.0 / months) - 1.0 if growth > 0.0 else -1.0
    mean = sum(rets) / months
    var = sum((r - mean) ** 2 for r in rets) / (months - 1)
    vol = math.sqrt(var) * math.sqrt(12.0)
    return GroupStats(
        name=name,
        months=months,
        avg_names=sum(names) / len(names) if names else 0.0,
        cagr=cagr,
        vol=vol,
        sharpe=(mean * 12.0) / vol if vol > 0.0 else float("nan"),
        max_dd=_max_drawdown(rets),
        mean_excess=sum(excess) / months,
        excess_ci=bootstrap_ci(excess),
        beat_share=sum(1 for e in excess if e > 0.0) / months,
    )


def render(
    stats: Sequence[GroupStats],
    *,
    start: dt.date,
    end: dt.date,
    top: int,
    universe: int,
    with_fundamentals: float,
    notes: Sequence[str] = (),
    universe_note: str = "",
) -> str:
    def pct(x: float) -> str:
        return "-" if math.isnan(x) else f"{x * 100:+.1f} %"

    lines = [
        "# Backtest de la seleccion (screen) con estados financieros de la SEC",
        "",
        f"Periodo {start} a {end}; rebalanceo mensual (ultimo cierre de cada mes, se mantiene un mes); top {top} por score; "
        f"universo {universe} tickers ({'miembros de cada mes' if universe_note else 'S&P 500 actual'}); en promedio {with_fundamentals:.0f} con fundamentales XBRL por mes.",
        "",
        "| Grupo | Meses | Nombres medios | CAGR | Volatilidad | Sharpe | Caida maxima | Exceso mensual vs SPY | IC 95 % | Meses que le gana al SPY |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---|---:|",
    ]
    for s in stats:
        lines.append(
            f"| {s.name} | {s.months} | {s.avg_names:.1f} | {pct(s.cagr)} | {s.vol * 100:.1f} % | "
            f"{s.sharpe:.2f} | {s.max_dd * 100:.1f} % | {pct(s.mean_excess)} | "
            f"[{pct(s.excess_ci[0])}; {pct(s.excess_ci[1])}] | {s.beat_share * 100:.0f} % |"
        )
    lines += [
        "",
        "**Como leerlo.** *Top* = lo que el screen habria propuesto ese mes (mismas puertas, score y topes por tema). "
        "*Pasan las puertas* = todos los que cumplen tecnico + calidad, sin ordenar: si el top no le gana a ese grupo, el "
        "**orden** del score no agrega nada sobre las puertas. *Universo* = todos por igual (referencia del sesgo de "
        "supervivencia: si el universo le gana mucho al SPY, buena parte del exceso del top es ese sesgo). Un IC 95 % que "
        "cruza 0 significa que no se distingue de la suerte.",
        "",
        "**Limites (no corregidos):**",
        "",
        f"- {universe_note}"
        if universe_note
        else "- Sesgo de supervivencia: solo las empresas del S&P 500 de hoy; las que quebraron o salieron del indice no estan.",
        "- Reexpresiones: la SEC entrega el valor del ultimo documento presentado; una correccion posterior se ve antes de tiempo.",
        "- Disponibilidad aproximada: un ejercicio se usa 90 dias despues de su cierre (el plazo legal del 10-K va de 60 a 90).",
        "- Sin consenso de analistas historico: el bloque de proyecciones es neutro y el P/E a futuro es el historico.",
        "- Sin blackout de earnings, sin correlacion con una cartera y sin costos de transaccion.",
        "- Capitalizacion = precio ajustado x acciones de portada en base de hoy (splits detectados por saltos de 1,5x a 50x);",
        "  una emision grande que calce con esas razones se tomaria como split.",
        *[f"- {note}" for note in notes],
        "",
        "Resultado: **evidencia, no prueba**. La seleccion sigue **sin validar** mientras el IC del exceso del top contra "
        "'pasan las puertas' y contra el SPY cruce 0.",
    ]
    return "\n".join(lines) + "\n"
