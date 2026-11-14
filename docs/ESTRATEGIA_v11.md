# Estrategia v11 (la unica estrategia del proyecto)

Estado: **codificada, NO VALIDADA** (sin backtest). Es una sintesis de metodos conocidos, no un sistema
derivado de una sola fuente. Los parametros viven en `config/v11.yaml`; este documento explica las reglas.

## Principios
- Tres capas: **riesgo de cuenta** (rigida), **seleccion** (calidad + momentum) y **salidas** (stop duro,
  break-even, trailing y alarma de tesis).
- El codigo calcula y senala; **Claude Code valida** (tesis, fuentes primarias, noticias) y el usuario decide.
  No se usa ninguna API de IA externa.
- Solo hay dos clases de orden del motor: **R10** (stop duro tocado) y **R4b** (peso sobre el maximo). Todo
  lo demas es aviso o bloqueo de compras: **no hay ventas forzadas por tope de tema o de factor**.

## Decisiones del usuario
- Riesgo 2 % por posicion, stop duro 30 %, riesgo abierto total 12 % y maximo **15 posiciones**.
- Liquidacion marzo-mayo 2027: **meta flexible, no fecha terminal** (se van cerrando posiciones con ganancia
  aceptable; el aviso llega 60 dias antes).
- Factor IA: se quiere **reducir sin forzar cierres** en mal momento.
- Revision diaria de alarmas tras el cierre; entre alarmas no se opera.

## Capa 1. Riesgo de cuenta (rigida)
| Id | Regla | Valor |
|---|---|---|
| R1 | Perdida maxima por posicion (entrada a stop duro): define el tamano **al abrir** (peso = 2 % / distancia al stop). En posiciones abiertas solo avisa, no recorta | 2 % del patrimonio |
| R2 | Stop duro | el menor entre 30 % bajo el ancla y 3 x ATR(14) bajo el ancla |
| R3 | Riesgo abierto total (suma de los riesgos hasta el stop duro) | <= 12 %; sobre el tope: sin compras nuevas, sin ventas forzadas |
| R4 | Peso al abrir | riesgo / distancia al stop (maximo ~6,7 % con stop de 30 %) |
| R4b | Peso maximo en mantencion | 12 %; si lo supera, recortar a 10 % |
| R5 | Numero de posiciones | <= 15 (sobre el tope: sin posiciones nuevas) |
| R6 | Caja objetivo | 10 %, **blanda**: solo informa |
| R7 | Tema o sector | <= 25 %: bloquea compras en ese tema, sin ventas |
| R8 | Caida del patrimonio >= 15 % desde su maximo (ajustado por aportes) | modo defensivo: sin compras |
| R9 | No promediar a la baja | anadir bajo la entrada media exige re-evaluar la tesis (el panel lo avisa) |
| R10 | Stop duro tocado (cierre bajo el stop) | vender 100 % la sesion siguiente, sin excepcion por tesis |
| R11 | Re-entrada tras un stop | no antes de 10 sesiones (`screen` lo aplica); ademas SMA50 recuperada y RS 3M > 0 |

Base de pesos: patrimonio (equity XTB, incluye caja). **Ancla** del stop: la entrada; para las posiciones
previas a v11, el precio de la primera sesion v11 (se fija una sola vez y el stop solo sube).

## Capa 2. Seleccion (`swing screen`)
- **Calidad:** F-Score de Piotroski >= 7 con al menos 7 de 9 senales calculables (datos anuales de Yahoo,
  `core/piotroski.py`), margen operativo > 0 y FCF del ultimo trimestre > 0. Un F-Score no calculable se rechaza.
  Simplificaciones: ROA con activos del mismo cierre y apalancamiento = deuda de largo plazo / activos.
- **Momentum 12-1:** retorno a 252 ruedas sin las ultimas 21, percentil >= 67 en el universo.
- **Tecnico y liquidez:** precio sobre la SMA200, extension sobre la SMA50 <= 20 %, liquidez y precio minimos.
- **Mercado:** SPY bajo su SMA200 bloquea las compras (regimen de Faber).
- Cada candidata lleva tesis en 2 lineas y que la invalida (la escribe Claude Code), stop duro, tamano y
  earnings (sin reporte en <= 5 sesiones).

## Capa 3. Salidas
- **Stop duro:** R2; solo sube.
- **Break-even:** al llegar a +1,5R el stop sube al ancla.
- **Trailing Chandelier:** maximo de 20 ruedas - 3 x ATR(14), activo desde +1,5R, solo sube y solo si el nivel
  queda bajo el precio.
- **Alarma a -20 % desde la entrada:** re-evaluacion obligatoria de la tesis en 5 sesiones. Si la calidad falla
  (F-Score < 5, FCF negativo dos trimestres, guia rebajada o evento material) se sale; si no, se mantiene hasta el
  stop duro.

## Factor IA
- Mapa (21 tickers): AMD, NVDA, AVGO, ASML, MU, SNDK, AMAT, TSM, ARM, MRVL, QCOM, INTC, KLAC, LRCX, SNPS, CDNS,
  ANET, VRT, SMCI, DELL y SPCX (`config/factors.yaml`). Semiconductores y equipos cuentan **dentro** del factor.
- Tope escalonado que solo bloquea compras: 49 % desde la primera sesion v11, 44 % desde 2027-02-01 y 40 % desde
  2027-05-01 (`factor_schedule`). Pendiente de confirmar: las fechas y si SPCX, SNPS y CDNS pertenecen al factor.

## Transicion de las posiciones previas a v11
- Reciben **un stop duro nuevo desde el precio de la primera sesion v11**, no desde su entrada historica. El riesgo
  real contra la entrada puede superar el 2 % en las que ya estan en perdida; la alarma de -20 % sigue vigente.
- Caja objetivo y maximo de 15 posiciones se alcanzan gradualmente (hasta 8 semanas), sin ventas de golpe.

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
| Calidad (F-Score) | Piotroski (2000); Novy-Marx; Asness | Academica |
| Stop por ATR y tope de perdida | Turtle, O'Neil | Convencion |
| Tamano por riesgo fijo; riesgo abierto total | Turtle, Van Tharp, Elder | Estandar de riesgo |
| Break-even y trailing Chandelier | LeBeau; practica de swing | Convencion |

**Lo que NO es una fuente de ventaja:** los parametros (30 %, 2 %, +1,5R, F-Score 7) son convenciones, el unico
arbitro es un backtest que **no se ha corrido**, y la salida con break-even sube el porcentaje de aciertos por
construccion sin crear expectativa. No hay evidencia propia de que la estrategia funcione.

## Pendientes
1. Backtest con puerta de validacion (expectativa neta, intervalo de confianza, profit factor, SQN).
2. Confirmar el escalon del factor IA y la pertenencia de SPCX, SNPS y CDNS.
3. Evaluar el diario de decisiones tras unos meses de datos.
