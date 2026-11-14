# swing-engine (InvestAdvisor)

Asistente de portafolio para acciones reales en XTB (sin apalancamiento, aportes mensuales, patrimonio en CLP).
**Recomienda, nunca ejecuta ordenes.** No es asesoria financiera personalizada.

## Concepto de uso

1. Dejas el export de XTB (`.xlsx`) en `posiciones/` **despues del cierre**.
2. Le escribes **`review`** a Claude Code. Con la skill `revision-cierre` (`.claude/skills/`) hace todo el proceso:
   indicadores, documentos primarios y noticias de las posiciones con alerta, su analisis y el informe con las
   ordenes por regla. Sin API de IA externa.
3. Para buscar compras pides **`screen`**.

El contexto del proyecto para Claude Code esta en [`CLAUDE.md`](CLAUDE.md).

## Estado

**Estrategia v11 codificada, NO VALIDADA.** No hay backtest: ningun parametro tiene evidencia propia. No operes
dinero real confiando en ella. Detalle y linaje en [`docs/ESTRATEGIA_v11.md`](docs/ESTRATEGIA_v11.md).

## Comandos

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[dev]"

.venv\Scripts\swing.exe stats     # ficha por posicion + panel v11 (informe de indicadores)
.venv\Scripts\swing.exe review    # corre stats y propone las ordenes por regla (sale 2 si hay ordenes)
.venv\Scripts\swing.exe screen    # candidatos de compra (calidad + momentum)
```

Cada corrida deja sus informes en `output/` (y borra los anteriores): `review_*.md`, `stats_*.md`,
`resumen_stats_*.md` (pocos KB, para leer rapido) y `screen_*.md`. `--offline` usa solo la cache y no escribe estado.

## Que hace cada comando

- **`stats`:** ficha de cada posicion (valuacion, rentabilidad, tecnico, analistas, lotes, earnings y senales de
  deterioro) y el **panel v11** (stop duro, pesos, riesgo, alarmas, promedio a la baja, re-entrada, splits).
- **`review`:** corre `stats` y genera las unicas ordenes del motor: **R10** stop duro tocado (vender 100 %) y
  **R4b** peso sobre 12 % (recortar a 10 %). Incluye tu analisis (`state/analisis_cierre.md`) si es del ultimo cierre.
- **`screen`:** S&P 500 filtrado por tendencia, F-Score >= 7, margen operativo y FCF positivos, momentum 12-1 en
  el tercio superior y score compuesto; escribe `output/screen_*.md` y `state/candidates.json`.

## Archivos

- `config/v11.yaml` reglas de la estrategia; `config/strategy.yaml` screener, indicadores y datos;
  `config/factors.yaml` mapa del factor IA y temas; `config/themes.yaml`, `config/watchlist.yaml`.
- `state/` (no se versiona): `v11_ledger.json`, `diario_cierre.jsonl`, `analisis_cierre.md`, `candidates.json`.
- `docs/`: `ESTRATEGIA_v11.md`, `USO.md`, `ARQUITECTURA.md`, `PROMPT_CLAUDE_WEB.md` (instrucciones para un Proyecto de
  claude.ai que produce un review pegando el stats) y `archivo/` (decisiones historicas).

## Desarrollo

```powershell
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\ruff.exe check src tests
.venv\Scripts\mypy.exe src/swing
```

`SWING_MAX_WORKERS` (por defecto 4) fija los hilos de descarga; `1` es secuencial.
