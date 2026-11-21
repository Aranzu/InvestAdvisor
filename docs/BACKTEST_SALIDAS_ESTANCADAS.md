# Salidas para posiciones que no despegan

Generado 2026-11-21 08:38. 504 tickers del S&P 500 (faltan: 5), horizonte 126 ruedas, una entrada por ticker cada 21 ruedas sobre su SMA200, misma base que `backtest-exits`.

El Chandelier de la estrategia solo actua desde +1R; una posicion que nunca sube queda con el stop inicial (5 x ATR, hasta 30 %). Aqui se mide que reglas extra la sacan antes **sin dañar** el resto. Misma simulacion: se evalua al cierre y se vende a la apertura siguiente. Sin costos; universo con sesgo de supervivencia; exploratorio.

63,130 entradas pareadas; **28,728 (46 %) nunca subieron +10 %** en el caso base (el grupo que el Chandelier no protege).

## Todas las operaciones

| Variante | Retorno medio | Mediana | Aciertos | Peor 5 % | Perdidas > 20 % | Ruedas en mercado | Salidas por la regla extra | Dif. vs adoptada (IC 95 %) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Adoptada (Chandelier desde +1R) | +4.3 % | +2.5 % | 57 % | -15.2 % | 1.5 % | 76 | 0 % | - |
| Stop de tiempo: 60 ruedas, retorno < 0 % | +3.8 % | -0.1 % | 49 % | -14.4 % | 1.3 % | 68 | 21 % | -0.52 % [-0.68 %; -0.37 %] ** |
| Stop de tiempo: 60 ruedas, retorno < +5 % | +3.6 % | +1.9 % | 57 % | -14.4 % | 1.3 % | 62 | 31 % | -0.74 % [-0.96 %; -0.52 %] ** |
| Stop de tiempo: 90 ruedas, retorno < +5 % | +4.1 % | +2.2 % | 57 % | -15.0 % | 1.4 % | 72 | 15 % | -0.24 % [-0.34 %; -0.15 %] ** |
| Cierre bajo SMA50 | +1.9 % | -0.4 % | 47 % | -11.2 % | 0.5 % | 38 | 78 % | -2.40 % [-2.89 %; -1.90 %] ** |
| 2 cierres bajo SMA50 | +2.1 % | -0.6 % | 46 % | -11.4 % | 0.6 % | 41 | 72 % | -2.21 % [-2.66 %; -1.75 %] ** |
| Cierre bajo SMA200 | +3.6 % | -0.4 % | 49 % | -13.4 % | 0.9 % | 65 | 29 % | -0.68 % [-0.85 %; -0.51 %] ** |
| Canal: cierre bajo el minimo de 10 ruedas | +1.8 % | +0.3 % | 51 % | -12.3 % | 0.7 % | 38 | 83 % | -2.51 % [-3.05 %; -1.97 %] ** |
| Canal: cierre bajo el minimo de 20 ruedas | +2.6 % | -0.4 % | 48 % | -12.8 % | 0.8 % | 51 | 64 % | -1.69 % [-2.07 %; -1.32 %] ** |
| Endurecer: tras 40 ruedas en perdida, 3 x ATR bajo el maximo de 20 | +3.4 % | -0.5 % | 46 % | -13.7 % | 1.1 % | 62 | 31 % | -0.88 % [-1.11 %; -0.66 %] ** |
| Combo: stop de tiempo 60/+5 % + canal de 20 | +2.5 % | -0.1 % | 50 % | -12.7 % | 0.8 % | 49 | 67 % | -1.77 % [-2.17 %; -1.39 %] ** |

## Solo las posiciones que nunca subieron +10 %

| Variante | Retorno medio | Mediana | Aciertos | Peor 5 % | Perdidas > 20 % | Ruedas en mercado |
|---|---:|---:|---:|---:|---:|---:|
| Adoptada (Chandelier desde +1R) | -8.0 % | -8.5 % | 15 % | -17.6 % | 2.7 % | 53 |
| Stop de tiempo: 60 ruedas, retorno < 0 % | -7.3 % | -7.6 % | 10 % | -17.2 % | 2.5 % | 43 |
| Stop de tiempo: 60 ruedas, retorno < +5 % | -6.8 % | -7.5 % | 20 % | -17.2 % | 2.4 % | 41 |
| Stop de tiempo: 90 ruedas, retorno < +5 % | -7.7 % | -8.3 % | 16 % | -17.5 % | 2.6 % | 48 |
| Cierre bajo SMA50 | -4.4 % | -3.6 % | 20 % | -14.1 % | 1.1 % | 24 |
| 2 cierres bajo SMA50 | -4.7 % | -3.9 % | 17 % | -14.3 % | 1.2 % | 26 |
| Cierre bajo SMA200 | -6.8 % | -6.8 % | 11 % | -16.0 % | 1.7 % | 41 |
| Canal: cierre bajo el minimo de 10 ruedas | -5.0 % | -4.6 % | 21 % | -15.3 % | 1.5 % | 28 |
| Canal: cierre bajo el minimo de 20 ruedas | -5.9 % | -5.5 % | 15 % | -15.9 % | 1.7 % | 33 |
| Endurecer: tras 40 ruedas en perdida, 3 x ATR bajo el maximo de 20 | -6.7 % | -6.6 % | 10 % | -16.8 % | 2.1 % | 39 |
| Combo: stop de tiempo 60/+5 % + canal de 20 | -5.7 % | -5.4 % | 17 % | -15.8 % | 1.7 % | 32 |

## Las que si despegan (mfe >= +10 %): lo que cuesta la regla extra

| Variante | Retorno medio | Mediana | Aciertos |
|---|---:|---:|---:|
| Adoptada (Chandelier desde +1R) | +14.6 % | +10.7 % | 92 % |
| Stop de tiempo: 60 ruedas, retorno < 0 % | +13.0 % | +8.7 % | 82 % |
| Stop de tiempo: 60 ruedas, retorno < +5 % | +12.2 % | +6.3 % | 89 % |
| Stop de tiempo: 90 ruedas, retorno < +5 % | +13.9 % | +9.2 % | 91 % |
| Cierre bajo SMA50 | +7.2 % | +3.6 % | 70 % |
| 2 cierres bajo SMA50 | +7.8 % | +3.9 % | 70 % |
| Cierre bajo SMA200 | +12.3 % | +8.5 % | 81 % |
| Canal: cierre bajo el minimo de 10 ruedas | +7.5 % | +5.4 % | 77 % |
| Canal: cierre bajo el minimo de 20 ruedas | +9.7 % | +6.1 % | 76 % |
| Endurecer: tras 40 ruedas en perdida, 3 x ATR bajo el maximo de 20 | +11.9 % | +7.5 % | 77 % |
| Combo: stop de tiempo 60/+5 % + canal de 20 | +9.4 % | +5.5 % | 77 % |

_No es asesoria financiera personalizada._