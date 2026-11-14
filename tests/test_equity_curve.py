"""Curva de patrimonio ajustada por aportes (``core.equity_curve``)."""

from __future__ import annotations

import datetime as dt

import pytest

from swing.adapters.config_loader import load_v11
from swing.core.equity_curve import build_curve
from swing.core.market import Bar, PriceSeries
from swing.core.models import V11Config
from swing.core.report import CashOp, OpenLot


def _cfg() -> V11Config:
    cfg = load_v11()
    assert cfg is not None
    return cfg


def _op(day: dt.date, kind: str, amount: float) -> CashOp:
    return CashOp(
        kind=kind, when=dt.datetime.combine(day, dt.time()), amount_clp=amount, ticker="", position_id="", comment=""
    )


def _lot(day: dt.date, volume: float = 10.0) -> OpenLot:
    return OpenLot(
        ticker="AAA",
        name="AAA",
        position_id="1",
        volume=volume,
        value_clp=volume * 10.0,
        price_usd=10.0,
        open_price_usd=10.0,
        open_date=day,
        stop_usd=None,
        profit_clp=0.0,
    )


def _series(prices: list[float], start: dt.date) -> PriceSeries:
    return PriceSeries(
        "AAA",
        tuple(
            Bar(date=start + dt.timedelta(days=index), open=price, high=price, low=price, close=price, volume=1.0)
            for index, price in enumerate(prices)
        ),
    )


def test_aporte_no_se_confunde_con_rentabilidad() -> None:
    day1 = dt.date(2026, 6, 24)
    day2 = dt.date(2026, 6, 25)
    today = dt.date(2026, 6, 26)
    curve = build_curve(
        cash_ops=(_op(day1, "Deposit", 1000.0), _op(day1, "Stock purchase", -100.0), _op(day2, "Deposit", 1000.0)),
        closed=(),
        lots=(_lot(day1),),
        prices={"AAA": _series([10.0, 10.0, 10.0], day1)},
        fx_by_date={},
        fallback_fx=1.0,
        today=today,
        cfg=_cfg(),
    )
    assert curve is not None
    assert curve.drawdown_pct == pytest.approx(0.0, abs=0.01)
    assert curve.current_unit_value == pytest.approx(100.0)


def test_caida_real_baja_el_valor_cuota() -> None:
    day1 = dt.date(2026, 6, 24)
    today = dt.date(2026, 6, 26)
    curve = build_curve(
        cash_ops=(_op(day1, "Deposit", 1000.0), _op(day1, "Stock purchase", -100.0)),
        closed=(),
        lots=(_lot(day1),),
        prices={"AAA": _series([10.0, 10.0, 8.0], day1)},
        fx_by_date={},
        fallback_fx=1.0,
        today=today,
        cfg=_cfg(),
    )
    assert curve is not None
    assert curve.drawdown_pct < 0.0
    assert curve.current_unit_value < curve.max_unit_value
    assert curve.mode == "normal"


def test_sin_aportes_no_hay_curva() -> None:
    assert (
        build_curve(
            cash_ops=(),
            closed=(),
            lots=(),
            prices={},
            fx_by_date={},
            fallback_fx=1.0,
            today=dt.date(2026, 6, 26),
            cfg=_cfg(),
        )
        is None
    )
