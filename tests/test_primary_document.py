"""Seleccion del documento primario del ultimo reporte de resultados."""

from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

from swing.adapters.fundamentals import _merge_primary_document


def _ticker(*filings: dict[str, object]) -> SimpleNamespace:
    return SimpleNamespace(sec_filings=list(filings))


def _filing(form: str, day: str, url: str, key: str | None = None) -> dict[str, object]:
    return {
        "type": form,
        "date": dt.date.fromisoformat(day),
        "exhibits": {key or ("EX-99.1" if form != "10-Q" else "10-Q"): url},
    }


def test_ignora_un_8k_que_no_es_el_de_resultados() -> None:
    # MU: el 8-K mas nuevo (5-nov) es la salida de una directora; los resultados fueron el 30-sep.
    ticker = _ticker(
        _filing("8-K", "2026-11-05", "https://x/board.htm"),
        _filing("8-K", "2026-09-30", "https://x/results.htm"),
    )
    merged: dict[str, object] = {"_last_report_date": "2026-09-30"}
    _merge_primary_document(ticker, merged)
    assert merged["_last_report_url"] == "https://x/results.htm"
    assert merged["_last_report_type"] == "8-K"


def test_sin_coincidencia_no_enlaza_nada() -> None:
    # NVDA: solo hay un 8-K de noviembre (cambio de CEO) y los resultados fueron el 26-ago.
    ticker = _ticker(_filing("8-K", "2026-11-12", "https://x/ceo.htm"))
    merged: dict[str, object] = {"_last_report_date": "2026-08-26"}
    _merge_primary_document(ticker, merged)
    assert "_last_report_url" not in merged


def test_prefiere_el_8k_de_resultados_al_10q() -> None:
    ticker = _ticker(
        _filing("10-Q", "2026-10-30", "https://x/10q.htm"),
        _filing("8-K", "2026-10-29", "https://x/ex991.htm"),
    )
    merged: dict[str, object] = {"_last_report_date": "2026-10-29"}
    _merge_primary_document(ticker, merged)
    assert merged["_last_report_url"] == "https://x/ex991.htm"


def test_usa_el_10q_si_no_hay_8k_de_resultados() -> None:
    ticker = _ticker(_filing("10-Q", "2026-11-04", "https://x/10q.htm"))
    merged: dict[str, object] = {"_last_report_date": "2026-11-04"}
    _merge_primary_document(ticker, merged)
    assert merged["_last_report_type"] == "10-Q"


def test_sin_fecha_de_reporte_conserva_el_criterio_anterior() -> None:
    ticker = _ticker(_filing("8-K", "2026-11-12", "https://x/last.htm"))
    merged: dict[str, object] = {}
    _merge_primary_document(ticker, merged)
    assert merged["_last_report_url"] == "https://x/last.htm"
    assert merged["_last_report_date"] == "2026-11-12"
