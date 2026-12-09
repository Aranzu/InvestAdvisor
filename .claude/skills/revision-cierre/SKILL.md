---
name: revision-cierre
description: Proceso completo de revisión del portafolio tras el cierre con la estrategia v11. Úsala cuando el usuario diga "review" (o "revisión de cierre"), deje o mencione el export de XTB, pida revisar sus posiciones, las órdenes del próximo lunes/sesión, o busque candidatos de compra. Una sola palabra del usuario ("review") dispara todo el flujo.
---

# Revisión de cierre (estrategia v11)

Eres el **validador final**. El motor calcula; tú lees, investigas y decides qué se
recomienda. No ejecutas órdenes. Reglas en `CLAUDE.md` y `docs/ESTRATEGIA_v11.md`.

**Un solo disparador: el usuario dice "review" y tú haces TODO el proceso**, sin pedirle
comandos intermedios ni preguntarle por cada paso: indicadores → documento primario y noticias de
**cada** posición → autorrevisión → tu análisis → `swing review` → entrega con enlaces.
(`swing stats`, `swing review` y `swing screen` son comandos internos; el usuario no los ejecuta.)

**Regla de oro: el usuario no debe tener que pedirte "revisa lo pendiente".** Todo lo que se pueda
verificar se verifica antes de generar el informe. "No verificado" es solo para lo que de verdad no
existe o no se pudo abrir tras intentar las alternativas del paso 2. "No lo busqué" nunca es una
razón válida. Solo pregunta si falta algo que no puedes resolver (p. ej. no hay export nuevo).

## 0. Hora y fecha
- El motor usa la **última sesión cerrada**: la de hoy cuenta 90 min después del cierre de NY
  (`min_minutes_after_close`). En Chile: 19:30 de noviembre a marzo, 18:30 en marzo-abril y
  septiembre-noviembre, 17:30 de abril a septiembre. Antes de esa hora, la fecha es la sesión anterior.
- `swing stats` y `swing review` usan la misma fecha. La que imprime el resumen del stats
  ("Ultimo cierre regular (AAAA-MM-DD)") es la que va en `Datos al:` del análisis.
- Si el export es más nuevo que esa fecha (el usuario lo bajó antes del margen), avisa y ofrece
  esperar a la hora indicada. No escribas el análisis con otra fecha.

## 1. Indicadores (`swing stats`)
- Confirma que hay un `.xlsx` nuevo en `posiciones/` (el más reciente manda).
- Ejecuta `swing stats` (Bash, desde la raíz; `.venv\Scripts`). Si hay errores de datos de un
  ticker, repite o decláralo.
- Lee `output/resumen_stats_*.md` (Panel v11, earnings, documento primario por posición y la sección
  **"Fuentes automaticas: SEC, tesis y titulares"**). El motor ya trae, sin que lo pidas: los documentos de
  la SEC de los últimos 30 días con su gravedad (NT 10-Q, 8-K 4.02, 5.02...), el enlace al comunicado de
  resultados en EDGAR (8-K 2.02, anexo 99.1) y al último 10-Q/10-K, la advertencia de continuidad, hasta 4
  titulares por posición (Google News, SECUNDARIA; **!** = hecho a confirmar) y el **estado de la tesis**
  (ROTA / REVISAR / EN RIESGO / INTACTA) contra `state/tesis.yaml`. La terminal imprime `ALERTA ...` para lo crítico.
  Tu trabajo es **juzgar** eso, no volver a buscarlo. Abre
  `output/stats_*.md` solo para filas concretas: la tabla "Earnings, analistas y deterioro de tesis"
  trae la fecha de resultados y las revisiones de analistas de cada ticker.
- Verifica a mano una fila (peso = valor ÷ patrimonio; stop = ancla × (1 − min(30 %, 5×ATR%))).

## 2. Investigar TODAS las posiciones (en paralelo, en una sola tanda)
Lanza todo **en el mismo mensaje**, para que corra en paralelo:
- **Un agente `web-fetch` por posición** (todas, no solo las con alerta) con el documento primario
  del último reporte (usa primero el enlace EDGAR de la columna nueva del resumen: es de la SEC y del trimestre correcto). Pide cifras exactas: ingresos, margen operativo GAAP, FCF = operativo − capex,
  guía vs consenso, deuda y caja, y riesgos. Pide también que separe el texto literal del resumen y
  que confirme el tipo, trimestre y fecha del documento.
  - Si "Documento" es `-`, o el documento es de otra empresa o trimestre, pídele al agente que lo
    busque en el enlace de **EDGAR** del resumen o en el sitio de inversionistas, y que **no use
    cifras de otro año**.
  - Si el documento llega cortado, pide la parte que falta (estados financieros y MD&A).
- **WebSearch** (con mes y año; verifica el año de cada fuente):
  - **Mercado:** 1-2 búsquedas sobre la semana (índices, tasas, sector IA/semis, USD/CLP).
  - **Cada posición:** los titulares automáticos ya cubren la semana; busca solo el próximo catalizador y
    confirma los titulares marcados **!** (fuente primaria o segunda fuente).
  - **Documento crítico de la SEC (tesis REVISAR) o tesis ROTA:** abre el documento de la SEC enlazado y escribe el
    veredicto en el bloque del ticker (qué dice, si cambia la tesis, qué harías). Tesis EN RIESGO: veredicto en 1-2 líneas.
  - **Posiciones con alerta** (stop cerca, alarma −20 %, sobrepeso, earnings ≤ 5 sesiones, R9,
    split): ~3 búsquedas.
- **Hallazgo extraordinario** (CEO, investigación, fraude, demanda): busca la **fuente primaria**
  (comunicado de la empresa, 8-K) y una segunda fuente. Si es una demanda, confirma su fecha y si es
  nueva. Sin corroborar, la convicción es 4 y no cambia órdenes.
- Las posiciones **ESTANCADAS** (60+ ruedas y menos de +5 % sobre la entrada, sin alarma) piden un veredicto de tesis escrito en su bloque
  (¿sigue el motivo de la compra? ¿qué la invalida?); no se venden por el tiempo.
- Si más del 30 % de las posiciones activan la alarma de −20 % el mismo día, escribe **un solo veredicto por causa
  común** y detalla solo lo particular de cada una.
- Si stats y fuente difieren > 5 % relativo o 100 pb, manda la fuente; anota la discrepancia.
- Etiqueta cada cifra: PRIMARIA, PRIMARIA con reserva (parte llegó resumida) o SECUNDARIA.
  Una SECUNDARIA no basta para vender.
- Revisa R9, R11 y el "Diario" del review (¿acertaron las reglas?) y el **Anexo D, diario de juicio** (¿acierta tu
  convicción 8 más que la 4? si no, sé más prudente con la convicción alta).
- **Tesis escrita (`state/tesis.yaml`):** si la terminal avisa `tesis sin motivo escrito`, completa `motivo` (por qué se
  compró, 1-2 líneas) e `invalida` (2-3 hechos medibles que harían vender) de esas posiciones con lo que leíste; el motor las
  evalúa sola desde la próxima corrida. Actualiza `revisado:` cuando cambies una.

**Recomendación por acción:** MANTENER, RECORTAR, VENDER o SALIR, etiquetada **REGLA** (cita la
regla y la cifra; solo R10, stop tocado, obliga; el sobrepeso R4b es una sugerencia de recorte oportunista, sin plazo) o **JUICIO** (con el mejor argumento
contrario). Convicción 4, 6 u 8: 8 = primario abierto y revisiones de analistas a favor; 6 = primario
abierto, o secundarias sólidas; 4 = sin primario o dato sospechoso.
- El usuario **no quiere vender en mal momento** posiciones con la tesis intacta y con analistas
  proyectando mejoras: la diversificación va por aportes (R12).
- Si la tesis está rota con evidencia **primaria** (pérdida operativa, FCF negativo sostenido sin
  inversión que lo explique, deuda sobre caja, revisiones fuertemente a la baja), sí recomienda
  salir (JUICIO). Di explícitamente por qué el argumento de "no vender en mal momento" no aplica.
- Una venta por regla: "reduce riesgo de concentración, no predice el precio". No cambies una
  decisión por insistencia, solo por evidencia.
- SL y TP **no los inventas**: el motor los pone (SL = stop duro; TP = precio desde el que el stop sube:
  trailing Chandelier de 5 x ATR desde +1R sobre la entrada del usuario; sin break-even; no hay take profit fijo).

## 3. Autorrevisión (obligatoria, antes de escribir el análisis)
Recorre esta lista. Si algo falla, vuelve al paso 2 (otra tanda en paralelo) antes de seguir:
- [ ] Las N posiciones del panel tienen documento primario abierto, del trimestre correcto.
- [ ] Las N tienen noticias de este mes y un catalizador con fecha.
- [ ] Todo hallazgo extraordinario tiene fuente primaria o está marcado "sin corroborar".
- [ ] Ningún "no pude verificar" se debe a no haberlo intentado (EDGAR, IR y otra búsqueda).
- [ ] La recomendación de cada posición sigue siendo coherente con lo que encontraste; ajusta la
      convicción si cambió la fuente.
- [ ] `Datos al:` coincide con la fecha del stats (paso 0).

## 4. Guardar el análisis (`state/analisis_cierre.md`) con ESTA plantilla
El review reparte cada sección en su lugar. Respeta los títulos `##` y escribe un `### TICKER` por
posición; las secciones con otro título van al anexo. El motor comprueba la cobertura: cada bloque
debe traer `Recomendacion`, `Argumento` (con al menos una cifra etiquetada **PRIMARIA**) y
`Catalizadores`.

```markdown
Datos al: AAAA-MM-DD

## Contexto de mercado
3-6 líneas: qué movió al mercado esta semana y qué significa para la cartera (con fechas y fuentes).

## Hechos relevantes
- **TICKER (fecha):** hecho, cifra y fuente [enlace]; PRIMARIA/SECUNDARIA.

## Por accion
### TICKER
**Recomendacion:** MANTENER (JUICIO, conviccion 6)
**Argumento:** tesis y cifras del documento primario (tipo y fecha, PRIMARIA), revisiones de
analistas y el mejor argumento contrario.
**Catalizadores:** próximos eventos con fecha (resultados, guía, producto, juicio, split).

## Conclusion y proximos pasos
Conclusión en 2-3 líneas y pasos numerados con fecha (órdenes, alertas a poner en XTB, decisiones
que necesitas del usuario).

## No verificado
Solo lo que no existe o no se pudo abrir tras intentarlo (di qué intentaste).
```

## 5. Review (`swing review`)
- Ejecuta `swing review`. Genera las órdenes por regla y reparte tu análisis en este orden:
  contexto de mercado, hechos relevantes, recomendación por acción (con SL y TP del motor),
  conclusión, y al final el anexo.
- Si la terminal imprime `cobertura: ...` o `aviso: el analisis es de ...`, **corrígelo y vuelve a
  correr** `review` antes de entregar. No entregues un informe con "Cobertura incompleta".
- Usa `swing stats` solo si el usuario pide únicamente el informe de indicadores.

## 5b. Núcleo, defensivo y recortes (parte del review)
- Las compras de ETF del núcleo, oro y renta fija (`core_tickers`, `gold_tickers`, `bond_tickers`) nunca son desvío. Si el usuario compra
  un ETF cuyo ticker no está en `config/v11.yaml`, avísale que lo agregue (o agrégalo tú) para que cuente en la asignación.
- **R15 (desde 2026-12-09): reducción del satélite a 25 % en 6 tramos mensuales (dic-2026 a may-2027), luego a 10 % solo con aportes.** El review imprime el tramo del mes ("Reduccion del satelite
  (R15)") con ticker, acciones, monto y peso antes/después. Preséntalo como REGLA: se vende en el mes, sin esperar rebotes. Si ya se
  vendió, el review dice "tramo del mes cumplido". Mientras rige no hay recortes oportunistas ni escalera; avisa si quedan órdenes
  límite viejas en XTB para cancelarlas. Qué posiciones dejar al final (satélite ~25 %) es JUICIO del usuario.
- Las compras fuera de las reglas caben en el bolsillo libre (3 % del patrimonio) sólo con stop definido antes y 24 horas de espera.

## 6. Compras (solo si el usuario las pide o hay caja y cupo)
- Bloqueadas si: satélite (acciones) en su tope de 10 % del patrimonio (desde el 2026-12-09; el aporte va a núcleo y defensivo, sin vender), más de 12 posiciones, pérdida en estrés > 30 %, factor (30 %) o tema (25 %) sobre su tope o
  modo defensivo (caída ≥ 15 %). Con SPY bajo su SMA200 se puede comprar con la mitad del riesgo.
- `swing screen` (lento; por defecto el **screen por factores** sobre S&P 500 + S&P 400: score por percentiles dentro de la
  sub-industria, y por candidato un **valor razonable** contra su propia historia, el **crecimiento implicito** en el precio
  (DCF inverso), un **borrador de tesis** y lo que la invalida; tu papel es juzgar ese borrador con el documento primario, no
  escribirlo desde cero; el ultimo `validar --factores` dice que factores tienen evidencia; ya incluye el estado de la cartera, stop y peso máximo por candidato, correlación con la cartera, seguimiento de top anteriores (total, por tramo de puesto y por revisión de EPS), documentos de la SEC y titulares de cada candidato —los con alerta crítica/alta de la SEC ya salieron— y los instrumentos de núcleo y defensivo; para el orden, cita el último `swing validar --seleccion` si existe; el orden del ranking no está validado: dilo, y avisa si varios candidatos son del mismo sector). Para cada candidato: tesis en 2 líneas y qué la invalida,
  stop duro, tamaño (1 % ÷ distancia al stop, ≤ 8 %; la mitad con SPY bajo su SMA200), earnings (sin reporte en ≤ 5 sesiones).

## 7. Entregar (conclusión primero, corto)
0. **Enlace a cada informe generado** (review, stats y, si corrió, screen) como link markdown con la
   ruta relativa, usando el nombre real que imprimió el comando.
1. Contexto de mercado en 2 líneas y hechos más relevantes.
2. Tabla por acción: recomendación (REGLA/JUICIO), SL, TP (protección) y catalizador más cercano.
3. Conclusión y próximos pasos con fecha real; decisiones que necesito del usuario.
4. Lo no verificado, en una línea, solo si queda algo.
5. Cierra con: no es asesoría financiera personalizada.
