"""Analisis de cartera (``core/analysis.py``): valuacion y hallazgos.

El analisis es el corazon del objetivo: valuar las posiciones del reporte con el
P/L separado en efecto precio y efecto FX, y comparar el resultado contra los
mismos topes que el motor. La identidad de la descomposicion (P/L = precio + FX)
es lo primero que se fija: si no cierra, la atribucion miente.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from pathlib import Path

import pytest

from swing.adapters.config_loader import load_strategy, load_themes
from swing.core.analysis import Market, Quote, analyze
from swing.core.calendar import SessionCalendar
from swing.core.report import CashOp, OpenLot, PositionReport

CONFIG_DIR = Path(__file__).resolve().parents[1] / "config"
STRATEGY = load_strategy(CONFIG_DIR / "strategy.yaml")
THEMES = load_themes(CONFIG_DIR / "themes.yaml").themes
CALENDAR = SessionCalendar.us()
TODAY = dt.date(2026, 10, 7)
DPI = 90_000.0


def make_report(
    *,
    lots: tuple[OpenLot, ...],
    cash: tuple[CashOp, ...] = (),
    balance: float = 0.0,
    closed: tuple = (),
) -> PositionReport:
    return PositionReport(
        account="123",
        generated_at=dt.datetime(2026, 10, 7, 22, 0),
        closed=closed,
        cash=cash,
        lots=lots,
        open_value_clp=sum(lot.value_clp for lot in lots),
        open_profit_clp=sum(lot.profit_clp for lot in lots),
        realized_clp=0.0,
        cash_balance_clp=balance,
    )


def lot(
    ticker: str,
    *,
    volume: float = 10.0,
    value_clp: float = 990_000.0,
    profit_clp: float = 90_000.0,
    open_price: float = 100.0,
    open_date: dt.date = dt.date(2026, 8, 1),
    price_usd: float = 110.0,
    stop_usd: float | None = None,
) -> OpenLot:
    return OpenLot(
        ticker=ticker,
        name="Empresa",
        position_id="",
        volume=volume,
        value_clp=value_clp,
        price_usd=price_usd,
        open_price_usd=open_price,
        open_date=open_date,
        stop_usd=stop_usd,
        profit_clp=profit_clp,
    )


@dataclass(frozen=True, slots=True)
class Scenario:
    """Un escenario del reporte: posiciones abiertas y caja."""

    lots: tuple[OpenLot, ...]
    balance: float = 0.0


def run(escenario: Scenario, market: Market, themes=THEMES):
    report = make_report(lots=escenario.lots, balance=escenario.balance)
    return analyze(report, market, STRATEGY, themes)


def test_valuacion_separa_efecto_precio_y_fx() -> None:
    """P/L = efecto precio + efecto FX, con el FX implicito de apertura.

    Costo 900.000 CLP (10 x 100 USD x 900). Precio hoy 110 y FX 1000:
    valor 1.100.000, P/L 200.000. De precio: 10 x (110 - 100) x 900 = 90.000.
    De FX: 10 x 110 x (1000 - 900) = 110.000.
    """
    escenario = Scenario(lots=(lot("AAA"),))
    market = Market(today=TODAY, fx=1000.0, fx_source="tax", quotes={"AAA": Quote(110.0, "provider", None, False)})
    analysis = run(escenario, market)

    view = analysis.positions[0]
    assert view.value_clp == pytest.approx(1_100_000.0)
    assert view.cost_clp == pytest.approx(900_000.0)
    assert view.pl_clp == pytest.approx(200_000.0)
    assert view.price_effect_clp == pytest.approx(90_000.0)
    assert view.fx_effect_clp == pytest.approx(110_000.0)
    assert view.pl_clp == pytest.approx(view.price_effect_clp + view.fx_effect_clp)
    assert analysis.price_effect_clp == pytest.approx(90_000.0)
    assert analysis.fx_effect_clp == pytest.approx(110_000.0)
    assert analysis.unrealized_clp == pytest.approx(200_000.0)
    assert analysis.equity_clp == pytest.approx(1_100_000.0)
    assert view.weight_pct == pytest.approx(100.0)


def test_offline_usa_fx_implicito_y_cae_al_precio_del_reporte() -> None:
    escenario = Scenario(lots=(lot("AAA", price_usd=110.0),))
    market = Market(today=TODAY, fx=None, fx_source="")
    analysis = run(escenario, market)

    assert analysis.mode == "live"  # el modo lo pone la foto de mercado
    assert analysis.fx == pytest.approx(900.0)
    assert analysis.fx_source == "implicito del reporte"
    view = analysis.positions[0]
    assert view.price_source == "reporte"
    assert view.value_clp == pytest.approx(990_000.0)
