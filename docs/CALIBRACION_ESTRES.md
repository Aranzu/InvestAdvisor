# Calibracion de los golpes de estres (2026-11-20)

Script: `scripts/calibrar_estres.py` (offline, desde `cache/bars`). Canastas con igual ponderacion y rebalanceo diario; el factor IA
usa los 18 tickers de `config/factors.yaml` que tienen datos en el cache (faltan TSM, ARM y SPCX). Universo = S&P 500 **actual**
(sesgo de supervivencia).

| Canasta | Caida max | Peor 60 ruedas (pico a fondo) | Peor 20 ruedas | 2022 |
|---|---:|---:|---:|---:|
| Factor IA (2008+) | -61,7 % | -55,5 % | -37,0 % | -41,8 % |
| Factor IA (2009+) | -48,8 % | -47,5 % | -37,0 % | -41,8 % |
| Resto del S&P 500 (2009+) | -38,6 % | -38,6 % | -36,2 % | -20,4 % |
| SPY (2009+) | -34,1 % | -34,1 % | -31,4 % | -25,4 % |
| Tus otras posiciones (GROY, MELI, GOOGL, MUX, NU, DXCM) | -73,3 % | -66,1 % | -48,9 % | -37,5 % |

**Episodio actual:** desde el maximo del 2026-10-06, el factor IA ya cayo **-47,3 %**, el resto del S&P 500 -1,0 % y SPY -11,0 %.
El golpe supuesto de -45 % al factor ya se cumplio en seis semanas.

## Golpes adoptados (`config/v11.yaml`)
| Bloque | Golpe | Base |
|---|---:|---|
| Factor IA | -50 % | 2009+: -48,8 %; 2008: -61,7 %; episodio actual -47,3 % |
| Resto de acciones | -35 % | resto del S&P 500 2009+: -38,6 %; SPY -34,1 % (tus otras tienen mas cola: mineras y emergentes) |
| Nucleo (ETF S&P 500) | -35 % | SPY 2009+: -34,1 % (2008: -53 %) |
| Oro | -20 % | **supuesto**: no hay datos de oro en el cache |
| Renta fija corta | -3 % | **supuesto** |
| Caja | 0 % | |

## Tope y estructura
Una cartera que es casi todo acciones pierde ~30-35 % en el peor caso historico, asi que un tope de 25 % exigiria mas de 30 % en
defensivo y caja. Con **nucleo 35 + satelite 30 (factor IA <= 20 de ese total) + defensivo 20 + caja 10-15** el estres da ~28 %:
el tope se fijo en **30 %**. Hoy la cartera da ~39 %.

## Cuanto tarda en converger sin vender el satelite (aportes a defensivo primero y luego nucleo)
Con tus depositos de jun-nov 2026 (45,1 M CLP en el periodo; mediana mensual ~6 M) y los precios de hoy:
| Aporte mensual | Estres <= 30 % | Objetivos (defensivo 20 %, nucleo 35 %) |
|---|---:|---:|
| 4 M CLP | mes 16 | mes 13 |
| 6 M CLP | mes 11 | mes 9 |
| 8 M CLP | mes 8 | mes 7 |

Los recortes oportunistas del satelite lo acortan. Los calculos suponen precios constantes y un defensivo mitad oro (-20 %) y mitad
renta fija (-3 %).

## Limites
- El oro y la renta fija son supuestos; con datos reales de un ETF de oro y de bonos se afina el defensivo.
- Los golpes son pico a fondo en canastas igual ponderadas; una cartera concentrada puede caer mas (ver tus otras posiciones).
- Sesgo de supervivencia y solo los 18 tickers del factor con datos.
