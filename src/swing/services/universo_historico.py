"""Universo historico comun de los backtests (cartera, salidas y seleccion): ``swing validar`` y ``backtest-exits``.

Antes cada backtest usaba su propia lista: la cartera, todo lo que hubiera en ``cache/bars`` (incluidos ETF y tickers
sueltos); las salidas, la watchlist; la seleccion, el S&P 500 de hoy. Las tres heredaban el sesgo de supervivencia
(solo las empresas que siguen en el indice, que por eso subieron mas que el promedio).

Este universo es point-in-time: en cada mes solo son elegibles los miembros del S&P 500 y del S&P 400 de ese mes
(tablas de altas y bajas de Wikipedia), mas las empresas que salieron y siguen cotizando con el mismo nombre en la SEC.
Las que fueron adquiridas o quebraron no tienen precios gratuitos y quedan fuera: el sesgo baja, no desaparece, y el
informe dice cuantas se perdieron. La lista es fija (se guarda en ``cache/universe/historico.json``) para que dos
corridas den lo mismo, y sin red se usa la copia guardada.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from swing.adapters.cache import BarsCache

Progress = Callable[[str], None]

#: Inicio de la historia: dos anos antes de 2008 para tener SMA200 y momentum 12-1 al entrar a la crisis.
HISTORY_START = dt.date(2006, 1, 1)
CACHE_FILE = "historico.json"
MAX_AGE = dt.timedelta(days=30)


@dataclass(slots=True)
class HistoricalUniverse:
    """Miembros de cada fin de mes (``active[k]`` en ``months[k]``) y la lista fija de tickers."""

    months: list[dt.date]
    active: list[frozenset[str]]
    recovered: list[str]
    lost: list[str]
    built: str = ""
    sectors: dict[str, str] = field(default_factory=dict)

    @property
    def tickers(self) -> list[str]:
        """Todos los que fueron miembros alguna vez en el periodo y tienen precios (actuales + recuperadas)."""
        lost = set(self.lost)
        return sorted({t for month in self.active for t in month} - lost)

    def _month_index(self, day: dt.date) -> int:
        k = int(np.searchsorted(np.array([m.toordinal() for m in self.months]), day.toordinal(), side="right")) - 1
        return max(k, 0)

    def is_member(self, ticker: str, day: dt.date) -> bool:
        """Miembro al cierre del mes anterior o igual a ``day`` (antes del primer mes, el primer mes)."""
        return bool(self.months) and ticker in self.active[self._month_index(day)]

    def mask(self, dates: pd.DatetimeIndex, tickers: Sequence[str]) -> np.ndarray:
        """Matriz booleana ``[fecha, ticker]``: elegible ese dia (miembro segun el ultimo fin de mes)."""
        out = np.zeros((len(dates), len(tickers)), dtype=bool)
        if not self.months:
            return out
        ordinals = np.array([m.toordinal() for m in self.months])
        days = np.array([d.toordinal() for d in dates.date])
        k = np.clip(np.searchsorted(ordinals, days, side="right") - 1, 0, len(self.months) - 1)
        column = {t: j for j, t in enumerate(tickers)}
        for month_index, members in enumerate(self.active):
            rows = np.flatnonzero(k == month_index)
            if not len(rows):
                continue
            cols = [column[t] for t in members if t in column]
            if cols:
                out[np.ix_(rows, cols)] = True
        return out

    def note(self) -> str:
        """Linea para los informes: que universo se uso y cuanto sesgo queda."""
        start = self.months[0].isoformat() if self.months else "-"
        sizes = [len(m) for m in self.active] or [0]
        return (
            f"Universo point-in-time: miembros del S&P 500 y S&P 400 de cada mes desde {start} (el S&P 400 solo desde "
            "2012, donde parte su tabla de cambios; antes, solo el S&P 500) "
            f"({min(sizes)}-{max(sizes)} por mes, {len(self.tickers)} tickers en total; {len(self.recovered)} salieron del "
            f"indice y siguen cotizando, incluidas). Quedan fuera {len(self.lost)} que salieron por adquisicion o quiebra "
            "(sin precios gratuitos): sesgo de supervivencia residual, menor que con el indice de hoy."
        )

    def to_dict(self) -> dict[str, object]:
        everyone = sorted({t for month in self.active for t in month})
        return {
            "built": self.built,
            "months": [m.isoformat() for m in self.months],
            "members": {t: "".join("1" if t in month else "0" for month in self.active) for t in everyone},
            "recovered": self.recovered,
            "lost": self.lost,
            "sectors": self.sectors,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> HistoricalUniverse:
        months = [dt.date.fromisoformat(str(m)) for m in raw.get("months", [])]
        members: dict[str, str] = raw.get("members", {})
        active = [frozenset(t for t, bits in members.items() if len(bits) > k and bits[k] == "1") for k in range(len(months))]
        return cls(
            months=months,
            active=active,
            recovered=[str(t) for t in raw.get("recovered", [])],
            lost=[str(t) for t in raw.get("lost", [])],
            built=str(raw.get("built", "")),
            sectors={str(k): str(v) for k, v in raw.get("sectors", {}).items()},
        )


def load_cached(cache_root: Path) -> HistoricalUniverse | None:
    path = cache_root / "universe" / CACHE_FILE
    try:
        return HistoricalUniverse.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, AttributeError, TypeError):
        return None


def build(
    cache_root: Path,
    today: dt.date,
    progress: Progress = print,
    *,
    offline: bool = False,
    start: dt.date = HISTORY_START,
) -> HistoricalUniverse | None:
    """Universo historico desde la copia guardada (si tiene menos de 30 dias) o rearmado con la SEC y Wikipedia.

    Sin red (o si falla) devuelve la copia guardada aunque sea vieja; ``None`` si no hay ninguna.
    """
    cached = load_cached(cache_root)
    fresh = cached is not None and cached.built and today - dt.date.fromisoformat(cached.built) < MAX_AGE
    if cached is not None and (fresh or offline) and cached.months and cached.months[0] <= start + dt.timedelta(days=40):
        return cached
    if offline:
        return cached
    from swing.adapters.data_yahoo import provider_from_project as bars_provider
    from swing.adapters.sec_edgar import provider_from_project as sec_provider
    from swing.adapters.universe import broad_members, index_changes
    from swing.services.factor_lab import historical_membership, month_ends
    from swing.services.market_data import collect_series

    members = broad_members(cache_root, offline=True) or broad_members(cache_root)
    collect_series(bars_provider(cache_root / "bars"), ["SPY"], start, today)  # los meses salen del calendario del SPY
    spy = BarsCache(cache_root / "bars").read("SPY")
    if not members or spy.is_empty:
        return cached
    days = month_ends([b.date for b in spy.bars], start, today)
    if not days:
        return cached
    history = historical_membership(members, days, cache_root, sec_provider(cache_root / "bars"), progress)
    if history is None:
        return cached
    # Un indice solo cuenta desde su primer cambio publicado: antes, "deshacer cambios" deja la composicion de esa fecha
    # (la tabla del S&P 400 parte en 2012; usarla en 2006 seria mirar el futuro).
    changes, _ = index_changes(cache_root, offline=True)
    covered_from = {index: min((c.day for c in changes if c.index == index), default=today) for index in ("sp500", "sp400")}
    universe = HistoricalUniverse(
        months=list(days),
        active=[
            frozenset(t for t, index in month.items() if day >= covered_from.get(index, today))
            for day, month in zip(days, history.active, strict=True)
        ],
        recovered=sorted(m.ticker for m in history.recovered),
        lost=sorted(history.lost),
        built=today.isoformat(),
        sectors={m.ticker: m.sector for m in [*members, *history.recovered]},
    )
    path = cache_root / "universe" / CACHE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(universe.to_dict()), encoding="utf-8")
    return universe


def prefetch(cache_root: Path, universe: HistoricalUniverse, today: dt.date, progress: Progress = print) -> None:
    """Baja (una vez) las velas desde ``HISTORY_START`` y los dividendos de todo el universo y del SPY."""
    from swing.adapters.data_yahoo import provider_from_project as bars_provider
    from swing.adapters.dividends import DividendsCache
    from swing.adapters.parallel import parallel_map
    from swing.services.market_data import collect_series

    tickers = [*universe.tickers, "SPY"]
    progress(f"historia: velas desde {HISTORY_START} de {len(tickers)} tickers (la primera vez tarda)...")
    got, missing = collect_series(bars_provider(cache_root / "bars"), tickers, HISTORY_START, today)
    progress(f"historia: {len(got)} con velas, {len(missing)} sin datos")
    dividends = DividendsCache(cache_root / "dividends")
    parallel_map(dividends.get, tickers)
    progress("historia: dividendos al dia")
