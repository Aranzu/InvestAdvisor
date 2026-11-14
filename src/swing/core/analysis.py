"""Analisis de cartera sobre el reporte de posiciones (el objetivo, en un solo punto).

Toma el ``PositionReport`` (``core/report.py``), una foto de mercado (precios y
earnings de hoy, o el propio reporte en modo offline) y la configuracion de
``strategy.yaml``, y devuelve:

- la valuacion actualizada (peso sobre el equity, P/L separado en precio y FX),
- los hallazgos contra los mismos topes que el motor (``core/portfolio`` y las
  reglas de ``strategy.yaml``),
- las acciones sugeridas y los ``CAP_TRIM`` cuando aplican,
- el informe en Markdown.

Todo es puro: los numeros llegan entrados, este modulo no toca disco ni red.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from dataclasses import dataclass, field, replace

from swing.core.calendar import SessionCalendar
from swing.core.dataquality import sessions_to_earnings
from swing.core.models import StrategyConfig
from swing.core.report import (
    BookPosition,
    ClosedStats,
    PositionReport,
    closed_stats,
    deposits_clp,
    dividends_net_clp,
    group_closed,
    group_open,
)


@dataclass(frozen=True, slots=True)
class ExtMarket:
    """Cotizacion de horario extendido (pre/after market) de un ticker.

    Los cambios van en la misma unidad que el resto del informe: ``change`` en
    la moneda del activo y ``change_pct`` en **puntos porcentuales** (0.95 =
    +0.95 %). ``time_iso`` es el instante de la ultima publicacion en UTC y
    ``source`` la fuente; son ``None`` cuando la fuente no los trajo. Best
    effort por diseno: el campo que falte queda ``None`` y se muestra ``-``,
    nunca se inventa un precio de horario extendido.
    """

    price: float | None = None
    change: float | None = None
    change_pct: float | None = None
    volume: int | None = None
    time_iso: str | None = None
    source: str | None = None


@dataclass(frozen=True, slots=True)
class Quote:
    """Cotizacion de un ticker el dia ``Market.today``.

    ``pre_market``/``after_market`` son la foto de horario extendido si la
    fuente la publico (Yahoo lo hace en ``info``); ``None`` cuando no hay dato
    o cuando el mercado no tiene sesion extendida abierta, que es lo normal en
    una corrida de cache offline.
    """

    price_usd: float | None
    price_source: str
    earnings_date: dt.date | None
    earnings_known: bool
    earnings_confirmed: bool = False
    pre_market: ExtMarket | None = None
    after_market: ExtMarket | None = None


@dataclass(frozen=True, slots=True)
class Market:
    """Foto de mercado: precios, earnings y FX del dia de la evaluacion.

    ``mode`` dice de donde salio: ``live`` (proveedor) o ``reporte`` (offline; los
    datos son los del propio export). Con ``fx=None`` la valuacion usa el FX
    implicito de apertura de cada posicion y lo declara. ``quotes`` vacio en
    offline: el analisis cae a los precios del reporte y declara que lo hizo.
    """

    today: dt.date
    fx: float | None
    fx_source: str
    quotes: Mapping[str, Quote] = field(default_factory=dict)
    mode: str = "live"


@dataclass(frozen=True, slots=True)
class PositionView:
    """Una posicion abierta valuada al dia de la evaluacion."""

    ticker: str
    name: str
    theme: str
    theme_origin: str
    volume: float
    value_clp: float
    weight_pct: float
    cost_clp: float
    pl_clp: float
    price_effect_clp: float
    fx_effect_clp: float
    price_usd: float
    price_source: str
    open_price_usd: float
    open_date: dt.date
    sessions_open: int
    stop_usd: float | None
    earnings_date: dt.date | None
    earnings_known: bool
    earnings_confirmed: bool
    earnings_sessions: int | None
    verdict: str = ""  # se resuelve al final del analisis, sobre las acciones
    verdict_reason: str = ""


@dataclass(frozen=True, slots=True)
class Analysis:
    account: str
    generated_at: dt.datetime
    today: dt.date
    mode: str
    fx: float | None
    fx_source: str
    cash_clp: float
    positions_value_clp: float
    equity_clp: float
    deposits_clp: float
    realized_clp: float
    unrealized_clp: float
    dividends_net_clp: float
    price_effect_clp: float
    fx_effect_clp: float
    closed: ClosedStats
    positions: tuple[PositionView, ...]
    theme_weights_pct: dict[str, float]


def _report_fx(report: PositionReport) -> float | None:
    """FX implicito del reporte: valor CLP / (volumen x precio USD)."""
    numerator = 0.0
    denominator = 0.0
    for lot in report.lots:
        if lot.price_usd and lot.price_usd > 0.0:
            numerator += lot.value_clp
            denominator += lot.volume * lot.price_usd
    if denominator > 0.0:
        return numerator / denominator
    for row in report.closed:
        if row.close_fx:
            return row.close_fx
    return None


def _position_fx(position: BookPosition) -> float | None:
    """FX implicito de apertura: costo CLP / (volumen x precio USD)."""
    if position.volume <= 0.0 or position.open_price_usd <= 0.0:
        return None
    return position.cost_clp / (position.volume * position.open_price_usd)


def _resolve_theme(
    ticker: str,
    themes: Mapping[str, str],
    sectors: Mapping[str, str] | None,
) -> tuple[str, str]:
    """Tema del ticker: ``config`` si esta en ``themes.yaml``, si no el sector que
    trae el proveedor de datos, y si falta todo, ``sin_tema`` declarado (seccion
    5.8: el tema de la fuente se declara, no se inventa)."""
    if ticker in themes:
        return themes[ticker], "config"
    if sectors and ticker in sectors:
        return sectors[ticker], "proveedor"
    return "sin_tema", "sin tema"


def _valuar(
    position: BookPosition,
    quote: Quote,
    fx: float | None,
) -> tuple[float, float, float, float, float, str]:
    """Valor, P/L, efecto precio, efecto FX y fuente del precio para un ticker."""
    price = quote.price_usd
    price_source = quote.price_source
    if price is None and position.report_price_usd is not None:
        price = position.report_price_usd
        price_source = "reporte"
    fx_open = _position_fx(position)
    if price is None or fx is None:
        # Sin precio o sin FX no se fabrica un P/L: el numero duro es el del
        # reporte y asi se declara.
        return (
            position.report_value_clp,
            position.report_profit_clp,
            0.0,
            0.0,
            price if price is not None else 0.0,
            price_source,
        )
    value = position.volume * price * fx
    pl = value - position.cost_clp
    if fx_open is not None:
        price_effect = position.volume * (price - position.open_price_usd) * fx_open
        fx_effect = pl - price_effect
    else:
        price_effect = 0.0
        fx_effect = pl
    return value, pl, price_effect, fx_effect, price, price_source


def analyze(
    report: PositionReport,
    market: Market,
    strategy: StrategyConfig,
    themes: Mapping[str, str],
    *,
    sectors: Mapping[str, str] | None = None,
) -> Analysis:
    """Evalua el reporte contra la configuracion y devuelve el analisis completo."""
    calendar = SessionCalendar.us()
    book = group_open(report.lots)
    stats = closed_stats(group_closed(report.closed), calendar)

    cash = report.cash_balance_clp
    fx = market.fx
    fx_source = market.fx_source
    if fx is None:
        fx = _report_fx(report)
        fx_source = "implicito del reporte"

    views: list[PositionView] = []
    value_sum = 0.0
    pl_sum = 0.0
    price_effect_sum = 0.0
    fx_effect_sum = 0.0

    for position in book:
        quote = market.quotes.get(position.ticker, Quote(None, "sin dato", None, False))
        value, pl, price_effect, fx_effect, price, price_source = _valuar(position, quote, fx)
        sessions_open = calendar.sessions_between(position.open_date, market.today)
        earnings_sessions = (
            sessions_to_earnings(calendar, market.today, quote.earnings_date) if quote.earnings_known else None
        )
        views.append(
            PositionView(
                ticker=position.ticker,
                name=position.name,
                theme="",  # se resuelve abajo, con el equity ya cerrado
                theme_origin="",
                volume=position.volume,
                value_clp=value,
                weight_pct=0.0,
                cost_clp=position.cost_clp,
                pl_clp=pl,
                price_effect_clp=price_effect,
                fx_effect_clp=fx_effect,
                price_usd=price,
                price_source=price_source,
                open_price_usd=position.open_price_usd,
                open_date=position.open_date,
                sessions_open=sessions_open,
                stop_usd=position.stop_usd,
                earnings_date=quote.earnings_date,
                earnings_known=quote.earnings_known,
                earnings_confirmed=quote.earnings_confirmed,
                earnings_sessions=earnings_sessions,
            )
        )
        value_sum += value
        pl_sum += pl
        price_effect_sum += price_effect
        fx_effect_sum += fx_effect

    equity = cash + value_sum
    views = [
        replace(
            view,
            theme=_resolve_theme(view.ticker, themes, sectors)[0],
            theme_origin=_resolve_theme(view.ticker, themes, sectors)[1],
            weight_pct=_weight_pct(view.value_clp, equity),
        )
        for view in views
    ]

    weights: dict[str, float] = {}
    for view in views:
        weights[view.theme] = weights.get(view.theme, 0.0) + view.weight_pct
    positions = tuple(views)

    return Analysis(
        account=report.account,
        generated_at=report.generated_at,
        today=market.today,
        mode=market.mode,
        fx=fx,
        fx_source=fx_source,
        cash_clp=cash,
        positions_value_clp=value_sum,
        equity_clp=equity,
        deposits_clp=deposits_clp(report),
        realized_clp=stats.total_clp,
        unrealized_clp=pl_sum,
        dividends_net_clp=dividends_net_clp(report),
        price_effect_clp=price_effect_sum,
        fx_effect_clp=fx_effect_sum,
        closed=stats,
        positions=positions,
        theme_weights_pct=weights,
    )


def _weight_pct(value_clp: float, equity_clp: float) -> float:
    if equity_clp <= 0.0:
        return 0.0
    return value_clp / equity_clp * 100.0
