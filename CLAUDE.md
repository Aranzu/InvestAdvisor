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
   Por defecto es el **screen por factores** (S&P 500 + S&P 400, percentiles por sub-industria) y trae por candidato valor razonable contra su
   historia, crecimiento implicito en el precio (DCF inverso), borrador de tesis y lo que la invalida: tu papel es juzgarlo.
   **`validar`** (offline, ~20 s) revisa los parametros: backtest de cartera y calibracion de los golpes de estres;
   `validar --seleccion` agrega el backtest point-in-time del screen con estados financieros XBRL de la SEC (la primera vez descarga ~5-10 min).
4. **Fuentes automaticas** (`intel` en `config/strategy.yaml`): `stats`/`review` traen solos los documentos de la SEC de 30 dias
   con su gravedad (PRIMARIA), el comunicado de resultados en EDGAR, la advertencia de continuidad, titulares de Google News
   (SECUNDARIA) y el estado de la tesis de cada posicion contra `state/tesis.yaml` (ROTA / REVISAR / EN RIESGO / INTACTA; ninguno vende).
   `review` guarda tus recomendaciones en `state/diario_juicio.jsonl` y mide sus aciertos a 20/60 sesiones (Anexo D). Tu papel es
   **juzgar** esa informacion (y completar `motivo`/`invalida` de las tesis nuevas), no volver a buscarla.
5. El usuario no deberia ejecutar comandos sueltos; `swing review` en la terminal solo da el informe determinista.

## Estrategia v11 (unica; fuente: `docs/ESTRATEGIA_v11.md`; parametros: `config/v11.yaml`)
- **Capa 1, riesgo (reforma 2026-11-20, `docs/BACKTEST_CARTERA.md`):** 1 % de riesgo por posicion al *abrir* (peso <= 8 %);
  stop duro = min(30 %, 5xATR14) bajo el ancla; max. 12 posiciones; **presupuesto de perdida en estres <= 30 %** (golpes por
  bloque calibrados en `docs/CALIBRACION_ESTRES.md`); peso <= 10 %, tema <= 25 % y factor IA <= 30 %; caja objetivo 5 % (blanda);
  estructura objetivo (reforma 2026-12-09, `docs/BACKTEST_CARTERA.md`): nucleo (ETF S&P 500) 60 %, defensivo (oro y renta fija) 25 %,
  **satelite <= 10 %** (sobre el tope: sin compras de acciones salvo el bolsillo libre de 3 %; el aporte va a nucleo y defensivo; las
  posiciones salen por stop o tesis rota y no se reemplazan), caja ~5 %. Todo eso solo
  bloquea compras. **R15 (2026-12-09):** el satelite baja de ~94 % a **25 % en 6 tramos mensuales desde enero de 2027** (metas: ene 82,5, feb 71,0, mar 59,5, abr 48,0, may 36,5, jun 25 %; despues a 10 % solo con aportes y stops; en diciembre solo se vende lo fundado: MUX por tesis rota): cada mes `review` pide vender lo que exceda la meta, primero las ventas completas elegidas (hoy solo MUX) y luego recortando desde la posicion de mayor peso, sin esperar rebotes; mientras rige reemplaza al recorte oportunista y a la escalera de ordenes limite, y el aporte va entero a nucleo y defensivo (evidencia: backtest de transicion en `docs/BACKTEST_CARTERA.md`). Se vende por
  stop (R10) o por tesis rota con evidencia primaria.
- **Capa 2, seleccion (`screen`, por factores desde 2026-12-06):** S&P 500 + S&P 400; filtros solo de riesgo (utilidad operativa y FCF
  de 12 meses > 0, sobre SMA200, liquidez, capitalizacion); score = percentiles dentro de la sub-industria con pesos de `factores` en
  `config/strategy.yaml` (accruals 2, SUE 1, aceleracion de ventas 1, momentum 12-1 1, FCF yield 1). `validar --factores` (sin sesgo de supervivencia:
  membresia historica, retornos con dividendos) no encontro ningun factor significativo en 2012-2026 y el screen no le gana al SPY: sirve para
  proponer ideas con valoracion y tesis, no como fuente de retorno extra; bancos y aseguradoras sin factores de caja; cada corrida guarda una canasta de control, maximo 3 por sector; 85 % score y
  15 % baja correlacion con la cartera (`factores.enabled: false` vuelve al screen anterior con F-Score >= 7); fuera los candidatos con documento critico/alto de la SEC en 120 dias; el top se sigue a 20 y 60
  sesiones, tambien por tramo de puesto y por revision de EPS (`state/diario_screen.jsonl`; la revision entra al score solo con `use_revisions`); SPY bajo su SMA200: compras a **medio riesgo** (ya no se bloquean) y el aporte va a caja.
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
.venv\Scripts\swing.exe validar   # backtest de cartera + calibracion de estres (offline, ~20 s; cuarta funcion)
.venv\Scripts\swing.exe validar --actualizar   # rearma el universo historico y baja velas desde 2006 y dividendos (mensual)
.venv\Scripts\swing.exe validar --seleccion   # + backtest de la seleccion con XBRL de la SEC
.venv\Scripts\swing.exe validar --factores --desde 2012-01-01   # + laboratorio de factores y backtest del screen por factores (~20 min)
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
  `fundamentals.py`, `piotroski.py`, `frame.py`, `journal.py`, `screen_journal.py`, `analysis.py`, `report.py`,
  `sec_filings.py` (gravedad de documentos SEC), `news.py`, `thesis.py`, `intel.py` (presentacion), `judgment_journal.py`,
  `seleccion_backtest.py`, `factores.py` (19 factores point-in-time, percentiles por sub-industria, score, valor razonable y DCF inverso; bancos y aseguradoras sin factores de caja), `membership.py` (membresia historica de los indices).
- `adapters/` I/O: Yahoo, Finviz, TradingEconomics, SEC EDGAR (`sec_edgar.py`, cache en `cache/sec/`; agente generico o
  `SEC_USER_AGENT`), Google News (`news.py`), cache, export de XTB, config (`config_loader.py`), `http.py`, `parallel.py`.
- `services/` orquestacion (`stats.py`, `v11_state.py`, `journal.py`, `screen_support.py`, `cartera_backtest.py`, `transicion_backtest.py` (caminos de venta desde una cartera concentrada), `estres_calibracion.py`, `intel.py`, `thesis.py`, `seleccion_backtest.py`, `xbrl_data.py` (tablas XBRL anuales y trimestrales), `factor_lab.py` (`validar --factores`), `factor_screen.py` (screen por factores en vivo), `universo_historico.py` (universo point-in-time comun de los backtests: miembros S&P 500/400 de cada mes + las que salieron y siguen cotizando, `cache/universe/historico.json`; `validar --actualizar` lo rearma y baja velas desde 2006)); `cli.py` solo comandos.
  `adapters/universe.py` arma el universo amplio (S&P 500 + S&P 400 con sector y sub-industria GICS, `cache/universe/amplio.json`) y la tabla de altas y bajas (`cambios.json`); `adapters/dividends.py`, los dividendos para retornos totales (`cache/dividends/`) y los splits publicados (`cache/splits/`, confirman los saltos de precio).
- Estado persistido: `state/v11_ledger.json` (stops), `state/v11_resumen.json` (bloqueos, asignacion y regimen del ultimo `stats`/`review`, que `screen` lee),
  `state/tesis.yaml` (tesis por posicion; el motor siembra las nuevas), `state/diario_juicio.jsonl` (recomendaciones del validador).
- `config/v11.yaml` = reglas; `config/strategy.yaml` = screener, indicadores y datos.
- `docs/PROMPT_CLAUDE_WEB.md`: prompt equivalente para claude.ai; mantenerlo en sincronia con `config/v11.yaml`.
- Historial de versiones anteriores: `docs/archivo/` (no rige).

## Reglas de trabajo
- No ejecutar ordenes ni mover dinero; no pedir ni guardar claves en el chat.
- `state/`, `output/`, `cache/`, `posiciones/` y `.secrets/` no se versionan.
- Los tests no deben escribir en `state/` (hay un aislamiento en `tests/conftest.py`).
- Cambios de reglas: editar `config/v11.yaml` y `docs/ESTRATEGIA_v11.md` juntos.
- Estado: **seleccion NO VALIDADA**. Backtests sin sesgo de supervivencia (2026-12-06; universo historico 2006-2026 con 2008, costos de
  XTB y dividendos; `docs/BACKTEST_CARTERA.md`): el satelite por momentum rinde 3,5 % anual contra 10,2 % del SPY y solo baja la caida
  (-30 % contra -55 %); F-Score y factores no le ganan al SPY; el stop de 5 x ATR recorta la cola. No afirmar que la estrategia funciona.
