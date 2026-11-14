"""``parallel_map``: orden estable, errores propagados y modo secuencial."""

from __future__ import annotations

import time

import pytest

from swing.adapters.parallel import default_workers, parallel_map


def test_conserva_el_orden_aunque_terminen_desordenados() -> None:
    def slow_first(n: int) -> int:
        time.sleep(0.05 if n == 0 else 0.0)
        return n * 2

    assert parallel_map(slow_first, range(6), workers=4) == [0, 2, 4, 6, 8, 10]


def test_una_excepcion_se_propaga() -> None:
    def boom(n: int) -> int:
        if n == 2:
            raise ValueError("x")
        return n

    with pytest.raises(ValueError):
        parallel_map(boom, range(4), workers=3)


def test_con_un_hilo_es_secuencial() -> None:
    seen: list[int] = []
    parallel_map(seen.append, range(3), workers=1)
    assert seen == [0, 1, 2]


def test_workers_por_entorno(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SWING_MAX_WORKERS", "8")
    assert default_workers() == 8
    monkeypatch.setenv("SWING_MAX_WORKERS", "999")
    assert default_workers() == 16
    monkeypatch.setenv("SWING_MAX_WORKERS", "abc")
    assert default_workers() == 4
