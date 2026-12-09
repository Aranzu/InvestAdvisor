"""Motor de factores *point-in-time*: el mismo codigo para el laboratorio, el backtest y el screen en vivo.

Con los estados financieros de la SEC (XBRL) y las velas ajustadas, ``snapshot`` calcula a una fecha, usando solo lo
publicado hasta ese dia, los factores de cuatro bloques:

- **precio**: rendimiento de utilidades (``ey``), EBIT / valor de empresa (``ebit_ev``), FCF / capitalizacion
  (``fcf_yield``) y el rendimiento de utilidades contra su propia mediana de 5 anos (``ey_vs_hist``).
- **calidad**: utilidad bruta / activos (``gp_assets``, Novy-Marx), ROIC (``roic``) y su cambio en un ano
  (``roic_delta``), F-Score (``fscore``) y devengos bajos (``accruals``, Sloan).
- **proyeccion**: sorpresa de utilidades estandarizada (``sue``), crecimiento de ingresos de 12 meses (``rev_growth``),
  aceleracion de ingresos (``rev_accel``) y cambio del margen operativo (``margin_delta``).
- **tecnico**: momentum 12-1 (``mom_12_1``), cercania al maximo de 52 semanas (``dist_high``), volatilidad baja
  (``low_vol``) y retroceso sobre la SMA50 (``pullback``).

Todos se orientan "mas alto = mejor". ``neutral_percentiles`` los convierte en percentiles dentro de cada sector (o
sub-industria con pares suficientes), para que no gane siempre el sector barato por naturaleza.
"""

from __future__ import annotations

import datetime as dt
import itertools
import math
import re
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from swing.core.piotroski import AnnualInputs, f_score
from swing.core.seleccion_backtest import Fact, shares_today_basis

#: Factor -> bloque. El orden es el de los informes.
FACTORS: Mapping[str, str] = {
    "ey": "precio",
    "ebit_ev": "precio",
    "fcf_yield": "precio",
    "ey_vs_hist": "precio",
    "book_yield": "precio",
    "gp_assets": "calidad",
    "roic": "calidad",
    "roic_delta": "calidad",
    "fscore": "calidad",
    "accruals": "calidad",
    "roe": "calidad",
    "sue": "proyeccion",
    "rev_growth": "proyeccion",
    "rev_accel": "proyeccion",
    "margin_delta": "proyeccion",
    "mom_12_1": "tecnico",
    "dist_high": "tecnico",
    "low_vol": "tecnico",
    "pullback": "tecnico",
}
LABELS: Mapping[str, str] = {
    "ey": "utilidades / capitalizacion",
    "ebit_ev": "EBIT / valor de empresa",
    "fcf_yield": "FCF / capitalizacion",
    "ey_vs_hist": "rendimiento vs su mediana de 5 anos",
    "gp_assets": "utilidad bruta / activos",
    "roic": "ROIC",
    "roic_delta": "cambio del ROIC en 1 ano",
    "fscore": "F-Score",
    "accruals": "devengos bajos",
    "sue": "sorpresa de utilidades (SUE)",
    "rev_growth": "crecimiento de ingresos 12 m",
    "rev_accel": "aceleracion de ingresos",
    "margin_delta": "cambio del margen operativo",
    "mom_12_1": "momentum 12-1",
    "dist_high": "cercania al maximo 52 sem.",
    "low_vol": "volatilidad baja",
    "pullback": "retroceso sobre la SMA50",
    "book_yield": "patrimonio / capitalizacion",
    "roe": "ROE",
}

#: Bancos, aseguradoras, hipotecarias y financieras de consumo: su flujo operativo incluye depositos, primas y prestamos,
#: asi que FCF, devengos, EBIT, utilidad bruta y ROIC no miden lo mismo que en una empresa comun (Sloan, 1996, las excluye).
#: Corredores de seguros, procesadores de pagos y bolsas cotizan con flujos normales y no entran.
_BALANCE_SHEET_FINANCIAL = re.compile(
    r"bank|reinsurance|insurance(?!\s*(brokers|agents))|life\s*&\s*health|property\s*&\s*casualty|mortgage|"
    r"consumer finance|thrift|savings institution|multi-sector holdings|custody",
    re.IGNORECASE,
)
#: Factores que no se calculan para esas financieras.
FINANCIAL_EXCLUDED = ("ebit_ev", "fcf_yield", "gp_assets", "roic", "roic_delta", "accruals", "margin_delta", "fscore")


def is_balance_sheet_financial(industry: str) -> bool:
    """Banco o aseguradora segun su sub-industria GICS (o la descripcion SIC de la SEC)."""
    return bool(industry) and _BALANCE_SHEET_FINANCIAL.search(industry) is not None

#: Dias tras el cierre del periodo en que el dato se considera publicado (10-Q: 40-45; 10-K: 60-90).
QUARTER_LAG = 45
ANNUAL_LAG = 90
TAX_RATE = 0.21

QUARTERLY_CONCEPTS = ("revenue", "net_income", "operating_income", "gross_profit")


@dataclass(slots=True)
class XbrlData:
    """``annual[cik][concepto][ano]``, ``quarterly[cik][concepto]`` (hechos de 3 meses ordenados) y acciones de portada."""

    annual: dict[int, dict[str, dict[int, Fact]]] = field(default_factory=dict)
    quarterly: dict[int, dict[str, list[Fact]]] = field(default_factory=dict)
    shares: dict[int, list[tuple[dt.date, float]]] = field(default_factory=dict)
    derived: set[tuple[int, str, dt.date]] = field(default_factory=set)  # cuartos trimestres = anual - 3 trimestres


_SCALES = (1e3, 1e6)
#: Por debajo de esta fraccion de los ingresos del mismo ejercicio, el valor se sospecha informado en miles o millones.
_IMPLAUSIBLE_VS_REVENUE = {"assets": 1e-3}
_IMPLAUSIBLE_DEFAULT = 1e-5


def fix_scale(data: XbrlData) -> int:
    """Corrige valores anuales que el emisor etiqueto en miles o millones (errores reales de la SEC: Con Edison informo
    su utilidad de 2024 como 1.820.000 USD y Medtronic la suya en millones). Devuelve cuantos corrigio.

    0. Trimestres: cada uno contra la mediana de los trimestres vecinos (+-400 dias) del mismo concepto.
    1. Conceptos con trimestres: el anual se compara con sus tres trimestres (x 4/3); si difiere en ~1.000 o ~1.000.000
       veces, se reescala.
    2. El resto: contra los ingresos del mismo ejercicio; una fraccion implausible que con 1.000 o 1.000.000 vuelve a un
       rango normal se reescala.
    """
    fixed = _fix_quarterly_scale(data)
    for cik, concepts in data.annual.items():
        quarters = data.quarterly.get(cik, {})
        checked: set[tuple[str, int]] = set()
        for concept in QUARTERLY_CONCEPTS:
            years = concepts.get(concept, {})
            for year, fact in list(years.items()):
                inside = [f for f in quarters.get(concept, []) if 20 < (fact.end - f.end).days < 300]
                if len(inside) != 3 or fact.value == 0.0:
                    continue
                checked.add((concept, year))
                expected = sum(abs(f.value) for f in inside) * 4.0 / 3.0
                ratio = expected / abs(fact.value)
                for scale in _SCALES:
                    if scale / 3.0 <= ratio <= scale * 3.0:
                        years[year] = Fact(fact.end, fact.value * scale)
                        fixed += 1
                        break
        revenue = concepts.get("revenue", {})
        for concept, years in concepts.items():
            if concept == "revenue":
                continue
            limit = _IMPLAUSIBLE_VS_REVENUE.get(concept, _IMPLAUSIBLE_DEFAULT)
            for year, fact in list(years.items()):
                rev = revenue.get(year)
                if (concept, year) in checked or rev is None or rev.value <= 0.0 or fact.value == 0.0:
                    continue
                share = abs(fact.value) / rev.value
                if share >= limit:
                    continue
                for scale in _SCALES:
                    if 1e-3 <= share * scale <= 20.0:
                        years[year] = Fact(fact.end, fact.value * scale)
                        fixed += 1
                        break
    return fixed


def _fix_quarterly_scale(data: XbrlData) -> int:
    """Trimestre informado en miles o millones: ~1.000 o ~1.000.000 veces menor que sus vecinos (al menos 3)."""
    fixed = 0
    for concepts in data.quarterly.values():
        for name, facts in concepts.items():
            for i, fact in enumerate(facts):
                if fact.value == 0.0:
                    continue
                near = sorted(
                    abs(f.value) for j, f in enumerate(facts) if j != i and f.value != 0.0 and abs((f.end - fact.end).days) <= 400
                )
                if len(near) < 3:
                    continue
                median = near[len(near) // 2]
                ratio = median / abs(fact.value)
                for scale in _SCALES:
                    if scale / 3.0 <= ratio <= scale * 3.0:
                        facts[i] = Fact(fact.end, fact.value * scale)
                        fixed += 1
                        break
            concepts[name] = facts
    return fixed


def derive_fourth_quarters(data: XbrlData) -> None:
    """Completa el trimestre que el 10-K no informa aparte: anual menos los tres trimestres de ese ejercicio."""
    for cik, concepts in data.quarterly.items():
        yearly = data.annual.get(cik, {})
        for concept in QUARTERLY_CONCEPTS:
            facts = concepts.get(concept, [])
            ends = {f.end for f in facts}
            added: list[Fact] = []
            for fact in yearly.get(concept, {}).values():
                if any(abs((fact.end - e).days) <= 20 for e in ends):
                    continue
                inside = [f for f in facts if 20 < (fact.end - f.end).days < 300]
                if len(inside) == 3:
                    added.append(Fact(fact.end, fact.value - sum(f.value for f in inside)))
                    data.derived.add((cik, concept, fact.end))
            if added:
                concepts[concept] = sorted([*facts, *added], key=lambda f: f.end)


def _known(facts: Sequence[Fact], on: dt.date, lag: int) -> list[Fact]:
    return [f for f in facts if f.end + dt.timedelta(days=lag) <= on]


def ttm(data: XbrlData, cik: int, concept: str, on: dt.date) -> float | None:
    """Suma de los ultimos 4 trimestres publicados y contiguos; si no hay, el ultimo ejercicio anual publicado."""
    facts = _known(data.quarterly.get(cik, {}).get(concept, []), on, QUARTER_LAG)
    if len(facts) >= 4:
        last4 = facts[-4:]
        gaps = [(b.end - a.end).days for a, b in itertools.pairwise(last4)]
        if all(60 <= g <= 120 for g in gaps) and (on - last4[-1].end).days <= 200:
            return sum(f.value for f in last4)
    annual = annual_fact(data, cik, concept, on)
    return None if annual is None else annual.value


#: Desajuste minimo (USD) para avisar: bajo eso son redondeos de empresas chicas.
_MATERIAL_USD = 1e7
_COHERENCE_LABELS = {"revenue": "ingresos", "net_income": "utilidad neta", "operating_income": "utilidad operativa"}


def coherence_warnings(data: XbrlData, cik: int, on: dt.date, *, tolerance: float = 0.25) -> list[str]:
    """Ejercicios cuyo anual no cuadra con la suma de sus cuatro trimestres (reexpresiones, segmentos dados de baja).

    Pasa, p. ej., cuando la empresa reexpresa los trimestres y el 10-K antiguo queda con otra base: el TTM y el anual
    miden cosas distintas y los factores que los mezclan no son confiables. Solo avisa; no cambia el calculo.
    """
    out: list[str] = []
    quarters = data.quarterly.get(cik, {})
    for concept, label in _COHERENCE_LABELS.items():
        annual = annual_fact(data, cik, concept, on)
        if annual is None or annual.value == 0.0:
            continue
        facts = [f for f in quarters.get(concept, []) if -20 <= (annual.end - f.end).days < 300]
        if len(facts) != 4:
            continue
        last = facts[-1]
        if (cik, concept, last.end) in data.derived:
            # El cuarto trimestre se dedujo del anual: siempre cuadra. Si el anual tiene otra base que los trimestres
            # (reexpresados), el desajuste queda entero en ese trimestre y lo vuelve atipico.
            others = [abs(f.value) for f in facts[:-1]]
            typical = sum(others) / 3.0
            if concept == "revenue":
                odd = typical > 0.0 and not 0.5 <= last.value / typical <= 2.0
            else:
                odd = max(others) > 0.0 and abs(last.value) > 4.0 * max(others)
            if odd and abs(last.value - typical * (1.0 if last.value >= 0.0 else -1.0)) >= _MATERIAL_USD:
                out.append(
                    f"{label}: el 4o trimestre de {annual.end.year} deducido del anual da {last.value / 1e6:,.0f} M contra "
                    f"~{typical / 1e6:,.0f} M de los otros tres (anual y trimestres con distinta base o un cargo "
                    "extraordinario; verificar en el 10-K)"
                )
            continue
        total = sum(f.value for f in facts)
        gap = abs(total - annual.value) / abs(annual.value)
        if gap > tolerance and abs(total - annual.value) >= _MATERIAL_USD:
            out.append(
                f"{label}: los 4 trimestres del ejercicio {annual.end.year} suman {total / 1e6:,.0f} M y el anual dice "
                f"{annual.value / 1e6:,.0f} M (reexpresion o datos incoherentes de la SEC; verificar en el 10-K)"
            )
    return out


def annual_fact(data: XbrlData, cik: int, concept: str, on: dt.date) -> Fact | None:
    years = data.annual.get(cik, {}).get(concept, {})
    usable = [f for f in years.values() if f.end + dt.timedelta(days=ANNUAL_LAG) <= on]
    if not usable:
        return None
    best = max(usable, key=lambda f: f.end)
    return best if (on - best.end).days <= 550 else None


def _annual_value(data: XbrlData, cik: int, concept: str, on: dt.date) -> float | None:
    fact = annual_fact(data, cik, concept, on)
    return None if fact is None else fact.value


def _ratio(a: float | None, b: float | None) -> float | None:
    if a is None or b is None or b <= 0.0:
        return None
    return a / b


def sue(data: XbrlData, cik: int, on: dt.date) -> float | None:
    """(Utilidad del ultimo trimestre - la del mismo trimestre del ano anterior) / desviacion de esas diferencias."""
    facts = _known(data.quarterly.get(cik, {}).get("net_income", []), on, QUARTER_LAG)
    if len(facts) < 8 or (on - facts[-1].end).days > 200:
        return None
    by_end = {f.end: f.value for f in facts}
    diffs: list[float] = []
    for fact in facts:
        prior = next((v for e, v in by_end.items() if 340 <= (fact.end - e).days <= 390), None)
        if prior is not None:
            diffs.append(fact.value - prior)
    if len(diffs) < 4:
        return None
    last, history = diffs[-1], diffs[-9:-1]
    spread = statistics.pstdev(history) if len(history) >= 3 else 0.0
    return last / spread if spread > 0.0 else None


def _yoy_quarter(facts: Sequence[Fact], index: int) -> float | None:
    fact = facts[index]
    prior = next((f.value for f in facts[:index] if 340 <= (fact.end - f.end).days <= 390), None)
    if prior is None or prior <= 0.0:
        return None
    return fact.value / prior - 1.0


def rev_accel(data: XbrlData, cik: int, on: dt.date) -> float | None:
    facts = _known(data.quarterly.get(cik, {}).get("revenue", []), on, QUARTER_LAG)
    if len(facts) < 6 or (on - facts[-1].end).days > 200:
        return None
    last, previous = _yoy_quarter(facts, len(facts) - 1), _yoy_quarter(facts, len(facts) - 2)
    return None if last is None or previous is None else last - previous


def fundamentals_at(data: XbrlData, cik: int, on: dt.date, price: float) -> dict[str, float | None]:
    """Cifras base a una fecha (TTM y balance) que usan los factores y el informe."""
    year_ago = on - dt.timedelta(days=365)
    count = shares_today_basis(data.shares.get(cik, []), on)
    mcap = price * count if count is not None and price > 0.0 else None
    ltd = _annual_value(data, cik, "long_term_debt", on) or 0.0
    cash = _annual_value(data, cik, "cash", on) or 0.0
    ev = mcap + ltd - cash if mcap is not None else None
    cfo, capex = _annual_value(data, cik, "cfo", on), _annual_value(data, cik, "capex", on)
    return {
        "market_cap": mcap,
        "enterprise_value": ev,
        "net_income": ttm(data, cik, "net_income", on),
        "net_income_prev": ttm(data, cik, "net_income", year_ago),
        "revenue": ttm(data, cik, "revenue", on),
        "revenue_prev": ttm(data, cik, "revenue", year_ago),
        "operating_income": ttm(data, cik, "operating_income", on),
        "operating_income_prev": ttm(data, cik, "operating_income", year_ago),
        "gross_profit": ttm(data, cik, "gross_profit", on),
        "fcf": None if cfo is None else cfo - (capex or 0.0),
        "cfo": cfo,
        "assets": _annual_value(data, cik, "assets", on),
        "equity": _annual_value(data, cik, "equity", on),
        "equity_prev": _annual_value(data, cik, "equity", year_ago),
        "long_term_debt": ltd,
        "long_term_debt_prev": _annual_value(data, cik, "long_term_debt", year_ago) or 0.0,
        "cash": cash,
        "shares": count,
    }


def _roic(opinc: float | None, equity: float | None, debt: float | None) -> float | None:
    if opinc is None or equity is None or equity <= 0.0:
        return None
    return _ratio(opinc * (1.0 - TAX_RATE), equity + (debt or 0.0))


def _fscore(data: XbrlData, cik: int, on: dt.date) -> float | None:
    current = annual_fact(data, cik, "net_income", on)
    if current is None:
        return None
    year = next((y for y, f in data.annual[cik]["net_income"].items() if f == current), None)
    if year is None:
        return None

    def inputs(y: int) -> AnnualInputs:
        def v(concept: str) -> float | None:
            fact = data.annual.get(cik, {}).get(concept, {}).get(y)
            return None if fact is None else fact.value

        end = data.annual[cik]["net_income"].get(y)
        shares = shares_today_basis(data.shares.get(cik, []), end.end + dt.timedelta(days=60)) if end else None
        return AnnualInputs(
            net_income=v("net_income"),
            total_assets=v("assets"),
            operating_cash_flow=v("cfo"),
            long_term_debt=v("long_term_debt"),
            current_assets=v("current_assets"),
            current_liabilities=v("current_liabilities"),
            shares=shares,
            gross_profit=v("gross_profit"),
            revenue=v("revenue"),
        )

    if year - 1 not in data.annual[cik]["net_income"]:
        return None
    score = f_score(inputs(year), inputs(year - 1))
    return score.score / score.computed if score.computed >= 6 else None


@dataclass(frozen=True, slots=True)
class PriceView:
    """Lo que el factor tecnico necesita de las velas a la fecha (precio ajustado)."""

    close: float
    close_21: float | None
    close_252: float | None
    high_252: float | None
    sma50: float | None
    vol_60: float | None


def snapshot(
    data: XbrlData,
    cik: int,
    on: dt.date,
    prices: PriceView,
    ey_history: Sequence[float] = (),
    *,
    financial: bool = False,
) -> tuple[dict[str, float | None], dict[str, float | None]]:
    """``(factores, cifras base)`` a la fecha ``on``. Un factor sin datos queda en ``None``.

    Con ``financial`` (banco o aseguradora) los factores de flujo de caja y margen quedan en ``None`` y
    ``base["financial"] = 1``: los filtros de riesgo usan la utilidad neta en vez del FCF.
    """
    base = fundamentals_at(data, cik, on, prices.close)
    mcap, ev = base["market_cap"], base["enterprise_value"]
    ey = _ratio(base["net_income"], mcap)
    roic = _roic(base["operating_income"], base["equity"], base["long_term_debt"])
    roic_prev = _roic(base["operating_income_prev"], base["equity_prev"], base["long_term_debt_prev"])
    margin = _ratio(base["operating_income"], base["revenue"])
    margin_prev = _ratio(base["operating_income_prev"], base["revenue_prev"])
    assets = base["assets"]
    accruals = None
    if base["net_income"] is not None and base["cfo"] is not None and assets:
        accruals = -(base["net_income"] - base["cfo"]) / assets
    history = [v for v in ey_history if v is not None]
    factors: dict[str, float | None] = {
        "ey": ey,
        "ebit_ev": _ratio(base["operating_income"], ev),
        "fcf_yield": _ratio(base["fcf"], mcap),
        "ey_vs_hist": (ey - statistics.median(history)) if ey is not None and len(history) >= 24 else None,
        "gp_assets": _ratio(base["gross_profit"], assets),
        "roic": roic,
        "roic_delta": None if roic is None or roic_prev is None else roic - roic_prev,
        "fscore": _fscore(data, cik, on),
        "accruals": accruals,
        "sue": sue(data, cik, on),
        "rev_growth": None
        if base["revenue"] is None or not base["revenue_prev"] or base["revenue_prev"] <= 0
        else base["revenue"] / base["revenue_prev"] - 1.0,
        "rev_accel": rev_accel(data, cik, on),
        "margin_delta": None if margin is None or margin_prev is None else margin - margin_prev,
        "mom_12_1": None
        if prices.close_21 is None or not prices.close_252
        else prices.close_21 / prices.close_252 - 1.0,
        "dist_high": None if not prices.high_252 else prices.close / prices.high_252,
        "low_vol": None if prices.vol_60 is None else -prices.vol_60,
        "pullback": None if not prices.sma50 else -(prices.close / prices.sma50 - 1.0),
        "book_yield": _ratio(base["equity"], mcap) if (base["equity"] or 0.0) > 0.0 else None,
        "roe": _ratio(base["net_income"], base["equity_prev"] or base["equity"])
        if ((base["equity_prev"] or base["equity"]) or 0.0) > 0.0
        else None,
    }
    if financial:
        for name in FINANCIAL_EXCLUDED:
            factors[name] = None
        base["financial"] = 1.0
    base["ey"] = ey
    base["operating_margin"] = margin
    return factors, base


def neutral_percentiles(
    values: Mapping[str, float | None],
    groups: Mapping[str, str],
    *,
    min_group: int = 5,
    fallback: Mapping[str, str] | None = None,
) -> dict[str, float]:
    """Percentil (0..1) de cada ticker dentro de su grupo; un grupo chico cae a ``fallback`` (p. ej. el sector)."""
    present = {t: v for t, v in values.items() if v is not None and not math.isnan(v)}
    by_group: dict[str, list[str]] = {}
    for ticker in present:
        by_group.setdefault(groups.get(ticker, "?"), []).append(ticker)
    if fallback is not None:
        regrouped: dict[str, list[str]] = {}
        for name, members in by_group.items():
            if len(members) >= min_group:
                regrouped[f"g:{name}"] = members
            else:
                for t in members:
                    regrouped.setdefault(f"f:{fallback.get(t, '?')}", []).append(t)
        by_group = regrouped
    out: dict[str, float] = {}
    for members in by_group.values():
        if len(members) < 2:
            continue
        ordered = sorted(members, key=lambda t: present[t])
        n = len(ordered) - 1
        for rank, ticker in enumerate(ordered):
            out[ticker] = rank / n
    return out


def composite(
    percentiles: Mapping[str, Mapping[str, float]],
    weights: Mapping[str, float],
    *,
    min_weight_share: float = 0.6,
) -> tuple[dict[str, float], dict[str, dict[str, float]]]:
    """Score 0..100 (promedio ponderado de percentiles) y el score por bloque; exige ``min_weight_share`` del peso."""
    total = sum(abs(w) for w in weights.values())
    tickers = {t for values in percentiles.values() for t in values}
    scores: dict[str, float] = {}
    blocks: dict[str, dict[str, float]] = {}
    for ticker in tickers:
        acc = used = 0.0
        per_block: dict[str, list[tuple[float, float]]] = {}
        for factor, weight in weights.items():
            value = percentiles.get(factor, {}).get(ticker)
            if value is None or weight == 0.0:
                continue
            signed = value if weight > 0 else 1.0 - value
            acc += signed * abs(weight)
            used += abs(weight)
            per_block.setdefault(FACTORS.get(factor, "otro"), []).append((signed, abs(weight)))
        if total and used / total >= min_weight_share:
            scores[ticker] = acc / used * 100.0
            blocks[ticker] = {
                block: sum(v * w for v, w in items) / sum(w for _, w in items) * 100.0
                for block, items in per_block.items()
            }
    return scores, blocks


def spearman(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    """Correlacion de rangos (sin empates especiales: los valores son continuos)."""
    n = len(xs)
    if n < 10:
        return None

    def ranks(values: Sequence[float]) -> list[float]:
        order = sorted(range(n), key=lambda i: values[i])
        out = [0.0] * n
        for rank, i in enumerate(order):
            out[i] = float(rank)
        return out

    rx, ry = ranks(xs), ranks(ys)
    mean = (n - 1) / 2.0
    cov = sum((a - mean) * (b - mean) for a, b in zip(rx, ry, strict=True))
    var = sum((a - mean) ** 2 for a in rx)
    return cov / var if var > 0 else None


# --------------------------------------------------------------------------- valoracion del candidato


def fair_value_band(price: float, ey: float | None, history: Sequence[float]) -> tuple[float, float, float] | None:
    """Precio al que el rendimiento de utilidades volveria a su percentil 75 / mediana / 25 de 5 anos.

    Supone utilidades constantes: si hoy rinde mas que su historia, el precio "normal" es mayor que el actual.
    """
    values = sorted(v for v in history if v is not None and v > 0.0)
    if ey is None or ey <= 0.0 or len(values) < 24 or len(values) < 0.75 * len(history):
        return None  # con muchos anos de perdida la historia no sirve de ancla
    p25 = values[len(values) // 4]
    p50 = statistics.median(values)
    p75 = values[(3 * len(values)) // 4]
    if p75 / p25 > 4.0 or not 0.25 <= ey / p50 <= 4.0:
        return None  # historia demasiado dispersa o utilidad de hoy atipica: el rango no informa
    return (price * ey / p75, price * ey / p50, price * ey / p25)


def implied_growth(
    fcf: float | None, enterprise_value: float | None, *, discount: float = 0.09, terminal: float = 0.025, years: int = 10
) -> float | None:
    """Crecimiento anual del FCF por 10 anos que justifica el valor de empresa de hoy (DCF inverso)."""
    if fcf is None or enterprise_value is None or fcf <= 0.0 or enterprise_value <= 0.0:
        return None

    def value(g: float) -> float:
        total, cash = 0.0, fcf
        for year in range(1, years + 1):
            cash *= 1.0 + g
            total += cash / (1.0 + discount) ** year
        return total + cash * (1.0 + terminal) / (discount - terminal) / (1.0 + discount) ** years

    low, high = -0.5, 1.0
    if value(low) > enterprise_value:
        return low
    if value(high) < enterprise_value:
        return high
    for _ in range(60):
        mid = (low + high) / 2.0
        if value(mid) < enterprise_value:
            low = mid
        else:
            high = mid
    return (low + high) / 2.0
