# Calibracion de los golpes de estres (2026-11-20)

Comando: `swing validar` (offline, desde `cache/bars`). Canastas con igual ponderacion y rebalanceo diario; el factor IA
usa los 18 tickers de `config/factors.yaml` que tienen datos en el cache (faltan TSM, ARM y SPCX). Universo = S&P 500 **actual**
(sesgo de supervivencia).

| Canasta | Caida max | Peor 60 ruedas (pico a fondo) | Peor 20 ruedas | 2022 |
|---|---:|---:|---:|---:|
| Factor IA (2008+) | -61,7 % | -55,5 % | -37,0 % | -41,8 % |
| Factor IA (2009+) | -42,5 % | -39,2 % | -37,0 % | -41,8 % |
| Resto del S&P 500 (2009+) | -38,6 % | -38,6 % | -36,2 % | -20,4 % |
| SPY (2009+) | -34,1 % | -34,1 % | -31,4 % | -25,4 % |
| Tus otras posiciones (GROY, MELI, GOOGL, MUX, NU, DXCM) | -73,3 % | -66,1 % | -48,9 % | -37,5 % |

**Episodio actual:** desde el maximo del 2026-10-06, el factor IA ya cayo **-38,9 %**, el resto del S&P 500 -0,7 % y SPY -11,0 %.
(Una primera version de este calculo daba -47 %: el cache tenia SNDK sin ajustar por su split 8:1 y el dato inflaba la caida.)

## Golpes adoptados (`config/v11.yaml`)
| Bloque | Golpe | Base |
|---|---:|---|
| Factor IA | -50 % | 2009+: -42,5 %; 2022: -41,8 %; 2008: -61,7 % (pocos miembros); episodio actual -38,9 % y en curso |
| Resto de acciones | -35 % | resto del S&P 500 2009+: -38,6 %; SPY -34,1 % (tus otras tienen mas cola: mineras y emergentes) |
| Nucleo (ETF S&P 500) | -35 % | SPY 2009+: -34,1 % (2008: -53 %) |
| Oro | -20 % | **supuesto**: no hay datos de oro en el cache |
| Renta fija corta | -3 % | **supuesto** |
| Caja | 0 % | |

## Tope y estructura
Una cartera que es casi todo acciones pierde ~30-35 % en el peor caso historico, asi que un tope de 25 % exigiria mas de 30 % en
defensivo y caja. Con **nucleo 35 + satelite 30 (factor IA <= 20 de ese total) + defensivo 20 + caja 10-15** el estres da ~28 %:
el tope se fijo en **30 %**. Hoy la cartera da ~39 %.

## Cuanto tarda en converger (aporte regular de 1,5 M CLP al mes; aportes a defensivo primero y luego nucleo)
Tus depositos de jun-nov 2026 fueron mayores (45,1 M en el periodo, incluidos aportes extraordinarios), pero el aporte regular es de
~1,5 M al mes. Con los precios de hoy:
| Venta mensual del satelite (recortes oportunistas) | Estres <= 30 % | Objetivos (defensivo 20 %, nucleo 35 %) |
|---|---:|---:|
| 0 (solo aportes) | mes 42 | mes 33 |
| 0,75 M | mes 18 | mes 16 |
| 1,5 M | mes 11 | mes 11 |
| 3 M | mes 7 | mes 6 |

Solo con aportes la convergencia tarda unos 3 anos. Vender un 2 % del satelite al mes (~0,75 M) en rebotes la deja en ~16-18 meses sin
vender de golpe. Llevar el estres a 30 % hoy exigiria vender ~11,9 M (30 % del patrimonio). Los calculos suponen precios constantes y un
defensivo mitad oro (-20 %) y mitad renta fija (-3 %).

## Limites
- El oro y la renta fija son supuestos; con datos reales de un ETF de oro y de bonos se afina el defensivo.
- Los golpes son pico a fondo en canastas igual ponderadas; una cartera concentrada puede caer mas (ver tus otras posiciones).
- Sesgo de supervivencia y solo los 18 tickers del factor con datos.
