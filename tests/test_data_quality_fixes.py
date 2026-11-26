"""Correcciones de datos: flujo acumulado, estados atrasados, documentos, splits en cache y VIX."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

from swing.adapters.cache import BarsCache
from swing.adapters.data_yahoo import FetchRequest, YahooDataProvider
from swing.adapters.fundamentals import _merge_primary_document, _merge_quarterly
from swing.core.market_context import MarketInstrument, regime

DATES = [dt.date(2025, 12, 31), dt.date(2026, 3, 31), dt.date(2026, 6, 30), dt.date(2026, 9, 30)]


def _quarterly(ocf: list[float], capex: list[float]) -> SimpleNamespace:
    columns = pd.to_datetime(DATES)
    cashflow = pd.DataFrame(
        [ocf, [a - b for a, b in zip(ocf, capex, strict=True)]],
        index=["Operating Cash Flow", "Free Cash Flow"],
        columns=columns,
    )
    income = pd.DataFrame([[100.0] * 4, [20.0] * 4], index=["Total Revenue", "Operating Income"], columns=columns)
    return SimpleNamespace(quarterly_cashflow=cashflow, quarterly_financials=income, quarterly_balance_sheet=None)


def test_el_ultimo_trimestre_acumulado_se_separa() -> None:
    # Cifras reales de DXCM: la columna de septiembre trae nueve meses.
    ticker = _quarterly([294.0, 525.6, 269.2, 1120.4], [101.9, 76.6, 84.7, 214.2])
    merged: dict[str, object] = {"operatingCashflow": 1414.4}
    _merge_quarterly(ticker, merged)
    assert round(float(str(merged["_fcf_last_q"])), 1) == 272.7
    assert round(float(str(merged["_fcf_ttm"])), 1) == 1098.3


def test_trimestres_que_cuadran_no_se_tocan() -> None:
    ticker = _quarterly([100.0, 110.0, 120.0, 130.0], [10.0, 10.0, 10.0, 10.0])
    merged: dict[str, object] = {"operatingCashflow": 460.0}
    _merge_quarterly(ticker, merged)
    assert merged["_fcf_last_q"] == 120.0
    assert merged["_fcf_ttm"] == 420.0


def test_un_estado_atrasado_se_declara() -> None:
    ticker = _quarterly([100.0] * 4, [10.0] * 4)
    newer = dt.datetime(2026, 12, 31, tzinfo=dt.UTC).timestamp()
    merged: dict[str, object] = {"mostRecentQuarter": newer}
    _merge_quarterly(ticker, merged)
    assert "ATRASADO" in str(merged["_margin_basis"])


def test_un_8k_de_reexpresion_no_es_el_de_resultados() -> None:
    filing = {"type": "8-K", "date": dt.date(2026, 10, 28), "exhibits": {"EX-23.1": "https://x/c.htm", "EX-99.1": "https://x/r.htm"}}
    merged: dict[str, object] = {"_last_report_date": "2026-10-28"}
    _merge_primary_document(SimpleNamespace(sec_filings=[filing]), merged)
    assert "_last_report_url" not in merged


def test_un_6k_sin_exhibit_sirve_si_es_del_dia_del_reporte() -> None:
    filing = {"type": "6-K", "date": dt.date(2026, 11, 12), "exhibits": {"6-K": "https://x/6k.htm"}}
    merged: dict[str, object] = {"_last_report_date": "2026-11-12"}
    _merge_primary_document(SimpleNamespace(sec_filings=[filing]), merged)
    assert merged["_last_report_url"] == "https://x/6k.htm"


def test_un_split_rehace_la_historia_de_la_cache(tmp_path: Path) -> None:
    split_day = dt.date(2026, 11, 5)
    requests: list[FetchRequest] = []

    def fetcher(request: FetchRequest) -> pd.DataFrame:
        requests.append(request)
        days = [d.date() for d in pd.bdate_range(request.start, request.end)]
        # Antes del split se pide a 300; una vez ocurrido, Yahoo reexpresa todo a 100.
        price = 100.0 if request.end >= split_day else 300.0
        frame = pd.DataFrame(
            {"Open": price, "High": price, "Low": price, "Close": price, "Volume": 1000.0},
            index=pd.to_datetime(days),
        )
        return frame

    provider = YahooDataProvider(BarsCache(tmp_path / "bars"), bars_fetcher=fetcher)
    start = dt.date(2026, 11, 2)
    provider.daily_bars("SOXX", start=start, end=dt.date(2026, 11, 4))
    series = provider.daily_bars("SOXX", start=start, end=dt.date(2026, 11, 6))
    assert {bar.close for bar in series.bars} == {100.0}
    assert len(requests) == 3


def test_un_salto_grande_del_vix_no_es_dato_sospechoso() -> None:
    result = regime(
        (MarketInstrument(symbol="^VIX", label="VIX", price=28.3, chg_1m_pct=61.5, sma200=18.8),),
        vix_max=20.0,
        tnx_above_sma200_pct=10.0,
        dxy_above_sma200_pct=5.0,
        qqq_1m_max_pct=-8.0,
        vix_1m_min_pct=40.0,
        suspicious_1m_abs_pct=40.0,
        suspicious_sma_band=(0.5, 2.0),
        near_threshold_pp=1.0,
    )
    assert result.suspicious == ()
    assert "VIX 1M>=+40%" in result.signals
