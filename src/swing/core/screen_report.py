"""Informe Markdown del recomendador de acciones (``screen``).

Modulo **puro**: recibe el ranking, las tesis de la IA, las exclusiones y los
metadatos ya resueltos por el CLI y devuelve el Markdown. No toca red, disco ni
reloj. El JSON de candidatos sigue siendo ``state/candidates.json``; este informe
es la version legible y fechada que queda en ``output/screen_<marca>.md``.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from typing import Any

from swing.core.discovery import DiscoveredCandidate, RejectedCandidate
from swing.core.screen_journal import GroupSummary, HorizonSummary


def _num(value: object, digits: int = 2) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "-"
    return f"{float(value):,.{digits}f}"


def _pct(value: object, digits: int = 1) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "-"
    return f"{float(value) * 100.0:.{digits}f} %"


def _pct_points(value: object, digits: int = 1) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "-"
    return f"{float(value):.{digits}f} %"


def _cell(text: object) -> str:
    return " ".join(str(text or "").split()).replace("|", "\\|")


def _setting(settings: Mapping[str, object], key: str, default: str = "-") -> str:
    value = settings.get(key)
    if value is None:
        return "sin tope"
    if isinstance(value, bool):
        return "si" if value else "no"
    if isinstance(value, (int, float)):
        return f"{float(value):g}"
    return str(value)


def _earnings_cell(report: ScreenReport, ticker: str) -> str:
    day = report.earnings.get(ticker)
    sessions = report.sessions_to_earnings.get(ticker)
    parts: list[str] = []
    if day is not None:
        parts.append(day.isoformat())
    if sessions is not None:
        parts.append(f"{sessions} ses")
        blackout = report.settings.get("earnings_blackout_sessions")
        if isinstance(blackout, (int, float)) and sessions <= int(blackout):
            parts[-1] += " !"
    return " / ".join(parts) if parts else "-"


def suggested_entry(close: float, atr_pct: float, sma50: float | None) -> float:
    """Precio limite de compra sugerido: un retroceso de 1 x ATR bajo el cierre, sin bajar de la SMA50 si esta bajo el cierre.

    Si la SMA50 esta bajo el cierre y cerca (acciones poco extendidas), manda la SMA50 como soporte; si esta lejos, el retroceso de
    1 ATR. Si la accion ya cierra bajo su SMA50 (soporte perdido), solo cuenta el retroceso de 1 ATR. Es una orden limite: puede no
    ejecutarse si la accion no retrocede.
    """
    pullback = close * (1.0 - atr_pct / 100.0)
    if sma50 is not None and 0.0 < sma50 < close:
        return max(pullback, sma50)
    return pullback


def _entry_cell(report: ScreenReport, candidate: DiscoveredCandidate) -> str:
    """``Entrada sugerida (distancia al cierre)``; ``-`` sin datos de ATR."""
    if candidate.atr_pct <= 0.0 or candidate.close <= 0.0:
        return "-"
    entry = suggested_entry(candidate.close, candidate.atr_pct, report.sma50.get(candidate.ticker))
    return f"{entry:,.2f} ({(entry / candidate.close - 1.0) * 100.0:+.1f} %)"


def _sizing_cells(report: ScreenReport, atr_pct: object) -> str:
    """``Stop % | Peso max %`` segun v11: stop = min(tope, mult x ATR %); peso = riesgo x escala / stop, con tope."""
    sizing = report.sizing
    if sizing is None or isinstance(atr_pct, bool) or not isinstance(atr_pct, (int, float)) or atr_pct <= 0:
        return "- | -"
    stop = min(sizing["stop_max_pct"], sizing["stop_mult"] * float(atr_pct))
    weight = min(sizing["weight_cap_pct"], sizing["risk_pct"] * sizing["regime_scale"] / stop * 100.0)
    return f"{stop:.1f} | {weight:.1f}"


def _portfolio_context_lines(report: ScreenReport) -> list[str]:
    """Estado de la cartera para comprar: bloqueos, regimen, asignacion y destino del aporte (del ultimo review)."""
    context = report.context
    if not context:
        return []
    lines = ["## Compras segun tu cartera", ""]
    date = context.get("date")
    stale = f" (estado del review del {date}; corre `review` para actualizarlo)" if date else ""
    raw_blocks = context.get("blocks")
    blocks = raw_blocks if isinstance(raw_blocks, list) else []
    if blocks:
        lines.append(
            f"- **NO PASA hoy**{stale}: {'; '.join(str(b) for b in blocks)}. La lista sirve de watchlist con disparador: cuando se levanten los bloqueos."
        )
    else:
        lines.append(f"- Compras permitidas{stale}.")
    scale = context.get("entry_risk_scale")
    if isinstance(scale, (int, float)) and scale < 1.0:
        lines.append(
            f"- Regimen en contra (SPY bajo su SMA200): una compra nueva entra con {float(scale) * 100:.0f} % del riesgo normal."
        )
    alloc = context.get("allocation")
    if isinstance(alloc, Mapping):
        lines.append(
            f"- Asignacion: nucleo {_pct_points(alloc.get('core_pct'))} (objetivo {_pct_points(alloc.get('core_target_pct'), 0)}), "
            f"satelite {_pct_points(alloc.get('satellite_pct'))}"
            + (f" (tope {_pct_points(alloc.get('satellite_max_pct'), 0)})" if alloc.get("satellite_max_pct") is not None else "")
            + f", defensivo {_pct_points(alloc.get('defensive_pct'))} "
            f"(objetivo {_pct_points(alloc.get('defensive_target_pct'), 0)}), caja {_pct_points(alloc.get('cash_pct'))}."
        )
    contribution = context.get("contribution_line")
    if contribution:
        lines.append(f"- {contribution}")
    instruments = context.get("instruments")
    if isinstance(instruments, Mapping) and any(instruments.values()):
        lines.append(
            "- Instrumentos para el nucleo y el defensivo (segun XTB; verifica ticker y moneda al comprar): "
            + "; ".join(f"{name}: {', '.join(values)}" for name, values in instruments.items() if values)
            + "."
        )
    lines.append("")
    return lines


def _tracking_lines(report: ScreenReport) -> list[str]:
    """Que paso con los candidatos de corridas anteriores, contra el SPY."""
    lines = ["## Seguimiento del screen", ""]
    if not report.tracking:
        lines += [
            f"Sin resultados todavia: {report.tracked_days} fecha(s) guardada(s) en el diario; el primer resumen sale cuando una fecha "
            "cumpla 20 sesiones. Es la unica forma de validar la seleccion con evidencia propia.",
            "",
        ]
        return lines
    lines += [
        "| Plazo (sesiones) | Candidatos medidos | Retorno medio | Exceso vs SPY | Le ganaron al SPY |",
        "|---:|---:|---:|---:|---:|",
    ]
    for item in report.tracking:
        lines.append(
            f"| {item.horizon} | {item.picks} | {item.mean_return * 100:+.1f} % | {item.mean_excess * 100:+.1f} % | "
            f"{item.beat_share * 100:.0f} % |"
        )
    lines += ["", "Pocas observaciones y fechas solapadas: no es una prueba hasta acumular meses.", ""]
    for title, groups, note in (
        (
            "Contra todo lo que paso los filtros ese dia (canasta de control, igual peso por fecha)",
            report.tracking_vs_control,
            "La prueba central: si el top no le gana a la canasta de control durante meses, ordenar por factores no "
            "agrega nada sobre filtrar el riesgo. En `top - filtros`, el exceso es top menos control y \"le ganaron\" es "
            "la fraccion de fechas en que el top supero al control.",
        ),
        (
            "Por tramo de puesto",
            report.tracking_by_rank,
            "Si el orden del ranking sirve, los puestos 1-3 deberian ganarle a los 7+ de forma sostenida.",
        ),
        (
            "Por revision del consenso de EPS (60 dias)",
            report.tracking_by_revision,
            "Prueba antes de sumar la revision al score (`fundamentals.use_revisions`): solo si los de revision > 0 le "
            "ganan a los otros durante meses.",
        ),
    ):
        if not groups:
            continue
        lines += [f"**{title}:**", "", "| Grupo | Plazo | Medidos | Retorno medio | Exceso vs SPY | Le ganaron al SPY |"]
        lines.append("|---|---:|---:|---:|---:|---:|")
        for group in groups:
            for item in group.summaries:
                lines.append(
                    f"| {group.group} | {item.horizon} | {item.picks} | {item.mean_return * 100:+.1f} % | "
                    f"{item.mean_excess * 100:+.1f} % | {item.beat_share * 100:.0f} % |"
                )
        lines += ["", note, ""]
    return lines


def _intel_lines(report: ScreenReport) -> list[str]:
    """Documentos de la SEC y titulares de cada candidato (primaria y secundaria), para la tesis de compra."""
    if not report.intel:
        return []
    lines = ["## Fuentes automaticas de los candidatos", ""]
    lines.append(
        "SEC = documentos de los ultimos meses (PRIMARIA; los criticos o altos ya sacaron al candidato del ranking). "
        "Titulares = Google News (SECUNDARIA: dicen que mirar, no bastan para decidir)."
    )
    lines.append("")
    for candidate in report.candidates:
        info = report.intel.get(candidate.ticker)
        if not isinstance(info, Mapping):
            continue
        parts: list[str] = []
        raw_alerts = info.get("alerts")
        alerts = [a for a in raw_alerts if isinstance(a, Mapping)] if isinstance(raw_alerts, list) else []
        if alerts:
            parts.append(
                "SEC: "
                + "; ".join(f"[{a.get('form')} {a.get('filed')}]({a.get('url')}) {a.get('meaning')}" for a in alerts[:3])
            )
        doc = info.get("earnings_doc")
        if isinstance(doc, Mapping) and doc.get("url"):
            parts.append(f"ultimo comunicado de resultados: [{doc.get('form')} {doc.get('filed')}]({doc.get('url')})")
        raw_heads = info.get("news")
        heads = [h for h in raw_heads if isinstance(h, Mapping)] if isinstance(raw_heads, list) else []
        if heads:
            parts.append(
                "titulares: "
                + "; ".join(f"[{_cell(str(h.get('title')))}]({h.get('url')}) ({h.get('source')})" for h in heads[:3])
            )
        if parts:
            lines.append(f"- **{candidate.ticker}:** " + " | ".join(parts))
    lines.append("")
    return lines


def _money(value: object) -> str:
    if not isinstance(value, (int, float)):
        return "-"
    for limit, suffix in ((1e12, " B"), (1e9, " MM"), (1e6, " M")):
        if abs(value) >= limit:
            return f"{value / limit:,.1f}{suffix}"
    return f"{value:,.0f}"


def _factor_lines(report: ScreenReport) -> list[str]:
    """Valoracion, borrador de tesis y condiciones que la invalidan, por candidato (screen por factores)."""
    if not report.factor_views:
        return []
    summary = report.factor_summary
    weights = summary.get("weights") or {}
    lines = [
        "## Valoracion y tesis por candidato (screen por factores)",
        "",
        "Score = promedio ponderado de percentiles dentro de su sub-industria (pesos: "
        + ", ".join(f"{k} {v:g}" for k, v in weights.items())
        + f"). {summary.get('with_factors', '-')} empresas con datos de la SEC; {summary.get('passed', '-')} pasan los filtros "
        "de riesgo (utilidad operativa y FCF > 0, o utilidad neta > 0 en bancos y aseguradoras; sobre la SMA200, liquidez "
        "y tamano). En la tabla de candidatos, Valor/Calidad/Crec/Proy = bloques precio/calidad/proyeccion/tecnico.",
        "",
    ]
    lines += [
        "**Seleccion no validada:** en el backtest sin sesgo de supervivencia (`swing validar --factores`: membresia "
        "historica de los indices y dividendos, 2012-2026) ningun factor fue significativo y el top no le gano al SPY. "
        "Usalo como fuente de ideas con su valoracion y tesis, no como promesa de retorno extra; la prueba real es el "
        "seguimiento contra la canasta de control (al final del informe).",
        "",
    ]
    out = summary.get("out") or {}
    if isinstance(out, dict) and out:
        lines += ["Fuera del ranking: " + "; ".join(f"{reason} {count}" for reason, count in out.items()) + ".", ""]
    lines += [
        "| # | Ticker | Score | Precio | Calidad | Proyeccion | Tecnico | Rinde (utilidades) | FCF / cap. | Valor razonable (p25-p75) | vs hoy | Crec. implicito FCF | Capitalizacion |",
        "|---:|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|",
    ]
    for index, candidate in enumerate(report.candidates, start=1):
        view = report.factor_views.get(candidate.ticker)
        if view is None:
            continue
        b = view.blocks
        fair = view.fair
        fair_cell = f"{fair[0]:,.2f}-{fair[2]:,.2f}" if fair else "-"
        vs = f"{(fair[1] / candidate.close - 1) * 100:+.0f} %" if fair else "-"
        ey, fcf = view.factors.get("ey"), view.factors.get("fcf_yield")
        growth = view.growth_implied
        lines.append(
            f"| {index} | {candidate.ticker} | {view.score:.0f} | {_num(b.get('precio'), 0)} | {_num(b.get('calidad'), 0)} | "
            f"{_num(b.get('proyeccion'), 0)} | {_num(b.get('tecnico'), 0)} | {_pct_frac(ey)} | {_pct_frac(fcf)} | {fair_cell} | {vs} | "
            f"{_pct_frac(growth)} | {_money(view.base.get('market_cap'))} |"
        )
    lines += [
        "",
        "Valor razonable = precio al que su rendimiento de utilidades volveria a su percentil 75 / mediana / 25 de 5 anos "
        "(supone utilidades constantes). Crecimiento implicito = crecimiento anual del FCF por 10 anos que justifica el valor "
        "de empresa (descuento 9 %, perpetuidad 2,5 %): si es bajo frente a lo que crece el negocio, el precio es exigente "
        "solo en apariencia. Ambos son referencias, no objetivos de precio.",
        "",
        "**Borrador de tesis (lo escribe el motor; el validador lo juzga) y que la invalidaria:**",
        "",
    ]
    for candidate in report.candidates:
        view = report.factor_views.get(candidate.ticker)
        if view is None:
            continue
        lines.append(f"- **{candidate.ticker}:** {view.thesis}")
        lines += [f"  - Invalida: {item}." for item in view.invalidates]
        lines += [f"  - **Dato incoherente:** {item}." for item in getattr(view, "warnings", [])]
    lines.append("")
    return lines


def _pct_frac(value: object) -> str:
    return f"{float(value) * 100:+.1f} %" if isinstance(value, (int, float)) else "-"


def _revision_cell(value: float | None) -> str:
    return "-" if value is None else f"{value * 100:+.1f} %"


def _score_note(settings: Mapping[str, object]) -> str:
    """Como se arma el score y que dice la columna de correlacion, con los pesos vigentes."""
    raw = settings.get("diversification_weight")
    weight = float(raw) if isinstance(raw, (int, float)) else 0.0
    if weight <= 0.0:
        return "Score = score fundamental mezclado con el momentum segun `momentum_weight`."
    return (
        f"Score = {(1.0 - weight) * 100:.0f} % score fundamental y {weight * 100:.0f} % diversificacion. **Corr. cartera** = "
        f"correlacion de los retornos diarios con tu cartera actual en las ultimas {_setting(settings, 'correlation_sessions')} "
        "sesiones: mientras mas baja, mas diversifica (sobre 0.60 se mueve casi como lo que ya tienes). Sin dato, el score no cambia."
    )


def _diff_list(diff: Mapping[str, object], key: str) -> list[str]:
    values = diff.get(key)
    if not isinstance(values, list):
        return []
    out: list[str] = []
    for item in values:
        if isinstance(item, Mapping):
            ticker = str(item.get("ticker") or "")
            if ticker:
                if key in {"up", "down"}:
                    out.append(f"{ticker} ({item.get('from')} → {item.get('to')})")
                else:
                    out.append(ticker)
        elif item:
            out.append(str(item))
    return out


def render_screen_report(report: ScreenReport) -> str:
    """Markdown estable del screener: resumen, tabla, tesis, filtros y cambios."""
    settings = report.settings
    stamp = report.generated_at.strftime("%Y-%m-%d %H:%M UTC")
    lines: list[str] = []
    lines.append("# Screen de acciones")
    lines.append("")
    lines.append(
        f"Datos al {report.today} - generado {stamp} - universo "
        f"**{report.universe_source}** ({report.universe_count} tickers) - "
        f"config {report.config_hash or 'sin hash'}."
    )
    lines.append("")
    lines.append(
        f"Top {report.limit}; score minimo {report.threshold:g}; "
        f"cobertura minima {_setting(settings, 'min_coverage')}; "
        f"extension maxima SMA50 {_setting(settings, 'max_pct_above_sma50')}; "
        f"tope por tema {_setting(settings, 'max_per_theme')}."
    )
    lines.append("")

    lines.extend(_portfolio_context_lines(report))
    lines.append("## Resumen")
    lines.append("")
    lines.append("| metrica | valor |")
    lines.append("|---|---:|")
    lines.append(f"| tickers evaluados | {report.evaluated} |")
    lines.append(f"| pasan tecnico + fundamentales | {report.kept} |")
    lines.append(f"| con score fundamental | {report.scored} |")
    lines.append(f"| guardados en el informe | {len(report.candidates)} |")
    lines.append(f"| universo | {report.universe_source} ({report.universe_count}) |")
    lines.append("")

    if report.candidates:
        lines.append("## Candidatos")
        lines.append("")
        lines.append(
            "| # | Ticker | Tema | Score | Fund | Valor | Calidad | Crec | Proy | Upside | "
            "Cobertura | Datos | RS % | Earnings | ADV MUSD | Precio | Entrada sugerida | ATR % | Stop % | Peso max % | Corr. cartera | Rev. EPS 60d |"
        )
        lines.append(
            "|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|"
        )
        for index, candidate in enumerate(report.candidates, start=1):
            lines.append(
                f"| {index} | {candidate.ticker} | {_cell(candidate.theme)} | "
                f"{_num(candidate.composite)} | {_num(candidate.fundamental)} | "
                f"{_num(candidate.value, 1)} | {_num(candidate.quality, 1)} | "
                f"{_num(candidate.growth, 1)} | {_num(candidate.projections, 1)} | "
                f"{_pct(candidate.target_upside)} | {_pct(candidate.coverage, 0)} | "
                f"{candidate.data_quality} | {candidate.rs_percentile:.1f} | "
                f"{_earnings_cell(report, candidate.ticker)} | "
                f"{_num(candidate.adv_usd / 1e6, 1)} | {_num(candidate.close)} | {_entry_cell(report, candidate)} | "
                f"{_num(candidate.atr_pct, 1)} | {_sizing_cells(report, candidate.atr_pct)} | {_num(candidate.correlation)} | "
                f"{_revision_cell(report.revisions.get(candidate.ticker))} |"
            )
        lines.append("")
        lines.append(_score_note(report.settings))
        lines.append("")
        lines.append(
            "`Datos` distingue `ok` de `sin_datos`. Un `-` es 'sin dato', nunca cero. **Entrada sugerida** = orden limite de compra "
            "a un retroceso de 1 x ATR bajo el cierre, sin bajar de la SMA50: puede no ejecutarse si la accion no retrocede; "
            "el screen puntua la valoracion (PER y flujo de caja), la extension sobre la SMA50 y el potencial de analistas, "
            "pero no el momento de entrada."
        )
        lines.append("")
    else:
        lines.append("## Candidatos")
        lines.append("")
        lines.append("Sin candidatos que cumplan el tecnico, los fundamentales y los filtros.")
        lines.append("")

    lines.extend(_factor_lines(report))
    lines.extend(_tracking_lines(report))
    lines.extend(_intel_lines(report))
    lines.append("## Tesis de compra")
    lines.append("")
    lines.append(
        "Sin IA externa: la tesis de cada candidato (2 lineas y que la invalida) la escribe Claude Code en la "
        "sesion con la skill `revision-cierre`. `Stop %` y `Peso max %` son las reglas v11 (1 % de riesgo, tope 8 %, "
        "la mitad con SPY bajo su SMA200); el tamano final lo fija `review`."
    )
    lines.append("")

    lines.append("## Filtros y exclusiones")
    lines.append("")
    any_exclusion = False
    if report.rejected:
        any_exclusion = True
        lines.append("### Rechazados por fundamentales")
        lines.append("")
        lines.append("| Ticker | Motivo | Detalle |")
        lines.append("|---|---|---|")
        for item in report.rejected[:20]:
            reason = item.reasons[0] if item.reasons else None
            code = reason.reason.value if reason is not None else "-"
            detail = reason.detail if reason is not None else "-"
            lines.append(f"| {item.ticker} | {code} | {_cell(detail)} |")
        if len(report.rejected) > 20:
            lines.append(f"| ... | ... | {len(report.rejected) - 20} mas |")
        lines.append("")
    for title, values in (
        ("Fuera por earnings en el blackout", report.in_blackout),
        ("Fuera por earnings sin fecha", report.no_date),
        ("Fuera por ya estar en cartera", report.held_out),
        ("Fuera por tope de tema", report.theme_capped),
        ("Sin velas suficientes", report.missing),
        ("Fuera por alerta de la SEC (documento critico/alto o advertencia de continuidad)", report.sec_out),
    ):
        if values:
            any_exclusion = True
            lines.append(f"- **{title}:** {', '.join(values)}.")
    if not any_exclusion:
        lines.append("Sin exclusiones.")
    lines.append("")

    lines.append("## Cambios vs corrida anterior")
    lines.append("")
    entered = _diff_list(report.diff, "entered")
    exited = _diff_list(report.diff, "exited")
    up = _diff_list(report.diff, "up")
    down = _diff_list(report.diff, "down")
    if entered:
        lines.append(f"- **Entraron:** {', '.join(entered)}.")
    if exited:
        lines.append(f"- **Salieron:** {', '.join(exited)}.")
    if up:
        lines.append(f"- **Subieron:** {', '.join(up)}.")
    if down:
        lines.append(f"- **Bajaron:** {', '.join(down)}.")
    if not (entered or exited or up or down):
        lines.append("Sin cambios respecto de la corrida anterior.")
    lines.append("")

    lines.append("## Metodologia y limites")
    lines.append("")
    lines.append(
        "- El ranking es determinista: score fundamental (valor comparado con sus pares y rendimiento de FCF, calidad, "
        "crecimiento y proyecciones con poco peso) mezclado con la diversificacion frente a tu cartera. El momentum solo filtra. "
        "Estos criterios no estan validados con datos historicos: el seguimiento del screen es lo que los medira."
    )
    lines.append(
        "- El P/B esta apagado por defecto (`fundamentals.use_price_to_book`): no es "
        "comparable entre sectores; el valor lo miden el P/E contra la mediana de su industria (o, sin pares suficientes, mitad "
        "contra su sector y mitad absoluto, entre los que pasan el tecnico) "
        "y el flujo de caja libre de 12 meses sobre la capitalizacion. Comparar con pares no corrige un maximo de ciclo del "
        "sector entero."
    )
    lines.append(
        "- El universo del S&P 500 es el de **hoy**; cualquier backtest historico arrastra sesgo de supervivencia."
    )
    lines.append("- `Stop %`, `Peso max %` y la entrada sugerida son referencias: el stop, el tamano y las ordenes los resuelve `review`.")
    lines.append(
        f"- Candidatos persistidos en `{report.candidates_path or 'state/candidates.json'}`; "
        "el JSON incluye metadatos y diff."
    )
    lines.append("")
    lines.append("---")
    lines.append("*No es asesoria financiera personalizada; es una lista de candidatos para revisar.*")
    return "\n".join(lines) + "\n"


class ScreenReport:
    """Datos ya resueltos para el Markdown del screener (sin red ni disco)."""

    def __init__(
        self,
        *,
        today: dt.date,
        generated_at: dt.datetime,
        universe_source: str,
        universe_count: int,
        settings: Mapping[str, object],
        config_hash: str | None,
        threshold: float,
        limit: int,
        evaluated: int,
        kept: int,
        scored: int,
        candidates: Sequence[DiscoveredCandidate],
        earnings: Mapping[str, dt.date],
        sessions_to_earnings: Mapping[str, int | None],
        rejected: Sequence[RejectedCandidate] = (),
        in_blackout: Sequence[str] = (),
        no_date: Sequence[str] = (),
        held_out: Sequence[str] = (),
        theme_capped: Sequence[str] = (),
        missing: Sequence[str] = (),
        diff: Mapping[str, object] | None = None,
        candidates_path: str | None = None,
        sizing: Mapping[str, float] | None = None,
        context: Mapping[str, object] | None = None,
        sma50: Mapping[str, float] | None = None,
        tracking: Sequence[HorizonSummary] | None = None,
        tracked_days: int = 0,
        tracking_by_rank: Sequence[GroupSummary] = (),
        tracking_by_revision: Sequence[GroupSummary] = (),
        tracking_vs_control: Sequence[GroupSummary] = (),
        sec_out: Sequence[str] = (),
        intel: Mapping[str, Mapping[str, object]] | None = None,
        revisions: Mapping[str, float | None] | None = None,
        factor_views: Mapping[str, Any] | None = None,
        factor_summary: Mapping[str, Any] | None = None,
    ) -> None:
        self.factor_views = dict(factor_views or {})
        self.factor_summary = dict(factor_summary or {})
        self.tracking = tuple(tracking or ())
        self.tracking_by_rank = tuple(tracking_by_rank)
        self.tracking_by_revision = tuple(tracking_by_revision)
        self.tracking_vs_control = tuple(tracking_vs_control)
        self.sec_out = tuple(sec_out)
        self.intel = dict(intel or {})
        self.revisions = dict(revisions or {})
        self.tracked_days = tracked_days
        self.sma50 = dict(sma50) if sma50 is not None else {}
        self.sizing = dict(sizing) if sizing is not None else None
        self.context = dict(context) if context is not None else None
        self.today = today
        self.generated_at = generated_at
        self.universe_source = universe_source
        self.universe_count = universe_count
        self.settings = dict(settings)
        self.config_hash = config_hash
        self.threshold = threshold
        self.limit = limit
        self.evaluated = evaluated
        self.kept = kept
        self.scored = scored
        self.candidates = tuple(candidates)
        self.earnings = dict(earnings)
        self.sessions_to_earnings = dict(sessions_to_earnings)
        self.rejected = tuple(rejected)
        self.in_blackout = tuple(in_blackout)
        self.no_date = tuple(no_date)
        self.held_out = tuple(held_out)
        self.theme_capped = tuple(theme_capped)
        self.missing = tuple(missing)
        self.diff = dict(diff or {})
        self.candidates_path = candidates_path
