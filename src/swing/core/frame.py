"""Indicadores por ticker: ``IndicatorFrame`` calcula una vez las medias moviles, el ATR y el resto, y se
indexa por posicion; ``relative_strength_percentiles`` ordena el universo por retorno (screen).
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

import numpy as np
import pandas as pd

from swing.core.indicators import (
    atr,
    highest,
    lowest,
    rsi,
    sma,
)
from swing.core.market import PriceSeries
from swing.core.models import (
    StrategyConfig,
)

#: Ventana de la SMA200 para la pendiente (seccion 5.2, puerta G1).
SMA200_SLOPE_DAYS = 20

#: Ventanas de los indicadores por ticker (secciones 5.2 y 5.3). Son fijas por
#: playbook, no parametros de config: si cambian, cambia la estrategia.
SMA200_PERIOD = 200
SMA50_PERIOD = 50
SMA20_PERIOD = 20
HIGH20_PERIOD = 20
AVG_VOL20_PERIOD = 20
ADV_PERIOD = 50
SESSIONS_52_WEEKS = 252

#: Tolerancia "cerca de la SMA20" del setup pullback (seccion 5.3), en ATR.
NEAR_SMA20_ATR = 0.5

#: Meseta de confirmacion de volumen del setup pullback (seccion 5.3).
SETUP_MIN_VOLUME_RATIO = 1.2

#: Tema de respaldo cuando un ticker no esta en ``themes.yaml`` (seccion 5.8).
DEFAULT_THEME = "sin_tema"


# --------------------------------------------------------------------------- #
# Indicadores por ticker
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class IndicatorFrame:
    """Indicadores precalculados sobre la serie **reescalada** (D6).

    ``features_at(i)`` devuelve la foto en la barra ``i`` de la serie original:
    es la forma de pedir "los indicadores del cierre de tal sesion" sin recalcular
    nada por dia. Los campos se resuelven a ``None`` cuando el indicador aun no
    tiene historia: el motor distingue "no pasa" de "no se puede saber" (D1).
    """

    ticker: str
    close: pd.Series
    high: pd.Series
    low: pd.Series
    volume: pd.Series
    sma200: pd.Series
    sma50: pd.Series
    sma20: pd.Series
    atr: pd.Series
    rsi: pd.Series
    swing_low10: pd.Series
    high20: pd.Series
    low52: pd.Series
    high52: pd.Series
    adv_usd: pd.Series
    avg_vol20: pd.Series

    @classmethod
    def build(cls, series: PriceSeries, strategy: StrategyConfig) -> IndicatorFrame | None:
        """Arma el frame sobre la serie reescalada. ``None`` con menos de 1 vela."""
        if series.is_empty or series.first_date is None:
            return None
        closes = series.closes()
        highs = series.highs()
        lows = series.lows()
        volumes = series.volumes()
        indicators = strategy.indicators
        return cls(
            ticker=series.ticker,
            close=closes,
            high=highs,
            low=lows,
            volume=volumes,
            sma200=sma(closes, SMA200_PERIOD),
            sma50=sma(closes, SMA50_PERIOD),
            sma20=sma(closes, SMA20_PERIOD),
            atr=atr(highs, lows, closes, indicators.atr_period),
            rsi=rsi(closes, indicators.atr_period),
            swing_low10=lowest(lows, indicators.swing_low_days),
            high20=highest(highs, HIGH20_PERIOD),
            low52=lowest(lows, SESSIONS_52_WEEKS),
            high52=highest(highs, SESSIONS_52_WEEKS),
            adv_usd=sma(closes * volumes, ADV_PERIOD),
            avg_vol20=sma(volumes, AVG_VOL20_PERIOD),
        )

    @property
    def n(self) -> int:
        return len(self.close)

    @property
    def last_index(self) -> int:
        return self.n - 1

    def features_at(self, i: int) -> TickerFeatures | None:
        """Foto de los indicadores en la barra ``i`` de la serie original."""
        if not 0 <= i < self.n:
            return None
        prev200 = self.sma200.iloc[i - SMA200_SLOPE_DAYS] if (i - SMA200_SLOPE_DAYS) >= 0 else np.nan
        return TickerFeatures(
            ticker=self.ticker,
            date=self.close.index[i].date(),
            close=_num(self.close.iloc[i]),
            high=_num(self.high.iloc[i]),
            volume=_num(self.volume.iloc[i]),
            sma200=_num(self.sma200.iloc[i]),
            sma200_prev20=_num(prev200),
            sma50=_num(self.sma50.iloc[i]),
            sma20=_num(self.sma20.iloc[i]),
            atr=_num(self.atr.iloc[i]),
            rsi=_num(self.rsi.iloc[i]),
            swing_low10=_num(self.swing_low10.iloc[i]),
            low52=_num(self.low52.iloc[i]),
            high52=_num(self.high52.iloc[i]),
            high20=_num(self.high20.iloc[i]),
            adv_usd=_num(self.adv_usd.iloc[i]),
            avg_vol20=_num(self.avg_vol20.iloc[i]),
        )

    def returns(self, lookback: int) -> float | None:
        """Retorno (multiplicativo) a ``lookback`` barras, si alcanza la historia."""
        i = self.n - 1
        if i - lookback < 0:
            return None
        base = self.close.iloc[i - lookback]
        if not isinstance(base, float) or base <= 0.0:
            return None
        return float(self.close.iloc[i] / base)

    def returns_skipping(self, lookback: int, skip: int) -> float | None:
        """Retorno entre ``lookback`` y ``skip`` barras atras (momentum 12-1: 252 y 21)."""
        i = self.n - 1 - skip
        if i - (lookback - skip) < 0 or lookback <= skip:
            return None
        base = self.close.iloc[i - (lookback - skip)]
        if not isinstance(base, float) or base <= 0.0:
            return None
        return float(self.close.iloc[i] / base)


def _num(value: object) -> float | None:
    # np.int64/np.float32 no son int/float de Python: sin ellos un volumen entero de numpy daba None.
    if isinstance(value, (int, float, np.integer, np.floating)) and not pd.isna(value):
        return float(value)
    return None


@dataclass(frozen=True, slots=True)
class TickerFeatures:
    """La foto de una sesion para un ticker, tal como la usa el motor."""

    ticker: str
    date: dt.date
    close: float | None
    high: float | None
    volume: float | None
    sma200: float | None
    sma200_prev20: float | None
    sma50: float | None
    sma20: float | None
    atr: float | None
    rsi: float | None
    swing_low10: float | None
    low52: float | None
    high52: float | None
    high20: float | None
    adv_usd: float | None
    avg_vol20: float | None

    @property
    def usable(self) -> bool:
        return self.close is not None


def relative_strength_percentiles(
    frames: dict[str, IndicatorFrame],
    rs_lookback_days: int,
    skip_days: int = 0,
) -> dict[str, float]:
    """Percentil cross-sectional del retorno a ``rs_lookback_days`` (puerta G4).

    El percentil se calcula **dentro del universo** de frames: es el mismo
    universo con el que se corre y cambiarlo cambia que se compra (D2). Solo
    cuentan los tickers con historia suficiente; un ticker nuevo simplemente no
    tiene percentil y la puerta le produce ``INDICATOR_NOT_READY``.
    """
    values: dict[str, float] = {}
    for ticker, frame in frames.items():
        ret = frame.returns_skipping(rs_lookback_days, skip_days) if skip_days else frame.returns(rs_lookback_days)
        if ret is not None:
            values[ticker] = ret
    if not values:
        return {}
    ordered = sorted(values.values())
    n = len(ordered)
    out: dict[str, float] = {}
    import bisect

    for ticker, ret in values.items():
        count = bisect.bisect_right(ordered, ret)
        out[ticker] = count / n * 100.0
    return out


# --------------------------------------------------------------------------- #
# Snapshot y contexto de la decision
# --------------------------------------------------------------------------- #
