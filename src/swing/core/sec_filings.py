"""Documentos de la SEC: lectura del listado de una empresa, alertas por tipo y documento de resultados.

Modulo **puro**: recibe el JSON de ``data.sec.gov/submissions/CIK##########.json`` ya descargado y devuelve
los documentos, las alertas clasificadas por gravedad y el 8-K/6-K de resultados mas cercano a una fecha.
La descarga y la cache viven en ``adapters/sec_edgar.py``.

La gravedad no decide ordenes: marca lo que el validador debe abrir. ``critica`` = puede romper la tesis o la
confianza en las cifras (aviso de atraso, reexpresion, quiebra); ``alta`` = cambio material (auditor, directivos,
exclusion de bolsa, deterioro, enmiendas); ``media`` = dilucion o deuda nueva; ``info`` = el resto con contenido.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

SEVERITY_ORDER = {"critica": 0, "alta": 1, "media": 2, "info": 3}

#: Items de un 8-K con su gravedad y lo que significan (Form 8-K, instrucciones de la SEC).
ITEMS_8K: Mapping[str, tuple[str, str]] = {
    "1.01": ("info", "acuerdo material"),
    "1.02": ("media", "termino de un acuerdo material"),
    "1.03": ("critica", "quiebra o administracion judicial"),
    "1.05": ("alta", "incidente de ciberseguridad material"),
    "2.01": ("info", "compra o venta de activos"),
    "2.02": ("info", "resultados"),
    "2.03": ("media", "obligacion financiera nueva (deuda o arriendo)"),
    "2.04": ("alta", "aceleracion de una obligacion"),
    "2.05": ("media", "costos de salida o reestructuracion"),
    "2.06": ("alta", "deterioro material de activos"),
    "3.01": ("alta", "aviso de exclusion de bolsa o incumplimiento de listado"),
    "3.02": ("media", "venta de acciones no registrada (dilucion)"),
    "3.03": ("media", "cambio en derechos de los accionistas"),
    "4.01": ("alta", "cambio de auditor"),
    "4.02": ("critica", "los estados financieros previos no son confiables (reexpresion)"),
    "5.01": ("alta", "cambio de control"),
    "5.02": ("alta", "salida o nombramiento de directores o ejecutivos"),
    "5.03": ("info", "cambio de estatutos"),
    "5.07": ("info", "votacion de accionistas"),
    "7.01": ("info", "divulgacion Reg FD"),
    "8.01": ("info", "otro hecho"),
}

#: Formularios que alertan por si solos.
FORMS: Mapping[str, tuple[str, str]] = {
    "NT 10-Q": ("critica", "aviso de atraso del informe trimestral"),
    "NT 10-K": ("critica", "aviso de atraso del informe anual"),
    "NT 20-F": ("critica", "aviso de atraso del informe anual (extranjero)"),
    "10-Q/A": ("alta", "enmienda del informe trimestral"),
    "10-K/A": ("alta", "enmienda del informe anual"),
    "20-F/A": ("alta", "enmienda del informe anual (extranjero)"),
    "8-K/A": ("info", "enmienda de un 8-K"),
    "S-1": ("media", "registro de oferta de acciones (posible dilucion)"),
    "S-3": ("media", "registro de oferta o reventa de valores (posible dilucion)"),
    "S-3ASR": ("media", "registro automatico de oferta de valores (posible dilucion)"),
    "424B5": ("media", "prospecto de colocacion (oferta en curso)"),
    "424B3": ("media", "prospecto de reventa"),
    "SC 13D": ("info", "accionista con mas de 5 % con intencion activa"),
    "SCHEDULE 13D": ("info", "accionista con mas de 5 % con intencion activa"),
    "25-NSE": ("alta", "retiro de la cotizacion"),
    "15-12B": ("alta", "baja del registro de la SEC"),
}

#: Formularios que no alertan (insiders: ya los trae Finviz; o meramente administrativos).
IGNORED = frozenset({"3", "4", "5", "144", "3/A", "4/A", "5/A", "SC 13G", "SC 13G/A", "SCHEDULE 13G", "SCHEDULE 13G/A"})

#: Formularios de informe periodico (para el documento de resultados y la revision de continuidad).
PERIODIC = frozenset({"10-Q", "10-K", "20-F", "40-F"})

#: Frase de advertencia de continuidad (going concern) en un informe periodico.
GOING_CONCERN = re.compile(
    r"substantial\s+doubt[^.]{0,200}?(ability\s+to\s+continue\s+as\s+a\s+going\s+concern)", re.IGNORECASE
)
#: Negaciones habituales ("no existe duda sustancial", "se alivio la duda"): no cuentan como advertencia.
_GOING_CONCERN_NEGATED = re.compile(
    r"(alleviat|no\s+substantial\s+doubt|not\s+raise\s+substantial\s+doubt|does\s+not\s+believe)", re.IGNORECASE
)


@dataclass(frozen=True, slots=True)
class Filing:
    """Un documento del listado de la SEC."""

    form: str
    filed: dt.date
    accession: str
    primary_document: str
    items: tuple[str, ...] = ()
    report_date: dt.date | None = None
    description: str = ""

    def url(self, cik: int) -> str:
        """Documento principal en el archivo de EDGAR."""
        folder = self.accession.replace("-", "")
        return f"https://www.sec.gov/Archives/edgar/data/{cik}/{folder}/{self.primary_document}"

    def index_url(self, cik: int) -> str:
        folder = self.accession.replace("-", "")
        return f"https://www.sec.gov/Archives/edgar/data/{cik}/{folder}/"


@dataclass(frozen=True, slots=True)
class Alert:
    """Un documento que el validador debe mirar, con su gravedad y su significado."""

    ticker: str
    filing: Filing
    severity: str
    meaning: str
    url: str

    def to_dict(self) -> dict[str, object]:
        return {
            "ticker": self.ticker,
            "form": self.filing.form,
            "filed": self.filing.filed.isoformat(),
            "items": list(self.filing.items),
            "severity": self.severity,
            "meaning": self.meaning,
            "url": self.url,
            "accession": self.filing.accession,
        }


def _date(value: object) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


def parse_submissions(data: Mapping[str, object]) -> list[Filing]:
    """Documentos recientes del JSON de ``submissions`` (columnas paralelas en ``filings.recent``)."""
    filings_raw = data.get("filings")
    recent = filings_raw.get("recent") if isinstance(filings_raw, Mapping) else None
    if not isinstance(recent, Mapping):
        return []

    def column(name: str) -> list[object]:
        value = recent.get(name)
        return list(value) if isinstance(value, list) else []

    forms = column("form")
    filed = column("filingDate")
    accession = column("accessionNumber")
    primary = column("primaryDocument")
    items = column("items")
    report = column("reportDate")
    description = column("primaryDocDescription")
    out: list[Filing] = []
    for index, form in enumerate(forms):
        day = _date(filed[index] if index < len(filed) else None)
        acc = str(accession[index]) if index < len(accession) else ""
        if day is None or not acc:
            continue
        raw_items = str(items[index]) if index < len(items) and items[index] else ""
        out.append(
            Filing(
                form=str(form).strip(),
                filed=day,
                accession=acc,
                primary_document=str(primary[index]) if index < len(primary) else "",
                items=tuple(part.strip() for part in raw_items.split(",") if part.strip()),
                report_date=_date(report[index] if index < len(report) else None),
                description=str(description[index]) if index < len(description) and description[index] else "",
            )
        )
    out.sort(key=lambda f: (f.filed, f.accession), reverse=True)
    return out


def classify(filing: Filing) -> tuple[str, str] | None:
    """``(gravedad, significado)`` del documento, o ``None`` si no alerta."""
    form = filing.form.upper()
    if form in IGNORED:
        return None
    if form in FORMS:
        return FORMS[form]
    if form in {"8-K", "8-K12B"}:
        found = [ITEMS_8K[item] for item in filing.items if item in ITEMS_8K]
        if not found:
            return ("info", "8-K sin item reconocido")
        severity = min((sev for sev, _ in found), key=lambda s: SEVERITY_ORDER[s])
        meaning = "; ".join(dict.fromkeys(text for _, text in found))
        return (severity, meaning)
    if form == "6-K":
        return ("info", "informe de emisor extranjero (6-K)")
    if form in PERIODIC:
        return ("info", f"informe periodico ({form})")
    return None


def alerts(
    ticker: str,
    cik: int,
    filings: Iterable[Filing],
    *,
    since: dt.date,
    min_severity: str = "info",
) -> list[Alert]:
    """Alertas de los documentos presentados desde ``since`` (inclusive), de la mas grave a la menos."""
    limit = SEVERITY_ORDER[min_severity]
    out: list[Alert] = []
    for filing in filings:
        if filing.filed < since:
            continue
        found = classify(filing)
        if found is None or SEVERITY_ORDER[found[0]] > limit:
            continue
        out.append(Alert(ticker=ticker, filing=filing, severity=found[0], meaning=found[1], url=filing.url(cik)))
    out.sort(key=lambda a: (SEVERITY_ORDER[a.severity], -a.filing.filed.toordinal()))
    return out


def earnings_filing(filings: Sequence[Filing], report_day: dt.date | None, *, window_days: int = 4) -> Filing | None:
    """8-K con item 2.02 (o 6-K) presentado cerca de la fecha de resultados; sin fecha, el 8-K 2.02 mas nuevo."""
    candidates: list[tuple[int, int, Filing]] = []
    for filing in filings:
        form = filing.form.upper()
        is_results = (form == "8-K" and "2.02" in filing.items) or form == "6-K"
        if not is_results:
            continue
        if report_day is None:
            if form == "8-K":
                return filing
            continue
        delta = abs((filing.filed - report_day).days)
        if delta <= window_days:
            candidates.append((0 if form == "8-K" else 1, delta, filing))
    if not candidates:
        return None
    return min(candidates, key=lambda item: (item[0], item[1]))[2]


def latest_periodic(filings: Sequence[Filing]) -> Filing | None:
    """Ultimo 10-Q/10-K/20-F/40-F (el documento donde aparece una advertencia de continuidad)."""
    for filing in filings:
        if filing.form.upper() in PERIODIC:
            return filing
    return None


def exhibit_name(names: Sequence[str]) -> str | None:
    """El anexo 99.1 (comunicado de resultados) entre los archivos de la carpeta de un documento."""
    pattern = re.compile(r"(ex[-_]?99[-_.]?0?1|ex991|exhibit991|ex-99\.1|99-?1)", re.IGNORECASE)
    for name in names:
        lower = name.lower()
        if lower.endswith((".htm", ".html", ".txt")) and pattern.search(lower):
            return name
    for name in names:
        lower = name.lower()
        if lower.endswith((".htm", ".html")) and "ex99" in lower:
            return name
    return None


def going_concern(text: str) -> bool:
    """``True`` si el informe advierte duda sustancial sobre la continuidad (y no la niega)."""
    for match in GOING_CONCERN.finditer(text):
        start = max(0, match.start() - 160)
        context = text[start : match.end() + 40]
        if not _GOING_CONCERN_NEGATED.search(context):
            return True
    return False


def strip_html(html: str) -> str:
    """Texto plano aproximado de un documento HTML de EDGAR (para buscar frases)."""
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = re.sub(r"&nbsp;|&#160;", " ", text)
    text = re.sub(r"&amp;", "&", text)
    text = re.sub(r"&#8217;|&rsquo;", "'", text)
    return re.sub(r"\s+", " ", text)


def blocking(alert_list: Iterable[Alert]) -> list[Alert]:
    """Alertas que impiden proponer una compra: criticas y altas (salvo nombramientos 5.02 solos)."""
    out: list[Alert] = []
    for alert in alert_list:
        if alert.severity == "critica":
            out.append(alert)
        elif alert.severity == "alta":
            only_routine = alert.filing.form.upper() == "8-K" and set(alert.filing.items) <= _ROUTINE_8K
            if not only_routine:
                out.append(alert)
    return out


#: Items de 8-K que, solos, no bloquean una compra (nombramientos, votaciones, comunicados, anexos).
_ROUTINE_8K = frozenset({"5.02", "9.01", "7.01", "8.01", "5.03", "5.07"})
