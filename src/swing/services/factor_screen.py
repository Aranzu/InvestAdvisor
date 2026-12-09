"""Screen por factores en vivo: el mismo motor (``core.factores``) que mide el laboratorio, aplicado a hoy.

Para cada ticker del universo amplio calcula los factores con lo ultimo publicado en la SEC, los pasa a percentiles
dentro de su sub-industria, filtra riesgo y ordena por el score ponderado. Para cada candidato agrega la valoracion
(rango de valor razonable contra su propia historia y crecimiento implicito en el precio), un borrador de tesis y lo
que la invalidaria, para que el validador solo juzgue.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from swing.adapters.cache import BarsCache
from swing.adapters.sec_edgar import SecEdgarProvider
from swing.adapters.universe import Member
from swing.core.discovery import DiscoveredCandidate
from swing.core.factores import (
    FACTORS,
    LABELS,
    coherence_warnings,
    composite,
    fair_value_band,
    implied_growth,
    is_balance_sheet_financial,
    neutral_percentiles,
    snapshot,
)
from swing.core.frame import IndicatorFrame
from swing.core.models import FactorScreenConfig
from swing.services.factor_lab import load_prices, month_ends, risk_gates

Progress = Callable[[str], None]


@dataclass(slots=True)
class FactorView:
    """Lo que el informe muestra de un candidato del screen por factores."""

    ticker: str
    sector: str
    industry: str
    score: float
    blocks: dict[str, float]
    factors: dict[str, float | None]
    percentiles: dict[str, float]
    base: dict[str, float | None]
    fair: tuple[float, float, float] | None
    growth_implied: float | None
    thesis: str = ""
    invalidates: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)  # datos SEC incoherentes (trimestres vs anual)

    def to_dict(self) -> dict[str, Any]:
        return {
            "score": round(self.score, 1),
            "blocks": {k: round(v, 1) for k, v in self.blocks.items()},
            "fair": [round(v, 2) for v in self.fair] if self.fair else None,
            "growth_implied": self.growth_implied,
            "thesis": self.thesis,
            "invalidates": self.invalidates,
            "warnings": self.warnings,
        }


def _pct_text(value: float | None) -> str:
    return "-" if value is None else f"{value * 100:.1f} %"


def draft_thesis(view: FactorView, weights: Mapping[str, float], close: float) -> tuple[str, list[str]]:
    """Borrador de tesis desde los datos (fortalezas, precio y riesgos) y condiciones medibles que la invalidan."""
    weighted = [f for f, w in weights.items() if w and f in view.percentiles]
    strong = sorted((f for f in weighted if view.percentiles[f] >= 0.75), key=lambda f: -view.percentiles[f])[:3]
    weak = sorted((f for f in weighted if view.percentiles[f] <= 0.3), key=lambda f: view.percentiles[f])[:2]
    parts = [f"{view.ticker} ({view.industry or view.sector})"]
    if strong:
        parts.append(
            "destaca en " + ", ".join(f"{LABELS[f]} (percentil {view.percentiles[f] * 100:.0f} de sus pares)" for f in strong)
        )
    price_bits: list[str] = []
    ey = view.base.get("ey")
    if ey is not None:
        price_bits.append(f"rinde {_pct_text(ey)} en utilidades")
    if view.fair is not None:
        mid = view.fair[1]
        price_bits.append(f"valor razonable por su historia {view.fair[0]:,.2f}-{view.fair[2]:,.2f} (medio {mid:,.2f}, {(mid / close - 1) * 100:+.0f} % vs hoy)")
    if view.growth_implied is not None:
        price_bits.append(f"el precio descuenta un FCF creciendo {view.growth_implied * 100:+.1f} % anual por 10 anos")
    text = "; ".join(parts) + ". " + ("A este precio " + ", ".join(price_bits) + ". " if price_bits else "")
    if weak:
        text += "Punto debil: " + ", ".join(f"{LABELS[f]} (percentil {view.percentiles[f] * 100:.0f})" for f in weak) + "."
    margin = view.base.get("operating_margin")
    invalidates = []
    if margin is not None and margin > 0:
        invalidates.append(f"margen operativo de 12 meses bajo {margin * 0.7 * 100:.1f} % (hoy {margin * 100:.1f} %)")
    if view.base.get("financial"):
        invalidates.append("utilidad neta de 12 meses negativa o utilidad del trimestre bajo la del ano anterior por mas de 1 desviacion (SUE < -1)")
    else:
        invalidates.append("FCF de 12 meses negativo o utilidad del trimestre bajo la del ano anterior por mas de 1 desviacion (SUE < -1)")
    invalidates.append("documento critico de la SEC (atraso, auditor, reexpresion) o cierre bajo el stop duro")
    if view.fair is not None:
        invalidates.append(f"sube sobre {view.fair[2]:,.2f} sin mejora de utilidades (deja de estar a buen precio)")
    return text.strip(), invalidates


@dataclass(slots=True)
class FactorRanking:
    candidates: list[DiscoveredCandidate]
    views: dict[str, FactorView]
    evaluated: int
    with_factors: int
    passed: int
    out_reasons: dict[str, int]
    passed_tickers: list[str] = field(default_factory=list)


def rank(
    members: Sequence[Member],
    frames: Mapping[str, IndicatorFrame],
    bars_root: Path,
    sec: SecEdgarProvider,
    cfg: FactorScreenConfig,
    today: dt.date,
    progress: Progress,
    *,
    rs_percentiles: Mapping[str, float],
    rs_lookback: int,
    themes: Mapping[str, str] | None = None,
) -> FactorRanking:
    from swing.services import xbrl_data

    data, missing = xbrl_data.load(sec, today.year - 6, today, progress)
    if missing:
        progress(f"  aviso: {missing} tablas XBRL sin respuesta (se usa la cache)")
    all_ciks = sec.ticker_ciks()
    bars = BarsCache(bars_root)
    spy = load_prices(bars, "SPY")
    history_days = month_ends(spy.dates, today - dt.timedelta(days=5 * 366), today) if spy else []
    sectors = {m.ticker: m.sector for m in members}
    industries = {m.ticker: m.industry for m in members}
    factors: dict[str, dict[str, float | None]] = {}
    bases: dict[str, dict[str, float | None]] = {}
    histories: dict[str, list[float]] = {}
    passes: dict[str, bool] = {}
    reasons: dict[str, int] = {}
    ciks: dict[str, int] = {}
    for member in members:
        ticker = member.ticker
        cik = all_ciks.get(ticker) or all_ciks.get(ticker.replace("-", "."))
        prices = load_prices(bars, ticker)
        if cik is None or prices is None:
            reasons["sin datos SEC o velas"] = reasons.get("sin datos SEC o velas", 0) + 1
            continue
        i = prices.index_on(today)
        view = prices.view(i) if i is not None else None
        if view is None or i is None:
            reasons["historia corta"] = reasons.get("historia corta", 0) + 1
            continue
        financial = is_balance_sheet_financial(member.industry)
        history: list[float] = []
        for day in history_days:
            j = prices.index_on(day)
            past = prices.view(j) if j is not None else None
            if past is not None:
                _, past_base = snapshot(data, cik, day, past, financial=financial)
                if past_base.get("ey") is not None:
                    history.append(float(past_base["ey"]))  # type: ignore[arg-type]
        f, base = snapshot(data, cik, today, view, history[-60:], financial=financial)
        factors[ticker], bases[ticker], histories[ticker] = f, base, history
        ciks[ticker] = cik
        ok = risk_gates(base, view, prices.sma200(i), prices.adv_usd(i), cfg)
        passes[ticker] = ok
        if not ok:
            reasons["filtros de riesgo"] = reasons.get("filtros de riesgo", 0) + 1
    progress(f"factores: {len(factors)} con datos, {sum(passes.values())} pasan los filtros de riesgo")
    pcts = {
        name: neutral_percentiles({t: v.get(name) for t, v in factors.items()}, industries, min_group=8, fallback=sectors)
        for name in FACTORS
    }
    scores, blocks = composite({n: pcts[n] for n in cfg.weights}, cfg.weights, min_weight_share=cfg.min_weight_share)
    ranked = sorted((t for t in scores if passes.get(t)), key=lambda t: -scores[t])
    unscored_fin = sum(1 for t, ok in passes.items() if ok and t not in scores and bases[t].get("financial"))
    if unscored_fin:
        reasons["banco o aseguradora sin factores suficientes (sus flujos no se comparan)"] = unscored_fin
    weight_total = sum(abs(w) for w in cfg.weights.values())
    candidates: list[DiscoveredCandidate] = []
    views: dict[str, FactorView] = {}
    for ticker in ranked:
        frame = frames.get(ticker)
        if frame is None:
            continue
        feature = frame.features_at(frame.last_index)
        if feature is None or feature.close is None or feature.atr is None:
            continue
        b = blocks[ticker]
        base = bases[ticker]
        used = sum(abs(w) for n, w in cfg.weights.items() if ticker in pcts.get(n, {}))
        fview = FactorView(
            ticker=ticker,
            sector=sectors.get(ticker, ""),
            industry=industries.get(ticker, ""),
            score=scores[ticker],
            blocks=b,
            factors=factors[ticker],
            percentiles={n: pcts[n][ticker] for n in FACTORS if ticker in pcts[n]},
            base=base,
            fair=fair_value_band(feature.close, base.get("ey"), histories[ticker]),
            # En un banco o aseguradora el FCF y el valor de empresa (con depositos o reservas) no sirven para un DCF.
            growth_implied=None
            if base.get("financial")
            else implied_growth(base.get("fcf"), base.get("enterprise_value")),
        )
        fview.thesis, fview.invalidates = draft_thesis(fview, cfg.weights, feature.close)
        fview.warnings = coherence_warnings(data, ciks[ticker], today)
        views[ticker] = fview
        momentum = frame.returns(rs_lookback)
        candidates.append(
            DiscoveredCandidate(
                ticker=ticker,
                theme=(themes or {}).get(ticker) or _theme(sectors.get(ticker, "")),
                close=feature.close,
                momentum=momentum or 1.0,
                rs_percentile=rs_percentiles.get(ticker, 0.0),
                adv_usd=feature.adv_usd or 0.0,
                atr_pct=feature.atr / feature.close * 100.0,
                composite=scores[ticker],
                fundamental=scores[ticker],
                value=b.get("precio"),
                quality=b.get("calidad"),
                growth=b.get("proyeccion"),
                projections=b.get("tecnico"),
                coverage=used / weight_total if weight_total else None,
                data_quality="dudosa" if fview.warnings else "ok",
            )
        )
    return FactorRanking(
        candidates=candidates,
        views=views,
        evaluated=len(members),
        with_factors=len(factors),
        passed=sum(passes.values()),
        out_reasons=reasons,
        passed_tickers=sorted(t for t, ok in passes.items() if ok),
    )


def _theme(sector: str) -> str:
    text = sector.strip().lower().replace(" ", "_").replace("-", "_").replace("/", "_")
    return text or "sin_tema"
