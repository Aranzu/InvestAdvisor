"""Review v11: ordenes por regla (R10 y R4b) e informe."""

from __future__ import annotations

import datetime as dt
from dataclasses import replace

import pytest

from swing.adapters.config_loader import load_v11
from swing.core import v11
from swing.core.review import (
    RULE_STOP,
    RULE_WEIGHT,
    Order,
    build_orders,
    coverage_gaps,
    parse_notes,
    render_review,
)
from swing.core.stats import PositionStats, render_stats_summary
from tests.test_stats_core import _report
from tests.test_v11 import LOGIC_RULES

TODAY = dt.date(2026, 11, 13)


def _positions() -> list[dict[str, object]]:
    return [
        # AAA: el cierre (84) queda bajo su stop duro (85 = 100 - 15 %).
        {"ticker": "AAA", "price": 84.0, "entry": 100.0, "atr_pct": 5.0, "weight_equity_pct": 5.0, "value_clp": 500.0},
        # BBB: pesa 14 % (sobre el 12 %) y su precio esta lejos del stop.
        {"ticker": "BBB", "price": 50.0, "entry": 50.0, "atr_pct": 4.0, "weight_equity_pct": 14.0, "value_clp": 1400.0},
        # CCC: sana.
        {"ticker": "CCC", "price": 20.0, "entry": 20.0, "atr_pct": 3.0, "weight_equity_pct": 6.0, "value_clp": 600.0},
    ]


def _cfg() -> v11.V11Config:  # type: ignore[name-defined]
    cfg = load_v11()
    assert cfg is not None
    return cfg.model_copy(update=LOGIC_RULES)  # escenarios con stop de 3 x ATR


def _evaluated() -> dict[str, object]:
    cfg = _cfg()
    first = v11.evaluate(
        [{**p, "price": p["entry"]} for p in _positions()],  # ancla en la entrada
        cfg=cfg,
        today=TODAY - dt.timedelta(days=1),
        ledger={},
        factor_tickers=[],
        cash_pct=1.0,
        drawdown_pct=-1.0,
    )
    # Segunda corrida con ledger previo: los tickers se anclan a su entrada real, no al precio de hoy.
    ledger = {k: dict(v, anchor="entry") for k, v in first["ledger"].items()}
    return v11.evaluate(  # type: ignore[no-any-return]
        _positions(),
        cfg=cfg,
        today=TODAY,
        ledger=ledger,
        factor_tickers=[],
        cash_pct=1.0,
        drawdown_pct=-1.0,
    )


def _rows() -> tuple[PositionStats, ...]:
    return tuple(
        PositionStats(
            ticker=p["ticker"],  # type: ignore[arg-type]
            context={
                "volume": 10.0,
                "value_clp": p["value_clp"],
                "earnings_sessions": 3 if p["ticker"] == "AAA" else None,
            },
            fields={},
        )
        for p in _positions()
    )


def test_stop_duro_tocado_vende_todo_y_manda_sobre_el_peso() -> None:
    result = _evaluated()
    orders = build_orders(result["positions"], _rows())  # type: ignore[arg-type]
    by = {o.ticker: o for o in orders}
    assert set(by) == {"AAA", "BBB"}
    assert by["AAA"].pct == 1.0
    assert by["AAA"].rule == RULE_STOP
    assert by["AAA"].shares == pytest.approx(10.0)
    assert by["AAA"].action == "VENDER 100 %"


def test_sobrepeso_recorta_hasta_el_peso_de_recorte() -> None:
    orders = build_orders(_evaluated()["positions"], _rows())  # type: ignore[arg-type]
    bbb = next(o for o in orders if o.ticker == "BBB")
    assert bbb.rule == RULE_WEIGHT
    assert bbb.pct == pytest.approx((14.0 - 10.0) / 14.0)
    assert bbb.shares == pytest.approx(10.0 * bbb.pct)
    assert bbb.action.startswith("RECORTAR")


def test_una_posicion_sana_no_genera_orden() -> None:
    orders = build_orders(_evaluated()["positions"], _rows())  # type: ignore[arg-type]
    assert "CCC" not in {o.ticker for o in orders}


def _report_with_v11() -> object:
    base = _report(_rows())
    return replace(base, compliance={"v11": {k: v for k, v in _evaluated().items() if k not in {"ledger", "closed"}}})


def test_el_informe_trae_las_secciones_y_las_ordenes() -> None:
    report = _report_with_v11()
    orders = build_orders(report.compliance["v11"]["positions"], report.rows)  # type: ignore[attr-defined]
    text = render_review(report, orders, analyst_notes=NOTES)  # type: ignore[arg-type]
    for heading in (
        "# Review de cartera",
        "## 1. Contexto de mercado",
        "## 2. Hechos relevantes",
        "## 3. Recomendacion por accion",
        "## 4. Conclusion y proximos pasos",
        "## Anexo A. Panel v11",
        "## Anexo B. Alertas",
    ):
        assert heading in text
    assert text.index("## 1. Contexto") < text.index("## 3. Recomendacion") < text.index("## Anexo A")
    assert "Fed en pausa" in text
    assert "AAA recorta guia" in text
    # La regla manda sobre la recomendacion del validador en la tabla.
    assert "| AAA | **VENDER 100 %** (REGLA R10)" in text
    assert "| CCC | MANTENER (JUICIO, conviccion 6)" in text
    assert "### CCC - MANTENER (JUICIO, conviccion 6)" in text
    assert "Catalizadores:** resultados en marzo" in text
    assert "_Sin argumento ni catalizadores del validador para este ticker._" in text  # BBB
    assert "Reducir factor via aportes" in text
    assert "REGLA: R10 stop duro tocado" in text
    assert "Resultados en <= 5 sesiones" in text
    assert "## Anexo. Otra cosa" in text
    assert "sin validar" in text


NOTES = """_Datos analizados al 2026-11-13._

## Contexto de mercado
Fed en pausa.

## Hechos relevantes
- AAA recorta guia.

## Por accion
### AAA - VENDER
**Recomendacion:** VENDER (REGLA R10)
### CCC
**Recomendacion:** MANTENER (JUICIO, conviccion 6)
**Argumento:** tesis intacta.
**Catalizadores:** resultados en marzo.

## Conclusion y proximos pasos
1. Reducir factor via aportes.

## Otra cosa
texto suelto
"""


def test_parse_notes_reparte_secciones_y_tickers() -> None:
    notes = parse_notes(NOTES, ["AAA", "BBB", "CCC"])
    assert notes.preamble.startswith("_Datos analizados")
    assert notes.sections["market"] == "Fed en pausa."
    assert set(notes.tickers) == {"AAA", "CCC"}
    assert notes.recommendation("CCC") == "MANTENER (JUICIO, conviccion 6)"
    assert notes.recommendation("BBB") is None
    assert notes.extra == [("Otra cosa", "texto suelto")]


def test_sin_analisis_el_informe_pide_el_proceso_completo() -> None:
    report = _report_with_v11()
    text = render_review(report, [])  # type: ignore[arg-type]
    assert "pide `review` a Claude Code" in text
    assert "Sin ordenes por regla." in text


def test_el_tipo_de_stop_se_declara() -> None:
    report = _report_with_v11()
    assert "orden real en XTB" in render_review(report, [], stop_kind="orden")  # type: ignore[arg-type]
    assert "alerta de precio" in render_review(report, [])  # type: ignore[arg-type]


def test_el_resumen_del_stats_incluye_el_panel_v11() -> None:
    text = render_stats_summary(_report_with_v11())  # type: ignore[arg-type]
    assert "## Panel v11" in text
    assert "STOP_DURO_TOCADO" in text
    assert "SOBRE_PESO" in text


def test_order_describe_su_fraccion() -> None:
    order = Order("X", 0.28, 3.0, 10.0, 8.0, RULE_WEIGHT, "detalle")
    assert order.action == "RECORTAR 28 %"


def test_cobertura_detecta_tickers_y_fuentes_faltantes() -> None:
    gaps = coverage_gaps(parse_notes(NOTES, ["AAA", "BBB", "CCC"]), ["AAA", "BBB", "CCC"])
    assert "BBB: sin bloque de analisis" in gaps
    assert any(g.startswith("CCC: falta") and "fuente PRIMARIA" in g for g in gaps)
    full = NOTES.replace("**Argumento:** tesis intacta.", "**Argumento:** tesis intacta (8-K, PRIMARIA).")
    full += "\n### BBB\n**Recomendacion:** MANTENER\n**Argumento:** 10-Q PRIMARIA.\n**Catalizadores:** marzo.\n"
    full = full.replace(
        "**Recomendacion:** VENDER (REGLA R10)",
        "**Recomendacion:** VENDER (REGLA R10)\n**Argumento:** 8-K PRIMARIA.\n**Catalizadores:** ninguno.",
    )
    assert coverage_gaps(parse_notes(full, ["AAA", "BBB", "CCC"]), ["AAA", "BBB", "CCC"]) == []


def test_el_informe_marca_la_cobertura_incompleta() -> None:
    report = _report_with_v11()
    text = render_review(report, [], analyst_notes=NOTES)  # type: ignore[arg-type]
    assert "Cobertura incompleta del validador" in text
    assert "BBB: sin bloque de analisis" in text


def test_purchase_deviations_flags_blocked_purchases() -> None:
    from swing.core.review import purchase_deviations

    purchases = [
        ("ANT", dt.date(2026, 11, 19), 3_000_000.0),
        ("ANT", dt.date(2026, 11, 19), 3_500_000.0),
        ("OLD", dt.date(2026, 11, 10), 1_000_000.0),
    ]
    blocked = purchase_deviations(purchases, since=dt.date(2026, 11, 16), blocks=["SPY bajo su SMA200"])
    assert len(blocked) == 1
    assert "ANT" in blocked[0] and "6,500,000" in blocked[0] and "DESVIO" in blocked[0]
    free = purchase_deviations(purchases, since=dt.date(2026, 11, 16), blocks=[])
    assert "DESVIO" not in free[0] and "R9" not in free[0]
    again = purchase_deviations(
        [*purchases, ("ANT", dt.date(2026, 11, 20), 1.0)], since=dt.date(2026, 11, 16), blocks=[]
    )
    assert "R9" in again[1]
    # Una posicion anterior ya cerrada no convierte la compra nueva en promedio.
    closed = purchase_deviations(
        [("ANT", dt.date(2026, 11, 1), 1.0), ("ANT", dt.date(2026, 11, 20), 1.0)],
        since=dt.date(2026, 11, 16),
        blocks=[],
        holdings=[("ANT", dt.date(2026, 11, 1), dt.date(2026, 11, 5)), ("ANT", dt.date(2026, 11, 20), None)],
    )
    assert "R9" not in closed[0]


def test_compras_del_nucleo_no_son_desvio_y_el_bolsillo_libre_las_absorbe() -> None:
    from swing.core.review import purchase_deviations

    since, blocks = dt.date(2026, 11, 16), ["perdida en estres 39.4% > 30%"]
    purchases = [
        ("CSPX.UK", dt.date(2026, 11, 23), 5_000_000.0),  # nucleo: nunca es desvio
        ("AAA", dt.date(2026, 11, 24), 900_000.0),  # cabe en el bolsillo (3 % de 40 M = 1,2 M)
        ("BBB", dt.date(2026, 11, 25), 800_000.0),  # lo supera
    ]
    lines = purchase_deviations(
        purchases, since=since, blocks=blocks, exempt={"CSPX.UK"}, equity_clp=40_000_000.0, pocket_pct=3.0
    )
    assert not any("CSPX" in line for line in lines)
    assert "bolsillo libre" in lines[0] and "DESVIO" not in lines[0]
    assert "DESVIO" in lines[1]


def test_alarma_vencida_pide_veredicto_escrito() -> None:
    full = NOTES.replace("**Argumento:** tesis intacta.", "**Argumento:** tesis intacta (8-K, PRIMARIA).")
    full += "\n### BBB\n**Recomendacion:** MANTENER\n**Argumento:** 10-Q PRIMARIA.\n**Catalizadores:** marzo.\n"
    full = full.replace(
        "**Recomendacion:** VENDER (REGLA R10)",
        "**Recomendacion:** VENDER (REGLA R10)\n**Argumento:** 8-K PRIMARIA.\n**Catalizadores:** ninguno.",
    )
    # BBB con la alarma vencida necesita ademas un veredicto de tesis escrito
    notes = parse_notes(full, ["AAA", "BBB", "CCC"])
    assert notes.has_verdict("CCC") and not notes.has_verdict("BBB")
    gaps = coverage_gaps(notes, ["AAA", "BBB", "CCC"], overdue=["BBB"])
    assert len(gaps) == 1 and gaps[0].startswith("BBB")
    con_veredicto = full.replace("**Argumento:** 10-Q PRIMARIA.", "**Argumento:** 10-Q PRIMARIA; veredicto: tesis intacta.")
    assert coverage_gaps(parse_notes(con_veredicto, ["AAA", "BBB", "CCC"]), ["AAA", "BBB", "CCC"], overdue=["BBB"]) == []
