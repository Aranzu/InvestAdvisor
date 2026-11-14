"""Review v11: ordenes por regla (R10 y R4b) e informe."""

from __future__ import annotations

import datetime as dt
from dataclasses import replace

import pytest

from swing.adapters.config_loader import load_v11
from swing.core import v11
from swing.core.review import RULE_STOP, RULE_WEIGHT, Order, build_orders, render_review
from swing.core.stats import PositionStats, render_stats_summary
from tests.test_stats_core import _report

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
    return cfg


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
    text = render_review(report, orders, analyst_notes="**AAA:** mantener con vigilancia.")  # type: ignore[arg-type]
    for heading in ("# Review de cartera v11", "## 1. Veredicto", "## 2. Ordenes", "## 3. Panel v11", "## 4. Alertas"):
        assert heading in text
    assert "### Analisis del validador (Claude Code)" in text
    assert "mantener con vigilancia" in text
    assert "| AAA | VENDER 100 %" in text
    assert "REGLA: R10 stop duro tocado" in text
    assert "Earnings en <= 5 sesiones: AAA (3)" in text
    assert "sin validar" in text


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
