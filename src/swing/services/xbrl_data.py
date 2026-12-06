"""Carga de los estados financieros XBRL de la SEC (tablas por concepto y periodo) en un ``XbrlData``.

La primera vez son ~700 tablas (5-15 min); quedan compactadas en ``cache/sec/frames`` y las siguientes corridas solo
refrescan los periodos abiertos (ano en curso y anterior).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable

from swing.adapters.sec_edgar import SecEdgarProvider
from swing.core.factores import QUARTERLY_CONCEPTS, XbrlData, derive_fourth_quarters, fix_scale
from swing.core.seleccion_backtest import DURATION_CONCEPTS, INSTANT_CONCEPTS, SHARES_CONCEPT, Fact

Progress = Callable[[str], None]


def load(
    sec: SecEdgarProvider,
    first_year: int,
    today: dt.date,
    progress: Progress = print,
    *,
    quarterly: bool = True,
) -> tuple[XbrlData, int]:
    """Datos XBRL desde ``first_year`` hasta hoy y cuantas tablas no respondieron."""
    data = XbrlData()
    missing = 0
    last_year = today.year
    jobs: list[tuple[str, str, str, str, str, int]] = []  # (tipo, logico, concepto, unidad, periodo, ano)
    for kind, concepts in (("anual", DURATION_CONCEPTS), ("balance", INSTANT_CONCEPTS)):
        for logical, (names, unit) in concepts.items():
            for year in range(first_year, last_year):
                period = f"CY{year}" if kind == "anual" else f"CY{year}Q4I"
                jobs += [(kind, logical, name, unit, period, year) for name in names]
    if quarterly:
        for logical in QUARTERLY_CONCEPTS:
            names, unit = DURATION_CONCEPTS[logical]
            for year in range(first_year, last_year + 1):
                for q in (1, 2, 3, 4):
                    if dt.date(year, q * 3, 28) + dt.timedelta(days=40) > today:
                        continue
                    jobs += [("trimestral", logical, name, unit, f"CY{year}Q{q}", year) for name in names]
    taxonomy, shares_concept, shares_unit = SHARES_CONCEPT
    for year in range(first_year, last_year + 1):
        for q in (1, 2, 3, 4):
            if dt.date(year, q * 3, 1) <= today:
                jobs.append(("acciones", "shares", shares_concept, shares_unit, f"CY{year}Q{q}I", year))

    quarter_seen: dict[tuple[int, str, str], bool] = {}
    for done, (kind, logical, name, unit, period, year) in enumerate(jobs, start=1):
        tax = taxonomy if kind == "acciones" else "us-gaap"
        rows = sec.frame(tax, name, unit, period, today=today)
        if rows is None:
            missing += 1
            rows = []
        for row in rows:
            try:
                cik = int(row["cik"])
                fact = Fact(end=dt.date.fromisoformat(str(row["end"])[:10]), value=float(row["val"]))
            except (KeyError, ValueError):
                continue
            if kind == "acciones":
                data.shares.setdefault(cik, []).append((fact.end, fact.value))
            elif kind == "trimestral":
                key = (cik, logical, period)
                if key in quarter_seen:  # el primer concepto de la lista manda
                    continue
                quarter_seen[key] = True
                data.quarterly.setdefault(cik, {}).setdefault(logical, []).append(fact)
            else:
                data.annual.setdefault(cik, {}).setdefault(logical, {}).setdefault(year, fact)
        if done % 50 == 0:
            progress(f"  SEC XBRL: {done}/{len(jobs)} tablas")
    for cik, points in data.shares.items():
        data.shares[cik] = sorted(dict(points).items())
    for per_cik in data.quarterly.values():
        for logical_name, facts in per_cik.items():
            per_cik[logical_name] = sorted(facts, key=lambda f: f.end)
    fixed = fix_scale(data)
    if fixed:
        progress(f"  SEC XBRL: {fixed} valores anuales informados en miles o millones, reescalados")
    derive_fourth_quarters(data)
    return data, missing
