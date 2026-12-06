"""Titulares de Google News por empresa, con cache en ``cache/news/`` (fuente SECUNDARIA, sin clave)."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from swing.adapters.http import fetch_text
from swing.core import news
from swing.core.news import Headline

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) swing-engine/1.0"
TTL = dt.timedelta(hours=3)


class NewsProvider:
    def __init__(self, root: Path, *, offline: bool = False, timeout: float = 20.0):
        self.root = root
        self.offline = offline
        self.timeout = timeout
        self.failures = 0

    def headlines(self, ticker: str, name: str | None, *, days: int) -> list[Headline] | None:
        """Titulares crudos de los ultimos ``days`` dias; ``None`` sin red ni cache."""
        path = self.root / f"{ticker.upper().replace('/', '-')}_{days}d.json"
        fresh = path.is_file() and dt.datetime.now() - dt.datetime.fromtimestamp(path.stat().st_mtime) < TTL
        if not fresh and not self.offline:
            text = fetch_text(
                news.search_url(news.company_query(ticker, name), days=days),
                user_agent=USER_AGENT,
                timeout=self.timeout,
                attempts=2,
                backoff_s=1.0,
            )
            if text is not None:
                items = news.parse_rss(text)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps([item.to_dict() for item in items]), encoding="utf-8")
                return items
            self.failures += 1
        if path.is_file():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                return None
            return [Headline.from_dict(item) for item in raw if isinstance(item, dict)]
        return None


def provider_from_project(cache_dir: Path | None = None, *, offline: bool = False) -> NewsProvider:
    root = (cache_dir.parent if cache_dir is not None and cache_dir.name == "bars" else cache_dir) if cache_dir else None
    base = root if root is not None else Path(__file__).resolve().parents[3] / "cache"
    return NewsProvider(base / "news", offline=offline)
