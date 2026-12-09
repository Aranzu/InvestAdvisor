"""Backtest de las reglas de SALIDA de la estrategia v11 (stop duro, break-even, asegurar ganancia, Chandelier).

Funcion pura (numpy, sin disco ni red). Mide una sola cosa: dado un conjunto de entradas **neutrales**
(una por ticker cada ``step`` ruedas), que pasa con cada variante de las reglas de salida. No evalua la seleccion
(F-Score, momentum): para eso hacen falta fundamentales con su fecha original.

Fidelidad: el stop de cada rueda sale de ``v11.protective_stop``, la misma funcion que usa ``review``. Convenciones:

- Senal al cierre de la rueda ``i0``; entrada a la **apertura** de la rueda siguiente (``entry`` = ``anchor``).
- Cada cierre se evalua el stop; si el cierre queda en o bajo el stop, se vende a la **apertura siguiente** (R10),
  asi que los gaps cuentan en contra.
- Sin costos ni impuestos. Despues de la salida el capital queda en caja sin rendir (por eso se reporta tambien
  el retorno por rueda en mercado).

Limites que el informe declara: el universo son los constituyentes **actuales** del S&P 500 (sesgo de
supervivencia: sube todos los niveles, pero afecta menos a las diferencias entre variantes, que se miden sobre
las mismas entradas) y las entradas se solapan en el tiempo (el intervalo de confianza remuestrea por mes).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from swing.core.models import V11Config
from swing.core.v11 import hard_stop_pct, protective_stop

#: Umbral en R que el precio no alcanza: desactiva un escalon de la proteccion.
UNREACHABLE_R = 100.0

#: Variantes de las reglas de salida (cambios sobre ``config/v11.yaml``). ``sin_stop`` es mantener sin stop.
_THREE_ATR: dict[str, Any] = {"hard_stop_atr_mult": 3.0, "trailing_atr_mult": 3.0}

PRESETS: dict[str, dict[str, Any]] = {
    "sin_stop": {},
    "solo_stop_inicial": {
        **_THREE_ATR,
        "breakeven_r": None,
        "lock_start_r": None,
        "lock_fraction": 0.0,
        "trailing_start_r": UNREACHABLE_R,
        "chandelier_high": "high_20",
    },
    "original_v11": {
        **_THREE_ATR,
        "breakeven_r": 1.5,
        "lock_start_r": None,
        "lock_fraction": 0.0,
        "trailing_start_r": 1.5,
        "chandelier_high": "high_20",
    },
    "actual": {
        **_THREE_ATR,
        "breakeven_r": 0.5,
        "lock_start_r": 1.0,
        "lock_fraction": 0.5,
        "trailing_start_r": 1.0,
        "chandelier_high": "high_20",
    },
    "moderada": {
        **_THREE_ATR,
        "breakeven_r": 0.67,
        "lock_start_r": 1.0,
        "lock_fraction": 0.33,
        "trailing_start_r": 1.0,
        "chandelier_high": "since_anchor",
    },
    "amplia": {
        **_THREE_ATR,
        "breakeven_r": 1.0,
        "lock_start_r": 1.5,
        "lock_fraction": 0.33,
        "trailing_start_r": 1.0,
        "chandelier_high": "since_anchor",
    },
    # Regla adoptada el 2026-11-16 tras el backtest: stop y Chandelier de 5 x ATR desde +1R, sin escalera.
    "adoptada": {
        "hard_stop_atr_mult": 5.0,
        "trailing_atr_mult": 5.0,
        "breakeven_r": None,
        "lock_start_r": None,
        "lock_fraction": 0.0,
        "trailing_start_r": 1.0,
        "chandelier_high": "high_20",
    },
}

#: Salida por stop: la ``stop_source`` se agrupa en estas categorias para el informe.
EXIT_HORIZON = 0
EXIT_INITIAL = 1
EXIT_PROTECTIVE = 2
EXIT_OVERLAY = 3

AFTER_SESSIONS = 40
"""Ruedas despues de la salida con las que se mide si la salida fue prematura."""

PREMATURE_UPSIDE = 0.10
"""Una salida sin perdida es prematura si el precio sube otro 10 % en las ``AFTER_SESSIONS`` siguientes."""

MIN_HISTORY = 260
"""Ruedas previas a la senal (la SMA200 y el ATR necesitan historia)."""

GLITCH_DAILY_MOVE = 0.45
"""Un salto diario mayor se trata como dato defectuoso (split sin ajustar) y excluye la entrada."""


@dataclass(frozen=True, slots=True)
class Overlay:
    """Reglas de salida adicionales para posiciones que **no despegan** (el Chandelier solo actua desde +1R).

    Todas se evaluan al cierre y, si se cumplen, se vende a la apertura siguiente. ``min_held`` evita salir en las primeras ruedas.
    """

    time_stop_sessions: int | None = None
    """Tras N ruedas, sale si el retorno acumulado sobre la entrada es menor que ``time_stop_min_ret``."""
    time_stop_min_ret: float = 0.0
    sma_exit: str | None = None
    """``"sma50"`` o ``"sma200"``: sale si el cierre queda bajo esa media ``sma_confirm`` cierres seguidos."""
    sma_confirm: int = 1
    donchian: int | None = None
    """10 o 20: sale si el cierre queda bajo el minimo de las ``donchian`` ruedas previas (canal de las Tortugas)."""
    tighten_after: int | None = None
    """Tras N ruedas con el cierre bajo la entrada, el stop pasa a ``high_20 - tighten_mult x ATR``."""
    tighten_mult: float = 3.0
    min_held: int = 20


#: Variantes con reglas extra: la configuracion base es la de ``adoptada`` y se suma el ``Overlay``.
OVERLAYS: dict[str, Overlay] = {
    "t60_0": Overlay(time_stop_sessions=60, time_stop_min_ret=0.0),
    "t60_5": Overlay(time_stop_sessions=60, time_stop_min_ret=0.05),
    "t90_5": Overlay(time_stop_sessions=90, time_stop_min_ret=0.05),
    "sma50_1": Overlay(sma_exit="sma50", sma_confirm=1),
    "sma50_2": Overlay(sma_exit="sma50", sma_confirm=2),
    "sma200_1": Overlay(sma_exit="sma200", sma_confirm=1),
    "don10": Overlay(donchian=10),
    "don20": Overlay(donchian=20),
    "apretar_40": Overlay(tighten_after=40, tighten_mult=3.0),
    "combo_t60_don20": Overlay(time_stop_sessions=60, time_stop_min_ret=0.05, donchian=20),
}

for _name in OVERLAYS:
    PRESETS[_name] = dict(PRESETS["adoptada"])


def variant_config(base: V11Config, name: str) -> V11Config:
    """``base`` con los cambios de la variante ``name``."""
    return base.model_copy(update=PRESETS[name])


@dataclass(frozen=True, slots=True)
class Bars:
    """Velas diarias de un ticker como arreglos alineados (``atr`` y ``high_20`` ya calculados)."""

    ticker: str
    dates: np.ndarray  # ordinales de fecha (int64)
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    atr: np.ndarray
    high_20: np.ndarray
    sma200: np.ndarray
    sma50: np.ndarray | None = None
    low_10: np.ndarray | None = None
    low_20: np.ndarray | None = None
    eligible: np.ndarray | None = None  # bool por rueda: miembro del indice ese dia (universo historico)


@dataclass(frozen=True, slots=True)
class TradeResult:
    exit_idx: int
    exit_price: float
    ret: float
    held: int
    mfe: float
    """Ganancia maxima a cierre (``peak / entrada - 1``)."""
    kind: int
    """``EXIT_HORIZON``, ``EXIT_INITIAL`` (stop inicial) o ``EXIT_PROTECTIVE`` (nivel de proteccion)."""
    after: float
    """Retorno del precio ``AFTER_SESSIONS`` ruedas despues de salir (``nan`` si no hay datos)."""


def _after(bars: Bars, exit_idx: int, exit_price: float) -> float:
    idx = exit_idx + AFTER_SESSIONS
    if idx >= len(bars.close) or exit_price <= 0:
        return float("nan")
    return float(bars.close[idx] / exit_price - 1.0)


def _overlay_hit(bars: Bars, overlay: Overlay, j: int, j0: int, entry: float, price: float) -> bool:
    """``True`` si el cierre de la rueda ``j`` dispara una regla extra del ``overlay``."""
    held = j - j0
    if overlay.time_stop_sessions is not None and held >= overlay.time_stop_sessions:
        if price / entry - 1.0 < overlay.time_stop_min_ret:
            return True
    if held < overlay.min_held:
        return False
    if overlay.sma_exit is not None:
        series = bars.sma50 if overlay.sma_exit == "sma50" else bars.sma200
        if series is not None and all(
            np.isfinite(series[k]) and bars.close[k] < series[k] for k in range(j - overlay.sma_confirm + 1, j + 1)
        ):
            return True
    if overlay.donchian is not None:
        low = bars.low_10 if overlay.donchian == 10 else bars.low_20
        if low is not None and np.isfinite(low[j - 1]) and price < low[j - 1]:
            return True
    if overlay.tighten_after is not None and held >= overlay.tighten_after and price < entry:
        atr_abs, top = float(bars.atr[j]), float(bars.high_20[j])
        if np.isfinite(top) and atr_abs > 0.0 and price <= top - overlay.tighten_mult * atr_abs:
            return True
    return False


def simulate_trade(
    bars: Bars, i0: int, cfg: V11Config | None, horizon: int, overlay: Overlay | None = None
) -> TradeResult | None:
    """Una operacion: senal en la rueda ``i0``, entrada a la apertura siguiente, ``horizon`` ruedas maximo.

    ``cfg=None`` es mantener sin stop. Devuelve ``None`` si no hay ``horizon`` ruedas completas o si falta un dato.
    """
    j0 = i0 + 1
    j_end = j0 + horizon - 1
    n = len(bars.close)
    if j_end >= n:
        return None
    entry = float(bars.open[j0])
    if not entry > 0.0:
        return None
    if cfg is None:
        price = float(bars.close[j_end])
        peak = float(bars.close[j0 : j_end + 1].max())
        return TradeResult(
            j_end, price, price / entry - 1.0, j_end - j0, peak / entry - 1.0, EXIT_HORIZON, _after(bars, j_end, price)
        )

    r_unit = 0.0
    peak = entry
    prior = 0.0
    initial_stop = 0.0
    for j in range(j0, j_end + 1):
        price = float(bars.close[j])
        atr_abs = float(bars.atr[j])
        if not (atr_abs > 0.0 and price > 0.0):
            return None
        stop_pct = hard_stop_pct(atr_abs / price * 100.0, cfg)
        if j == j0:
            r_unit = entry * stop_pct / 100.0
            peak = max(entry, price)
            initial_stop = entry * (1.0 - stop_pct / 100.0)
        else:
            peak = max(peak, price)
        result = protective_stop(
            cfg,
            price=price,
            anchor_price=entry,
            entry=entry,
            r_unit=r_unit,
            stop_pct=stop_pct,
            prior_stop=prior,
            peak=peak,
            high_20=float(bars.high_20[j]),
            atr_abs=atr_abs,
            sessions_held=j - j0,
        )
        prior = result.stop
        if overlay is not None and price > result.stop and _overlay_hit(bars, overlay, j, j0, entry, price):
            exit_idx, exit_price = (j + 1, float(bars.open[j + 1])) if j + 1 < n else (j, price)
            return TradeResult(
                exit_idx,
                exit_price,
                exit_price / entry - 1.0,
                exit_idx - j0,
                peak / entry - 1.0,
                EXIT_OVERLAY,
                _after(bars, exit_idx, exit_price),
            )
        if price <= result.stop:
            # R10: se vende a la apertura de la rueda siguiente (el gap cuenta).
            if j + 1 < n:
                exit_idx, exit_price = j + 1, float(bars.open[j + 1])
            else:
                exit_idx, exit_price = j, price
            kind = EXIT_PROTECTIVE if result.stop > initial_stop * 1.0000001 else EXIT_INITIAL
            return TradeResult(
                exit_idx,
                exit_price,
                exit_price / entry - 1.0,
                exit_idx - j0,
                peak / entry - 1.0,
                kind,
                _after(bars, exit_idx, exit_price),
            )
    price = float(bars.close[j_end])
    return TradeResult(
        j_end, price, price / entry - 1.0, j_end - j0, peak / entry - 1.0, EXIT_HORIZON, _after(bars, j_end, price)
    )


def signal_indices(bars: Bars, step: int, horizon: int, *, trend_filter: bool = True) -> list[int]:
    """Ruedas de senal: una cada ``step`` desde que hay historia, con ``horizon`` ruedas futuras completas.

    Con ``trend_filter`` solo se entra con el cierre sobre su SMA200 (la regla tecnica de la seleccion); con
    ``bars.eligible``, solo si el ticker era miembro del indice ese dia. Se
    excluyen ventanas con un salto diario sobre ``GLITCH_DAILY_MOVE`` (split sin ajustar o dato defectuoso).
    """
    n = len(bars.close)
    if n < MIN_HISTORY + horizon + 2:
        return []
    close = bars.close
    jumps = np.zeros(n, dtype=np.int64)
    with np.errstate(divide="ignore", invalid="ignore"):
        moves = np.abs(close[1:] / close[:-1] - 1.0)
    jumps[1:] = np.where(np.isfinite(moves) & (moves <= GLITCH_DAILY_MOVE), 0, 1)
    cumulative = np.cumsum(jumps)
    out: list[int] = []
    for i0 in range(MIN_HISTORY, n - horizon - 2, step):
        if trend_filter and not close[i0] > bars.sma200[i0]:
            continue
        if bars.eligible is not None and not bars.eligible[i0]:
            continue
        lo, hi = i0, i0 + 1 + horizon + 1
        if cumulative[min(hi, n - 1)] - cumulative[lo] != 0:
            continue
        if not (bars.atr[i0] > 0.0):
            continue
        out.append(i0)
    return out


# --------------------------------------------------------------------------- metricas


def summarize(
    ret: np.ndarray,
    held: np.ndarray,
    mfe: np.ndarray,
    kind: np.ndarray,
    after: np.ndarray,
) -> dict[str, float]:
    """Metricas de un conjunto de operaciones (todas las columnas alineadas, retornos como fraccion)."""
    n = len(ret)
    if n == 0:
        return {"n": 0}
    wins = ret[ret > 0]
    losses = ret[ret < 0]
    sum_loss = float(-losses.sum())
    exits = kind != EXIT_HORIZON
    no_loss_exit = exits & (ret >= 0) & np.isfinite(after)
    big = mfe >= 0.10
    capture = ret[big] / mfe[big] if big.any() else np.array([])
    return {
        "n": float(n),
        "mean": float(ret.mean()),
        "median": float(np.median(ret)),
        "win_rate": float((ret > 0).mean()),
        "avg_win": float(wins.mean()) if len(wins) else 0.0,
        "avg_loss": float(losses.mean()) if len(losses) else 0.0,
        "profit_factor": float(wins.sum() / sum_loss) if sum_loss > 0 else float("inf"),
        "p5": float(np.percentile(ret, 5)),
        "worst": float(ret.min()),
        "loss_over_20": float((ret <= -0.20).mean()),
        "mean_held": float(held.mean()),
        "per_month": float(ret.sum() / max(float(held.sum()), 1.0) * 21.0),
        "exited": float(exits.mean()),
        "protective_exit": float((kind == EXIT_PROTECTIVE).mean()),
        "premature": float((after[no_loss_exit] >= PREMATURE_UPSIDE).mean()) if no_loss_exit.any() else 0.0,
        "capture_median": float(np.median(capture)) if len(capture) else float("nan"),
        "giveback_median": float(np.median(mfe[big] - ret[big])) if big.any() else float("nan"),
    }


def cluster_bootstrap_diff(
    ret_a: np.ndarray,
    ret_b: np.ndarray,
    cluster: np.ndarray,
    *,
    draws: int = 2000,
    seed: int = 7,
) -> tuple[float, float, float]:
    """Diferencia media ``a - b`` (pareada, mismas entradas) con IC 95 % remuestreando por cluster (mes de senal).

    Remuestrear por cluster y no por operacion respeta que las entradas del mismo mes comparten mercado.
    Devuelve ``(diferencia, bajo, alto)``.
    """
    labels, inverse = np.unique(cluster, return_inverse=True)
    k = len(labels)
    sums = np.bincount(inverse, weights=ret_a - ret_b, minlength=k)
    counts = np.bincount(inverse, minlength=k).astype(float)
    rng = np.random.default_rng(seed)
    picks = rng.integers(0, k, size=(draws, k))
    boot = sums[picks].sum(axis=1) / counts[picks].sum(axis=1)
    point = float(sums.sum() / counts.sum())
    return point, float(np.percentile(boot, 2.5)), float(np.percentile(boot, 97.5))


def split_summary(
    columns: Mapping[str, Mapping[str, np.ndarray]],
    mask: np.ndarray,
) -> dict[str, dict[str, float]]:
    """``summarize`` por variante restringido a ``mask`` (para segmentos: regimen, volatilidad, anio)."""
    return {
        name: summarize(c["ret"][mask], c["held"][mask], c["mfe"][mask], c["kind"][mask], c["after"][mask])
        for name, c in columns.items()
    }


def run_ticker(
    bars: Bars,
    variants: Sequence[tuple[str, V11Config | None]],
    step: int,
    horizon: int,
    *,
    trend_filter: bool = True,
) -> dict[str, Any]:
    """Todas las variantes sobre las mismas senales de un ticker.

    Solo se conservan las senales donde **todas** las variantes tienen resultado, para que la comparacion sea
    pareada. Devuelve ``{"signal": [...], "atr_pct": [...], "<variante>": {columnas}}``.
    """
    rows: dict[str, list[tuple[float, int, float, int, float]]] = {name: [] for name, _ in variants}
    signal: list[int] = []
    atr_pct: list[float] = []
    for i0 in signal_indices(bars, step, horizon, trend_filter=trend_filter):
        results = [simulate_trade(bars, i0, cfg, horizon, OVERLAYS.get(name)) for name, cfg in variants]
        if any(r is None for r in results):
            continue
        signal.append(i0)
        atr_pct.append(float(bars.atr[i0] / bars.close[i0] * 100.0))
        for (name, _), r in zip(variants, results, strict=True):
            assert r is not None
            rows[name].append((r.ret, r.held, r.mfe, r.kind, r.after))
    out: dict[str, Any] = {
        "signal": np.array([int(bars.dates[i]) for i in signal], dtype=np.int64),
        "atr_pct": np.array(atr_pct, dtype=float),
    }
    for name, values in rows.items():
        arr = np.array(values, dtype=float).reshape(-1, 5)
        out[name] = {
            "ret": arr[:, 0],
            "held": arr[:, 1],
            "mfe": arr[:, 2],
            "kind": arr[:, 3].astype(np.int64),
            "after": arr[:, 4],
        }
    return out
