# Propuesta de reforma de reglas (v12) - ADOPTADA el 2026-11-20 (con ajustes)

Estado: **implementada en `config/v11.yaml` y el motor** tras `docs/BACKTEST_CARTERA.md`. Ajustes respecto del borrador: el regimen
de mercado **no bloquea** compras, las reduce a medio riesgo (el backtest no mostro beneficio de bloquear); el nucleo y el defensivo
estan en el motor y la estructura final es **35 % nucleo, ~30 % satelite, 20 % defensivo y 10-15 % caja** con tope de estres de **30 %**
(no 25 %) y golpes calibrados (`docs/CALIBRACION_ESTRES.md`); faltan comprar los instrumentos; el recorte oportunista (D) usa solo el cierre sobre la SMA20.
Texto original de la propuesta:

Estado original: propuesta para decision del usuario. Sin horizonte ni fecha de
liquidacion, y sin prisa por vender: las ventas solo ocurren por **stop** o por **tesis rota con evidencia primaria**;
todo lo demas (concentracion, regimen de mercado) se corrige con flujos nuevos y recortes oportunistas, sin plazo.
Los umbrales son puntos de partida a calibrar, no resultados de un backtest de cartera (solo se probaron las
salidas y, abajo, un filtro de tendencia sobre SPY y QQQ). Escrita el 2026-11-20.

## 1. Diagnostico: que no es coherente en v11

| # | Problema | Evidencia |
|---|---|---|
| 1 | **R1, R2 y R3 no cuadran.** 2 % por posicion x 15 = 30 % de riesgo posible, pero el tope es 12 %. Con stops de 5 x ATR el riesgo abierto real fue 15-22 % | Riesgo abierto 15,1 % contra el tope de 12 % |
| 2 | **Dos reglas obligan a vender y las demas no son reales.** R4b ordena recortar por peso, mientras los topes de tema, factor y riesgo solo bloquean compras: la cartera puede quedar en 50 % de un bloque sin consecuencias | Factor IA 46-50 % con beta 1,89 |
| 3 | **El stop ancho no protege de un shock comun.** Ocho posiciones del factor IA caen juntas | -6,6 % del patrimonio en un dia, ningun stop activo |
| 4 | **El regimen de mercado solo bloquea compras.** No cambia nada en lo ya comprado | SPY bajo su SMA200 y la exposicion igual |
| 5 | **Sin asignacion de activos.** 100 % acciones individuales en USD, sin nucleo, sin renta fija ni oro | Oro y bitcoin cayeron igual, pero un nucleo diversificado cede menos |
| 6 | **Las posiciones heredadas no cumplen la propia Capa 2** (MUX, SPCX, SNDK, GROY) | El sistema solo gobierna compras nuevas |
| 7 | **Muchas reglas y ningun freno al impulso** | ANT (-2,2 % del patrimonio) y DXCM (2,75 M CLP con compras bloqueadas) |
| 8 | **Alarma individual para un evento de mercado** | Siete alarmas de -20 % el mismo dia |

## 2. Principios
1. **No hay prisa por vender.** Se vende por stop o por tesis rota con evidencia primaria, nunca por un tope ni por el dia.
2. **Se corrige con flujos y rebotes:** los aportes y las ventas oportunistas llevan la cartera a sus limites, sin plazo.
3. **Una sola medida de riesgo de cartera** (perdida en estres) en lugar de varios topes sueltos.
4. **Nucleo diversificado + satelite acotado.**
5. **Pocas reglas, escritas antes, con una valvula para el impulso.**
6. **Nada rige hasta validarse** con un backtest de cartera contra comprar y mantener.

## 3. Reglas propuestas

### A. Estructura de la cartera (nueva)
| Bloque | Objetivo | Contenido |
|---|---|---|
| Nucleo | 35-40 % | ETF amplio (S&P 500 o global) |
| Satelite | 35-45 % | Acciones elegidas por `screen` y las heredadas |
| Defensivo | 10-15 % | Letras o bonos cortos, oro (fondo, no mineras) |
| Caja | 5-10 % | Liquidez y margen de maniobra |
| Bolsillo libre | <= 3 % | Compras fuera de las reglas (ver F) |

Los objetivos se alcanzan **con los aportes**, sin vender para llegar a ellos. A verificar en XTB: instrumentos
disponibles (ETF, bonos), costos y diferencia de tipo de cambio.

### B. Presupuesto de perdida en estres (reemplaza R3 y R13)
Perdida en estres = suma de (peso x golpe), con golpes fijos: **factor IA -45 %**, resto de acciones -30 %, nucleo
-30 %, oro -15 %, caja 0 %.
- Tope: **25 %** del patrimonio.
- Hoy: factor IA 47,8 % x 45 % = 21,5 %; otras acciones 44,3 % x 30 % = 13,3 %; **total ~34,8 %**.
- Sobre el tope: **no se compra en el satelite** y todos los aportes van al nucleo y al defensivo. No se vende
  por ello; el exceso se corrige por la regla D.

### C. Regimen de mercado (reforma de R8 y el filtro SPY)
Se evalua **solo al cierre de cada mes** (evita falsas senales):
- SPY sobre su SMA200: normal.
- SPY bajo su SMA200: sin compras en el satelite; los aportes van al nucleo y al defensivo; y las ventas
  oportunistas de D quedan **autorizadas** para reducir el satelite hacia el 50 % de su objetivo.
- Ademas, patrimonio >= 15 % bajo su maximo: igual que lo anterior, hacia el 30 %.

Evidencia (backtest simple de SPY y QQQ, 2008-2026, precios sin dividendos ni costos; tendencia mensual con SMA200,
caja al 4 %): SPY comprar y mantener 8,6 % anual con caida maxima -53 %; con la regla 8,4 % anual y -23,6 %. QQQ:
14,1 % y -49,5 % contra 11,5 % y -28,6 %. Con exposicion al 50 % bajo la SMA200: SPY 8,8 % y -30,2 %; QQQ 13,1 % y -30,7 %.
Es un indice y un solo conjunto de parametros: sirve para decidir que probar, no como prueba.

### D. Concentracion: sin ventas forzadas, con recortes oportunistas (reforma de R4b, R7 y factor IA)
- Limites: posicion 10 %, tema 25 %, factor IA 30 % (antes 49 %, sin el escalon de fechas).
- Sobre un limite: **sin compras en ese grupo y los aportes diluyen el exceso**. No hay orden de venta ni plazo.
- **Recorte oportunista (opcional, sugerido por el review):** cuando la posicion que excede cierra sobre su SMA20 y
  ha subido 5 % desde su minimo de 10 ruedas, el review sugiere vender un tercio del exceso. Una vez por semana
  como maximo. Nunca se sugiere en un dia con el SPY cayendo mas de 3 %.
- R4b deja de ser una orden obligatoria y pasa a ser esta sugerencia. La unica venta obligatoria es el stop (E).

### E. Tamano, stops y salidas (reforma de R1, R2, R4, R5, R10)
- Riesgo por posicion al abrir: **1 %** (antes 2 %). Stop de 5 x ATR con tope 30 %. Peso = 1 % / distancia al stop,
  maximo 8 %. Con ATR de 2-4 % queda en 5-9 %.
- Maximo **12 posiciones** en el satelite. 12 x 1 % = 12 %, coherente con el presupuesto de B.
- **Stop (R10):** cierre bajo el nivel = vender al dia siguiente. Es una de las dos formas de vender.
- **Tesis rota con evidencia primaria** (perdida operativa, FCF negativo sostenido, deuda sobre caja, guia rebajada): la
  segunda. Siempre con su argumento contrario escrito; nunca por el movimiento del precio.
- El trailing Chandelier de 5 x ATR desde +1R no cambia.

### F. Disciplina y valvula para el impulso (nueva)
- **Compra fuera de las reglas = solo desde el bolsillo libre** (<= 3 % del patrimonio, con stop definido antes).
- **Espera de 24 horas:** ninguna compra que no venga de `screen` se envia el mismo dia que se decide.
- El review sigue listando como desvio toda compra con bloqueos activos o fuera de `screen`.

### G. Alarma de tesis (simplifica la alarma de -20 % y R9)
- Se mantiene el veredicto escrito por posicion, pero si **mas del 30 % de las posiciones** activan la alarma el mismo dia,
  se escribe **un solo veredicto por causa comun** y solo se detalla lo particular.

### H. Heredadas
Las posiciones que no pasan Capa 2 (MUX, SPCX, SNDK, GROY) se mantienen **sin sumar** mientras su tesis siga en pie.
Salen solo por stop o por tesis rota (E). Su exceso, si lo hay, se corrige con D.

## 4. Transicion
1. **Ahora:** no hay ordenes por regla nuevas salvo el stop. El recorte de GROY pasa a sugerencia (D) cuando se adopte la v12;
   mientras tanto, v11 sigue vigente.
2. **Aportes:** van al nucleo y al defensivo hasta llegar a los objetivos de A. Sin ventas para acelerarlo.
3. **Rebotes:** el review sugiere recortes oportunistas de D; el usuario decide si los ejecuta.
4. **Sin fechas:** la cartera converge a A y B con el tiempo y con los flujos.

## 5. Antes de adoptarla
1. Backtest de cartera completo (seleccion + salidas + regimen) contra comprar y mantener SPY, en CLP. Hoy solo
   existe el de salidas y la prueba simple de la seccion C.
2. Calibrar los golpes de la seccion B con las peores caidas observadas por factor (por ejemplo 2022 y abril de 2025).
3. Decidir con el usuario: tolerancia de perdida maxima, instrumentos en XTB, monto de los aportes y cobertura de USD/CLP.
4. Reescribir `config/v11.yaml` y `docs/ESTRATEGIA_v11.md` juntos y actualizar `docs/PROMPT_CLAUDE_WEB.md`
   (incluido el escalon de fechas del factor IA, que deja de existir).

## 6. Limites
- Convergencia lenta: si los aportes son pequenos, reducir el factor IA a 30 % puede tardar muchos meses. Es el precio de
  no vender por apuro, y los recortes oportunistas de D lo aceleran si el usuario los acepta.
- Sin plazo, una caida larga (como 2022) se vive entera; el control es el tamano y el presupuesto de B, no el stop.
- Los umbrales (45 %, 30 %, 25 %, 1 %) son propuestas razonables, no optimizadas.
- La prueba de la seccion C usa un indice, no tu cartera, y omite impuestos y costos.
- No es asesoria financiera personalizada.
