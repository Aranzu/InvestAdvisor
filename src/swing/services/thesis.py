"""Lectura y siembra de ``state/tesis.yaml`` (una entrada por posicion; el validador la completa)."""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from pathlib import Path

import yaml

from swing.core.thesis import ThesisSpec, template

HEADER = (
    "# Tesis por posicion (la lee `stats`/`review`). Completa `motivo` (por que se compro) e `invalida`\n"
    "# (hechos concretos que harian vender). `umbrales` sobrescribe config/strategy.yaml intel.thesis\n"
    "# (margin_yoy_risk_bps, eps_revision_risk_pct, guidance_risk_pct, revenue_growth_floor_pct, net_debt_jump_pct).\n"
)


def load(path: Path) -> dict[str, dict[str, object]]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) if path.is_file() else None
    except (OSError, yaml.YAMLError):
        return {}
    if not isinstance(data, Mapping):
        return {}
    return {str(k): dict(v) if isinstance(v, Mapping) else {} for k, v in data.items()}


def specs(
    path: Path,
    held: Sequence[str],
    names: Mapping[str, str | None],
    today: dt.date,
    *,
    persist: bool,
    skip: Sequence[str] = (),
) -> dict[str, ThesisSpec]:
    """Tesis de cada posicion; con ``persist`` siembra en el archivo las que faltan (sin tocar las existentes)."""
    data = load(path)
    missing = [t for t in held if t not in data and t not in set(skip)]
    if missing and persist:
        for ticker in missing:
            data[ticker] = template(ticker, names.get(ticker), today.isoformat())
        path.parent.mkdir(parents=True, exist_ok=True)
        body = yaml.safe_dump(data, allow_unicode=True, sort_keys=True, width=110)
        path.write_text(HEADER + body, encoding="utf-8")
    return {t: ThesisSpec.from_mapping(t, data.get(t)) for t in held}
