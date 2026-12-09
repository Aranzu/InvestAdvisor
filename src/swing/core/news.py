"""Titulares de prensa por empresa (fuente SECUNDARIA): lectura del RSS de Google News, sin red.

Google News agrega Reuters, Bloomberg, CNBC, WSJ, Barron's y otros; el RSS trae el titular, el medio y la
fecha, no el articulo. Sirve para que el validador sepa *que* mirar; una cifra de un titular nunca basta
para vender (hace falta el documento primario).
"""

from __future__ import annotations

import datetime as dt
import email.utils
import re
import urllib.parse
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass

#: Medios de mayor calidad: se listan primero (el resto igual cuenta).
PREFERRED_SOURCES = (
    "Reuters",
    "Bloomberg",
    "The Wall Street Journal",
    "Financial Times",
    "CNBC",
    "Barron's",
    "MarketWatch",
    "Associated Press",
    "AP News",
    "The Information",
    "Nikkei Asia",
    "Business Wire",
    "PR Newswire",
    "GlobeNewswire",
)

#: Titulares de relleno (listas, "deberias comprar", promociones): se descartan.
_NOISE = re.compile(
    r"(should you buy|is it time to|stocks? to buy|best stocks?|top \d+ stocks?|millionaire|could make you|"
    r"prediction:|forget |better buy|motley fool|zacks rank|hedge funds? (are|is) |here's why|what to know|"
    r"unusual options|stock price today|stock price, news|quote & history|investment in .{0,90} could be worth|"
    r"price target raised by|shares sold by|shares bought by|position in )",
    re.IGNORECASE,
)

#: Palabras que marcan un hecho que el validador debe confirmar en fuente primaria.
MATERIAL = re.compile(
    r"(sec |subpoena|investigat|lawsuit|class action|fraud|restat|delay|late filing|resign|steps down|ceo |cfo |"
    r"guidance|cuts? forecast|raises? forecast|downgrad|upgrad|acquisi|merger|buyout|recall|probe|antitrust|"
    r"export|tariff|ban|default|bankrupt|offering|convertible|dilut|split|buyback|dividend|layoff|strike|outage|"
    r"material weakness|going concern|short seller|short report)",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class Headline:
    title: str
    source: str
    published: dt.datetime | None
    url: str

    @property
    def material(self) -> bool:
        return bool(MATERIAL.search(self.title))

    def to_dict(self) -> dict[str, object]:
        return {
            "title": self.title,
            "source": self.source,
            "published": self.published.isoformat(timespec="minutes") if self.published else None,
            "url": self.url,
            "material": self.material,
        }

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> Headline:
        raw = data.get("published")
        try:
            published = dt.datetime.fromisoformat(str(raw)) if raw else None
        except ValueError:
            published = None
        return cls(
            title=str(data.get("title") or ""),
            source=str(data.get("source") or ""),
            published=published,
            url=str(data.get("url") or ""),
        )


def search_url(query: str, *, days: int) -> str:
    """URL del RSS de Google News para ``query`` en los ultimos ``days`` dias (ingles, EE. UU.)."""
    q = urllib.parse.quote(f"{query} when:{days}d")
    return f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"


_SUFFIXES = re.compile(
    r"[,.]?\s+(inc|incorporated|corp|corporation|co|company|ltd|limited|plc|holdings?|group|n\.?v|s\.?a|se|ag|"
    r"class [a-c]|the)\.?$",
    re.IGNORECASE,
)


def short_name(name: str | None) -> str:
    """Nombre de la empresa sin sufijos societarios (``NVIDIA Corporation`` -> ``NVIDIA``)."""
    clean = (name or "").strip()
    for _ in range(3):
        clean = _SUFFIXES.sub("", clean).strip(" ,.")
    return clean


#: Primeras palabras demasiado comunes para identificar a una empresa por si solas.
_GENERIC_WORDS = frozenset(
    {"the", "first", "american", "general", "united", "national", "international", "global", "new", "advanced"}
)


def mentions(title: str, ticker: str, name: str | None) -> bool:
    """El titular nombra a la empresa: su nombre corto, su primera palabra distintiva o el ticker (en mayusculas).

    Google News devuelve tambien notas de mercado o de otra empresa que solo citan el nombre en el cuerpo;
    sin la empresa en el titulo no sirven para juzgar la posicion.
    """
    lowered = title.lower()
    clean = short_name(name)
    if clean and clean.lower() in lowered:
        return True
    words = [w for w in re.split(r"[^A-Za-z0-9&']+", clean) if w]
    if words and len(words[0]) >= 3 and words[0].lower() not in _GENERIC_WORDS:
        if re.search(rf"(?<![a-z0-9]){re.escape(words[0].lower())}(?![a-z0-9])", lowered):
            return True
    symbol = ticker.split(".")[0].upper()
    return bool(re.search(rf"(?<![A-Za-z0-9]){re.escape(symbol)}(?![A-Za-z0-9])", title))


def company_query(ticker: str, name: str | None) -> str:
    """Consulta: el nombre corto de la empresa entre comillas y el ticker (evita homonimos)."""
    clean = short_name(name)
    if clean and clean.upper() != ticker.upper():
        return f'"{clean}" OR "{ticker} stock"'
    return f'"{ticker} stock" OR "{ticker} shares"'


def parse_rss(text: str) -> list[Headline]:
    """Titulares del RSS (titulo sin el medio, medio, fecha UTC y enlace)."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return []
    out: list[Headline] = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        source_el = item.find("source")
        source = (source_el.text or "").strip() if source_el is not None and source_el.text else ""
        if source and title.endswith(f" - {source}"):
            title = title[: -len(source) - 3].strip()
        raw_date = item.findtext("pubDate")
        published: dt.datetime | None = None
        if raw_date:
            try:
                parsed = email.utils.parsedate_to_datetime(raw_date)
                published = parsed.astimezone(dt.UTC).replace(tzinfo=None) if parsed.tzinfo else parsed
            except (TypeError, ValueError):
                published = None
        link = (item.findtext("link") or "").strip()
        if title:
            out.append(Headline(title=title, source=source, published=published, url=link))
    return out


def _key(title: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", title.lower())[:70]


def select(
    headlines: Sequence[Headline],
    *,
    limit: int,
    since: dt.datetime | None = None,
    about: tuple[str, str | None] | None = None,
) -> list[Headline]:
    """Los ``limit`` titulares utiles: sin relleno ni duplicados; primero los materiales y los medios preferidos.

    Con ``about=(ticker, nombre)`` se descartan los titulares que no nombran a la empresa (ver ``mentions``).
    """
    seen: set[str] = set()
    kept: list[Headline] = []
    for item in headlines:
        if _NOISE.search(item.title):
            continue
        if about is not None and not mentions(item.title, *about):
            continue
        if since is not None and item.published is not None and item.published < since:
            continue
        key = _key(item.title)
        if key in seen:
            continue
        seen.add(key)
        kept.append(item)

    def rank(item: Headline) -> tuple[int, int, float]:
        preferred = 0 if any(item.source.startswith(s) for s in PREFERRED_SOURCES) else 1
        stamp = -(item.published.timestamp()) if item.published else 0.0
        return (0 if item.material else 1, preferred, stamp)

    return sorted(kept, key=rank)[:limit]
