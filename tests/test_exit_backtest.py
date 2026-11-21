"""Backtest de salidas: simulacion de una operacion, metricas y bootstrap por cluster."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from swing.adapters.config_loader import load_v11
from swing.core import exit_backtest as bt
from swing.core.models import V11Config


@pytest.fixture
def cfg() -> V11Config:
    loaded = load_v11()
    assert loaded is not None
    return loaded


def _bars(closes: list[float], atr_pct: float = 0.02) -> bt.Bars:
    close = np.array(closes, dtype=float)
    n = len(close)
    open_ = np.concatenate(([close[0]], close[:-1]))  # abre en el cierre previo (sin gap salvo el del dato)
    high = np.maximum(open_, close)
    low = np.minimum(open_, close)
    high_20 = np.array([high[max(0, i - 19) : i + 1].max() for i in range(n)])
    sma200 = np.array([close[max(0, i - 199) : i + 1].mean() for i in range(n)])
    return bt.Bars(
        "AAA", np.arange(n, dtype=np.int64) + 700_000, open_, high, low, close, close * atr_pct, high_20, sma200
    )


def _flat(n: int = 300, price: float = 100.0) -> list[float]:
    return [price] * n


def test_sin_stop_devuelve_el_retorno_del_horizonte(cfg: V11Config) -> None:
    closes = _flat(300) + [100 + i for i in range(60)] + [160.0] * 20
    bars = _bars(closes)
    out = bt.simulate_trade(bars, 299, None, horizon=60)
    assert out is not None
    assert out.kind == bt.EXIT_HORIZON
    assert out.ret == pytest.approx(0.59, abs=0.02)


def test_un_gap_bajo_el_stop_se_vende_a_la_apertura_siguiente(cfg: V11Config) -> None:
    # Stop inicial = 100 x (1 - 3 x 2 %) = 94. El cierre de 80 lo rompe y el gap se paga: vende a 80, no a 94.
    closes = _flat(300) + [100.0, 100.0, 80.0, 79.0] + [79.0] * 100
    bars = _bars(closes)
    out = bt.simulate_trade(bars, 299, bt.variant_config(cfg, "solo_stop_inicial"), horizon=40)
    assert out is not None
    assert out.kind == bt.EXIT_INITIAL
    assert out.exit_price == pytest.approx(80.0)  # apertura de la rueda siguiente al cierre bajo el stop
    assert out.ret == pytest.approx(-0.20)


def test_la_proteccion_asegura_ganancia_que_el_stop_inicial_regala(cfg: V11Config) -> None:
    # Sube a 140 (+40 %) y vuelve a 100: solo con stop inicial devuelve todo; la escalera sale con ganancia.
    up = [100 + 2 * i for i in range(21)]  # 100 -> 140
    down = [140 - 2 * i for i in range(1, 21)]  # 138 -> 100
    bars = _bars(_flat(300) + up + down + [100.0] * 80)
    plain = bt.simulate_trade(bars, 299, bt.variant_config(cfg, "solo_stop_inicial"), horizon=100)
    locked = bt.simulate_trade(bars, 299, bt.variant_config(cfg, "actual"), horizon=100)
    assert plain is not None and locked is not None
    assert locked.ret > plain.ret + 0.10
    assert locked.kind == bt.EXIT_PROTECTIVE
    assert locked.mfe == pytest.approx(0.40, abs=0.02)


def test_sin_historia_suficiente_no_hay_senales() -> None:
    assert bt.signal_indices(_bars(_flat(100)), step=21, horizon=60) == []


def test_un_salto_de_dato_excluye_la_entrada() -> None:
    closes = _flat(300) + [100.0] * 20 + [30.0] + [30.0] * 200  # -70 %: split sin ajustar
    bars = _bars(closes)
    assert all(not (i0 < 320 <= i0 + 62) for i0 in bt.signal_indices(bars, step=5, horizon=60, trend_filter=False))


def test_summarize_y_bootstrap_pareado() -> None:
    ret = np.array([0.10, -0.05, 0.20, -0.10])
    stats = bt.summarize(
        ret,
        np.array([10.0, 5.0, 20.0, 8.0]),
        np.array([0.2, 0.0, 0.3, 0.05]),
        np.array([2, 1, 0, 1]),
        np.array([0.05, 0.0, np.nan, 0.15]),
    )
    assert stats["mean"] == pytest.approx(0.0375)
    assert stats["win_rate"] == 0.5
    assert stats["profit_factor"] == pytest.approx(0.30 / 0.15)
    assert stats["loss_over_20"] == 0.0
    cluster = np.array([0, 0, 1, 1])
    point, lo, hi = bt.cluster_bootstrap_diff(ret, ret, cluster, draws=200)
    assert (point, lo, hi) == (0.0, 0.0, 0.0)
    point, lo, hi = bt.cluster_bootstrap_diff(ret + 0.02, ret, cluster, draws=200)
    assert point == pytest.approx(0.02) and lo == pytest.approx(0.02) and hi == pytest.approx(0.02)


def test_run_ticker_es_pareado(cfg: V11Config) -> None:
    closes = [100 + 0.05 * i for i in range(700)]
    bars = _bars(closes)
    variants = [("sin_stop", None), ("actual", bt.variant_config(cfg, "actual"))]
    out = bt.run_ticker(bars, variants, step=40, horizon=60)
    assert len(out["signal"]) > 0
    assert len(out["sin_stop"]["ret"]) == len(out["actual"]["ret"]) == len(out["signal"])


def _write_cache(root, ticker: str, seed: int, drift: float, n: int = 900) -> None:
    rng = np.random.default_rng(seed)
    close = 100 * np.cumprod(1 + rng.normal(drift, 0.015, n))
    open_ = np.concatenate(([close[0]], close[:-1]))
    high = np.maximum(open_, close) * 1.004
    low = np.minimum(open_, close) * 0.996
    dates = np.datetime64("2019-01-01") + np.arange(n)
    lines = ["date,open,high,low,close,volume"] + [
        f"{d},{o:.4f},{h:.4f},{lo:.4f},{c:.4f},1000000"
        for d, o, h, lo, c in zip(dates, open_, high, low, close, strict=True)
    ]
    (root / f"{ticker}.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_el_informe_del_backtest_se_arma_de_punta_a_punta(tmp_path, cfg: V11Config) -> None:
    from swing.services import exit_backtest as service

    for index, ticker in enumerate(("AAA", "BBB", "CCC", "SPY")):
        _write_cache(tmp_path, ticker, seed=index + 1, drift=0.0006)
    report = service.run_report(
        cache_dir=tmp_path,
        tickers=["AAA", "BBB", "CCC", "NOEXISTE"],
        base=cfg,
        horizons=(60,),
        step=30,
        workers=1,
        grid=True,
    )
    for heading in (
        "# Backtest de las reglas de salida",
        "## Horizonte de 60 ruedas",
        "Solo stop inicial (R2)",
        "### Por regimen de mercado",
        "## Sensibilidad: break-even",
        "## Sensibilidad: stop inicial y Chandelier",
        "Por epoca de entrada",
    ):
        assert heading in report
    assert "faltan o con poca historia: 1" in report  # NOEXISTE no tiene cache


def test_validar_escribe_el_informe_con_velas_sinteticas(tmp_path: Path) -> None:
    import numpy as np
    import pandas as pd
    from typer.testing import CliRunner

    from swing import cli

    bars = tmp_path / "bars"
    bars.mkdir()
    dates = pd.bdate_range("2008-01-02", periods=1200)
    rng = np.random.default_rng(1)
    for name in ("SPY", "AAA", "BBB", "CCC"):
        close = 100 * np.exp(np.cumsum(rng.normal(0.0004, 0.01, len(dates))))
        frame = pd.DataFrame(
            {
                "date": dates,
                "open": close,
                "high": close * 1.01,
                "low": close * 0.99,
                "close": close,
                "volume": 1_000_000,
            }
        )
        frame.to_csv(bars / f"{name}.csv", index=False)
    factors = tmp_path / "factors.yaml"
    factors.write_text("factors:\n  ia_ampliada:\n    tickers: [AAA]\n", encoding="utf-8")
    result = CliRunner().invoke(cli.app, ["validar", "--config-dir", str(tmp_path), "--cache-dir", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "Validacion escrita" in result.output
