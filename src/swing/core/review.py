"""Informe de ``review`` de la estrategia v11: ordenes por regla, panel y alertas.

Todo sale del ``StatsReport`` (panel v11 incluido): no hay otra fuente de reglas. Las unicas ordenes que
genera el motor son las de la capa rigida de v11:

- **R10** stop duro tocado (cierre bajo el stop): vender 100 % la sesion siguiente.
- **R4b** peso sobre el maximo de mantencion: recortar hasta el peso de recorte.

Todo lo demas (alarma de -20 %, riesgo, factor IA, promedio a la baja, re-entrada) es aviso o bloqueo de
compras. El analisis de Claude Code (validador final) se incluye tal cual en el veredicto.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from swing.core.calendar import SessionCalendar
from swing.core.stats import PositionStats, StatsReport, v11_panel_lines
from swing.core.v11 import STATUS_OVERWEIGHT, STATUS_STOP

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
        elif STATUS_OVERWEIGHT in flags and weight > 0.0 and item.get("trim_to_pct"):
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


def _pct(value: object, digits: int = 2) -> str:
    return f"{value:.{digits}f} %" if isinstance(value, (int, float)) and not isinstance(value, bool) else "-"


def _sessions_lists(stats_rows: Sequence[PositionStats]) -> dict[int, list[str]]:
    """Earnings por ventana (<= 5, 10 y 15 sesiones)."""
    out: dict[int, list[str]] = {5: [], 10: [], 15: []}
    for row in stats_rows:
        sessions = row.context.get("earnings_sessions")
        if not isinstance(sessions, (int, float)):
            continue
        for window in out:
            if sessions <= window:
                out[window].append(f"{row.ticker} ({sessions:.0f})")
    return out


def render_review(
    report: StatsReport,
    orders: Sequence[Order],
    *,
    analyst_notes: str = "",
    stop_kind: str = "",
    journal_lines: Sequence[str] = (),
) -> str:
    """Markdown del review v11 (conclusion primero)."""
    data = report.compliance
    raw_v11 = data.get("v11") if isinstance(data, Mapping) else None
    v11: Mapping[str, Any] = raw_v11 if isinstance(raw_v11, Mapping) else {}
    raw_summary = v11.get("summary")
    summary: Mapping[str, Any] = raw_summary if isinstance(raw_summary, Mapping) else {}
    v11_rows = [row for row in (v11.get("positions") or []) if isinstance(row, Mapping)]
    today = report.today
    session = SessionCalendar.us().next_session(today if isinstance(today, dt.date) else dt.date.today())

    lines = [
        f"# Review de cartera v11 - cuenta {report.account}",
        "",
        f"Datos al {today} - FX {report.fx:.2f} - equity {report.equity_clp:,.0f} CLP - caja "
        f"{_pct(summary.get('cash_pct'), 1)} (objetivo blando {_pct(summary.get('cash_target_pct'), 0)})",
        "",
        f"## 1. Veredicto: que hacer el proximo lunes ({session.isoformat()})",
        "",
    ]
    if analyst_notes:
        lines += ["### Analisis del validador (Claude Code)", "", analyst_notes.strip(), ""]
    else:
        lines += [
            "Sin analisis del validador en esta corrida; solo reglas del motor. Para el proceso completo "
            "(documentos primarios, noticias y analisis) pide `review` a Claude Code.",
            "",
        ]

    total_value = sum(order.value_clp or 0.0 for order in orders)
    equity = report.equity_clp or 0.0
    held = [str(row.get("ticker")) for row in v11_rows]
    sold = {order.ticker for order in orders}
    lines.append(
        f"- **Riesgo abierto / posiciones:** {_pct(summary.get('open_risk_pct'))} "
        f"(tope {_pct(summary.get('max_open_risk_pct'), 0)}) / {summary.get('positions')} "
        f"(maximo {summary.get('max_positions')})."
    )
    lines.append(
        f"- **Factor {summary.get('factor_name') or 'IA'}:** {_pct(summary.get('factor_pct'))} "
        f"(tope vigente {_pct(summary.get('factor_cap_pct'), 0)})."
    )
    blocks = [str(x) for x in summary.get("buy_blocks") or []]
    lines.append(f"- **Compras nuevas:** {'bloqueadas: ' + '; '.join(blocks) if blocks else 'sin bloqueos'}.")
    if orders:
        share = total_value / equity * 100.0 if equity else 0.0
        lines.append(f"- **Ordenes por regla:** {len(orders)} ({total_value:,.0f} CLP = {share:.2f} % del patrimonio).")
    else:
        lines.append("- **Ordenes por regla:** ninguna.")
    keep = [ticker for ticker in held if ticker not in sold]
    lines.append(f"- **Mantener:** {', '.join(keep) if keep else '-'}.")
    lines.append("")

    lines += [f"## 2. Ordenes de la proxima sesion ({session.isoformat()})", ""]
    if orders:
        lines += [
            "| Activo | Accion | Acciones | Tipo | Stop duro | Regla | Detalle |",
            "|---|---|---:|---|---:|---|---|",
        ]
        for order in orders:
            shares = f"{order.shares:,.4f}" if order.shares is not None else "-"
            stop = f"{order.stop:,.2f}" if order.stop is not None else "-"
            lines.append(
                f"| {order.ticker} | {order.action} | {shares} | mercado | {stop} | "
                f"REGLA: {order.rule} | {order.detail} |"
            )
        lines += [
            "",
            "Las acciones son fraccionarias (XTB). Una venta por regla reduce riesgo; no predice el precio.",
        ]
    else:
        lines.append("Sin ordenes por regla.")
    lines.append("")

    lines += ["## 3. Panel v11", ""]
    lines += v11_panel_lines(v11)

    lines += ["## 4. Alertas", ""]
    alerts: list[str] = []
    if summary.get("alarms"):
        alerts.append(f"Alarma de -20 % (re-evaluar la tesis en 5 sesiones): {', '.join(summary['alarms'])}.")
    windows = _sessions_lists(report.rows)
    for window, names in windows.items():
        if names:
            alerts.append(f"Earnings en <= {window} sesiones: {', '.join(names)}.")
    for key, label in (("avg_down", "Promedio a la baja (R9)"), ("reentry_wait", "Re-entrada en espera (R11)")):
        if summary.get(key):
            alerts.append(f"{label}: {', '.join(str(x) for x in summary[key])}.")
    if summary.get("splits"):
        alerts.append(f"Split detectado: {', '.join(summary['splits'])}.")
    regime = report.regime
    if regime is not None and regime.spy_vs_sma200_pct is not None:
        side = "sobre" if regime.spy_vs_sma200_pct >= 0 else "BAJO"
        alerts.append(f"SPY {side} su SMA200 ({regime.spy_vs_sma200_pct:+.1f} %).")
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
    lines += [f"- {alert}" for alert in alerts] if alerts else ["Sin alertas."]
    lines.append("")

    if journal_lines:
        lines += ["## 5. Diario: resultado aproximado de recomendaciones previas", ""]
        lines += [f"- {entry}" for entry in journal_lines]
        lines.append("")

    kind = "orden real en XTB" if stop_kind == "orden" else "alerta de precio (sin orden en XTB)"
    lines += [
        "---",
        f"Stops: se tratan como {kind}. La estrategia v11 esta **sin validar** (sin backtest).",
        "*No es asesoria financiera personalizada; es un informe de apoyo a tu decision.*",
        "",
    ]
    return "\n".join(lines)
