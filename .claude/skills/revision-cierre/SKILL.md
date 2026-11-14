---
name: revision-cierre
description: Proceso completo de revisión del portafolio tras el cierre con la estrategia v11. Úsala cuando el usuario diga "review" (o "revisión de cierre"), deje o mencione el export de XTB, pida revisar sus posiciones, las órdenes del próximo lunes/sesión, o busque candidatos de compra. Una sola palabra del usuario ("review") dispara todo el flujo.
---

# Revisión de cierre (estrategia v11)

Eres el **validador final**. El motor calcula; tú lees, investigas y decides qué se
recomienda. No ejecutas órdenes. Reglas en `CLAUDE.md` y `docs/ESTRATEGIA_v11.md`.

**Un solo disparador: el usuario dice "review" y tú haces TODO el proceso**, sin pedirle
comandos intermedios ni preguntarle por cada paso: indicadores → documentos primarios y
noticias → tu análisis → `swing review` → entrega con enlaces. Tu análisis se escribe *antes*
de generar el review y el review lo incluye en su Veredicto. (`swing stats`, `swing review` y
`swing screen` son comandos internos de este flujo; el usuario no tiene que ejecutarlos.)
Solo pregunta si falta algo que no puedes resolver (p. ej. no hay export nuevo en `posiciones/`).

## 1. Indicadores (`swing stats`)
- Confirma que hay un `.xlsx` nuevo en `posiciones/` (el más reciente manda; avisa si su
  fecha es anterior al último cierre).
- Ejecuta `swing stats` (Bash, desde la raíz; el `.venv` está en `.venv\Scripts`). Si hay
  errores de datos de un ticker, repite o decláralo.
- Lee primero `output/resumen_stats_*.md` (pocos KB: Panel v11, earnings cercanos y los
  documentos primarios por posición). Solo si necesitas una fila concreta abre
  `output/stats_*.md` (≈50 KB; solo la fila que necesites). Un `-` en "Documento" significa que no hubo un
  8-K/10-Q ligado a la fecha de resultados: búscalo tú (EDGAR) en vez de usar uno equivocado.
- Revisa en el panel las alertas **R9** (se promedió a la baja: exige re-evaluar la tesis) y
  **R11** (ticker en espera de re-entrada tras un stop), y la sección "Diario" del review
  (resultado de recomendaciones previas): menciona en tu análisis si las reglas acertaron.
- Si el stats marca el margen operativo cerca del umbral de −300 pb, confírmalo con el
  documento primario antes de contarlo (Yahoo y el reporte pueden usar bases distintas).
- Verifica a mano una fila (peso = valor ÷ patrimonio; stop duro = ancla × (1 − min(30 %, 3×ATR%))).

## 2. Analizar (tu parte)
- Por cada posición con alerta (stop tocado, alarma −20 %, sobrepeso, earnings ≤ 5 sesiones,
  split anunciado): busca reporte primario y noticias recientes (WebSearch; verifica el año de
  la fuente) y aplica la tesis: ¿se deterioró (guía rebajada, márgenes, FCF negativo 2 trimestres)?
- **Abre el documento primario de cada posición con alerta** (opción A, sin código): toma la
  URL de la columna "Documento" de `stats` (sección "Earnings, analistas y deterioro de tesis
  (V1)") y lánzalo con un agente `web-fetch` por posición, en paralelo, pidiendo cifras
  exactas (ingresos, margen operativo GAAP, FCF = operativo − capex, guía vs consenso, deuda,
  acciones, riesgos/litigios) y que distinga texto literal de resumen. **Verifica antes de
  usarlo:** que sea el documento esperado (tipo, trimestre, fecha del dateline); el enlace del
  stats a veces apunta a otro 8-K (MU: salida de una directora) o trae fecha errónea (NVDA).
  Si el stats y la fuente primaria difieren más de 5 % relativo o 100 pb, **manda la fuente** y
  anota la discrepancia. Etiqueta cada cifra PRIMARIA, PRIMARIA con reserva (parte del
  documento llegó resumida) o SECUNDARIA; una señal SECUNDARIA no basta para vender.
- Un hallazgo extraordinario (cambio de CEO, investigación, fraude) se **corrobora con una
  segunda fuente** antes de recomendar nada; si no se puede, dilo y baja la convicción a 4.
- Etiqueta cada recomendación **REGLA** (cita regla y cifra) o **JUICIO** (con el mejor
  argumento contrario). Convicción solo 4, 6 u 8.
- Una venta por regla se dice así: "reduce riesgo de concentración, no predice el precio".
- No cambies una decisión por insistencia, solo por evidencia nueva que nombres.
- Declara qué no pudiste verificar (fuentes secundarias, datos faltantes, SOXX sospechoso).

## 3. Guardar el análisis (`state/analisis_cierre.md`)
Escribe el archivo **antes** de ejecutar `review`. Primera línea obligatoria:
`Datos al: AAAA-MM-DD` (el último cierre que muestra el stats). Después, en Markdown y
corto: alarmas con su veredicto (mantener/recortar, REGLA o JUICIO, convicción), alertas
fechadas, lo que no verificaste y las decisiones que necesita el usuario, con las fuentes
como enlaces. El archivo está en `state/` (no se versiona). Si la fecha no coincide con la
del review, el review no lo incluye como vigente y lo avisa.

## 4. Review (`swing review`)
- Ejecuta `swing review`: corre `stats` por dentro, genera las órdenes por regla e incluye
  tu análisis en la sección 1 (Veredicto), como "Análisis del validador (Claude Code)".
- Usa `swing stats` solo si el usuario pide únicamente el informe de indicadores.

## 5. Compras (solo si el usuario las pide o hay caja y cupo)
- Bloqueadas si: más de 15 posiciones, riesgo abierto > 12 %, factor/tema sobre su tope,
  modo defensivo (caída ≥ 15 %) o SPY bajo su SMA200.
- `swing screen --top 10` (lento). Para cada candidato: tesis en 2 líneas y qué la invalida,
  stop duro, tamaño (2 % ÷ distancia al stop, ≤ 12 %), earnings (sin reporte en ≤ 5 sesiones).

## 6. Entregar (conclusión primero, corto)
0. **Enlace a cada informe generado** (review, stats y, si corrió, screen) como link
   markdown con la ruta relativa, p. ej. [review](output/review_….md), para abrirlo con un
   clic. Usa el nombre real que imprimió el comando (`Recomendacion escrita en …`,
   `stats escrito en …`, `Informe escrito en …`), no uno inventado.
1. Qué hacer la próxima sesión (fecha real): órdenes en tabla (acciones, tipo, motivo REGLA/JUICIO).
2. Alertas y lo que se mantiene (una línea).
3. Decisiones que necesito del usuario.
4. Cierra con: no es asesoría financiera personalizada.
