"""Mejoras del screen: valor por sector, FCF de 12 meses, correlacion con la cartera y seguimiento hacia adelante."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from swing.adapters.config_loader import load_strategy
from swing.core import screen_journal
from swing.core.discovery import (
    DiscoveredCandidate,
    apply_diversification,
    peer_medians,
    portfolio_correlation,
)
from swing.core.fundamentals import Fundamentals, check_fundamentals, score_fundamentals
from swing.core.screen_report import ScreenReport, render_screen_report

STRATEGY = load_strategy(Path(__file__).resolve().parents[1] / "config" / "strategy.yaml")
SECTOR = STRATEGY.fundamentals.model_copy(update={"value_mode": "sector", "use_price_to_book": False})
DAY = dt.date(2026, 11, 2)


def _fund(ticker: str = "AAA", **values: object) -> Fundamentals:
    return Fundamentals(ticker=ticker, as_of=DAY, source="test", **values)  # type: ignore[arg-type]


def _candidate(ticker: str, composite: float, theme: str = "tema") -> DiscoveredCandidate:
    return DiscoveredCandidate(
        ticker=ticker,
        theme=theme,
        close=100.0,
        momentum=0.5,
        rs_percentile=80.0,
        adv_usd=1e9,
        atr_pct=2.0,
        composite=composite,
    )


def test_valor_por_sector_compara_el_pe_con_su_mediana() -> None:
    barato = score_fundamentals(_fund(forward_pe=30.0), 100.0, SECTOR, sector_pe=50.0).value
    caro = score_fundamentals(_fund(forward_pe=30.0), 100.0, SECTOR, sector_pe=15.0).value
    assert barato is not None and caro is not None and barato > caro


def test_valor_suma_el_rendimiento_de_fcf_solo_con_la_misma_moneda() -> None:
    base = {"forward_pe": 20.0, "market_cap": 1_000.0, "fcf_ttm": 100.0}
    con = score_fundamentals(_fund(**base, currency="USD", financial_currency="USD"), 100.0, SECTOR, sector_pe=20.0).value
    mixta = score_fundamentals(_fund(**base, currency="USD", financial_currency="TWD"), 100.0, SECTOR, sector_pe=20.0).value
    solo_pe = score_fundamentals(_fund(forward_pe=20.0), 100.0, SECTOR, sector_pe=20.0).value
    assert con is not None and solo_pe is not None and con > solo_pe
    assert mixta == pytest.approx(solo_pe)


def test_puerta_de_fcf_usa_doce_meses_si_existen() -> None:
    config = STRATEGY.fundamentals.model_copy(update={"require_positive_fcf": True})
    bueno = check_fundamentals(_fund(forward_pe=15.0, fcf_ttm=50.0, fcf_last_q=-10.0), 100.0, config)
    malo = check_fundamentals(_fund(forward_pe=15.0, fcf_ttm=-50.0, fcf_last_q=10.0), 100.0, config)
    assert not any("FCF" in r.detail for r in bueno.rejections)
    assert any("FCF de 12 meses" in r.detail for r in malo.rejections)


def test_mediana_por_industria_con_respaldo_del_sector_y_del_grupo() -> None:
    pe = {"A": 10.0, "B": 20.0, "C": 30.0, "D": 100.0, "E": -5.0}
    industry = {"A": "bancos", "B": "bancos", "C": "pagos", "D": "otra", "E": "otra"}
    pre = [(t, 0.0, 0.0, 0.0, 0.0) for t in pe]
    themes = {"A": "x", "B": "x", "C": "x", "D": "y", "E": "y"}
    funds = {t: _fund(t, forward_pe=v, industry=industry[t]) for t, v in pe.items()}
    out = peer_medians(pre, themes, funds, 2)
    assert out["A"] == (15.0, True)
    assert out["C"] == (20.0, False)  # sin pares en pagos: mediana del sector
    assert out["D"] == (25.0, False)  # sector sin pares suficientes: todo el grupo


def test_sin_pares_de_industria_el_sector_pesa_solo_la_mitad() -> None:
    directo = score_fundamentals(_fund(forward_pe=24.0), 100.0, SECTOR, sector_pe=12.0, same_industry=True).value
    mezclado = score_fundamentals(_fund(forward_pe=24.0), 100.0, SECTOR, sector_pe=12.0, same_industry=False).value
    assert directo == 0.0
    assert mezclado is not None and mezclado > 0.0


def test_diversificacion_reordena_y_no_toca_lo_no_medido() -> None:
    ranked = apply_diversification(
        [_candidate("IGUAL", 80.0), _candidate("DISTINTA", 76.0), _candidate("SINDATO", 70.0)],
        {"IGUAL": 0.9, "DISTINTA": 0.1},
        0.15,
    )
    assert [c.ticker for c in ranked] == ["DISTINTA", "SINDATO", "IGUAL"]
    assert ranked[1].composite == 70.0 and ranked[1].correlation is None


def test_correlacion_con_la_cartera() -> None:
    days = [DAY + dt.timedelta(days=i) for i in range(60)]
    base = {d: (0.01 if i % 2 else -0.012) + i * 0.0001 for i, d in enumerate(days)}
    out = portfolio_correlation(
        {"HELD": 100.0},
        {"HELD": base},
        {"ESPEJO": base, "INVERSA": {d: -r for d, r in base.items()}, "CORTA": {d: base[d] for d in days[-5:]}},
        60,
    )
    assert out["ESPEJO"] == pytest.approx(1.0)
    assert out["INVERSA"] == pytest.approx(-1.0)
    assert "CORTA" not in out


def test_seguimiento_mide_contra_spy_y_reemplaza_la_fecha() -> None:
    entries = screen_journal.make_entries(DAY, [_candidate("AAA", 80.0)])
    entries = screen_journal.merge(entries, screen_journal.make_entries(DAY, [_candidate("BBB", 70.0)]))
    assert [e["ticker"] for e in entries] == ["BBB"]
    days = [DAY + dt.timedelta(days=i) for i in range(45)]
    prices = {
        "BBB": {d: 100.0 + i for i, d in enumerate(d for d in days if d.weekday() < 5)},
        "SPY": {d: 100.0 for d in days if d.weekday() < 5},
    }
    summary = screen_journal.outcomes(entries, prices, horizons=[20, 60], today=days[-1])
    assert [s.horizon for s in summary] == [20]
    assert summary[0].mean_return == pytest.approx(0.20)
    assert summary[0].beat_share == 1.0


def test_tabla_de_candidatos_tiene_las_mismas_columnas_que_su_separador() -> None:
    report = ScreenReport(
        today=DAY,
        generated_at=dt.datetime(2026, 11, 2, 22, 0, tzinfo=dt.UTC),
        universe_source="sp500",
        universe_count=1,
        settings={"diversification_weight": 0.15, "correlation_sessions": 60},
        config_hash=None,
        threshold=0.0,
        limit=10,
        evaluated=1,
        kept=1,
        scored=1,
        candidates=[_candidate("AAA", 80.0)],
        earnings={},
        sessions_to_earnings={},
    )
    text = render_screen_report(report)
    table = [line for line in text.splitlines() if line.startswith(("| # |", "|---:|---|---|", "| 1 |"))]
    assert len(table) == 3
    assert len({line.count("|") for line in table}) == 1
    assert "Corr. cartera" in text
    assert "## Seguimiento del screen" in text
