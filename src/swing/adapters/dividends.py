"""Dividendos por accion (Yahoo, ajustados por splits) con cache en ``cache/dividends/{SIMBOLO}.csv``.

Sirven para medir retornos **totales** en los backtests: las velas del proyecto son precios ajustados por splits pero no
por dividendos, lo que castiga a las empresas que reparten mucho (y al SPY). Un archivo vacio (solo encabezado) significa
"sin dividendos"; un fallo de red no escribe nada y devuelve ``None``.
"""

from __future__ import annotations

import csv
import datetime as dt
from collections.abc import Callable
from pathlib import Path

from swing.adapters.data_yahoo import to_yahoo_symbol

Dividends = list[tuple[dt.date, float]]
Fetcher = Callable[[str], Dividends | None]

MAX_AGE = dt.timedelta(days=7)


def _yfinance_dividends(symbol: str) -> Dividends | None:
    return _yfinance_actions(symbol, "dividends")


def _yfinance_splits(symbol: str) -> Dividends | None:
    return _yfinance_actions(symbol, "splits")


def _yfinance_actions(symbol: str, kind: str) -> Dividends | None:
    """Dividendos (monto por accion) o splits (acciones nuevas por cada una vieja) que publica Yahoo."""
    import yfinance as yf

    try:
        series = getattr(yf.Ticker(symbol), kind)
    except Exception:  # yfinance no expone una jerarquia estable de errores
        return None
    out: Dividends = []
    for stamp, amount in series.items():
        try:
            day = stamp.date() if hasattr(stamp, "date") else dt.date.fromisoformat(str(stamp)[:10])
            value = float(amount)
        except (TypeError, ValueError):
            continue
        if value > 0.0:
            out.append((day, value))
    return sorted(out)


class DividendsCache:
    max_age = MAX_AGE

    def __init__(self, root: Path, *, offline: bool = False, fetcher: Fetcher = _yfinance_dividends) -> None:
        self.root = root
        self.offline = offline
        self._fetcher = fetcher

    def _path(self, ticker: str) -> Path:
        return self.root / f"{to_yahoo_symbol(ticker)}.csv"

    def _read(self, path: Path) -> Dividends:
        rows: Dividends = []
        with path.open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                try:
                    rows.append((dt.date.fromisoformat(row["date"]), float(row["amount"])))
                except (KeyError, ValueError):
                    continue
        return rows

    def get(self, ticker: str) -> Dividends | None:
        """Dividendos del ticker (fecha ex, monto). ``None`` = no se sabe (sin cache y sin red)."""
        path = self._path(ticker)
        fresh = path.is_file() and dt.datetime.now() - dt.datetime.fromtimestamp(path.stat().st_mtime) < self.max_age
        if path.is_file() and (fresh or self.offline):
            return self._read(path)
        if self.offline:
            return None
        fetched = self._fetcher(to_yahoo_symbol(ticker))
        if fetched is None:
            return self._read(path) if path.is_file() else None
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["date", "amount"])
            writer.writerows((day.isoformat(), f"{value:.6f}") for day, value in fetched)
        return fetched


def total_return_index(dates: list[dt.date], closes: list[float], dividends: Dividends | None) -> list[float]:
    """Indice de retorno total (dividendos reinvertidos el dia ex), en la escala del primer cierre.

    Un dividendo con fecha ex fuera de las velas se aplica en la primera vela posterior.
    """
    if not dates:
        return []
    pending = sorted(dividends or [])
    out = [closes[0]]
    k = 0
    while k < len(pending) and pending[k][0] <= dates[0]:
        k += 1
    for i in range(1, len(dates)):
        cash = 0.0
        while k < len(pending) and pending[k][0] <= dates[i]:
            cash += pending[k][1]
            k += 1
        prev = closes[i - 1]
        out.append(out[-1] * ((closes[i] + cash) / prev) if prev > 0.0 else out[-1])
    return out


class SplitsCache(DividendsCache):
    """Splits publicados por Yahoo (fecha, acciones nuevas por cada una vieja), cache en ``cache/splits``.

    Se renueva cada dia: un split de ayer debe verse hoy para no confundirlo con un desplome.
    """

    max_age = dt.timedelta(days=1)

    def __init__(self, root: Path, *, offline: bool = False, fetcher: Fetcher = _yfinance_splits) -> None:
        super().__init__(root, offline=offline, fetcher=fetcher)


def confirmed_split(jump_day: dt.date, splits: Dividends, *, window_days: int = 5) -> bool:
    """Hay un split publicado a ``window_days`` o menos del salto de precio."""
    return any(abs((day - jump_day).days) <= window_days for day, _ in splits)
