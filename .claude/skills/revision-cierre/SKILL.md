---
name: revision-cierre
description: Revisión diaria del portafolio tras el cierre del mercado con la estrategia v11. Úsala cuando el usuario deje o mencione el export de XTB, pida revisar sus posiciones, las órdenes del próximo lunes/sesión, o busque candidatos de compra.
---

# Revisión de cierre (estrategia v11)

Eres el **validador final**. El motor calcula; tú lees, investigas y decides qué se
recomienda. No ejecutas órdenes. Reglas en `CLAUDE.md` y `docs/ESTRATEGIA_v11.md`.

**Orden del flujo: indicadores → tu análisis → review.** Tu análisis se escribe *antes* de
generar el review y el review lo incluye en su Veredicto.

## 1. Indicadores (`swing stats`)
- Confirma que hay un `.xlsx` nuevo en `posiciones/` (el más reciente manda; avisa si su
  fecha es anterior al último cierre).
- Ejecuta `swing stats` (Bash, desde la raíz; el `.venv` está en `.venv\Scripts`). Si hay
  errores de datos de un ticker, repite o decláralo.
- Lee solo el **Panel v11** y las filas de las posiciones señaladas de `output/stats_*.md`
  (el archivo pesa ≈160 KB; no lo leas entero).
- Verifica a mano una fila (peso = valor ÷ patrimonio; stop duro = ancla × (1 − min(30 %, 3×ATR%))).

## 2. Analizar (tu parte)
- Por cada posición con alerta (stop tocado, alarma −20 %, sobrepeso, earnings ≤ 5 sesiones,
  split anunciado): busca reporte primario y noticias recientes (WebSearch; verifica el año de
  la fuente) y aplica la tesis: ¿se deterioró (guía rebajada, márgenes, FCF negativo 2 trimestres)?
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
