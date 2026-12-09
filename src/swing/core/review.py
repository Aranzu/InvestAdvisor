"""Informe de ``review`` de la estrategia v11.

Estructura (conclusion y contexto primero):

1. Contexto de mercado (cifras del motor + lectura del validador).
2. Hechos relevantes de las posiciones (validador: noticias y documentos primarios).
3. Recomendacion por accion: accion, SL (stop duro), TP (niveles de proteccion), argumento y catalizadores.
4. Conclusion y proximos pasos (validador + ordenes por regla, bloqueos y destino del aporte).
5. Anexo: panel v11, alertas y diario.

Las unicas ordenes que genera el motor son las de la capa rigida de v11:

- **R10** stop duro tocado (cierre bajo el stop): vender 100 % la sesion siguiente.
- **R4b** peso sobre el maximo de mantencion: recortar hasta el peso de recorte.

El texto (contexto, hechos, argumento, catalizadores, conclusion) lo escribe Claude Code en
``state/analisis_cierre.md`` con secciones ``##`` conocidas y un ``### TICKER`` por accion; el motor lo
reparte en el informe (``parse_notes``). La estrategia **no tiene take profit fijo**: el "TP" son los niveles
desde los que el stop empieza a subir (trailing Chandelier desde +1R sobre la entrada; break-even y asegurar ganancia, si estan activos, tambien).
"""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from swing.core import intel as intel_view
from swing.core.calendar import SessionCalendar
from swing.core.stats import PositionStats, StatsReport, performance_lines, v11_panel_lines
from swing.core.v11 import (
    STATUS_ALARM,
    STATUS_OK,
    STATUS_OVERWEIGHT,
    STATUS_STOP,
    contribution_line,
    convergence_line,
    reduction_line,
)

RULE_STOP = "R10 stop duro tocado"
RULE_WEIGHT = "R4b peso sobre el maximo"


@dataclass(frozen=True, slots=True)
class Order:
    ticker: str
    pct: float
    """Fraccion de la posicion a vender (0-1)."""
    shares: float | None
    price: float | None
    stop: float | None
    rule: str
    detail: str
    value_clp: float | None = None
    """Valor de lo que se vende, en CLP."""

    @property
    def action(self) -> str:
        return "VENDER 100 %" if self.pct >= 0.9999 else f"RECORTAR {self.pct * 100:.0f} %"


def build_orders(
    v11_rows: Sequence[Mapping[str, Any]],
    stats_rows: Sequence[PositionStats],
) -> list[Order]:
    """Ordenes por regla a partir del panel v11 (``R10`` manda sobre ``R4b``)."""
    context = {row.ticker: row.context for row in stats_rows}
    orders: list[Order] = []
    for item in v11_rows:
        ticker = str(item.get("ticker"))
        flags = [str(flag) for flag in item.get("flags") or []]
        weight = float(item.get("weight_equity_pct") or 0.0)
        info = context.get(ticker, {})
        raw_shares = info.get("volume")
        shares = float(raw_shares) if isinstance(raw_shares, (int, float)) else None
        raw_value = info.get("value_clp")
        value = float(raw_value) if isinstance(raw_value, (int, float)) else None
        price = item.get("price")
        stop = item.get("hard_stop")
        if STATUS_STOP in flags:
            pct, rule = 1.0, RULE_STOP
            detail = (
                f"cierre {price:.2f} en o bajo el stop duro {stop:.2f}"
                if price and stop
                else "cierre bajo el stop duro"
            )
        elif (
            STATUS_OVERWEIGHT in flags
            and weight > 0.0
            and item.get("trim_to_pct")
            and item.get("trim_mode", "order") == "order"
        ):
            target = float(item["trim_to_pct"])
            pct, rule = max(0.0, (weight - target) / weight), RULE_WEIGHT
            detail = f"pesa {weight:.2f} % sobre el maximo; baja a {target:.0f} %"
        else:
            continue
        orders.append(
            Order(
                ticker=ticker,
                pct=pct,
                shares=shares * pct if shares is not None else None,
                price=float(price) if isinstance(price, (int, float)) else None,
                stop=float(stop) if isinstance(stop, (int, float)) else None,
                rule=rule,
                detail=detail,
                value_clp=value * pct if value is not None else None,
            )
        )
    return orders


# --------------------------------------------------------------------------- analisis del validador

#: Secciones ``##`` reconocidas del analisis (clave normalizada -> destino en el informe).
_SECTION_KEYS: tuple[tuple[str, str], ...] = (
    ("contexto", "market"),
    ("mercado", "market"),
    ("hechos", "news"),
    ("noticias", "news"),
    ("por accion", "tickers"),
    ("posiciones", "tickers"),
    ("conclusion", "conclusion"),
    ("proximos pasos", "conclusion"),
    ("no verifi", "unverified"),
)
_RECO = re.compile(r"\*{0,2}recomendacion:?\*{0,2}:?\s*(.+)", re.IGNORECASE)


def _norm(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return plain.strip().lower()


#: Palabras que cuentan como veredicto de tesis escrito (alarma de -20 % y posiciones estancadas).
_VERDICT_WORDS = ("tesis intacta", "tesis rota", "tesis debilitada", "tesis en riesgo", "veredicto")


@dataclass(slots=True)
class Notes:
    """Analisis del validador repartido por seccion."""

    preamble: str = ""
    sections: dict[str, str] = field(default_factory=dict)
    tickers: dict[str, str] = field(default_factory=dict)
    extra: list[tuple[str, str]] = field(default_factory=list)

    def has_verdict(self, ticker: str) -> bool:
        """El bloque del ticker trae un veredicto de tesis (``tesis intacta``, ``tesis rota``, ``veredicto``...)."""
        plain = _norm(self.tickers.get(ticker, ""))
        return any(needle in plain for needle in _VERDICT_WORDS)

    def recommendation(self, ticker: str) -> str | None:
        """Primera linea ``Recomendacion: ...`` del bloque del ticker."""
        for line in self.tickers.get(ticker, "").splitlines():
            match = _RECO.match(_norm(line).lstrip("-* "))
            if match:
                raw = line.split(":", 1)[1] if ":" in line else line
                return raw.strip(" *").strip() or None
        return None


def parse_notes(text: str, tickers: Sequence[str] = ()) -> Notes:
    """Reparte el analisis: ``## Seccion`` conocida -> ``sections``; ``### TICKER`` -> ``tickers``.

    Un ``### X`` cuenta como ticker si ``X`` (primera palabra) esta en ``tickers`` o, sin lista, si es un
    simbolo en mayusculas. Las secciones desconocidas quedan en ``extra`` (van al anexo). Un ``#`` de
    primer nivel se ignora.
    """
    known = set(tickers)
    pre: list[str] = []
    sections: dict[str, list[str]] = {}
    by_ticker: dict[str, list[str]] = {}
    extra: list[tuple[str, list[str]]] = []
    current = pre
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("### "):
            word = re.split(r"[\s\-:(]", stripped[4:].strip(), maxsplit=1)[0].strip("*")
            if (word in known) if known else bool(re.fullmatch(r"[A-Z][A-Z0-9.]{0,9}", word)):
                current = by_ticker.setdefault(word, [])
                continue
        elif stripped.startswith("## "):
            title = stripped[3:].strip()
            key = next((dest for prefix, dest in _SECTION_KEYS if _norm(title).startswith(prefix)), None)
            if key is None:
                current = []
                extra.append((title, current))
            elif key == "tickers":
                current = []  # el encabezado de la seccion; los ### TICKER traen el contenido
            else:
                current = sections.setdefault(key, [])
            continue
        elif stripped.startswith("# "):
            continue
        current.append(line)

    def _join(chunk: list[str]) -> str:
        return "\n".join(chunk).strip()

    return Notes(
        preamble=_join(pre),
        sections={k: _join(v) for k, v in sections.items() if _join(v)},
        tickers={k: _join(v) for k, v in by_ticker.items()},
        extra=[(t, _join(b)) for t, b in extra if _join(b)],
    )


#: Secciones que el analisis debe traer para que el informe quede completo.
REQUIRED_SECTIONS: tuple[tuple[str, str], ...] = (
    ("market", "Contexto de mercado"),
    ("news", "Hechos relevantes"),
    ("conclusion", "Conclusion y proximos pasos"),
)


def overdue_alarms(report: StatsReport) -> list[str]:
    """Tickers con la alarma de -20 % vencida (paso el plazo para escribir el veredicto de tesis)."""
    data = report.compliance
    v11 = data.get("v11") if isinstance(data, Mapping) else None
    rows = v11.get("positions") if isinstance(v11, Mapping) else None
    return [str(r.get("ticker")) for r in rows or [] if isinstance(r, Mapping) and r.get("alarm_overdue")]


def coverage_gaps(notes: Notes, held: Sequence[str], overdue: Sequence[str] = ()) -> list[str]:
    """Lo que le falta al analisis del validador para cubrir la cartera completa.

    Cada posicion debe tener su ``### TICKER`` con ``Recomendacion``, ``Argumento``, ``Catalizadores`` y al
    menos una cifra etiquetada ``PRIMARIA`` (documento primario abierto); las de ``overdue`` (alarma vencida), ademas
    un veredicto de tesis escrito. Vacio = cobertura completa.
    """
    gaps = [f"falta la seccion '{title}'" for key, title in REQUIRED_SECTIONS if key not in notes.sections]
    for ticker in held:
        block = notes.tickers.get(ticker)
        if not block:
            gaps.append(f"{ticker}: sin bloque de analisis")
            continue
        plain = _norm(block)
        missing = [
            label
            for label, needle in (
                ("recomendacion", "recomendacion"),
                ("argumento", "argumento"),
                ("catalizadores", "catalizador"),
                ("fuente PRIMARIA", "primari"),  # "PRIMARIA" o "documento primario"
            )
            if needle not in plain
        ]
        if ticker in overdue and not notes.has_verdict(ticker):
            missing.append("veredicto de tesis ('tesis intacta' o 'tesis rota' y por que; alarma de -20 % vencida)")
        if missing:
            gaps.append(f"{ticker}: falta {', '.join(missing)}")
    return gaps


# --------------------------------------------------------------------------- formato


def _pct(value: object, digits: int = 2) -> str:
    return f"{value:.{digits}f} %" if isinstance(value, (int, float)) and not isinstance(value, bool) else "-"


def _signed(value: object, digits: int = 1) -> str:
    return f"{value:+.{digits}f} %" if isinstance(value, (int, float)) and not isinstance(value, bool) else "-"


def _num(value: object) -> str:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return "-"
    return f"{value:,.2f}" if abs(value) >= 1 else f"{value:.4f}"


def _market_lines(report: StatsReport) -> list[str]:
    """Tabla de benchmarks y regimen (cifras del motor)."""
    lines: list[str] = []
    regime = report.regime
    if regime is not None:
        parts = [f"regimen de estres **{regime.level}**"]
        if regime.spy_vs_sma200_pct is not None:
            side = "sobre" if regime.spy_vs_sma200_pct >= 0 else "BAJO"
            parts.append(f"SPY {side} su SMA200 ({regime.spy_vs_sma200_pct:+.1f} %)")
        if regime.vix is not None:
            parts.append(f"VIX {regime.vix:.1f}")
        if regime.usdclp is not None:
            parts.append(f"USD/CLP {regime.usdclp:,.2f}")
        lines += [f"- {'; '.join(parts)}."]
        if regime.signals:
            lines.append(f"- Senales de estres: {', '.join(regime.signals)}.")
        if regime.suspicious:
            lines.append(f"- Excluidos por dato sospechoso: {', '.join(regime.suspicious)}.")
    instruments = [m for m in report.market if m.price is not None]
    if instruments:
        lines += ["", "| Indicador | Nivel | 1 mes | vs SMA200 |", "|---|---:|---:|---:|"]
        lines += [
            f"| {m.label} | {_num(m.price)} | {_signed(m.chg_1m_pct)} | {_signed(m.vs_sma200_pct)} |"
            for m in instruments
        ]
    return lines


def _action(row: Mapping[str, Any], order: Order | None, notes: Notes) -> str:
    if order is not None:
        return f"**{order.action}** (REGLA {order.rule.split()[0]})"
    validator = notes.recommendation(str(row.get("ticker")))
    if validator:
        return validator
    return "MANTENER (sin regla que obligue a vender)"


def _tp(row: Mapping[str, Any]) -> str:
    """Columna TP: cuanta ganancia asegura el SL hoy, o desde que precio empieza a subir."""
    base = row.get("protect_base")
    stop = row.get("hard_stop")
    if isinstance(base, (int, float)) and isinstance(stop, (int, float)) and base > 0 and stop >= base:
        locked = (stop / base - 1.0) * 100.0
        return f"protegida: el SL asegura {locked:+.1f} % sobre tu entrada; sube si el precio sigue subiendo"
    parts = []
    if isinstance(row.get("breakeven_from"), (int, float)):
        parts.append(f"desde {_num(row.get('breakeven_from'))} el SL sube a tu entrada")
    if isinstance(row.get("lock_from"), (int, float)):
        parts.append(f"desde {_num(row.get('lock_from'))} asegura parte de la ganancia")
    parts.append(f"desde {_num(row.get('trailing_from'))} el Chandelier empieza a subir el SL")
    return "; ".join(parts)


def _overdue_text(row: Mapping[str, Any], verdicts: Collection[str]) -> str:
    """Estado del plazo de la alarma: vacio si no vencio; reconoce el veredicto escrito en el analisis."""
    if not row.get("alarm_overdue"):
        return ""
    if str(row.get("ticker")) in verdicts:
        return "vencida; veredicto escrito en el analisis"
    return "VENCIDA: falta el veredicto de tesis"


def _overdue_note(row: Mapping[str, Any], verdicts: Collection[str]) -> str:
    text = _overdue_text(row, verdicts)
    return f" ({text})" if text else ""


def _engine_facts(row: Mapping[str, Any], earnings: str, verdicts: Collection[str] = ()) -> str:
    flags = [str(flag) for flag in row.get("flags") or []]
    status = ", ".join(flags) if flags else STATUS_OK
    alarm = ""
    if row.get("alarm_sessions") is not None:
        alarm = f"; alarma -20 % hace {row.get('alarm_sessions')} ses." + _overdue_note(row, verdicts)
    avg = f"; promedio a la baja {row.get('avg_down_lot')}" if row.get("avg_down_lot") else ""
    return (
        f"_Motor: estado {status}; peso {_pct(row.get('weight_equity_pct'))}, vs entrada "
        f"{_signed(row.get('ret_entry_pct'))}; SL {_num(row.get('hard_stop'))} ({row.get('stop_source')}, "
        f"a {_signed(row.get('stop_dist_pct'))}); riesgo {_pct(row.get('risk_pct'))}; resultados {earnings}"
        f"{alarm}{avg}._"
    )


def purchase_deviations(
    purchases: Sequence[tuple[str, dt.date, float]],
    *,
    since: dt.date,
    blocks: Sequence[str],
    exempt: Collection[str] = (),
    equity_clp: float | None = None,
    pocket_pct: float | None = None,
    holdings: Sequence[tuple[str, dt.date, dt.date | None]] | None = None,
) -> list[str]:
    """Compras desde ``since`` (inicio de v11) que la estrategia no habria permitido o que hay que justificar.

    ``purchases`` = (ticker, fecha de apertura, valor de compra en CLP) de lotes abiertos y cerrados, tambien
    los abiertos y cerrados el mismo dia. Cada compra se compara con los bloqueos vigentes: es una verificacion
    contra el estado actual, no una reconstruccion historica; el usuario confirma si el bloqueo ya regia ese dia.
    Los tickers ``exempt`` (nucleo y defensivo) nunca son desvio. Con ``pocket_pct`` y el patrimonio, las compras
    fuera de las reglas caben en el **bolsillo libre** (acumulado, en orden de fecha) y se listan sin marcar desvio.

    ``holdings`` = (ticker, apertura, cierre o ``None``): con el, una compra solo es promedio (R9) si habia una posicion
    anterior todavia abierta ese dia; una ya cerrada no cuenta. Sin el, cuenta cualquier compra anterior.
    """
    grouped: dict[tuple[str, dt.date], float] = {}
    for ticker, opened, value in purchases:
        if opened >= since and ticker not in set(exempt):
            grouped[(ticker, opened)] = grouped.get((ticker, opened), 0.0) + value
    pocket = (equity_clp or 0.0) * (pocket_pct or 0.0) / 100.0
    used = 0.0
    lines: list[str] = []
    for (ticker, opened), value in sorted(grouped.items(), key=lambda item: (item[0][1], item[0][0])):
        previous = holdings if holdings is not None else [(t, o, None) for t, o, _ in purchases]
        earlier = any(t == ticker and o < opened and (c is None or c >= opened) for t, o, c in previous)
        suffix = " (promedio de una posicion que ya tenias: R9)" if earlier else ""
        if blocks and used + value <= pocket + 1e-6:
            used += value
            lines.append(
                f"{ticker}: compra del {opened.isoformat()} por {value:,.0f} CLP{suffix}. Con las compras bloqueadas, cabe en tu "
                f"bolsillo libre ({used:,.0f} de {pocket:,.0f} CLP): no es desvio si tenia stop definido y esperaste 24 horas."
            )
        elif blocks:
            lines.append(
                f"{ticker}: compra del {opened.isoformat()} por {value:,.0f} CLP{suffix}. DESVIO probable: hoy las compras "
                f"estan bloqueadas ({'; '.join(blocks)}) y supera el bolsillo libre ({pocket:,.0f} CLP). Una compra fuera de las "
                "reglas se registra como desvio."
            )
        else:
            lines.append(
                f"{ticker}: compra del {opened.isoformat()} por {value:,.0f} CLP{suffix}. Sin bloqueos hoy: "
                "confirma que viene de `screen` y que respeta R1 (1 % de riesgo) y los topes."
            )
    return lines


def _ladder_pct(level: float, price: object) -> str:
    if isinstance(price, (int, float)) and price > 0:
        return f"{(level / float(price) - 1.0) * 100.0:+.1f} %"
    return "-"


def _ladder_pct_value(value: object) -> str:
    if isinstance(value, (int, float)) and value == value:
        return f"{float(value):+.1f} %"
    return "-"


def _short_action(ticker: str, order: Order | None, notes: Notes) -> str:
    """Accion en pocas palabras: ``MANTENER``, ``MANTENER, sin sumar``, ``SALIR``... (sin conviccion ni etiqueta)."""
    if order is not None:
        return str(order.action)
    text = notes.recommendation(ticker) or "MANTENER"
    return text.split("(")[0].split(".")[0].strip() or "MANTENER"


def _consolidated_table(
    v11_rows: Sequence[Mapping[str, Any]],
    report: StatsReport,
    notes: Notes,
    by_order: Mapping[str, Order],
) -> list[str]:
    """Una fila por posicion con lo esencial: precio, entrada, peso, stop, consenso de analistas, estado y escalera."""
    fields = {row.ticker: row.fields for row in report.rows}
    contexts = {row.ticker: row.context for row in report.rows}
    lines = [
        "### Tabla consolidada de posiciones",
        "",
        "Objetivo y analistas: consenso de Yahoo (SECUNDARIA; con sesgo positivo y rezagado). **TP sugerido** = tu entrada + 10 % (siempre sobre tu "
        "entrada; minimo hoy + 5 %): una referencia para revisar cerrar lo que quede, **no una regla** (la "
        "estrategia no tiene take profit fijo y el Chandelier sigue protegiendo). Escalera: ordenes limite opcionales del exceso o de lo que elegiste reducir (tramos 1 / 2 / 3).",
        "",
        "| Ticker | Accion | Precio | Entrada media | vs entrada | Peso | SL (dist.) | Objetivo medio (potencial) | TP sugerido | Analistas | Estado | Escalera de venta (1 / 2 / 3) |",
        "|---|---|---:|---:|---:|---:|---|---|---|---|---|---|",
    ]
    for row in v11_rows:
        ticker = str(row.get("ticker"))
        data, context = fields.get(ticker, {}), contexts.get(ticker, {})
        target, upside = data.get("target_price"), data.get("target_upside_pct")
        target_cell = f"{_num(target)} ({_signed(upside)})" if isinstance(target, (int, float)) else "-"
        count, consensus = data.get("analyst_count"), data.get("recommendation_key")
        analysts = f"{int(count)} - {consensus}" if isinstance(count, (int, float)) and consensus else "-"
        flags = ", ".join(str(flag) for flag in row.get("flags") or []) or "OK"
        ladder = [leg for leg in (row.get("trim_ladder") or []) if isinstance(leg, Mapping)]
        ladder_cell = " / ".join(f"{float(leg['price']):,.2f}" for leg in ladder) if ladder else "-"
        tp = row.get("take_profit")
        price_now = row.get("price")
        entry_now = row.get("entry") or context.get("entry_usd")
        if isinstance(tp, (int, float)) and isinstance(price_now, (int, float)) and price_now > 0:
            vs_entry = (
                f", {_signed((float(tp) / float(entry_now) - 1.0) * 100.0)} vs entrada"
                if isinstance(entry_now, (int, float)) and entry_now > 0
                else ""
            )
            tp_cell = f"{_num(tp)} ({_signed((float(tp) / float(price_now) - 1.0) * 100.0)} hoy{vs_entry})"
        else:
            tp_cell = "-"
        lines.append(
            f"| {ticker} | {_short_action(ticker, by_order.get(ticker), notes)} | {_num(row.get('price'))} | "
            f"{_num(row.get('entry') or context.get('entry_usd'))} | {_signed(row.get('ret_entry_pct'))} | "
            f"{_pct(row.get('weight_equity_pct'))} | {_num(row.get('hard_stop'))} ({_signed(row.get('stop_dist_pct'))}) | "
            f"{target_cell} | {tp_cell} | {analysts} | {flags} | {ladder_cell} |"
        )
    lines.append("")
    return lines


def render_review(
    report: StatsReport,
    orders: Sequence[Order],
    *,
    analyst_notes: str = "",
    stop_kind: str = "",
    journal_lines: Sequence[str] = (),
    deviation_lines: Sequence[str] = (),
    judgment_lines: Sequence[str] = (),
) -> str:
    """Markdown del review v11 (contexto, recomendacion por accion, conclusion; anexo al final)."""
    data = report.compliance
    raw_v11 = data.get("v11") if isinstance(data, Mapping) else None
    v11: Mapping[str, Any] = raw_v11 if isinstance(raw_v11, Mapping) else {}
    raw_summary = v11.get("summary")
    summary: Mapping[str, Any] = raw_summary if isinstance(raw_summary, Mapping) else {}
    v11_rows = [row for row in (v11.get("positions") or []) if isinstance(row, Mapping)]
    today = report.today
    session = SessionCalendar.us().next_session(today if isinstance(today, dt.date) else dt.date.today())
    held = [str(row.get("ticker")) for row in v11_rows]
    notes = parse_notes(analyst_notes, held) if analyst_notes else Notes()
    verdicts = {t for t in held if notes.has_verdict(t)}
    by_order = {order.ticker: order for order in orders}
    context = {row.ticker: row.context for row in report.rows}
    missing = "_Sin analisis del validador: pide `review` a Claude Code para noticias, argumentos y catalizadores._"

    lines = [
        f"# Review de cartera - cuenta {report.account}",
        "",
        f"Datos al {today} - proxima sesion {session.isoformat()} - FX {report.fx or 0:.2f} - "
        f"patrimonio {report.equity_clp:,.0f} CLP - caja {_pct(summary.get('cash_pct'), 1)}",
        "",
    ]
    if notes.preamble:
        lines += [notes.preamble, ""]
    if analyst_notes and (notes.sections or notes.tickers):
        gaps = coverage_gaps(notes, held, overdue_alarms(report))
        if gaps:
            lines += [f"> **Cobertura incompleta del validador:** {'; '.join(gaps)}.", ""]
        else:
            lines += ["_Cobertura del validador: completa (todas las posiciones con fuente primaria)._", ""]
    elif not analyst_notes:
        lines += [
            "Sin analisis del validador en esta corrida; solo reglas del motor. Para el proceso completo "
            "(documentos primarios, noticias y analisis) pide `review` a Claude Code.",
            "",
        ]

    # 1. Contexto de mercado
    lines += ["## 1. Contexto de mercado", ""]
    lines += [notes.sections["market"], ""] if "market" in notes.sections else [missing, ""]
    lines += _market_lines(report)
    lines.append("")

    # 2. Hechos relevantes
    lines += ["## 2. Hechos relevantes de tus posiciones", ""]
    lines += [notes.sections.get("news") or missing, ""]
    lines += intel_view.review_block(report.intel)

    # 3. Recomendacion por accion
    lines += [
        "## 3. Recomendacion por accion",
        "",
        "SL = stop duro vigente (solo sube; cierre bajo el SL => vender 100 % la sesion siguiente, R10). "
        "La estrategia **no tiene take profit fijo**: la columna TP indica desde que precio el SL empieza a "
        "subir (Chandelier de 5 x ATR desde +1R sobre tu entrada); las ganadoras salen cuando el stop las toca.",
        "",
        "| Ticker | Accion | Precio | SL | Dist. SL | TP (proteccion) | Peso | vs entrada | Resultados |",
        "|---|---|---:|---:|---:|---|---:|---:|---|",
    ]
    for row in v11_rows:
        ticker = str(row.get("ticker"))
        earnings = str(context.get(ticker, {}).get("earnings") or "sin dato")
        lines.append(
            f"| {ticker} | {_action(row, by_order.get(ticker), notes)} | {_num(row.get('price'))} | "
            f"{_num(row.get('hard_stop'))} | {_signed(row.get('stop_dist_pct'))} | {_tp(row)} | "
            f"{_pct(row.get('weight_equity_pct'))} | {_signed(row.get('ret_entry_pct'))} | {earnings} |"
        )
    lines.append("")
    lines += _consolidated_table(v11_rows, report, notes, by_order)
    for row in v11_rows:
        ticker = str(row.get("ticker"))
        order = by_order.get(ticker)
        head = order.action if order else (notes.recommendation(ticker) or "MANTENER")
        earnings = str(context.get(ticker, {}).get("earnings") or "sin dato")
        lines += [f"### {ticker} - {head}", ""]
        if order:
            lines += [f"- **REGLA {order.rule}:** {order.detail}. Reduce riesgo; no predice el precio.", ""]
        body = notes.tickers.get(ticker)
        lines += [body, ""] if body else ["_Sin argumento ni catalizadores del validador para este ticker._", ""]
        lines += [_engine_facts(row, earnings, verdicts), ""]
        auto = intel_view.ticker_facts(report.intel, ticker)
        if auto:
            lines += [auto, ""]

    # 4. Conclusion y proximos pasos
    lines += ["## 4. Conclusion y proximos pasos", ""]
    if "conclusion" in notes.sections:
        lines += [notes.sections["conclusion"], ""]
    lines += [f"**Por regla (motor), sesion {session.isoformat()}:**", ""]
    if orders:
        total_value = sum(order.value_clp or 0.0 for order in orders)
        equity = report.equity_clp or 0.0
        share = total_value / equity * 100.0 if equity else 0.0
        lines += [
            f"Ordenes por regla: {len(orders)} ({total_value:,.0f} CLP = {share:.2f} % del patrimonio).",
            "",
            "| Activo | Accion | Acciones | Tipo | SL | Regla | Detalle |",
            "|---|---|---:|---|---:|---|---|",
        ]
        for order in orders:
            shares = f"{order.shares:,.4f}" if order.shares is not None else "-"
            stop = f"{order.stop:,.2f}" if order.stop is not None else "-"
            lines.append(
                f"| {order.ticker} | {order.action} | {shares} | mercado | {stop} | "
                f"REGLA: {order.rule} | {order.detail} |"
            )
        lines += ["", "Las acciones son fraccionarias (XTB). Una venta por regla reduce riesgo; no predice el precio."]
    else:
        lines.append("Sin ordenes por regla.")
    lines.append("")
    steps = [
        f"Riesgo abierto {_pct(summary.get('open_risk_pct'))} (tope {_pct(summary.get('max_open_risk_pct'), 0)}); "
        f"posiciones {summary.get('positions')} (maximo {summary.get('max_positions')}); factor "
        f"{summary.get('factor_name') or 'IA'} {_pct(summary.get('factor_pct'))} (tope "
        f"{_pct(summary.get('factor_cap_pct'), 0)}), riesgo agregado {_pct(summary.get('factor_risk_pct'))} "
        f"(tope {_pct(summary.get('max_factor_risk_pct'), 0)}).",
    ]
    if summary.get("stress_loss_pct") is not None:
        steps.append(
            f"Perdida en estres {_pct(summary.get('stress_loss_pct'))} del patrimonio "
            f"(tope {_pct(summary.get('max_stress_loss_pct'), 0)}); golpes por bloque en config/v11.yaml."
        )
    alloc = summary.get("allocation")
    if isinstance(alloc, Mapping) and (
        alloc.get("core_target_pct") is not None or alloc.get("defensive_target_pct") is not None
    ):
        steps.append(
            f"Asignacion: nucleo {_pct(alloc.get('core_pct'))} (objetivo {_pct(alloc.get('core_target_pct'), 0)}), "
            f"satelite {_pct(alloc.get('satellite_pct'))}"
            + (f" (tope {_pct(alloc.get('satellite_max_pct'), 0)})" if alloc.get("satellite_max_pct") is not None else "")
            + f", defensivo {_pct(alloc.get('defensive_pct'))} "
            f"(objetivo {_pct(alloc.get('defensive_target_pct'), 0)}), caja {_pct(alloc.get('cash_pct'))}."
        )
    conv_plan = summary.get("convergence")
    conv = convergence_line(conv_plan if isinstance(conv_plan, Mapping) else None)
    if conv:
        steps.append(conv)
    blocks = [str(x) for x in summary.get("buy_blocks") or []]
    steps.append(f"Compras: {'bloqueadas: ' + '; '.join(blocks) if blocks else 'sin bloqueos'}.")
    if summary.get("regime_off") and summary.get("regime_mode") == "scale":
        scale = float(summary.get("entry_risk_scale") or 1.0)
        steps.append(
            f"Regimen en contra (SPY bajo su SMA200): una compra nueva entra con {scale * 100:.0f} % del riesgo normal."
        )
    volumes = {row.ticker: row.context.get("volume") for row in report.rows}
    trims = [t for t in (summary.get("opportunistic_trims") or []) if isinstance(t, Mapping)]
    reduction = summary.get("satellite_reduction")
    if isinstance(reduction, Mapping):
        steps.append(reduction_line(reduction, volumes))
    elif trims:
        parts = []
        for trim in trims:
            raw = volumes.get(str(trim.get("ticker")))
            fraction = float(trim.get("fraction") or 0.0)
            shares = f"~{float(raw) * fraction:.2f} acciones, " if isinstance(raw, (int, float)) else ""
            ret = trim.get("ret_entry_pct")
            vs = f", {float(ret):+.1f} % vs tu entrada" if isinstance(ret, (int, float)) else ""
            parts.append(
                f"{trim.get('ticker')} ({shares}{float(trim.get('value_clp') or 0.0):,.0f} CLP, {trim.get('reason')}{vs})"
            )
        steps.append(
            "Recorte oportunista de esta semana (sugerencia, sin plazo; cierran sobre su SMA20): "
            + "; ".join(parts)
            + ". "
            "Presupuesto: un cuarto del recorte mensual; si no lo haces esta semana, no se acumula."
        )
    elif summary.get("overweight") or (
        summary.get("stress_loss_pct") is not None
        and summary.get("max_stress_loss_pct") is not None
        and float(summary["stress_loss_pct"]) > float(summary["max_stress_loss_pct"])
    ):
        waiting = ", ".join(str(x) for x in summary.get("overweight") or [])
        steps.append(
            "Recorte oportunista: ninguna posicion candidata cierra sobre su SMA20 (no se vende en una caida)"
            + (f"; sobre su peso maximo: {waiting}" if waiting else "")
            + ". Se sugiere en cuanto haya un rebote."
        )
    ladder_rows: list[str] = []
    for item in v11_rows:
        ladder = [t for t in (item.get("trim_ladder") or []) if isinstance(t, Mapping)]
        raw = volumes.get(str(item.get("ticker")))
        for number, leg in enumerate(ladder, start=1):
            shares = f"{float(raw) * float(leg['fraction']):.2f}" if isinstance(raw, (int, float)) else "-"
            ladder_rows.append(
                f"| {item.get('ticker')} | {number} | {shares} | {float(leg['price']):,.2f} | "
                f"{_ladder_pct(float(leg['price']), item.get('price'))} | {_ladder_pct_value(leg.get('vs_entry_pct'))} | "
                f"{float(item.get('trim_after_pct') or 0.0):.1f} % | {item.get('trim_reason') or '-'} |"
            )
    plan = summary.get("contribution")
    contribution = contribution_line(plan) if isinstance(plan, Mapping) else ""
    if contribution:
        steps.append(contribution)
    soon = [f"{row.ticker} ({row.context.get('earnings')})" for row in report.rows if _within(row, 5)]
    if soon:
        steps.append(f"Resultados en <= 5 sesiones (no sumar antes del reporte): {', '.join(soon)}.")
    alarms = [str(row.get("ticker")) for row in v11_rows if STATUS_ALARM in (row.get("flags") or [])]
    if alarms:
        steps.append(f"Veredicto de tesis escrito para la alarma de -20 %: {', '.join(alarms)}.")
    stagnant = [str(row.get("ticker")) for row in v11_rows if "ESTANCADA" in (row.get("flags") or [])]
    if stagnant:
        steps.append(
            f"Estancadas (veredicto de tesis escrito; no se vende por el tiempo): {', '.join(stagnant)}. "
            "El backtest de salidas muestra que un stop de tiempo recorta la cola pero cuesta retorno."
        )
    if summary.get("splits"):
        steps.append(f"Split detectado: {', '.join(summary['splits'])}; revisa cantidades y precio de entrada.")
    lines += [f"- {step}" for step in steps]
    lines.append("")
    if ladder_rows:
        lines += [
            "**Escalera opcional de ordenes limite de venta** (cubre un rebote violento; vende solo el exceso de peso o el % que elegiste "
            "reducir, nunca la posicion entera; recalculala en cada review y cancela las ordenes anteriores):",
            "",
            "| Posicion | Tramo | Acciones | Precio limite | Sobre hoy | Vs tu entrada | Peso tras vender todo | Motivo |",
            "|---|---:|---:|---:|---:|---:|---:|---|",
            *ladder_rows,
            "",
        ]
    if deviation_lines:
        lines += ["**Desvios de la estrategia (compras desde el inicio de v11):**", ""]
        lines += [f"- {entry}" for entry in deviation_lines]
        lines.append("")
    if "unverified" in notes.sections:
        lines += ["**No verificado:**", "", notes.sections["unverified"], ""]

    # 5. Anexo
    lines += ["---", "", "## Anexo A. Panel v11", ""]
    lines += [line for line in v11_panel_lines(v11) if not line.startswith("## Panel v11")]
    performance = performance_lines(report)
    if performance:
        lines += ["### Rentabilidad real vs SPY", "", *performance]
    lines += ["## Anexo B. Alertas", ""]
    alerts = _alerts(report, summary, v11_rows, verdicts)
    lines += [f"- {alert}" for alert in alerts] if alerts else ["Sin alertas."]
    lines.append("")
    if journal_lines:
        lines += ["## Anexo C. Diario: resultado aproximado de recomendaciones previas (vs SPY)", ""]
        lines += [f"- {entry}" for entry in journal_lines]
        lines.append("")
    if judgment_lines:
        lines += ["## Anexo D. Diario de juicio: aciertos de las recomendaciones del validador vs SPY", ""]
        lines += list(judgment_lines)
        lines.append("")
    for title, body in notes.extra:
        lines += [f"## Anexo. {title}", "", body, ""]

    kind = "orden real en XTB" if stop_kind == "orden" else "alerta de precio (sin orden en XTB)"
    lines += [
        "---",
        f"Stops: se tratan como {kind}. La seleccion de la estrategia v11 esta **sin validar**; el tamano, el regimen y las salidas tienen un backtest con sesgo de supervivencia (`swing validar`).",
        "*No es asesoria financiera personalizada; es un informe de apoyo a tu decision.*",
        "",
    ]
    return "\n".join(lines)


def _within(row: PositionStats, window: int) -> bool:
    sessions = row.context.get("earnings_sessions")
    return isinstance(sessions, (int, float)) and not isinstance(sessions, bool) and sessions <= window


def _alerts(
    report: StatsReport,
    summary: Mapping[str, Any],
    v11_rows: Sequence[Mapping[str, Any]],
    verdicts: Collection[str] = (),
) -> list[str]:
    alerts: list[str] = []
    alarm_rows = [row for row in v11_rows if row.get("alarm_sessions") is not None]
    if alarm_rows:
        detail = ", ".join(
            f"{row.get('ticker')} ({row.get('alarm_sessions')} ses."
            + (f", {text}" if (text := _overdue_text(row, verdicts)) else "")
            + ")"
            for row in alarm_rows
        )
        alerts.append(
            "Alarma de -20 % (veredicto de tesis escrito en <= 5 sesiones; no obliga a vender, "
            f"sale solo si la tesis falla): {detail}."
        )
    elif summary.get("alarms"):
        alerts.append(f"Alarma de -20 % (re-evaluar la tesis en 5 sesiones): {', '.join(summary['alarms'])}.")
    earnings = [
        f"{row.ticker} ({float(row.context['earnings_sessions']):.0f})"  # type: ignore[arg-type]
        for row in report.rows
        if _within(row, 15)
    ]
    if earnings:
        alerts.append(f"Resultados en <= 15 sesiones (sesiones restantes): {', '.join(earnings)}.")
    for key, label in (("avg_down", "Promedio a la baja (R9)"), ("reentry_wait", "Re-entrada en espera (R11)")):
        if summary.get(key):
            alerts.append(f"{label}: {', '.join(str(x) for x in summary[key])}.")
    if summary.get("splits"):
        alerts.append(f"Split detectado: {', '.join(summary['splits'])}.")
    status = report.data_status if isinstance(report.data_status, Mapping) else {}
    suspicious = status.get("suspicious")
    if isinstance(suspicious, (list, tuple)) and suspicious:
        alerts.append(f"Indicadores sospechosos: {', '.join(str(x) for x in suspicious)}.")
    incomplete = status.get("incomplete")
    if isinstance(incomplete, list) and incomplete:
        detail = "; ".join(
            f"{item.get('ticker')}: {', '.join(str(m) for m in item.get('missing', []))}"
            for item in incomplete
            if isinstance(item, Mapping)
        )
        alerts.append(f"Datos incompletos: {detail}.")
    return alerts
