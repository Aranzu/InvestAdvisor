"""Interfaz de linea de comandos.

Tres comandos y nada mas: ``stats`` (ficha de cada posicion), ``review`` (usa
``stats`` y recomienda mantener/recortar/vender) y ``screen`` (recomendador de
acciones). Un comando que no se puede cumplir tiene que fallar, no devolver un
cero que parece exito.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import json
import sys
import warnings
from collections.abc import Mapping, Sequence
from itertools import pairwise
from pathlib import Path
from typing import Annotated, Any

import typer

from swing.adapters.cache import BarsCache
from swing.adapters.config_loader import (
    ConfigError,
    load_factors,
    load_strategy,
    load_themes,
    load_v11,
    load_watchlist,
)
from swing.adapters.data_yahoo import (
    YahooDataProvider,
    provider_from_project,
    sectors_from,
    to_yahoo_symbol,
)
from swing.adapters.dividends import DividendsCache, SplitsCache
from swing.adapters.finviz import provider_from_project as finviz_provider_from_project
from swing.adapters.fundamentals import provider_from_project as fundamentals_provider_from_project
from swing.adapters.news import provider_from_project as news_provider_from_project
from swing.adapters.sec_edgar import provider_from_project as sec_provider_from_project
from swing.adapters.tradingeconomics import provider_from_project as te_provider_from_project
from swing.adapters.universe import Member, UniverseUnavailable, broad_members, sp500_universe
from swing.adapters.xtb_report import ReportFormatError, load_positions_report
from swing.core import intel as intel_view
from swing.core import journal as decision_journal
from swing.core import judgment_journal, screen_journal
from swing.core.analysis import Market
from swing.core.calendar import SessionCalendar
from swing.core.dataquality import sessions_to_earnings
from swing.core.discovery import (
    DiscoveredCandidate,
    DiscoveryResult,
    apply_diversification,
    earnings_gate_rejection,
    portfolio_correlation,
    rank_candidates,
    technical_survivors,
    theme_allowed,
)
from swing.core.frame import IndicatorFrame, relative_strength_percentiles
from swing.core.fundamentals import eps_revision
from swing.core.market import PriceSeries
from swing.core.models import StrategyConfig, ThemesConfig, WatchlistConfig
from swing.core.news import select as news_select
from swing.core.reasons import Reason
from swing.core.report import PositionReport
from swing.core.report import group_open as _group_open
from swing.core.review import (
    Order,
    build_orders,
    coverage_gaps,
    overdue_alarms,
    parse_notes,
    purchase_deviations,
    render_review,
)
from swing.core.screen_journal import GroupSummary, HorizonSummary
from swing.core.screen_report import ScreenReport, render_screen_report
from swing.core.stats import StatsReport, render_stats_summary
from swing.core.stats import render_stats as _render_stats
from swing.core.v11 import contribution_line as v11_contribution_line
from swing.core.v11 import reentry_blocked as v11_reentry_blocked
from swing.core.v11 import should_persist as v11_should_persist
from swing.services import exit_backtest, factor_screen
from swing.services import intel as intel_service
from swing.services import thesis as thesis_store
from swing.services.journal import load_journal, save_journal
from swing.services.market_data import collect_series as _collect_series
from swing.services.market_data import last_closed_session as _last_closed_session
from swing.services.market_data import live_fx as _live_fx
from swing.services.market_data import live_quotes as _live_quotes
from swing.services.market_data import warn_jumps as _warn_jumps
from swing.services.paths import candidate_path as _candidate_path
from swing.services.paths import ledger_path as _ledger_path
from swing.services.paths import newest_report as _newest_report
from swing.services.paths import newest_report_or_none as _newest_report_or_none
from swing.services.paths import output_dir as _output_dir
from swing.services.paths import prune_outputs as _prune_outputs
from swing.services.paths import report_dir as _report_dir
from swing.services.paths import review_path as _review_path
from swing.services.paths import screen_path as _screen_path
from swing.services.paths import stats_paths as _stats_paths
from swing.services.screen_support import candidate_earnings as _candidate_earnings
from swing.services.screen_support import num as _num
from swing.services.screen_support import pct as _pct
from swing.services.stats import collect_stats as _collect_stats
from swing.services.stats import save_report as _save_stats_report
from swing.services.universo_historico import HistoricalUniverse
from swing.services.v11_state import load_v11_closed, load_v11_summary

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Analizador y recomendador de acciones. Solo recomienda: nunca envia ordenes.",
)

#: ``src/swing/cli.py`` -> ``src/swing`` -> ``src`` -> raiz del proyecto, que es
#: donde vive ``config/``. Con la instalacion editable ese es el unico lugar
#: razonable; con una instalacion normal hay que pasar ``--config-dir``.
DEFAULT_CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"

#: Version del documento ``state/candidates.json``. Sube cuando cambia la forma.
CANDIDATES_SCHEMA = 1


def _force_utf8_stdout() -> None:
    """Alinea la consola con UTF-8 para que el informe no aborte al imprimirse.

    La consola de Windows suele ser cp1252, que no puede codificar el signo menos
    tipografico ni los acentos del informe: ``typer.echo`` levantaba
    ``UnicodeEncodeError`` y el comando salia con codigo 1 aunque los archivos
    (UTF-8) ya estuvieran escritos. Best effort: si el stream no admite
    ``reconfigure`` (p. ej. un buffer de test) se deja como esta.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


@app.callback()
def root() -> None:
    """Comandos del analizador: ``stats``, ``review`` y ``screen``.

    El callback vacio no es decoracion: sin el, ``typer`` detecta un unico comando
    y lo ejecuta como si fuera la raiz.
    """
    _force_utf8_stdout()


def _collect_and_save_stats(
    model: PositionReport,
    report_path: Path,
    strategy: StrategyConfig,
    theme_map: dict[str, str],
    cache_dir: Path | None,
    offline: bool,
    today: dt.date,
    out: Path | None = None,
    out_dir: Path | None = None,
    show_context: bool = False,
    config_dir: Path = DEFAULT_CONFIG_DIR,
    write_json: bool = False,
) -> tuple[StatsReport, Path, Path | None]:
    """Arma, escribe el Markdown y, si se pide, el JSON; devuelve el informe.

    El nombre por defecto es ``stats_<export>_<timestamp>.md`` para que dos corridas
    (o dos cuentas) no se pisen; ``out`` fuerza la ruta del Markdown y ``out_dir``
    cambia el directorio cuando no se fija ``out``. El JSON es opcional (``--json``)
    porque el usuario y ``review`` trabajan con el Markdown y el objeto en memoria.

    Es la unica via por la que ``stats`` y ``review`` construyen el informe, para
    que la funcion 1 (``review``) lo genere antes de decidir y reuse sus
    fundamentales en vez de volver a pedirlos.
    """
    provider = provider_from_project(cache_dir, offline=offline)
    market = Market(today=today, fx=None, fx_source="implicito del reporte", mode="reporte")
    if not offline:
        market = Market(
            today=today,
            fx=_live_fx(provider, today),
            fx_source="USDCLP=X",
            quotes=_live_quotes(model, provider, today),
            mode="live",
        )

    sectors: dict[str, str] = {}
    if not offline:
        held = sorted({lot.ticker for lot in model.lots})
        missing = [ticker for ticker in held if ticker not in theme_map]
        if missing:
            sectors = sectors_from(missing)

    try:
        factors = load_factors(config_dir / "factors.yaml")
        v11_cfg = load_v11(config_dir / "v11.yaml")
    except ConfigError as exc:
        typer.secho(f"FALLA  config: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    if v11_cfg is None:
        typer.secho(
            f"FALLA  config: falta {config_dir / 'v11.yaml'} (la estrategia v11)", fg=typer.colors.RED, err=True
        )
        raise typer.Exit(code=1)
    fprovider = fundamentals_provider_from_project(cache_dir, offline=offline)
    finviz = finviz_provider_from_project(offline=offline)
    te = te_provider_from_project(offline=offline)
    stats_report = _collect_stats(
        model,
        market,
        strategy,
        theme_map,
        fundamentals=fprovider,
        finviz=finviz,
        bars=provider,
        te=te,
        sectors=sectors,
        factors=factors,
        v11=v11_cfg,
        v11_ledger_path=_ledger_path("v11_ledger.json"),
        persist_state=not offline,  # con --offline los precios son de cache: no mover stops
        dividends=DividendsCache(provider.cache.root.parent / "dividends", offline=offline),
    )
    stats_report = _attach_intel(stats_report, strategy, v11_cfg, cache_dir, offline, today)
    informe = _render_stats(stats_report, show_context=show_context, include_json=False)
    if out is not None:
        path = out
        json_path = out.with_suffix(".json") if write_json else None
    else:
        path, json_default = _stats_paths(report_path, dt.datetime.now(), out_dir)
        json_path = json_default if write_json else None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(informe, encoding="utf-8")
    if json_path is not None:
        _save_stats_report(stats_report, json_path)
    summary_path: Path | None = None
    if out is None:
        summary_path = path.with_name(path.name.replace("stats_", "resumen_stats_", 1))
        summary_path.write_text(render_stats_summary(stats_report), encoding="utf-8")
    if out is None and out_dir is None:
        keep = (path, json_path) if json_path is not None else (path,)
        _prune_outputs(path.parent, keep=(*keep, summary_path) if summary_path is not None else keep)
    if summary_path is not None:
        typer.echo(f"  resumen escrito en {summary_path}")
    return stats_report, path, json_path


def _attach_intel(
    stats_report: StatsReport,
    strategy: StrategyConfig,
    v11_cfg: Any,
    cache_dir: Path | None,
    offline: bool,
    today: dt.date,
) -> StatsReport:
    """Suma al informe las fuentes automaticas (SEC, titulares, tesis) e imprime lo critico. Best effort."""
    cfg = strategy.intel
    if not cfg.enabled or not stats_report.rows:
        return stats_report
    held = [row.ticker for row in stats_report.rows]
    names = {row.ticker: (str(row.fields.get("name")) if row.fields.get("name") else None) for row in stats_report.rows}
    instruments = set(v11_cfg.core_tickers + v11_cfg.gold_tickers + v11_cfg.bond_tickers) if v11_cfg is not None else set()
    theses = thesis_store.specs(
        _ledger_path("tesis.yaml"), held, names, today, persist=not offline, skip=sorted(instruments)
    )
    typer.echo("  fuentes automaticas: SEC (EDGAR), titulares (Google News) y tesis...")
    intel = intel_service.collect(
        held,
        {row.ticker: row.fields for row in stats_report.rows},
        names,
        cfg,
        sec=sec_provider_from_project(cache_dir, offline=offline),
        news=news_provider_from_project(cache_dir, offline=offline),
        today=today,
        theses=theses,
        instruments=instruments,
    )
    for line in intel_view.critical_lines(intel):
        typer.secho(f"  ALERTA {line}", fg=typer.colors.RED)
    missing = intel_view.missing_motives(intel)
    if missing:
        typer.secho(
            f"  tesis sin motivo escrito en state/tesis.yaml: {', '.join(missing)}", fg=typer.colors.YELLOW
        )
    return dataclasses.replace(stats_report, intel=intel)


@app.command("stats")
def stats(
    report: Annotated[
        Path | None,
        typer.Option("--report", help="Export de XTB (xlsx). Por defecto el mas nuevo de posiciones/."),
    ] = None,
    config_dir: Annotated[
        Path,
        typer.Option("--config-dir", help="Directorio con strategy, broker, watchlist y themes."),
    ] = DEFAULT_CONFIG_DIR,
    offline: Annotated[
        bool,
        typer.Option("--offline", help="Solo lee cache (barras, fundamentales y Finviz); no toca la red."),
    ] = False,
    out: Annotated[
        Path | None,
        typer.Option("--out", help="Archivo Markdown. Por defecto output/stats_<fecha>.md."),
    ] = None,
    cache_dir: Annotated[
        Path | None,
        typer.Option("--cache-dir", help="Donde viven las velas cacheadas. Por defecto cache/bars."),
    ] = None,
    incluir_contexto: Annotated[
        bool,
        typer.Option(
            "--contexto/--sin-contexto",
            help="Incluye el contexto informativo (dividendos, desempeno, liquidez, insiders, materias primas). Por defecto si; --sin-contexto lo oculta. Mercado, mapas, ledger, factibilidad y estado de datos se muestran siempre.",
        ),
    ] = True,
    write_json: Annotated[
        bool,
        typer.Option("--json", help="Escribe tambien el JSON estructurado. Por defecto solo el Markdown."),
    ] = False,
) -> None:
    """Ficha por posicion abierta con la mayor cantidad de campos posible (tipo Finviz).

    No decide nada: reune valuacion, rentabilidad, salud financiera, crecimiento,
    tecnico, liquidez y analistas de cada posicion abierta para un analisis posterior.
    Por defecto muestra el contexto informativo (dividendos, desempeno, propiedad,
    insiders y materias primas); ``--sin-contexto`` lo oculta. El mercado, los mapas,
    el ledger, la factibilidad y el estado de datos se muestran siempre. Yahoo es la
    base, Finviz aporta lo que Yahoo no publica y los tecnicos se calculan localmente
    desde las velas. Escribe el informe en Markdown
    (``output/stats_<reporte>_<marca>.md`` salvo ``--out``); el JSON queda detras de
    ``--json``.
    """
    try:
        strategy = load_strategy(config_dir / "strategy.yaml")
        themes = load_themes(config_dir / "themes.yaml")
    except ConfigError as exc:
        typer.secho(f"FALLA  config: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    report_path = report if report is not None else _newest_report(_report_dir())
    if not report_path.is_file():
        typer.secho(f"FALLA  no existe el reporte: {report_path}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    try:
        model = load_positions_report(report_path)
    except ReportFormatError as exc:
        typer.secho(f"FALLA  {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    # Misma fecha que ``review``: la ultima sesion con vela cerrada (cierre + margen). Con la fecha del
    # reloj, un ``stats`` corrido antes del margen anunciaba un cierre que ``review`` todavia no usa, y el
    # analisis del validador fechado con ese dia quedaba fuera del informe.
    today = _last_closed_session(SessionCalendar.us(), strategy.data.min_minutes_after_close)
    stats_report, path, json_path = _collect_and_save_stats(
        model,
        report_path,
        strategy,
        themes.themes,
        cache_dir,
        offline,
        today,
        out,
        show_context=incluir_contexto,
        config_dir=config_dir,
        write_json=write_json,
    )
    typer.echo(render_stats_summary(stats_report).rstrip())
    typer.echo("")
    typer.echo(f"Informe completo escrito en {path}")
    if json_path is not None:
        typer.echo(f"Datos estructurados en {json_path}")


#: Simbolo del indice de volatilidad en Yahoo.
VIX_SYMBOL = "^VIX"

#: Historia de calentamiento que se pide antes de ``--start``: la SMA200 mas el
#: slope de 20 barras necesita ~220 sesiones; se piden dos anos por margen.
BACKTEST_WARMUP_DAYS = 730


def _analyst_notes(path: Path, today: dt.date) -> str:
    """Analisis del validador para incluir en el review; ``""`` si no hay o esta desactualizado.

    La primera linea no vacia debe ser ``Datos al: AAAA-MM-DD`` (el ultimo cierre que analizo).
    Si la fecha no coincide con la del review, no se incluye como vigente: se avisa en el informe.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    lines = text.strip().splitlines()
    head = lines[0].strip() if lines else ""
    prefix = "Datos al:"
    if not head.startswith(prefix):
        typer.secho(
            f"  aviso: {path.name} no empieza con 'Datos al: AAAA-MM-DD'; no se incluye", fg=typer.colors.YELLOW
        )
        return ""
    try:
        analysed = dt.date.fromisoformat(head[len(prefix) :].strip())
    except ValueError:
        typer.secho(f"  aviso: fecha invalida en {path.name}; no se incluye", fg=typer.colors.YELLOW)
        return ""
    if analysed != today:
        typer.secho(
            f"  aviso: el analisis es de {analysed} y los datos de {today}; no se incluye", fg=typer.colors.YELLOW
        )
        return f"_Analisis del validador no incluido: corresponde a datos al {analysed} y este review es al {today}._"
    body = "\n".join(lines[1:]).strip()
    return f"_Datos analizados al {analysed}._\n\n{body}" if body else ""


def _adjusted_closes(entries: Sequence[Mapping[str, Any]]) -> dict[tuple[str, str], float]:
    """Cierre en cache (ajustado por splits) de cada ``(ticker, fecha)`` del diario; vacio para lo que no este en la cache."""
    cache = BarsCache(Path(__file__).resolve().parents[2] / "cache" / "bars")
    wanted: dict[str, set[str]] = {}
    for entry in entries:
        wanted.setdefault(str(entry.get("ticker")), set()).add(str(entry.get("date")))
    out: dict[tuple[str, str], float] = {}
    for ticker, dates in wanted.items():
        path = cache.path_for(to_yahoo_symbol(ticker))
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines()[1:]:
            fields = line.split(",")
            if len(fields) > 4 and fields[0][:10] in dates:
                try:
                    out[(ticker, fields[0][:10])] = float(fields[4])
                except ValueError:
                    continue
    return out


def _update_journal(
    config_dir: Path,
    stats_report: StatsReport,
    orders: Sequence[Order],
    today: dt.date,
    *,
    persist: bool,
) -> list[str]:
    """Diario de decisiones: guarda la foto de hoy y devuelve lo ocurrido desde fotos previas (>= 5 sesiones)."""
    v11 = stats_report.compliance.get("v11")
    rows = v11.get("positions") if isinstance(v11, dict) else None
    cfg = load_v11(config_dir / "v11.yaml")
    if not isinstance(rows, list) or cfg is None:
        return []
    by_ticker = {order.ticker: order.rule for order in orders}
    path = _ledger_path("diario_cierre.jsonl")
    previous = load_journal(path)
    prices = {str(r["ticker"]): float(r["price"]) for r in rows if isinstance(r, dict) and r.get("price")}
    spy = _cached_closes(["SPY"]).get("SPY")
    items = decision_journal.outcomes(previous, prices, today, adjusted=_adjusted_closes(previous), benchmark=spy)
    lines = decision_journal.summary_lines(items)
    if persist and v11_should_persist(today, cfg):
        entries = decision_journal.make_entries(today, [r for r in rows if isinstance(r, dict)], by_ticker)
        save_journal(path, decision_journal.merge(previous, entries))
    return lines


def _cached_closes(tickers: Sequence[str]) -> dict[str, dict[dt.date, float]]:
    """Cierres en cache (ajustados por splits) por ticker; los que no esten en la cache quedan fuera."""
    cache = BarsCache(Path(__file__).resolve().parents[2] / "cache" / "bars")
    out: dict[str, dict[dt.date, float]] = {}
    for ticker in tickers:
        path = cache.path_for(to_yahoo_symbol(ticker))
        if not path.is_file():
            continue
        series: dict[dt.date, float] = {}
        for line in path.read_text(encoding="utf-8").splitlines()[1:]:
            fields = line.split(",")
            if len(fields) > 4:
                try:
                    series[dt.date.fromisoformat(fields[0][:10])] = float(fields[4])
                except ValueError:
                    continue
        out[ticker] = series
    return out


def _update_judgment_journal(
    parsed: Any,
    stats_report: StatsReport,
    today: dt.date,
    horizons: Sequence[int],
    *,
    persist: bool,
) -> list[str]:
    """Guarda las recomendaciones del validador de hoy y devuelve la tabla de aciertos a 20/60 sesiones vs SPY."""
    path = _ledger_path("diario_juicio.jsonl")
    entries = load_journal(path)
    if parsed is not None:
        recommendations = {
            ticker: text for ticker in parsed.tickers if (text := parsed.recommendation(ticker)) is not None
        }
        v11 = stats_report.compliance.get("v11")
        rows = v11.get("positions") if isinstance(v11, dict) else None
        closes = {
            str(r["ticker"]): float(r["price"])
            for r in (rows if isinstance(rows, list) else [])
            if isinstance(r, dict) and isinstance(r.get("price"), (int, float))
        }
        new = judgment_journal.make_entries(today, recommendations, closes)
        if new:
            entries = judgment_journal.merge(entries, new)
            if persist:
                save_journal(path, entries)
    if not entries:
        return []
    prices = _cached_closes(sorted({str(e.get("ticker")) for e in entries} | {"SPY"}))
    rows_out = judgment_journal.summary(entries, prices, horizons=horizons, today=today)
    return judgment_journal.render_lines(rows_out, len(entries))


def _v11_stops(stats_report: StatsReport) -> dict[str, float]:
    """Stop duro v11 por ticker (ledger, solo sube); vacio si v11 no esta activo."""
    v11 = stats_report.compliance.get("v11")
    rows = v11.get("positions") if isinstance(v11, dict) else None
    if not isinstance(rows, list):
        return {}
    return {
        str(row["ticker"]): float(row["hard_stop"])
        for row in rows
        if isinstance(row, dict) and row.get("ticker") and isinstance(row.get("hard_stop"), (int, float))
    }


def _load_config(config_dir: Path) -> tuple[StrategyConfig, WatchlistConfig, ThemesConfig]:
    return (
        load_strategy(config_dir / "strategy.yaml"),
        load_watchlist(config_dir / "watchlist.yaml"),
        load_themes(config_dir / "themes.yaml"),
    )


def _resolve_universe(
    source: str,
    watchlist: WatchlistConfig,
    themes_file: ThemesConfig,
    cache_dir: Path | None,
    offline: bool,
) -> tuple[tuple[str, ...], ThemesConfig, str]:
    """Universo segun ``source``: candidatos descubiertos, S&P 500 vivo o watchlist local."""
    if source == "candidates":
        path = _candidate_path()
        if not path.is_file():
            typer.secho(
                f"  aviso: no hay candidatos en {path}; corre 'swing screen'. Uso watchlist.yaml",
                fg=typer.colors.YELLOW,
            )
            return watchlist.universe, themes_file, "watchlist"
        rows = _candidate_rows(path)
        tickers = tuple(str(row["ticker"]) for row in rows if "ticker" in row)
        if not tickers:
            typer.secho(f"  aviso: {path} sin candidatos; uso watchlist.yaml", fg=typer.colors.YELLOW)
            return watchlist.universe, themes_file, "watchlist"
        themes = ThemesConfig(
            themes={str(row["ticker"]): str(row.get("theme", "sin_tema")) for row in rows if "ticker" in row}
        )
        return tickers, themes, "candidates"
    if source != "sp500":
        return watchlist.universe, themes_file, "watchlist"
    try:
        universe = sp500_universe(cache_dir, offline=offline, excluded=watchlist.excluded)
    except UniverseUnavailable as exc:
        typer.secho(f"  aviso: {exc}; uso watchlist.yaml", fg=typer.colors.YELLOW)
        return watchlist.universe, themes_file, "watchlist"
    return universe.tickers, universe.themes, universe.origin


@app.command("review")
def review(
    config_dir: Annotated[
        Path,
        typer.Option("--config-dir", help="Directorio con strategy, v11, factors y themes."),
    ] = DEFAULT_CONFIG_DIR,
    portfolio: Annotated[
        Path | None,
        typer.Option("--portfolio", help="Export de XTB (xlsx). Por defecto el mas nuevo de posiciones/."),
    ] = None,
    cache_dir: Annotated[
        Path | None,
        typer.Option("--cache-dir", help="Donde viven las velas cacheadas. Por defecto cache/bars."),
    ] = None,
    offline: Annotated[
        bool,
        typer.Option("--offline", help="Solo lee cache; no toca la red ni escribe estado."),
    ] = False,
    out: Annotated[
        Path | None,
        typer.Option("--out", help="Escribe el review a este archivo en vez de output/."),
    ] = None,
    stop_tipo: Annotated[
        str,
        typer.Option(
            "--stop-tipo",
            help="'orden' si el stop es una orden real en XTB; 'alerta' (por defecto) si es alerta de precio.",
        ),
    ] = "",
    analisis: Annotated[
        Path | None,
        typer.Option(
            "--analisis",
            help="Analisis del validador (Claude Code) que se incluye en el veredicto. Por defecto state/analisis_cierre.md; solo se usa si su primera linea es 'Datos al: AAAA-MM-DD' y coincide con el ultimo cierre.",
        ),
    ] = None,
) -> None:
    """Review v11: corre ``stats`` y propone las ordenes por regla de la proxima sesion.

    Las unicas ordenes del motor son las de la capa rigida de v11: stop duro tocado (vender 100 %) y
    peso sobre el maximo (recortar). El resto son avisos o bloqueos de compras. Incluye el analisis
    del validador si ``state/analisis_cierre.md`` es del ultimo cierre. Sale con 0 sin ordenes y con
    2 si hay al menos una (no es un error).
    """
    try:
        strategy = load_strategy(config_dir / "strategy.yaml")
        themes = load_themes(config_dir / "themes.yaml")
    except ConfigError as exc:
        typer.secho(f"FALLA  config: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    report_path = portfolio if portfolio is not None else _newest_report(_report_dir())
    if not report_path.is_file():
        typer.secho(f"FALLA  no existe el reporte: {report_path}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    try:
        model = load_positions_report(report_path)
    except ReportFormatError as exc:
        typer.secho(f"FALLA  {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    today = _last_closed_session(SessionCalendar.us(), strategy.data.min_minutes_after_close)
    stats_report, stats_md, _ = _collect_and_save_stats(
        model,
        report_path,
        strategy,
        themes.themes,
        cache_dir,
        offline,
        today,
        out_dir=out.parent if out is not None else None,
        show_context=True,
        config_dir=config_dir,
    )
    typer.echo(f"  stats escrito en {stats_md}")

    v11 = stats_report.compliance.get("v11")
    rows = v11.get("positions") if isinstance(v11, dict) else None
    orders = build_orders([r for r in rows if isinstance(r, dict)], stats_report.rows) if isinstance(rows, list) else []
    journal_lines = _update_journal(config_dir, stats_report, orders, today, persist=not offline)
    notes = _analyst_notes(analisis or _ledger_path("analisis_cierre.md"), today)
    v11_cfg = load_v11(config_dir / "v11.yaml")
    v11_start = v11_cfg.start_date if v11_cfg is not None else dt.date.min
    purchases = [(lot.ticker, lot.open_date, lot.value_clp - lot.profit_clp) for lot in model.lots]
    purchases += [(row.ticker, row.open_date, row.purchase_value_clp) for row in model.closed]
    holdings: list[tuple[str, dt.date, dt.date | None]] = [(lot.ticker, lot.open_date, None) for lot in model.lots]
    holdings += [(row.ticker, row.open_date, row.close_date) for row in model.closed]
    summary_v11 = v11.get("summary") if isinstance(v11, dict) else None
    blocks_now = [str(x) for x in (summary_v11 or {}).get("buy_blocks") or []] if isinstance(summary_v11, dict) else []
    instruments = (
        set(v11_cfg.core_tickers + v11_cfg.gold_tickers + v11_cfg.bond_tickers) if v11_cfg is not None else set()
    )
    deviations = purchase_deviations(
        purchases,
        since=v11_start,
        blocks=blocks_now,
        exempt=instruments,
        holdings=holdings,
        equity_clp=model.cash_balance_clp + model.open_value_clp,
        pocket_pct=v11_cfg.free_pocket_pct if v11_cfg is not None else None,
    )
    held = [row.ticker for row in stats_report.rows]
    parsed = parse_notes(notes, held) if notes else None
    judgment_lines = _update_judgment_journal(
        parsed, stats_report, today, strategy.intel.judgment_horizons, persist=not offline
    )
    informe = render_review(
        stats_report,
        orders,
        analyst_notes=notes,
        stop_kind=stop_tipo,
        journal_lines=journal_lines,
        deviation_lines=deviations,
        judgment_lines=judgment_lines,
    )
    if parsed is not None and (parsed.sections or parsed.tickers):
        for gap in coverage_gaps(parsed, held, overdue_alarms(stats_report)):
            typer.secho(f"  cobertura: {gap}", fg=typer.colors.YELLOW)

    target = out if out is not None else _review_path(report_path, dt.datetime.now())
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(informe, encoding="utf-8")
    if out is None:
        _prune_outputs(target.parent, keep=(target,))
    typer.echo(f"Recomendacion escrita en {target}")
    for order in orders:
        shares = f"{order.shares:,.4f} acciones" if order.shares is not None else "-"
        typer.echo(f"  {order.ticker}: {order.action} ({shares}) - {order.rule}")
    if not orders:
        typer.echo("  sin ordenes por regla")
    for line in journal_lines:
        if line.startswith("**"):  # el detalle por ticker queda en el informe (Anexo C)
            typer.echo(f"  diario: {line.replace('**', '')}")
    if orders:
        raise typer.Exit(code=2)


@app.command("validar")
def validar(
    config_dir: Annotated[
        Path,
        typer.Option("--config-dir", help="Directorio con factors.yaml y v11.yaml."),
    ] = DEFAULT_CONFIG_DIR,
    cache_dir: Annotated[
        Path | None,
        typer.Option("--cache-dir", help="Donde viven las velas cacheadas. Por defecto cache/bars."),
    ] = None,
    seleccion: Annotated[
        bool,
        typer.Option(
            "--seleccion",
            help="Agrega el backtest point-in-time del screen con estados financieros XBRL de la SEC (la primera vez descarga ~330 tablas, 5-10 min).",
        ),
    ] = False,
    factores: Annotated[
        bool,
        typer.Option(
            "--factores",
            help="Agrega el laboratorio de factores (que predice, a 1/3/6/12 meses) y el backtest del screen por factores (S&P 500 + S&P 400).",
        ),
    ] = False,
    desde: Annotated[str, typer.Option("--desde", help="Inicio del backtest de seleccion (AAAA-MM-DD).")] = "2012-06-01",
    top: Annotated[int, typer.Option("--top", min=3, max=50, help="Candidatos por mes en el backtest de seleccion.")] = 10,
    actualizar: Annotated[
        bool,
        typer.Option(
            "--actualizar",
            help="Rearma el universo historico (miembros del S&P 500/400 de cada mes) y baja velas desde 2006 y dividendos "
            "(la primera vez ~15-30 min; despues offline).",
        ),
    ] = False,
) -> None:
    """Validacion offline de la reforma: backtest de cartera y calibracion de los golpes de estres.

    Usa solo las velas de ``cache/bars`` (~10 s). Escribe ``output/validacion_<fecha>.md`` con la tabla del satelite y de las
    mezclas nucleo + satelite + defensivo contra comprar y mantener SPY, y las peores caidas por canasta. Sirve para revisar
    los parametros de ``config/v11.yaml`` (riesgo, regimen, golpes y topes de estres) cuando cambien. Con ``--seleccion``
    agrega el backtest de la seleccion del screen (puertas + score) con fundamentales historicos de la SEC.
    """
    from swing.services.cartera_backtest import run as run_cartera
    from swing.services.estres_calibracion import run as run_estres
    from swing.services.transicion_backtest import run as run_transicion

    bars_dir = (cache_dir / "bars") if cache_dir is not None else Path(__file__).resolve().parents[2] / "cache" / "bars"
    if not (bars_dir / "SPY.csv").is_file():
        typer.secho(
            f"FALLA  sin velas de SPY en {bars_dir}; corre `swing stats` o `swing screen` primero",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1)
    now = dt.datetime.now()
    history = _historical_universe(bars_dir.parent, refresh=actualizar)
    dividends = DividendsCache(bars_dir.parent / "dividends", offline=True)
    parts = [
        run_cartera(bars_dir, history, dividends.get if history is not None else None),
        run_transicion(bars_dir, history, dividends.get if history is not None else None),
        run_estres(bars_dir, config_dir / "factors.yaml", history),
    ]
    if seleccion:
        from swing.services.seleccion_backtest import run as run_seleccion

        try:
            strategy = load_strategy(config_dir / "strategy.yaml")
            start = dt.date.fromisoformat(desde)
        except (ConfigError, ValueError) as exc:
            typer.secho(f"FALLA  {exc}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1) from exc
        parts.append(
            run_seleccion(
                strategy,
                bars_dir.parent,
                sec_provider_from_project(bars_dir),
                today=dt.date.today(),
                start=start,
                top=top,
                progress=typer.echo,
                history=history,
            )
        )
    if factores:
        from swing.services.factor_lab import run as run_factores

        try:
            strategy_f = load_strategy(config_dir / "strategy.yaml")
            start_f = dt.date.fromisoformat(desde)
        except (ConfigError, ValueError) as exc:
            typer.secho(f"FALLA  {exc}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1) from exc
        parts.append(
            run_factores(
                strategy_f.factores,
                bars_dir.parent,
                sec_provider_from_project(bars_dir),
                today=dt.date.today(),
                start=start_f,
                progress=typer.echo,
            )
        )
    parts.append(f"_Generado {now:%Y-%m-%d %H:%M}. No es asesoria financiera personalizada._")
    text = "\n\n".join(parts)
    target = _output_dir() / f"validacion_{now:%Y%m%d-%H%M%S}.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text + "\n", encoding="utf-8")
    _prune_outputs(target.parent, keep=(target,))
    typer.echo(f"Validacion escrita en {target}")


def _historical_universe(cache_root: Path, *, refresh: bool) -> HistoricalUniverse | None:
    """Universo historico comun de los backtests; con ``refresh`` lo rearma y baja la historia que falte."""
    from swing.services import universo_historico

    today = dt.date.today()
    if refresh:
        history = universo_historico.build(cache_root, today, typer.echo)
        if history is not None:
            universo_historico.prefetch(cache_root, history, today, typer.echo)
        return history
    history = universo_historico.build(cache_root, today, typer.echo, offline=True)
    if history is None:
        typer.secho(
            "  aviso: sin universo historico (corre `swing validar --actualizar` una vez); se usa la cache de velas "
            "con sesgo de supervivencia",
            fg=typer.colors.YELLOW,
        )
    return history


@app.command("backtest-exits")
def backtest_exits(
    config_dir: Annotated[
        Path,
        typer.Option("--config-dir", help="Directorio con strategy, v11 y watchlist."),
    ] = DEFAULT_CONFIG_DIR,
    cache_dir: Annotated[
        Path | None,
        typer.Option("--cache-dir", help="Donde viven las velas cacheadas. Por defecto cache/bars."),
    ] = None,
    horizons: Annotated[
        str,
        typer.Option("--horizons", help="Horizontes en ruedas, separados por coma (126 = ~6 meses)."),
    ] = "126",
    step: Annotated[int, typer.Option("--step", min=5, help="Una entrada por ticker cada N ruedas.")] = 21,
    trend_filter: Annotated[
        bool,
        typer.Option("--trend-filter/--no-trend-filter", help="Entrar solo con el cierre sobre su SMA200."),
    ] = True,
    grid: Annotated[
        bool, typer.Option("--grid", help="Agrega la tabla de sensibilidad break-even x porcentaje.")
    ] = False,
    solutions: Annotated[
        bool,
        typer.Option(
            "--solutions", help="Prueba reglas extra para posiciones que no despegan (tiempo, SMA, canal, endurecer)."
        ),
    ] = False,
    workers: Annotated[int, typer.Option("--workers", min=1, max=32, help="Procesos en paralelo.")] = 8,
    out: Annotated[
        Path | None, typer.Option("--out", help="Archivo de salida (por defecto output/backtest_salidas_*.md).")
    ] = None,
) -> None:
    """Backtest de las reglas de salida (stop, break-even, asegurar ganancia, Chandelier) sobre la cache de velas.

    Herramienta de validacion de la estrategia, no parte del flujo de ``review``. Offline: usa solo ``cache/bars``.
    """
    v11 = load_v11(config_dir / "v11.yaml")
    if v11 is None:
        typer.secho("FALLA  no hay config/v11.yaml", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    try:
        _, watchlist, _ = _load_config(config_dir)
        horizon_list = tuple(int(part) for part in horizons.split(",") if part.strip())
    except (ConfigError, ValueError) as exc:
        typer.secho(f"FALLA  {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    root = cache_dir if cache_dir is not None else Path(__file__).resolve().parents[2] / "cache" / "bars"
    held: list[str] = []
    ledger_file = _ledger_path("v11_ledger.json")
    if ledger_file.is_file():
        import json

        raw = json.loads(ledger_file.read_text(encoding="utf-8"))
        held = list(raw.get("positions", raw)) if isinstance(raw, dict) else []
    history = _historical_universe(root.parent, refresh=False)
    universe = history.tickers if history is not None else exit_backtest.default_universe(watchlist.universe, held)
    typer.echo(
        f"backtest de salidas: {len(universe)} tickers, horizontes {horizon_list}, una entrada cada {step} ruedas"
    )
    if solutions:
        report = exit_backtest.run_solutions_report(
            cache_dir=root,
            tickers=universe,
            universe=history,
            base=v11,
            horizon=horizon_list[0],
            step=step,
            trend_filter=trend_filter,
            workers=workers,
        )
    else:
        report = exit_backtest.run_report(
            cache_dir=root,
            tickers=universe,
            universe=history,
            base=v11,
            horizons=horizon_list,
            step=step,
            trend_filter=trend_filter,
            workers=workers,
            grid=grid,
        )
    target = out if out is not None else _output_dir() / f"backtest_salidas_{dt.datetime.now():%Y%m%d-%H%M%S}.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(report, encoding="utf-8")
    typer.echo(f"Informe escrito en {target}")


@app.command("screen")
def screen(
    config_dir: Annotated[
        Path,
        typer.Option("--config-dir", help="Directorio con strategy, broker, watchlist y themes."),
    ] = DEFAULT_CONFIG_DIR,
    cache_dir: Annotated[
        Path | None,
        typer.Option("--cache-dir", help="Donde viven las velas cacheadas. Por defecto cache/bars."),
    ] = None,
    offline: Annotated[
        bool,
        typer.Option("--offline", help="Solo lee cache; no toca la red."),
    ] = False,
    top: Annotated[
        int | None,
        typer.Option("--top", help="Cuantos candidatos guarda el recomendador. Por defecto strategy.screener.top."),
    ] = None,
    breadth: Annotated[
        str,
        typer.Option("--breadth", help="Conjunto base a rastrear: sp500 (vivo), watchlist o candidates."),
    ] = "sp500",
    out: Annotated[
        Path | None,
        typer.Option("--out", help="Archivo de candidatos. Por defecto state/candidates.json."),
    ] = None,
    md_out: Annotated[
        Path | None,
        typer.Option("--md-out", help="Markdown del informe. Por defecto output/screen_<fecha>_<hora>.md."),
    ] = None,
    portfolio: Annotated[
        Path | None,
        typer.Option(
            "--portfolio",
            help="Export de XTB para no proponer lo que ya tenes. Por defecto el mas nuevo de posiciones/.",
        ),
    ] = None,
    min_score: Annotated[
        float | None,
        typer.Option("--min-score", help="Score compuesto minimo (0-100). Por defecto strategy.screener."),
    ] = None,
) -> None:
    """Recomendador de acciones (funcion 2): tecnico + fundamentales + proyecciones.

    Rastrea un conjunto amplio (el S&P 500 vivo, de Wikipedia, que trae el **sector GICS** y de ahí sale el tema de cada
    ticker), aplica el prefiltro de tendencia/rango de 52 semanas/liquidez/precio, baja los
    **fundamentales y proyecciones** de analistas (yfinance, cacheados en
    `cache/fundamentals/` con TTL) y ordena por **score compuesto** (configurable en
    `fundamentals:` y `screener:` de `strategy.yaml`); deja los mejores en
    `state/candidates.json`. No usa IA externa: la tesis de compra la escribe Claude Code en la
    sesion (skill `revision-cierre`). Con el export de XTB (``--portfolio`` o el
    mas nuevo de ``posiciones/``) no propone lo que ya tenes y avisa si un candidato cae
    en un tema ya sobre ``risk.max_theme_pct``. Escribe el informe legible en
    ``output/screen_<fecha>_<hora>.md`` (o ``--md-out``) y los candidatos en
    ``state/candidates.json`` (o ``--out``).
    """
    # La tesis de compra de la IA es obligatoria en este comando (ya no hay --llm).
    _run_screener(config_dir, cache_dir, offline, top, breadth, out, min_score, portfolio, md_out)


def _held_and_theme_pct(
    portfolio: Path | None,
    universe_themes: Mapping[str, str],
    file_themes: Mapping[str, str],
) -> tuple[set[str], dict[str, float]]:
    """Tickers abiertos y peso por tema, desde el export de XTB (best effort).

    Devuelve ``(set(), {})`` si no hay export, no se puede leer o el broker no reporta
    equity: el screener es util sin cartera y no debe fallar por esto. El tema usa el
    vocabulario del propio screener (sector GICS del universo) para que candidato y
    cartera se midan igual; un ticker fuera del universo cae a ``themes.yaml`` y luego a
    ``sin_tema``. El peso es costo/equity, igual que ``core.portfolio.theme_weights``.
    """
    path = portfolio if portfolio is not None else _newest_report_or_none(_report_dir())
    if path is None or not path.is_file():
        return set(), {}
    try:
        model = load_positions_report(path)
    except (ReportFormatError, OSError) as exc:
        typer.secho(f"  aviso: no se pudo leer {path}: {exc}; sin cruce con la cartera", fg=typer.colors.YELLOW)
        return set(), {}
    held = {to_yahoo_symbol(lot.ticker) for lot in model.lots}
    equity = model.cash_balance_clp + model.open_value_clp
    totals: dict[str, float] = {}
    for position in _group_open(model.lots):
        key = to_yahoo_symbol(position.ticker)
        theme = universe_themes.get(key) or file_themes.get(key) or "sin_tema"
        totals[theme] = totals.get(theme, 0.0) + position.cost_clp
    if equity <= 0.0:
        return held, {}
    return held, {theme: value / equity * 100.0 for theme, value in totals.items()}


def _screen_strategy_context(config_dir: Path) -> tuple[dict[str, float] | None, dict[str, object] | None]:
    """Reglas de tamano v11 y estado de la cartera (del ultimo ``stats`` o ``review``) para el informe del screen."""
    try:
        cfg = load_v11(config_dir / "v11.yaml")
    except ConfigError:
        return None, None
    if cfg is None:
        return None, None
    saved = load_v11_summary(_ledger_path("v11_resumen.json"))
    raw_summary = saved.get("summary")
    summary: dict[str, Any] = raw_summary if isinstance(raw_summary, dict) else {}
    scale = summary.get("entry_risk_scale")
    sizing = {
        "risk_pct": cfg.risk_per_position_pct,
        "stop_mult": cfg.hard_stop_atr_mult,
        "stop_max_pct": cfg.hard_stop_max_pct,
        "weight_cap_pct": cfg.max_weight_open_pct if cfg.max_weight_open_pct is not None else cfg.max_weight_hold_pct,
        "regime_scale": float(scale) if isinstance(scale, (int, float)) else 1.0,
    }
    if not summary:
        return sizing, None
    plan = summary.get("contribution")
    context: dict[str, object] = {
        "date": saved.get("date"),
        "blocks": summary.get("buy_blocks") or [],
        "entry_risk_scale": scale,
        "allocation": summary.get("allocation"),
        "contribution_line": v11_contribution_line(plan) if isinstance(plan, dict) else "",
        "instruments": {
            "nucleo": cfg.core_tickers,
            "oro": cfg.gold_tickers,
            "renta fija": cfg.bond_tickers,
        },
    }
    return sizing, context


def _run_screener(
    config_dir: Path,
    cache_dir: Path | None,
    offline: bool,
    top: int | None,
    breadth: str,
    out: Path | None,
    min_score: float | None,
    portfolio: Path | None = None,
    md_out: Path | None = None,
) -> None:
    """Implementacion del recomendador de acciones (``screen``)."""
    try:
        strategy, watchlist, themes_file = _load_config(config_dir)
    except ConfigError as exc:
        typer.secho(f"FALLA  config: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    factor_cfg = strategy.factores
    factor_mode = factor_cfg.enabled and breadth in {"sp500", "amplio"}
    threshold = (0.0 if factor_mode else strategy.screener.min_composite_score) if min_score is None else min_score
    members: list[Member] = []
    if factor_mode:
        members = broad_members(cache_dir.parent if cache_dir is not None and cache_dir.name == "bars" else cache_dir, offline=offline)
        if factor_cfg.universe == "sp500":
            members = [m for m in members if m.index == "sp500"]
        if not members:
            typer.secho("  aviso: sin universo amplio; uso el screen clasico", fg=typer.colors.YELLOW)
            factor_mode = False
    if factor_mode:
        tickers = tuple(m.ticker for m in members)
        # Los temas de config/themes.yaml (los que usa el tope de tema de v11) mandan; el sector GICS solo completa.
        themes = ThemesConfig(
            themes={**{m.ticker: _factor_theme(m.sector) for m in members}, **themes_file.themes},
            aliases=themes_file.aliases,
        )
        origin = f"factores:{factor_cfg.universe} (S&P 500 + S&P 400)" if factor_cfg.universe == "amplio" else "factores:sp500"
    else:
        tickers, themes, origin = _resolve_universe(breadth, watchlist, themes_file, cache_dir, offline)
    typer.secho(f"universo base: {origin} ({len(tickers)} tickers)", fg=typer.colors.BLUE)

    provider = provider_from_project(cache_dir, offline=offline)
    calendar = SessionCalendar.us()
    today = _last_closed_session(calendar, strategy.data.min_minutes_after_close)
    series, missing = _collect_series(provider, list(tickers), today - dt.timedelta(days=BACKTEST_WARMUP_DAYS), today)
    _warn_jumps(series, SplitsCache(provider.cache.root.parent / "splits", offline=offline))
    frames: dict[str, IndicatorFrame] = {}
    for name, bars in series.items():
        frame = IndicatorFrame.build(bars, strategy)
        if frame is not None:
            frames[name] = frame

    fprovider = fundamentals_provider_from_project(cache_dir, offline=offline)
    factor_views: dict[str, Any] = {}
    control_tickers: list[str] = []
    factor_summary: dict[str, Any] = {}
    if factor_mode:
        ranking = factor_screen.rank(
            members,
            frames,
            provider.cache.root,
            sec_provider_from_project(cache_dir, offline=offline),
            factor_cfg,
            today,
            typer.echo,
            rs_percentiles=relative_strength_percentiles(frames, strategy.gates.rs_lookback_days),
            rs_lookback=strategy.gates.rs_lookback_days,
            themes=themes.themes,
        )
        kept = [c for c in ranking.candidates if (c.composite or 0.0) >= threshold]
        result = DiscoveryResult(
            candidates=tuple(kept), evaluated=ranking.evaluated, kept=len(kept), scored=len(ranking.candidates)
        )
        factor_views = dict(ranking.views)
        control_tickers = list(ranking.passed_tickers)
        factor_summary = {
            "with_factors": ranking.with_factors,
            "passed": ranking.passed,
            "out": ranking.out_reasons,
            "weights": dict(factor_cfg.weights),
        }
        limit = top if top is not None else factor_cfg.top
        # Yahoo solo para el recorte final (revision de EPS, potencial y fecha de resultados).
        fundamentals = fprovider.get_many([c.ticker for c in kept[: limit * 3]], today=today)
    else:
        # Solo los que pasan el tecnico usan fundamentales: pedir el resto es ~500
        # llamadas a Yahoo que no cambian el ranking y exponen al rate-limit.
        fundamentals = fprovider.get_many(list(technical_survivors(frames, strategy)), today=today)
        limit = top if top is not None else strategy.screener.top
        # Se rankea todo lo que pasa y el recorte se hace aca: si el blackout de
        # earnings saca a alguien, entra el siguiente del ranking.
        result = rank_candidates(
            frames, themes.themes, strategy, top=len(frames) or 1, fundamentals=fundamentals, min_score=threshold
        )
        control_tickers = [c.ticker for c in result.candidates]
    blackout = strategy.gates.earnings_entry_blackout_sessions
    correlations = _portfolio_correlations(
        portfolio, provider, series, [c.ticker for c in result.candidates], today, strategy.screener.correlation_sessions
    )
    ranked = apply_diversification(result.candidates, correlations, strategy.screener.diversification_weight)
    candidates: list[DiscoveredCandidate] = []
    in_blackout: list[str] = []
    no_date: list[str] = []
    held_out: list[str] = []
    theme_capped: list[str] = []
    theme_counts: dict[str, int] = {}
    max_per_theme = factor_cfg.max_per_sector if factor_mode else strategy.screener.max_per_theme
    earnings: dict[str, dt.date] = {}
    to_earnings: dict[str, int | None] = {}
    # Cruce con la cartera (best effort): los tickers abiertos no se proponen de nuevo y
    # los temas ya sobre el tope se avisan. Sin export no hay cruce y el screener sigue.
    held, theme_pct = _held_and_theme_pct(portfolio, themes.themes, themes_file.themes)
    if held and strategy.screener.exclude_held:
        typer.secho(f"cartera: {len(held)} posicion(es) abierta(s); no se proponen de nuevo", fg=typer.colors.BLUE)
    # La fuente de earnings existe si se consulto al proveedor (no ``--offline``). Con
    # la fuente viva, una fecha ausente es un hueco y la puerta G6 rechaza como el
    # motor; sin red no se puede saber y el informe declara ``-``.
    source_available = not offline
    # R11: un ticker que salio por stop duro espera ``reentry_cooldown_sessions`` antes de volver.
    reentry_wait: dict[str, int] = {}
    # Fuente primaria: un documento critico o alto de la SEC reciente (o una advertencia de continuidad) saca al
    # candidato antes de proponerlo; entra el siguiente del ranking.
    intel_cfg = strategy.intel
    sec = sec_provider_from_project(cache_dir, offline=offline) if intel_cfg.enabled and intel_cfg.screen_alert_days > 0 else None
    sec_since = today - dt.timedelta(days=intel_cfg.screen_alert_days)
    candidate_intel: dict[str, dict[str, Any]] = {}
    sec_out: list[str] = []
    v11_cfg = load_v11(config_dir / "v11.yaml")
    if v11_cfg is not None:
        reentry_wait = v11_reentry_blocked(load_v11_closed(_ledger_path("v11_ledger.json")), today, v11_cfg)
        for ticker, left in sorted(reentry_wait.items()):
            typer.secho(f"R11: {ticker} salio por stop; faltan {left} sesiones para volver", fg=typer.colors.BLUE)
    for candidate in ranked:
        if len(candidates) >= limit:
            break
        if candidate.ticker in reentry_wait or to_yahoo_symbol(candidate.ticker) in reentry_wait:
            continue
        if strategy.screener.exclude_held and to_yahoo_symbol(candidate.ticker) in held:
            held_out.append(candidate.ticker)
            continue
        if not theme_allowed(candidate.theme, theme_counts, max_per_theme):
            theme_capped.append(candidate.ticker)
            continue
        if sec is not None:
            info = intel_service.sec_info(
                sec,
                candidate.ticker,
                since=sec_since,
                min_severity="media",
                report_day=None,
                going_concern=intel_cfg.screen_check_going_concern,
            )
            blockers = intel_view.screen_blockers(info)
            if blockers:
                sec_out.append(f"{candidate.ticker} ({'; '.join(blockers)})")
                continue
            candidate_intel[candidate.ticker] = info
        earnings.update(_candidate_earnings(provider, [candidate.ticker], offline))
        day = earnings.get(candidate.ticker)
        sessions = sessions_to_earnings(calendar, today, day) if day is not None else None
        to_earnings[candidate.ticker] = sessions
        if strategy.screener.exclude_earnings_blackout:
            rejection = earnings_gate_rejection(
                sessions,
                blackout=blackout,
                source_available=source_available,
                fail_closed=strategy.screener.fail_closed_earnings,
            )
            if rejection is not None:
                if rejection.reason is Reason.EARNINGS_NEAR:
                    in_blackout.append(candidate.ticker)
                else:
                    no_date.append(candidate.ticker)
                continue
        candidates.append(candidate)
        theme_counts[candidate.theme] = theme_counts.get(candidate.theme, 0) + 1

    typer.echo("")
    typer.echo(
        "| score | fund | valor | calidad | crec | proy | upside% | cobert% | datos | RS% | earn (ses) | ADV MUSD | corr | ticker | tema |"
    )
    typer.echo("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for candidate in candidates:
        sessions = to_earnings.get(candidate.ticker)
        earn = "-" if sessions is None else (f"{sessions} !" if sessions <= blackout else str(sessions))
        typer.echo(
            f"| {_num(candidate.composite)} | {_num(candidate.fundamental)} | {_num(candidate.value)} | "
            f"{_num(candidate.quality)} | {_num(candidate.growth)} | {_num(candidate.projections)} | "
            f"{_pct(candidate.target_upside)} | {_num(None if candidate.coverage is None else candidate.coverage * 100)} | "
            f"{candidate.data_quality} | {candidate.rs_percentile:.1f} | "
            f"{earn} | {candidate.adv_usd / 1e6:.1f} | {_num(candidate.correlation)} | {candidate.ticker} | {candidate.theme} |"
        )
    typer.echo("")
    typer.echo(
        f"{len(result.candidates)} pasan tecnico+fundamentales de {result.evaluated} (una clase por empresa); "
        f"{result.scored} con score; guardo {len(candidates)} (score >= {threshold:.0f})."
    )
    if in_blackout:
        typer.secho(
            f"  fuera por earnings dentro del blackout ({blackout} sesiones): {', '.join(in_blackout)}",
            fg=typer.colors.YELLOW,
        )
    if no_date:
        typer.secho(
            f"  fuera por earnings sin fecha (fuente consultada, fail-closed): {', '.join(no_date)}",
            fg=typer.colors.YELLOW,
        )
    if held_out:
        typer.secho(f"  fuera por ya estar en cartera: {', '.join(held_out)}", fg=typer.colors.YELLOW)
    if theme_capped:
        typer.secho(
            f"  fuera por tope de {max_per_theme} candidato(s) por tema: {', '.join(theme_capped)}",
            fg=typer.colors.YELLOW,
        )
    max_theme = v11_cfg.max_theme_pct if v11_cfg is not None else 25.0
    # "sin_tema" junta lo que no tiene tema (ETF del nucleo, oro, otros): no es una concentracion.
    over_cap = {theme: pct for theme, pct in theme_pct.items() if pct > max_theme and theme != "sin_tema"}
    if over_cap and candidates:
        temas = ", ".join(f"{theme} {pct:.1f} %" for theme, pct in sorted(over_cap.items(), key=lambda kv: -kv[1]))
        flagged = [c.ticker for c in candidates if c.theme in over_cap]
        typer.secho(
            f"  aviso: tema(s) sobre el tope {max_theme:.0f} %: {temas}"
            + (f"; candidatos en esos temas: {', '.join(flagged)}" if flagged else ""),
            fg=typer.colors.YELLOW,
        )
    near = sorted(c.ticker for c in candidates if (n := to_earnings.get(c.ticker)) is not None and n <= blackout)
    if near:
        typer.secho(
            f"  aviso: earnings dentro del blackout ({blackout} sesiones): {', '.join(near)}",
            fg=typer.colors.YELLOW,
        )
    if sec_out:
        typer.secho(f"  fuera por alerta de la SEC: {', '.join(sec_out)}", fg=typer.colors.YELLOW)
    if result.rejected:
        muestra = ", ".join(
            f"{r.ticker}({r.reasons[0].reason.value}: {r.reasons[0].detail})" for r in result.rejected[:8]
        )
        typer.secho(f"  rechazados por fundamentales: {muestra}", fg=typer.colors.YELLOW)
    if missing:
        typer.secho(f"  aviso: {len(missing)} ticker(s) sin velas", fg=typer.colors.YELLOW)

    path = out if out is not None else _candidate_path()
    generated_at = dt.datetime.now(dt.UTC)
    settings = {
        "top": limit,
        "min_composite_score": threshold,
        "momentum_weight": strategy.screener.momentum_weight,
        "diversification_weight": strategy.screener.diversification_weight,
        "correlation_sessions": strategy.screener.correlation_sessions,
        "value_mode": strategy.fundamentals.value_mode,
        "min_rs_percentile": strategy.screener.min_rs_percentile,
        "min_coverage": strategy.screener.min_coverage,
        "max_pct_above_sma50": strategy.screener.max_pct_above_sma50,
        "max_per_theme": strategy.screener.max_per_theme,
        "earnings_blackout_sessions": blackout,
    }
    previous_rows = _candidate_rows(path)
    initial_payload = _candidate_payload(candidates, earnings, to_earnings)
    diff = _diff_candidates(previous_rows, initial_payload)
    meta = _candidate_meta(
        generated_at=generated_at,
        today=today,
        origin=origin,
        universe_size=len(tickers),
        settings=settings,
        config_dir=config_dir,
        diff=diff,
    )
    _write_candidates(path, initial_payload, meta)
    typer.echo(f"Candidatos escritos en {path}")
    _echo_diff(diff)

    revisions = {c.ticker: eps_revision(f) if (f := fundamentals.get(c.ticker)) is not None else None for c in candidates}
    if intel_cfg.enabled and intel_cfg.news_enabled and candidates:
        news = news_provider_from_project(cache_dir, offline=offline)
        since_news = dt.datetime.combine(today - dt.timedelta(days=intel_cfg.news_days), dt.time())
        for candidate in candidates:
            raw_news = news.headlines(candidate.ticker, None, days=intel_cfg.news_days)
            selected = news_select(raw_news or [], limit=intel_cfg.news_max_items, since=since_news)
            candidate_intel.setdefault(candidate.ticker, {})["news"] = [h.to_dict() for h in selected]
    weighted = [f for f, w in factor_cfg.weights.items() if w] if factor_mode else []
    tracking_extras = {
        t: {"factors": {f: round(v.percentiles[f], 3) for f in weighted if f in v.percentiles}}
        for t, v in factor_views.items()
    }
    tracking, tracked_days, by_rank, by_revision, vs_control = _screen_tracking(
        provider,
        series,
        candidates,
        today,
        strategy.screener.track_horizons,
        offline,
        revisions,
        extras=tracking_extras,
        control=control_tickers,
        mode="factores" if factor_mode else "clasico",
    )
    sizing, context = _screen_strategy_context(config_dir)
    config_hash = meta.get("config_hash")
    screen_report = ScreenReport(
        today=today,
        generated_at=generated_at,
        universe_source=origin,
        universe_count=len(tickers),
        settings=settings,
        config_hash=str(config_hash) if config_hash else None,
        threshold=threshold,
        limit=limit,
        evaluated=result.evaluated,
        kept=result.kept,
        scored=result.scored,
        candidates=candidates,
        earnings=earnings,
        sessions_to_earnings=to_earnings,
        rejected=result.rejected,
        in_blackout=in_blackout,
        no_date=no_date,
        held_out=held_out,
        theme_capped=theme_capped,
        missing=missing,
        diff=diff,
        candidates_path=str(path),
        tracking=tracking,
        tracked_days=tracked_days,
        tracking_by_rank=by_rank,
        tracking_by_revision=by_revision,
        tracking_vs_control=vs_control,
        sec_out=sec_out,
        intel=candidate_intel,
        revisions=revisions,
        factor_views={t: v for t, v in factor_views.items() if t in {c.ticker for c in candidates}},
        factor_summary=factor_summary,
        sizing=sizing,
        context=context,
        sma50={
            c.ticker: float(frames[c.ticker].sma50.iloc[-1])
            for c in candidates
            if c.ticker in frames and frames[c.ticker].sma50.iloc[-1] == frames[c.ticker].sma50.iloc[-1]
        },
    )
    screen_md = md_out if md_out is not None else _screen_path(generated_at)
    screen_md.parent.mkdir(parents=True, exist_ok=True)
    screen_md.write_text(render_screen_report(screen_report), encoding="utf-8")
    typer.echo(f"Informe escrito en {screen_md}")
    if md_out is None:
        _prune_outputs(_output_dir(), keep=(screen_md,))


def _factor_theme(sector: str) -> str:
    text = sector.strip().lower().replace(" ", "_").replace("-", "_").replace("/", "_")
    return text or "sin_tema"


def _candidate_payload(
    candidates: Sequence[DiscoveredCandidate],
    earnings: Mapping[str, dt.date],
    to_earnings: Mapping[str, int | None],
) -> list[dict[str, object]]:
    """Filas de ``candidates.json`` (ranking determinista; la tesis la escribe Claude Code)."""
    return [
        {
            "ticker": c.ticker,
            "theme": c.theme,
            "rs_percentile": round(c.rs_percentile, 2),
            "momentum": round(c.momentum, 4),
            "composite": None if c.composite is None else round(c.composite, 2),
            "fundamental": None if c.fundamental is None else round(c.fundamental, 2),
            "value": None if c.value is None else round(c.value, 1),
            "quality": None if c.quality is None else round(c.quality, 1),
            "growth": None if c.growth is None else round(c.growth, 1),
            "projections": None if c.projections is None else round(c.projections, 1),
            "coverage": None if c.coverage is None else round(c.coverage, 2),
            "data_quality": c.data_quality,
            "missing_count": len(c.fundamental_notes),
            "fundamental_missing": list(c.fundamental_notes),
            "target_upside_pct": None if c.target_upside is None else round(c.target_upside * 100.0, 2),
            "close": round(c.close, 2),
            "correlation": None if c.correlation is None else round(c.correlation, 2),
            "atr_pct": round(c.atr_pct, 2),
            "earnings_date": earnings[c.ticker].isoformat() if c.ticker in earnings else None,
            "earnings_sessions": to_earnings.get(c.ticker),
        }
        for c in candidates
    ]


def _daily_returns(series: PriceSeries) -> dict[dt.date, float]:
    return {b.date: b.close / a.close - 1.0 for a, b in pairwise(series.bars) if a.close > 0.0}


def _portfolio_correlations(
    portfolio: Path | None,
    provider: YahooDataProvider,
    series: Mapping[str, PriceSeries],
    tickers: Sequence[str],
    today: dt.date,
    sessions: int,
) -> dict[str, float]:
    """Correlacion de cada candidato con la cartera actual (retornos diarios ponderados por valor, ultimas ``sessions``)."""
    path = portfolio if portfolio is not None else _newest_report_or_none(_report_dir())
    if path is None or not path.is_file():
        return {}
    try:
        model = load_positions_report(path)
    except (ReportFormatError, OSError):
        return {}
    weights: dict[str, float] = {}
    for lot in model.lots:
        key = to_yahoo_symbol(lot.ticker)
        weights[key] = weights.get(key, 0.0) + lot.value_clp
    if not weights:
        return {}
    missing = [t for t in weights if t not in series]
    fetched, _ = _collect_series(provider, missing, today - dt.timedelta(days=BACKTEST_WARMUP_DAYS), today)
    held = {t: _daily_returns(s) for t in weights if (s := series.get(t) or fetched.get(t)) is not None}
    return portfolio_correlation(weights, held, {t: _daily_returns(series[t]) for t in tickers if t in series}, sessions)


def _screen_tracking(
    provider: YahooDataProvider,
    series: Mapping[str, PriceSeries],
    candidates: Sequence[DiscoveredCandidate],
    today: dt.date,
    horizons: Sequence[int],
    offline: bool,
    revisions: Mapping[str, float | None] | None = None,
    *,
    extras: Mapping[str, Mapping[str, Any]] | None = None,
    control: Sequence[str] = (),
    mode: str | None = None,
) -> tuple[list[HorizonSummary], int, list[GroupSummary], list[GroupSummary], list[GroupSummary]]:
    """Guarda el top de hoy (si no es ``--offline``) y resume que paso con los anteriores contra el SPY.

    Ademas del total, separa por tramo de puesto (mide el orden del ranking), por revision de EPS (prueba del factor) y
    contra la canasta de control (todo lo que paso los filtros ese dia, sin ordenar).
    """
    path = _ledger_path("diario_screen.jsonl")
    entries = load_journal(path)
    if not offline and candidates:
        new = screen_journal.make_entries(today, candidates, revisions, extras=extras, control=control, mode=mode)
        entries = screen_journal.merge(entries, new)
        save_journal(path, entries)
    if not entries:
        return [], 0, [], [], []
    tops = {str(e.get("ticker")) for e in entries if e.get("kind") != "control"}
    controls = {str(t) for e in entries if e.get("kind") == "control" for t in e.get("tickers") or []}
    wanted = sorted(tops | {"SPY"} | {t for t in controls if t in series})  # el control no se descarga aparte
    missing = [t for t in wanted if t not in series]
    fetched, _ = _collect_series(provider, missing, today - dt.timedelta(days=BACKTEST_WARMUP_DAYS), today)
    prices: dict[str, dict[dt.date, float]] = {}
    for ticker in wanted:
        bars = series.get(ticker) or fetched.get(ticker)
        if bars is not None:
            prices[ticker] = {b.date: b.close for b in bars}
    summary = screen_journal.outcomes(entries, prices, horizons=horizons, today=today)
    by_rank = screen_journal.outcomes_by_rank(entries, prices, horizons=horizons, today=today)
    by_revision = screen_journal.outcomes_by_revision(entries, prices, horizons=horizons, today=today)
    vs_control = screen_journal.outcomes_vs_control(entries, prices, horizons=horizons, today=today)
    return summary, len({str(e.get("date")) for e in entries}), by_rank, by_revision, vs_control


def _candidate_rows(path: Path) -> list[dict[str, object]]:
    """Filas del ``candidates.json`` actual; acepta el formato viejo (lista)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = data.get("candidates") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict)]


def _diff_candidates(
    previous: Sequence[Mapping[str, object]],
    current: Sequence[Mapping[str, object]],
) -> dict[str, object]:
    """Entradas, salidas y cambios de puesto contra la corrida anterior."""
    old = {str(row.get("ticker")): index for index, row in enumerate(previous) if row.get("ticker")}
    new = {str(row.get("ticker")): index for index, row in enumerate(current) if row.get("ticker")}
    return {
        "entered": [ticker for ticker in new if ticker not in old],
        "exited": [ticker for ticker in old if ticker not in new],
        "up": [
            {"ticker": ticker, "from": old[ticker] + 1, "to": new[ticker] + 1}
            for ticker in new
            if ticker in old and new[ticker] < old[ticker]
        ],
        "down": [
            {"ticker": ticker, "from": old[ticker] + 1, "to": new[ticker] + 1}
            for ticker in new
            if ticker in old and new[ticker] > old[ticker]
        ],
    }


def _echo_diff(diff: Mapping[str, object]) -> None:
    """Resume el diff de candidatos sin llenar la consola."""
    parts: list[str] = []
    entered = diff.get("entered")
    exited = diff.get("exited")
    up = diff.get("up")
    down = diff.get("down")
    if isinstance(entered, list) and entered:
        parts.append(f"entran {', '.join(str(t) for t in entered[:6])}")
    if isinstance(exited, list) and exited:
        parts.append(f"salen {', '.join(str(t) for t in exited[:6])}")
    if isinstance(up, list) and up:
        parts.append(f"suben {', '.join(str(item.get('ticker')) for item in up[:6] if isinstance(item, Mapping))}")
    if isinstance(down, list) and down:
        parts.append(f"bajan {', '.join(str(item.get('ticker')) for item in down[:6] if isinstance(item, Mapping))}")
    if parts:
        typer.echo("  diff vs corrida anterior: " + "; ".join(parts) + ".")


def _thesis_summary(statuses: Mapping[str, str]) -> dict[str, int]:
    """Conteo por estado de tesis, sin estados vacios."""
    counts: dict[str, int] = {}
    for status in statuses.values():
        counts[status] = counts.get(status, 0) + 1
    return counts


def _config_hash(config_dir: Path) -> str | None:
    """Hash corto de los YAML que afectan al screener, para comparar corridas."""
    hasher = hashlib.sha256()
    found = False
    for name in ("strategy.yaml", "factors.yaml", "watchlist.yaml", "themes.yaml"):
        path = config_dir / name
        if not path.is_file():
            continue
        found = True
        hasher.update(name.encode("utf-8"))
        hasher.update(path.read_bytes())
    return hasher.hexdigest()[:16] if found else None


def _candidate_meta(
    *,
    generated_at: dt.datetime,
    today: dt.date,
    origin: str,
    universe_size: int,
    settings: Mapping[str, object],
    config_dir: Path,
    diff: Mapping[str, object],
) -> dict[str, object]:
    """Metadatos para reproducir y comparar una corrida del screener."""
    return {
        "generated_at": generated_at.isoformat(timespec="seconds"),
        "data_date": today.isoformat(),
        "universe": {"source": origin, "count": universe_size},
        "settings": dict(settings),
        "config_hash": _config_hash(config_dir),
        "diff": dict(diff),
    }


def _write_candidates(
    path: Path,
    payload: Sequence[Mapping[str, object]],
    meta: Mapping[str, object] | None = None,
) -> None:
    """Escribe ``candidates.json`` con metadatos y la lista de candidatos."""
    document: dict[str, object] = {
        "schema": CANDIDATES_SCHEMA,
        **(dict(meta) if meta is not None else {}),
        "candidates": list(payload),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2), encoding="utf-8")


def _echo_llm_usage(client: object) -> None:
    """Imprime el consumo de tokens de la corrida si el cliente lo expone (best effort)."""
    usage_line = getattr(client, "usage_line", None)
    if callable(usage_line):
        text = usage_line()
        if text:
            typer.echo(f"  {text}")


_NOISY_WARNINGS = ("utcnow", "no default style")


def _silence_noisy_warnings() -> None:
    """Descarta avisos de yfinance/pandas/openpyxl que no accionan nada.

    Un filtro de ``warnings`` no alcanza: yfinance vuelve a activar sus avisos despues y el
    nuestro queda detras. Se intercepta ``showwarning``, que corre siempre al final.
    """
    previous = warnings.showwarning

    def quiet(message, category, filename, lineno, file=None, line=None):  # type: ignore[no-untyped-def]
        if any(token in str(message) for token in _NOISY_WARNINGS):
            return None
        return previous(message, category, filename, lineno, file, line)

    warnings.showwarning = quiet


def main() -> None:
    """Punto de entrada declarado en ``pyproject.toml``."""
    _force_utf8_stdout()
    # Avisos de librerias que no accionan nada y tapan la salida (yfinance/pandas/openpyxl).
    _silence_noisy_warnings()
    try:
        app()
    except KeyboardInterrupt:
        sys.exit(130)
