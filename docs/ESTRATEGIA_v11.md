# Estrategia v11 (la unica estrategia del proyecto)

Estado: **codificada; la seleccion NO esta validada**. Reformada el 2026-11-20 (ver `docs/PROPUESTA_REFORMA_v12.md` y
`docs/BACKTEST_CARTERA.md`): riesgo coherente, presupuesto de estres, sin ventas por topes y sin horizonte. Es una sintesis
de metodos conocidos, no un sistema derivado de una sola fuente. Los parametros viven en `config/v11.yaml`.

## Principios
- Tres capas: **riesgo de cuenta** (rigida), **seleccion** (calidad + momentum) y **salidas** (stop duro,
  break-even, trailing y alarma de tesis).
- El codigo calcula y senala; **Claude Code valida** (tesis, fuentes primarias, noticias) y el usuario decide.
  No se usa ninguna API de IA externa.
- Solo hay **una** clase de orden del motor: **R10** (stop duro tocado). Ademas, desde el 2026-12-09 rige **R15**: el satelite baja a
  25 % en **6 tramos mensuales** (venta del tramo del mes, sin esperar rebotes) y de ahi a su tope de 10 % solo con aportes y stops. Lo demas es aviso, sugerencia o bloqueo de
  compras. Se vende por stop, por el tramo de R15 o por tesis rota con evidencia primaria (juicio, con su argumento contrario).

## Decisiones del usuario
- Riesgo **1 %** por posicion, stop duro 30 %, maximo **12 posiciones**, peso maximo al abrir 8 % (reforma 2026-11-20).
- **Sin horizonte ni fecha de liquidacion** (decision del 2026-11-20): la estrategia no tiene plazo y no hay prisa
  por vender.
- Factor IA: hasta el 2026-12-08 se queria **reducir sin forzar cierres** en mal momento. **Decision del 2026-12-09:** se reduce el
  satelite a 25 % en 6 tramos mensuales desde enero de 2027 (R15), tambien con posiciones en perdida: el backtest de transicion (`docs/BACKTEST_CARTERA.md`) mostro
  el mismo retorno que no vender, con menos caida y sin la cola mala; la regla anterior (2 %/mes en rebotes) equivalia a no hacer nada.
- Revision diaria de alarmas tras el cierre; entre alarmas no se opera.
- **Estructura (decision del 2026-12-09):** nucleo (ETF S&P 500) 60 %, defensivo (oro y renta fija) 25 %, satelite (acciones) **<= 10 %**,
  caja ~5 %. Motivo: el backtest sin sesgo de supervivencia (`docs/BACKTEST_CARTERA.md`) mostro que el satelite por momentum rinde
  3,5 % anual contra 10,2 % del SPY y solo baja la caida; 35/30/35 dio 6,3 % con -30 % de caida y 55 SPY / 45 defensivo 7,7 % con
  -34 %. El nucleo lleva el retorno. El satelite baja con **R15** (a 25 % en 6 tramos mensuales desde enero de 2027, luego con aportes), sin compras de acciones mientras este sobre su tope;
  las posiciones que salen no se reemplazan y los aportes van al nucleo y al defensivo. El filtro de tendencia sobre
  el nucleo (a caja con SPY bajo su SMA200 a fin de mes: 8,5 % anual y -28 % de caida en el backtest) **no se adopto**: queda como
  opcion, pendiente de su efecto tributario y de las salidas falsas.

## Capa 1. Riesgo de cuenta (rigida)
| Id | Regla | Valor |
|---|---|---|
| R1 | Perdida maxima por posicion (entrada a stop duro): define el tamano **al abrir** (peso = 1 % / distancia al stop, con tope 8 %). En posiciones abiertas solo avisa, no recorta | 1 % del patrimonio |
| R2 | Stop duro | el menor entre 30 % bajo el ancla y **5 x ATR(14)** bajo el ancla |
| R3 | **Presupuesto de perdida en estres** = peso de cada bloque x su golpe: factor IA 50 %, resto de acciones 35 %, nucleo 35 %, oro 20 %, renta fija 3 % (`docs/CALIBRACION_ESTRES.md`; reemplaza al riesgo abierto, que solo informa) | <= 30 % del patrimonio; sobre el tope: sin compras en el satelite y el aporte al defensivo y al nucleo, sin ventas forzadas |
| R4 | Peso al abrir | riesgo / distancia al stop, maximo 8 % (3,3 % con stop de 30 %); la mitad del riesgo si SPY esta bajo su SMA200 |
| R4b | Peso maximo en mantencion | 10 %. **No es orden**: el review sugiere **recortes oportunistas** semanales, sin plazo (ver abajo) |
| R5 | Numero de posiciones | <= 12 (sobre el tope: sin posiciones nuevas) |
| R6 | Caja objetivo | 5 %, **blanda**: solo informa (la renta fija corta del defensivo hace de caja) |
| R7 | Tema o sector | <= 25 %: bloquea compras en ese tema, sin ventas |
| R8 | Caida del patrimonio >= 15 % desde su maximo (ajustado por aportes) | modo defensivo: sin compras (no esta en el backtest de cartera) |
| R9 | No promediar a la baja | anadir bajo la entrada media exige re-evaluar la tesis (el panel lo avisa) |
| R10 | Stop duro tocado (cierre bajo el stop) | vender 100 % la sesion siguiente, sin excepcion por tesis |
| R11 | Re-entrada tras un stop | no antes de 10 sesiones (`screen` lo aplica); ademas SMA50 recuperada y RS 3M > 0 |
| R12 | Destino del aporte mensual | con nucleo o defensivo bajo su objetivo: 50 % a caja mientras este bajo su objetivo (0 % mientras rige R15) y el resto primero al **defensivo** y luego al **nucleo**. Sin objetivos pendientes: con un bloqueo general, a caja; con el satelite en su tope, al nucleo; si no, a posiciones **fuera del factor IA** en OK y con cupo |
| R14 | Tope del satelite (acciones individuales, % del patrimonio) | <= 10 %: sobre el tope no hay compras de acciones (salvo el bolsillo libre de 3 %) |
| R15 | Reduccion del satelite (desde 2026-12-09) | de ~94 % (tras vender MUX) a 25 % en 6 tramos mensuales desde enero de 2027 (metas: ene 82,5 %, feb 71,0 %, mar 59,5 %, abr 48,0 %, may 36,5 %, jun-2027 25 %; luego a 10 % solo con aportes y stops). Cada mes se vende lo que exceda la meta del mes: primero las ventas completas elegidas (`reduce_positions_pct`), luego se recorta desde la posicion de mayor peso. Sin esperar rebotes. Mientras rige reemplaza al recorte oportunista y a la escalera, y el aporte va entero al nucleo y al defensivo (la caja se completa con lo vendido) |
| R13 | (retirada) Riesgo agregado del factor IA: lo cubre el presupuesto de estres de R3 | solo informa |

Base de pesos: patrimonio (equity XTB, incluye caja). **Ancla** del stop: la entrada; para las posiciones
previas a v11, el precio de la primera sesion v11 (se fija una sola vez y el stop solo sube).

## Capa 2. Seleccion (`swing screen`)
**Screen por factores (por defecto desde 2026-12-06; `factores` en `config/strategy.yaml`, `core/factores.py`):**
- **Universo:** S&P 500 + S&P 400 (~900 acciones, sector y sub-industria GICS de Wikipedia).
- **Factores point-in-time** desde XBRL de la SEC (trimestres 45 dias y anos 90 dias despues del cierre; el Q4 se deriva
  del anual): 17 factores en 4 bloques (precio, calidad, proyeccion, tecnico), cada uno en **percentil dentro de su
  sub-industria** (su sector si tiene menos de 8 pares).
- **Filtros solo de riesgo:** utilidad operativa y FCF de 12 meses > 0, precio sobre la SMA200, liquidez >= 20 MUSD/dia,
  capitalizacion >= 2.000 MUSD y precio >= 5. Ya no exigen F-Score >= 7 ni el tercio superior de momentum.
- **Score:** promedio ponderado de percentiles. Pesos recalibrados con `swing validar --factores`: accruals 2, SUE 1,
  aceleracion de ventas 1, momentum 12-1 1 y FCF yield 1. Maximo 3 por sector y top 15.
- **Evidencia (`swing validar --factores`, 2012-2026, 2026-12-06):**
  - **Metodo sin sesgo de supervivencia:**
    - Cada mes cuentan solo los miembros del S&P 500 y del S&P 400 de esa fecha, segun las tablas de altas y bajas de
      Wikipedia.
    - De las 629 empresas que salieron, se recuperan las 201 que siguen cotizando con el mismo nombre en la SEC.
    - Las 428 adquiridas o quebradas no tienen precios gratuitos y quedan fuera: es el sesgo residual.
    - Los retornos son totales: incluyen dividendos.
  - **Resultado:** ningun factor tiene IC 95 % > 0.
    - *Accruals* (utilidad respaldada por caja) sigue siendo el mas alto (+0,018 a 12 meses), pero su IC cruza 0 y se
      debilito en la segunda mitad.
    - Valor clasico, ROIC, F-Score, SUE, momentum y baja volatilidad quedan cerca de 0.
  - **Backtest (top 15 mantenido 6 meses):** +14,9 % anual contra +14,2 % del SPY con dividendos. El exceso es de +0,1 %/m,
    con IC [-0,2; +0,4]: **no hay ventaja demostrada**.
    - Lo que pasa los filtros de riesgo, sin ordenar: +12,2 %.
    - Medianas (MDY): +10,9 %.
  - **El sesgo medido:** el mismo screen con el universo de hoy rindio +18,6 % (IC del exceso sobre 0). La version
    anterior de este documento, con +16,4 %, estaba inflada por la supervivencia.
  - **Walk-forward** (pesos aprendidos cada mes solo con el pasado): no encontro ningun factor con t >= 2.
  - **Consecuencia:**
    - Los pesos se mantienen (accruals 2; el resto 1). Cambiarlos sobre ruido seria sobreajuste.
    - El screen sirve para **proponer ideas con valoracion y tesis** que el validador juzga, no como fuente de retorno
      extra.
    - La evidencia respalda que el nucleo (ETF S&P 500) lleve la mayor parte. La validacion real es el seguimiento hacia
      adelante contra la canasta de control.
  - **Datos de la SEC con errores de escala:** algunos emisores etiquetan valores en miles o millones (Con Edison,
    Medtronic). Al cargar, cada anual se contrasta con sus trimestres y con los ingresos, y se reescala (644 valores en
    2009-2026).
  - **Bancos y aseguradoras:**
    - Se miden sin los factores de flujo de caja y margen (FCF, devengos, EBIT, ROIC, F-Score, utilidad bruta), porque su
      flujo operativo incluye depositos, primas y prestamos.
    - El filtro de riesgo usa la utilidad neta. No hay DCF inverso.
    - Con los pesos actuales no alcanzan cobertura para tener score, y el informe los cuenta aparte.
  - **Seleccion NO VALIDADA.**
- **Seguimiento hacia adelante (`state/diario_screen.jsonl`):**
  - Cada corrida guarda el top con los percentiles de sus factores y una **canasta de control**: todo lo que paso los
    filtros ese dia, sin ordenar.
  - El informe compara top, control y SPY a 20 y 60 sesiones; `top - filtros` mide lo que agrega el orden.
  - Si tras meses el top no le gana al control, ordenar por factores no agrega nada.
- **Por candidato:**
  - Valor razonable contra su propia historia: rendimiento de utilidades de 5 anos, en percentiles 25/50/75.
  - Crecimiento del FCF que el precio descuenta: DCF inverso al 9 %, 10 anos, perpetuidad 2,5 %.
  - Borrador de tesis desde los percentiles y condiciones medibles que la invalidan. Claude Code lo juzga con el documento
    primario.
- Con `factores.enabled: false` vuelve el screen anterior, que se describe a continuacion.

**Screen anterior (respaldo):**
- **Calidad:** F-Score de Piotroski >= 7 con al menos 7 de 9 senales calculables (datos anuales de Yahoo,
  `core/piotroski.py`), margen operativo > 0 y FCF de los ultimos 12 meses > 0 (el del ultimo trimestre solo si faltan
  trimestres). Un F-Score no calculable se rechaza.
  Simplificaciones: ROA con activos del mismo cierre y apalancamiento = deuda de largo plazo / activos.
- **Momentum 12-1:** retorno a 252 ruedas sin las ultimas 21, percentil >= 67 en el universo.
- **Tecnico y liquidez:** precio sobre la SMA200, extension sobre la SMA50 <= 20 %, liquidez y precio minimos.
- **Ranking** (cambio 2026-11-24, `config/strategy.yaml`): score = 85 % fundamental + 15 % diversificacion. Fundamental: valor 30 %
  (P/E a futuro contra la mediana de su industria entre los que pasan el tecnico -sin 3 pares, mitad contra su sector y mitad
  absoluto-, y FCF de 12 meses sobre capitalizacion, que no se
  calcula si la moneda de los estados difiere de la de cotizacion), calidad 35 %, crecimiento 25 % y analistas 10 %. El momentum
  solo filtra, no suma. Diversificacion = 100 x (1 - correlacion positiva) de los retornos diarios del candidato con tu cartera en
  60 sesiones. **Sin validar:** no hay evidencia de que este orden rinda mas que el anterior; comparar con un sector no corrige un
  maximo de ciclo del sector entero.
- **Seguimiento:** cada corrida con red guarda el top en `state/diario_screen.jsonl`; el informe muestra su retorno a 20 y 60
  sesiones contra el SPY (precio, sin dividendos). Es la forma de decidir con datos si el ranking sirve.
- **Mercado:** SPY bajo su SMA200 ya **no bloquea** las compras: entran con la mitad del riesgo (`regime_mode: scale`). El
  primer backtest de cartera (universo de hoy, sin 2008) mostro que bloquear costaba retorno sin bajar la caida. El backtest
  sin sesgo de supervivencia (2026-12-06, 2007-2026 con 2008, costos y dividendos; `docs/BACKTEST_CARTERA.md`) lo contradice:
  bloquear o reducir a la mitad bajo la SMA200 da **mas** retorno (5,2-5,5 % contra 3,5 %) y **menos** caida (-25 % / -23 % contra
  -30 %). La regla vigente (medio riesgo) no se ha cambiado: es decision del usuario.
- Cada candidata lleva tesis en 2 lineas y que la invalida (la escribe Claude Code), **entrada sugerida** (orden limite a un retroceso de 1 x ATR bajo el cierre,
  sin bajar de la SMA50 si esta bajo el cierre; el screen puntua valoracion, extension y potencial, no el momento de entrada), stop duro, tamano y
  earnings (sin reporte en <= 5 sesiones).

### Reduccion del satelite en 6 tramos (R15, desde 2026-12-09)
Cada mes el review calcula la meta del satelite (`satellite_reduction` en `config/v11.yaml`: desde 99 % hasta 25 % en 6 tramos) y
pide vender lo que la exceda, en este orden: las ventas completas elegidas (`reduce_positions_pct`, hoy solo MUX), y luego un recorte desde la posicion de
mayor peso hacia abajo hasta que todas queden en el mismo peso maximo. Es idempotente: si ya vendiste el tramo, no pide mas ese mes. El
**Decision del 2026-12-09:** en diciembre solo se vende lo fundado con datos actuales y proyecciones recientes: MUX (tesis rota). AMAT,
SPCX y SNDK salieron de la lista de venta completa (estimaciones al alza en AMAT y SNDK; SPCX sin condiciones de su tesis cumplidas).
R15 parte en enero desde ~94 %. En junio de 2027 el satelite queda en ~25 % y la regla
termina: vuelve el recorte oportunista (la escalera sigue apagada salvo que se reactive en la config), y el resto lo hacen los aportes y los stops. Se eligio 6 tramos y 25 % (no 3 tramos y 10 %)
por preferencia del usuario: sin prisa y sin perderse un rebote; cuales posiciones dejar es JUICIO del usuario.
Evidencia (`swing validar`, 203 inicios 2007-2023): 6 tramos dan el mismo retorno que no vender, ~2 puntos menos de caida mediana y el peor
10 % de patrimonio de -5 % a -3 % (la meta de 25 % no se probo aparte). No predice el precio: si los semiconductores rebotan fuerte en estos meses, esperar habria rendido mas.

### Recortes oportunistas (sin uso mientras rige R15)
Mientras el estres, el factor IA o el peso esten sobre su tope, el review sugiere cada semana vender hasta un cuarto de
`opportunistic_trim_monthly_pct` (2 %) del valor del satelite, **solo de posiciones que cierran sobre su SMA20** (rebote) y sin el
stop tocado. Prioridad: sobrepeso (un tercio del exceso hasta 8 %) y luego los miembros del factor IA si este supera su tope (hasta
10 % de la posicion), de mayor a menor peso. Es sugerencia: no se acumula y nunca se pide en una caida. Con aportes de 1,5 M CLP al mes,
llevaba la cartera a la estructura anterior (35/30/20) en ~16-18 meses. Con la estructura del 2026-12-09 (nucleo 60, defensivo 25,
satelite <= 10) y un satelite de ~92 %, solo con aportes los objetivos tardan mas de 10 anos; con los recortes oportunistas, ~3 anos
(el review muestra la convergencia).

**Escalera opcional de ordenes limite (desactivada desde el 2026-12-09: escalones vacios en `config/v11.yaml`; no hay ordenes vigentes, MUX se vende por tesis rota con una sola orden limite y desde enero reduce R15):** para cada posicion sobre su peso maximo el review propone repartir el
**exceso** (no la posicion) en tres ordenes limite. Por defecto van **ancladas a tu precio de entrada media hacia arriba** (+5 %, +10 % y +15 %, `trim_ladder_anchor: entry`),
sin quedar nunca bajo el precio de hoy + 1 %; asi no vendes con perdida, a cambio de que las posiciones muy bajo su entrada (SNDK, MU, NVDA)
necesiten un rebote enorme y no se ejecuten por meses. Se pueden definir escalones propios por ticker (`trim_entry_steps_overrides`, hoy ninguno). El modo `price` las ancla al precio de hoy (+8 %, +15 % y +25 %, `trim_limit_steps_pct`). Vende solo
lo que excede el peso de recorte, nunca la posicion entera (la estrategia sigue sin take profit), y se recalcula en cada review.
Las posiciones que el usuario quiere reducir aunque no excedan el peso (`reduce_positions_pct`, p. ej. SNDK, MU, ASML y AMAT al 33 %, JUICIO)
usan la misma escalera con ese porcentaje de la posicion.

**Take profit sugerido (no es regla):** la estrategia no tiene take profit fijo, pero el review propone un precio por posicion para revisar cerrar lo que quede:
tu **entrada media + 10 %**, siempre sobre tu entrada y nunca menos que hoy + 5 % (`take_profit_margin_pct`, `take_profit_min_above_price_pct`). Las
posiciones muy bajo su entrada tienen un TP lejano (por ejemplo SNDK): no hay TP bajo tu entrada.

**Plan de concentracion IA (2026-11-23): dejar las mejores del factor y vender el resto.** Ranking con cinco criterios con datos de Yahoo
(SECUNDARIA) y el ultimo reporte: F-Score >= 7, FCF positivo y creciendo contra el trimestre previo, margen operativo en alza interanual, margen
operativo >= 30 %, y revisiones de EPS al alza con mas alzas que bajas de analistas en 30 dias.

| Puesto | Posicion | Puntos | Fallas | Decision |
|---|---|---:|---|---|
| 1-3 | AVGO, ASML, MU | 5/5 | ninguna | dejar |
| 4 | SNDK | 4/5 | FCF cae contra el trimestre previo | dejar (0,9 % del patrimonio) |
| 5 | AMAT | 3/5 | F-Score 6, margen operativo bajando | vender |
| 6-7 | AMD, NVDA | 2/5 | AMD: FCF cae, margen 18 %; NVDA: F-Score 4, FCF cae, mas bajas de analistas | **opcion B (2026-11-23)**: ambas reducen solo su exceso hasta 8 % (AMD tiene las mejores revisiones de EPS de las cinco; NVDA es lider con ingresos +103 % y margen de 66 %) |
| 8 | SPCX | 1/5 | FCF de -10 mil M por trimestre, F-Score 5, revisiones a la baja | vender |

Resultado con la opcion B: el factor IA baja de ~50 % a ~36 % (AVGO 7,9 + ASML 6,0 + MU 5,7 + SNDK 0,9 + NVDA 8,0 + AMD 8,0), aun sobre el tope de 30 %, que se alcanza con los aportes (la version que vendia AMD completa llegaba a ~28 %), y se liberan ~19 % del
patrimonio (~7,7 M CLP) para el defensivo y el nucleo. Se ejecuta con la escalera de ordenes limite **desde tu entrada hacia arriba (0 %, +5 %, +10 %)**
para el exceso de AMD, NVDA y GROY; AMAT y SPCX se venden completas (`reduce_positions_pct` al 100 %) con escalones sobre el precio de hoy (`trim_price_steps_overrides`, hoy ninguno). **Decision del 2026-11-23:** AMAT, SPCX, SNDK y MUX se venden **completas** (`reduce_positions_pct` al 100 %) desde tu entrada +5 % hacia arriba (+5/+10/+15 %), aunque eso exija un rebote grande (AMAT +25 %, SPCX +22 %, MUX +43 %, SNDK +114 %), que pueden quedar bajo tu entrada. Es JUICIO, no regla; los puntos son
una guia, no un modelo validado. **Revision del 2026-12-09:** con datos actuales solo MUX se mantiene en la lista de venta completa (tesis rota);
AMAT, SPCX y SNDK salieron.

Las posiciones con **peso objetivo** (`reduce_to_weight_pct`: AMD, NVDA y GROY a 8 %) mantienen su escalera aunque el peso baje del maximo de 10 %,
para que las ordenes no aparezcan y desaparezcan mientras el peso oscila.

## Capa 3. Salidas
- **Stop duro:** R2; solo sube.
- **Trailing Chandelier (proteccion de ganancias):** desde **+1R sobre tu entrada real** (no desde el ancla de
  transicion; R = distancia del ancla a su stop inicial), el stop pasa a ser el mayor entre el stop vigente y
  `maximo de 20 ruedas - 5 x ATR(14)`; solo sube y solo si el nivel queda bajo el precio. Una posicion en perdida no
  activa nada: nadie la saca por un rebote, y el pico solo cuenta desde la primera sesion v11 (no vende por lo
  ocurrido antes).
- **Sin break-even ni "asegurar ganancia":** existen en el motor (`breakeven_r`, `lock_start_r`, `lock_fraction`) pero
  estan apagados (`null`). El backtest de salidas los midio y cuestan ~2 puntos de retorno por operacion; el break-even
  desde +1R es redundante con el Chandelier.
- **Por que 5 x ATR (decision del 2026-11-16, basada en `swing backtest-exits`):** ~63.000 entradas pareadas del
  S&P 500 (2009-2026, horizonte de 6 meses). Stop y Chandelier de 5 x ATR igualan el retorno medio del stop de 3 x ATR
  (+4,3 % contra +4,1 %, diferencia no significativa) pero suben los aciertos de 38 % a 57 % y la mediana de -4,5 % a
  +2,5 %; se repite en las cuatro epocas. El costo es una cola mas pesada (peor 5 %: -15,2 % contra -11,9 %; perdidas
  de mas de 20 %: 1,5 % contra 0,5 %). La escalera anterior (break-even a +0,5R, asegurar 50 %, Chandelier de 3 x ATR)
  fue la peor variante probada. Repetido el 2026-12-06 con el universo historico (miembros de cada mes, 2006-2026, 87.575
  entradas): la adoptada rinde +2,6 % por operacion contra +0,7 % de la escalera anterior (IC sin cero) y baja las perdidas de mas de
  20 % de 9,2 % (sin stop) a 2,1 %; mantener sin stop rinde mas en promedio (+4,8 %). **Sigue sin validarse la seleccion.**
- **Alarma a -20 % desde la entrada:** re-evaluacion obligatoria de la tesis en 5 sesiones, con un **veredicto escrito** (tesis, que la invalida y
  fuente) en `state/analisis_cierre.md`; el review marca la alarma VENCIDA si pasan las 5 sesiones. Si la calidad falla
  (F-Score < 5, FCF negativo dos trimestres, guia rebajada o evento material) se sale; si no, se mantiene hasta el
  stop duro.

- **Posiciones que no despegan (estancadas):** el Chandelier solo actua desde +1R, asi que una posicion que nunca sube queda con el stop
  inicial (5 x ATR, hasta 30 %). `swing backtest-exits --solutions` (`docs/BACKTEST_SALIDAS_ESTANCADAS.md`, ~63.000 entradas) probo un stop de
  tiempo (60/90 ruedas), salidas por la SMA50 o SMA200, el canal de minimos de 10/20 ruedas (Tortugas) y endurecer el stop de las que estan en
  perdida. **Todas recortan la cola** (el peor 5 % mejora de -15,2 % a -11 %/-14 %) y mejoran a las que nunca subieron (de -8,0 % a -4,4 % con la SMA50),
  **pero cuestan retorno** (de -0,2 a -2,5 puntos por operacion, todas significativas) porque expulsan tambien a las que luego despegan (+14,6 % a
  +7 %/+14 %). Ninguna mejora el retorno por unidad de cola. **Por eso no hay salida automatica por tiempo o SMA**: una posicion con 60+ ruedas y
  menos de +5 % sobre la entrada (sin alarma de -20 %) queda **ESTANCADA** y pide un veredicto de tesis escrito, igual que la alarma, sin vender
  por ello (`stagnation_sessions`, `stagnation_max_ret_pct`). La opcion automatica de menor costo es un stop de tiempo de 90 ruedas con +5 %
  (-0,24 puntos por operacion). Limite: el universo es el S&P 500 actual, que no incluye a los que se cayeron del indice, justo la cola que
  un stop de tiempo busca evitar.

## Factor IA
- Mapa (21 tickers): AMD, NVDA, AVGO, ASML, MU, SNDK, AMAT, TSM, ARM, MRVL, QCOM, INTC, KLAC, LRCX, SNPS, CDNS,
  ANET, VRT, SMCI, DELL y SPCX (`config/factors.yaml`). Semiconductores y equipos cuentan **dentro** del factor.
- **Tope de 30 %** (antes escalonado 49 -> 44 -> 40 %), que solo bloquea compras en el factor: la cartera converge
  con la reduccion del satelite en 6 tramos (R15) y los aportes.
- **Estres (R3):** las posiciones del factor caen juntas (2026-11-05: MU y AMD -17 % en un dia; 2026-11-20: NVDA, AMD, AVGO y MU
  -12 a -14 %), asi que el riesgo por posicion subestima la perdida conjunta. Por eso el factor se mide con un golpe de
  -45 % (resto de acciones -30 %). Los golpes son supuestos a calibrar con las peores caidas por factor. Pendiente de
  confirmar: si SPCX, SNPS y CDNS pertenecen al factor.

## Transicion de las posiciones previas a v11
- Reciben **un stop duro nuevo desde el precio de la primera sesion v11**, no desde su entrada historica. El riesgo
  real contra la entrada puede superar el 1 % en las que ya estan en perdida; la alarma de -20 % sigue vigente.
- Caja objetivo, maximo de 12 posiciones y peso se alcanzan con el tiempo y los aportes, **sin ventas de golpe ni plazo**.
- Si mas del 30 % de las posiciones activan la alarma de -20 % el mismo dia, el veredicto es **uno solo por causa comun** y solo se
  detalla lo particular de cada una.
- **Compra fuera de las reglas** (sin `screen`, con bloqueos o sobre el tope de posiciones): el review la lista como desvio. Solo
  cabe en un bolsillo libre de hasta 3 % del patrimonio, con stop definido antes y 24 horas de espera.

## Fuentes automaticas y tesis (cambio 2026-12-06, `config/strategy.yaml` seccion `intel`)
- **SEC (EDGAR, fuente PRIMARIA, gratuita):** `stats` y `review` leen los documentos presentados por cada posicion en los
  ultimos 30 dias y los clasifican: **critica** (NT 10-Q/10-K: aviso de atraso; 8-K 4.01 cambio de auditor; 4.02 estados no
  confiables; 3.01 exclusion de bolsa; 1.03 quiebra), **alta** (8-K 2.06 deterioro, 2.04 aceleracion de deuda, 5.02 ejecutivos,
  1.01/2.01 contratos y adquisiciones, enmiendas 10-K/A y 10-Q/A) y **media** (emisiones S-1/S-3/424B). Tambien enlazan el
  comunicado de resultados (8-K 2.02, anexo 99.1) y el ultimo 10-Q/10-K, y buscan la advertencia de continuidad (*going concern*).
  El agente HTTP es generico (variable `SEC_USER_AGENT` para cambiarlo); nunca se envian datos del usuario.
- **Titulares (Google News, SECUNDARIA):** hasta 4 por posicion en 7 dias, sin relleno ("acciones para comprar"), primero los que
  traen un hecho a confirmar (guia, demanda, salida de ejecutivos, emision). Reuters y Bloomberg no tienen API gratuita; Google News
  los agrega. Un titular **nunca basta** para vender.
- **Tesis por posicion (`state/tesis.yaml`):** `motivo` (por que se compro), `invalida` (hechos concretos que harian vender) y
  `umbrales` propios. El motor siembra la entrada de cada posicion nueva y en cada corrida evalua: **ROTA** (perdida operativa en el
  trimestre y en 12 meses, advertencia de continuidad), **REVISAR** (documento critico de la SEC), **EN RIESGO** (FCF negativo dos
  trimestres, margen -500 pb interanual, EPS del proximo ano revisado -10 % en 60 dias, guia -5 % bajo consenso, ingresos cayendo,
  deuda neta +50 % en el trimestre) o **INTACTA**. Ningun estado vende: piden un veredicto escrito (la unica venta obligatoria es R10).
- **Diario de juicio (`state/diario_juicio.jsonl`):** `review` guarda la recomendacion del validador por posicion (accion,
  REGLA/JUICIO, conviccion) y mide a 20 y 60 sesiones contra el SPY si acerto (MANTENER si le gano; RECORTAR/VENDER/SALIR si le
  perdio), por accion, tipo y conviccion; la misma recomendacion repetida cuenta una vez por horizonte.
- **Screen:** saca a los candidatos con un documento critico o alto de la SEC en 120 dias (salvo nombramientos 5.02 solos) o con
  advertencia de continuidad; lista sus documentos y titulares; guarda la revision de EPS de cada candidato y mide el seguimiento
  por **tramo de puesto** (1-3, 4-6, 7+) y por **revision** (> 0 contra <= 0). La revision entra al score solo con
  `fundamentals.use_revisions: true`, cuando el seguimiento muestre que ordena mejor.
- **Backtest de la seleccion (`swing validar --seleccion`):** rebalanceo mensual 2012-hoy con el mismo codigo del screen y
  fundamentales historicos de la SEC (XBRL, cada ejercicio usado 90 dias despues de su cierre; capitalizacion con acciones de
  portada y splits detectados). Compara el top contra "pasan las puertas", el universo y el SPY con IC bootstrap. Limites:
  sesgo de supervivencia residual (universo historico comun: miembros de cada mes y las que salieron y siguen cotizando),
  reexpresiones posteriores, sin consenso historico de analistas ni blackout de earnings. Corrida 2008-2026 (2026-12-06): top +7,8 %
  anual contra 9,9 % del SPY; exceso -0,1 %/mes, IC [-0,5 %; +0,3 %]; el orden del score no agrega nada sobre las puertas.

## Operacion con el motor
- **Un solo disparador:** el usuario escribe `review` a Claude Code (skill `revision-cierre`). Corre `swing stats`,
  abre los documentos primarios de las posiciones con alerta, escribe `state/analisis_cierre.md` (primera linea
  `Datos al: AAAA-MM-DD`) y luego `swing review`, que lo incluye en el Veredicto.
- **Splits:** el ledger guarda ultimo precio y valor por ticker; un cambio de precio por una razon estandar con el
  valor casi igual se detecta como split y se reescalan ancla, stop y maximo.
- **Estado:** `state/v11_ledger.json` (stops, anclas y salidas por stop, solo desde `start_date`) y
  `state/diario_cierre.jsonl` (diario de decisiones para validar hacia adelante).

## Linaje y nivel de evidencia
| Componente | Origen | Evidencia |
|---|---|---|
| Filtro de tendencia (SMA200, SMA50) y regimen SPY | Faber (2007); seguimiento de tendencia | Academica a nivel factor; los umbrales son convencion |
| Momentum 12-1 | Jegadeesh y Titman (1993); Antonacci | Academica fuerte; riesgo de reversiones bruscas |
| Calidad (F-Score) | Piotroski (2000); Novy-Marx; Asness | Academica; en el laboratorio propio (2012-2026) no predijo |
| Accruals (utilidad respaldada por caja) | Sloan (1996) | Academica; el mejor del laboratorio propio, pero sin significancia una vez quitado el sesgo de supervivencia |
| Sorpresa de utilidades (SUE) | Bernard y Thomas (1989) | Academica; ~0 en el laboratorio propio |
| Stop por ATR y tope de perdida | Turtle, O'Neil | Convencion |
| Tamano por riesgo fijo; riesgo abierto total | Turtle, Van Tharp, Elder | Estandar de riesgo |
| Trailing Chandelier (5 x ATR desde +1R, sin break-even) | LeBeau; practica de swing | Convencion; medido en `swing backtest-exits` |

**Lo que NO es una fuente de ventaja:** los parametros (30 %, 1 %, +1R, F-Score 7) son convenciones. Los backtests sin sesgo de
supervivencia (2026-12-06; `swing validar`, `backtest-exits` y `validar --seleccion`, universo historico comun 2006-2026, con 2008,
costos de XTB y dividendos) dicen: el satelite por momentum rinde 3,5 % anual contra 10,2 % del SPY (pierde en los cuatro tramos de
cinco anos) y solo baja la caida (-30 % contra -55 %); la seleccion por F-Score y la por factores no le ganan al SPY; el stop y el
Chandelier de 5 x ATR recortan la cola. **No hay evidencia propia de que el satelite agregue retorno**: su papel medido es controlar
el riesgo, y el nucleo (ETF) es lo que aporta el retorno del mercado.

## Pendientes
0. **Nucleo y defensivo (ya en el motor):** objetivo 60 % de ETF amplio y 25 % de oro y renta fija (`core_tickers`, `gold_tickers`,
   `bond_tickers` en `config/v11.yaml`; sin stop ni peso maximo). Pendiente: comprar los instrumentos y verificar su ticker exacto y su
   moneda en XTB, y la cobertura de USD/CLP. La letra corta existe en XTB: iShares $ Treasury Bond 0-1yr (IB01.UK).
1. **Hecho (2026-12-06):** backtests de salidas, cartera y seleccion sobre un universo historico comun (2006-2026, con 2008),
   costos de XTB y dividendos. Pendiente de **decision del usuario**: con esos resultados, revisar el peso del satelite frente al
   nucleo y el modo de regimen (bloquear rinde mejor que medio riesgo en el backtest). `swing validar --actualizar` una vez al mes.
2. **Hecho:** el diario (Anexo C) y la rentabilidad real (valor cuota) se comparan contra el SPY con dividendos en CLP.
3. Confirmar el escalon del factor IA y la pertenencia de SPCX, SNPS y CDNS.
4. Evaluar el diario de decisiones tras unos meses de datos.
