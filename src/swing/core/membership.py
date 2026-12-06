"""Membresia historica (point-in-time) del S&P 500 y del S&P 400, para quitar el sesgo de supervivencia del backtest.

Se parte de los miembros de hoy y se deshacen, hacia atras, los cambios publicados (altas y bajas con su fecha). Asi, en
cada mes solo cuentan las empresas que **estaban** en el indice: no entran de antemano las ganadoras que se sumaron despues,
y vuelven las que salieron (si siguen cotizando con el mismo nombre y hay precios; las adquiridas o quebradas no tienen
precios gratuitos y quedan fuera, lo que el informe declara).

Puro: sin red ni disco.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Change:
    day: dt.date
    index: str
    added: str = ""
    added_name: str = ""
    removed: str = ""
    removed_name: str = ""


def members_on(
    day: dt.date,
    current: Mapping[str, Mapping[str, dt.date | None]],
    changes: Sequence[Change],
) -> dict[str, str]:
    """``ticker -> indice`` de los miembros en ``day``.

    ``current[indice][ticker] = fecha de ingreso`` (o ``None``) de los miembros de hoy. Un miembro de hoy con fecha de
    ingreso posterior a ``day`` no cuenta aunque falte el cambio en la tabla (la del S&P 500 se dejo de publicar).
    """
    out: dict[str, str] = {}
    for index, today_members in current.items():
        members = {t for t, added in today_members.items() if added is None or added <= day}
        for change in sorted((c for c in changes if c.index == index and c.day > day), key=lambda c: c.day, reverse=True):
            if change.added:
                members.discard(change.added)
            if change.removed:
                members.add(change.removed)
        for ticker in members:
            out.setdefault(ticker, index)
    return out


_STOPWORDS = {
    "inc", "incorporated", "corp", "corporation", "co", "company", "companies", "the", "holdings", "holding", "group",
    "plc", "ltd", "limited", "llc", "lp", "sa", "nv", "ag", "international", "intl", "class", "and", "of", "de", "new",
    "trust", "bancorp", "financial", "industries", "enterprises", "technologies",
}  # fmt: skip


def name_tokens(name: str) -> list[str]:
    text = re.sub(r"[^a-z0-9 ]+", " ", name.lower().replace("&", " "))
    return [w for w in text.split() if w not in _STOPWORDS]


def same_company(wikipedia_name: str, sec_names: Sequence[str]) -> bool:
    """El nombre de la tabla de cambios coincide con el actual o uno anterior de la SEC.

    Coincide si las palabras significativas de uno estan contenidas en el otro (``Tanger Factory Outlet Centers`` y
    ``Tanger Inc.``) o si comparten las dos primeras. Con una sola palabra en comun al inicio no basta: ``American
    Airlines`` no es ``American Express``.
    """
    wiki = name_tokens(wikipedia_name)
    if not wiki:
        return False
    for name in sec_names:
        sec = name_tokens(name)
        if not sec:
            continue
        if set(wiki) <= set(sec) or set(sec) <= set(wiki) or (len(wiki) >= 2 and len(sec) >= 2 and wiki[:2] == sec[:2]):
            return True
    return False


#: Codigo SIC de la SEC -> sector GICS aproximado (para las empresas que ya no estan en las tablas de Wikipedia).
_SIC_RANGES: tuple[tuple[int, int, str], ...] = (
    (100, 999, "Consumer Staples"),
    (1000, 1099, "Materials"),
    (1300, 1399, "Energy"),
    (1400, 1499, "Materials"),
    (1520, 1531, "Consumer Discretionary"),
    (1500, 1799, "Industrials"),
    (2000, 2199, "Consumer Staples"),
    (2200, 2399, "Consumer Discretionary"),
    (2400, 2699, "Materials"),
    (2700, 2799, "Communication Services"),
    (2833, 2836, "Health Care"),
    (2840, 2844, "Consumer Staples"),
    (2800, 2899, "Materials"),
    (2900, 2999, "Energy"),
    (3000, 3399, "Materials"),
    (3570, 3579, "Information Technology"),
    (3400, 3599, "Industrials"),
    (3630, 3639, "Consumer Discretionary"),
    (3600, 3699, "Information Technology"),
    (3711, 3716, "Consumer Discretionary"),
    (3751, 3751, "Consumer Discretionary"),
    (3700, 3799, "Industrials"),
    (3841, 3851, "Health Care"),
    (3800, 3899, "Information Technology"),
    (3900, 3999, "Consumer Discretionary"),
    (4000, 4799, "Industrials"),
    (4800, 4899, "Communication Services"),
    (4900, 4999, "Utilities"),
    (5122, 5122, "Health Care"),
    (5140, 5149, "Consumer Staples"),
    (5000, 5199, "Industrials"),
    (5400, 5499, "Consumer Staples"),
    (5912, 5912, "Consumer Staples"),
    (5200, 5999, "Consumer Discretionary"),
    (6500, 6553, "Real Estate"),
    (6798, 6798, "Real Estate"),
    (6000, 6799, "Financials"),
    (7000, 7099, "Consumer Discretionary"),
    (7370, 7379, "Information Technology"),
    (7810, 7849, "Communication Services"),
    (8000, 8099, "Health Care"),
    (7000, 8999, "Industrials"),
)


def sector_from_sic(sic: int) -> str:
    for low, high, sector in _SIC_RANGES:
        if low <= sic <= high:
            return sector
    return "?"
