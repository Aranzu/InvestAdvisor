# Guia de uso

El motor **recomienda, nunca ejecuta**: tu colocas las ordenes en el broker.

## Flujo diario

1. Deja el export de XTB en `posiciones/` despues del cierre (toma el mas nuevo, o `--portfolio`).
2. Escribe **`review`** a Claude Code. Hace, en orden:
   1. `swing stats`: indicadores y panel v11 (lee `output/resumen_stats_*.md`).
   2. Abre los documentos primarios (8-K/10-Q) de las posiciones con alerta y busca noticias.
   3. Escribe su analisis en `state/analisis_cierre.md` (primera linea `Datos al: AAAA-MM-DD`).
   4. `swing review`: ordenes por regla + ese analisis en el Veredicto.
   5. Te entrega los enlaces a los informes, las ordenes y las decisiones que necesita de ti.
3. Para compras, pide **`screen`**: solo tiene sentido si no hay bloqueos (mas de 15 posiciones, riesgo abierto sobre
   12 %, factor o tema sobre su tope, modo defensivo o SPY bajo su SMA200).

## Alternativa en claude.ai (sin Claude Code)

`docs/PROMPT_CLAUDE_WEB.md` es el prompt para un Proyecto de claude.ai: pegas `resumen_stats_*.md` (y el `stats_*.md` si hay alertas)
y escribes `review` para obtener un informe equivalente. El Panel v11 del stats es su unica fuente de stops; si cambias una
regla, actualiza `config/v11.yaml`, `docs/ESTRATEGIA_v11.md` y la tabla de parametros del prompt a la vez.

## Comandos

```powershell
.venv\Scripts\swing.exe stats --offline   # ficha con lo que haya en cache, sin red ni estado
.venv\Scripts\swing.exe review            # sale 0 sin ordenes, 2 si hay ordenes por regla (no es un error)
.venv\Scripts\swing.exe review --stop-tipo orden   # si tus stops son ordenes reales en XTB
.venv\Scripts\swing.exe screen --top 10
```

## Salida

Todo en `output/`; cada corrida borra los informes anteriores (`stats_*`, `resumen_stats_*`, `review_*`, `screen_*`).
`stats` imprime ademas el informe completo; `--json` agrega el JSON estructurado.

## Estado que se guarda (`state/`, no se versiona)

- `v11_ledger.json`: stop duro por ticker (solo sube), anclas y salidas por stop. Se escribe desde `start_date` de
  `config/v11.yaml` y no con `--offline`. La primera corrida ancla las posiciones previas a su precio de ese dia.
- `diario_cierre.jsonl`: una foto por posicion y dia; `review` muestra lo ocurrido desde fotos de >= 5 sesiones.
- `analisis_cierre.md`: el analisis del validador (solo se usa si su fecha coincide con el ultimo cierre).
- `candidates.json`: salida de `screen`.

## Rendimiento

Velas y fundamentales se bajan en paralelo (4 hilos; `SWING_MAX_WORKERS=1` para secuencial). Referencia con cache
tibia: `review` ~35 s y `screen` ~40 s; en frio, `review` ~2 min y `screen` tardaba ~9 min (medido antes de paralelizar).

## Fuentes de datos

Yahoo (velas, fundamentales, analistas, earnings) y Finviz/TradingEconomics (campos que Yahoo no publica) se leen por
HTTP; Finviz y TradingEconomics reintentan 429/5xx. XTB no tiene API publica activa (su xAPI se desactivo en 2025): el
export `.xlsx` es la unica entrada de posiciones. El `stats` marca los datos incompletos y los indicadores sospechosos
(por ejemplo un benchmark con una variacion implausible); una cifra de reporte siempre se confirma en el documento primario.
