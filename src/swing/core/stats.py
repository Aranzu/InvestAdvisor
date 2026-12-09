"""Informe de estadisticas por posicion abierta (campos tipo Finviz).

Modulo **puro**: recibe los datos ya resueltos (contexto de la posicion y un
diccionario de campos por ticker) y devuelve el informe en Markdown. No toca red,
disco ni reloj: el ensamblado vive en ``services/stats``.

El objetivo no es decidir nada, es **reunir la mayor cantidad de informacion
util** de cada posicion para un analisis posterior: valuacion, rentabilidad,
salud financiera, crecimiento, dividendos, tecnico, desempeno, liquidez,
propiedad y analistas, mas una seccion final con las **compras y ventas de
insiders** (Form 4) recientes y su neto. Las claves canonicas coinciden con las que normaliza el
adaptador de Finviz y con las derivadas de Yahoo, de modo que las dos fuentes se
pueden mezclar sin renombrar nada.

Convenciones de unidad (fijas, para que mezclar fuentes no sume errores):

- Todo lo que es porcentaje va en **puntos porcentuales** (25.0 = 25 %).
- Los multiplos (P/E, PEG, P/B, Deuda/Equity, Beta, ...) van como **razon**.
- Los montos van en su moneda de origen (USD salvo lo marcado CLP).
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from swing.core import intel as intel_view
from swing.core.commodities import Commodity
from swing.core.market_context import MarketInstrument, MarketRegime

#: Como se formatea un campo. Ver ``_format``. ``qty`` = cantidad con 4 decimales
#: (acciones fraccionarias); ``int`` = conteo sin decimales (volumen).
FORMATS = frozenset({"text", "int", "qty", "num", "pct", "pct_signed", "ratio", "money", "clp"})

#: Version del contrato JSON de ``StatsReport``. Sube cuando cambia la forma.
STATS_SCHEMA = 11

#: Ventana (dias de calendario) de las transacciones de insiders que entran al informe.
#: Vive aca porque el render la cita y ``services`` la usa para filtrar: una sola
#: fuente para el numero y el texto.
INSIDER_WINDOW_DAYS = 90

#: Margen operativo Y/Y (pb) desde el cual se avisa que esta cerca del umbral V1 de -300 pb.
MARGIN_NEAR_BPS = -250.0


@dataclass(frozen=True, slots=True)
class FieldSpec:
    """Una columna del informe: clave canonica, etiqueta, formato y rol.

    El ``role`` dice para que sirve el campo y controla que se ve por defecto:

    - ``decision``: alimenta mantener/vender (reglas de entrada y salida);
    - ``levels``: niveles reales (stop, meta, distancias, riesgo);
    - ``score``: alimenta el puntaje, los ejes y los disparadores;
    - ``context``: informativo (dividendo, desempeno, liquidez, propiedad,
      insiders); se **oculta** salvo ``show_context=True``.

    El valor por omision es ``context``: un campo nuevo sin rol no se cuela en el
    informe curado, hay que declararlo.
    """

    key: str
    label: str
    kind: str
    role: str = "context"


#: Roles validos de un ``FieldSpec`` (``stats.ROLES``).
ROLES = frozenset({"decision", "levels", "score", "context"})


#: Contexto de la posicion: lo que no sale de una fuente externa sino del broker.
POSITION_FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec("name", "Empresa", "text", role="decision"),
    FieldSpec("theme", "Tema", "text", role="decision"),
    FieldSpec("volume", "Acciones", "qty", role="decision"),
    FieldSpec("cost_clp", "Costo CLP", "clp", role="decision"),
    FieldSpec("value_clp", "Valor CLP", "clp", role="decision"),
    FieldSpec("price_usd", "Precio", "num", role="decision"),
    FieldSpec("price_source", "Fuente", "text", role="decision"),
    FieldSpec("pl_clp", "P/L CLP", "clp", role="decision"),
    FieldSpec("price_effect_clp", "Ef. precio", "clp", role="decision"),
    FieldSpec("fx_effect_clp", "Ef. FX", "clp", role="decision"),
    FieldSpec("entry_usd", "Entrada USD", "num", role="decision"),
    FieldSpec("first_entry", "Primera entrada", "text", role="decision"),
    FieldSpec("days_since_first_entry", "Dias desde entrada", "int", role="decision"),
    FieldSpec("ret_usd_pct", "Ret. USD", "pct_signed", role="decision"),
    FieldSpec("ret_clp_pct", "Ret. CLP", "pct_signed", role="decision"),
    FieldSpec("weight_pct", "Peso pat", "pct", role="decision"),
    FieldSpec("weight_invested_pct", "Peso inv", "pct", role="context"),
    FieldSpec("sessions_open", "Sesiones", "int", role="decision"),
    FieldSpec("earnings", "Earnings", "text", role="decision"),
    FieldSpec("lots", "Lotes", "int", role="decision"),
    FieldSpec("last_lot_date", "Ultimo lote", "text", role="decision"),
    FieldSpec("last_lot_price", "Precio ultimo lote", "num", role="decision"),
    FieldSpec("last_lot_vs_entry_pct", "Ultimo vs entrada", "pct_signed", role="decision"),
    FieldSpec("averaged_down", "Promedio a la baja", "text", role="decision"),
    FieldSpec("avg_down_lot_date", "Lote promedio a la baja", "text", role="decision"),
    FieldSpec("avg_down_lot_price", "Precio lote promedio", "num", role="decision"),
)

#: Secciones de campos externos, en el orden en que se leen.
SECTIONS: tuple[tuple[str, tuple[FieldSpec, ...]], ...] = (
    (
        "Valoracion",
        (
            FieldSpec("pe", "P/E", "ratio", role="score"),
            FieldSpec("forward_pe", "Fwd P/E", "ratio", role="score"),
            FieldSpec("peg", "PEG", "ratio", role="score"),
            FieldSpec("ps", "P/S", "ratio", role="score"),
            FieldSpec("pb", "P/B", "ratio", role="score"),
            FieldSpec("pfcf", "P/FCF", "ratio", role="score"),
            FieldSpec("eps_ttm", "EPS ttm", "num", role="score"),
            FieldSpec("eps_forward", "EPS fwd", "num", role="score"),
            FieldSpec("eps_next_y", "EPS prox Y", "pct", role="score"),
            FieldSpec("eps_next_q", "EPS prox Q", "pct", role="score"),
            FieldSpec("eps_next_5y", "EPS prox 5Y", "pct", role="score"),
        ),
    ),
    (
        "Rentabilidad",
        (
            FieldSpec("roe", "ROE", "pct", role="score"),
            FieldSpec("roa", "ROA", "pct", role="score"),
            FieldSpec("roic", "ROIC", "pct", role="score"),
            FieldSpec("gross_margin", "Margen bruto", "pct", role="score"),
            FieldSpec("oper_margin", "Margen oper.", "pct", role="score"),
            FieldSpec("profit_margin", "Margen neto", "pct", role="score"),
        ),
    ),
    (
        "Salud financiera",
        (
            FieldSpec("debt_to_equity", "Deuda/Eq", "ratio", role="score"),
            FieldSpec("lt_debt_to_equity", "Deuda LP/Eq", "ratio", role="score"),
            FieldSpec("current_ratio", "Current", "ratio", role="score"),
        ),
    ),
    (
        "Crecimiento",
        (
            FieldSpec("revenue_growth", "Ventas Y/Y", "pct", role="score"),
            FieldSpec("earnings_growth", "Util. Y/Y", "pct", role="score"),
            FieldSpec("sales_qq", "Ventas Q/Q", "pct", role="score"),
            FieldSpec("eps_qq", "EPS Q/Q", "pct", role="score"),
            FieldSpec("sales_past_5y", "Ventas 5Y", "pct", role="score"),
            FieldSpec("eps_growth_estimate", "EPS prox 5Y (est)", "pct", role="score"),
            FieldSpec("revenue_growth_estimate", "Ventas prox (est)", "pct", role="score"),
        ),
    ),
    (
        "Dividendos",
        (
            FieldSpec("dividend", "Dividendo/acc", "num"),
            FieldSpec("dividend_yield", "Yield", "pct"),
            FieldSpec("payout_ratio", "Payout", "pct"),
        ),
    ),
    (
        "Tecnico",
        (
            FieldSpec("beta", "Beta", "ratio", role="context"),
            FieldSpec("atr", "ATR(14)", "num", role="decision"),
            FieldSpec("atr_pct", "ATR %", "pct", role="decision"),
            FieldSpec("atr_pct_percentile", "ATR % pct 1a", "pct", role="decision"),
            FieldSpec("rs_1m_pct", "RS 1M vs SPY", "pct_signed", role="score"),
            FieldSpec("rs_3m_pct", "RS 3M vs SPY", "pct_signed", role="score"),
            FieldSpec("rs_pct", "RS 6M vs SPY", "pct_signed", role="score"),
            FieldSpec("rsi", "RSI(14)", "num", role="score"),
            FieldSpec("rsi_percentile", "RSI pct 1a", "pct", role="score"),
            FieldSpec("sma20", "SMA20", "num", role="score"),
            FieldSpec("sma50", "SMA50", "num", role="score"),
            FieldSpec("sma200", "SMA200", "num", role="score"),
            FieldSpec("price_vs_sma20_pct", "vs SMA20", "pct_signed", role="score"),
            FieldSpec("price_vs_sma50_pct", "vs SMA50", "pct_signed", role="score"),
            FieldSpec("price_vs_sma200_pct", "vs SMA200", "pct_signed", role="score"),
            FieldSpec("low_20", "Min 20 ses", "num", role="levels"),
            FieldSpec("high_20", "Max 20 ses", "num", role="levels"),
            FieldSpec("low_50", "Min 50 ses", "num", role="levels"),
            FieldSpec("high_50", "Max 50 ses", "num", role="levels"),
            FieldSpec("high_52w", "Max 52S", "num", role="levels"),
            FieldSpec("low_52w", "Min 52S", "num", role="levels"),
            FieldSpec("pct_to_52w_high", "Al max 52S", "pct_signed", role="score"),
            FieldSpec("pct_from_52w_low", "Del min 52S", "pct_signed", role="score"),
        ),
    ),
    (
        "Desempeno",
        (
            FieldSpec("perf_week", "1S", "pct_signed"),
            FieldSpec("perf_month", "1M", "pct_signed"),
            FieldSpec("perf_quarter", "3M", "pct_signed"),
            FieldSpec("perf_half", "6M", "pct_signed"),
            FieldSpec("perf_year", "12M", "pct_signed"),
            FieldSpec("perf_ytd", "YTD", "pct_signed"),
        ),
    ),
    (
        "Liquidez y propiedad",
        (
            FieldSpec("volume", "Volumen", "int", role="decision"),
            FieldSpec("avg_volume", "Vol medio", "int", role="decision"),
            FieldSpec("rel_volume", "Vol rel", "ratio", role="decision"),
            FieldSpec("float_shares", "Float", "money", role="context"),
            FieldSpec("short_float", "Short float", "pct", role="context"),
            FieldSpec("short_ratio", "Short ratio", "ratio", role="context"),
            FieldSpec("insider_own", "Insiders", "pct", role="context"),
            FieldSpec("inst_own", "Instituciones", "pct", role="context"),
        ),
    ),
    (
        "Analistas",
        (
            FieldSpec("recom", "Recom (1-5)", "ratio", role="score"),
            FieldSpec("recommendation_key", "Consenso", "text", role="score"),
            FieldSpec("target_price", "Objetivo", "num", role="decision"),
            FieldSpec("target_upside_pct", "Potencial", "pct_signed", role="score"),
            FieldSpec("target_as_of", "Fecha objetivo", "text", role="score"),
            FieldSpec("target_reliable", "Fiabilidad objetivo", "text", role="decision"),
            FieldSpec("last_analyst_revision_date", "Ultima revision", "text", role="score"),
            FieldSpec("analyst_count", "N analistas", "int", role="score"),
        ),
    ),
)


def all_field_keys() -> tuple[str, ...]:
    """Todas las claves de las secciones externas, sin repetir y en orden."""
    seen: dict[str, None] = {}
    for _, specs in SECTIONS:
        for spec in specs:
            seen.setdefault(spec.key, None)
    return tuple(seen)


@dataclass(frozen=True, slots=True)
class InsiderTrade:
    """Una transaccion de insider (Form 4) lista para el informe. Montos en USD."""

    date: dt.date | None
    owner: str
    relationship: str
    transaction: str
    price: float | None
    shares: float | None
    value: float | None


@dataclass(frozen=True, slots=True)
class InsiderNet:
    """Conteo de compras y ventas de insider y su valor neto (USD).

    ``net_value`` es ``compras - ventas`` y queda ``None`` si ninguna transaccion
    clasificada trae valor. Las transacciones que no son compra ni venta (p. ej.
    ``Option Exercise`` o ``Proposed Sale``) no entran al neto, pero siguen en la
    tabla de detalle.
    """

    buys: int = 0
    sells: int = 0
    net_value: float | None = None


def insider_net(trades: Sequence[InsiderTrade]) -> InsiderNet:
    """Neto de compras menos ventas de un lote ya filtrado por la ventana de insiders."""
    buys = [trade for trade in trades if _insider_is_buy(trade.transaction)]
    sells = [trade for trade in trades if _insider_is_sale(trade.transaction)]
    valued = [trade for trade in (*buys, *sells) if trade.value is not None]
    net = None
    if valued:
        net = sum(trade.value or 0.0 for trade in buys) - sum(trade.value or 0.0 for trade in sells)
    return InsiderNet(buys=len(buys), sells=len(sells), net_value=net)


def _insider_is_buy(transaction: str) -> bool:
    return transaction.strip().lower().startswith(("buy", "purchase"))


def _insider_is_sale(transaction: str) -> bool:
    return transaction.strip().lower().startswith(("sale", "sell"))


@dataclass(frozen=True, slots=True)
class PositionStats:
    """Una posicion abierta: su contexto (broker) y sus campos de mercado."""

    ticker: str
    context: Mapping[str, object]
    fields: Mapping[str, object]
    insider_trades: tuple[InsiderTrade, ...] = ()


@dataclass(frozen=True, slots=True)
class StatsReport:
    """El informe completo: cabecera de cuenta y una fila por posicion.

    Ademas de las filas, lleva el **paquete de mercado** con el que se armo, para
    que otros reportes (``review``) lo consuman sin volver a
    consultar Yahoo/Finviz. ``quotes`` y ``fundamentals`` guardan diccionarios JSON
    ya normalizados (no dataclasses) para que el informe se pueda serializar tal cual.
    """

    account: str
    today: dt.date
    mode: str
    fx: float | None
    fx_source: str
    equity_clp: float
    cash_clp: float
    positions_value_clp: float
    rows: tuple[PositionStats, ...]
    limitations: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    quotes: Mapping[str, Mapping[str, object]] = field(default_factory=dict)
    themes: Mapping[str, str] = field(default_factory=dict)
    sectors: Mapping[str, str] = field(default_factory=dict)
    fundamentals: Mapping[str, Mapping[str, object]] = field(default_factory=dict)
    commodities: tuple[Commodity, ...] = ()
    """Contexto de materias primas (oro, plata y cobre) del dia."""

    market: tuple[MarketInstrument, ...] = ()
    """Contexto de mercado determinista (indices, VIX, dolar/CLP, 10Y, DXY)."""

    regime: MarketRegime | None = None
    """Resumen del regimen de mercado (contexto informativo)."""

    panel: Mapping[str, object] = field(default_factory=dict)
    """Resumen de cartera derivado (patrimonio, caja %, pesos por tema, concentracion)."""

    compliance: Mapping[str, object] = field(default_factory=dict)
    """Estrategia v11: ``v11`` (panel por posicion y resumen) y ``risk`` (curva, correlacion, beta)."""

    maps: Mapping[str, object] = field(default_factory=dict)
    """Mapas editables: factor IA por ticker, tema por ticker y agregado sectorial."""

    data_status: Mapping[str, object] = field(default_factory=dict)
    """Estado de los datos: cierre confirmado, siguiente sesion, reintentos y huecos."""

    closed_history: Mapping[str, object] = field(default_factory=dict)
    """Historial cerrado y comparacion con la cartera abierta (revision mensual)."""

    intel: Mapping[str, object] = field(default_factory=dict)
    """Fuentes automaticas por ticker: documentos de la SEC, titulares y estado de la tesis (``core.intel``)."""

    generated_at: dt.datetime = field(default_factory=lambda: dt.datetime.now(dt.UTC).replace(tzinfo=None))
    """Momento de generación del informe (UTC). Útil para saber si los datos son de cierre."""

    @property
    def total_fields(self) -> int:
        return len(all_field_keys())

    def to_dict(self) -> dict[str, object]:
        """El informe como JSON-able (contrato ``stats_<fecha>.json``)."""
        return {
            "schema": STATS_SCHEMA,
            "account": self.account,
            "today": self.today.isoformat(),
            "generated_at": (
                self.generated_at.replace(tzinfo=None).isoformat()
                if self.generated_at.tzinfo
                else self.generated_at.isoformat()
            ),
            "mode": self.mode,
            "fx": self.fx,
            "fx_source": self.fx_source,
            "equity_clp": self.equity_clp,
            "cash_clp": self.cash_clp,
            "positions_value_clp": self.positions_value_clp,
            "quotes": {ticker: dict(quote) for ticker, quote in self.quotes.items()},
            "themes": dict(self.themes),
            "sectors": dict(self.sectors),
            "fundamentals": {ticker: dict(fund) for ticker, fund in self.fundamentals.items()},
            "commodities": [_commodity_to_dict(item) for item in self.commodities],
            "market": [_market_to_dict(item) for item in self.market],
            "regime": _regime_to_dict(self.regime),
            "panel": dict(self.panel),
            "compliance": dict(self.compliance),
            "maps": dict(self.maps),
            "data_status": dict(self.data_status),
            "closed_history": dict(self.closed_history),
            "intel": dict(self.intel),
            "rows": [_position_to_dict(row) for row in self.rows],
            "limitations": list(self.limitations),
            "notes": list(self.notes),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> StatsReport:
        """Reconstruye el informe desde el JSON. Levanta ``ValueError`` si el contrato no calza."""
        schema = data.get("schema")
        if schema != STATS_SCHEMA:
            raise ValueError(f"schema de stats inesperado: {schema!r} (se esperaba {STATS_SCHEMA})")
        gen = data.get("generated_at")
        generated_at = dt.datetime.now(dt.UTC).replace(tzinfo=None)
        if gen:
            try:
                s = str(gen)
                s2 = s.replace("Z", "")
                s2 = s2.replace(" ", "T")
                generated_at = dt.datetime.fromisoformat(s2.strip())
            except Exception:
                generated_at = dt.datetime.now(dt.UTC).replace(tzinfo=None)
        return cls(
            account=_text(data.get("account")),
            today=_date(data.get("today")),
            generated_at=generated_at,
            mode=_text(data.get("mode")),
            fx=_number(data.get("fx")),
            fx_source=_text(data.get("fx_source")),
            equity_clp=_number(data.get("equity_clp")) or 0.0,
            cash_clp=_number(data.get("cash_clp")) or 0.0,
            positions_value_clp=_number(data.get("positions_value_clp")) or 0.0,
            rows=tuple(_position_from_dict(row) for row in _list(data.get("rows"))),
            limitations=tuple(_text(item) for item in _list(data.get("limitations"))),
            notes=tuple(_text(item) for item in _list(data.get("notes"))),
            quotes={ticker: _mapping(value) for ticker, value in _mapping(data.get("quotes")).items()},
            themes={ticker: _text(value) for ticker, value in _mapping(data.get("themes")).items()},
            sectors={ticker: _text(value) for ticker, value in _mapping(data.get("sectors")).items()},
            fundamentals={ticker: _mapping(value) for ticker, value in _mapping(data.get("fundamentals")).items()},
            commodities=tuple(_commodity_from_dict(item) for item in _list(data.get("commodities"))),
            market=tuple(_market_from_dict(item) for item in _list(data.get("market"))),
            regime=_regime_from_dict(data.get("regime")),
            panel=_mapping(data.get("panel")),
            compliance=_mapping(data.get("compliance")),
            maps=_mapping(data.get("maps")),
            data_status=_mapping(data.get("data_status")),
            closed_history=_mapping(data.get("closed_history")),
            intel=_mapping(data.get("intel")),
        )


def _text(value: object) -> str:
    return "" if value is None else str(value)


def _number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _mapping(value: object) -> dict[str, object]:
    return dict(value) if isinstance(value, Mapping) else {}


def _list(value: object) -> list[object]:
    return list(value) if isinstance(value, (list, tuple)) else []


def _date(value: object) -> dt.date:
    if isinstance(value, dt.date):
        return value
    if isinstance(value, str):
        return dt.date.fromisoformat(value)
    raise ValueError(f"fecha invalida en stats: {value!r}")


def _commodity_to_dict(item: Commodity) -> dict[str, object]:
    return {
        "key": item.key,
        "name": item.name,
        "symbol": item.symbol,
        "source": item.source,
        "unit": item.unit,
        "price": item.price,
        "chg_1m_pct": item.chg_1m_pct,
        "chg_ytd_pct": item.chg_ytd_pct,
        "high_52w": item.high_52w,
        "low_52w": item.low_52w,
    }


def _commodity_from_dict(data: object) -> Commodity:
    values = _mapping(data)
    return Commodity(
        key=_text(values.get("key")),
        name=_text(values.get("name")),
        symbol=_text(values.get("symbol")),
        source=_text(values.get("source")),
        unit=_text(values.get("unit")),
        price=_number(values.get("price")),
        chg_1m_pct=_number(values.get("chg_1m_pct")),
        chg_ytd_pct=_number(values.get("chg_ytd_pct")),
        high_52w=_number(values.get("high_52w")),
        low_52w=_number(values.get("low_52w")),
    )


def _market_to_dict(item: MarketInstrument) -> dict[str, object]:
    return {
        "symbol": item.symbol,
        "label": item.label,
        "price": item.price,
        "chg_1m_pct": item.chg_1m_pct,
        "sma200": item.sma200,
        "vs_sma200_pct": item.vs_sma200_pct,
    }


def _market_from_dict(data: object) -> MarketInstrument:
    values = _mapping(data)
    return MarketInstrument(
        symbol=_text(values.get("symbol")),
        label=_text(values.get("label")),
        price=_number(values.get("price")),
        chg_1m_pct=_number(values.get("chg_1m_pct")),
        sma200=_number(values.get("sma200")),
        vs_sma200_pct=_number(values.get("vs_sma200_pct")),
    )


def _regime_to_dict(item: MarketRegime | None) -> dict[str, object] | None:
    if item is None:
        return None
    return {
        "level": item.level,
        "count": item.count,
        "bucket": item.bucket,
        "signals": list(item.signals),
        "near_threshold": list(item.near_threshold),
        "suspicious": list(item.suspicious),
        "usdclp": item.usdclp,
        "vix": item.vix,
        "spy_vs_sma200_pct": item.spy_vs_sma200_pct,
        "tnx_vs_sma200_pct": item.tnx_vs_sma200_pct,
        "dxy_vs_sma200_pct": item.dxy_vs_sma200_pct,
        "qqq_1m_pct": item.qqq_1m_pct,
        "vix_1m_pct": item.vix_1m_pct,
        "portfolio_breadth_pct": item.portfolio_breadth_pct,
        "mode": item.mode,
        "alt_count": item.alt_count,
        "alt_level": item.alt_level,
        "alt_bucket": item.alt_bucket,
        "alt_mode": item.alt_mode,
    }


def _regime_from_dict(data: object) -> MarketRegime | None:
    if not isinstance(data, Mapping):
        return None
    raw_count = _number(data.get("count"))
    raw_alt = _number(data.get("alt_count"))
    return MarketRegime(
        level=_text(data.get("level")) or "sin dato",
        count=int(raw_count) if raw_count is not None else None,
        bucket=_text(data.get("bucket")) or "sin dato",
        signals=tuple(_text(item) for item in _list(data.get("signals"))),
        near_threshold=tuple(_text(item) for item in _list(data.get("near_threshold"))),
        suspicious=tuple(_text(item) for item in _list(data.get("suspicious"))),
        usdclp=_number(data.get("usdclp")),
        vix=_number(data.get("vix")),
        spy_vs_sma200_pct=_number(data.get("spy_vs_sma200_pct")),
        tnx_vs_sma200_pct=_number(data.get("tnx_vs_sma200_pct")),
        dxy_vs_sma200_pct=_number(data.get("dxy_vs_sma200_pct")),
        qqq_1m_pct=_number(data.get("qqq_1m_pct")),
        vix_1m_pct=_number(data.get("vix_1m_pct")),
        portfolio_breadth_pct=_number(data.get("portfolio_breadth_pct")),
        mode=_text(data.get("mode")),
        alt_count=int(raw_alt) if raw_alt is not None else None,
        alt_level=_text(data.get("alt_level")),
        alt_bucket=_text(data.get("alt_bucket")),
        alt_mode=_text(data.get("alt_mode")),
    )


def _insider_to_dict(trade: InsiderTrade) -> dict[str, object]:
    return {
        "date": trade.date.isoformat() if trade.date is not None else None,
        "owner": trade.owner,
        "relationship": trade.relationship,
        "transaction": trade.transaction,
        "price": trade.price,
        "shares": trade.shares,
        "value": trade.value,
    }


def _insider_from_dict(data: object) -> InsiderTrade:
    values = _mapping(data)
    raw_date = values.get("date")
    return InsiderTrade(
        date=dt.date.fromisoformat(str(raw_date)) if raw_date else None,
        owner=_text(values.get("owner")),
        relationship=_text(values.get("relationship")),
        transaction=_text(values.get("transaction")),
        price=_number(values.get("price")),
        shares=_number(values.get("shares")),
        value=_number(values.get("value")),
    )


def _position_to_dict(row: PositionStats) -> dict[str, object]:
    return {
        "ticker": row.ticker,
        "context": dict(row.context),
        "fields": dict(row.fields),
        "insider_trades": [_insider_to_dict(trade) for trade in row.insider_trades],
    }


def _position_from_dict(data: object) -> PositionStats:
    values = _mapping(data)
    return PositionStats(
        ticker=_text(values.get("ticker")),
        context=_mapping(values.get("context")),
        fields=_mapping(values.get("fields")),
        insider_trades=tuple(_insider_from_dict(trade) for trade in _list(values.get("insider_trades"))),
    )


def merge_fields(*sources: Mapping[str, object]) -> dict[str, object]:
    """Mezcla fuentes campo a campo: la primera que trae un valor no nulo gana.

    Es la politica "Yahoo como base, Finviz solo para lo que falta": una fuente
    posterior rellena huecos, no pisa lo ya resuelto.
    """
    out: dict[str, object] = {}
    for source in sources:
        for key, value in source.items():
            if value is None:
                continue
            out.setdefault(key, value)
    return out


def derive_fields(fields: Mapping[str, object], price: float | None) -> dict[str, object]:
    """Campos derivados del precio actual y los niveles ya presentes."""
    if price is None or price <= 0.0:
        return {}
    out: dict[str, object] = {}
    for base_key, dest in (
        ("sma20", "price_vs_sma20_pct"),
        ("sma50", "price_vs_sma50_pct"),
        ("sma200", "price_vs_sma200_pct"),
    ):
        base = _num(fields.get(base_key))
        if base is not None and base > 0.0:
            out[dest] = (price / base - 1.0) * 100.0
    high = _num(fields.get("high_52w"))
    if high is not None and high > 0.0:
        out["pct_to_52w_high"] = (price / high - 1.0) * 100.0
    low = _num(fields.get("low_52w"))
    if low is not None and low > 0.0:
        out["pct_from_52w_low"] = (price / low - 1.0) * 100.0
    target = _num(fields.get("target_price"))
    if target is not None and target > 0.0:
        out["target_upside_pct"] = (target / price - 1.0) * 100.0
    atr = _num(fields.get("atr"))
    if atr is not None and atr > 0.0:
        out["atr_pct"] = atr / price * 100.0
    return out


def coverage(fields: Mapping[str, object]) -> tuple[int, tuple[str, ...]]:
    """``(campos presentes, etiquetas sin dato)`` sobre las claves de las secciones."""
    missing: list[str] = []
    present = 0
    for _, specs in SECTIONS:
        for spec in specs:
            if fields.get(spec.key) is None:
                missing.append(spec.label)
            else:
                present += 1
    return present, tuple(missing)


def _num(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _format(kind: str, value: object) -> str:
    if value is None:
        return "-"
    if kind == "text":
        return str(value)
    number = _num(value)
    if number is None:
        return str(value)
    if kind == "int":
        return f"{number:,.0f}"
    if kind == "qty":
        return f"{number:,.4f}"
    if kind == "pct":
        return f"{number:,.2f} %"
    if kind == "pct_signed":
        return f"{number:+,.2f} %"
    if kind == "clp":
        return f"{number:,.0f} CLP"
    if kind == "money":
        return _money(number)
    if kind == "ratio":
        return f"{number:,.2f}"
    return f"{number:,.2f}"  # "num"


def _money(value: float) -> str:
    magnitude = abs(value)
    for suffix, factor in (("T", 1e12), ("B", 1e9), ("M", 1e6), ("K", 1e3)):
        if magnitude >= factor:
            return f"{value / factor:,.2f}{suffix}"
    return f"{value:,.2f}"


def _row_label(row: PositionStats) -> str:
    """Ticker con marca ``(provisional)`` si el precio o los tecnicos no son firmes."""
    reasons: list[str] = []
    if str(row.context.get("price_source") or "") == "reporte":
        reasons.append("precio de reporte")
    if row.fields.get("flat_tail_sessions") is not None:
        reasons.append("serie plana")
    coverage = _num(row.context.get("coverage_pct"))
    if coverage is not None and coverage < 80.0:
        reasons.append("cobertura < 80 %")
    return f"{row.ticker} (provisional: {', '.join(reasons)})" if reasons else row.ticker


def _section(
    title: str,
    specs: Sequence[FieldSpec],
    rows: Sequence[PositionStats],
    source: str,
    *,
    cell_format: Callable[[PositionStats, FieldSpec], str] | None = None,
) -> list[str]:
    lines = [f"## {title}", ""]
    lines.append("| Ticker | " + " | ".join(spec.label for spec in specs) + " |")
    lines.append("|---|" + "---|" * len(specs))
    for row in rows:
        values = row.context if source == "context" else row.fields
        cells = " | ".join(
            cell_format(row, spec) if cell_format is not None else _format(spec.kind, values.get(spec.key))
            for spec in specs
        )
        lines.append(f"| {_row_label(row)} | {cells} |")
    lines.append("")
    return lines


def _visible(specs: Sequence[FieldSpec], *, show_context: bool) -> tuple[FieldSpec, ...]:
    """Campos que se muestran: con ``show_context=False`` se omiten los de rol ``context``."""
    if show_context:
        return tuple(specs)
    return tuple(spec for spec in specs if spec.role != "context")


def render_stats(report: StatsReport, *, show_context: bool = False, include_json: bool = True) -> str:
    """El informe, en Markdown plano: se lee en la terminal y en archivo.

    Por defecto se ocultan los campos de rol ``context`` (dividendos, desempeno,
    liquidez y propiedad, insiders, mercado y materias primas) y se dejan
    solo los que deciden (``decision``/``levels``/``score``). Con ``show_context=True``
    sale la ficha completa.
    """
    lines: list[str] = []
    lines.append(f"# Estadisticas de posiciones - cuenta {report.account}")
    lines.append("")
    fx = f"{report.fx:.2f}" if report.fx is not None else "sin dato"
    gen = report.generated_at
    if gen.tzinfo is None:
        hora_str = gen.strftime("%H:%M:%S UTC")
    else:
        hora_str = gen.astimezone(dt.UTC).strftime("%H:%M:%S UTC")
    lines.append(
        f"Ultimo cierre regular ({report.today}) - datos generados {hora_str} - "
        f"modalidad {report.mode} - FX {fx} (fuente {report.fx_source}, {hora_str}) - "
        f"equity XTB {report.equity_clp:,.0f} CLP (base unica de pesos y curva) - "
        f"esquema stats v{STATS_SCHEMA}"
    )
    lines.append(f"Generado {_et_stamp(report.generated_at)} - {_session_hint(report.generated_at)}.")
    lines.append("")
    lines.append("| metrica | valor |")
    lines.append("|---|---|")
    lines.append(f"| caja | {report.cash_clp:,.0f} CLP |")
    lines.append(f"| posiciones abiertas | {report.positions_value_clp:,.0f} CLP |")
    lines.append(f"| campos por posicion | {report.total_fields} (Seccion 'Cobertura de datos') |")
    lines.append("")
    if not show_context:
        lines.append(
            "Contexto informativo adicional (dividendos, desempeno, liquidez/propiedad, insiders "
            "y materias primas) oculto: usa ``--contexto`` para verlo. Mercado, mapas, lotes, "
            "panel v11 y estado de datos se muestran siempre."
        )
        lines.append("")
    lines.extend(_market_section(report))
    lines.extend(_maps_section(report))
    lines.extend(_panel_section(report))

    if not report.rows:
        lines.append("Sin posiciones abiertas.")
        lines.append("")
    else:
        position_specs = _visible(POSITION_FIELDS, show_context=show_context)
        if position_specs:
            lines.extend(_section("Posicion y valuacion", position_specs, report.rows, "context"))
        lines.extend(_lots_section(report))
        lines.extend(_extended_hours_section(report))
        for title, specs in SECTIONS:
            visible = _visible(specs, show_context=show_context)
            if not visible:
                continue
            lines.extend(_section(title, visible, report.rows, "fields"))
        lines.extend(_earnings_section(report))
        lines.extend(intel_view.render_section(report.intel))
        lines.extend(_closed_history_section(report))
        lines.extend(_cash_section(report))
        if show_context:
            lines.extend(_commodities_section(report))
            lines.extend(_insiders_section(report))
        lines.extend(_data_status_section(report))
        lines.extend(_coverage_section(report))

    if report.notes:
        lines.append("## Notas")
        lines.append("")
        for note in report.notes:
            lines.append(f"- {note}")
        lines.append("")

    if report.limitations:
        lines.append("## Limites de esta evaluacion")
        lines.append("")
        for limitation in report.limitations:
            lines.append(f"- {limitation}")
        lines.append("")

    if include_json:
        lines.extend(_panel_json_section(report))
    return "\n".join(lines) + "\n"


def v11_panel_lines(v11: Mapping[str, object]) -> list[str]:
    """Panel de la estrategia v11 (``docs/ESTRATEGIA_v11.md``): riesgo de cuenta."""
    if not v11:
        return []
    rows = [item for item in _list(v11.get("positions")) if isinstance(item, Mapping)]
    summary = _mapping(v11.get("summary"))
    lines = ["## Panel v11 (stop duro, pesos y alarmas)", ""]
    if summary.get("bootstrap"):
        lines.append(
            "- **Primera corrida v11:** cada posicion queda anclada a su precio de hoy "
            "(stop duro nuevo desde hoy); desde ahora el stop solo sube."
        )
        lines.append("")
    lines.append(
        "| Ticker | Peso pat | Ret. vs entrada | Ancla | Stop duro | Gana | Dist. stop | Riesgo % | "
        "Peso max abrir | Alarma (ses.) | Estado |"
    )
    lines.append("|---|---:|---:|---|---:|---|---:|---:|---:|---:|---|")
    for item in rows:
        sessions = item.get("alarm_sessions")
        alarm = "-" if sessions is None else f"{sessions}" + (" (vencida)" if item.get("alarm_overdue") else "")
        if item.get("anchor") == "entry":
            anchor = "entrada"
        else:
            anchor = "transicion"
        lines.append(
            f"| {item.get('ticker')} | {_format('pct', item.get('weight_equity_pct'))} | "
            f"{_format('pct_signed', item.get('ret_entry_pct'))} | {anchor} | "
            f"{_format('num', item.get('hard_stop'))} | {item.get('stop_source') or '-'} | "
            f"{_format('pct_signed', item.get('stop_dist_pct'))} | "
            f"{_format('pct', item.get('risk_pct'))} | {_format('pct', item.get('max_open_weight_pct'))} | "
            f"{alarm} | {item.get('status', '')} |"
        )
    lines.append("")
    name = summary.get("factor_name") or "factor"
    lines.append(
        f"- Posiciones: {summary.get('positions')} (maximo {summary.get('max_positions')}). "
        f"Riesgo abierto: {_format('pct', summary.get('open_risk_pct'))} "
        f"(tope {_format('pct', summary.get('max_open_risk_pct'))})."
    )
    lines.append(
        f"- Caja: {_format('pct', summary.get('cash_pct'))} (objetivo blando "
        f"{_format('pct', summary.get('cash_target_pct'))}). "
        f"Factor {name}: {_format('pct', summary.get('factor_pct'))} "
        f"(tope vigente {_format('pct', summary.get('factor_cap_pct'))})."
    )
    if summary.get("factor_risk_pct") is not None:
        lines.append(
            f"- Riesgo agregado del factor {name}: {_format('pct', summary.get('factor_risk_pct'))} "
            f"(tope {_format('pct', summary.get('max_factor_risk_pct'))}; se mueven juntas)."
        )
    if summary.get("stress_loss_pct") is not None:
        lines.append(
            f"- Perdida en estres (golpes por bloque: ver config/v11.yaml): "
            f"{_format('pct', summary.get('stress_loss_pct'))} del patrimonio "
            f"(tope {_format('pct', summary.get('max_stress_loss_pct'))})."
        )
    alloc = _mapping(summary.get("allocation"))
    if alloc and (alloc.get("core_target_pct") is not None or alloc.get("defensive_target_pct") is not None):
        lines.append(
            f"- Asignacion: nucleo {_format('pct', alloc.get('core_pct'))} (objetivo {_format('pct', alloc.get('core_target_pct'))}), "
            f"satelite {_format('pct', alloc.get('satellite_pct'))}"
            + (f" (tope {_format('pct', alloc.get('satellite_max_pct'))})" if alloc.get("satellite_max_pct") is not None else "")
            + f", defensivo {_format('pct', alloc.get('defensive_pct'))} "
            f"(objetivo {_format('pct', alloc.get('defensive_target_pct'))}), caja {_format('pct', alloc.get('cash_pct'))}."
        )
    from swing.core.v11 import convergence_line  # import local: v11 no depende de stats

    conv = convergence_line(_mapping(summary.get("convergence")) or None)
    if conv:
        lines.append(f"- {conv}")
    from swing.core.v11 import reduction_line  # import local: v11 no depende de stats

    reduction = reduction_line(_mapping(summary.get("satellite_reduction")) or None)
    if reduction:
        lines.append(f"- {reduction}")
    if summary.get("regime_off") and summary.get("regime_mode") == "scale":
        _raw_scale = summary.get("entry_risk_scale")
        _scale = float(_raw_scale) if isinstance(_raw_scale, (int, float)) else 1.0
        lines.append(
            f"- Regimen en contra (SPY bajo su SMA200): las compras nuevas entran con "
            f"{_format('pct', 100.0 * _scale)} del riesgo normal."
        )
    from swing.core.v11 import contribution_line  # import local: v11 no depende de stats

    contribution = contribution_line(_mapping(summary.get("contribution")))
    if contribution:
        lines.append(f"- {contribution}")
    for label, key in (
        ("Stop duro tocado (vender 100 % la sesion siguiente)", "stop_touched"),
        ("Alarma desde la entrada (re-evaluar tesis)", "alarms"),
        ("Sobre peso maximo (recorte)", "overweight"),
        ("Sobre riesgo por posicion", "overrisk"),
        ("Estancadas (60+ ruedas y poco retorno: veredicto de tesis escrito, no se vende por esto)", "stagnant"),
    ):
        names = [str(x) for x in _list(summary.get(key))]
        if names:
            lines.append(f"- {label}: {', '.join(names)}.")
    for label, key in (
        ("Promedio a la baja (R9: exige re-evaluar la tesis)", "avg_down"),
        ("En espera de re-entrada tras un stop (R11)", "reentry_wait"),
    ):
        names = [str(x) for x in _list(summary.get(key))]
        if names:
            lines.append(f"- {label}: {', '.join(names)}.")
    splits = [str(x) for x in _list(summary.get("splits"))]
    if splits:
        lines.append(
            f"- **Split detectado:** {', '.join(splits)}. Los niveles del ledger se reescalaron; "
            "revisa que el precio de entrada del export tambien este ajustado."
        )
    blocks = [str(x) for x in _list(summary.get("buy_blocks"))]
    lines.append(f"- Compras nuevas bloqueadas: {'; '.join(blocks)}." if blocks else "- Compras nuevas: sin bloqueos.")
    pending = [str(x) for x in _list(summary.get("pending"))]
    if pending:
        lines.append(f"- Aun sin codificar: {', '.join(pending)}.")
    lines.append("")
    return lines


def _revision_cell(fields: Mapping[str, object], key: str, suppressed_key: str) -> str:
    """Revision de EPS; ``supr.`` cuando la base era < 0,25 USD."""
    if fields.get(suppressed_key) is True:
        return "supr. (base < 0,25 USD)"
    return _format("pct_signed", fields.get(key))


def performance_lines(report: StatsReport) -> list[str]:
    """Rentabilidad real de la cuenta (valor cuota, neta de aportes) contra el SPY con dividendos, ambos en CLP."""
    risk = _mapping(_mapping(report.compliance).get("risk")) if report.compliance else {}
    rows = [row for row in _list(risk.get("performance")) if isinstance(row, Mapping)]
    if not rows:
        return []
    lines = [
        "| Periodo | Tu cartera (valor cuota) | SPY en CLP | Diferencia |",
        "|---|---:|---:|---:|",
    ]
    for row in rows:
        lines.append(
            f"| {row.get('label')} ({row.get('since')} a {row.get('until')}) | "
            f"{_format('pct_signed', row.get('portfolio_pct'))} | {_format('pct_signed', row.get('benchmark_pct'))} | "
            f"{_format('pct_signed', row.get('excess_pct'))} |"
        )
    dividends = all(row.get("dividends") for row in rows)
    lines += [
        "",
        "_Valor cuota: rentabilidad ponderada por tiempo, sin contar los aportes como ganancia. SPY "
        + ("con dividendos reinvertidos" if dividends else "sin dividendos (no se pudieron bajar)")
        + ", convertido a CLP con el dolar de cada dia. Periodos cortos dicen poco._",
        "",
    ]
    return lines


def _panel_section(report: StatsReport) -> list[str]:
    """Panel v11 (stop duro, pesos, alarmas) y metricas de riesgo de la cartera."""
    data = report.compliance
    if not data:
        return []
    lines = list(v11_panel_lines(_mapping(data.get("v11"))))
    risk = _mapping(data.get("risk"))
    extras: list[str] = []
    if risk.get("drawdown_pct") is not None:
        extras.append(
            f"- Caida del patrimonio ajustada por aportes: {_format('pct_signed', risk.get('drawdown_pct'))} "
            f"(modo {risk.get('drawdown_mode') or 'normal'})."
        )
    if risk.get("breadth_pct") is not None:
        extras.append(f"- Amplitud de la cartera: {_format('pct', risk.get('breadth_pct'))} bajo su SMA200.")
    if risk.get("avg_correlation") is not None:
        extras.append(
            f"- Diversificacion: correlacion media por pares {_format('ratio', risk.get('avg_correlation'))}; "
            f"beta vs SPY {_format('ratio', risk.get('beta_spy'))}, vs QQQ {_format('ratio', risk.get('beta_qqq'))}."
        )
    if extras:
        lines.extend(extras)
        lines.append("")
    performance = performance_lines(report)
    if performance:
        lines += ["### Rentabilidad real vs SPY", "", *performance]
    return lines


def _maps_section(report: StatsReport) -> list[str]:
    """Mapas editables de factor y tema."""
    data = report.maps
    if not data:
        return []
    rows = [item for item in _list(data.get("rows")) if isinstance(item, Mapping)]
    lines = ["## Mapas de factor y tema (base P12)", ""]
    factor_name = str(data.get("factor_name") or "factor")
    if data.get("factor_configured") is False:
        lines.append(
            "- **Factor IA: mapa no configurado.** No se puede reconstruir desde el informe; "
            "hay que declarar los tickers y confirmarlos una sola vez (seccion 6)."
        )
    else:
        lines.append(
            f"- Factor **{factor_name}**: {_format('pct', data.get('factor_pct'))} del patrimonio "
            f"(tope {_format('pct', data.get('factor_max_pct'))})."
        )
    tickers = _list(data.get("factor_tickers"))
    if tickers:
        lines.append(f"- Tickers del factor: {', '.join(str(t) for t in tickers)}.")
    aggregate = _mapping(data.get("aggregate_theme"))
    lines.append(
        f"- Tema agregado **{aggregate.get('name') or 'semiconductores y equipos'}**: "
        f"{_format('pct', aggregate.get('pct'))} del patrimonio "
        f"(tope {_format('pct', aggregate.get('max_pct'))}); miembros: "
        f"{', '.join(str(t) for t in _list(aggregate.get('members'))) or '-'}."
    )
    lines.append("")
    lines.append("| Ticker | Factor IA | Tema | Peso pat |")
    lines.append("|---|---|---|---:|")
    for item in rows:
        lines.append(
            f"| {item.get('ticker')} | {item.get('factor_ia')} | {item.get('theme')} | "
            f"{_format('pct', item.get('weight_pct'))} |"
        )
    lines.append("")
    return lines


def _lots_section(report: StatsReport) -> list[str]:
    """Detalle de lotes y promedios a la baja por posicion (R9)."""
    rows = [row for row in report.rows if _list(row.context.get("lots_detail"))]
    if not rows:
        return []
    lines = ["## Lotes y promedio a la baja", ""]
    lines.append(
        "| Ticker | Entrada media USD | Primera entrada | Dias | Ret. USD | Ret. CLP | "
        "Lote promedio a la baja | Precio del lote |"
    )
    lines.append("|---|---:|---|---:|---:|---:|---|---:|")
    for row in rows:
        context = row.context
        avg_date = context.get("avg_down_lot_date")
        avg_price = context.get("avg_down_lot_price")
        lines.append(
            f"| {row.ticker} | {_format('num', context.get('entry_usd'))} | "
            f"{context.get('first_entry') or '-'} | {_format('int', context.get('days_since_first_entry'))} | "
            f"{_format('pct_signed', context.get('ret_usd_pct'))} | {_format('pct_signed', context.get('ret_clp_pct'))} | "
            f"{avg_date or '-'} | {_format('num', avg_price)} |"
        )
    lines.append("")
    lines.append("| Ticker | Fecha | Precio USD | Acciones | Valor CLP |")
    lines.append("|---|---|---:|---:|---:|")
    for row in rows:
        for lot in _list(row.context.get("lots_detail")):
            if not isinstance(lot, Mapping):
                continue
            lines.append(
                f"| {row.ticker} | {lot.get('date')} | {_format('num', lot.get('price_usd'))} | "
                f"{_format('qty', lot.get('shares'))} | {_format('clp', lot.get('value_clp'))} |"
            )
    lines.append("")
    return lines


def _earnings_section(report: StatsReport) -> list[str]:
    """Earnings, revisiones de analistas y datos de deterioro de tesis (V1)."""
    if not report.rows:
        return []
    lines = ["## Earnings, analistas y deterioro de tesis (V1)", ""]
    lines.append(
        "| Ticker | Earnings | Tipo | Horario | Mov. implicito | Mov. medio historico | "
        "EPS 60d antes | Rev. EPS ano actual | Rev. EPS ano prox. | Alzas 60d | Bajas 60d | "
        "Cambio objetivo 60d | Ultima revision |"
    )
    lines.append("|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|")
    any_earnings = False
    fallback_30d = False
    for row in report.rows:
        fields = row.fields
        context = row.context
        earnings_text = context.get("earnings")
        has_earnings = earnings_text not in (None, "", "sin dato")
        if not has_earnings and fields.get("earnings_date"):
            estimated = " (estimada)" if fields.get("earnings_date_estimated") else ""
            earnings_text = f"{fields.get('earnings_date')}{estimated}"
            has_earnings = True
        if not has_earnings and not any(
            fields.get(key) is not None
            for key in (
                "earnings_timing",
                "eps_revision_cy_pct",
                "eps_revision_ny_pct",
                "analyst_up_60d",
                "analyst_up_30d",
                "target_change_60d_pct",
                "last_analyst_revision_date",
            )
        ):
            continue
        any_earnings = True
        up = fields.get("analyst_up_60d")
        down = fields.get("analyst_down_60d")
        if up is None and down is None:
            up = fields.get("analyst_up_30d")
            down = fields.get("analyst_down_30d")
            fallback_30d = fallback_30d or up is not None or down is not None
        kind = "-" if not has_earnings else ("confirmada" if context.get("earnings_confirmed") else "estimada")
        lines.append(
            f"| {row.ticker} | {earnings_text or '-'} | {kind} | "
            f"{fields.get('earnings_timing') or '-'} | {_format('pct_signed', fields.get('earnings_implied_move_pct'))} | "
            f"{_format('pct_signed', fields.get('earnings_avg_move_pct'))} | "
            f"{_format('num', fields.get('eps_consensus_60d_ago'))} | "
            f"{_revision_cell(fields, 'eps_revision_cy_pct', 'eps_revision_cy_suppressed')} | "
            f"{_revision_cell(fields, 'eps_revision_ny_pct', 'eps_revision_ny_suppressed')} | "
            f"{_format('int', up)} | {_format('int', down)} | "
            f"{_format('pct_signed', fields.get('target_change_60d_pct'))} | "
            f"{fields.get('last_analyst_revision_date') or '-'} |"
        )
    if not any_earnings:
        lines.append("| - | sin datos de earnings o revisiones | - | - | - | - | - | - | - | - | - | - | - |")
    lines.append("")
    if fallback_30d:
        lines.append(
            "- Alzas/bajas: yfinance publica ventanas de 7 y 30 dias; cuando no hay 60 dias se "
            "muestra la de 30 dias y se declara aqui."
        )
        lines.append("")

    lines.append(
        "| Ticker | FCF ult. Q | FCF Q-1 | Deuda neta | Var. deuda neta | Margen oper. Q | "
        "Margen oper. Y/Y (pb) | Base margen | Extraord. | "
        "Ingresos ult. Q | Ingresos Q-1 | Desacelera | Guia vs consenso | Ultimo reporte | Documento |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---|---|---|---:|---:|---|---|---|")
    any_v1 = False
    for row in report.rows:
        fields = row.fields
        if not any(
            fields.get(key) is not None
            for key in (
                "fcf_last_q",
                "fcf_prior_q",
                "net_debt",
                "oper_margin_yoy_bps",
                "revenue_last_q",
                "revenue_prior_q",
                "guidance_vs_consensus_pct",
                "last_report_date",
            )
        ):
            continue
        any_v1 = True
        url = fields.get("last_report_url")
        document = f"[documento]({url})" if isinstance(url, str) and url else "-"
        extraordinary = fields.get("extraordinary_item")
        extraordinary_text = "si" if extraordinary is True else ("no" if extraordinary is False else "-")
        lines.append(
            f"| {row.ticker} | {_format('money', fields.get('fcf_last_q'))} | "
            f"{_format('money', fields.get('fcf_prior_q'))} | {_format('money', fields.get('net_debt'))} | "
            f"{_format('money', fields.get('net_debt_change'))} | "
            f"{_format('pct', fields.get('oper_margin_last_q'))} | "
            f"{_format('int', fields.get('oper_margin_yoy_bps'))} | "
            f"{fields.get('margin_basis') or '-'} | {extraordinary_text} | "
            f"{_format('money', fields.get('revenue_last_q'))} | {_format('money', fields.get('revenue_prior_q'))} | "
            f"{fields.get('revenue_deceleration') or '-'} | {_format('pct_signed', fields.get('guidance_vs_consensus_pct'))} | "
            f"{fields.get('last_report_date') or '-'} "
            f"{('(' + str(fields.get('last_report_type')) + ')') if fields.get('last_report_type') else ''} | "
            f"{document} |"
        )
    if not any_v1:
        lines.append("| - | sin datos trimestrales | - | - | - | - | - | - | - | - | - | - | - | - | - |")
    lines.append("")
    lines.append(
        "- Margen operativo, margen neto, FCF e ingresos salen del estado trimestral "
        "(``GAAP trimestral``); si no hay trimestral se usa el TTM de ``info`` y la "
        "columna **Base margen** lo declara. **Extraord. = si** cuando el margen neto "
        "supera el operativo en el mismo trimestre: hay ganancias no operativas y la "
        "cifra no cuenta como senal V1 hasta separar lo puntual."
    )
    lines.append(
        "- Guia vs consenso y cambio del objetivo a 60 dias dependen de fuentes que Yahoo no "
        "siempre publica: si faltan quedan en ``-``. El cambio del objetivo se reconstruye con "
        "el historial diario de la cache cuando hay 60 dias de corridas."
    )
    lines.append(
        "- **Revision EPS (v10):** se separa en **ano en curso** y **proximo ano** desde "
        "``eps_trend``. Si la base de consenso a 60 dias es menor a 0,25 USD, la cifra se "
        "muestra como ``supr.``: un centavo sobre una base minima es ruido, no una senal. "
        'Una cifra a menos de 5 % del umbral es "casi", no "cumplida"; un margen o EPS '
        "con partidas extraordinarias no cuenta hasta separar lo puntual."
    )
    lines.append(
        "- **Earnings estimados:** si no hay fecha confirmada se usa la estimacion de "
        "``calendar`` y se marca ``estimada``; entra en las ventanas <=5/<=10/<=15 sesiones."
    )
    lines.append(
        "- **Desacelera:** se calcula con la serie de ingresos Y/Y de los ultimos 3-4 "
        "trimestres. ``si`` exige que el ultimo trimestre caiga frente al anterior y frente "
        "al promedio de los tres previos; con menos de tres valores queda ``-``."
    )
    lines.append(
        "- **Ultima revision / objetivo:** la fecha es el ultimo cambio de recomendacion u "
        "objetivo. Un potencial > 100 % o una fecha de mas de 90 dias marca el objetivo como "
        '"poco fiable" en la seccion Analistas.'
    )
    lines.append(
        "- Las cifras de Yahoo/Finviz no son fuente primaria: para una senal V1 usa el "
        "documento enlazado en ``Ultimo reporte`` y etiquetalo PRIMARIO o SECUNDARIO. Un "
        "``-`` en ``Documento`` significa que no hubo un 8-K/10-Q ligado a la fecha de resultados: "
        "no se enlaza uno equivocado."
    )
    near = [
        (row.ticker, bps)
        for row in report.rows
        if isinstance(bps := row.fields.get("oper_margin_yoy_bps"), (int, float))
        and not isinstance(bps, bool)
        and bps <= MARGIN_NEAR_BPS
    ]
    if near:
        detail = ", ".join(f"{ticker} {bps:,.0f} pb" for ticker, bps in near)
        lines.append(
            f"- **Margen operativo cerca o bajo el umbral de -300 pb Y/Y:** {detail}. La base de Yahoo "
            "puede diferir de la del reporte (en MELI daba -293 pb y el 10-Q -348 pb): confirma con el "
            "documento primario antes de contar la senal."
        )
    lines.append("")
    return lines


def _data_status_section(report: StatsReport) -> list[str]:
    """Estado de los datos: cierre, siguiente sesion, reintentos y huecos."""
    data = report.data_status
    if not data:
        return []
    lines = ["## Estado de los datos", ""]
    lines.append(
        f"- Cierre confirmado: **{'si' if data.get('close_confirmed') else 'no'}**; "
        f"ultima sesion {data.get('last_session') or '-'}; siguiente sesion regular {data.get('next_session') or '-'}."
    )
    suspicious = _list(data.get("suspicious"))
    lines.append(f"- Indicadores sospechosos: {', '.join(str(t) for t in suspicious) or 'ninguno'}.")
    retried = _list(data.get("retried"))
    if retried:
        lines.append(f"- Reintentos automaticos: {', '.join(str(t) for t in retried)}.")
    failures = _list(data.get("download_failures"))
    if failures:
        lines.append(
            f"- Fallos de descarga tras reintento: {', '.join(str(t) for t in failures)}; "
            "reintenta ``swing stats`` antes de decidir sobre ellos."
        )
    stale = _list(data.get("stale"))
    if stale:
        lines.append(f"- Series congeladas: {', '.join(str(t) for t in stale)}.")
    lines.append(
        "- Filas marcadas **(provisional)** en las tablas: precio de reporte (cache, no "
        "cotizacion de hoy), serie plana o cobertura < 80 %. Su stop y tecnicos no son firmes."
    )
    incomplete = [item for item in _list(data.get("incomplete")) if isinstance(item, Mapping)]
    if incomplete:
        detail = "; ".join(
            f"{item.get('ticker')}: {', '.join(str(m) for m in _list(item.get('missing')))}" for item in incomplete
        )
        lines.append(f"- Datos incompletos: {detail}.")
    lines.append("")
    return lines


def _closed_history_section(report: StatsReport) -> list[str]:
    """Historial cerrado y comparacion con la cartera abierta (revision mensual)."""
    data = report.closed_history
    if not data:
        return []
    lines = ["## Historial cerrado (revision mensual)", ""]
    lines.append("| metrica | valor |")
    lines.append("|---|---|")
    lines.append(f"| operaciones cerradas | {_format('int', data.get('trades'))} |")
    lines.append(f"| ganadoras | {_format('int', data.get('wins'))} ({_format('pct', data.get('win_rate_pct'))}) |")
    lines.append(f"| ganancia media | {_format('clp', data.get('avg_win_clp'))} |")
    lines.append(f"| perdida media | {_format('clp', data.get('avg_loss_clp'))} |")
    lines.append(f"| tenencia media | {_format('ratio', data.get('avg_hold_sessions'))} sesiones |")
    lines.append(f"| P/L realizado | {_format('clp', data.get('realized_clp'))} |")
    if data.get("excluded_promo"):
        lines.append(f"| promociones excluidas | {_format('int', data.get('excluded_promo'))} |")
    lines.append("")
    open_winners = _mapping(data.get("open_winners"))
    open_losers = _mapping(data.get("open_losers"))
    lines.append("| cartera abierta | n | edad media (ses) | retorno medio |")
    lines.append("|---|---:|---:|---:|")
    lines.append(
        f"| ganadoras | {_format('int', open_winners.get('count'))} | "
        f"{_format('ratio', open_winners.get('avg_age_sessions'))} | "
        f"{_format('pct_signed', open_winners.get('avg_return_pct'))} |"
    )
    lines.append(
        f"| perdedoras | {_format('int', open_losers.get('count'))} | "
        f"{_format('ratio', open_losers.get('avg_age_sessions'))} | "
        f"{_format('pct_signed', open_losers.get('avg_return_pct'))} |"
    )
    lines.append("")
    winners = [item for item in _list(data.get("top_winners")) if isinstance(item, Mapping)]
    losers = [item for item in _list(data.get("top_losers")) if isinstance(item, Mapping)]
    if winners or losers:
        lines.append("| P/L realizado por ticker | CLP |")
        lines.append("|---|---:|")
        for item in winners:
            lines.append(f"| {item.get('ticker')} (ganadora) | {_format('clp', item.get('realized_clp'))} |")
        for item in losers:
            lines.append(f"| {item.get('ticker')} (perdedora) | {_format('clp', item.get('realized_clp'))} |")
        lines.append("")
    lines.append(
        "- Stops respetados vs ignorados y resultado de OVERRIDE requieren el registro de "
        "decisiones historico; el ledger actual cubre las posiciones abiertas."
    )
    lines.append("")
    return lines


def _cash_section(report: StatsReport) -> list[str]:
    """Aportes/retiros y caja real de XTB contra la caja calculada."""
    panel = report.panel
    if not panel or panel.get("contributions_clp") is None:
        return []
    lines = ["## Aportes y caja", ""]
    lines.append("| metrica | valor |")
    lines.append("|---|---:|")
    lines.append(f"| aportes acumulados | {_format('clp', panel.get('contributions_clp'))} |")
    lines.append(f"| retiros acumulados | {_format('clp', panel.get('withdrawals_clp'))} |")
    lines.append(f"| aportes netos | {_format('clp', panel.get('net_contributions_clp'))} |")
    lines.append(f"| caja XTB (real) | {_format('clp', panel.get('cash_broker_clp'))} |")
    lines.append(f"| caja calculada | {_format('clp', panel.get('cash_calculated_clp'))} |")
    difference = panel.get("cash_difference_clp")
    if isinstance(difference, (int, float)):
        lines.append(f"| diferencia | {_format('clp', difference)} |")
    lines.append("")
    flows = [item for item in _list(panel.get("recent_flows")) if isinstance(item, Mapping)]
    if flows:
        lines.append("| Fecha | Tipo | Monto CLP | Comentario |")
        lines.append("|---|---|---:|---|")
        for item in flows:
            lines.append(
                f"| {item.get('date')} | {item.get('kind')} | {_format('clp', item.get('amount_clp'))} | "
                f"{str(item.get('comment') or '-')[:80]} |"
            )
        lines.append("")
    return lines


def _panel_json_section(report: StatsReport) -> list[str]:
    """Bloque JSON final con los mismos datos del panel (contrato estable v10)."""
    payload: dict[str, object] = {
        "schema": STATS_SCHEMA,
        "account": report.account,
        "today": report.today.isoformat(),
        "generated_at": report.generated_at.isoformat(),
        "mode": report.mode,
        "fx": report.fx,
        "equity_clp": report.equity_clp,
        "cash_clp": report.cash_clp,
        "positions_value_clp": report.positions_value_clp,
        "panel": dict(report.panel),
        "compliance": dict(report.compliance),
        "maps": dict(report.maps),
        "data_status": dict(report.data_status),
        "closed_history": dict(report.closed_history),
        "rows": [
            {"ticker": row.ticker, "context": dict(row.context), "fields": dict(row.fields)} for row in report.rows
        ],
    }
    lines = ["## Datos del panel (JSON)", "", "```json"]
    lines.append(json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str))
    lines.extend(["```", ""])
    return lines


def _et_stamp(value: dt.datetime) -> str:
    """Momento de generacion en hora del mercado (ET), con respaldo UTC."""
    instant = value if value.tzinfo is not None else value.replace(tzinfo=dt.UTC)
    try:
        from zoneinfo import ZoneInfo

        local = instant.astimezone(ZoneInfo("America/New_York"))
        return local.strftime("%Y-%m-%d %H:%M ET")
    except Exception:  # sin tzdata la hora UTC sigue siendo util
        return instant.astimezone(dt.UTC).strftime("%Y-%m-%d %H:%M UTC")


def _session_hint(value: dt.datetime) -> str:
    """Indica si el informe parece de cierre, intradia o fuera de sesion regular."""
    instant = value if value.tzinfo is not None else value.replace(tzinfo=dt.UTC)
    try:
        from zoneinfo import ZoneInfo

        local = instant.astimezone(ZoneInfo("America/New_York"))
    except Exception:
        local = instant.astimezone(dt.UTC)
    if local.weekday() >= 5:
        return "fuera de sesion regular (datos provisionales)"
    minutes = local.hour * 60 + local.minute
    if 9 * 60 + 30 <= minutes < 16 * 60:
        return "intradia (cierre no confirmado)"
    if minutes >= 16 * 60:
        return "cierre probable"
    return "fuera de sesion regular (datos provisionales)"


def _et_hour(value: object) -> str:
    """``time_iso`` (UTC) -> hora del mercado, en ET con respaldo UTC. ``""`` si no se puede leer."""
    if not isinstance(value, str) or not value:
        return ""
    try:
        instant = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return ""
    if instant.tzinfo is None:
        return ""
    try:
        from zoneinfo import ZoneInfo

        return instant.astimezone(ZoneInfo("America/New_York")).strftime("%H:%M ET")
    except Exception:  # sin tzdata el dato sigue siendo util, en UTC
        return instant.astimezone(dt.UTC).strftime("%H:%M UTC")


def _ext_side(data: object) -> tuple[str, str]:
    """``(celda precio, celda volumen)`` de un bloque pre/after. Sin precio: ``("-", "-")``.

    La celda es ``precio (+var %) hora ET``: la variacion contra el cierre
    regular y la hora dejan a la vista si el dato es de la sesion de hoy o
    quedo atras, que es el riesgo real de leer horario extendido.
    """
    values = data if isinstance(data, Mapping) else {}
    price = _num(values.get("price"))
    if price is None:
        return "-", "-"
    cell = _format("num", price)
    pct = _num(values.get("change_pct"))
    if pct is not None:
        cell = f"{cell} ({_format('pct_signed', pct)})"
    hour = _et_hour(values.get("time_iso"))
    if hour:
        cell = f"{cell} {hour}"
    return cell, _format("int", _num(values.get("volume")))


def _extended_hours_section(report: StatsReport) -> list[str]:
    """Pre/after market por posicion, solo con datos (Yahoo, best effort).

    Se muestra con o sin ``--contexto``: es el precio mas actualizado que tiene
    el informe cuando corre fuera del horario regular, no contexto decorativo.
    Una fila entra si al menos un lado trajo precio; lo que falte queda ``-``,
    y sin ninguna fila la seccion no existe (cero ruido en modo offline).
    """
    body: list[str] = []
    for row in report.rows:
        quote = report.quotes.get(row.ticker)
        if not isinstance(quote, Mapping):
            continue
        pre_price, pre_vol = _ext_side(quote.get("pre_market"))
        post_price, post_vol = _ext_side(quote.get("after_market"))
        if pre_price == "-" and post_price == "-":
            continue
        body.append(f"| {row.ticker} | {pre_price} | {pre_vol} | {post_price} | {post_vol} |")
    if not body:
        return []
    lines = ["## Horario extendido (Pre/Post Market)", ""]
    lines.append("| Ticker | Pre-Market | Vol. pre | After-Market | Vol. post |")
    lines.append("|---|---:|---:|---:|---:|")
    lines.extend(body)
    lines.append("")
    lines.append(
        "Precio (variacion contra el cierre regular, hora ET) y volumen de la sesion extendida, "
        "fuente Yahoo. Solo aparece lo publicado: sin sesion extendida o sin dato la celda queda ``-``."
    )
    lines.append("")
    return lines


#: Nombre visible de cada clúster del resumen de cartera.
_CLUSTER_LABELS: dict[str, str] = {"semis": "semis", "ia_ampliada": "IA ampliada"}


def _market_section(report: StatsReport) -> list[str]:
    if not report.market and report.regime is None:
        return []
    lines = ["## Contexto de mercado", ""]
    if report.regime is not None:
        lines.extend(_regime_block(report.regime))
    if report.market:
        lines.append("| Benchmark | Nivel | 1 mes | SMA200 | vs SMA200 |")
        lines.append("|---|---:|---:|---:|---:|")
        for item in report.market:
            lines.append(
                f"| {item.label} | {_format('num', item.price)} | {_format('pct_signed', item.chg_1m_pct)} | "
                f"{_format('num', item.sma200)} | {_format('pct_signed', item.vs_sma200_pct)} |"
            )
        lines.append("")
    return lines


def _regime_block(regime: MarketRegime) -> list[str]:
    """Regimen del Paso 1 (v7): seis senales, sospechosos, amplitud y modo."""
    count = "-" if regime.count is None else str(regime.count)
    bucket = regime.bucket or "-"
    lines = ["### Regimen (Paso 1)", ""]
    lines.append(
        f"- Nivel **{regime.level}** (tramo **{bucket}**; {count} senales de estres de 6). "
        "Tramos: 0-1 normal, 2-3 cautela, >=4 defensivo."
    )
    if regime.mode:
        lines.append(f"- Modo de regimen: **{regime.mode}**.")
    if regime.signals:
        lines.append(f"- Senales cumplidas: {', '.join(regime.signals)}.")
    else:
        lines.append("- Senales cumplidas: ninguna.")
    if regime.near_threshold:
        lines.append(f"- A menos de 1 pp del umbral: {', '.join(regime.near_threshold)}.")
    if regime.suspicious:
        lines.append(f"- Benchmarks con dato sospechoso (no cuentan): {', '.join(regime.suspicious)}.")
        if regime.alt_count is not None:
            alt_bucket = regime.alt_bucket or "-"
            lines.append(
                f"- Escenario sin el sospechoso: **{count}** senales -> **{regime.level}** "
                f"({regime.mode or 'sin modo'}). Con el dato valido: **{regime.alt_count}** "
                f"senales (tramo {alt_bucket}) -> **{regime.alt_level}** "
                f"({regime.alt_mode or 'sin modo'})."
            )
            if regime.near_threshold:
                lines.append(f"- Umbral que cambiaria de modo: {', '.join(regime.near_threshold)}.")
            elif regime.alt_mode and regime.alt_mode != regime.mode:
                lines.append(
                    f"- El dato sospechoso cambia el modo a **{regime.alt_mode}**; confirmalo antes de usarlo."
                )
    if regime.portfolio_breadth_pct is not None:
        lines.append(f"- Amplitud de la cartera: {_format('pct', regime.portfolio_breadth_pct)} bajo su SMA200.")
    if regime.usdclp is not None:
        lines.append(f"- USD/CLP: {_format('num', regime.usdclp)}.")
    lines.append("")
    return lines


#: Nombre visible de cada fuente de materias primas. Lo que no esta queda ``-``.
_COMMODITY_SOURCES: dict[str, str] = {
    "tradingeconomics": "Trading Economics",
    "yahoo": "Yahoo",
}


def _commodity_source(item: Commodity) -> str:
    """Celda 'Fuente' de una materia prima: nombre de la fuente y unidad, o ``-``."""
    label = _COMMODITY_SOURCES.get(item.source, "")
    if not label:
        return "-"
    return f"{label} ({item.unit})" if item.unit else label


def _commodities_section(report: StatsReport) -> list[str]:
    if not report.commodities:
        return []
    lines = ["## Materias primas", ""]
    lines.append("| Materia prima | Fuente | Precio | 1 mes | YTD | Max 52S | Min 52S |")
    lines.append("|---|---|---:|---:|---:|---:|---:|")
    for item in report.commodities:
        lines.append(
            f"| {item.name} | {_commodity_source(item)} | {_format('num', item.price)} | "
            f"{_format('pct_signed', item.chg_1m_pct)} | {_format('pct_signed', item.chg_ytd_pct)} | "
            f"{_format('num', item.high_52w)} | {_format('num', item.low_52w)} |"
        )
    lines.append("")
    lines.append(
        "- El precio y la variacion a 1 mes/YTD salen de **Trading Economics** (`/commodities`); "
        "sus valores vienen de la tabla y no se recalculan. "
        "El maximo/minimo de 52 semanas sale de las velas de Yahoo, la unica fuente con historial. "
        "Precios contractuales de DRAM/NAND no tienen fuente integrada: si se necesitan, van por "
        "busqueda web y se declaran como fuente externa."
    )
    lines.append("")
    return lines


def _insiders_section(report: StatsReport) -> list[str]:
    if not any(row.insider_trades for row in report.rows):
        return []
    lines = ["## Insiders (Finviz)", ""]
    lines.append("| Ticker | Compras | Ventas | Neto USD |")
    lines.append("|---|---:|---:|---:|")
    for row in report.rows:
        if not row.insider_trades:
            continue
        net = insider_net(row.insider_trades)
        lines.append(f"| {row.ticker} | {net.buys} | {net.sells} | {_format('money', net.net_value)} |")
    lines.append("")
    lines.append("| Ticker | Fecha | Insider | Cargo | Tipo | Precio | Acciones | Valor |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for row in report.rows:
        for trade in row.insider_trades[:3]:
            date = trade.date.isoformat() if trade.date is not None else "-"
            lines.append(
                f"| {row.ticker} | {date} | {trade.owner or '-'} | {trade.relationship or '-'} | "
                f"{trade.transaction or '-'} | {_format('num', trade.price)} | {_format('int', trade.shares)} | "
                f"{_format('money', trade.value)} |"
            )
    lines.append("")
    lines.append(
        "El neto es compras menos ventas (Buy/Purchase menos Sale/Sell) de los ultimos "
        f"{INSIDER_WINDOW_DAYS} dias, en USD; la tabla de detalle muestra solo las 3 mas "
        "recientes por ticker. ``Option Exercise`` y otras figuras cuentan en la tabla pero "
        "no en el neto."
    )
    lines.append("")
    return lines


def _coverage_section(report: StatsReport) -> list[str]:
    lines = ["## Cobertura de datos", ""]
    lines.append("| Ticker | campos | cobertura | sin dato |")
    lines.append("|---|---:|---:|---|")
    total = report.total_fields
    for row in report.rows:
        present, missing = coverage(row.fields)
        pct = present / total * 100.0 if total > 0 else None
        panel = ", ".join(missing[:12]) + ("..." if len(missing) > 12 else "")
        lines.append(f"| {row.ticker} | {present}/{total} | {_format('pct', pct)} | {panel or '-'} |")
    lines.append("")
    return lines


def render_stats_summary(report: StatsReport) -> str:
    """Resumen compacto del stats (pocos KB): lo que hace falta para validar sin leer ~160 KB.

    Panel v11 (stop duro, pesos, riesgo, alarmas, splits), ventanas de earnings y los
    documentos primarios por posicion, que es lo que se abre para confirmar una senal V1.
    """
    data = report.compliance
    summary = _mapping(data.get("summary")) if data else {}
    cash_pct = summary.get("cash_pct")
    if cash_pct is None and report.equity_clp > 0.0:
        cash_pct = report.cash_clp / report.equity_clp * 100.0  # el panel v11 la calcula igual
    cash = _format("pct", cash_pct)
    lines = [
        f"# Resumen del stats - cuenta {report.account}",
        "",
        f"Ultimo cierre regular ({report.today}) - FX {report.fx:.2f} - equity "
        f"{report.equity_clp:,.0f} CLP - caja {cash}. El stats completo trae todos los campos.",
        "",
    ]
    lines.extend(v11_panel_lines(_mapping(data.get("v11"))) if data else [])
    performance = performance_lines(report)
    if performance:
        lines += ["## Rentabilidad real vs SPY", "", *performance]
    windows = [
        ("<= 5 sesiones", summary.get("earnings_5")),
        ("<= 10 sesiones", summary.get("earnings_10")),
        ("<= 15 sesiones", summary.get("earnings_15")),
    ]
    dated = [(label, [str(x) for x in _list(tickers)]) for label, tickers in windows]
    if any(names for _, names in dated):
        lines.append("## Earnings cercanos")
        lines.append("")
        lines.extend(f"- {label}: {', '.join(names)}" for label, names in dated if names)
        lines.append("")
    lines.append("## Documentos primarios del ultimo reporte")
    lines.append("")
    lines.append("| Ticker | Tipo | Fecha de resultados | Documento | EDGAR (comunicado 8-K / ultimo 10-Q o 10-K) |")
    lines.append("|---|---|---|---|---|")
    for row in report.rows:
        fields = row.fields
        url = fields.get("last_report_url")
        # Sin documento ligado: enlace a la lista de filings de EDGAR (acepta el ticker como CIK) para que
        # el validador lo busque ahi en vez de usar uno equivocado o quedarse sin fuente primaria.
        edgar = f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={row.ticker}&owner=include&count=40"
        document = (
            f"[abrir]({url})"
            if isinstance(url, str) and url
            else f"- (sin 8-K/10-Q ligado a la fecha; [buscar en EDGAR]({edgar}))"
        )
        lines.append(
            f"| {row.ticker} | {fields.get('last_report_type') or '-'} | "
            f"{fields.get('last_report_date') or '-'} | {document} | "
            f"{intel_view.earnings_doc_cell(report.intel, row.ticker)} |"
        )
    lines.append("")
    lines.extend(intel_view.render_section(report.intel))
    return "\n".join(lines)
