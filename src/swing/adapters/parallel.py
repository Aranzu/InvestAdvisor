"""Ejecucion en paralelo, ordenada y acotada, de descargas independientes (velas, fundamentales).

Los hilos solo esperan red; el orden de salida es el de entrada, para que el resultado no dependa
de quien termine primero. ``SWING_MAX_WORKERS`` fija los hilos (por defecto 4; 1 = secuencial): pocos,
porque Yahoo responde 429 si se le pide demasiado de golpe.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from typing import TypeVar

T = TypeVar("T")
R = TypeVar("R")

DEFAULT_WORKERS = 4


def default_workers() -> int:
    raw = os.environ.get("SWING_MAX_WORKERS", "")
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_WORKERS
    return max(1, min(value, 16))


def parallel_map(func: Callable[[T], R], items: Iterable[T], *, workers: int | None = None) -> list[R]:
    """``[func(x) for x in items]`` en hilos, conservando el orden. Una excepcion se propaga."""
    values = list(items)
    count = workers if workers is not None else default_workers()
    if count <= 1 or len(values) <= 1:
        return [func(item) for item in values]
    with ThreadPoolExecutor(max_workers=min(count, len(values))) as pool:
        return list(pool.map(func, values))
