"""Modulos de ``swing validar`` y del screen por factores: universo historico, cartera, estres, XBRL y tesis."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from swing.services import cartera_backtest as cb
from swing.services.universo_historico import HistoricalUniverse


def _write_bars(folder: Path, ticker: str, dates: pd.DatetimeIndex, close: np.ndarray) -> None:
    frame = pd.DataFrame(
        {
            "date": dates.strftime("%Y-%m-%d"),
            "open": close,
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": 1e6,
        }
    )
    frame.to_csv(folder / f"{ticker}.csv", index=False)


@pytest.fixture
def bars_dir(tmp_path: Path) -> Path:
    folder = tmp_path / "bars"
    folder.mkdir()
    dates = pd.bdate_range("2019-01-01", periods=700)
    steps = np.arange(700)
    _write_bars(folder, "SPY", dates, 100.0 * 1.0003**steps)
    _write_bars(folder, "UP", dates, 50.0 * 1.0012**steps)  # mejor momentum
    _write_bars(folder, "MID", dates, 50.0 * 1.0006**steps)
    _write_bars(folder, "LOW", dates, 50.0 * 0.9999**steps)
    return folder


def _universe(months: list[dt.date], members: list[set[str]]) -> HistoricalUniverse:
    return HistoricalUniverse(months=months, active=[frozenset(m) for m in members], recovered=["MID"], lost=["GONE"])


def test_universo_historico_mascara_y_copia() -> None:
    months = [dt.date(2020, 1, 31), dt.date(2020, 2, 28)]
    universe = _universe(months, [{"UP", "GONE"}, {"UP", "MID"}])
    assert universe.tickers == ["MID", "UP"]  # GONE salio sin precios: fuera
    assert universe.is_member("UP", dt.date(2020, 2, 10)) and not universe.is_member("MID", dt.date(2020, 2, 10))
    assert universe.is_member("MID", dt.date(2020, 3, 5))
    mask = universe.mask(pd.DatetimeIndex(["2020-01-15", "2020-02-15", "2020-03-02"]), ["UP", "MID"])
    assert mask.tolist() == [[True, False], [True, False], [True, True]]
    again = HistoricalUniverse.from_dict(universe.to_dict())
    assert again.active == universe.active and again.lost == ["GONE"]
    assert "1 salieron del indice" in universe.note()


def test_cartera_costos_dividendos_y_membresia(bars_dir: Path) -> None:
    variant = cb.Variant("t", 0.01, 3, 0.5, 1.0, "none")
    data = cb.load(bars_dir, ["UP", "MID", "LOW"], lambda t: [] if t == "SPY" else None)
    ind = cb.indicators(data)
    plain = cb.simulate(data, ind, variant)
    costly = cb.simulate(data, ind, variant, cost=0.01)
    assert costly.iloc[-1] < plain.iloc[-1]
    nobody = np.zeros(data["close"].shape, dtype=bool)
    idle = cb.simulate(data, ind, variant, member=nobody)
    years = (idle.index[-1] - idle.index[0]).days / 365.25
    assert idle.iloc[-1] / idle.iloc[0] == pytest.approx((1 + cb.CASH_YIELD) ** years, rel=0.02)  # solo caja
    paid = cb.load(bars_dir, ["UP", "MID", "LOW"], lambda t: [(dt.date(2020, 6, 1), 1.0)] if t != "SPY" else [])
    with_div = cb.simulate(paid, cb.indicators(paid), variant)
    assert with_div.iloc[-1] > plain.iloc[-1]


def test_cartera_informe(bars_dir: Path) -> None:
    months = [d.date() for d in pd.date_range("2019-01-31", periods=34, freq="ME")]
    universe = _universe(months, [{"UP", "MID", "LOW"}] * len(months))
    text = cb.run(bars_dir, universe, lambda t: [])
    assert "Caida 2008-09 %" in text and "Referencia: adoptada sin costos" in text
    assert "indice de HOY" in text and "Universo point-in-time" in text


def test_estres_usa_el_universo(bars_dir: Path, tmp_path: Path) -> None:
    from swing.services.estres_calibracion import run

    factors = tmp_path / "factors.yaml"
    factors.write_text("factors:\n  ia_ampliada:\n    tickers: [UP]\n", encoding="utf-8")
    months = [d.date() for d in pd.date_range("2019-01-31", periods=34, freq="ME")]
    text = run(bars_dir, factors, _universe(months, [{"UP", "MID", "LOW"}] * len(months)))
    assert "Resto (miembros S&P 500/400 de cada mes)" in text
    assert "Resto del cache" in run(bars_dir, factors)


class _FakeSec:
    """Tablas XBRL minimas: ingresos trimestrales de una empresa, uno informado en miles."""

    def frame(self, taxonomy: str, concept: str, unit: str, period: str, *, today: dt.date) -> list[dict[str, Any]]:
        if concept != "Revenues" or not period.startswith("CY2024Q") or period.endswith("I"):
            return []
        q = int(period[-1])
        if q == 4:
            return []
        end = {1: "2024-03-31", 2: "2024-06-30", 3: "2024-09-30"}[q]
        value = 100e6 if q != 2 else 100e3  # el segundo trimestre informado en miles
        return [{"cik": 7, "end": end, "val": value}]


def test_xbrl_carga_y_corrige_trimestres() -> None:
    from swing.services import xbrl_data

    sec: Any = _FakeSec()
    extra = {"cik": 7, "end": "2023-12-31", "val": 100e6}
    original = _FakeSec.frame

    def frame(self: _FakeSec, taxonomy: str, concept: str, unit: str, period: str, *, today: dt.date) -> list[dict[str, Any]]:
        if concept == "Revenues" and period == "CY2023Q4":
            return [extra]
        return original(self, taxonomy, concept, unit, period, today=today)

    _FakeSec.frame = frame  # type: ignore[method-assign]
    try:
        data, missing = xbrl_data.load(sec, 2023, dt.date(2025, 1, 15), lambda _m: None)
    finally:
        _FakeSec.frame = original  # type: ignore[method-assign]
    assert missing == 0
    revenue = {f.end: f.value for f in data.quarterly[7]["revenue"]}
    assert revenue[dt.date(2024, 6, 30)] == pytest.approx(100e6)


def test_tesis_del_screen_y_avisos() -> None:
    from swing.services.factor_screen import FactorView, draft_thesis

    view = FactorView(
        ticker="ABC",
        sector="Industrials",
        industry="Machinery",
        score=80.0,
        blocks={},
        factors={},
        percentiles={"accruals": 0.9, "mom_12_1": 0.1},
        base={"ey": 0.06, "operating_margin": 0.2},
        fair=(90.0, 100.0, 120.0),
        growth_implied=0.03,
        warnings=["utilidad neta: no cuadra"],
    )
    text, invalidates = draft_thesis(view, {"accruals": 2.0, "mom_12_1": 1.0}, 95.0)
    assert text.startswith("ABC (Machinery)") and "Punto debil" in text
    assert any("margen operativo" in item for item in invalidates)
    assert view.to_dict()["warnings"] == ["utilidad neta: no cuadra"]
