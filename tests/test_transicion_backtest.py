"""Backtest de transicion: caminos de venta desde una cartera concentrada."""

from __future__ import annotations

import numpy as np

from swing.services import transicion_backtest as tb


def _flat(days: int, cols: int, price: float = 10.0) -> np.ndarray:
    return np.full((days, cols), price)


def _run(path: tb.Path_, days: int = 130, exit_day: int = -1, contrib: float = 0.0, cost: float = 0.0):
    cols = np.array([0, 1])
    tr = _flat(days, 2)
    close = tr.copy()
    sma20 = tr * 0.9  # siempre "en rebote" (sobre la SMA20)
    spy = np.full(days, 100.0)
    basket = tb.Basket(cols, np.array([exit_day, -1]))
    return tb.simulate_path(path, basket, 0, days, tr, close, sma20, spy, contrib=contrib, cost=cost)


def test_sin_ventas_y_sin_costos_conserva_el_valor() -> None:
    value, twr, reached = _run(tb.PATHS[0])
    assert np.allclose(value, 1.0) and np.allclose(twr, 1.0)
    assert reached == -1  # nunca baja el satelite sin ventas ni stops


def test_vender_de_una_vez_llega_al_dia_siguiente() -> None:
    _, _, reached = _run(tb.PATHS[-1])
    assert reached == 1


def test_tramos_tardan_lo_que_dicen() -> None:
    three = next(p for p in tb.PATHS if p.tranches == 3)
    six = next(p for p in tb.PATHS if p.tranches == 6)
    _, _, r3 = _run(three, days=200)
    _, _, r6 = _run(six, days=200)
    assert 2 * tb.SESSIONS_PER_MONTH <= r3 <= 2 * tb.SESSIONS_PER_MONTH + 1
    assert r6 > r3


def test_regla_actual_es_lenta() -> None:
    rule = next(p for p in tb.PATHS if p.kind == "rule")
    _, _, reached = _run(rule, days=130)
    assert reached == -1  # 2 %/mes no llega a 12 % en 6 meses


def test_stop_y_costos() -> None:
    value, _, _ = _run(tb.PATHS[0], exit_day=3, cost=0.01)
    assert value[2] == 1.0 and value[3] < 1.0  # la venta por stop paga costo al salir y al comprar nucleo


def test_aportes_no_cuentan_como_retorno() -> None:
    value, twr, _ = _run(tb.PATHS[0], contrib=0.05)
    assert value[-1] > 1.2
    assert twr[-1] < 1.002  # solo el rendimiento del defensivo (4 % anual), no los aportes


def test_canastas_por_momentum_y_sector() -> None:
    mom = np.array([[0.1, 0.5, 0.3, 0.9, 0.2]])
    ok = np.array([True, True, True, True, True])
    sectors = np.array(["A", "A", "B", "B", "A"])
    out = tb.pick_baskets(0, mom, ok, sectors, 2)
    assert out["Momentum amplio"].tolist() == [3, 1]
    assert out["Un sector (tematica)"].tolist() == [3, 2]  # B tiene mayor momentum mediano
