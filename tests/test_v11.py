"""Reglas v11: stop duro, break-even, pesos, alarma de -20 %, tope escalonado del factor IA."""

from __future__ import annotations

import datetime as dt

import pytest

from swing.adapters.config_loader import load_v11
from swing.core import v11
from swing.core.models import V11Config, V11FactorStep

TODAY = dt.date(2026, 11, 16)

#: Reglas de prueba para la logica del motor (stop de 3 x ATR y escalera completa). El motor soporta ambas
#: formas; ``config/v11.yaml`` entrega hoy la regla adoptada (ver ``test_config_adoptada_*`` al final).
LOGIC_RULES = {
    "hard_stop_atr_mult": 3.0,
    "trailing_atr_mult": 3.0,
    "breakeven_r": 0.5,
    "lock_start_r": 1.0,
    "lock_fraction": 0.5,
    "trailing_start_r": 1.0,
    "chandelier_high": "high_20",
    "max_factor_risk_pct": 6.0,  # calibrado para stops de 3 x ATR
    # Reglas v11 originales (antes de la reforma del 2026-11-20), que los escenarios de logica asumen.
    "risk_per_position_pct": 2.0,
    "max_open_risk_pct": 12.0,
    "max_positions": 15,
    "max_weight_hold_pct": 12.0,
    "max_weight_hold_trim_pct": 10.0,
    "max_weight_open_pct": None,
    "overweight_orders": True,
    "max_stress_loss_pct": None,
    "stress_factor_shock_pct": 45.0,
    "stress_other_shock_pct": 30.0,
    "core_target_pct": None,
    "defensive_target_pct": None,
    "satellite_max_pct": None,
    "cash_target_pct": 10.0,
    "regime_mode": "block",
    "factor_schedule": [
        V11FactorStep(since=dt.date(2026, 11, 16), max_pct=49.0),
        V11FactorStep(since=dt.date(2027, 2, 1), max_pct=44.0),
        V11FactorStep(since=dt.date(2027, 5, 1), max_pct=40.0),
    ],
}


@pytest.fixture
def cfg() -> V11Config:
    loaded = load_v11()
    assert loaded is not None
    return loaded.model_copy(update=LOGIC_RULES)


def _pos(ticker: str, price: float, entry: float, atr: float = 5.0, weight: float = 5.0) -> dict[str, object]:
    return {"ticker": ticker, "price": price, "entry": entry, "atr_pct": atr, "weight_equity_pct": weight}


def _run(cfg: V11Config, positions, ledger=None, today=TODAY, cash=0.0, dd=-2.0, factor=("AAA",), closed=None):
    return v11.evaluate(
        positions,
        cfg=cfg,
        today=today,
        ledger=ledger or {},
        factor_tickers=factor,
        cash_pct=cash,
        drawdown_pct=dd,
        closed=closed,
    )


def test_hard_stop_pct_usa_el_menor_entre_tope_y_atr(cfg: V11Config) -> None:
    assert v11.hard_stop_pct(5.0, cfg) == pytest.approx(15.0)
    assert v11.hard_stop_pct(12.0, cfg) == pytest.approx(30.0)
    assert v11.hard_stop_pct(None, cfg) == pytest.approx(30.0)


def test_migracion_ancla_al_precio_de_hoy(cfg: V11Config) -> None:
    out = _run(cfg, [_pos("AAA", price=80.0, entry=100.0, atr=5.0)])
    row = out["positions"][0]
    assert row["anchor"] == v11.ANCHOR_TRANSITION
    assert row["hard_stop"] == pytest.approx(80.0 * 0.85)
    # Una posicion en perdida no sale por el pasado: no esta tocada.
    assert v11.STATUS_STOP not in row["flags"]
    # La alarma si se mide contra la entrada real (-20 %).
    assert row["ret_entry_pct"] == pytest.approx(-20.0)
    assert v11.STATUS_ALARM in row["flags"]


def test_ticker_nuevo_con_ledger_se_ancla_a_la_entrada(cfg: V11Config) -> None:
    first = _run(cfg, [_pos("AAA", 100.0, 100.0)])
    second = _run(
        cfg,
        [_pos("AAA", 100.0, 100.0), _pos("BBB", 50.0, 52.0, atr=4.0)],
        ledger=first["ledger"],
        today=TODAY + dt.timedelta(days=1),
    )
    bbb = next(r for r in second["positions"] if r["ticker"] == "BBB")
    assert bbb["anchor"] == v11.ANCHOR_ENTRY
    assert bbb["hard_stop"] == pytest.approx(52.0 * 0.88)


def test_stop_duro_tocado(cfg: V11Config) -> None:
    first = _run(cfg, [_pos("AAA", 100.0, 100.0, atr=5.0)])  # stop 85
    out = _run(cfg, [_pos("AAA", 84.0, 100.0, atr=5.0)], ledger=first["ledger"])
    row = out["positions"][0]
    assert row["status"] == v11.STATUS_STOP
    assert out["summary"]["stop_touched"] == ["AAA"]


def test_el_stop_solo_sube_y_hace_break_even(cfg: V11Config) -> None:
    first = _run(cfg, [_pos("AAA", 100.0, 100.0, atr=5.0)])  # stop 85, R = 15
    # +0,5R = 107,5: el stop sube a la entrada (100). A +1,67R (125) asegura la mitad de la ganancia (112,5).
    be = _run(cfg, [_pos("AAA", 110.0, 100.0, atr=5.0)], ledger=first["ledger"])["positions"][0]
    assert be["hard_stop"] == pytest.approx(100.0)
    assert be["stop_source"] == "break-even"
    up = _run(cfg, [_pos("AAA", 125.0, 100.0, atr=5.0)], ledger=first["ledger"])
    assert up["positions"][0]["hard_stop"] == pytest.approx(112.5)
    assert up["positions"][0]["stop_source"] == "asegura-ganancia"
    # Si el precio vuelve a caer, el stop no baja, aunque el ATR suba (y 108 ya cerro bajo 112,5: stop tocado).
    down = _run(cfg, [_pos("AAA", 108.0, 100.0, atr=9.0)], ledger=up["ledger"])["positions"][0]
    assert down["hard_stop"] == pytest.approx(112.5)
    assert "STOP_DURO_TOCADO" in down["flags"]


def test_sobre_peso_y_riesgo(cfg: V11Config) -> None:
    out = _run(cfg, [_pos("AAA", 100.0, 100.0, atr=12.0, weight=13.0)])
    row = out["positions"][0]
    # stop 30 % -> riesgo 13 * 0.30 = 3,9 % > 2 %.
    assert row["risk_pct"] == pytest.approx(3.9)
    assert set(row["flags"]) == {v11.STATUS_OVERWEIGHT, v11.STATUS_OVERRISK}
    assert row["trim_to_pct"] == cfg.max_weight_hold_trim_pct
    # Peso max al abrir = min(2 / 30 %, tope de mantencion) = 6,67 %.
    assert row["max_open_weight_pct"] == pytest.approx(2.0 / 30.0 * 100.0)


def test_alarma_cuenta_sesiones_y_se_limpia(cfg: V11Config) -> None:
    first = _run(cfg, [_pos("AAA", 78.0, 100.0)])  # alarma desde hoy (lunes 16-nov)
    later = _run(cfg, [_pos("AAA", 78.0, 100.0)], ledger=first["ledger"], today=dt.date(2026, 11, 25))
    row = later["positions"][0]
    assert row["alarm_sessions"] == 7
    assert row["alarm_overdue"] is True
    cleared = _run(cfg, [_pos("AAA", 95.0, 100.0)], ledger=later["ledger"], today=dt.date(2026, 11, 26))
    assert cleared["positions"][0]["alarm_sessions"] is None


def test_tope_escalonado_del_factor(cfg: V11Config) -> None:
    assert v11.factor_cap(dt.date(2026, 11, 16), cfg) == 49
    assert v11.factor_cap(dt.date(2027, 2, 1), cfg) == 44
    assert v11.factor_cap(dt.date(2027, 6, 1), cfg) == 40


def test_bloqueos_de_compra(cfg: V11Config) -> None:
    positions = [_pos(f"T{i}", 100.0, 100.0, weight=3.5) for i in range(16)]
    out = _run(cfg, positions, factor=[f"T{i}" for i in range(16)], dd=-16.0)
    blocks = " | ".join(out["summary"]["buy_blocks"])
    assert "posiciones 16 > 15" in blocks
    assert "factor ia_ampliada" in blocks
    assert "defensivo" in blocks


def test_precio_invalido_se_omite(cfg: V11Config) -> None:
    out = _run(cfg, [_pos("AAA", 0.0, 100.0), {"ticker": "BBB"}])
    assert out["positions"] == []


def test_config_rechaza_escalones_desordenados() -> None:
    data = {
        "start_date": "2026-11-16",
        "risk_per_position_pct": 2,
        "hard_stop_max_pct": 30,
        "hard_stop_atr_mult": 3,
        "max_open_risk_pct": 12,
        "max_positions": 15,
        "max_theme_pct": 25,
        "max_weight_hold_pct": 12,
        "max_weight_hold_trim_pct": 10,
        "cash_target_pct": 10,
        "defensive_drawdown_pct": 15,
        "alarm_loss_pct": 20,
        "alarm_review_sessions": 5,
        "breakeven_r": 1.5,
        "factor_schedule": [
            {"since": "2027-02-01", "max_pct": 44},
            {"since": "2026-11-16", "max_pct": 49},
        ],
    }
    with pytest.raises(ValueError, match="ordenado"):
        V11Config.model_validate(data)


def test_un_ticker_sin_precio_conserva_su_ancla(cfg: V11Config) -> None:
    first = _run(cfg, [_pos("AAA", 100.0, 100.0), _pos("BBB", 50.0, 50.0)])
    # BBB sin precio hoy (fallo de descarga): no se pierde su stop; CCC no existe y no aparece.
    second = _run(
        cfg,
        [_pos("AAA", 101.0, 100.0), {"ticker": "BBB", "price": None, "entry": 50.0}],
        ledger=first["ledger"],
    )
    assert second["ledger"]["BBB"] == first["ledger"]["BBB"]
    assert [r["ticker"] for r in second["positions"]] == ["AAA"]


def test_una_posicion_cerrada_sale_del_ledger(cfg: V11Config) -> None:
    first = _run(cfg, [_pos("AAA", 100.0, 100.0), _pos("BBB", 50.0, 50.0)])
    second = _run(cfg, [_pos("AAA", 100.0, 100.0)], ledger=first["ledger"])
    assert set(second["ledger"]) == {"AAA"}


def test_el_ledger_solo_se_persiste_desde_start_date(cfg: V11Config) -> None:
    assert not v11.should_persist(dt.date(2026, 11, 13), cfg)
    assert v11.should_persist(dt.date(2026, 11, 16), cfg)


def test_detecta_un_split_por_continuidad_del_valor(cfg: V11Config) -> None:
    # Split 8:1: el precio cae a 1/8 y el valor de la posicion queda casi igual.
    first = _run(cfg, [{**_pos("AAA", 800.0, 800.0, atr=5.0), "value_clp": 1_000_000.0}])
    stop_before = first["ledger"]["AAA"]["hard_stop"]
    out = _run(
        cfg,
        [{**_pos("AAA", 101.0, 100.0, atr=5.0), "value_clp": 1_010_000.0}],
        ledger=first["ledger"],
        today=TODAY + dt.timedelta(days=4),
    )
    row = out["positions"][0]
    assert out["summary"]["splits"] == ["AAA 8:1"]
    assert row["hard_stop"] == pytest.approx(stop_before / 8.0)
    assert v11.STATUS_STOP not in row["flags"]


def test_un_desplome_real_no_es_un_split(cfg: V11Config) -> None:
    first = _run(cfg, [{**_pos("AAA", 800.0, 800.0, atr=5.0), "value_clp": 1_000_000.0}])
    crash = _run(
        cfg,
        [{**_pos("AAA", 100.0, 800.0, atr=5.0), "value_clp": 125_000.0}],  # -87 %, valor tambien -87 %
        ledger=first["ledger"],
    )
    assert crash["summary"]["splits"] == []
    assert v11.STATUS_STOP in crash["positions"][0]["flags"]


def test_split_inverso_y_sin_datos_previos() -> None:
    assert v11.detect_split(10.0, 40.0, 1_000.0, 1_020.0) == pytest.approx(0.25)  # 1:4
    assert v11.detect_split(None, 10.0, 1_000.0, 1_000.0) is None
    assert v11.detect_split(80.0, 10.0, None, 1_000.0) is None


def test_trailing_chandelier_solo_desde_1r_y_sube_el_stop(cfg: V11Config) -> None:
    first = _run(cfg, [_pos("AAA", 100.0, 100.0, atr=5.0)])  # stop inicial 85, R = 15
    # Antes de +1R (precio 110, trigger 115) el trailing no aplica aunque el nivel este bajo el precio.
    early = _run(cfg, [{**_pos("AAA", 110.0, 100.0, atr=5.0), "high_20": 112.0, "atr": 4.0}], ledger=first["ledger"])
    assert early["positions"][0]["trailing_stop"] is None
    # Con +1,07R (116): el Chandelier (118 - 3 x 4 = 106) existe, pero asegurar la mitad (108) es mayor.
    mid = _run(cfg, [{**_pos("AAA", 116.0, 100.0, atr=5.0), "high_20": 118.0, "atr": 4.0}], ledger=first["ledger"])
    assert mid["positions"][0]["trailing_stop"] == pytest.approx(106.0)
    assert mid["positions"][0]["hard_stop"] == pytest.approx(108.0)
    assert mid["positions"][0]["stop_source"] == "asegura-ganancia"
    # Con +2R (130): maximo 135 - 3 x 4 = 123, sobre el break-even (100).
    up = _run(cfg, [{**_pos("AAA", 130.0, 100.0, atr=5.0), "high_20": 135.0, "atr": 4.0}], ledger=first["ledger"])
    row = up["positions"][0]
    assert row["trailing_stop"] == pytest.approx(123.0)
    assert row["hard_stop"] == pytest.approx(123.0)
    assert row["stop_source"] == "trailing"


def test_un_trailing_sobre_el_precio_no_se_usa(cfg: V11Config) -> None:
    first = _run(cfg, [_pos("AAA", 100.0, 100.0, atr=5.0)])
    out = _run(cfg, [{**_pos("AAA", 130.0, 100.0, atr=5.0), "high_20": 150.0, "atr": 1.0}], ledger=first["ledger"])
    # 150 - 3 = 147 > 130: no es colocable; queda la ganancia asegurada (la mitad de +30 = 115).
    assert out["positions"][0]["trailing_stop"] is None
    assert out["positions"][0]["stop_source"] == "asegura-ganancia"
    assert out["positions"][0]["hard_stop"] == pytest.approx(115.0)


def test_promedio_a_la_baja_se_marca_como_alerta_r9(cfg: V11Config) -> None:
    item = {
        **_pos("AAA", 100.0, 100.0),
        "averaged_down": "si",
        "avg_down_lot_date": "2026-11-12",
        "avg_down_lot_price": 90.0,
    }
    out = _run(cfg, [item])
    assert v11.STATUS_AVG_DOWN in out["positions"][0]["flags"]
    assert out["summary"]["avg_down"] == ["AAA (2026-11-12 a 90.0)"]


def test_salida_por_stop_registra_la_espera_de_reentrada(cfg: V11Config) -> None:
    first = _run(cfg, [_pos("AAA", 100.0, 100.0, atr=5.0)])  # stop 85
    # Cierra bajo el stop (84) y en la corrida siguiente la posicion ya no esta.
    touched = _run(cfg, [_pos("AAA", 84.0, 100.0, atr=5.0)], ledger=first["ledger"])
    gone = _run(cfg, [], ledger=touched["ledger"], closed=touched["closed"], today=TODAY + dt.timedelta(days=1))
    assert gone["closed"]["AAA"]["reason"] == "stop"
    assert gone["summary"]["reentry_wait"] == ["AAA (faltan 10 sesiones)"]
    # Pasadas 10 sesiones ya puede volver.
    later = v11.reentry_blocked(gone["closed"], TODAY + dt.timedelta(days=30), cfg)
    assert later == {}


def test_una_venta_que_no_fue_por_stop_no_bloquea_la_reentrada(cfg: V11Config) -> None:
    first = _run(cfg, [_pos("AAA", 100.0, 100.0, atr=5.0)])
    gone = _run(cfg, [], ledger=first["ledger"], today=TODAY + dt.timedelta(days=1))
    assert gone["closed"]["AAA"]["reason"] == "salida"
    assert gone["summary"]["reentry_wait"] == []


def test_si_la_posicion_vuelve_se_borra_su_salida(cfg: V11Config) -> None:
    closed = {"AAA": {"date": "2026-11-10", "reason": "stop", "last_price": 80.0}}
    out = _run(cfg, [_pos("AAA", 100.0, 100.0)], closed=closed)
    assert "AAA" not in out["closed"]


def test_riesgo_del_factor_bloquea_solo_compras_en_el_factor(cfg: V11Config) -> None:
    # Dos posiciones del factor con stop de 15 % y peso 25 %: 3,75 % de riesgo cada una (7,5 % > 6 %).
    out = _run(
        cfg, [_pos("AAA", 100.0, 100.0, weight=25.0), _pos("BBB", 100.0, 100.0, weight=25.0)], factor=("AAA", "BBB")
    )
    summary = out["summary"]
    assert summary["factor_risk_pct"] == pytest.approx(7.5)
    assert any("riesgo del factor" in block for block in summary["buy_blocks"])
    assert summary["overweight"] == ["AAA", "BBB"]  # el bloqueo no agrega ventas: R4b es aparte


def test_aporte_va_a_caja_con_bloqueo_general(cfg: V11Config) -> None:
    rows = [_pos(t, 100.0, 100.0, atr=10.0, weight=11.0) for t in ("AAA", "BBB", "CCC", "DDD")]
    out = _run(cfg, rows)  # riesgo 4 x 11 % x 30 % = 13,2 % > 12 %
    plan = out["summary"]["contribution"]
    assert plan["cash_share_pct"] == 100.0
    assert plan["candidates"] == []
    assert "riesgo abierto" in plan["reason"]


def test_aporte_prioriza_posiciones_fuera_del_factor_con_cupo(cfg: V11Config) -> None:
    # stop 15 % => peso maximo al abrir 13,3 %, recortado a 12 %.
    rows = [
        _pos("AAA", 100.0, 100.0, weight=3.0),
        _pos("BBB", 100.0, 100.0, weight=5.0),
        _pos("CCC", 100.0, 100.0, weight=2.0),
    ]
    out = _run(cfg, rows, cash=2.0, factor=("AAA",))
    plan = out["summary"]["contribution"]
    assert [c["ticker"] for c in plan["candidates"]] == ["CCC", "BBB"]  # AAA esta en el factor
    assert plan["cash_share_pct"] == cfg.contribution_cash_share_pct  # caja bajo su objetivo
    assert "R12" in v11.contribution_line(plan)
    full = _run(cfg, rows, cash=15.0, factor=("AAA",))["summary"]["contribution"]
    assert full["cash_share_pct"] == 0.0


def test_la_proteccion_se_mide_desde_la_entrada_real(cfg: V11Config) -> None:
    # Posicion en transicion: ancla de hoy 120 (R = 18), pero la entrada real fue 100.
    # Anclada, el trailing esperaria 138 (120 + R); desde la entrada parte en 118.
    pos = {**_pos("AAA", 120.0, 100.0, atr=5.0), "high_20": 125.0, "atr": 6.0}
    out = _run(cfg, [pos])["positions"][0]
    assert out["protect_base"] == 100.0
    assert out["trailing_from"] == pytest.approx(118.0)
    assert out["trailing_stop"] == pytest.approx(125.0 - 3 * 6.0)  # 107
    assert out["stop_source"] == "asegura-ganancia"  # 100 + 0,5 x (120 - 100) = 110 supera al trailing


def test_una_posicion_en_perdida_no_activa_la_proteccion(cfg: V11Config) -> None:
    # Entrada 180, precio 156: el pico (el ancla) esta lejos de entrada + R, no hay break-even ni trailing.
    pos = {**_pos("NVDA", 156.0, 180.0, atr=6.1), "high_20": 165.0, "atr": 9.5}
    out = _run(cfg, [pos])["positions"][0]
    assert out["trailing_stop"] is None
    assert out["stop_source"] == "inicial"
    assert out["hard_stop"] < 156.0 * 0.85


def test_break_even_sube_a_la_entrada_no_al_ancla(cfg: V11Config) -> None:
    first = _run(cfg, [_pos("AAA", 130.0, 100.0, atr=5.0)])  # ancla 130, R = 19,5, stop inicial 110,5
    # Pico 130 = +1,54R sobre la entrada: asegura la mitad de la ganancia (115), por encima del inicial (110,5).
    assert first["positions"][0]["hard_stop"] == pytest.approx(115.0)
    # Si el ancla fuera menor que la entrada (compra posterior), el break-even iria a la entrada, no al ancla.
    pos = _pos("BBB", 100.0, 90.0, atr=5.0)  # ancla 100, R = 15, entrada 90: entrada + R = 105
    up = _run(cfg, [pos])
    later = _run(cfg, [_pos("BBB", 110.0, 90.0, atr=5.0)], ledger=up["ledger"])["positions"][0]
    # Ganancia maxima 20 (entrada 90 -> 110) = +1,33R: asegura la mitad sobre la ENTRADA (90 + 10), no sobre el ancla.
    assert later["stop_source"] == "asegura-ganancia"
    assert later["hard_stop"] == pytest.approx(100.0)
    assert later["protect_base"] == 90.0


def test_gana_poco_no_se_protege_y_gana_algo_no_pierde(cfg: V11Config) -> None:
    # Entrada 100, ancla 100, R = 15. +0,3R (104,5): todavia ruido, el stop sigue siendo el inicial.
    first = _run(cfg, [_pos("AAA", 100.0, 100.0, atr=5.0)])
    small = _run(cfg, [_pos("AAA", 104.5, 100.0, atr=5.0)], ledger=first["ledger"])["positions"][0]
    assert small["stop_source"] == "inicial"
    # +0,6R (109): break-even, no se pierde dinero.
    mid = _run(cfg, [_pos("AAA", 109.0, 100.0, atr=5.0)], ledger=first["ledger"])["positions"][0]
    assert mid["hard_stop"] == pytest.approx(100.0)
    # +1,2R (118): asegura la mitad de la ganancia maxima y se mantiene aunque el precio retroceda.
    top = _run(cfg, [_pos("AAA", 118.0, 100.0, atr=5.0)], ledger=first["ledger"])
    assert top["positions"][0]["hard_stop"] == pytest.approx(109.0)
    back = _run(cfg, [_pos("AAA", 112.0, 100.0, atr=5.0)], ledger=top["ledger"])["positions"][0]
    assert back["hard_stop"] == pytest.approx(109.0)  # el pico (118) no baja, el stop tampoco
    assert back["stop_dist_pct"] > 0.0


def test_una_posicion_en_perdida_no_vende_por_la_escalera(cfg: V11Config) -> None:
    # Entrada 180, hoy 156 (-13 %): el pico es el ancla de hoy, muy bajo entrada + 0,5R. No hay break-even.
    pos = {**_pos("NVDA", 156.0, 180.0, atr=6.1), "high_20": 200.0, "atr": 9.5}
    out = _run(cfg, [pos])["positions"][0]
    assert out["stop_source"] == "inicial"
    assert "STOP_DURO_TOCADO" not in out["flags"]


def test_config_adoptada_es_stop_y_chandelier_de_5_atr_sin_escalera() -> None:
    shipped = load_v11()
    assert shipped is not None
    assert shipped.hard_stop_atr_mult == 5.0
    assert shipped.trailing_atr_mult == 5.0
    assert shipped.trailing_start_r == 1.0
    assert shipped.breakeven_r is None
    assert shipped.lock_start_r is None
    assert shipped.chandelier_high == "high_20"
    assert v11.hard_stop_pct(2.0, shipped) == pytest.approx(10.0)  # 5 x 2 %
    assert v11.hard_stop_pct(8.0, shipped) == pytest.approx(30.0)  # tope del 30 %


def test_config_adoptada_no_activa_break_even_ni_ganancia_asegurada() -> None:
    shipped = load_v11()
    assert shipped is not None
    first = _run(shipped, [_pos("AAA", 100.0, 100.0, atr=2.0)])  # stop 90, R = 10
    row = first["positions"][0]
    assert row["hard_stop"] == pytest.approx(90.0)
    assert row["breakeven_from"] is None and row["lock_from"] is None
    # +100 %: sin escalera, el stop sube solo por el Chandelier (maximo de 20 ruedas - 5 x ATR).
    up = _run(shipped, [{**_pos("AAA", 200.0, 100.0, atr=2.0), "high_20": 205.0, "atr": 4.0}], ledger=first["ledger"])
    out = up["positions"][0]
    assert out["stop_source"] == "trailing"
    assert out["hard_stop"] == pytest.approx(205.0 - 5 * 4.0)
    # Una posicion con +4 % (menos de +1R) no cambia su stop: nadie la saca por ruido.
    small = _run(
        shipped, [{**_pos("AAA", 104.0, 100.0, atr=2.0), "high_20": 105.0, "atr": 2.0}], ledger=first["ledger"]
    )
    assert small["positions"][0]["stop_source"] == "inicial"


def test_detect_split_uses_share_count_when_price_also_moves() -> None:
    from swing.core.v11 import detect_split

    # SNDK 8:1 el 20-nov-2026: 755,16 -> 79,24 (-16 % ese dia); el valor cae 16 %, las acciones x8.
    assert detect_split(755.16, 79.24, 413_000.0, 348_951.0) == 8.0
    # Un desplome sin cambio de acciones no es un split.
    assert detect_split(100.0, 60.0, 1000.0, 600.0) is None
    # Compra de acciones (mas acciones, mismo precio): no es split.
    assert detect_split(100.0, 100.0, 1000.0, 1300.0) is None


def test_config_reformada_riesgo_coherente_y_sin_ventas_por_tope() -> None:
    shipped = load_v11()
    assert shipped is not None
    assert shipped.risk_per_position_pct == 1.0 and shipped.max_positions == 12
    assert shipped.max_weight_open_pct == 8.0 and shipped.max_weight_hold_pct == 10.0
    assert shipped.max_open_risk_pct is None and shipped.max_factor_risk_pct is None  # solo informan
    assert shipped.max_stress_loss_pct == 30.0
    assert shipped.core_target_pct == 60.0 and shipped.defensive_target_pct == 25.0
    assert shipped.satellite_max_pct == 10.0
    assert shipped.overweight_orders is False
    assert shipped.regime_mode == "scale" and shipped.regime_entry_scale == 0.5
    # R1 x posiciones no supera el riesgo abierto que el presupuesto de estres tolera.
    assert shipped.risk_per_position_pct * shipped.max_positions <= 12.0
    # Peso al abrir: 1 % / distancia al stop, con tope de 8 %.
    row = _run(shipped, [_pos("AAA", 100.0, 100.0, atr=2.0)])["positions"][0]  # stop 10 % -> 10 %, tope 8 %
    assert row["max_open_weight_pct"] == pytest.approx(8.0)
    row = _run(shipped, [_pos("AAA", 100.0, 100.0, atr=6.0)])["positions"][0]  # stop 30 % -> 3,33 %
    assert row["max_open_weight_pct"] == pytest.approx(1.0 / 0.30)


def test_estres_bloquea_compras_y_el_aporte_va_al_defensivo_y_al_nucleo() -> None:
    shipped = load_v11()
    assert shipped is not None
    factor = ("AAA", "BBB")
    rows = [
        _pos("AAA", 100.0, 100.0, weight=30.0),
        _pos("BBB", 100.0, 100.0, weight=20.0),
        _pos("CCC", 100.0, 100.0, weight=20.0),
        _pos("EGLN.UK", 100.0, 100.0, weight=5.0),  # oro: fuera del satelite
    ]
    out = v11.evaluate(
        rows, cfg=shipped, today=TODAY, ledger={}, factor_tickers=factor, cash_pct=25.0, drawdown_pct=None
    )
    summary = out["summary"]
    assert [row["ticker"] for row in out["positions"]] == ["AAA", "BBB", "CCC"]  # el oro no entra al satelite
    # 50 % x 50 % (factor) + 20 % x 35 % (resto) + 5 % x 20 % (oro) = 33 %
    assert summary["stress_loss_pct"] == pytest.approx(50.0 * 0.50 + 20.0 * 0.35 + 5.0 * 0.20)
    assert any("perdida en estres" in block for block in summary["buy_blocks"])
    allocation = summary["allocation"]
    assert allocation["defensive_pct"] == 5.0 and allocation["core_pct"] == 0.0
    plan = summary["contribution"]
    assert [b["bucket"] for b in plan["buckets"]] == ["defensivo", "nucleo"]  # el defensivo primero
    assert plan["buckets"][0]["gap_pct"] == pytest.approx(20.0)
    assert "satelite no recibe" in plan["reason"]


def test_regimen_en_contra_escala_el_riesgo_sin_bloquear() -> None:
    shipped = load_v11()
    assert shipped is not None
    out = v11.evaluate(
        [_pos("AAA", 100.0, 100.0, atr=6.0, weight=2.0)],
        cfg=shipped,
        today=TODAY,
        ledger={},
        factor_tickers=(),
        cash_pct=50.0,
        drawdown_pct=None,
        spy_vs_sma200_pct=-3.0,
    )
    summary = out["summary"]
    assert summary["regime_off"] is True and summary["entry_risk_scale"] == 0.5
    assert not any("SPY" in block for block in summary["buy_blocks"])  # no bloquea
    assert out["positions"][0]["max_open_weight_pct"] == pytest.approx(0.5 / 0.30)  # mitad del riesgo
    assert summary["contribution"]["buckets"]  # el aporte no va al satelite: va al nucleo y al defensivo


def test_sobrepeso_es_sugerencia_y_no_orden() -> None:
    from swing.core.review import build_orders

    shipped = load_v11()
    assert shipped is not None
    out = _run(shipped, [{**_pos("AAA", 100.0, 100.0, weight=14.0), "price_vs_sma20_pct": 2.0}])
    row = out["positions"][0]
    assert v11.STATUS_OVERWEIGHT in row["flags"] and row["trim_mode"] == "suggest" and row["above_sma20"] is True
    assert build_orders(out["positions"], []) == []  # no hay orden de venta por sobrepeso


def test_recortes_oportunistas_solo_en_rebote_y_con_presupuesto() -> None:
    shipped = load_v11()
    assert shipped is not None

    def row(ticker: str, weight: float, above: bool) -> dict[str, object]:
        return {
            **_pos(ticker, 100.0, 100.0, weight=weight),
            "value_clp": weight * 1_000_000.0,
            "price_vs_sma20_pct": 2.0 if above else -2.0,
        }

    # Satelite de 50 M CLP: presupuesto semanal = 2 % / 4 de 50 M = 250.000 CLP. AAA (sobrepeso) va primero y agota el presupuesto.
    rows = [
        row("AAA", 14.0, True),
        row("BBB", 9.0, True),
        row("CCC", 9.0, True),
        row("DDD", 9.0, False),
        row("EEE", 9.0, True),
    ]
    out = v11.evaluate(
        rows,
        cfg=shipped,
        today=TODAY,
        ledger={},
        factor_tickers=("BBB", "CCC", "DDD", "EEE"),  # 36 % > tope de 30 %
        cash_pct=0.0,
        drawdown_pct=None,
    )
    trims = out["summary"]["opportunistic_trims"]
    assert trims and trims[0]["ticker"] == "AAA" and trims[0]["reason"] == "sobrepeso"
    assert "DDD" not in {t["ticker"] for t in trims}  # no cierra sobre su SMA20: no se vende en una caida
    assert sum(t["value_clp"] for t in trims) <= 50_000_000.0 * 0.02 / 4.0 + 1e-6  # presupuesto semanal
    # Con presupuesto de sobra, el factor sobre su tope aporta recortes de hasta 10 % de la posicion.
    big = [row("BBB", 9.0, True), row("CCC", 9.0, True), row("DDD", 9.0, True), row("EEE", 9.0, True)]
    more = v11.evaluate(
        big,
        cfg=shipped,
        today=TODAY,
        ledger={},
        factor_tickers=("BBB", "CCC", "DDD", "EEE"),
        cash_pct=0.0,
        drawdown_pct=None,
    )
    assert {t["reason"] for t in more["summary"]["opportunistic_trims"]} == {"factor ia_ampliada sobre su tope"}
    # Sin rebote en ninguna: no hay sugerencia.
    down = [row("AAA", 14.0, False), row("BBB", 9.0, False)]
    none = v11.evaluate(
        down, cfg=shipped, today=TODAY, ledger={}, factor_tickers=("BBB",), cash_pct=0.0, drawdown_pct=None
    )
    assert none["summary"]["opportunistic_trims"] == []


def test_convergencia_con_aporte_regular_y_recortes() -> None:
    shipped = load_v11()
    assert shipped is not None
    allocation = {"core_pct": 0.0, "gold_pct": 0.0, "bond_pct": 0.0, "satellite_pct": 92.12, "defensive_pct": 0.0}
    plan = v11.convergence_plan(shipped, allocation=allocation, stress_loss=39.4, equity_clp=39_752_707.0)
    assert plan is not None and plan["monthly_contribution_clp"] == 1_500_000
    only, trims = plan["only_contributions"], plan["with_trims"]
    # Nucleo 60 + defensivo 25: solo con aportes (sin vender) el satelite no baja lo bastante en 10 anos.
    assert only["targets"] is None and 95 <= only["stress"] <= 115
    assert 30 <= trims["targets"] <= 42 and 15 <= trims["stress"] <= 26  # los recortes oportunistas la acortan
    assert "mas de 10 anos" in v11.convergence_line(plan)
    assert "Convergencia" in v11.convergence_line(plan)
    # Sin aporte configurado no hay estimacion.
    assert (
        v11.convergence_plan(
            shipped.model_copy(update={"monthly_contribution_clp": None}),
            allocation=allocation,
            stress_loss=39.4,
            equity_clp=1e6,
        )
        is None
    )


def _ladder_cfg() -> V11Config:
    """Config del repo con la escalera encendida (desde el 2026-12-09 viene apagada: listas de escalones vacias)."""
    shipped = load_v11()
    assert shipped is not None
    return shipped.model_copy(update={"trim_limit_steps_pct": [8.0, 15.0, 25.0], "trim_entry_steps_pct": [5.0, 10.0, 15.0]})


def test_escalera_apagada_en_la_config_del_repo() -> None:
    shipped = load_v11()
    assert shipped is not None
    assert shipped.trim_limit_steps_pct == [] and shipped.trim_entry_steps_pct == []
    out = _run(shipped, [_pos("MUX", 100.0, 120.0, weight=5.0), _pos("GROY", 100.0, 100.0, weight=15.0)])
    assert all(r["trim_ladder"] == [] for r in out["positions"])


def test_escalera_de_ordenes_limite_cubre_solo_el_exceso() -> None:
    shipped = _ladder_cfg()
    assert shipped is not None
    shipped = shipped.model_copy(update={"trim_ladder_anchor": "price"})
    out = _run(shipped, [_pos("AAA", 100.0, 100.0, weight=14.0)])
    ladder = out["positions"][0]["trim_ladder"]
    assert [leg["step_pct"] for leg in ladder] == [8, 15, 25]
    assert [round(leg["price"], 2) for leg in ladder] == [108.0, 115.0, 125.0]
    # Exceso sobre el recorte (8 %): (14 - 8) / 14 de la posicion, repartido en tres tramos; nunca la posicion entera.
    assert sum(leg["fraction"] for leg in ladder) == pytest.approx((14.0 - 8.0) / 14.0)
    assert sum(leg["fraction"] for leg in ladder) < 0.5
    flat = _run(shipped, [_pos("BBB", 100.0, 100.0, weight=5.0)])
    assert flat["positions"][0]["trim_ladder"] == []


def test_reduccion_elegida_por_el_usuario_usa_la_escalera_sin_exceso_de_peso() -> None:
    shipped = _ladder_cfg()
    assert shipped is not None
    cfg = shipped.model_copy(update={"reduce_positions_pct": {"AAA": 33.0}, "trim_ladder_anchor": "price"})
    out = _run(cfg, [_pos("AAA", 100.0, 100.0, weight=5.0), _pos("BBB", 100.0, 100.0, weight=5.0)])
    aaa, bbb = out["positions"]
    assert aaa["trim_reason"] == "reduccion elegida" and v11.STATUS_OVERWEIGHT not in aaa["flags"]
    assert sum(leg["fraction"] for leg in aaa["trim_ladder"]) == pytest.approx(0.33)
    assert [round(leg["price"], 2) for leg in aaa["trim_ladder"]] == [108.0, 115.0, 125.0]
    assert aaa["trim_after_pct"] == pytest.approx(5.0 * 0.67)
    assert bbb["trim_ladder"] == [] and bbb["trim_reason"] is None  # sin reduccion elegida ni sobrepeso


def test_estancamiento_pide_veredicto_sin_vender() -> None:
    shipped = load_v11()
    assert shipped is not None
    assert shipped.stagnation_sessions == 60 and shipped.stagnation_max_ret_pct == 5.0

    def row(ticker: str, price: float, first_entry: str) -> dict[str, object]:
        return {**_pos(ticker, price, 100.0, weight=5.0), "first_entry": first_entry}

    # Hoy (2026-11-16) hay > 60 ruedas desde 2026-05-01. AAA: +2 %, estancada. BBB: +20 %, no. CCC: -25 %, alarma (no estancada).
    # DDD: entro hace pocos dias, no. EEE: -4 %, estancada.
    rows = [
        row("AAA", 102.0, "2026-05-01"),
        row("BBB", 120.0, "2026-05-01"),
        row("CCC", 75.0, "2026-05-01"),
        row("DDD", 99.0, "2026-11-10"),
        row("EEE", 96.0, "2026-05-01"),
    ]
    out = v11.evaluate(rows, cfg=shipped, today=TODAY, ledger={}, factor_tickers=(), cash_pct=20.0, drawdown_pct=None)
    assert out["summary"]["stagnant"] == ["AAA", "EEE"]
    by_ticker = {r["ticker"]: r for r in out["positions"]}
    assert v11.STATUS_STAGNANT not in by_ticker["CCC"]["flags"] and v11.STATUS_ALARM in by_ticker["CCC"]["flags"]
    from swing.core.review import build_orders

    assert build_orders(out["positions"], []) == []  # estancada no genera ordenes de venta


def test_escalera_anclada_a_la_entrada_queda_cerca_de_tu_precio() -> None:
    shipped = _ladder_cfg()
    assert shipped is not None
    assert shipped.trim_ladder_anchor == "entry" and shipped.trim_entry_steps_pct == [5, 10, 15]
    cfg = shipped.model_copy(update={"reduce_positions_pct": {"AAA": 33.0, "BBB": 33.0, "CCC": 33.0}})
    # AAA: bajo su entrada (precio 60, entrada 100); BBB: sobre su entrada (precio 120, entrada 100); CCC: cerca (precio 99).
    rows = [
        _pos("AAA", 60.0, 100.0, weight=5.0),
        _pos("BBB", 120.0, 100.0, weight=5.0),
        _pos("CCC", 99.0, 100.0, weight=5.0),
    ]
    out = _run(cfg, rows)
    legs = {r["ticker"]: r["trim_ladder"] for r in out["positions"]}
    assert [round(leg["price"], 2) for leg in legs["AAA"]] == [
        105.0,
        110.0,
        115.0,
    ]  # desde tu entrada +5 % hacia arriba
    assert [round(leg["vs_entry_pct"], 1) for leg in legs["AAA"]] == [5.0, 10.0, 15.0]
    # Nunca por debajo del precio de hoy mas el piso: BBB ya esta sobre su entrada.
    assert all(leg["price"] >= 120.0 * 1.01 - 1e-9 for leg in legs["BBB"])
    assert [round(leg["price"], 2) for leg in legs["CCC"]] == [105.0, 110.0, 115.0]  # ya sobre el piso (99 x 1,01)
    assert sum(leg["fraction"] for leg in legs["AAA"]) == pytest.approx(0.33)


def test_escalera_con_escalones_propios_por_ticker() -> None:
    shipped = _ladder_cfg()
    assert shipped is not None
    assert shipped.trim_entry_steps_overrides == {}
    shipped = shipped.model_copy(update={"trim_entry_steps_overrides": {"GROY": [5, 12, 20]}})
    cfg = shipped.model_copy(update={"reduce_positions_pct": {"AAA": 33.0, "GROY": 33.0}})
    out = _run(cfg, [_pos("AAA", 60.0, 100.0, weight=5.0), _pos("GROY", 2.54, 2.95, weight=5.0)])
    legs = {r["ticker"]: r["trim_ladder"] for r in out["positions"]}
    assert [round(leg["price"], 2) for leg in legs["AAA"]] == [105.0, 110.0, 115.0]  # escalones generales
    assert [round(leg["price"], 2) for leg in legs["GROY"]] == [3.10, 3.30, 3.54]  # escalones propios (+5, +12, +20 %)


def test_take_profit_siempre_sobre_la_entrada() -> None:
    shipped = load_v11()
    assert shipped is not None
    assert shipped.take_profit_margin_pct == 10 and shipped.take_profit_min_above_price_pct == 5
    rows = [
        _pos("CERCA", 98.0, 100.0),  # entrada + 10 % = 110 (+12,2 % hoy)
        _pos("LEJOS", 60.0, 100.0),  # muy bajo su entrada: el TP sigue sobre la entrada (110, +83 % hoy)
        _pos("GANA", 130.0, 100.0),  # ya gana: entrada + 10 % queda bajo hoy; el piso sube a hoy + 5 % = 136,5
    ]
    out = _run(shipped, rows)
    tp = {r["ticker"]: r["take_profit"] for r in out["positions"]}
    assert tp["CERCA"] == pytest.approx(110.0)
    assert tp["LEJOS"] == pytest.approx(110.0)
    assert tp["GANA"] == pytest.approx(136.5)
    assert all(tp[t] > 100.0 for t in tp)  # nunca bajo la entrada


def test_escalones_sobre_el_precio_de_hoy_para_posiciones_concretas() -> None:
    shipped = _ladder_cfg()
    assert shipped is not None
    assert shipped.trim_price_steps_overrides == {}
    assert set(shipped.reduce_positions_pct) == {"MUX"}  # 2026-12-09: solo la tesis rota se vende completa
    cfg = shipped.model_copy(
        update={
            "reduce_positions_pct": {"AAA": 100.0, "BBB": 100.0},
            "trim_price_steps_overrides": {"AAA": [8, 15, 25]},
        }
    )
    out = _run(cfg, [_pos("AAA", 100.0, 200.0, weight=5.0), _pos("BBB", 100.0, 200.0, weight=5.0)])
    legs = {r["ticker"]: r["trim_ladder"] for r in out["positions"]}
    assert [round(leg["price"], 2) for leg in legs["AAA"]] == [108.0, 115.0, 125.0]  # sobre el precio de hoy
    assert [round(leg["price"], 2) for leg in legs["BBB"]] == [
        210.0,
        220.0,
        230.0,
    ]  # desde la entrada +5 % hacia arriba


def test_escalera_hacia_un_peso_objetivo_aunque_no_exceda_el_maximo() -> None:
    shipped = _ladder_cfg()
    assert shipped is not None
    assert shipped.reduce_to_weight_pct == {"AMD": 8, "NVDA": 8, "GROY": 8}
    out = _run(shipped, [_pos("AMD", 100.0, 100.0, weight=9.9), _pos("ZZZ", 100.0, 100.0, weight=9.9)])
    amd, other = out["positions"]
    assert amd["trim_reason"] == "peso objetivo" and v11.STATUS_OVERWEIGHT not in amd["flags"]
    assert sum(leg["fraction"] for leg in amd["trim_ladder"]) == pytest.approx((9.9 - 8.0) / 9.9)
    assert other["trim_ladder"] == []  # sin peso objetivo ni sobrepeso no hay escalera
    low = _run(shipped, [_pos("AMD", 100.0, 100.0, weight=7.5)])["positions"][0]
    assert low["trim_ladder"] == []  # ya bajo el objetivo


def test_satelite_sobre_su_tope_bloquea_compras_de_acciones_sin_vender() -> None:
    shipped = load_v11()
    assert shipped is not None
    rows = [
        _pos("AAA", 100.0, 100.0, weight=8.0),
        _pos("CCC", 100.0, 100.0, weight=6.0),
        _pos("CSPX.UK", 100.0, 100.0, weight=60.0),
        _pos("IB01.UK", 100.0, 100.0, weight=25.0),
    ]
    out = v11.evaluate(rows, cfg=shipped, today=TODAY, ledger={}, factor_tickers=(), cash_pct=1.0, drawdown_pct=None)
    summary = out["summary"]
    assert summary["allocation"]["satellite_pct"] == pytest.approx(14.0)
    assert any(block.startswith("satelite 14.0% >= tope 10%") for block in summary["buy_blocks"])
    assert not any(
        order for row in out["positions"] for order in [row.get("status") == "STOP"] if order
    )  # nada se vende
    plan = summary["contribution"]
    assert plan["candidates"] == [] and [b["bucket"] for b in plan["buckets"]] == ["nucleo"]
    assert "satelite en su tope" in plan["reason"]
    # bajo el tope no hay bloqueo
    small = v11.evaluate(
        rows[:1] + rows[2:], cfg=shipped, today=TODAY, ledger={}, factor_tickers=(), cash_pct=7.0, drawdown_pct=None
    )
    assert not any(block.startswith("satelite") for block in small["summary"]["buy_blocks"])


def test_reduccion_del_satelite_en_seis_tramos_hasta_25() -> None:
    shipped = load_v11()
    assert shipped is not None and shipped.satellite_reduction is not None
    # Regla adoptada: ~94 % -> 25 % en 6 tramos mensuales desde enero de 2027; en diciembre no rige (solo ventas fundadas).
    assert shipped.reduce_positions_pct == {"MUX": 100}
    assert v11.reduction_target(shipped, dt.date(2026, 12, 9)) is None
    jan = v11.reduction_target(shipped, dt.date(2027, 1, 5))
    feb = v11.reduction_target(shipped, dt.date(2027, 2, 3))
    jun = v11.reduction_target(shipped, dt.date(2027, 6, 20))
    assert jan is not None and jan[0] == 1 and abs(jan[1] - 82.5) < 0.01
    assert feb is not None and abs(feb[1] - 71.0) < 0.01
    assert jun == (6, 25.0)
    assert v11.reduction_target(shipped, dt.date(2027, 7, 1)) is None

    def row(ticker: str, weight: float) -> dict[str, object]:
        return {**_pos(ticker, 100.0, 120.0, weight=weight), "value_clp": weight * 1_000_000.0}

    def run(rows: list[dict[str, object]], day: dt.date) -> dict[str, object]:
        return v11.evaluate(rows, cfg=cfg, today=day, ledger={}, factor_tickers=(), cash_pct=0.0, drawdown_pct=None)

    cfg = shipped.model_copy(update={"reduce_positions_pct": {"SELL": 100.0}})
    rows = [row("BIG", 40.0), row("MID", 30.0), row("SELL", 10.0), row("SMA", 5.0)]  # satelite 85 %
    out = run(rows, dt.date(2027, 2, 3))  # meta 71,0: hay que bajar 14 pp
    plan = out["summary"]["satellite_reduction"]
    sales = {s["ticker"]: s for s in plan["sales"]}
    assert sales["SELL"]["fraction"] == 1.0 and sales["SELL"]["reason"] == "venta completa elegida"
    assert abs(sum(s["weight_pct"] - s["weight_after_pct"] for s in plan["sales"]) - 14.0) < 0.01
    assert abs(sales["BIG"]["weight_after_pct"] - 36.0) < 0.01 and "MID" not in sales  # recorta desde la mayor
    # Mientras rige: sin escalera ni recorte oportunista.
    assert all(r["trim_ladder"] == [] for r in out["positions"])
    assert out["summary"]["opportunistic_trims"] == []
    assert "Reduccion del satelite (R15), tramo 2 de 6" in v11.reduction_line(plan)
    # Idempotente: con el tramo ya vendido no pide mas.
    again = run([row("BIG", 36.0), row("MID", 30.0), row("SMA", 5.0)], dt.date(2027, 2, 20))
    assert again["summary"]["satellite_reduction"]["sales"] == []
    assert "tramo del mes cumplido" in v11.reduction_line(again["summary"]["satellite_reduction"])
    # Antes del inicio y despues del ultimo tramo la regla no rige.
    assert run(rows, dt.date(2026, 12, 9))["summary"]["satellite_reduction"] is None
    assert run(rows, dt.date(2027, 7, 2))["summary"]["satellite_reduction"] is None
