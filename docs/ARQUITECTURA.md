# Arquitectura

Tres comandos (`stats`, `review`, `screen`) sobre una sola estrategia (`docs/ESTRATEGIA_v11.md`). El motor es
determinista; la validacion final (tesis, fuentes primarias, noticias) la hace Claude Code en la sesion. No hay
ninguna API de IA externa y el motor **nunca ejecuta ordenes**.

## Capas

```
core/       logica pura: sin disco, sin red, sin importar adapters/ (un test lo verifica)
adapters/   I/O: Yahoo, Finviz, TradingEconomics, cache de velas, export de XTB, config (YAML), descargas en paralelo
services/   orquestacion: armado del stats, estado v11, diario, rutas, apoyos de screen (no importa cli)
cli.py      comandos (Typer): stats, review, screen
```

## Flujo de cada comando

**`stats`** (`services/stats.collect_stats`): lee el export de XTB, valua la cartera, baja velas y fundamentales
(en paralelo), calcula tecnicos y campos por posicion, evalua las reglas v11 (`core/v11.evaluate`) y escribe
`stats_*.md` (informe completo), `resumen_stats_*.md` (compacto) y, con `--json`, el JSON estructurado.

**`review`**: corre `stats` y, desde el panel v11, arma las ordenes por regla (`core/review.build_orders`):
**R10** stop duro tocado y **R4b** peso sobre el maximo. Escribe `review_*.md` (`core/review.render_review`) con el
analisis del validador (`state/analisis_cierre.md`, solo si su fecha es la del ultimo cierre), el panel, las alertas
y el diario. Sale con 2 si hay ordenes.

**`screen`** (`core/discovery`): universo S&P 500 -> prefiltro tecnico (SMA200, rango de 52 semanas, liquidez,
extension) y momentum 12-1 -> fundamentales (cache con TTL) con la puerta de calidad (F-Score `core/piotroski`,
margen operativo, FCF) -> score compuesto -> recorte (tema, earnings, ya en cartera, R11). Escribe `screen_*.md`
y `state/candidates.json`.

## Modulos principales

| Modulo | Rol |
|---|---|
| `core/v11.py` | reglas v11: stop duro, break-even, Chandelier, pesos, riesgo, alarma -20 %, R9, R11, splits, factor IA |
| `core/review.py` | ordenes por regla e informe del review |
| `core/stats.py` | modelo `StatsReport`, campos y render del stats |
| `core/discovery.py`, `core/fundamentals.py`, `core/piotroski.py`, `core/frame.py` | screener y calidad |
| `core/journal.py` | diario de decisiones (forward-test) |
| `core/analysis.py`, `core/report.py`, `core/equity_curve.py` | valuacion de la cartera y curva ajustada por aportes |
| `core/market_context.py`, `core/commodities.py`, `core/dataquality.py`, `core/calendar.py` | contexto de mercado, calidad de datos y sesiones |
| `services/v11_state.py`, `services/journal.py` | persistencia de `state/v11_ledger.json` y `state/diario_cierre.jsonl` |
| `adapters/http.py`, `adapters/parallel.py` | reintentos 429/5xx y descargas en hilos acotados |

## Configuracion

- `config/v11.yaml`: **todas las reglas de la estrategia** (riesgo, stops, salidas, factor IA, re-entrada).
- `config/strategy.yaml`: parametros del screener, indicadores, regimen informativo y frescura de datos.
- `config/factors.yaml`: mapa del factor IA y temas; `config/themes.yaml` y `config/watchlist.yaml`.

El tope del factor IA de `factors.yaml` se reemplaza en cada corrida por el escalon vigente de `v11.yaml`.

## Estado y datos

`state/` no se versiona (`v11_ledger.json`, `diario_cierre.jsonl`, `analisis_cierre.md`, `candidates.json`).
`cache/` guarda velas (CSV), fundamentales (JSON con TTL de 1 dia, `CACHE_SCHEMA`) y datos de Finviz/TE.

## Decisiones de diseno

- El ledger v11 solo se escribe desde `start_date` y nunca con `--offline`: un stop "que solo sube" no debe subir
  con precios viejos.
- Un ticker que sale de la cartera por stop queda registrado (R11); uno sin precio un dia conserva su ancla.
- Los splits se detectan por continuidad del **valor** de la posicion (precio / n con valor casi igual).
- El documento primario del ultimo reporte se liga a la fecha de resultados (8-K/6-K de 1 dia antes a 5 despues;
  10-Q/10-K hasta 75 dias despues); sin coincidencia no se enlaza nada.
- Historial de decisiones de versiones anteriores: `docs/archivo/DECISIONES_historico.md`.
