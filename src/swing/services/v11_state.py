"""Persistencia del estado v11 (``state/v11_ledger.json``): ancla y stop duro por ticker.

Mismo criterio que ``services/ledger``: best effort. Un archivo ausente o corrupto no
rompe el ``stats``; se interpreta como migracion (stop nuevo desde hoy).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any


def load_v11_ledger(path: Path) -> dict[str, dict[str, Any]]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    positions = raw.get("positions") if isinstance(raw, dict) else None
    if not isinstance(positions, dict):
        return {}
    required = {"anchor_price", "r_unit", "hard_stop"}
    return {
        str(ticker): dict(value)
        for ticker, value in positions.items()
        if isinstance(value, dict) and required <= value.keys()
    }


def load_v11_closed(path: Path) -> dict[str, dict[str, Any]]:
    """Salidas registradas (R11): ``{ticker: {date, reason, last_price}}``."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    closed = raw.get("closed") if isinstance(raw, dict) else None
    if not isinstance(closed, dict):
        return {}
    return {str(ticker): dict(value) for ticker, value in closed.items() if isinstance(value, dict)}


def save_v11_summary(path: Path, today: str, summary: Mapping[str, Any]) -> None:
    """Resumen de la ultima evaluacion (bloqueos, asignacion, regimen) para que ``screen`` lo lea."""
    payload = {"date": today, "summary": dict(summary)}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    tmp.replace(path)


def load_v11_summary(path: Path) -> dict[str, Any]:
    """``{date, summary}`` de la ultima evaluacion, o ``{}`` si no existe."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) and isinstance(raw.get("summary"), dict) else {}


def save_v11_ledger(
    path: Path,
    ledger: Mapping[str, Mapping[str, Any]],
    closed: Mapping[str, Mapping[str, Any]] | None = None,
) -> None:
    payload = {
        "version": 1,
        "positions": {k: dict(ledger[k]) for k in sorted(ledger)},
        "closed": {k: dict((closed or {})[k]) for k in sorted(closed or {})},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
