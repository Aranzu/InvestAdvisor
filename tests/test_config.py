"""Seccion 7: los YAML de ``config/`` se validan al cargar con mensajes claros.

Un error de configuracion es el fallo mas probable de todos: por eso los casos
invalidos se prueban uno por uno y se comprueba que el mensaje diga QUE esta mal.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from swing.adapters.config_loader import (
    ConfigError,
    load_factors,
    load_strategy,
    load_themes,
    load_v11,
    load_watchlist,
)

#: Minimo de universe para que el percentil de fuerza relativa tenga sentido
#: (spec seccion 5.2: menos de 40 no es universo, es una muestra personal).
MIN_UNIVERSE = 40

CONFIG_DIR = Path(__file__).resolve().parents[1] / "config"


def _raw(name: str) -> dict[str, Any]:
    loaded: dict[str, Any] = yaml.safe_load((CONFIG_DIR / name).read_text(encoding="utf-8"))
    return loaded


def _write(tmp_path: Path, name: str, data: dict[str, Any]) -> Path:
    target = tmp_path / name
    target.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return target


# --------------------------------------------------------------------------- #
# Los YAML que se entregan tienen que cargar
# --------------------------------------------------------------------------- #


def test_watchlist_y_themes_de_entrega_cargan() -> None:
    watchlist = load_watchlist(CONFIG_DIR / "watchlist.yaml")
    themes = load_themes(CONFIG_DIR / "themes.yaml")

    assert len(watchlist.universe) >= MIN_UNIVERSE
    # themes.yaml es el mapa de respaldo: puede cubrir solo una parte del S&P 500;
    # el resto toma el sector GICS del universo vivo.
    assert set(themes.themes) <= set(watchlist.universe)


def test_el_universo_no_repetit_tickers() -> None:
    universe = load_watchlist(CONFIG_DIR / "watchlist.yaml").universe
    assert len(set(universe)) == len(universe), "ticker repetido en el universo"


def test_el_conteo_del_universo_esta_fijado() -> None:
    # No para congelar la lista, sino para que al cambiarla se note en el diff y
    # en D2. Un universo que crece por agregados silenciosos deja de ser el
    # universo que el usuario aprobo (decision D2).
    universe = load_watchlist(CONFIG_DIR / "watchlist.yaml").universe
    assert len(universe) == 503, "cambio el universo: actualizar D2 en docs/DECISIONES.md y el S&P 500 de referencia"


def test_las_exclusiones_no_estan_en_el_universo() -> None:
    watchlist = load_watchlist(CONFIG_DIR / "watchlist.yaml")
    assert not set(watchlist.excluded) & set(watchlist.universe), (
        "un ticker no puede estar a la vez excluido y disponible"
    )


def test_todo_tema_es_una_etiqueta_conocida() -> None:
    # Los temas son el eje del tope del 30 %; si dos tickers comparten uno, el
    # limite se activa antes de lo que el usuario espera.
    themes = load_themes(CONFIG_DIR / "themes.yaml").themes
    assert all(t.strip() and " " not in t for t in themes.values())


def test_frescura_de_datos_configurable_y_sin_fallback() -> None:
    data = _raw("strategy.yaml")["data"]
    assert data["min_minutes_after_close"] >= 60, (
        "menos de una hora tras el cierre mezcla la sesion incompleta con el dia anterior (decision D3)"
    )
    assert data["earnings_source_required"] is True


# --------------------------------------------------------------------------- #
# Derivaciones que dependen de la verificacion del broker
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# Economia de la friccion: el numero mas caro del proyecto
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# Mensajes de error claros
# --------------------------------------------------------------------------- #


def _invalid(tmp_path: Path, mutate: Any, match: str) -> None:
    data = _raw("strategy.yaml")
    mutate(data)
    with pytest.raises(ConfigError, match=match):
        load_strategy(_write(tmp_path, "strategy.yaml", data))


def test_rechaza_watchlist_con_el_mismo_ticker_dos_veces(tmp_path: Path) -> None:
    data: dict[str, Any] = {"universe": ["AMD", "NVDA"], "excluded": ["NVDA"]}
    with pytest.raises(ConfigError, match="excluded"):
        load_watchlist(_write(tmp_path, "watchlist.yaml", data))


# --------------------------------------------------------------------------- #
# Fallos de lectura
# --------------------------------------------------------------------------- #


def test_archivo_inexistente() -> None:
    with pytest.raises(ConfigError, match="no existe"):
        load_strategy(Path("no/existe/strategy.yaml"))


def test_yaml_invalido(tmp_path: Path) -> None:
    bad = tmp_path / "strategy.yaml"
    bad.write_text("risk: [no_closed", encoding="utf-8")
    with pytest.raises(ConfigError, match="YAML invalido"):
        load_strategy(bad)


def test_yaml_vacio(tmp_path: Path) -> None:
    empty = tmp_path / "strategy.yaml"
    empty.write_text("", encoding="utf-8")
    with pytest.raises(ConfigError, match="vacio"):
        load_strategy(empty)


def test_raiz_que_no_es_mapa(tmp_path: Path) -> None:
    listy = tmp_path / "strategy.yaml"
    listy.write_text("- a\n- b\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="mapa de clave/valor"):
        load_strategy(listy)


# --------------------------------------------------------------------------- #
# Frontera de pureza: core/ no puede tocar el disco
# --------------------------------------------------------------------------- #


def test_core_no_importa_la_capa_de_adaptadores() -> None:
    # La invariante que sostiene la equivalencia backtest/produccion: si core
    # pudiera leer un YAML, la misma decision dependeria del entorno.
    import ast
    from pathlib import Path as P

    offenders: list[str] = []
    for source in (P(__file__).resolve().parents[1] / "src" / "swing" / "core").glob("*.py"):
        tree = ast.parse(source.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("swing.adapters"):
                offenders.append(f"{source.name}: from {node.module}")
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("swing.adapters"):
                        offenders.append(f"{source.name}: import {alias.name}")
    assert not offenders, f"core/ no debe depender de adapters/: {offenders}"


def test_services_no_importa_el_modulo_de_comandos() -> None:
    # services/ orquesta para el CLI pero no puede depender de cli.py: esa es la
    # frontera que permite sacar logica de los comandos sin ciclos de importacion.
    import ast
    from pathlib import Path as P

    offenders: list[str] = []
    root = P(__file__).resolve().parents[1] / "src" / "swing"
    for base in (root / "core", root / "services"):
        for source in base.rglob("*.py"):
            tree = ast.parse(source.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    if node.module == "swing.cli":
                        offenders.append(f"{source.name}: from {node.module}")
                    if node.module == "swing" and any(alias.name == "cli" for alias in node.names):
                        offenders.append(f"{source.name}: from swing import cli")
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name == "swing.cli":
                            offenders.append(f"{source.name}: import {alias.name}")
    assert not offenders, f"core/ y services/ no deben depender de cli.py: {offenders}"


# --------------------------------------------------------------------------- #
# Estrategia v11: config unica
# --------------------------------------------------------------------------- #


def test_strategy_de_entrega_carga() -> None:
    config = load_strategy(CONFIG_DIR / "strategy.yaml")
    assert config.indicators.atr_period == 14
    assert config.screener.min_momentum_percentile == 67
    assert config.fundamentals.min_f_score == 7


def test_v11_de_entrega_carga_y_manda_las_reglas() -> None:
    cfg = load_v11(CONFIG_DIR / "v11.yaml")
    assert cfg is not None
    assert cfg.risk_per_position_pct == pytest.approx(1.0)
    assert cfg.hard_stop_max_pct == pytest.approx(30.0)
    assert cfg.max_positions == 12
    assert [step.max_pct for step in cfg.factor_schedule] == [30]


def test_factors_de_entrega_cargan() -> None:
    factors = load_factors(CONFIG_DIR / "factors.yaml")
    assert "AMD" in factors.factors["ia_ampliada"].tickers
    assert "GOOGL" not in factors.factors["ia_ampliada"].tickers


def test_strategy_rechaza_clave_desconocida(tmp_path: Path) -> None:
    data = _raw("strategy.yaml")
    data["screener"]["riesgo_por_trade"] = 0.75
    target = _write(tmp_path, "strategy.yaml", data)
    with pytest.raises(ConfigError, match="riesgo_por_trade"):
        load_strategy(target)


def test_v11_rechaza_un_stop_duro_absurdo(tmp_path: Path) -> None:
    data = _raw("v11.yaml")
    data["hard_stop_max_pct"] = 0
    target = _write(tmp_path, "v11.yaml", data)
    with pytest.raises(ConfigError):
        load_v11(target)


def test_prompt_de_claude_web_coincide_con_la_configuracion() -> None:
    """Las cifras clave del prompt de claude.ai deben coincidir con ``config/v11.yaml``."""
    cfg = load_v11(CONFIG_DIR / "v11.yaml")
    assert cfg is not None
    text = (CONFIG_DIR.parent / "docs" / "PROMPT_CLAUDE_WEB.md").read_text(encoding="utf-8")

    def has(*needles: str) -> None:
        for needle in needles:
            assert needle in text, f"el prompt no menciona {needle!r}; sincroniza docs/PROMPT_CLAUDE_WEB.md"

    has(
        f"| {cfg.risk_per_position_pct:g} % del patrimonio |",  # R1
        f"maximo {cfg.max_weight_open_pct:g} %",
        f"<= {cfg.max_stress_loss_pct:g} % del patrimonio",  # R3
        f"factor IA {cfg.stress_factor_shock_pct:g} %",
        f"resto de acciones {cfg.stress_other_shock_pct:g} %",
        f"oro {cfg.stress_gold_shock_pct:g} %",
        f"renta fija {cfg.stress_bond_shock_pct:g} %",
        f"<= {cfg.max_positions} (",  # R5
        f"| Peso maximo en mantencion | {cfg.max_weight_hold_pct:g} %",
        f"tope de **{cfg.factor_schedule[-1].max_pct:g} %**",  # factor IA
        f"nucleo (ETF S&P 500) {cfg.core_target_pct:g} %",
        f"defensivo (oro y renta fija) {cfg.defensive_target_pct:g} %",
        f"bolsillo libre** de {cfg.free_pocket_pct:g} %",
        f"{cfg.opportunistic_trim_monthly_pct:g} %/mes",
    )
    for step in cfg.trim_limit_steps_pct:
        has(f"+{step:g} %")
    for ticker in (*cfg.core_tickers, *cfg.gold_tickers, *cfg.bond_tickers):
        has(ticker)
    assert cfg.monthly_contribution_clp is not None
    has(f"{cfg.monthly_contribution_clp / 1e6:g} M CLP".replace(".", ","))
