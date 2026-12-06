"""Seguimiento del screen contra la canasta de control (todo lo que paso los filtros ese dia, sin ordenar)."""

from __future__ import annotations

import datetime as dt

import pytest

from swing.core import screen_journal
from swing.core.discovery import DiscoveredCandidate


def _candidate(ticker: str) -> DiscoveredCandidate:
    return DiscoveredCandidate(
        ticker=ticker, theme="t", close=100.0, momentum=1.0, rs_percentile=50.0, adv_usd=1e8, atr_pct=2.0, composite=80.0
    )


def _series(start: dt.date, daily: float, days: int = 40) -> dict[dt.date, float]:
    out: dict[dt.date, float] = {}
    day, price = start, 100.0
    while len(out) < days:
        if day.weekday() < 5:
            out[day] = price
            price *= 1.0 + daily
        day += dt.timedelta(days=1)
    return out


def test_control_mide_lo_que_agrega_el_orden() -> None:
    day = dt.date(2026, 1, 5)
    entries = screen_journal.make_entries(
        day,
        [_candidate("WIN")],
        extras={"WIN": {"factors": {"accruals": 0.9}}},
        control=["WIN", "LOSE", "FLAT"],
        mode="factores",
    )
    assert entries[0]["factors"] == {"accruals": 0.9} and entries[0]["mode"] == "factores"
    assert entries[-1]["kind"] == "control" and entries[-1]["tickers"] == ["FLAT", "LOSE", "WIN"]
    prices = {
        "WIN": _series(day, 0.01),
        "LOSE": _series(day, -0.01),
        "FLAT": _series(day, 0.0),
        "SPY": _series(day, 0.0),
    }
    today = dt.date(2026, 6, 1)
    groups = {g.group: g for g in screen_journal.outcomes_vs_control(entries, prices, horizons=[20], today=today)}
    top = groups["top del screen"].summaries[0]
    control = groups["pasan los filtros (sin ordenar)"].summaries[0]
    diff = groups["top - filtros"].summaries[0]
    assert top.mean_return == pytest.approx(1.01**20 - 1.0)
    assert control.mean_return == pytest.approx(((1.01**20 - 1.0) + (0.99**20 - 1.0)) / 3.0)
    assert diff.mean_excess == pytest.approx(top.mean_return - control.mean_return)
    assert diff.beat_share == 1.0
    # la linea de control no cuenta como candidato en el resumen general
    assert screen_journal.outcomes(entries, prices, horizons=[20], today=today)[0].picks == 1
