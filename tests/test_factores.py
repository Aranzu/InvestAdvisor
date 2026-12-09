"""Motor de factores point-in-time: TTM, cuarto trimestre derivado, SUE, percentiles por grupo, score y valoracion."""

from __future__ import annotations

import datetime as dt

import pytest

from swing.core.factores import (
    PriceView,
    XbrlData,
    composite,
    derive_fourth_quarters,
    fair_value_band,
    fix_scale,
    implied_growth,
    neutral_percentiles,
    snapshot,
    spearman,
    sue,
    ttm,
)
from swing.core.models import FactorScreenConfig
from swing.core.seleccion_backtest import Fact

D = dt.date


def _data() -> XbrlData:
    data = XbrlData()
    quarters = []
    ends = []
    year, month = 2018, 3
    for _ in range(24):  # 2018Q1 .. 2023Q4
        ends.append(D(year, month, 28 if month == 2 else 30 if month in (6, 9) else 31))
        month += 3
        if month > 12:
            month, year = 3, year + 1
    for i, end in enumerate(ends):
        if end.month == 12:  # el 10-K no informa el Q4 aparte
            continue
        quarters.append(Fact(end, 100.0 + i * 2))
    data.quarterly[1] = {"net_income": list(quarters), "revenue": [Fact(f.end, f.value * 10) for f in quarters]}
    annual_ni = {}
    annual_rev = {}
    for y in range(2018, 2024):
        inside = [f for f in quarters if f.end.year == y]
        q4 = 100.0 + (ends.index(D(y, 12, 31))) * 2
        annual_ni[y] = Fact(D(y, 12, 31), sum(f.value for f in inside) + q4)
        annual_rev[y] = Fact(D(y, 12, 31), (sum(f.value for f in inside) + q4) * 10)
    data.annual[1] = {
        "net_income": annual_ni,
        "revenue": annual_rev,
        "operating_income": {y: Fact(f.end, f.value * 1.5) for y, f in annual_ni.items()},
        "assets": {y: Fact(D(y, 12, 31), 10_000.0) for y in annual_ni},
        "equity": {y: Fact(D(y, 12, 31), 5_000.0) for y in annual_ni},
        "cfo": {y: Fact(D(y, 12, 31), 600.0) for y in annual_ni},
        "capex": {y: Fact(D(y, 12, 31), 100.0) for y in annual_ni},
    }
    data.shares[1] = [(D(2018, 2, 1), 100.0)]
    derive_fourth_quarters(data)
    return data


def test_cuarto_trimestre_derivado_y_ttm() -> None:
    data = _data()
    ends = [f.end for f in data.quarterly[1]["net_income"]]
    assert D(2022, 12, 31) in ends
    q4 = next(f for f in data.quarterly[1]["net_income"] if f.end == D(2022, 12, 31))
    assert q4.value == pytest.approx(100.0 + 19 * 2)
    # Al 2023-06-01 el ultimo trimestre publicado es el de marzo 2023 (45 dias de rezago).
    expected = sum(100.0 + i * 2 for i in (17, 18, 19, 20))
    assert ttm(data, 1, "net_income", D(2023, 6, 1)) == pytest.approx(expected)
    assert ttm(data, 1, "net_income", D(2023, 5, 1)) == pytest.approx(sum(100.0 + i * 2 for i in (16, 17, 18, 19)))


def test_corrige_anuales_informados_en_miles() -> None:
    data = _data()
    good_ni = data.annual[1]["net_income"][2022].value
    data.annual[1]["net_income"][2022] = Fact(D(2022, 12, 31), good_ni / 1000.0)  # como Con Edison en 2024
    data.annual[1]["cfo"][2021] = Fact(D(2021, 12, 31), 0.0006)  # 600 informado en millones
    data.quarterly[1]["net_income"] = [f for f in data.quarterly[1]["net_income"] if f.end.month != 12]
    assert fix_scale(data) == 2
    assert data.annual[1]["net_income"][2022].value == pytest.approx(good_ni)
    assert data.annual[1]["cfo"][2021].value == pytest.approx(600.0)
    assert data.annual[1]["cfo"][2020].value == pytest.approx(600.0)  # lo normal no se toca


def test_sue_con_crecimiento_constante_es_none_o_finito() -> None:
    data = _data()
    value = sue(data, 1, D(2023, 6, 1))
    # Las diferencias interanuales son constantes (+8): sin dispersion no hay SUE.
    assert value is None
    facts = data.quarterly[1]["net_income"]
    for i, bump in ((-6, 6.0), (-4, -5.0), (-3, 4.0)):  # algo de ruido en la historia
        facts[i] = Fact(facts[i].end, facts[i].value + bump)
    facts[-1] = Fact(facts[-1].end, 500.0)
    assert (sue(data, 1, D(2024, 3, 1)) or 0) > 3


def test_snapshot_calcula_los_bloques() -> None:
    data = _data()
    view = PriceView(close=50.0, close_21=48.0, close_252=40.0, high_252=55.0, sma50=47.0, vol_60=0.3)
    factors, base = snapshot(data, 1, D(2023, 6, 1), view, [0.05] * 30)
    assert base["market_cap"] == 5000.0
    assert factors["ey"] == pytest.approx(base["net_income"] / 5000.0)
    assert factors["fcf_yield"] == pytest.approx(500.0 / 5000.0)
    assert factors["mom_12_1"] == pytest.approx(0.2)
    assert factors["dist_high"] == pytest.approx(50 / 55)
    assert factors["ey_vs_hist"] == pytest.approx(factors["ey"] - 0.05)
    assert factors["rev_growth"] is not None and factors["rev_growth"] > 0


def test_percentiles_por_grupo_con_respaldo() -> None:
    values = {"A": 1.0, "B": 2.0, "C": 3.0, "X": 10.0, "Y": 0.0}
    groups = {"A": "g1", "B": "g1", "C": "g1", "X": "g2", "Y": "g3"}
    sectors = {"A": "s", "B": "s", "C": "s", "X": "s2", "Y": "s2"}
    out = neutral_percentiles(values, groups, min_group=3, fallback=sectors)
    assert out["A"] == 0.0 and out["C"] == 1.0
    assert out["Y"] == 0.0 and out["X"] == 1.0  # grupos chicos caen al sector


def test_score_compuesto_y_peso_negativo() -> None:
    pcts = {"ey": {"A": 1.0, "B": 0.0}, "low_vol": {"A": 0.0, "B": 1.0}}
    scores, blocks = composite(pcts, {"ey": 1.0, "low_vol": -1.0})
    assert scores["A"] == 100.0 and scores["B"] == 0.0
    assert blocks["A"]["precio"] == 100.0
    assert spearman(list(range(20)), list(range(20))) == pytest.approx(1.0)


def test_valoracion_y_dcf_inverso() -> None:
    band = fair_value_band(100.0, 0.06, [0.04] * 30)
    assert band is not None and band[1] == pytest.approx(150.0)
    assert fair_value_band(100.0, 0.06, [0.04] * 5) is None
    assert fair_value_band(100.0, 0.06, [0.002] * 15 + [0.05] * 25) is None  # historia muy dispersa
    assert fair_value_band(100.0, 0.0005, [0.05] * 30) is None  # utilidad de hoy atipica
    g = implied_growth(100.0, 2000.0)
    assert g is not None and -0.5 < g < 1.0
    assert implied_growth(100.0, 4000.0) > g  # type: ignore[operator]


def test_walk_forward_solo_usa_el_pasado() -> None:
    from swing.services.factor_lab import WALK_HORIZON, WALK_MIN_MONTHS, walk_forward_weights

    good = [0.05 + (0.01 if i % 2 else -0.01) for i in range(80)]
    noise = [(0.03 if i % 2 else -0.03) for i in range(80)]
    late = [None] * 60 + [0.2] * 20  # solo bueno al final: no puede usarse antes de verlo
    series = {"accruals": good, "low_vol": noise, "sue": late}
    k = WALK_MIN_MONTHS + WALK_HORIZON - 1
    assert walk_forward_weights(series, k - 1) == {}
    assert set(walk_forward_weights(series, k)) == {"accruals"}
    assert "sue" not in walk_forward_weights(series, 79)


def test_config_factores_rechaza_factor_desconocido() -> None:
    with pytest.raises(ValueError):
        FactorScreenConfig(weights={"no_existe": 1.0})
    assert FactorScreenConfig().top == 15


def test_corrige_trimestre_informado_en_miles() -> None:
    data = _data()
    facts = data.quarterly[1]["net_income"]
    k = next(i for i, f in enumerate(facts) if f.end == D(2021, 6, 30))
    good = facts[k].value
    facts[k] = Fact(facts[k].end, good / 1000.0)
    assert fix_scale(data) >= 1
    assert next(f for f in data.quarterly[1]["net_income"] if f.end == D(2021, 6, 30)).value == pytest.approx(good)


def test_avisa_anual_que_no_cuadra_con_sus_trimestres(monkeypatch: pytest.MonkeyPatch) -> None:
    from swing.core import factores
    from swing.core.factores import coherence_warnings

    monkeypatch.setattr(factores, "_MATERIAL_USD", 0.0)  # los datos de prueba son chicos

    data = _data()
    assert coherence_warnings(data, 1, D(2023, 6, 1)) == []
    good = data.annual[1]["net_income"][2022]
    # como MIDD: anual con otra base que los trimestres reexpresados; el Q4 deducido absorbe todo el desajuste
    data.annual[1]["net_income"][2022] = Fact(good.end, good.value * 5.0)
    data.quarterly[1]["net_income"] = [f for f in data.quarterly[1]["net_income"] if f.end != D(2022, 12, 31)]
    data.derived.clear()
    derive_fourth_quarters(data)
    warnings = coherence_warnings(data, 1, D(2023, 6, 1))
    assert len(warnings) == 1 and warnings[0].startswith("utilidad neta") and "deducido" in warnings[0]
