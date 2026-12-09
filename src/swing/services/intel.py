"""Recoleccion de las fuentes automaticas por ticker: SEC (primaria), titulares (secundaria) y tesis.

Todo es best effort: una fuente caida deja la nota en ``notes`` y el resto sigue. Las consultas a la SEC van
espaciadas (limite de 10 por segundo) y cacheadas; los titulares, en paralelo con pocos hilos.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from swing.adapters.news import NewsProvider
from swing.adapters.parallel import parallel_map
from swing.adapters.sec_edgar import SecEdgarProvider
from swing.core import news as news_core
from swing.core import sec_filings
from swing.core.models import IntelConfig
from swing.core.thesis import ThesisSpec, evaluate


def _sec_symbol(ticker: str) -> str:
    """``BRK.B`` / ``BRK-B`` -> como lo lista la SEC; sin sufijo de bolsa de XTB (``.US``)."""
    base = ticker.upper()
    for suffix in (".US", ".UK", ".DE"):
        if base.endswith(suffix):
            base = base[: -len(suffix)]
    return base


def sec_info(
    sec: SecEdgarProvider,
    ticker: str,
    *,
    since: dt.date,
    min_severity: str,
    report_day: dt.date | None,
    going_concern: bool,
) -> dict[str, Any]:
    """Alertas, documento de resultados, ultimo periodico y continuidad de un ticker (vacio si no esta en EDGAR)."""
    found = sec.filings(_sec_symbol(ticker))
    if found is None:
        return {"cik": None}
    cik, filings = found
    alerts = sec_filings.alerts(ticker, cik, filings, since=since, min_severity=min_severity)
    blocking = {a.filing.accession for a in sec_filings.blocking(alerts)}
    info: dict[str, Any] = {
        "cik": cik,
        "alerts": [{**a.to_dict(), "blocking": a.filing.accession in blocking} for a in alerts],
    }
    results = sec_filings.earnings_filing(filings, report_day)
    if results is not None:
        info["earnings_doc"] = {
            "form": f"{results.form} 2.02" if results.form == "8-K" else results.form,
            "filed": results.filed.isoformat(),
            "url": sec.exhibit_url(cik, results),
        }
    periodic = sec_filings.latest_periodic(filings)
    if periodic is not None:
        info["periodic"] = {
            "form": periodic.form,
            "filed": periodic.filed.isoformat(),
            "report_date": periodic.report_date.isoformat() if periodic.report_date else None,
            "url": periodic.url(cik),
        }
        if going_concern:
            info["going_concern"] = sec.going_concern(cik, periodic)
    return info


def _report_day(fields: Mapping[str, object]) -> dt.date | None:
    raw = fields.get("last_report_date")
    try:
        return dt.date.fromisoformat(str(raw)[:10]) if raw else None
    except ValueError:
        return None


def collect(
    tickers: Sequence[str],
    fields: Mapping[str, Mapping[str, object]],
    names: Mapping[str, str | None],
    cfg: IntelConfig,
    *,
    sec: SecEdgarProvider | None,
    news: NewsProvider | None,
    today: dt.date,
    theses: Mapping[str, ThesisSpec] | None = None,
    instruments: Collection[str] = (),
) -> dict[str, Any]:
    """El paquete ``intel`` de la cartera (ver ``core.intel``)."""
    since = today - dt.timedelta(days=cfg.sec_lookback_days)
    out: dict[str, Any] = {"date": today.isoformat(), "since": since.isoformat(), "notes": [], "tickers": {}}
    per: dict[str, dict[str, Any]] = {t: {} for t in tickers}
    if sec is not None:
        before = sec.failures
        for ticker in tickers:
            if ticker in instruments:
                continue
            try:
                per[ticker].update(
                    sec_info(
                        sec,
                        ticker,
                        since=since,
                        min_severity=cfg.sec_min_severity,
                        report_day=_report_day(fields.get(ticker, {})),
                        going_concern=cfg.going_concern_check,
                    )
                )
            except (OSError, ValueError, KeyError) as exc:  # un ticker raro no tumba al resto
                out["notes"].append(f"SEC {ticker}: {type(exc).__name__}")
        out["sec_ok"] = sec.failures == before
    else:
        out["sec_ok"] = False
    if news is not None and cfg.news_enabled and cfg.news_max_items > 0:
        limit_from = dt.datetime.combine(today - dt.timedelta(days=cfg.news_days), dt.time())

        def fetch(ticker: str) -> list[dict[str, object]]:
            raw = news.headlines(ticker, names.get(ticker), days=cfg.news_days)
            if raw is None:
                return []
            return [h.to_dict() for h in news_core.select(raw, limit=cfg.news_max_items, since=limit_from, about=(ticker, names.get(ticker)))]

        before_news = news.failures
        wanted = [t for t in tickers if t not in instruments]
        for ticker, heads in zip(wanted, parallel_map(fetch, wanted, workers=3), strict=True):
            per[ticker]["news"] = heads
        out["news_ok"] = news.failures == before_news
    else:
        out["news_ok"] = False
    for ticker in tickers:
        spec = (theses or {}).get(ticker) or ThesisSpec(ticker=ticker)
        info = per[ticker]
        status = evaluate(
            spec,
            fields.get(ticker, {}),
            cfg.thesis,
            sec_alerts=info.get("alerts") or [],
            going_concern=info.get("going_concern"),
            instrument=ticker in instruments,
        )
        info["thesis"] = status.to_dict()
        out["tickers"][ticker] = info
    return out
