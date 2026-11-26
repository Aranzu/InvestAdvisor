# InvestAdvisor (swing-engine)

Asistente de portafolio para un inversionista chileno: acciones reales en XTB, sin apalancamiento, aportes
mensuales, patrimonio en CLP. **Recomienda, nunca ejecuta ordenes.** Las decisiones son del usuario; nada de esto
es asesoria financiera personalizada.

## Como se usa (el concepto)
1. El usuario deja el export de XTB (`.xlsx`) en `posiciones/` **despues del cierre**.
2. El usuario escribe **`review`**. Ejecuta el proceso completo con la skill `/revision-cierre`:
   `swing stats` -> documento primario y noticias de **todas** las posiciones (en paralelo) -> autorrevision
   -> tu analisis en `state/analisis_cierre.md` (primera linea `Datos al: AAAA-MM-DD`) -> `swing review` (avisa
   si falta cobertura) -> entrega con enlaces. El usuario no debe tener que pedir "revisa lo pendiente".
   **Claude Code es el validador final**; no se usa ninguna API de IA externa.
3. **`screen`** (compras) queda fuera de `review`: es lento y se pide aparte ("screen" o "busca compras"). Muestra el estado de la cartera
   para comprar (bloqueos, regimen, asignacion, destino del aporte, instrumentos), y por candidato la **entrada sugerida** (orden limite: retroceso de 1 x ATR, sin bajar de la SMA50), el stop y el peso maximo v11.
   **`validar`** (offline, ~10 s) revisa los parametros: backtest de cartera y calibracion de los golpes de estres.
4. El usuario no deberia ejecutar comandos sueltos; `swing review` en la terminal solo da el informe determinista.

## Estrategia v11 (unica; fuente: `docs/ESTRATEGIA_v11.md`; parametros: `config/v11.yaml`)
- **Capa 1, riesgo (reforma 2026-11-20, `docs/BACKTEST_CARTERA.md`):** 1 % de riesgo por posicion al *abrir* (peso <= 8 %);
  stop duro = min(30 %, 5xATR14) bajo el ancla; max. 12 posiciones; **presupuesto de perdida en estres <= 30 %** (golpes por
  bloque calibrados en `docs/CALIBRACION_ESTRES.md`); peso <= 10 %, tema <= 25 % y factor IA <= 30 %; caja objetivo 10 % (blanda);
  estructura objetivo: nucleo (ETF S&P 500) 35 %, satelite ~30 %, defensivo (oro y renta fija) 20 %, caja 10-15 %. Todo eso solo
  bloquea compras o sugiere recortes oportunistas semanales (~2 %/mes del satelite, solo en rebotes sobre la SMA20, sin plazo) y una escalera opcional de ordenes limite del exceso (desde tu precio de entrada hacia arriba, +5/+10/+15 %; plan opcion B: vender completas AMAT, SPCX, SNDK y MUX, reducir el exceso de NVDA, AMD y GROY a 8 % y dejar AVGO, ASML y MU): **no hay ventas forzadas ni horizonte**. Se vende por
  stop (R10) o por tesis rota con evidencia primaria.
- **Capa 2, seleccion (`screen`):** F-Score de Piotroski >= 7, margen operativo > 0, FCF de 12 meses > 0, momentum 12-1 en el
  tercio superior (filtra, no suma al score); orden: 85 % fundamental (valor vs industria/sector y FCF/capitalizacion, analistas solo 10 %) y
  15 % baja correlacion con la cartera; el top se sigue a 20 y 60 sesiones (`state/diario_screen.jsonl`); SPY bajo su SMA200: compras a **medio riesgo** (ya no se bloquean) y el aporte va a caja.
- **Capa 3, salidas:** stop duro tocado => vender 100 % la sesion siguiente (R10); trailing Chandelier de 5xATR14
  desde +1R sobre tu entrada (sin break-even; ver `docs/ESTRATEGIA_v11.md`); alarma a -20 % desde la entrada =>
  re-evaluar la tesis en 5 sesiones; posicion **ESTANCADA** (60+ ruedas y < +5 %, sin alarma) => veredicto de tesis escrito, sin vender; promedio a la baja (R9) y re-entrada tras un stop (R11, 10 sesiones) se avisan.
- Las posiciones previas a v11 reciben un stop nuevo desde la primera sesion v11 (`state/v11_ledger.json`, solo se
  escribe desde `start_date`).
- `review` lista como **desvio** toda compra (abierta o cerrada el mismo dia) desde `start_date` hecha con compras bloqueadas.
- Nucleo y defensivo estan en `config/v11.yaml` (`core_tickers`, `gold_tickers`, `bond_tickers`); los aportes van primero ahi. Falta
  comprar los instrumentos y verificar su ticker exacto en XTB.
- Cada recomendacion se etiqueta **REGLA** (obligatoria, cita regla y cifra) o **JUICIO** (discutible, con el mejor
  argumento contrario). Conviccion 4, 6 u 8.

## Comandos
```powershell
.venv\Scripts\swing.exe stats      # ficha por posicion + panel v11
.venv\Scripts\swing.exe review     # ordenes por regla (sin IA); sale 2 si hay ordenes
.venv\Scripts\swing.exe screen     # candidatos de compra
.venv\Scripts\swing.exe backtest-exits --grid   # backtest de las reglas de salida (offline, ~1 min)
.venv\Scripts\swing.exe validar   # backtest de cartera + calibracion de estres (offline, ~10 s; cuarta funcion)
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\ruff.exe check src tests
.venv\Scripts\mypy.exe src/swing
```
Cada corrida borra los informes anteriores de `output/`. El `stats` deja ademas `output/resumen_stats_*.md` (pocos
KB: panel v11, earnings y documentos primarios): leelo en vez del stats completo. Con `--offline` no se escribe
ningun ledger ni el diario. `stats` y `review` usan la ultima sesion cerrada (cierre de NY + 90 min;
en Chile 19:30 de noviembre a marzo). `state/diario_cierre.jsonl` es el diario de decisiones (forward-test): `review` imprime
lo ocurrido desde fotos de >= 5 sesiones; usalo al validar.
**Tras cada `review`, `stats` o `screen`, entrega siempre el enlace al informe generado** (link markdown con la
ruta relativa en `output/`) para que el usuario lo abra con un clic.

## Mapa del codigo
- `core/` puro (sin disco ni red): `v11.py` (reglas), `review.py` (ordenes e informe), `stats.py`, `discovery.py`,
  `fundamentals.py`, `piotroski.py`, `frame.py`, `journal.py`, `screen_journal.py`, `analysis.py`, `report.py`.
- `adapters/` I/O: Yahoo, Finviz, TradingEconomics, cache, export de XTB, config (`config_loader.py`), `http.py`,
  `parallel.py`.
- `services/` orquestacion (`stats.py`, `v11_state.py`, `journal.py`, `screen_support.py`, `cartera_backtest.py`, `estres_calibracion.py`); `cli.py` solo comandos.
- Estado persistido: `state/v11_ledger.json` (stops), `state/v11_resumen.json` (bloqueos, asignacion y regimen del ultimo `stats`/`review`, que `screen` lee).
- `config/v11.yaml` = reglas; `config/strategy.yaml` = screener, indicadores y datos.
- `docs/PROMPT_CLAUDE_WEB.md`: prompt equivalente para claude.ai; mantenerlo en sincronia con `config/v11.yaml`.
- Historial de versiones anteriores: `docs/archivo/` (no rige).

## Reglas de trabajo
- No ejecutar ordenes ni mover dinero; no pedir ni guardar claves en el chat.
- `state/`, `output/`, `cache/`, `posiciones/` y `.secrets/` no se versionan.
- Los tests no deben escribir en `state/` (hay un aislamiento en `tests/conftest.py`).
- Cambios de reglas: editar `config/v11.yaml` y `docs/ESTRATEGIA_v11.md` juntos.
- Estado: **seleccion NO VALIDADA**. Validado solo el tamano, el regimen y las salidas (backtest de cartera y de salidas con sesgo de
  supervivencia, sin F-Score ni 2008; `swing validar`). No afirmar que la estrategia funciona.
