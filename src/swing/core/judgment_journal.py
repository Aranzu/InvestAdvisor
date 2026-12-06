"""Diario de juicio: las recomendaciones del validador (Claude Code) y lo que paso despues, contra el SPY.

``review`` guarda en ``state/diario_juicio.jsonl`` la recomendacion de cada posicion (accion, REGLA/JUICIO y
conviccion) con el cierre del dia. Con el tiempo, ``summary`` mide si acerto: MANTENER acierta si la accion le
gana al SPY en el horizonte; RECORTAR, VENDER o SALIR aciertan si le pierde. Solo cuenta decisiones
independientes (la misma recomendacion repetida cada dia se cuenta una vez por horizonte), para que el
porcentaje no se infle con fotos casi iguales.
"""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from swing.core.calendar import SessionCalendar
from swing.core.screen_journal import outcomes

ACTIONS = ("MANTENER", "RECORTAR", "VENDER", "SALIR", "SUMAR", "COMPRAR")
SELL_ACTIONS = frozenset({"RECORTAR", "VENDER", "SALIR"})


def _plain(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().upper()


def parse_recommendation(text: str) -> dict[str, Any] | None:
    """``MANTENER (JUICIO, conviccion 6)`` -> accion, tipo y conviccion; ``None`` si no se reconoce la accion."""
    plain = _plain(text)
    found = [(plain.find(action), action) for action in ACTIONS if action in plain]
    if not found:
        return None
    action = min(found)[1]
    kind = "REGLA" if "REGLA" in plain and ("JUICIO" not in plain or plain.find("REGLA") < plain.find("JUICIO")) else (
        "JUICIO" if "JUICIO" in plain else None
    )
    conviction_match = re.search(r"CONVICCION\s*[:=]?\s*(\d+)", plain)
    conviction = int(conviction_match.group(1)) if conviction_match else None
    return {"action": action, "kind": kind, "conviction": conviction}


def make_entries(
    day: dt.date,
    recommendations: Mapping[str, str],
    closes: Mapping[str, float],
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for ticker, text in sorted(recommendations.items()):
        parsed = parse_recommendation(text)
        if parsed is None:
            continue
        out.append(
            {
                "date": day.isoformat(),
                "ticker": ticker,
                **parsed,
                "close": closes.get(ticker),
                "text": text[:160],
            }
        )
    return out


def merge(existing: Sequence[Mapping[str, Any]], new: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Reemplaza las lineas de la fecha que trae ``new`` (el review del mismo dia se puede repetir)."""
    dates = {str(e.get("date")) for e in new}
    kept = [dict(e) for e in existing if str(e.get("date")) not in dates]
    return sorted([*kept, *(dict(e) for e in new)], key=lambda e: (str(e.get("date")), str(e.get("ticker"))))


def independent(entries: Sequence[Mapping[str, Any]], spacing: int) -> list[Mapping[str, Any]]:
    """Por ticker: una entrada cuenta si cambia la accion o pasaron ``spacing`` sesiones desde la ultima contada."""
    calendar = SessionCalendar.us()
    last: dict[str, tuple[dt.date, str]] = {}
    out: list[Mapping[str, Any]] = []
    for entry in sorted(entries, key=lambda e: (str(e.get("date")), str(e.get("ticker")))):
        try:
            day = dt.date.fromisoformat(str(entry.get("date")))
        except ValueError:
            continue
        ticker, action = str(entry.get("ticker")), str(entry.get("action"))
        previous = last.get(ticker)
        if previous is None or previous[1] != action or calendar.sessions_between(previous[0], day) >= spacing:
            out.append(entry)
            last[ticker] = (day, action)
    return out


@dataclass(frozen=True, slots=True)
class JudgmentRow:
    group: str
    horizon: int
    decisions: int
    mean_return: float
    mean_excess: float
    hit_rate: float
    """Fraccion de aciertos: MANTENER/SUMAR le gano al SPY; RECORTAR/VENDER/SALIR le perdio."""


def summary(
    entries: Sequence[Mapping[str, Any]],
    prices: Mapping[str, Mapping[dt.date, float]],
    *,
    horizons: Sequence[int],
    today: dt.date,
) -> list[JudgmentRow]:
    """Aciertos por accion, por tipo (REGLA/JUICIO) y por conviccion, en cada horizonte."""
    rows: list[JudgmentRow] = []
    for horizon in horizons:
        pool = independent(entries, horizon)
        groups: dict[str, list[Mapping[str, Any]]] = {}
        for entry in pool:
            action = str(entry.get("action"))
            groups.setdefault(f"accion {action}", []).append(entry)
            if entry.get("kind"):
                groups.setdefault(f"tipo {entry.get('kind')}", []).append(entry)
            if entry.get("conviction") is not None:
                groups.setdefault(f"conviccion {entry.get('conviction')}", []).append(entry)
        for label in sorted(groups):
            subset = groups[label]
            sells = [e for e in subset if str(e.get("action")) in SELL_ACTIONS]
            holds = [e for e in subset if str(e.get("action")) not in SELL_ACTIONS]
            hits = 0.0
            count = 0
            total_ret = 0.0
            total_exc = 0.0
            for part, is_sell in ((holds, False), (sells, True)):
                if not part:
                    continue
                result = outcomes(part, prices, horizons=[horizon], today=today)
                if not result:
                    continue
                item = result[0]
                hits += (1.0 - item.beat_share if is_sell else item.beat_share) * item.picks
                total_ret += item.mean_return * item.picks
                total_exc += item.mean_excess * item.picks
                count += item.picks
            if count:
                rows.append(
                    JudgmentRow(
                        group=label,
                        horizon=horizon,
                        decisions=count,
                        mean_return=total_ret / count,
                        mean_excess=total_exc / count,
                        hit_rate=hits / count,
                    )
                )
    return rows


def render_lines(rows: Sequence[JudgmentRow], pending: int) -> list[str]:
    """Tabla Markdown del diario de juicio (o una linea si aun no hay plazos cumplidos)."""
    if not rows:
        return [
            f"Aun sin recomendaciones con plazo cumplido ({pending} registradas). Se miden a "
            "20 y 60 sesiones contra el SPY; MANTENER acierta si le gana, RECORTAR/VENDER/SALIR si le pierde.",
        ]
    lines = [
        "| Grupo | Horizonte | Decisiones | Retorno medio | Exceso vs SPY | Aciertos |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        lines.append(
            f"| {row.group} | {row.horizon} ses. | {row.decisions} | {row.mean_return * 100:+.1f} % | "
            f"{row.mean_excess * 100:+.1f} % | {row.hit_rate * 100:.0f} % |"
        )
    lines += [
        "",
        "Con menos de ~30 decisiones por grupo el porcentaje es ruido; sirve para detectar un sesgo sostenido "
        "(p. ej. que la conviccion 8 no acierte mas que la 4).",
    ]
    return lines
