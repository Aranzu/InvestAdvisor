# Backtest de cartera (2009-01-13 a 2026-11-20)

Comando: `swing validar` (offline, desde `cache/bars`, ~10 s). Ejecutado el 2026-11-20 para decidir la reforma de
`config/v11.yaml` (ver `docs/PROPUESTA_REFORMA_v12.md`). **No valida la seleccion**: no hay fundamentales con su fecha original.

## Metodo
- Satelite: cada fin de mes, los candidatos del S&P 500 (constituyentes actuales) sobre su SMA200, a menos de 20 % de su SMA50 y en el
  tercio superior de momentum 12-1; se entra a la apertura siguiente con peso = riesgo / distancia al stop (tope de peso), stop de
  5 x ATR (tope 30 %), cierre bajo el stop = salida a la apertura siguiente y Chandelier de 5 x ATR desde +1R.
- Caja y bloque defensivo al 4 % anual. Mezclas con rebalanceo mensual. Todo en USD, sin costos ni impuestos.
- Variantes: reglas v11 (2 % de riesgo, 15 posiciones, 12 % de peso, SPY bajo su SMA200 bloquea compras) contra la reforma (1 %,
  12 posiciones, 8 % de peso) con el regimen de mercado de cuatro formas (bloquea, reduce 50 %, compra a medio riesgo, ninguno).

## Resultados (`swing validar`, 2026-11-20)
| Estrategia | CAGR % | Vol % | Caida max % | Calmar | Peor 12m % |
|---|---:|---:|---:|---:|---:|
| SPY comprar y mantener | 12.29 | 17.78 | -34.1 | 0.36 | -21.01 |
| Satelite: v11 actual (2 %, 15 pos, 12 % peso, regimen bloquea) | 14.06 | 17.27 | -26.92 | 0.52 | -20.92 |
| Satelite: v12 satelite (1 %, 12 pos, 8 % peso, regimen bloquea) | 11.88 | 15.25 | -23.97 | 0.5 | -17.9 |
| Satelite: v12 satelite + reduce 50 % bajo SMA200 | 11.66 | 14.04 | -21.02 | 0.55 | -16.99 |
| Satelite: v11 + reduce 50 % bajo SMA200 | 13.53 | 16.06 | -26.28 | 0.52 | -21.14 |
| Satelite: v12 sin regimen | 15.07 | 16.25 | -24.62 | 0.61 | -14.82 |
| Satelite: v12 compra a medio riesgo bajo SMA200 | 12.33 | 14.29 | -23.47 | 0.53 | -12.96 |
| Satelite: v11 sin regimen | 15.3 | 17.63 | -28.92 | 0.53 | -22.5 |
| Satelite: 1,5 %, 12 pos, 10 % peso, sin regimen | 19.89 | 22.51 | -33.7 | 0.59 | -20.73 |
| Mezcla 35 nucleo / 30 satelite (v12 adoptada: medio riesgo bajo SMA200) / 35 defensivo | 9.76 | 9.38 | -17.35 | 0.56 | -8.85 |
| Mezcla 40 nucleo / 40 satelite (v12 adoptada: medio riesgo bajo SMA200) / 20 defensivo | 11.01 | 11.44 | -20.58 | 0.54 | -11.56 |
| Mezcla 50 nucleo / 30 satelite (v12 adoptada: medio riesgo bajo SMA200) / 20 defensivo | 11.02 | 11.9 | -22.38 | 0.49 | -12.31 |
| Mezcla 60 nucleo / 20 satelite (v12 adoptada: medio riesgo bajo SMA200) / 20 defensivo | 11.02 | 12.51 | -24.19 | 0.46 | -13.13 |
| Mezcla 35 nucleo / 30 satelite (v12 sin regimen) / 35 defensivo | 10.59 | 10.03 | -18.23 | 0.58 | -9.74 |
| Mezcla 40 nucleo / 40 satelite (v12 sin regimen) / 20 defensivo | 12.12 | 12.3 | -21.74 | 0.56 | -12.75 |
| Mezcla 50 nucleo / 30 satelite (v12 sin regimen) / 20 defensivo | 11.85 | 12.54 | -23.25 | 0.51 | -13.21 |
| Mezcla 60 nucleo / 20 satelite (v12 sin regimen) / 20 defensivo | 11.56 | 12.93 | -24.77 | 0.47 | -13.71 |

## Lectura
1. **El tamano de 1 % mejora el riesgo sin costar retorno:** sin regimen, v11 (2 %) da 15,3 % anual con caida maxima de -28,9 % y peor
   ano de -22,5 %; la reforma (1 %) da 15,1 %, -24,6 % y -14,8 %.
2. **Bloquear compras con SPY bajo su SMA200 cuesta ~3 puntos de retorno anual** (11,9 % contra 15,1 %) **sin bajar la caida maxima**.
   Reducir a la mitad lo ya comprado baja la caida (-21,0 %) pero tambien el retorno (11,7 %). Comprar a medio riesgo queda en medio
   (12,3 %, -23,5 %, y el mejor peor ano de 12 meses: -13,0 %). **Se adopto esta ultima** como compromiso: la muestra empieza en 2009 y
   no incluye la caida de 2008, donde un filtro de tendencia si ayuda.
3. **Nucleo + satelite + defensivo:** con la estructura adoptada (35 % nucleo, 30 % satelite, 35 % defensivo y caja; el defensivo rinde
   4 % en la simulacion), da 9,8 % anual, caida maxima de -17,4 % y peor ano de -8,9 %, contra 12,3 %, -34,1 % y -21,0 % de comprar y
   mantener SPY (Calmar 0,56 contra 0,36). Menos retorno bruto, la mitad de caida. Con oro y bonos reales el defensivo se mueve mas que
   la caja: es una cota optimista de su estabilidad.
4. Subir el riesgo a 1,5 % con 10 % de peso da 20 % anual pero con -32,9 % de caida maxima: es apalancar el satelite, no un mejor sistema.

## Limites
- Universo = S&P 500 **actual** (sesgo de supervivencia: favorece al satelite y no a SPY). Sin F-Score ni costos ni impuestos.
- Empieza en 2009 (periodo con 252 ruedas de calentamiento desde 2008): excluye la caida de 2008-2009.
- Un solo camino historico y parametros no optimizados; en USD, sin el efecto del tipo de cambio.
- El modo defensivo (R8) y el presupuesto de estres no estan en la simulacion.
