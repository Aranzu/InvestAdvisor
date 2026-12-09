"""Tesis escrita por posicion y su evaluacion automatica contra los datos del ``stats`` y de la SEC.

Cada posicion tiene en ``state/tesis.yaml`` un ``motivo`` (por que se compro), condiciones propias en texto
(``invalida``, las juzga el validador) y, si hace falta, umbrales propios (``umbrales``). El motor revisa en
cada corrida las condiciones medibles y asigna un estado:

- **ROTA**: evidencia dura en los datos (perdida operativa en el trimestre y en 12 meses, advertencia de
  continuidad). Pide un veredicto de salida escrito; no vende solo.
- **REVISAR**: documento critico de la SEC (aviso de atraso, estados no confiables, cambio de auditor,
  exclusion de bolsa). El validador lee el documento y decide en <= 5 sesiones.
- **EN RIESGO**: deterioro medible (FCF negativo dos trimestres, margen cayendo, revisiones o guia a la baja,
  ingresos cayendo, deuda neta saltando). Pide un veredicto escrito, no una venta.
- **INTACTA**: nada de lo anterior.

Ningun estado obliga a vender: la unica venta obligatoria es el stop (R10).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from swing.core.factores import is_balance_sheet_financial
from swing.core.models import ThesisRules

STATUS_ORDER = {"ROTA": 0, "REVISAR": 1, "EN RIESGO": 2, "INTACTA": 3, "N/A": 4}


@dataclass(frozen=True, slots=True)
class ThesisSpec:
    ticker: str
    motivo: str = ""
    invalida: tuple[str, ...] = ()
    umbrales: Mapping[str, float] = field(default_factory=dict)
    revisado: str = ""

    @property
    def has_motive(self) -> bool:
        text = self.motivo.strip().lower()
        return bool(text) and not text.startswith("(completar")

    @classmethod
    def from_mapping(cls, ticker: str, data: Mapping[str, object] | None) -> ThesisSpec:
        data = data or {}
        raw_inv = data.get("invalida")
        invalida = (
            tuple(str(x) for x in raw_inv if str(x).strip())
            if isinstance(raw_inv, list)
            else ((str(raw_inv),) if raw_inv else ())
        )
        raw_th = data.get("umbrales")
        umbrales: dict[str, float] = {}
        if isinstance(raw_th, Mapping):
            for key, value in raw_th.items():
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    umbrales[str(key)] = float(value)
        return cls(
            ticker=ticker,
            motivo=str(data.get("motivo") or ""),
            invalida=invalida,
            umbrales=umbrales,
            revisado=str(data.get("revisado") or ""),
        )


@dataclass(frozen=True, slots=True)
class ThesisStatus:
    ticker: str
    status: str
    reasons: tuple[str, ...]
    motivo: str
    invalida: tuple[str, ...]
    missing_motive: bool

    def to_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "reasons": list(self.reasons),
            "motivo": self.motivo,
            "invalida": list(self.invalida),
            "missing_motive": self.missing_motive,
        }


def _num(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if number == number else None


def rules_for(spec: ThesisSpec, base: ThesisRules) -> ThesisRules:
    """Umbrales de la posicion: los de config, con los que ``tesis.yaml`` sobrescriba."""
    known = set(ThesisRules.model_fields)
    overrides = {k: v for k, v in spec.umbrales.items() if k in known}
    return base.model_copy(update=overrides) if overrides else base


def evaluate(
    spec: ThesisSpec,
    fields: Mapping[str, object],
    rules: ThesisRules,
    *,
    sec_alerts: Sequence[Mapping[str, object]] = (),
    going_concern: bool | None = None,
    instrument: bool = False,
) -> ThesisStatus:
    """Estado de la tesis con los campos del ``stats`` (porcentajes en %, margen Y/Y en pb) y las alertas SEC."""
    if instrument:
        return ThesisStatus(spec.ticker, "N/A", ("instrumento de nucleo o defensivo",), spec.motivo, spec.invalida, False)
    rules = rules_for(spec, rules)
    broken: list[str] = []
    review: list[str] = []
    risk: list[str] = []
    notes: list[str] = []  # hechos que se informan sin cambiar el estado

    margin_q = _num(fields.get("oper_margin_last_q"))
    margin_ttm = _num(fields.get("oper_margin"))
    if margin_q is not None and margin_q < 0.0:
        if margin_ttm is not None and margin_ttm < 0.0:
            broken.append(f"perdida operativa: margen {margin_q:.1f} % el trimestre y {margin_ttm:.1f} % en 12 meses")
        else:
            risk.append(f"margen operativo negativo en el ultimo trimestre ({margin_q:.1f} %)")
    if going_concern:
        broken.append("advertencia de continuidad (going concern) en el ultimo 10-Q/10-K")

    for alert in sec_alerts:
        severity = str(alert.get("severity"))
        label = f"{alert.get('form')} del {alert.get('filed')}: {alert.get('meaning')}"
        if severity == "critica":
            review.append(f"SEC {label}")

    # En bancos y aseguradoras el flujo operativo incluye depositos, prestamos y primas: FCF y deuda neta no miden lo
    # mismo que en una empresa comun (igual que en el screen por factores).
    financial = is_balance_sheet_financial(str(fields.get("industry") or ""))
    fcf_last, fcf_prior = _num(fields.get("fcf_last_q")), _num(fields.get("fcf_prior_q"))
    cfo_last, cfo_prior = _num(fields.get("cfo_last_q")), _num(fields.get("cfo_prior_q"))
    if not financial and fcf_last is not None and fcf_prior is not None and fcf_last < 0.0 and fcf_prior < 0.0:
        detail = f"({fcf_prior / 1e6:,.0f} y {fcf_last / 1e6:,.0f} M)"
        if cfo_last is not None and cfo_prior is not None and cfo_last > 0.0 and cfo_prior > 0.0:
            # Caja operativa positiva: el FCF es negativo por inversion (capex). Se informa, no pone la tesis en riesgo.
            notes.append(f"FCF negativo dos trimestres por inversion {detail}; caja operativa positiva")
        else:
            risk.append(f"FCF negativo dos trimestres {detail} con caja operativa negativa")
    yoy = _num(fields.get("oper_margin_yoy_bps"))
    if yoy is not None and yoy <= rules.margin_yoy_risk_bps:
        risk.append(f"margen operativo {yoy:+.0f} pb interanual (umbral {rules.margin_yoy_risk_bps:+.0f})")
    revision = None if fields.get("eps_revision_ny_suppressed") else _num(fields.get("eps_revision_ny_pct"))
    if revision is not None and revision <= rules.eps_revision_risk_pct:
        risk.append(f"EPS del proximo ano revisado {revision:+.1f} % en 60 dias (umbral {rules.eps_revision_risk_pct:+.0f} %)")
    guidance = _num(fields.get("guidance_vs_consensus_pct"))
    if guidance is not None and guidance <= rules.guidance_risk_pct:
        risk.append(f"guia {guidance:+.1f} % bajo el consenso (umbral {rules.guidance_risk_pct:+.0f} %)")
    growth = _num(fields.get("revenue_growth"))
    if growth is not None and growth < rules.revenue_growth_floor_pct:
        risk.append(f"ingresos {growth:+.1f} % interanual (piso {rules.revenue_growth_floor_pct:+.0f} %)")
    net_debt, change = _num(fields.get("net_debt")), _num(fields.get("net_debt_change"))
    market_cap = _num(fields.get("market_cap"))
    if net_debt is not None and change is not None and not financial:
        prior = net_debt - change
        # Una base chica infla el %: el salto debe pesar ademas >= 2 % de la capitalizacion (si se conoce).
        material = market_cap is None or market_cap <= 0.0 or change >= 0.02 * market_cap
        if prior > 0.0 and net_debt > 0.0 and material and change / prior * 100.0 >= rules.net_debt_jump_pct:
            risk.append(f"deuda neta +{change / prior * 100.0:.0f} % en el trimestre")

    if broken:
        status = "ROTA"
    elif review:
        status = "REVISAR"
    elif risk:
        status = "EN RIESGO"
    else:
        status = "INTACTA"
    return ThesisStatus(
        ticker=spec.ticker,
        status=status,
        reasons=tuple(broken + review + risk + notes),
        motivo=spec.motivo,
        invalida=spec.invalida,
        missing_motive=not spec.has_motive,
    )


def template(ticker: str, name: str | None, today: str) -> dict[str, object]:
    """Entrada nueva de ``tesis.yaml`` para una posicion sin tesis (el validador completa el motivo)."""
    return {
        "motivo": f"(completar: por que se compro {name or ticker} y que se espera)",
        "invalida": ["(completar: hecho concreto que haria vender, p. ej. 'margen operativo < 20 % dos trimestres')"],
        "umbrales": {},
        "revisado": today,
    }
