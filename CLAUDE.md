# InvestAdvisor (swing-engine)

Asistente de portafolio para un inversionista chileno: acciones reales en XTB, sin apalancamiento, aportes
mensuales, patrimonio en CLP. **Recomienda, nunca ejecuta ordenes.** Las decisiones son del usuario; nada de esto
es asesoria financiera personalizada.

## Como se usa (el concepto)
1. El usuario deja el export de XTB (`.xlsx`) en `posiciones/` **despues del cierre**.
2. El usuario escribe **`review`**. Ejecuta el proceso completo con la skill `/revision-cierre`:
   `swing stats` -> fuentes primarias y noticias de las posiciones con alerta -> tu analisis en
   `state/analisis_cierre.md` (primera linea `Datos al: AAAA-MM-DD`) -> `swing review` -> entrega con enlaces.
   **Claude Code es el validador final**; no se usa ninguna API de IA externa.
3. **`screen`** (compras) queda fuera de `review`: es lento y se pide aparte ("screen" o "busca compras").
4. El usuario no deberia ejecutar comandos sueltos; `swing review` en la terminal solo da el informe determinista.

## Estrategia v11 (unica; fuente: `docs/ESTRATEGIA_v11.md`; parametros: `config/v11.yaml`)
- **Capa 1, riesgo (rigida):** 2 % de riesgo por posicion al *abrir*; stop duro = min(30 %, 3xATR14) bajo el
  ancla; riesgo abierto total <= 12 %; max. 15 posiciones; peso <= 12 % (recorta a 10 %); caja objetivo 10 %
  (blanda); tema <= 25 % y factor IA con tope escalonado (49 -> 44 -> 40 %): solo bloquean compras, **sin ventas
  forzadas**.
- **Capa 2, seleccion (`screen`):** F-Score de Piotroski >= 7, margen operativo > 0, FCF > 0, momentum 12-1 en el
  tercio superior; SPY bajo su SMA200 bloquea compras.
- **Capa 3, salidas:** stop duro tocado => vender 100 % la sesion siguiente (R10); break-even y trailing
  Chandelier desde +1,5R; alarma a -20 % desde la entrada => re-evaluar la tesis en 5 sesiones; promedio a la
  baja (R9) y re-entrada tras un stop (R11, 10 sesiones) se avisan.
- Las posiciones previas a v11 reciben un stop nuevo desde la primera sesion v11 (`state/v11_ledger.json`, solo se
  escribe desde `start_date`).
- Cada recomendacion se etiqueta **REGLA** (obligatoria, cita regla y cifra) o **JUICIO** (discutible, con el mejor
  argumento contrario). Conviccion 4, 6 u 8.

## Comandos
```powershell
.venv\Scripts\swing.exe stats      # ficha por posicion + panel v11
.venv\Scripts\swing.exe review     # ordenes por regla (sin IA); sale 2 si hay ordenes
.venv\Scripts\swing.exe screen     # candidatos de compra
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\ruff.exe check src tests
.venv\Scripts\mypy.exe src/swing
```
Cada corrida borra los informes anteriores de `output/`. El `stats` deja ademas `output/resumen_stats_*.md` (pocos
KB: panel v11, earnings y documentos primarios): leelo en vez del stats completo. Con `--offline` no se escribe
ningun ledger ni el diario. `state/diario_cierre.jsonl` es el diario de decisiones (forward-test): `review` imprime
lo ocurrido desde fotos de >= 5 sesiones; usalo al validar.
**Tras cada `review`, `stats` o `screen`, entrega siempre el enlace al informe generado** (link markdown con la
ruta relativa en `output/`) para que el usuario lo abra con un clic.

## Mapa del codigo
- `core/` puro (sin disco ni red): `v11.py` (reglas), `review.py` (ordenes e informe), `stats.py`, `discovery.py`,
  `fundamentals.py`, `piotroski.py`, `frame.py`, `journal.py`, `analysis.py`, `report.py`.
- `adapters/` I/O: Yahoo, Finviz, TradingEconomics, cache, export de XTB, config (`config_loader.py`), `http.py`,
  `parallel.py`.
- `services/` orquestacion (`stats.py`, `v11_state.py`, `journal.py`, `screen_support.py`); `cli.py` solo comandos.
- `config/v11.yaml` = reglas; `config/strategy.yaml` = screener, indicadores y datos.
- `docs/PROMPT_CLAUDE_WEB.md`: prompt equivalente para claude.ai; mantenerlo en sincronia con `config/v11.yaml`.
- Historial de versiones anteriores: `docs/archivo/` (no rige).

## Reglas de trabajo
- No ejecutar ordenes ni mover dinero; no pedir ni guardar claves en el chat.
- `state/`, `output/`, `cache/`, `posiciones/` y `.secrets/` no se versionan.
- Los tests no deben escribir en `state/` (hay un aislamiento en `tests/conftest.py`).
- Cambios de reglas: editar `config/v11.yaml` y `docs/ESTRATEGIA_v11.md` juntos.
- Estado: **NO VALIDADO** (sin backtest). No afirmar que la estrategia funciona.
