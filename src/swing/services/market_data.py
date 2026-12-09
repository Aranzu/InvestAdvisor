"""Construccion de la capa de datos de mercado (velas, FX, earnings, RS).

Helpers puros de I/O que el CLI usa para armar el ``MarketSnapshot``: no deciden
nada de estrategia, solo resuelven que datos hay y declaran lo que falta.
"""

from __future__ import annotations

import datetime as dt

import typer

from swing.adapters.cache import CacheError
from swing.adapters.data_yahoo import MARKET_TZ, DataUnavailable, YahooDataProvider
from swing.adapters.dividends import SplitsCache, confirmed_split
from swing.adapters.parallel import parallel_map
from swing.core.analysis import Quote
from swing.core.calendar import SessionCalendar
from swing.core.dataquality import find_unadjusted_jumps
from swing.core.market import PriceSeries
from swing.core.report import PositionReport

#: Cierre de NYSE en hora local del mercado. El nucleo razona en sesiones, no en
#: horas de reloj; solo el diagnostico y la frescura necesitan esta hora.
MARKET_CLOSE_NY = dt.time(hour=16)


def last_closed_session(calendar: SessionCalendar, min_minutes_after_close: int) -> dt.date:
    """Ultima sesion con vela cerrada (D3): la de hoy solo cuenta tras el margen.

    Antes del cierre, la fila de hoy que entrega el proveedor es una vela en curso
    (a veces incoherente); usarla seria operar con datos incompletos.
    """
    now_ny = dt.datetime.now(tz=MARKET_TZ)
    last = calendar.last_session_on_or_before(now_ny.date())
    closed = dt.datetime.combine(last, MARKET_CLOSE_NY, tzinfo=MARKET_TZ) + dt.timedelta(
        minutes=min_minutes_after_close
    )
    return last if now_ny >= closed else calendar.previous_session(last)


def collect_series(
    provider: YahooDataProvider,
    tickers: list[str],
    start: dt.date,
    end: dt.date,
) -> tuple[dict[str, PriceSeries], list[str]]:
    """Velas de ``[start, end]`` por ticker; los que no llegan se declaran, no se inventan.

    Una vela contraditoria (p. ej. ``open > high``) de un ticker no puede tumbar el
    barrido de todo el universo: ese ticker queda sin datos y se declara.
    """

    def fetch(ticker: str) -> PriceSeries | None:
        try:
            bars = provider.daily_bars(ticker, start=start, end=end)
        except (CacheError, DataUnavailable, ValueError):
            return None
        return None if bars.is_empty else bars

    series: dict[str, PriceSeries] = {}
    missing: list[str] = []
    for ticker, bars in zip(tickers, parallel_map(fetch, tickers), strict=True):
        if bars is None:
            missing.append(ticker)
        else:
            series[ticker] = bars
    return series, missing


def warn_jumps(series: dict[str, PriceSeries], splits: SplitsCache | None = None) -> list[str]:
    """Avisa de saltos no ajustados (splits sin reexpresar) sin reescalar en vivo (D6). Devuelve los tickers avisados.

    En vivo el motor no reescala en silencio. Con ``splits`` (los splits que publica Yahoo) cada salto se confirma: si
    no hay un split publicado cerca de la fecha, fue un movimiento real del precio (p. ej. CNC -40 % en julio de 2025)
    y no se avisa como error de datos. Sin esa lista (o sin red) se avisan todos, como antes. Los indices (``^VIX``,
    ``^TNX``) quedan fuera: no pueden partirse.
    """
    suspects = {
        name: jumps for name, bars in series.items() if not name.startswith("^") and (jumps := find_unadjusted_jumps(bars))
    }
    jumped: list[str] = []
    real: list[str] = []
    for name, jumps in sorted(suspects.items()):
        published = splits.get(name) if splits is not None else None
        if published is None:
            jumped.append(name)
        elif any(confirmed_split(day, published) for day, _ in jumps):
            jumped.append(name)
        else:
            real.append(name)
    if jumped:
        typer.secho(
            f"  aviso: salto no ajustado (split publicado sin reexpresar en la cache) en {', '.join(jumped)}; "
            "en vivo no se reescala, revisar antes de operar (DATA_GAP)",
            fg=typer.colors.YELLOW,
        )
    if real:
        typer.echo(f"  saltos grandes sin split publicado (movimientos reales, no error de datos): {', '.join(real)}")
    return jumped


def live_fx(provider: YahooDataProvider, today: dt.date) -> float | None:
    try:
        return provider.fx_usdclp(today)
    except (CacheError, DataUnavailable, ValueError):
        return None


def live_quotes(model: PositionReport, provider: YahooDataProvider, today: dt.date) -> dict[str, Quote]:
    """Precio de cierre y earnings por ticker de hoy. Lo que falte queda sin cotizar:
    el analisis cae al precio del reporte y lo declara (fail-closed, no inventa).

    El ``ValueError`` de una vela en curso contraditoria (``open`` fuera del rango,
    tipico antes del cierre: ver ``last_closed_session``) se trata como un dato
    faltante: ese ticker queda sin cotizar en vivo, no tumba el barrido del resto.
    """
    quotes: dict[str, Quote] = {}
    stale: list[str] = []
    start = today - dt.timedelta(days=45)
    for ticker in sorted({lot.ticker for lot in model.lots}):
        try:
            series = provider.daily_bars(ticker, start=start, end=today)
            price = series.last_close
            earnings = provider.earnings(ticker)
        except (CacheError, DataUnavailable, ValueError):
            continue
        if price is None:
            continue
        if series.last_date is None or series.last_date < today:
            # Yahoo a veces aun no publica la vela del dia: valorar con la anterior mezcla cierres de dos dias.
            stale.append(ticker)
            continue
        quotes[ticker] = Quote(
            price_usd=price,
            price_source="provider",
            earnings_date=earnings.date if not earnings.is_missing else None,
            earnings_known=not earnings.is_missing,
            earnings_confirmed=earnings.confirmed,
        )
    if stale:
        typer.secho(
            f"  aviso: sin vela del {today} en {', '.join(stale)}; se valoran con el precio del reporte. Repite `stats` en unos minutos.",
            fg=typer.colors.YELLOW,
        )
    return quotes


def implied_fx(model: PositionReport) -> float:
    """FX implicito del reporte: valor CLP / (volumen x precio USD), o 1.0 sin dato."""
    numerator = sum(lot.value_clp for lot in model.lots if lot.price_usd)
    denominator = sum(lot.volume * lot.price_usd for lot in model.lots if lot.price_usd)
    return numerator / denominator if denominator > 0.0 else 1.0
