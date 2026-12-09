"""Diario de decisiones: fotos por dia y resultado aproximado."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from swing.core import journal
from swing.services.journal import load_journal, save_journal

D0 = dt.date(2026, 11, 16)  # lunes


def _row(ticker: str, price: float, stop: float) -> dict[str, object]:
    return {"ticker": ticker, "price": price, "hard_stop": stop, "status": "OK", "weight_equity_pct": 5.0}


def test_una_foto_por_posicion_con_su_orden() -> None:
    entries = journal.make_entries(D0, [_row("AAA", 100.0, 85.0), _row("BBB", 50.0, 40.0)], {"BBB": "STOP_BREACH"})
    assert [e["ticker"] for e in entries] == ["AAA", "BBB"]
    assert entries[1]["order"] == "STOP_BREACH"
    assert entries[0]["order"] is None


def test_repetir_el_dia_reemplaza_la_foto() -> None:
    first = journal.make_entries(D0, [_row("AAA", 100.0, 85.0)], {})
    again = journal.make_entries(D0, [_row("AAA", 101.0, 85.0)], {})
    merged = journal.merge(first, again)
    assert len(merged) == 1
    assert merged[0]["price"] == 101.0


def test_resultado_desde_la_recomendacion() -> None:
    entries = journal.make_entries(D0, [_row("AAA", 100.0, 85.0), _row("BBB", 50.0, 40.0)], {})
    today = D0 + dt.timedelta(days=10)
    out = journal.outcomes(entries, {"AAA": 110.0, "BBB": 39.0}, today)
    by = {o["ticker"]: o for o in out}
    assert by["AAA"]["ret_pct"] == pytest.approx(10.0)
    assert by["AAA"]["below_stop"] is False
    assert by["BBB"]["below_stop"] is True


def test_una_foto_reciente_no_se_evalua() -> None:
    entries = journal.make_entries(D0, [_row("AAA", 100.0, 85.0)], {})
    assert journal.outcomes(entries, {"AAA": 120.0}, D0 + dt.timedelta(days=2)) == []


def test_ida_y_vuelta_a_disco(tmp_path: Path) -> None:
    path = tmp_path / "diario.jsonl"
    entries = journal.make_entries(D0, [_row("AAA", 100.0, 85.0)], {})
    save_journal(path, entries)
    assert load_journal(path) == entries
    assert load_journal(tmp_path / "no_existe.jsonl") == []


def test_diario_agrupado_contra_spy() -> None:
    import datetime as dt

    from swing.core import journal

    entries = [
        {"date": "2026-11-02", "ticker": "AAA", "price": 100.0, "hard_stop": 80.0, "order": None},
        {"date": "2026-11-02", "ticker": "BBB", "price": 100.0, "hard_stop": 95.0, "order": "R10"},
    ]
    spy = {dt.date(2026, 11, 2): 500.0, dt.date(2026, 11, 20): 510.0}
    items = journal.outcomes(entries, {"AAA": 110.0, "BBB": 90.0}, dt.date(2026, 11, 20), benchmark=spy)
    assert [round(i["spy_pct"], 6) for i in items] == [2.0, 2.0]
    lines = journal.summary_lines(items)
    assert lines[0].startswith("**Total:** 2 fotos, retorno medio +0.0 %, vs SPY -2.0 pp (le gana en 50 %)")
    assert "1 bajo el stop" in lines[0]
    assert any(line.startswith("**Con orden del motor:** 1 fotos") for line in lines)
    assert any(line.startswith("AAA:") and "(SPY +2.0 %)" in line for line in lines)
