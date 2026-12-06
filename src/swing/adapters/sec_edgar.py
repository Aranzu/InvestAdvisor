"""Descarga y cache de EDGAR (SEC): CIK por ticker, listado de documentos, anexos y datos XBRL por periodo.

Fuente primaria y gratuita. La SEC pide un ``User-Agent`` identificable y no mas de 10 pedidos por segundo: el
agente sale de ``SEC_USER_AGENT`` (variable de entorno) o de un valor generico, y los pedidos se espacian. Todo
queda en ``cache/sec/``; con ``offline`` solo se lee la cache.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from swing.adapters.http import fetch_text
from swing.core import sec_filings
from swing.core.sec_filings import Filing

DEFAULT_USER_AGENT = "swing-engine research tool (personal, non-commercial) research@example.com"
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
FRAMES_URL = "https://data.sec.gov/api/xbrl/frames/{taxonomy}/{concept}/{unit}/{period}.json"

#: Vigencia de la cache: el mapa de tickers cambia poco; el listado de documentos, en horas.
TICKERS_TTL = dt.timedelta(days=7)
SUBMISSIONS_TTL = dt.timedelta(hours=4)
#: Un periodo XBRL ya cerrado casi no cambia; el del ano en curso se refresca.
FRAMES_TTL_OPEN = dt.timedelta(days=20)

_LOCK = threading.Lock()
_LAST_CALL = [0.0]
MIN_INTERVAL_S = 0.12


class SecEdgarProvider:
    """Cliente de EDGAR con cache en disco. Ningun metodo levanta por red: sin dato devuelve ``None``."""

    def __init__(self, root: Path, *, offline: bool = False, user_agent: str | None = None, timeout: float = 30.0):
        self.root = root
        self.offline = offline
        self.user_agent = user_agent or os.environ.get("SEC_USER_AGENT") or DEFAULT_USER_AGENT
        self.timeout = timeout
        self._ciks: dict[str, int] | None = None
        self._titles: dict[str, str] | None = None
        self.failures = 0

    # ------------------------------------------------------------------ red y cache

    def _get(self, url: str) -> str | None:
        if self.offline:
            return None
        with _LOCK:
            wait = MIN_INTERVAL_S - (time.monotonic() - _LAST_CALL[0])
            if wait > 0:
                time.sleep(wait)
            _LAST_CALL[0] = time.monotonic()
        text = fetch_text(url, user_agent=self.user_agent, timeout=self.timeout, attempts=3, backoff_s=1.0)
        if text is None:
            self.failures += 1
        return text

    def _cached_json(self, path: Path, url: str, ttl: dt.timedelta | None) -> Any:
        fresh = path.is_file() and (
            ttl is None or dt.datetime.now() - dt.datetime.fromtimestamp(path.stat().st_mtime) < ttl
        )
        if not fresh:
            text = self._get(url)
            if text is not None:
                try:
                    data = json.loads(text)
                except ValueError:
                    data = None
                if data is not None:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    tmp = path.with_suffix(".tmp")
                    tmp.write_text(json.dumps(data), encoding="utf-8")
                    tmp.replace(path)
                    return data
        if path.is_file():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                return None
        return None

    # ------------------------------------------------------------------ tickers

    def cik(self, ticker: str) -> int | None:
        if self._ciks is None:
            data = self._cached_json(self.root / "company_tickers.json", TICKERS_URL, TICKERS_TTL)
            mapping: dict[str, int] = {}
            titles: dict[str, str] = {}
            if isinstance(data, Mapping):
                for row in data.values():
                    if isinstance(row, Mapping) and row.get("ticker") and row.get("cik_str") is not None:
                        mapping.setdefault(str(row["ticker"]).upper(), int(str(row["cik_str"])))
                        titles.setdefault(str(row["ticker"]).upper(), str(row.get("title") or ""))
            self._ciks = mapping
            self._titles = titles
        key = ticker.upper().replace(".", "-")
        return self._ciks.get(key) or self._ciks.get(key.replace("-", ""))

    def ticker_ciks(self) -> dict[str, int]:
        self.cik("SPY")
        return dict(self._ciks or {})

    def ticker_titles(self) -> dict[str, str]:
        """Nombre de la empresa que hoy usa cada ticker (para no confundir un ticker reutilizado)."""
        self.cik("SPY")
        return dict(self._titles or {})

    def profile(self, cik: int) -> dict[str, Any] | None:
        """Nombre, nombres anteriores, codigo SIC y su descripcion (de ``submissions``)."""
        data = self._cached_json(
            self.root / "submissions" / f"CIK{cik:010d}.json", SUBMISSIONS_URL.format(cik=cik), SUBMISSIONS_TTL
        )
        if not isinstance(data, Mapping):
            return None
        former = [str(f.get("name") or "") for f in data.get("formerNames") or [] if isinstance(f, Mapping)]
        try:
            sic = int(str(data.get("sic") or 0))
        except ValueError:
            sic = 0
        return {"name": str(data.get("name") or ""), "former": former, "sic": sic, "sic_description": str(data.get("sicDescription") or "")}

    # ------------------------------------------------------------------ documentos

    def filings(self, ticker: str) -> tuple[int, list[Filing]] | None:
        cik = self.cik(ticker)
        if cik is None:
            return None
        data = self._cached_json(
            self.root / "submissions" / f"CIK{cik:010d}.json", SUBMISSIONS_URL.format(cik=cik), SUBMISSIONS_TTL
        )
        if not isinstance(data, Mapping):
            return None
        return cik, sec_filings.parse_submissions(data)

    def exhibit_url(self, cik: int, filing: Filing) -> str | None:
        """Anexo 99.1 del documento (o el documento principal si no hay anexo)."""
        folder = filing.accession.replace("-", "")
        data = self._cached_json(
            self.root / "index" / f"{folder}.json", f"{filing.index_url(cik)}index.json", None
        )
        names: list[str] = []
        if isinstance(data, Mapping):
            directory = data.get("directory")
            items = directory.get("item") if isinstance(directory, Mapping) else None
            if isinstance(items, list):
                names = [str(item.get("name")) for item in items if isinstance(item, Mapping) and item.get("name")]
        name = sec_filings.exhibit_name(names)
        if name:
            return f"{filing.index_url(cik)}{name}"
        return filing.url(cik) if filing.primary_document else None

    def going_concern(self, cik: int, filing: Filing) -> bool | None:
        """Advertencia de continuidad en el informe periodico; cacheado por documento (no cambia)."""
        path = self.root / "going_concern.json"
        try:
            known = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        except ValueError:
            known = {}
        if filing.accession in known:
            value = known[filing.accession]
            return value if isinstance(value, bool) else None
        html = self._get(filing.url(cik))
        if html is None:
            return None
        found = sec_filings.going_concern(sec_filings.strip_html(html))
        known[filing.accession] = found
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(known), encoding="utf-8")
        return found

    # ------------------------------------------------------------------ XBRL por periodo

    def frame(self, taxonomy: str, concept: str, unit: str, period: str, *, today: dt.date) -> list[dict[str, Any]] | None:
        """Valores de un concepto XBRL para todas las empresas en un periodo (``CY2019`` o ``CY2019Q4I``)."""
        year = int(period[2:6])
        ttl = FRAMES_TTL_OPEN if year >= today.year - 1 else None
        path = self.root / "frames" / taxonomy / f"{concept}_{unit.replace('/', '-')}_{period}.json"
        compact = path.with_suffix(".compact.json")
        if compact.is_file() and (
            ttl is None or dt.datetime.now() - dt.datetime.fromtimestamp(compact.stat().st_mtime) < ttl
        ):
            try:
                cached = json.loads(compact.read_text(encoding="utf-8"))
                return cached if isinstance(cached, list) else None
            except ValueError:
                pass
        text = self._get(FRAMES_URL.format(taxonomy=taxonomy, concept=concept, unit=unit, period=period))
        if text is None:
            if compact.is_file():
                cached = json.loads(compact.read_text(encoding="utf-8"))
                return cached if isinstance(cached, list) else None
            return None
        try:
            data = json.loads(text)
        except ValueError:
            return None
        rows = [
            {"cik": int(row["cik"]), "end": str(row.get("end")), "val": float(row["val"])}
            for row in (data.get("data") or [])
            if isinstance(row, Mapping) and row.get("cik") is not None and row.get("val") is not None
        ]
        compact.parent.mkdir(parents=True, exist_ok=True)
        compact.write_text(json.dumps(rows), encoding="utf-8")
        return rows


def provider_from_project(cache_dir: Path | None = None, *, offline: bool = False) -> SecEdgarProvider:
    """Proveedor con la cache del proyecto (``cache/sec``) o junto a ``cache_dir``."""
    root = (cache_dir.parent if cache_dir is not None and cache_dir.name == "bars" else cache_dir) if cache_dir else None
    base = root if root is not None else Path(__file__).resolve().parents[3] / "cache"
    return SecEdgarProvider(base / "sec", offline=offline)
