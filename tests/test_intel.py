"""Fuentes automaticas: SEC (EDGAR), titulares, tesis, diario de juicio y backtest de seleccion (partes puras)."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from swing.core import intel as intel_view
from swing.core import judgment_journal, news, screen_journal, sec_filings
from swing.core.models import IntelConfig, ThesisRules
from swing.core.seleccion_backtest import (
    Fact,
    bootstrap_ci,
    detect_splits,
    group_stats,
    historical_fundamentals,
    shares_today_basis,
)
from swing.core.thesis import ThesisSpec, evaluate
from swing.services import thesis as thesis_store

D = dt.date


def _submissions() -> dict[str, object]:
    return {
        "filings": {
            "recent": {
                "form": ["NT 10-Q", "8-K", "8-K", "4", "10-Q", "8-K"],
                "filingDate": ["2026-12-04", "2026-11-23", "2026-11-19", "2026-11-18", "2026-08-27", "2026-11-19"],
                "accessionNumber": ["a-1", "a-2", "a-3", "a-4", "a-5", "a-6"],
                "primaryDocument": ["nt.htm", "k1.htm", "k2.htm", "f4.xml", "q.htm", "k3.htm"],
                "items": ["", "5.02", "2.02,9.01", "", "", "4.02"],
                "reportDate": ["2026-10-26", "", "", "", "2026-07-27", ""],
                "primaryDocDescription": ["", "", "", "", "", ""],
            }
        }
    }


def test_sec_alerts_ordenadas_por_gravedad_y_bloqueo() -> None:
    filings = sec_filings.parse_submissions(_submissions())
    assert filings[0].form == "NT 10-Q"
    alerts = sec_filings.alerts("NVDA", 1045810, filings, since=D(2026, 11, 1), min_severity="media")
    forms = [(a.filing.form, a.severity) for a in alerts]
    assert forms[0] == ("NT 10-Q", "critica")
    assert ("8-K", "critica") in forms  # 4.02: estados no confiables
    assert all(a.filing.form != "4" for a in alerts)  # formularios de insiders se ignoran
    blocking = sec_filings.blocking(alerts)
    assert {a.filing.accession for a in blocking} == {"a-1", "a-6"}  # el 5.02 solo no bloquea
    assert alerts[0].url.endswith("/1045810/a1/nt.htm")


def test_sec_documento_de_resultados_y_anexo() -> None:
    filings = sec_filings.parse_submissions(_submissions())
    found = sec_filings.earnings_filing(filings, D(2026, 11, 19))
    assert found is not None and found.accession == "a-3"
    assert sec_filings.earnings_filing(filings, None) is found
    assert sec_filings.latest_periodic(filings).accession == "a-5"  # type: ignore[union-attr]
    assert sec_filings.exhibit_name(["k2.htm", "nvda-ex991.htm", "R1.htm"]) == "nvda-ex991.htm"


def test_going_concern_con_y_sin_negacion() -> None:
    assert sec_filings.going_concern(
        "These conditions raise substantial doubt about the Company's ability to continue as a going concern."
    )
    assert not sec_filings.going_concern(
        "Management's plans alleviated the substantial doubt about our ability to continue as a going concern."
    )
    assert sec_filings.strip_html("<p>a&nbsp;<b>b</b></p>").strip() == "a b"


RSS = """<?xml version="1.0"?><rss><channel>
<item><title>Nvidia delays quarterly report, cites material weakness - Reuters</title>
<link>https://news.google.com/a</link><pubDate>Fri, 04 Dec 2026 21:10:00 GMT</pubDate><source url="x">Reuters</source></item>
<item><title>3 Stocks to Buy Now - Motley Fool</title><link>https://news.google.com/b</link>
<pubDate>Fri, 04 Dec 2026 10:00:00 GMT</pubDate><source url="y">Motley Fool</source></item>
<item><title>Nvidia shares slip - CNBC</title><link>https://news.google.com/c</link>
<pubDate>Thu, 03 Dec 2026 10:00:00 GMT</pubDate><source url="z">CNBC</source></item>
</channel></rss>"""


def test_titulares_filtran_relleno_y_priorizan_lo_material() -> None:
    items = news.parse_rss(RSS)
    assert items[0].title == "Nvidia delays quarterly report, cites material weakness"
    assert items[0].source == "Reuters"
    chosen = news.select(items, limit=5)
    assert [h.source for h in chosen] == ["Reuters", "CNBC"]
    assert chosen[0].material and not chosen[1].material
    assert news.company_query("NVDA", "NVIDIA Corporation") == '"NVIDIA" OR "NVDA stock"'
    assert "when%3A7d" in news.search_url("x", days=7)


def test_tesis_estados() -> None:
    spec = ThesisSpec(ticker="X", motivo="crecimiento de IA")
    rules = ThesisRules()
    ok = evaluate(spec, {"oper_margin_last_q": 30.0, "revenue_growth": 20.0}, rules)
    assert ok.status == "INTACTA" and not ok.missing_motive
    risk = evaluate(spec, {"eps_revision_ny_pct": -12.0, "fcf_last_q": -1e6, "fcf_prior_q": -2e6}, rules)
    assert risk.status == "EN RIESGO" and len(risk.reasons) == 2
    review = evaluate(spec, {}, rules, sec_alerts=[{"severity": "critica", "form": "NT 10-Q", "filed": "x", "meaning": "y"}])
    assert review.status == "REVISAR"
    broken = evaluate(spec, {"oper_margin_last_q": -5.0, "oper_margin": -2.0}, rules)
    assert broken.status == "ROTA"
    assert evaluate(spec, {}, rules, going_concern=True).status == "ROTA"
    custom = ThesisSpec(ticker="X", umbrales={"eps_revision_risk_pct": -20.0})
    assert evaluate(custom, {"eps_revision_ny_pct": -12.0}, rules).status == "INTACTA"
    assert evaluate(custom, {}, rules).missing_motive
    assert evaluate(spec, {}, rules, instrument=True).status == "N/A"


def test_tesis_se_siembra_sin_pisar_lo_escrito(tmp_path: Path) -> None:
    path = tmp_path / "tesis.yaml"
    path.write_text("AAA:\n  motivo: escrito por el usuario\n", encoding="utf-8")
    specs = thesis_store.specs(path, ["AAA", "BBB", "SPY"], {"BBB": "Beta Inc"}, D(2026, 12, 4), persist=True, skip=["SPY"])
    assert specs["AAA"].motivo == "escrito por el usuario"
    assert not specs["BBB"].has_motive
    data = thesis_store.load(path)
    assert set(data) == {"AAA", "BBB"}
    assert data["AAA"]["motivo"] == "escrito por el usuario"


def _closes(start: float, step: float, days: list[dt.date]) -> dict[dt.date, float]:
    return {d: start * (1 + step) ** i for i, d in enumerate(days)}


def test_diario_de_juicio_mide_aciertos() -> None:
    from swing.core.calendar import SessionCalendar

    cal = SessionCalendar.us()
    days = [D(2026, 1, 2)]
    while len(days) < 40:
        days.append(cal.next_session(days[-1]))
    parsed = judgment_journal.parse_recommendation("**RECORTAR** a 8 % (JUICIO, conviccion 6)")
    assert parsed == {"action": "RECORTAR", "kind": "JUICIO", "conviction": 6}
    assert judgment_journal.parse_recommendation("MANTENER (REGLA R4b)")["kind"] == "REGLA"  # type: ignore[index]
    entries = judgment_journal.make_entries(
        days[0], {"UP": "MANTENER (JUICIO, conviccion 8)", "DOWN": "SALIR (JUICIO, conviccion 4)"}, {}
    )
    prices = {"UP": _closes(100, 0.01, days), "DOWN": _closes(100, -0.01, days), "SPY": _closes(100, 0.0, days)}
    rows = judgment_journal.summary(entries, prices, horizons=[20], today=days[-1])
    by_group = {r.group: r for r in rows}
    assert by_group["accion MANTENER"].hit_rate == 1.0
    assert by_group["accion SALIR"].hit_rate == 1.0  # salio de una que le perdio al SPY
    assert by_group["tipo JUICIO"].decisions == 2
    assert judgment_journal.render_lines(rows, 2)[0].startswith("| Grupo")
    # La misma recomendacion repetida al dia siguiente no cuenta dos veces.
    again = judgment_journal.make_entries(days[1], {"UP": "MANTENER (JUICIO, conviccion 8)"}, {})
    merged = judgment_journal.merge(entries, again)
    assert len(judgment_journal.independent(merged, 20)) == 2


def test_seguimiento_por_tramo_y_revision() -> None:
    from swing.core.calendar import SessionCalendar

    cal = SessionCalendar.us()
    days = [D(2026, 1, 2)]
    while len(days) < 30:
        days.append(cal.next_session(days[-1]))
    entries = [
        {"date": days[0].isoformat(), "ticker": "A", "rank": 1, "revision": 0.05},
        {"date": days[0].isoformat(), "ticker": "B", "rank": 8, "revision": -0.02},
    ]
    prices = {"A": _closes(10, 0.01, days), "B": _closes(10, -0.01, days), "SPY": _closes(10, 0.0, days)}
    ranks = screen_journal.outcomes_by_rank(entries, prices, horizons=[20], today=days[-1])
    assert [g.group for g in ranks] == ["puestos 1-3", "puestos 7+"]
    assert ranks[0].summaries[0].mean_excess > 0 > ranks[1].summaries[0].mean_excess
    revisions = screen_journal.outcomes_by_revision(entries, prices, horizons=[20], today=days[-1])
    assert [g.group for g in revisions] == ["revision EPS > 0", "revision EPS <= 0"]


def test_splits_y_acciones_en_base_de_hoy() -> None:
    points = [(D(2020, 2, 14), 612e6), (D(2021, 8, 20), 2_500e6), (D(2024, 6, 20), 24_600e6)]
    splits = detect_splits(points)
    assert [round(r) for _, r in splits] == [4, 10]
    assert shares_today_basis(points, D(2020, 6, 1)) == 612e6 * 40
    assert shares_today_basis(points, D(2025, 1, 1)) == 24_600e6
    assert shares_today_basis(points, D(2019, 1, 1)) is None


def test_fundamentales_historicos_solo_con_lo_publicado() -> None:
    annual = {
        1: {
            "net_income": {2019: Fact(D(2019, 12, 31), 100.0), 2020: Fact(D(2020, 12, 31), 120.0)},
            "revenue": {2019: Fact(D(2019, 12, 31), 1000.0), 2020: Fact(D(2020, 12, 31), 1100.0)},
            "operating_income": {2020: Fact(D(2020, 12, 31), 150.0)},
            "equity": {2020: Fact(D(2020, 12, 31), 600.0)},
            "cfo": {2020: Fact(D(2020, 12, 31), 160.0)},
            "capex": {2020: Fact(D(2020, 12, 31), 40.0)},
        }
    }
    shares = [(D(2021, 2, 1), 10.0)]
    # El 2020-12-31 + 90 dias = 2021-03-31: antes de esa fecha no se conoce el ejercicio 2020.
    assert historical_fundamentals("X", 1, D(2021, 3, 1), 200.0, annual, shares) is None
    f = historical_fundamentals("X", 1, D(2021, 4, 30), 200.0, annual, shares)
    assert f is not None
    assert f.market_cap == 2000.0 and f.trailing_pe == 2000.0 / 120.0
    assert abs((f.revenue_growth or 0) - 0.1) < 1e-9
    assert f.fcf_ttm == 120.0 and abs((f.operating_margin or 0) - 150 / 1100) < 1e-9


def test_metricas_de_grupo_e_intervalo() -> None:
    returns = [0.02, -0.01, 0.03, 0.01, 0.0, 0.02]
    spy = [0.01] * 6
    stats = group_stats("Top", returns, spy, [10] * 6)
    assert stats is not None and stats.months == 6
    low, high = bootstrap_ci([0.01] * 10)
    assert abs(low - 0.01) < 1e-12 and abs(high - 0.01) < 1e-12


def test_render_intel_y_bloqueos_del_screen() -> None:
    intel = {
        "since": "2026-11-04",
        "sec_ok": True,
        "news_ok": True,
        "tickers": {
            "NVDA": {
                "alerts": [
                    {
                        "form": "NT 10-Q",
                        "filed": "2026-12-04",
                        "items": [],
                        "severity": "critica",
                        "meaning": "aviso de atraso",
                        "url": "https://sec/x",
                        "blocking": True,
                    }
                ],
                "earnings_doc": {"form": "8-K 2.02", "filed": "2026-11-19", "url": "https://sec/ex991"},
                "news": [{"title": "Nvidia delays", "url": "u", "source": "Reuters", "published": "2026-12-04T21:10", "material": True}],
                "thesis": {"status": "REVISAR", "reasons": ["SEC NT 10-Q"], "motivo": "", "missing_motive": True},
            },
            "MSFT": {"alerts": [], "thesis": {"status": "INTACTA", "reasons": [], "motivo": "nube", "missing_motive": False}},
        },
    }
    text = "\n".join(intel_view.render_section(intel))
    assert "NT 10-Q" in text and "REVISAR" in text and "Reuters" in text
    assert intel_view.critical_lines(intel)[0].startswith("NVDA: SEC NT 10-Q")
    assert "8-K 2.02" in intel_view.earnings_doc_cell(intel, "NVDA")
    assert intel_view.earnings_doc_cell(intel, "MSFT") == "-"
    assert "tesis REVISAR" in intel_view.ticker_facts(intel, "NVDA")
    assert any("NVDA (2026-12-04)" in line for line in intel_view.review_block(intel))
    assert intel_view.missing_motives(intel) == ["NVDA"]
    assert intel_view.screen_blockers(intel["tickers"]["NVDA"]) == ["NT 10-Q 2026-12-04 (aviso de atraso)"]  # type: ignore[index]


def test_config_intel_por_defecto() -> None:
    cfg = IntelConfig()
    assert cfg.enabled and cfg.sec_lookback_days == 30 and cfg.thesis.eps_revision_risk_pct == -10.0


def test_revision_de_eps_solo_entra_con_el_interruptor() -> None:
    from swing.adapters.config_loader import load_strategy
    from swing.core.fundamentals import Fundamentals, eps_revision, score_fundamentals

    strategy = load_strategy(Path(__file__).resolve().parents[1] / "config" / "strategy.yaml")
    up = Fundamentals(ticker="X", as_of=D(2026, 12, 4), source="t", target_mean=120.0, eps_revision_next_year=0.10)
    down = Fundamentals(ticker="X", as_of=D(2026, 12, 4), source="t", target_mean=120.0, eps_revision_next_year=-0.10)
    assert eps_revision(up) == 0.10
    off = strategy.fundamentals
    assert score_fundamentals(up, 100.0, off).projections == score_fundamentals(down, 100.0, off).projections
    on = off.model_copy(update={"use_revisions": True})
    assert (score_fundamentals(up, 100.0, on).projections or 0) > (score_fundamentals(down, 100.0, on).projections or 0)


def test_deuda_neta_de_base_chica_no_alerta() -> None:
    spec = ThesisSpec(ticker="X", motivo="m")
    small = {"net_debt": 6e9, "net_debt_change": 5e9, "market_cap": 2.4e12}
    assert evaluate(spec, small, ThesisRules()).status == "INTACTA"
    big = {"net_debt": 6e9, "net_debt_change": 5e9, "market_cap": 50e9}
    assert evaluate(spec, big, ThesisRules()).status == "EN RIESGO"


def test_tesis_fcf_negativo_por_inversion_y_bancos() -> None:
    spec = ThesisSpec(ticker="X", motivo="m")
    rules = ThesisRules()
    capex = {"fcf_last_q": -1e9, "fcf_prior_q": -2e9, "cfo_last_q": 3e9, "cfo_prior_q": 2e9}
    nota = evaluate(spec, capex, rules)
    assert nota.status == "INTACTA" and "por inversion" in nota.reasons[0]
    quema = evaluate(spec, {**capex, "cfo_last_q": -1e8}, rules)
    assert quema.status == "EN RIESGO" and "caja operativa negativa" in quema.reasons[0]
    banco = evaluate(spec, {"fcf_last_q": -1e9, "fcf_prior_q": -2e9, "industry": "Banks - Regional"}, rules)
    assert banco.status == "INTACTA" and not banco.reasons


def test_noticias_exigen_que_el_titular_nombre_a_la_empresa() -> None:
    from swing.core.news import Headline, mentions, select

    assert mentions("Nvidia shares fall on delayed 10-Q", "NVDA", "NVIDIA Corporation")
    assert mentions("NVDA stock drops", "NVDA", "NVIDIA Corporation")
    assert mentions("Micron beats estimates", "MU", "Micron Technology, Inc.")
    assert not mentions("Stocks rally as Fed pauses", "NVDA", "NVIDIA Corporation")
    assert not mentions("Mumbai market update", "MU", "Micron Technology, Inc.")
    # una primera palabra generica no basta
    assert not mentions("American stocks slip", "AMT", "American Tower Corporation")
    items = [Headline("Stocks rally as Fed pauses", "X", None, ""), Headline("Micron raises guidance", "X", None, "")]
    assert [h.title for h in select(items, limit=5, about=("MU", "Micron Technology, Inc."))] == ["Micron raises guidance"]
