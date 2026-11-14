"""Descarga con reintentos de las fuentes tipo pagina."""

from __future__ import annotations

import urllib.error
from types import TracebackType

import pytest

from swing.adapters import http


class _Response:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *exc: type[BaseException] | BaseException | TracebackType | None) -> None:
        return None

    def read(self) -> bytes:
        return self._body


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://x", code, "err", {}, None)  # type: ignore[arg-type]


def _run(monkeypatch: pytest.MonkeyPatch, outcomes: list[object]) -> tuple[str | None, list[float]]:
    calls = iter(outcomes)
    sleeps: list[float] = []

    def fake_urlopen(*_: object, **__: object) -> _Response:
        outcome = next(calls)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome  # type: ignore[return-value]

    monkeypatch.setattr(http.urllib.request, "urlopen", fake_urlopen)
    result = http.fetch_text("https://x", user_agent="t", timeout=1.0, sleep=sleeps.append)
    return result, sleeps


def test_reintenta_un_429_y_luego_responde(monkeypatch: pytest.MonkeyPatch) -> None:
    result, sleeps = _run(monkeypatch, [_http_error(429), _Response(b"ok")])
    assert result == "ok"
    assert sleeps == [1.0]


def test_un_403_no_se_reintenta(monkeypatch: pytest.MonkeyPatch) -> None:
    result, sleeps = _run(monkeypatch, [_http_error(403)])
    assert result is None
    assert sleeps == []


def test_agota_los_intentos_y_devuelve_none(monkeypatch: pytest.MonkeyPatch) -> None:
    result, sleeps = _run(monkeypatch, [urllib.error.URLError("x")] * 3)
    assert result is None
    assert sleeps == [1.0, 2.0]
