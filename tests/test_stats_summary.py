"""Resumen compacto del stats y aviso de margen cerca del umbral."""

from __future__ import annotations

from swing.core.stats import MARGIN_NEAR_BPS, render_stats_summary
from tests.test_stats_core import _report, _row


def test_el_resumen_es_corto_y_lista_los_documentos() -> None:
    report = _report((_row("AAA"),))
    text = render_stats_summary(report)
    assert text.startswith("# Resumen del stats")
    assert "## Documentos primarios del ultimo reporte" in text
    assert "| AAA |" in text
    assert len(text) < 20_000


def test_umbral_de_aviso_de_margen() -> None:
    assert MARGIN_NEAR_BPS == -250.0
