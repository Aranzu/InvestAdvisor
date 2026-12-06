"""Universo de candidatos vivo: S&P 500 desde Wikipedia, con cache y respaldo local.

Reemplaza la lista estatica: en cada corrida se baja la tabla de constituyentes del
S&P 500 (que trae **Symbol** y **GICS Sector**), de modo que el universo se mantiene
solo. El tema de cada ticker sale del **sector GICS** de la misma tabla (es exactamente
el respaldo que pide el spec 5.8 para un ticker que no esta en ``themes.yaml``).

Sin red, se usa la ultima copia cacheada (``cache/universe/sp500.json``); si tampoco
hay, se levanta ``UniverseUnavailable`` y el llamador decide (usar ``watchlist.yaml``).
El fetcher es inyectable para que los tests corran offline y deterministas.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import tempfile
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from io import StringIO
from pathlib import Path
from typing import Any

from swing.core.membership import Change
from swing.core.models import ThemesConfig

#: Tabla de constituyentes del S&P 500 (incluye Symbol y GICS Sector).
WIKIPEDIA_URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"

#: Wikipedia devuelve 403 al User-Agent por defecto de pandas; se identifica el cliente.
USER_AGENT = "swing-engine/0.1 (+https://en.wikipedia.org/wiki/List_of_S%26P_500_companies)"

#: Nombre del archivo de cache dentro de ``cache/universe``.
CACHE_FILENAME = "sp500.json"


class UniverseUnavailable(RuntimeError):
    """No hay universo: fallo la red y no hay copia cacheada."""


@dataclass(frozen=True, slots=True)
class Universe:
    """Tickers del universo y su tema (sector), con el origen declarado."""

    tickers: tuple[str, ...]
    themes: ThemesConfig
    origin: str


#: Devuelve pares ``(symbol, sector)``. Inyectable para tests offline.
UniverseFetcher = Callable[[], list[tuple[str, str]]]


def _wikipedia_sp500() -> list[tuple[str, str]]:
    """Baja la tabla del S&P 500 de Wikipedia. Requiere ``lxml`` (ya presente)."""
    import pandas as pd

    request = urllib.request.Request(WIKIPEDIA_URL, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=30) as response:
        html = response.read().decode("utf-8", errors="replace")
    tables = pd.read_html(StringIO(html))
    for frame in tables:
        if "Symbol" in frame.columns and "GICS Sector" in frame.columns:
            return [
                (str(symbol).strip(), str(sector).strip())
                for symbol, sector in zip(frame["Symbol"], frame["GICS Sector"], strict=False)
                if str(symbol).strip()
            ]
    raise UniverseUnavailable("no se encontro la tabla de constituyentes del S&P 500 en Wikipedia")


def _normalize_symbol(symbol: str) -> str:
    """Symbol de Wikipedia -> symbol del proveedor (``BRK.B`` -> ``BRK-B``)."""
    return symbol.strip().upper().replace(".", "-")


def _sector_theme(sector: str) -> str:
    """Sector GICS -> etiqueta de tema (``Information Technology``)."""
    text = sector.strip().lower().replace(" ", "_").replace("-", "_").replace("/", "_")
    return text or "sin_tema"


def sp500_universe(
    cache_dir: Path | None = None,
    *,
    offline: bool = False,
    fetcher: UniverseFetcher = _wikipedia_sp500,
    excluded: Sequence[str] = (),
) -> Universe:
    """Universo actual del S&P 500, cacheado; con ``offline`` solo lee la cache."""
    path = _cache_path(cache_dir)
    if not offline:
        try:
            rows = fetcher()
        except Exception:
            # La red no puede tumbar el universo cacheado: se cae a la copia local.
            rows = []
        if rows:
            _write_cache(path, rows)
            return _from_rows(rows, "sp500:Wikipedia", excluded)
    cached = _read_cache(path)
    if cached:
        return _from_rows(cached, "sp500:cache", excluded)
    raise UniverseUnavailable("sin S&P 500: fallo la red y no hay copia en cache/universe")


def _from_rows(rows: Sequence[tuple[str, str]], origin: str, excluded: Sequence[str]) -> Universe:
    drop = {_normalize_symbol(ticker) for ticker in excluded}
    themes: dict[str, str] = {}
    for symbol, sector in rows:
        ticker = _normalize_symbol(symbol)
        if ticker and ticker not in drop:
            themes[ticker] = _sector_theme(sector)
    return Universe(
        tickers=tuple(sorted(themes)),
        themes=ThemesConfig(themes=themes),
        origin=origin,
    )


def _cache_path(cache_dir: Path | None) -> Path:
    root = cache_dir if cache_dir is not None else Path(__file__).resolve().parents[3] / "cache"
    return root / "universe" / CACHE_FILENAME


def _write_cache(path: Path, rows: Sequence[tuple[str, str]]) -> None:
    """Escribe el universo cacheado de forma atomica.

    Una corrida interrumpida a mitad de ``write_text`` dejaba un JSON truncado que la
    siguiente corrida offline leia como "sin universo", perdiendo el respaldo justo
    cuando mas se necesita.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    handle_fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(handle_fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps([list(row) for row in rows]))
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def _read_cache(path: Path) -> list[tuple[str, str]]:
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    out: list[tuple[str, str]] = []
    for item in data:
        if isinstance(item, list) and len(item) == 2:
            out.append((str(item[0]), str(item[1])))
    return out


# --------------------------------------------------------------------------- universo amplio

#: Indices del universo amplio: grandes (S&P 500) y medianas (S&P 400), donde las primas de valor son mayores.
BROAD_SOURCES: tuple[tuple[str, str], ...] = (
    ("sp500", "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"),
    ("sp400", "https://en.wikipedia.org/wiki/List_of_S%26P_400_companies"),
)
BROAD_CACHE = "amplio.json"


@dataclass(frozen=True, slots=True)
class Member:
    ticker: str
    sector: str
    industry: str
    index: str
    added: str = ""
    """Fecha de ingreso al indice (ISO), si la tabla la publica (la del S&P 500 si; la del S&P 400 no)."""


def _wikipedia_members(index: str, url: str) -> list[Member]:
    import pandas as pd

    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=30) as response:
        html = response.read().decode("utf-8", errors="replace")
    for frame in pd.read_html(StringIO(html)):
        if "Symbol" in frame.columns and "GICS Sector" in frame.columns:
            industries = frame["GICS Sub-Industry"] if "GICS Sub-Industry" in frame.columns else [""] * len(frame)
            added = frame["Date added"] if "Date added" in frame.columns else [""] * len(frame)
            return [
                Member(
                    _normalize_symbol(re.sub(r"\[.*?\]", "", str(s))),
                    str(sec).strip(),
                    str(ind).strip(),
                    index,
                    _iso_date(str(day)),
                )
                for s, sec, ind, day in zip(frame["Symbol"], frame["GICS Sector"], industries, added, strict=False)
                if str(s).strip()
            ]
    return []


def broad_members(cache_dir: Path | None = None, *, offline: bool = False) -> list[Member]:
    """S&P 500 + S&P 400 con sector y sub-industria GICS; cacheado en ``cache/universe/amplio.json``.

    Sin red usa la copia en cache; si una de las dos tablas falla, conserva la parte cacheada de ese indice.
    """
    path = _cache_path(cache_dir).with_name(BROAD_CACHE)
    cached: list[Member] = []
    if path.is_file():
        try:
            cached = [Member(*row) for row in json.loads(path.read_text(encoding="utf-8"))]
        except (OSError, ValueError, TypeError):
            cached = []
    if offline:
        return cached
    out: list[Member] = []
    for index, url in BROAD_SOURCES:
        try:
            rows = _wikipedia_members(index, url)
        except Exception:
            rows = []
        out += rows or [m for m in cached if m.index == index]
    seen: set[str] = set()
    unique = [m for m in out if not (m.ticker in seen or seen.add(m.ticker))]  # type: ignore[func-returns-value]
    if unique:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps([[m.ticker, m.sector, m.industry, m.index, m.added] for m in unique]), encoding="utf-8")
    return unique or cached


def _iso_date(text: str) -> str:
    """Primera fecha ISO (``AAAA-MM-DD``) o en ingles (``December 2, 2026``) del texto; ``""`` si no hay."""
    text = re.sub(r"\[.*?\]", "", text).strip()
    found = re.search(r"\d{4}-\d{2}-\d{2}", text)
    if found:
        return found.group(0)
    for fmt in ("%B %d, %Y", "%b %d, %Y"):
        try:
            return dt.datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return ""


CHANGES_CACHE = "cambios.json"
CHANGES_TTL = dt.timedelta(days=7)
WIKI_API = "https://en.wikipedia.org/w/api.php"


def _fetch_html(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=60) as response:
        return str(response.read().decode("utf-8", errors="replace"))


def _column(cols: Sequence[tuple[str, ...]], top: str, sub: str) -> int | None:
    for i, c in enumerate(cols):
        if c[0] == top and (len(c) < 2 or c[-1] == sub):
            return i
    return None


def _changes_from_html(index: str, html: str) -> list[Change]:
    """Tabla de altas y bajas (``Date``/``Effective Date``, ``Added``, ``Removed``) de una pagina de Wikipedia."""
    import pandas as pd

    for frame in pd.read_html(StringIO(html)):
        cols = [tuple(str(x) for x in c) if isinstance(c, tuple) else (str(c),) for c in frame.columns]
        if not any(c[0] == "Added" for c in cols) or not any(c[0] == "Removed" for c in cols):
            continue

        date_col = next((i for i, c in enumerate(cols) if "Date" in c[0]), None)
        a_t, a_n, r_t, r_n = (
            _column(cols, "Added", "Ticker"),
            _column(cols, "Added", "Security"),
            _column(cols, "Removed", "Ticker"),
            _column(cols, "Removed", "Security"),
        )
        if date_col is None or a_t is None or r_t is None:
            continue
        out: list[Change] = []
        for row in frame.itertuples(index=False):
            day = _iso_date(str(row[date_col]))
            if not day:
                continue

            def cell(i: int | None, values: tuple[object, ...] = tuple(row)) -> str:
                if i is None:
                    return ""
                text = str(values[i]).strip()
                return "" if text.lower() in {"nan", "none", ""} else re.sub(r"\[.*?\]", "", text).strip()

            added, removed = cell(a_t), cell(r_t)
            if not added and not removed:
                continue
            out.append(
                Change(
                    day=dt.date.fromisoformat(day),
                    index=index,
                    added=_normalize_symbol(added) if added else "",
                    added_name=cell(a_n),
                    removed=_normalize_symbol(removed) if removed else "",
                    removed_name=cell(r_n),
                )
            )
        if out:
            return out
    return []


def _changes_for(index: str, url: str) -> tuple[list[Change], str] | None:
    """Cambios del indice y hasta que fecha estan completos. Si la pagina actual ya no trae la tabla (la del S&P 500 la
    quito en agosto de 2026), usa la ultima revision de la pagina que si la tenia."""
    rows = _changes_from_html(index, _fetch_html(url))
    if rows:
        return rows, dt.date.today().isoformat()
    title = url.rsplit("/", 1)[1]
    api = f"{WIKI_API}?action=query&prop=revisions&titles={title}&rvlimit=500&rvprop=ids|timestamp|size&format=json"
    pages: dict[str, Any] = json.loads(_fetch_html(api)).get("query", {}).get("pages", {})
    first: dict[str, Any] = next(iter(pages.values()), {}) if pages else {}
    revisions: list[dict[str, Any]] = first.get("revisions", [])
    if not revisions:
        return None
    current = int(revisions[0].get("size") or 0)
    for rev in revisions:
        if int(rev.get("size") or 0) < 1.5 * current:
            continue
        rows = _changes_from_html(index, _fetch_html(f"https://en.wikipedia.org/w/index.php?oldid={rev['revid']}"))
        return (rows, str(rev.get("timestamp", ""))[:10]) if rows else None
    return None


def index_changes(cache_dir: Path | None = None, *, offline: bool = False) -> tuple[list[Change], dict[str, str]]:
    """Altas y bajas del S&P 500 y del S&P 400 (Wikipedia) y la fecha hasta la que cada tabla esta completa.

    Cache en ``cache/universe/cambios.json`` por 7 dias; sin red (o si una tabla falla) usa lo cacheado.
    """
    path = _cache_path(cache_dir).with_name(CHANGES_CACHE)
    cached: list[Change] = []
    known: dict[str, str] = {}
    fresh = False
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            cached = [Change(dt.date.fromisoformat(r[0]), *r[1:]) for r in data.get("changes", [])]
            known = {str(k): str(v) for k, v in data.get("known_until", {}).items()}
            fresh = dt.datetime.now() - dt.datetime.fromtimestamp(path.stat().st_mtime) < CHANGES_TTL
        except (OSError, ValueError, TypeError, KeyError):
            cached, known = [], {}
    if offline or (fresh and cached):
        return cached, known
    out: list[Change] = []
    for index, url in BROAD_SOURCES:
        try:
            got = _changes_for(index, url)
        except Exception:
            got = None
        if got:
            out += got[0]
            known[index] = got[1]
        else:
            out += [c for c in cached if c.index == index]
    if out:
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = [[c.day.isoformat(), c.index, c.added, c.added_name, c.removed, c.removed_name] for c in out]
        path.write_text(json.dumps({"known_until": known, "changes": rows}), encoding="utf-8")
    return out or cached, known
