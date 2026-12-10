# Backtest de cartera (2007-01-17 a 2026-12-04)

Comando: `swing validar` (offline, ~20 s; `swing validar --actualizar` rearma el universo historico y baja velas desde 2006 y
dividendos, una vez al mes). Ejecutado el 2026-12-06 con el universo historico comun. La version anterior (2026-11-20, universo de
hoy, 2009-2026, sin costos ni dividendos) daba al satelite 12,3 % anual contra 12,3 % del SPY: **ese resultado era sesgo de
supervivencia** (ver la lectura). **No valida la seleccion por F-Score ni por factores** (ver `validar --seleccion` y `--factores`).

## Metodo
- Universo point-in-time (`services/universo_historico.py`): cada mes solo se compran miembros del S&P 500 y S&P 400 de ese mes
  (el S&P 400 desde 2012, donde parte su tabla de cambios; antes, solo el S&P 500), con 202 empresas que salieron del indice y siguen
  cotizando. Quedan fuera 473 que salieron por adquisicion o quiebra (sin precios gratuitos): sesgo residual.
- Satelite: cada fin de mes, los elegibles sobre su SMA200, a menos de 20 % de su SMA50 y en el tercio superior de momentum 12-1; se
  entra a la apertura siguiente con peso = riesgo / distancia al stop (tope de peso), stop de 5 x ATR (tope 30 %), cierre bajo el stop
  = salida a la apertura siguiente y Chandelier de 5 x ATR desde +1R.
- Costos estimados de XTB para una cuenta en CLP: 0,55 % por compra y por venta (conversion de moneda 0,5 % + diferencial 0,05 %).
  Dividendos cobrados netos de 15 % de retencion, tambien en el SPY. Caja y bloque defensivo al 4 % anual. Mezclas con rebalanceo
  mensual (sin costo). Todo en USD, sin impuestos chilenos.

## Resultados (`swing validar`, 2026-12-06)
| Estrategia | CAGR % | Vol % | Caida max % | Calmar | Peor 12m % | Caida 2008-09 % | Caida 2022 % |
|---|---:|---:|---:|---:|---:|---:|---:|
| SPY comprar y mantener (con dividendos) | 10.22 | 19.6 | -55.39 | 0.18 | -47.55 | -55.39 | -24.63 |
| Satelite: v11 actual (2 %, 15 pos, 12 % peso, regimen bloquea) | 4.58 | 15.75 | -30.66 | 0.15 | -21.43 | -16.32 | -15.1 |
| Satelite: v12 satelite (1 %, 12 pos, 8 % peso, regimen bloquea) | 5.23 | 14.47 | -25.47 | 0.21 | -17.32 | -14.88 | -14.11 |
| Satelite: v12 satelite + reduce 50 % bajo SMA200 | 5.5 | 13.42 | -22.65 | 0.24 | -16.57 | -11.27 | -10.25 |
| Satelite: v12 sin regimen | 3.25 | 14.87 | -42.31 | 0.08 | -36.91 | -42.31 | -14.37 |
| Satelite: v12 compra a medio riesgo bajo SMA200 (adoptada) | 3.46 | 13.04 | -30.06 | 0.12 | -22.52 | -28.44 | -11.38 |
| Satelite: 1,5 %, 12 pos, 10 % peso, sin regimen | 2.48 | 21.17 | -57.0 | 0.04 | -52.11 | -57.0 | -21.22 |
| Referencia: adoptada sin costos | 4.8 | 13.04 | -27.23 | 0.18 | -21.65 | -27.23 | -11.04 |
| Referencia: adoptada con el indice de HOY (sesgo de supervivencia) | 11.53 | 14.35 | -27.39 | 0.42 | -19.99 | -23.41 | -9.78 |
| Mezcla 35 nucleo / 30 satelite (adoptada) / 35 defensivo | 6.3 | 9.56 | -29.75 | 0.21 | -22.98 | -29.75 | -10.25 |
| Mezcla 40 nucleo / 40 satelite (adoptada) / 20 defensivo | 6.52 | 11.57 | -35.32 | 0.18 | -27.32 | -35.32 | -12.39 |
| Mezcla 50 nucleo / 30 satelite (adoptada) / 20 defensivo | 7.2 | 12.36 | -38.29 | 0.19 | -30.5 | -38.29 | -13.92 |
| Mezcla 60 nucleo / 20 satelite (adoptada) / 20 defensivo | 7.87 | 13.29 | -41.15 | 0.19 | -33.58 | -41.15 | -15.76 |

Satelite adoptado contra SPY por tramos (CAGR): 2007-2011 -1,6 % contra -0,8 %; 2012-2016 8,3 % contra 13,9 %; 2017-2021 3,1 %
contra 17,9 %; 2022-2026 4,1 % contra 10,2 %.

## Lectura
1. **El satelite por momentum no le gana al SPY.** Sin sesgo de supervivencia rinde 3,5 % anual (4,8 % sin costos) contra 10,2 % del
   SPY con dividendos, y pierde en los cuatro tramos de cinco anos. Las mismas reglas sobre el indice de hoy dan 11,5 %: casi toda la
   diferencia viene de comprar en el pasado empresas que entraron al indice despues *porque* ya habian subido (con solo los miembros de
   hoy, pero en las fechas en que eran miembros, da 4,5 %). Las empresas recuperadas no explican la caida (sin ellas, 4,5 %).
2. **Lo que si hace el satelite es bajar la caida:** -30 % contra -55 % del SPY, y -28 % contra -55 % en 2008-2009. Bloquear compras o
   reducir a la mitad bajo la SMA200 la baja mas (-25 % / -23 %, 5,2-5,5 % anual). Es control de riesgo, no fuente de retorno.
3. **Los costos pesan ~1,3 puntos al ano** (4,8 % a 3,5 %) con la rotacion mensual del satelite; la conversion de moneda de 0,5 % por
   lado es la mayor parte.
4. **Nucleo + satelite + defensivo:** la estructura adoptada (35/30/35) da 6,3 % anual con caida maxima de -29,8 % contra 10,2 % y
   -55,4 % del SPY. Mas nucleo sube el retorno y la caida casi en linea con el SPY: el satelite resta retorno en todas las mezclas.
   Con oro y bonos reales el defensivo se mueve mas que la caja: es una cota optimista de su estabilidad.
5. Subir el riesgo a 1,5 % con 10 % de peso es lo peor: 2,5 % anual y -57 % de caida.

## Limites
- Sesgo de supervivencia residual: 473 empresas que salieron por adquisicion o quiebra no tienen precios gratuitos; la tabla del S&P 500
  tiene pocos cambios antes de 2007 y la del S&P 400 parte en 2012.
- Sin F-Score ni factores (la seleccion se mide aparte); sin impuestos chilenos; un solo camino historico y parametros no optimizados;
  en USD, sin el efecto del tipo de cambio.
- El modo defensivo (R8) y el presupuesto de estres no estan en la simulacion.

## Transicion desde una cartera concentrada (`swing validar`, 2026-12-09)

Pregunta: partiendo de 100 % en 12 acciones concentradas (como la cartera en 2026-12), conviene llegar a nucleo 60 / defensivo 30 /
satelite 10 sin vender, con la regla actual (~2 %/mes en rebotes sobre la SMA20 y la mitad del aporte a caja en modo defensivo), en 3 o
6 tramos mensuales, o de una vez? 203 inicios mensuales 2007-2023, 36 meses cada uno, mismos stops, aporte de 3,5 %/mes, costos de XTB
(`services/transicion_backtest.py`).

| Inicios | Camino | Dif. 36m mediana vs vender ya | Peor 10 % | Caida max mediana | Caida max peor 10 % |
|---|---|---:|---:|---:|---:|
| Todos, momentum amplio | Sin ventas / regla actual / 6 tramos / 3 tramos / de una vez | -0,4 / -0,7 / 0,0 / 0,0 / 0 % | -4,7 / -5,4 / -3,1 / -2,2 / 0 % | -17 / -17 / -15 / -14 / -14 % | -37 / -36 / -35 / -34 / -32 % |
| Todos, un sector | idem | -0,3 / -0,5 / 0,2 / 0,1 / 0 % | -5,5 / -5,3 / -3,1 / -2,2 / 0 % | -17 / -16 / -14 / -14 / -14 % | -35 / -34 / -34 / -33 / -32 % |
| Tras caer 15 %, amplio (13) | idem | +3,4 / +0,9 / +1,0 / +0,8 / 0 % | -6,0 / -6,8 / -3,1 / -2,2 / 0 % | -23 / -23 / -22 / -20 / -19 % | -42 / -40 / -39 / -38 / -35 % |
| Tras caer 15 %, un sector (11) | idem | -3,6 / -5,0 / -2,3 / -0,7 / 0 % | -7,4 / -9,4 / -4,5 / -3,3 / 0 % | -21 / -21 / -19 / -18 / -18 % | -43 / -42 / -41 / -39 / -34 % |

Lectura:
1. **En retorno, los caminos casi empatan** (mediana dentro de +-1 % en 36 meses). Vender rapido no destruye valor ni lo crea.
2. **Vender rapido baja el riesgo:** 3-4 puntos menos de caida mediana y 3-8 menos en el peor 10 %, y elimina la cola de resultados malos
   (peor 10 % de patrimonio de -5 % a -2 % con 3 tramos).
3. **La regla actual equivale a no hacer nada** (el recorte de 2 %/mes casi no mueve la cartera) y mandar la mitad del aporte a caja en
   modo defensivo la deja algo peor.
4. **Tras una caida de 15 %:** en una canasta amplia esperar gano en 62 % de los casos (rebote); en una canasta de un solo sector, como la
   del usuario, esperar perdio en 64-73 %. Son 11-13 inicios solapados: evidencia debil.
5. **3 tramos mensuales** capturan casi toda la baja de riesgo de vender de una vez con poco arrepentimiento; **6 tramos** capturan algo
   menos (peor 10 % de -3,1 % contra -2,2 %) a cambio de vender mas despacio.

**Decision (2026-12-09, R15 en `config/v11.yaml`):** 6 tramos mensuales de enero a junio de 2027, hasta 25 % de satelite (no 10 %), y de
25 % a 10 % solo con aportes y stops; en diciembre solo se vende MUX (tesis rota). Es un punto medio elegido por el usuario (no tiene prisa
y no quiere perderse un rebote): el backtest simula llegar a 10 %, no a 25 %, asi que la parada en 25 % no esta probada y deja mas riesgo
que cualquiera de los caminos con tramos.

Limites: el Chandelier del backtest parte desde el precio de inicio (en la cartera real parte desde tu entrada, asi que las posiciones en
perdida no tienen trailing y "sin ventas" convergeria mas lento que los 7 meses del backtest); defensivo = caja al 4 %; sector con la
clasificacion de hoy; sin impuestos.
