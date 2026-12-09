"""Modelos de configuracion y de dominio (spec v3.1 seccion 7).

Reglas:
- Los PARAMETROS viven en ``config/*.yaml``; aca solo se declara su forma y su
  rango valido. Ningun valor por defecto numerico se escribe en el codigo.
- La carga de archivos es I/O y vive en ``adapters/config_loader.py``; este
  modulo es puro.
- Los mensajes de error tienen que ser claros: los lee una persona, no un log.
"""

from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from swing.core.reasons import Reason

#: Alcance de equity por defecto: el broker de las acciones.
EQUITY_SCOPE_DEFAULT: list[Literal["xtb"]] = ["xtb"]


class StrictModel(BaseModel):
    """Base comun: rechaza claves desconocidas en vez de ignorarlas en silencio."""

    model_config = ConfigDict(extra="forbid", frozen=True)


# --------------------------------------------------------------------------- #
# Enums
# --------------------------------------------------------------------------- #


#: "unknown" es un valor valido: significa "no verificado todavia" y obliga al
#: planificador al valor conservador.
Unknown = Literal["unknown"]
TriState = bool | Unknown
TriStateStr = Literal["unknown"] | str


class Rejected(StrictModel):
    """Setup o entrada descartada, con el codigo exacto que va al informe.

    Vive aca y no en un modulo concreto porque ``stops`` y ``sizing`` lo devuelven
    y el motor lo consume: un rechazo es un objeto de dominio, no una excepcion.
    """

    reason: Reason
    detail: str = ""


# --------------------------------------------------------------------------- #
# strategy.yaml
# --------------------------------------------------------------------------- #


class DataConfig(StrictModel):
    """Frescura y origen de los datos (decision D3 y D9 de docs/DECISIONES.md).

    ``min_minutes_after_close`` no es un detalle: el fin de semana no hay velas y
    un merge de dia completo contra una vela incompleta es la forma clasica de
    fabricar un falso rompimiento. El reloj de la sesion tampoco esta verificado
    (verificacion #1), asi que se deja como parametro y no constante.
    """

    min_minutes_after_close: int = Field(ge=0, le=720)
    earnings_source_required: bool


class RegimeConfig(StrictModel):
    """Umbrales del regimen de mercado que resume ``stats --contexto``.

    Contexto de mercado informativo: seis senales de estres y un
    conteo 0-1 bajo, 2-3 medio (cautela), >=4 alto (defensivo). Una senal de un
    benchmark con dato sospechoso no cuenta. ``near_threshold_pp`` marca la senal
    que esta a menos de esos puntos porcentuales de su umbral.
    """

    vix_max: float = Field(gt=0.0, le=200.0)
    tnx_above_sma200_pct: float = Field(ge=0.0, le=100.0)
    dxy_above_sma200_pct: float = Field(ge=0.0, le=100.0)
    qqq_1m_max_pct: float = Field(gt=-100.0, lt=0.0)
    """QQQ a esta variacion (o peor) en un mes cuenta como senal de estres (``-8``)."""
    vix_1m_min_pct: float = Field(ge=0.0, le=1000.0)
    """VIX con esta variacion (o mayor) en un mes cuenta como senal (``40``)."""
    suspicious_1m_abs_pct: float = Field(gt=0.0, le=1000.0)
    """Variacion a 1 mes mayor a esto en valor absoluto marca el benchmark como sospechoso."""
    suspicious_sma_band: tuple[float, float] = (0.5, 2.0)
    """Rango nivel/SMA200 aceptable; fuera de el el benchmark es sospechoso."""
    vix_suspicious_1m_abs_pct: float = Field(default=200.0, gt=0.0, le=1000.0)
    vix_suspicious_sma_band: tuple[float, float] = (0.4, 5.0)
    """Limites propios del VIX, que se mueve mucho mas que un indice de acciones."""
    near_threshold_pp: float = Field(ge=0.0, le=100.0)

    @model_validator(mode="after")
    def _check(self) -> RegimeConfig:
        low, high = self.suspicious_sma_band
        if low <= 0.0 or high <= low:
            raise ValueError("regime.suspicious_sma_band requiere 0 < piso < techo")
        return self


class FactorSpec(StrictModel):
    """Un factor o cluster de diversificacion: tope, tickers curados y temas."""

    max_pct: float = Field(gt=0.0, le=100.0)
    tickers: tuple[str, ...] = ()
    themes: tuple[str, ...] = ()


class FactorsConfig(StrictModel):
    """``config/factors.yaml``: definicion unica de factores y tema por ticker."""

    max_factor_pct: float = Field(gt=0.0, le=100.0)
    max_theme_pct: float = Field(gt=0.0, le=100.0)
    factors: dict[str, FactorSpec]
    themes: dict[str, str] = {}

    @model_validator(mode="after")
    def _check(self) -> FactorsConfig:
        if not self.factors:
            raise ValueError("factors.yaml requiere al menos un factor")
        for name, spec in self.factors.items():
            if spec.max_pct > self.max_factor_pct:
                raise ValueError(
                    f"factors.{name}.max_pct ({spec.max_pct}) no puede superar max_factor_pct ({self.max_factor_pct})"
                )
        return self


class V11FactorStep(StrictModel):
    """Escalon del tope del factor IA: vigente desde ``since`` (inclusive)."""

    since: dt.date
    max_pct: float = Field(gt=0.0, le=100.0)


class V11SatelliteReduction(StrictModel):
    """Reduccion del satelite en tramos mensuales (R15, desde 2026-12-09; ``docs/BACKTEST_CARTERA.md``, transicion)."""

    start: dt.date  # mes del primer tramo
    from_pct: float = Field(gt=0.0, le=100.0)  # peso del satelite al empezar (% del patrimonio)
    tranches: int = Field(ge=1, le=24)  # meses hasta llegar a la meta final
    # Meta final (% del patrimonio); ``None`` = el tope del satelite. Tras el ultimo tramo la regla termina: el satelite sigue
    # bajando solo con aportes y stops (vuelven el recorte oportunista y la escalera).
    to_pct: float | None = Field(default=None, ge=0.0, le=100.0)


class V11Config(StrictModel):
    """Reglas de la estrategia v11 (``config/v11.yaml``; ver ``docs/ESTRATEGIA_v11.md``)."""

    start_date: dt.date
    risk_per_position_pct: float = Field(gt=0.0, le=100.0)
    hard_stop_max_pct: float = Field(gt=0.0, le=100.0)
    hard_stop_atr_mult: float = Field(gt=0.0, le=20.0)
    max_open_risk_pct: float | None = Field(gt=0.0, le=100.0)  # None = solo informa (v12: manda el estres)
    max_positions: int = Field(ge=1, le=500)
    max_theme_pct: float = Field(gt=0.0, le=100.0)
    max_weight_hold_pct: float = Field(gt=0.0, le=100.0)
    max_weight_hold_trim_pct: float = Field(gt=0.0, le=100.0)
    cash_target_pct: float = Field(ge=0.0, le=100.0)
    defensive_drawdown_pct: float = Field(gt=0.0, le=100.0)
    alarm_loss_pct: float = Field(gt=0.0, le=100.0)
    alarm_review_sessions: int = Field(ge=1, le=60)
    # Estancamiento: tras N ruedas desde la primera entrada, con el retorno sobre la entrada bajo ``stagnation_max_ret_pct`` y sin
    # estar en alarma de -20 %, la posicion pide un veredicto de tesis escrito (no se vende por esto). ``None`` = apagado.
    stagnation_sessions: int | None = Field(default=None, ge=5, le=500)
    stagnation_max_ret_pct: float = Field(default=5.0, ge=-100.0, le=1000.0)
    breakeven_r: float | None = Field(default=None, gt=0.0, le=100.0)
    trailing_atr_mult: float = Field(default=3.0, gt=0.0, le=20.0)
    trailing_start_r: float = Field(default=1.5, gt=0.0, le=100.0)
    lock_start_r: float | None = Field(default=None, gt=0.0, le=100.0)
    lock_fraction: float = Field(default=0.5, ge=0.0, le=1.0)
    chandelier_high: Literal["high_20", "since_anchor"] = "high_20"
    reentry_cooldown_sessions: int = Field(default=10, ge=0, le=250)
    correlation_sessions: int = Field(default=60, ge=5, le=500)
    max_factor_risk_pct: float | None = Field(default=6.0, gt=0.0, le=100.0)  # None = solo informa
    # Peso maximo al abrir (``None`` = ``max_weight_hold_pct``) y orden o sugerencia de recorte por sobrepeso.
    max_weight_open_pct: float | None = Field(default=None, gt=0.0, le=100.0)
    overweight_orders: bool = True
    # Recortes oportunistas del satelite: presupuesto mensual (% del valor del satelite) que el review sugiere vender, en
    # rebotes (cierre sobre la SMA20), cuando el estres, el factor o el peso estan sobre su tope. ``None`` = sin sugerencias.
    # Escalera de ordenes limite de venta del EXCESO de peso (no de la posicion): % sobre el precio de hoy de cada tramo.
    # Posiciones que el usuario quiere reducir aunque no excedan el peso maximo: ticker -> % de la posicion que se vende con la escalera.
    reduce_positions_pct: dict[str, float] = Field(default_factory=dict)
    # Posiciones que quieres llevar a un peso objetivo (% del patrimonio) con la escalera, aunque hoy no excedan el maximo.
    reduce_to_weight_pct: dict[str, float] = Field(default_factory=dict)
    trim_limit_steps_pct: list[float] = Field(default_factory=list)
    # Ancla de la escalera: ``price`` = % sobre el precio de hoy (``trim_limit_steps_pct``); ``entry`` = % sobre tu entrada media
    # (``trim_entry_steps_pct``), sin bajar nunca de ``trim_min_above_price_pct`` sobre el precio de hoy.
    trim_ladder_anchor: Literal["price", "entry"] = "price"
    trim_entry_steps_pct: list[float] = Field(default_factory=lambda: [-5.0, 0.0, 5.0])
    # Escalones propios por ticker (% sobre tu entrada media) en lugar de los generales, p. ej. para las que los analistas ven mucho mas arriba.
    trim_entry_steps_overrides: dict[str, list[float]] = Field(default_factory=dict)
    # Take profit sugerido (la estrategia no tiene uno fijo): tu entrada + ``take_profit_margin_pct`` %, y nunca menos que el precio de hoy +
    # ``take_profit_min_above_price_pct`` %. Siempre queda sobre tu entrada. ``None`` = apagado.
    take_profit_margin_pct: float | None = Field(default=None, ge=0.0, le=1000.0)
    take_profit_min_above_price_pct: float = Field(default=5.0, ge=0.0, le=1000.0)
    # Escalones sobre el PRECIO DE HOY (% sobre el cierre) para posiciones concretas, aunque la escalera general este anclada a la entrada:
    # para las que el motivo de vender es el negocio y no tu precio de compra.
    trim_price_steps_overrides: dict[str, list[float]] = Field(default_factory=dict)
    trim_min_above_price_pct: float = Field(default=1.0, ge=0.0, le=100.0)
    opportunistic_trim_monthly_pct: float | None = Field(default=None, gt=0.0, le=100.0)
    # R15: reemplaza al recorte oportunista y a la escalera mientras el satelite este sobre la meta del mes.
    satellite_reduction: V11SatelliteReduction | None = None
    # Presupuesto de perdida en estres: peso del factor x golpe + resto x golpe (``None`` = apagado).
    max_stress_loss_pct: float | None = Field(default=None, gt=0.0, le=100.0)
    stress_factor_shock_pct: float = Field(default=45.0, gt=0.0, le=100.0)
    stress_other_shock_pct: float = Field(default=30.0, gt=0.0, le=100.0)
    # Bloques fuera del satelite: ETF amplio (nucleo), oro y renta fija (defensivo). Tickers como salen del export de XTB.
    # No llevan stop, alarma ni peso maximo; cuentan en el estres y en la asignacion objetivo.
    core_tickers: list[str] = Field(default_factory=list)
    gold_tickers: list[str] = Field(default_factory=list)
    bond_tickers: list[str] = Field(default_factory=list)
    stress_core_shock_pct: float = Field(default=35.0, ge=0.0, le=100.0)
    stress_gold_shock_pct: float = Field(default=20.0, ge=0.0, le=100.0)
    stress_bond_shock_pct: float = Field(default=3.0, ge=0.0, le=100.0)
    # Bolsillo libre: compras fuera de las reglas hasta este % del patrimonio no se marcan como desvio (``None`` = ninguno).
    free_pocket_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    monthly_contribution_clp: float | None = Field(default=None, gt=0.0)  # aporte regular (estima la convergencia)
    core_target_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    defensive_target_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    # Tope del satelite (acciones individuales, % del patrimonio): sobre el, no hay compras nuevas en el satelite (las posiciones
    # se mantienen hasta su stop o tesis rota) y el aporte va al nucleo y al defensivo. ``None`` = sin tope.
    satellite_max_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    # SPY bajo su SMA200: ``block`` frena toda compra; ``scale`` permite comprar con el riesgo escalado.
    regime_mode: Literal["block", "scale"] = "block"
    regime_entry_scale: float = Field(default=0.5, gt=0.0, le=1.0)
    contribution_cash_share_pct: float = Field(default=50.0, ge=0.0, le=100.0)
    contribution_max_candidates: int = Field(default=3, ge=1, le=20)
    factor_name: str = "ia_ampliada"
    factor_schedule: list[V11FactorStep]

    @model_validator(mode="after")
    def _check(self) -> V11Config:
        if self.max_weight_hold_trim_pct > self.max_weight_hold_pct:
            raise ValueError("v11.max_weight_hold_trim_pct no puede superar max_weight_hold_pct")
        if not self.factor_schedule:
            raise ValueError("v11.factor_schedule requiere al menos un escalon")
        dates = [step.since for step in self.factor_schedule]
        if dates != sorted(dates) or len(set(dates)) != len(dates):
            raise ValueError("v11.factor_schedule debe estar ordenado por fecha, sin repetidas")
        return self


class GatesConfig(StrictModel):
    rs_lookback_days: int = Field(ge=20, le=504)
    min_above_52w_low: float = Field(gt=1.0, le=10.0)
    min_vs_52w_high: float = Field(gt=0.0, le=1.0)
    min_avg_volume: int = Field(ge=0)
    min_price: float = Field(gt=0.0)
    earnings_entry_blackout_sessions: int = Field(ge=0, le=250)

    @model_validator(mode="after")
    def _check(self) -> GatesConfig:
        return self


class ScoreAnchors(StrictModel):
    """Anclas para normalizar cada metrica fundamental a ``0..1``.

    Cada par ``good``/``bad`` define una interpolacion lineal: en ``forward_pe``,
    ``pb`` y ``debt`` el ancla ``good`` es el valor **menor**; en el resto, el
    **mayor**. Un valor fuera del rango se recorta a ``0`` o ``1``. Sin anclas en
    config el scoring seria una constante cocida en el codigo, que es justo lo
    que el spec prohibe.
    """

    forward_pe_good: float = Field(gt=0.0)
    forward_pe_bad: float = Field(gt=0.0)
    pb_good: float = Field(gt=0.0)
    pb_bad: float = Field(gt=0.0)
    roe_good: float
    roe_bad: float
    margin_good: float
    margin_bad: float
    debt_good: float = Field(ge=0.0)
    debt_bad: float = Field(gt=0.0)
    rev_growth_good: float
    rev_growth_bad: float
    eps_growth_good: float
    eps_growth_bad: float
    upside_good: float
    upside_bad: float
    # Consenso de analistas (``recommendationMean`` de Yahoo: 1 = compra fuerte,
    # 5 = venta). Menor es mejor. Con defaults para no romper configs viejas.
    rec_good: float = Field(default=1.5, ge=1.0, le=5.0)
    rec_bad: float = Field(default=3.5, ge=1.0, le=5.0)
    # Revision a 60 dias del consenso de EPS del proximo ano (fraccion); solo entra con ``use_revisions``.
    revision_good: float = 0.05
    revision_bad: float = -0.05

    @model_validator(mode="after")
    def _check(self) -> ScoreAnchors:
        lower_better = (
            ("forward_pe", self.forward_pe_good, self.forward_pe_bad),
            ("pb", self.pb_good, self.pb_bad),
            ("debt", self.debt_good, self.debt_bad),
            ("rec", self.rec_good, self.rec_bad),
        )
        for name, good, bad in lower_better:
            if good >= bad:
                raise ValueError(f"fundamentals.score.{name}_good ({good}) debe ser menor que {name}_bad ({bad})")
        higher_better = (
            ("roe", self.roe_good, self.roe_bad),
            ("margin", self.margin_good, self.margin_bad),
            ("rev_growth", self.rev_growth_good, self.rev_growth_bad),
            ("eps_growth", self.eps_growth_good, self.eps_growth_bad),
            ("upside", self.upside_good, self.upside_bad),
            ("revision", self.revision_good, self.revision_bad),
        )
        for name, good, bad in higher_better:
            if good <= bad:
                raise ValueError(f"fundamentals.score.{name}_good ({good}) debe ser mayor que {name}_bad ({bad})")
        return self


class AxisThresholds(StrictModel):
    """Cortes (0..100) que traducen el score de un bloque a un eje ``-2..+2``.

    Se usan en el informe de ``review``: cada bloque (valor, calidad, crecimiento,
    proyecciones) es un eje y la suma es el puntaje del activo. Los cortes son
    configurables para que el informe lea sus umbrales de la config, no del codigo.
    """

    plus2: float = Field(default=75.0, ge=0.0, le=100.0)
    plus1: float = Field(default=60.0, ge=0.0, le=100.0)
    minus1: float = Field(default=40.0, ge=0.0, le=100.0)
    minus2: float = Field(default=25.0, ge=0.0, le=100.0)

    @model_validator(mode="after")
    def _check(self) -> AxisThresholds:
        if not (self.plus2 > self.plus1 > self.minus1 > self.minus2):
            raise ValueError(
                "fundamentals.axes debe cumplir plus2 > plus1 > minus1 > minus2; recibio "
                f"{self.plus2}/{self.plus1}/{self.minus1}/{self.minus2}"
            )
        return self


class FundamentalWeights(StrictModel):
    """Peso relativo de cada bloque del score compuesto (no tienen que sumar 1)."""

    value: float = Field(ge=0.0, le=1.0)
    quality: float = Field(ge=0.0, le=1.0)
    growth: float = Field(ge=0.0, le=1.0)
    projections: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _check(self) -> FundamentalWeights:
        if self.value + self.quality + self.growth + self.projections <= 0.0:
            raise ValueError("fundamentals.weights no puede sumar 0")
        return self


class FundamentalsConfig(StrictModel):
    """Criterios fundamentales del screener (seccion 5.2 ampliada).

    Un tope/piso en ``None`` desactiva ese filtro. ``require_fundamentals`` decide
    si un ticker sin datos fundamentales se rechaza (``True``) o solo se reporta
    sin score (``False``). ``require_target`` exige objetivo de analistas.
    """

    value_mode: Literal["absolute", "sector"] = "absolute"
    """``sector``: el valor compara el P/E con la mediana de su sector y suma el rendimiento de FCF de 12 meses."""
    rel_pe_good: float = Field(default=0.7, gt=0.0)
    rel_pe_bad: float = Field(default=1.5, gt=0.0)
    fcf_yield_good: float = 0.08
    fcf_yield_bad: float = 0.0
    min_sector_peers: int = Field(default=3, ge=1, le=100)
    max_forward_pe: float | None = Field(default=None, gt=0.0)
    max_trailing_pe: float | None = Field(default=None, gt=0.0)
    max_price_to_book: float | None = Field(default=None, gt=0.0)
    use_price_to_book: bool = False
    """Si el P/B entra en la puerta y en el score de valor. Por defecto ``False``: el
    P/B no es comparable entre sectores (una empresa asset-light tiene P/B alto sin
    estar cara: AAPL 46, ANET 16) y como tope absoluto descarta compounders de alto ROE.
    El P/E sigue midiendo el valor. ``max_price_to_book``/``pb_good``/``pb_bad`` solo se
    aplican con ``True``."""
    min_return_on_equity: float | None = None
    min_profit_margin: float | None = None
    min_revenue_growth: float | None = None
    max_debt_to_equity: float | None = Field(default=None, ge=0.0)
    min_target_upside_pct: float | None = None
    min_analyst_count: int = Field(default=0, ge=0)
    min_operating_margin: float | None = None
    """Margen operativo minimo (fraccion; v11: positivo)."""
    require_positive_fcf: bool = False
    """Exige FCF del ultimo trimestre reportado > 0 (v11)."""
    min_f_score: int | None = Field(default=None, ge=0, le=9)
    """F-Score de Piotroski minimo (v11: 7). ``None`` desactiva la puerta."""
    min_f_score_computed: int = Field(default=7, ge=1, le=9)
    """Senales minimas calculables para confiar en el F-Score; con menos, se rechaza."""
    use_revisions: bool = False
    """Suma la revision del consenso de EPS (60 dias) al bloque de proyecciones. Apagado hasta que el seguimiento del
    screen (`diario_screen.jsonl`, que guarda la revision de cada candidato) muestre que ordena mejor."""
    require_target: bool
    require_fundamentals: bool
    score: ScoreAnchors
    weights: FundamentalWeights
    axes: AxisThresholds = Field(default_factory=AxisThresholds)


class ScreenerConfig(StrictModel):
    """Ajustes del screener de compra.

    ``momentum_weight`` es la fraccion del score final que aporta la fuerza
    relativa (percentil del universo); el resto es el score fundamental. En 0 el
    momentum solo desempata, como antes. ``min_rs_percentile`` (``None`` = sin
    piso) descarta lo que va peor que ese percentil del universo.
    """

    top: int = Field(ge=1, le=500)
    min_composite_score: float = Field(ge=0.0, le=100.0)
    require_fundamentals: bool
    momentum_weight: float = Field(default=0.0, ge=0.0, le=1.0)
    diversification_weight: float = Field(default=0.0, ge=0.0, le=1.0)
    """Peso de la diversificacion en el score: premia la baja correlacion del candidato con tu cartera."""
    correlation_sessions: int = Field(default=60, ge=20, le=500)
    track_horizons: list[int] = Field(default_factory=lambda: [20, 60])
    min_rs_percentile: float | None = Field(default=None, ge=0.0, le=100.0)
    min_coverage: float = Field(default=0.5, ge=0.0, le=1.0)
    """Cobertura minima de campos fundamentales (0..1). Bajo ese piso el candidato
    no se rankea por un score construido con demasiados huecos."""
    max_pct_above_sma50: float | None = Field(default=20.0, gt=0.0, le=100.0)
    """Extension maxima sobre la SMA50 en % (``None`` desactiva el filtro). Evita
    comprar un impulso ya estirado."""
    max_per_theme: int | None = Field(default=4, ge=1, le=100)
    """Maximo de candidatos por tema en el recorte final (``None`` desactiva)."""
    exclude_earnings_blackout: bool = False
    """Saca del recorte a quien reporta dentro de ``gates.earnings_entry_blackout_sessions``
    (la misma puerta G6 que el motor aplica a una entrada) y rellena con los siguientes."""
    fail_closed_earnings: bool = True
    """Con ``exclude_earnings_blackout``, una fecha de earnings ausente **con la fuente
    consultada** tambien rechaza (``INDICATOR_NOT_READY``), como el G6 del motor. Con
    la fuente no disponible (``--offline``) no se puede saber y no filtra."""
    momentum_lookback_days: int = Field(default=252, ge=21, le=1000)
    momentum_skip_days: int = Field(default=21, ge=0, le=252)
    min_momentum_percentile: float | None = Field(default=None, ge=0.0, le=100.0)
    """Momentum 12-1 (retorno a ``lookback`` sin las ultimas ``skip`` ruedas, Jegadeesh-Titman):
    percentil minimo dentro del universo (v11: 67, tercio superior). ``None`` desactiva."""
    exclude_held: bool = True
    """No propone comprar lo que ya tenes: si hay export de XTB, los tickers abiertos
    salen del recorte y entra el siguiente. Tambien avisa si un candidato cae en un tema
    que ya esta sobre ``risk.max_theme_pct``."""


class IndicatorsConfig(StrictModel):
    atr_period: int = Field(ge=2, le=100)
    swing_low_days: int = Field(ge=2, le=200)


class ThesisRules(StrictModel):
    """Umbrales con que ``review`` evalua la tesis de cada posicion (``state/tesis.yaml`` puede sobrescribirlos).

    *Rota* = evidencia dura (perdida operativa, advertencia de continuidad, documento critico de la SEC).
    *En riesgo* = deterioro que pide un veredicto escrito, no una venta.
    """

    margin_yoy_risk_bps: float = -500.0
    """Caida interanual del margen operativo (pb) desde la que la tesis queda en riesgo."""
    eps_revision_risk_pct: float = -10.0
    """Revision a 60 dias del EPS del proximo ano (%) desde la que la tesis queda en riesgo."""
    guidance_risk_pct: float = -5.0
    """Guia de la empresa bajo el consenso (%) desde la que la tesis queda en riesgo."""
    revenue_growth_floor_pct: float = 0.0
    """Crecimiento de ingresos (%) bajo el cual la tesis queda en riesgo."""
    net_debt_jump_pct: float = 50.0
    """Alza de la deuda neta en el trimestre (% de la deuda neta previa) que pone la tesis en riesgo."""


class IntelConfig(StrictModel):
    """Fuentes automaticas: SEC (primaria), noticias (secundaria) y evaluacion de la tesis."""

    enabled: bool = True
    sec_lookback_days: int = Field(default=30, ge=1, le=365)
    """Ventana de documentos de la SEC que se listan como alerta en ``stats``/``review``."""
    sec_min_severity: Literal["critica", "alta", "media", "info"] = "media"
    going_concern_check: bool = True
    """Busca la advertencia de continuidad (*going concern*) en el ultimo 10-Q/10-K."""
    news_enabled: bool = True
    news_days: int = Field(default=7, ge=1, le=30)
    news_max_items: int = Field(default=4, ge=0, le=20)
    screen_alert_days: int = Field(default=120, ge=0, le=730)
    """El screen descarta candidatos con un documento critico o alto de la SEC en esta ventana (0 = no revisa)."""
    screen_check_going_concern: bool = True
    thesis: ThesisRules = Field(default_factory=ThesisRules)
    judgment_horizons: list[int] = Field(default_factory=lambda: [20, 60])
    """Sesiones a las que se mide el diario de juicio (recomendaciones del validador)."""


def _default_factor_weights() -> dict[str, float]:
    # Recalibrado 2026-12-06 con ``swing validar --factores`` (2012-2026, S&P 500 + S&P 400): accruals fue el unico
    # factor con IC 95 % > 0 en los 4 horizontes; SUE, aceleracion de ventas y momentum, positivos sin significancia;
    # valor clasico, ROIC, F-Score y baja volatilidad no predijeron. FCF yield queda como unico factor de precio.
    # Sin sesgo de supervivencia (membresia historica y dividendos) ninguno es significativo: se mantienen sin sobreajustar.
    return {
        "accruals": 2.0,
        "sue": 1.0,
        "rev_accel": 1.0,
        "mom_12_1": 1.0,
        "fcf_yield": 1.0,
    }


class FactorScreenConfig(StrictModel):
    """Screen por factores (``core.factores``): pesos medidos con ``swing validar --factores`` y filtros de riesgo.

    El score es el promedio ponderado de los percentiles de cada factor dentro de su sub-industria (o sector). Un peso
    negativo invierte el factor. Los filtros solo sacan riesgo (perdidas, caja negativa, tendencia rota, iliquidez);
    no exigen estar cerca del maximo ni un F-Score alto, para no dejar fuera lo que esta a buen precio.
    """

    enabled: bool = True
    universe: Literal["amplio", "sp500"] = "amplio"
    weights: dict[str, float] = Field(default_factory=_default_factor_weights)
    min_weight_share: float = Field(default=0.6, gt=0.0, le=1.0)
    require_positive_operating_income: bool = True
    require_positive_fcf: bool = True
    require_above_sma200: bool = True
    min_adv_usd: float = Field(default=20e6, ge=0.0)
    min_price: float = Field(default=5.0, ge=0.0)
    min_market_cap: float = Field(default=2e9, ge=0.0)
    max_per_sector: int = Field(default=3, ge=1, le=50)
    top: int = Field(default=15, ge=3, le=100)
    hold_months: int = Field(default=6, ge=1, le=24)
    """Horizonte de tenencia con que se mide el backtest (las primas de valor y calidad pagan a 6-12 meses)."""

    @model_validator(mode="after")
    def _check(self) -> FactorScreenConfig:
        from swing.core.factores import FACTORS

        unknown = sorted(set(self.weights) - set(FACTORS))
        if unknown:
            raise ValueError(f"factores.weights: factores desconocidos {unknown}; validos: {sorted(FACTORS)}")
        if not any(self.weights.values()):
            raise ValueError("factores.weights no puede ser todo 0")
        return self


class StrategyConfig(StrictModel):
    """``config/strategy.yaml``: datos, indicadores, screener y contexto de mercado.

    Las reglas de la estrategia (riesgo, stops, salidas, factor IA) estan en ``V11Config``.
    """

    data: DataConfig
    indicators: IndicatorsConfig
    regime: RegimeConfig
    gates: GatesConfig
    fundamentals: FundamentalsConfig
    screener: ScreenerConfig
    intel: IntelConfig = Field(default_factory=IntelConfig)
    factores: FactorScreenConfig = Field(default_factory=FactorScreenConfig)


# --------------------------------------------------------------------------- #
# watchlist.yaml / themes.yaml
# --------------------------------------------------------------------------- #


class WatchlistConfig(StrictModel):
    universe: tuple[str, ...] = ()
    excluded: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _check(self) -> WatchlistConfig:
        overlap = set(self.universe) & set(self.excluded)
        if overlap:
            raise ValueError(f"watchlist: tickers a la vez en universe y excluded: {sorted(overlap)}")
        return self


class ThemesConfig(StrictModel):
    themes: dict[str, str] = Field(default_factory=dict)
    aliases: dict[str, str] = Field(default_factory=dict)
