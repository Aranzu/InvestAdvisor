"""Presentacion de las fuentes automaticas (SEC, titulares y tesis) en ``stats``, el resumen y ``review``.

El paquete ``intel`` es un diccionario JSON-able que arma ``services.intel.collect``:

``{"date", "since", "sec_ok", "news_ok", "notes": [...], "tickers": {T: {"cik", "alerts", "going_concern",
"periodic", "earnings_doc", "news", "thesis"}}}``
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from swing.core.thesis import STATUS_ORDER


def _tickers(intel: Mapping[str, Any]) -> Mapping[str, Mapping[str, Any]]:
    raw = intel.get("tickers") if isinstance(intel, Mapping) else None
    return raw if isinstance(raw, Mapping) else {}


def _alerts(info: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [a for a in info.get("alerts") or [] if isinstance(a, Mapping)]


def _news(info: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [h for h in info.get("news") or [] if isinstance(h, Mapping)]


def _thesis(info: Mapping[str, Any]) -> Mapping[str, Any]:
    raw = info.get("thesis")
    return raw if isinstance(raw, Mapping) else {}


def _cell(text: object) -> str:
    return str(text).replace("|", "/").replace("\n", " ").strip()


def _items(alert: Mapping[str, Any]) -> str:
    items = [str(x) for x in alert.get("items") or []]
    return f" ({', '.join(items)})" if items else ""


def critical_lines(intel: Mapping[str, Any]) -> list[str]:
    """Una linea por hecho que exige atencion hoy (para la terminal): SEC critica, tesis ROTA o REVISAR."""
    out: list[str] = []
    for ticker, info in sorted(_tickers(intel).items()):
        for alert in _alerts(info):
            if alert.get("severity") == "critica":
                out.append(f"{ticker}: SEC {alert.get('form')} del {alert.get('filed')} - {alert.get('meaning')}")
        if info.get("going_concern"):
            out.append(f"{ticker}: advertencia de continuidad en su ultimo informe periodico")
        status = _thesis(info).get("status")
        if status == "ROTA":
            out.append(f"{ticker}: tesis ROTA ({'; '.join(str(r) for r in _thesis(info).get('reasons') or [])})")
    return out


def sec_table(intel: Mapping[str, Any]) -> list[str]:
    rows: list[str] = []
    for ticker, info in sorted(_tickers(intel).items()):
        for alert in _alerts(info):
            rows.append(
                f"| {ticker} | {alert.get('filed')} | [{alert.get('form')}{_items(alert)}]({alert.get('url')}) | "
                f"{alert.get('severity')} | {_cell(alert.get('meaning'))} |"
            )
    if not rows:
        return ["Sin documentos relevantes en la ventana."]
    return ["| Ticker | Presentado | Documento | Gravedad | Que significa |", "|---|---|---|---|---|", *rows]


def thesis_table(intel: Mapping[str, Any]) -> list[str]:
    entries = sorted(
        _tickers(intel).items(), key=lambda kv: (STATUS_ORDER.get(str(_thesis(kv[1]).get("status")), 9), kv[0])
    )
    rows: list[str] = []
    for ticker, info in entries:
        thesis = _thesis(info)
        if not thesis:
            continue
        reasons = "; ".join(str(r) for r in thesis.get("reasons") or []) or "-"
        motive = "falta escribirlo" if thesis.get("missing_motive") else _cell(thesis.get("motivo"))[:120]
        rows.append(f"| {ticker} | **{thesis.get('status')}** | {_cell(reasons)} | {motive} |")
    if not rows:
        return []
    return ["| Ticker | Estado | Por que (medible) | Motivo de la compra (state/tesis.yaml) |", "|---|---|---|---|", *rows]


def news_lines(intel: Mapping[str, Any], *, per_ticker: int = 3) -> list[str]:
    out: list[str] = []
    for ticker, info in sorted(_tickers(intel).items()):
        heads = _news(info)[:per_ticker]
        if not heads:
            continue
        parts = [
            f"{'**!** ' if h.get('material') else ''}[{_cell(h.get('title'))}]({h.get('url')}) "
            f"({h.get('source') or '-'}, {str(h.get('published') or '')[:10]})"
            for h in heads
        ]
        out.append(f"- **{ticker}:** " + " · ".join(parts))
    return out


def _status_line(intel: Mapping[str, Any]) -> str:
    parts = [f"ventana SEC desde {intel.get('since')}"]
    if not intel.get("sec_ok"):
        parts.append("SEC sin respuesta (se uso la cache si habia)")
    if not intel.get("news_ok"):
        parts.append("titulares sin respuesta")
    notes = [str(n) for n in intel.get("notes") or []]
    return "_" + "; ".join(parts + notes) + "._"


def render_section(intel: Mapping[str, Any], *, news: bool = True) -> list[str]:
    """Secciones Markdown para el ``stats`` completo y el resumen."""
    if not _tickers(intel):
        return []
    lines = ["## Fuentes automaticas: SEC, tesis y titulares", "", _status_line(intel), ""]
    lines += ["### Documentos de la SEC (PRIMARIA)", ""]
    lines += sec_table(intel)
    lines.append("")
    table = thesis_table(intel)
    if table:
        lines += [
            "### Estado de la tesis",
            "",
            "ROTA = evidencia dura (perdida operativa sostenida, advertencia de continuidad); REVISAR = documento critico de la "
            "SEC por leer; EN RIESGO = deterioro medible. Ningun estado vende solo: piden un veredicto escrito.",
            "",
            *table,
            "",
        ]
    if news:
        heads = news_lines(intel)
        if heads:
            lines += [
                "### Titulares de la semana (SECUNDARIA, Google News)",
                "",
                "**!** = titular con un hecho a confirmar en fuente primaria (guia, demanda, salida de ejecutivos, emision...).",
                "",
                *heads,
                "",
            ]
    return lines


def earnings_doc_cell(intel: Mapping[str, Any], ticker: str) -> str:
    """Enlace al comunicado de resultados en EDGAR (8-K 2.02, anexo 99.1) o al ultimo 10-Q/10-K."""
    info = _tickers(intel).get(ticker)
    if not isinstance(info, Mapping):
        return "-"
    parts: list[str] = []
    doc = info.get("earnings_doc")
    if isinstance(doc, Mapping) and doc.get("url"):
        parts.append(f"[{doc.get('form')} {doc.get('filed')}]({doc.get('url')})")
    periodic = info.get("periodic")
    if isinstance(periodic, Mapping) and periodic.get("url"):
        parts.append(f"[{periodic.get('form')} {periodic.get('filed')}]({periodic.get('url')})")
    return " / ".join(parts) if parts else "-"


def ticker_facts(intel: Mapping[str, Any], ticker: str) -> str:
    """Una linea para el bloque del ticker en ``review``: tesis, SEC y titulares."""
    info = _tickers(intel).get(ticker)
    if not isinstance(info, Mapping):
        return ""
    parts: list[str] = []
    thesis = _thesis(info)
    if thesis:
        reasons = "; ".join(str(r) for r in thesis.get("reasons") or [])
        parts.append(f"tesis {thesis.get('status')}" + (f" ({reasons})" if reasons else ""))
        if thesis.get("missing_motive"):
            parts.append("motivo de compra sin escribir en state/tesis.yaml")
    alerts = _alerts(info)
    if alerts:
        parts.append(
            "SEC: " + ", ".join(f"[{a.get('form')}{_items(a)} {a.get('filed')}]({a.get('url')})" for a in alerts[:3])
        )
    doc = earnings_doc_cell(intel, ticker)
    if doc != "-":
        parts.append(f"documentos: {doc}")
    material = [h for h in _news(info) if h.get("material")]
    if material:
        parts.append(f"{len(material)} titular(es) a confirmar")
    return f"_Fuentes automaticas: {'; '.join(parts)}._" if parts else ""


def review_block(intel: Mapping[str, Any]) -> list[str]:
    """Bloque automatico de la seccion 2 del review: lo que el motor encontro sin intervencion."""
    tickers = _tickers(intel)
    if not tickers:
        return []
    lines = ["### Detectado automaticamente (motor)", ""]
    serious = [
        (ticker, alert)
        for ticker, info in sorted(tickers.items())
        for alert in _alerts(info)
        if alert.get("severity") in {"critica", "alta"}
    ]
    if serious:
        lines += [
            f"- **{ticker} ({alert.get('filed')}):** [{alert.get('form')}{_items(alert)}]({alert.get('url')}) - "
            f"{alert.get('meaning')} (SEC, {alert.get('severity')}; PRIMARIA)."
            for ticker, alert in serious
        ]
    else:
        lines.append(f"- Sin documentos criticos o altos de la SEC desde {intel.get('since')}.")
    flagged = [
        (ticker, _thesis(info))
        for ticker, info in sorted(tickers.items())
        if _thesis(info).get("status") in {"ROTA", "REVISAR", "EN RIESGO"}
    ]
    for ticker, thesis in flagged:
        reasons = "; ".join(str(r) for r in thesis.get("reasons") or [])
        lines.append(f"- **{ticker}: tesis {thesis.get('status')}** - {reasons}.")
    material = [
        (ticker, head) for ticker, info in sorted(tickers.items()) for head in _news(info) if head.get("material")
    ]
    if material:
        lines.append(
            "- Titulares a confirmar (SECUNDARIA): "
            + "; ".join(f"{t}: [{_cell(h.get('title'))}]({h.get('url')}) ({h.get('source')})" for t, h in material[:10])
            + "."
        )
    lines.append("")
    return lines


def missing_motives(intel: Mapping[str, Any]) -> list[str]:
    return sorted(t for t, info in _tickers(intel).items() if _thesis(info).get("missing_motive"))


def screen_blockers(info: Mapping[str, Any]) -> list[str]:
    """Motivos para sacar un candidato del screen: alertas que bloquean y advertencia de continuidad."""
    out = [f"{a.get('form')} {a.get('filed')} ({a.get('meaning')})" for a in _alerts(info) if a.get("blocking")]
    if info.get("going_concern"):
        out.append("advertencia de continuidad")
    return out


def summarize(values: Sequence[str]) -> str:
    return ", ".join(values) if values else "-"
