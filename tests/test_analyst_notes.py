"""Analisis del validador (Claude Code) que se incluye en el veredicto del review."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from swing.cli import _analyst_notes

TODAY = dt.date(2026, 11, 13)


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "analisis_cierre.md"
    path.write_text(text, encoding="utf-8")
    return path


def test_sin_archivo_no_hay_analisis(tmp_path: Path) -> None:
    assert _analyst_notes(tmp_path / "no_existe.md", TODAY) == ""


def test_analisis_vigente_se_incluye(tmp_path: Path) -> None:
    path = _write(tmp_path, "Datos al: 2026-11-13\n\n**MU:** mantener con vigilancia.\n")
    notes = _analyst_notes(path, TODAY)
    assert "Datos analizados al 2026-11-13" in notes
    assert "MU" in notes


def test_analisis_de_otra_fecha_no_se_incluye_como_vigente(tmp_path: Path) -> None:
    path = _write(tmp_path, "Datos al: 2026-11-06\n\nviejo\n")
    notes = _analyst_notes(path, TODAY)
    assert "no incluido" in notes
    assert "viejo" not in notes


def test_sin_encabezado_o_con_fecha_invalida_no_se_incluye(tmp_path: Path) -> None:
    assert _analyst_notes(_write(tmp_path, "sin encabezado\n"), TODAY) == ""
    assert _analyst_notes(_write(tmp_path, "Datos al: ayer\n\ntexto\n"), TODAY) == ""


def test_encabezado_sin_cuerpo(tmp_path: Path) -> None:
    assert _analyst_notes(_write(tmp_path, "Datos al: 2026-11-13\n"), TODAY) == ""
