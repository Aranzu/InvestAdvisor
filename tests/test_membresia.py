"""Membresia historica, empresas recuperadas, dividendos y financieras."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from swing.adapters.dividends import DividendsCache, total_return_index
from swing.adapters.universe import _changes_from_html
from swing.core.factores import PriceView, is_balance_sheet_financial, snapshot
from swing.core.membership import Change, members_on, same_company, sector_from_sic
from swing.core.models import FactorScreenConfig
from swing.services.factor_lab import risk_gates

D = dt.date


def test_membresia_deshace_los_cambios_hacia_atras() -> None:
    current = {"sp500": {"NEW": D(2020, 6, 1), "OLD": None, "LATE": D(2026, 9, 1)}, "sp400": {"MID": None}}
    changes = [
        Change(D(2020, 6, 1), "sp500", added="NEW", removed="GONE", removed_name="Gone Corp"),
        Change(D(2018, 1, 1), "sp400", added="MID", removed="DEMOTED"),
    ]
    before = members_on(D(2017, 12, 31), current, changes)
    assert before == {"OLD": "sp500", "GONE": "sp500", "DEMOTED": "sp400"}
    after = members_on(D(2021, 1, 1), current, changes)
    assert set(after) == {"NEW", "OLD", "MID"}  # LATE entro despues (solo por su fecha de ingreso)


def test_mismo_nombre_y_sector_por_sic() -> None:
    assert same_company("Tanger Factory Outlet Centers", ["Tanger Inc."])
    assert same_company("99 Cents Only Stores", ["99 CENTS ONLY STORES LLC"])
    assert not same_company("American Airlines Group", ["American Express Co"])
    assert not same_company("Staples Inc.", ["Splash Beverage Group"])
    assert sector_from_sic(3674) == "Information Technology"
    assert sector_from_sic(6022) == "Financials"
    assert sector_from_sic(2834) == "Health Care"


def test_tabla_de_cambios_de_wikipedia() -> None:
    html = """<table><thead>
    <tr><th rowspan=2>Effective Date</th><th colspan=2>Added</th><th colspan=2>Removed</th><th rowspan=2>Reason</th></tr>
    <tr><th>Ticker</th><th>Security</th><th>Ticker</th><th>Security</th></tr></thead><tbody>
    <tr><td>August 5, 2026</td><td>FERG</td><td>Ferguson</td><td>EA</td><td>Electronic Arts</td><td>x[5]</td></tr>
    <tr><td>June 30, 2026</td><td></td><td></td><td>BRK.B</td><td>Berkshire</td><td>y</td></tr>
    </tbody></table>"""
    rows = _changes_from_html("sp500", html)
    assert rows[0] == Change(D(2026, 8, 5), "sp500", "FERG", "Ferguson", "EA", "Electronic Arts")
    assert rows[1].added == "" and rows[1].removed == "BRK-B"


def test_retorno_total_reinvierte_dividendos(tmp_path: Path) -> None:
    dates = [D(2026, 1, 5), D(2026, 1, 6), D(2026, 1, 7)]
    index = total_return_index(dates, [100.0, 99.0, 99.0], [(D(2026, 1, 6), 1.0)])
    assert index == pytest.approx([100.0, 100.0, 100.0])  # cae lo que paga: el retorno total no cambia
    calls: list[str] = []

    def fetch(symbol: str) -> list[tuple[dt.date, float]] | None:
        calls.append(symbol)
        return [(D(2025, 3, 1), 0.5)]

    cache = DividendsCache(tmp_path, fetcher=fetch)
    assert cache.get("BRK.B") == [(D(2025, 3, 1), 0.5)]
    assert DividendsCache(tmp_path, offline=True).get("BRK.B") == [(D(2025, 3, 1), 0.5)]
    assert DividendsCache(tmp_path, offline=True).get("NADA") is None
    assert calls == ["BRK-B"]


def test_bancos_y_aseguradoras_sin_factores_de_caja() -> None:
    from tests.test_factores import _data

    assert is_balance_sheet_financial("Regional Banks") and not is_balance_sheet_financial("Insurance Brokers")
    view = PriceView(close=50.0, close_21=48.0, close_252=40.0, high_252=55.0, sma50=47.0, vol_60=0.3)
    factors, base = snapshot(_data(), 1, D(2023, 6, 1), view, financial=True)
    assert factors["accruals"] is None and factors["fcf_yield"] is None and factors["roic"] is None
    assert factors["book_yield"] == pytest.approx(1.0)  # patrimonio 5.000 / capitalizacion 5.000
    cfg = FactorScreenConfig(require_above_sma200=False, min_adv_usd=0, min_market_cap=0)
    loss = {**base, "net_income": -1.0, "operating_income": None, "fcf": None}
    assert risk_gates({**base, "operating_income": None, "fcf": None}, view, None, 1e9, cfg)
    assert not risk_gates(loss, view, None, 1e9, cfg)
