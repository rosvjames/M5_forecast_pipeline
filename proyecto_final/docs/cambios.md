# Cambios de decisiones entre PSets

Grupo: Isabella Tulcán, Gabriel Ávalos, Keoma Quiroga, David Bucheli, James Soto

El PSet 4 pide documentar qué cambió respecto de los PSets anteriores y por qué. Este documento resume cada
cambio, la evidencia que lo motivó y dónde está el detalle. Los memos originales están en `docs/historial/`.

## Resumen

| Elemento | PSet 1 (propuesta) | PSet 2 (datos) | PSet 3 (modelos) | PSet 4 (producción) |
|---|---|---|---|---|
| Pregunta | Reducir faltantes y excedentes simulados | Stock de seguridad y punto de reorden para un servicio objetivo | Igual, para la semana siguiente | Igual; la API devuelve la decisión "pedir N unidades" |
| Unidad y horizonte | SKU–tienda–día, 28 días | Igual (tablas diarias) | SKU–tienda, demanda acumulada de 7 días | Igual |
| Métrica técnica | WAPE por serie; RMSSE | WRMSSE + WAPE pooled | WRMSSE | WRMSSE por lote |
| Métrica de negocio | Reducción simulada de faltantes | Curva servicio vs. stock | Exceso de inventario en USD al 95 % de servicio | Igual, a igual servicio, lote por lote |
| Línea base | Media móvil de 30 días | Cuatro líneas base | Regla de negocio `ventas_28d/4` + ingenua | La regla queda como respaldo en la API |
| Alcance | Todas las series | Todas las series en la OBT | Muestra de 3.000 series de clase A | Las mismas 3.000 series, en 12 lotes semanales |
| Orquestación | Ejecución local o programada | Kestra + dbt + Spark | Notebooks + MLflow | Kestra encadena puntuar, monitorear y reentrenar |
| Monitoreo | WAPE/RMSSE por corte | Pruebas de dbt | — | Deriva, calidad, desempeño, sistema y alertas en Grafana |

## PSet 1 → PSet 2

Son las observaciones de la defensa del PSet 1, las únicas que hizo el profesor. Detalle completo en
`docs/enfoque_proyecto.md`.

| # | Observación | Cambio | Archivos |
|---|---|---|---|
| 1 | Las ventas observadas no son demanda | Se marcan los días con quiebre sospechado (dos reglas, conservadora y binomial negativa), sin imputarlos. Se declara que el servicio logrado es optimista | `dbt/models/intermediate/int_stockout_flags.sql` y `.yml`, `dbt/models/marts/fact_sales.sql` (columnas `is_suspected_stockout_*`), `docs/calidad_datos.md` |
| 2 | La pregunta dependía de inventario, órdenes y costos inventados | Se pasa a stock de seguridad y punto de reorden para un servicio objetivo: ambos se miden con el error del pronóstico, que sí está en los datos. La métrica de negocio es el exceso de inventario con el mismo servicio | `docs/enfoque_proyecto.md`, `src/validacion.py` (`inventario`), `api/main.py` (`decidir`: punto de reorden y orden) |
| 3 | Un solo baseline no demuestra nada | El PSet 2 comparó cuatro: media de 28 días, naive semanal, año anterior (t−364) y Croston SBA. El año anterior pierde en todos los niveles (sesgo −14 %). Desde el PSet 3, la vara es la regla `ventas_28d/4`, junto con la ingenua | `dbt/models/marts/dim_date.sql` (`date_key_ly_364`), `docs/historial/PSet2_memo_*.pdf`, `notebooks/03_baseline_candidatos.ipynb`, `src/pipeline.py` (regla) |
| 4 | El WAPE por serie premia pronosticar ceros: 1,000 frente a 1,33–1,58 de los baselines, por el 91 % de series intermitentes | Se reemplaza por el WRMSSE ponderado por ingreso, con el WAPE pooled y el sesgo como secundarias | `src/validacion.py` (`wrmsse`), `docs/enfoque_proyecto.md` |

## PSet 2 → PSet 3

Detalle en `README_pset3.md` y en el memo del PSet 3 (`docs/historial/`).

- **Horizonte de 28 a 7 días.** El punto de reorden se calcula para un lead time de 7 días (el caso base del
  PSet 2), así que basta pronosticar la demanda acumulada de la semana siguiente.
- **De diario a semanal por serie.** Una fila por serie y origen semanal: 26 features de historia,
  intermitencia, tendencia, precio y calendario.
- **Muestra de 3.000 series de clase A.** La clase A concentra el ingreso y es donde el modelo puede aportar.
  Entrenar ~59 M filas diarias en cinco candidatos con tuning no cabía en el plazo.
- **Métrica de negocio:** exceso de inventario en USD cuando cada método fija su stock de seguridad para cubrir
  el 95 % de las semanas (cuantiles calibrados fuera de muestra).
- **Línea base de negocio:** `ventas_28d / 4`, la regla que usaría un planificador sin modelo.
- **Ganador:** LightGBM (Poisson), registrado como `champion` en MLflow.

## PSet 3 → PSet 4

- **Modelo en producción reentrenado con corte d_1857** (versión 3 del registro, alias `champion`), con los
  mismos hiperparámetros del ganador del PSet 3. El campeón del PSet 3 vio datos hasta d_1913. Si se usara,
  los lotes simulados caerían dentro de su entrenamiento. Los 12 lotes (orígenes d_1858 a d_1935) quedan fuera.
- **Producción simulada por lotes semanales.** El target de cada lote llega una semana después, como en un
  negocio real.
- **Deriva inducida a propósito desde el lote 6:** las ventas de FOODS suben 40 % y luego 5 % por semana. Se
  probaron dos diseños antes:
  - Una caída de nivel: los lags la corrigen solos y reentrenar no aporta.
  - Un crecimiento de 8 % semanal: el PSI global nunca alerta.
- **API de predicción con decisión de inventario.** Con `inventario_actual`, la API devuelve pronóstico, stock
  de seguridad, punto de reorden y unidades a pedir. Si el modelo falla o se activa `MODO_RESPALDO`, responde
  con la regla `ventas_28d/4`: la línea base del PSet 3 pasa a ser el plan de contingencia.
- **Reentrenamiento con aprobación humana.** Kestra entrena un challenger y recomienda promoverlo solo si:
  - Reduce el exceso a igual servicio en más de la desviación estándar de la CV del PSet 3.
  - No empeora el WRMSSE.

  La decisión final es una pausa que una persona aprueba o rechaza.
- **Corrección del disparador después de la simulación.** El disparador contaba el lote en que se decidió el
  reentrenamiento, que todavía había predicho el champion anterior. Por eso el segundo reentrenamiento se
  disparó en el lote 10 con los lotes 8 (v3) y 9 (v5). Ahora solo cuentan los lotes posteriores a la última
  decisión. Con la regla corregida habría saltado en el lote 11 (lotes 9 y 10, ambos del v5, sobre el umbral).
  La simulación registrada se corrió con la regla anterior y no se repitió.
- **Tope al reloj simulado de la ingesta.** El 12-dic el cron semanal de `load_sales_week` lanzó una carga fuera
  de rango (semana 287) que no cargó nada, pero terminó en SUCCESS y disparó `transform`: dbt corrió completo y
  Spark falló porque no estaba levantado. Ahora el cron solo dispara hasta el 2026-10-03, la última semana
  (277); el backfill sigue funcionando. La transformación corrió dos veces porque quedaba una copia huérfana del
  flow en un tenant interno de Kestra, creada por error durante la construcción; se borró.
- **Repetición en vivo del lote 8 para el video (12-dic).** Para grabar el ciclo completo se dejó la v3 como champion
  fuera de cámara, se lanzó `reentrenamiento` con `lote_actual=8` y se aprobó en Kestra: el challenger quedó como
  v8, con el mismo resultado que la v5 original (+1,845 USD; WRMSSE 0,9118 frente a 0,9659). Después se hizo el
  rollback a la v6 en cámara (3,1 s), se borraron de REENTRENAMIENTOS las dos filas de la repetición y `challenger`
  volvió a la v7. La v8 queda en el registro con la etiqueta `nota` que lo explica; no es parte de la simulación.
  La semana 277 también se recargó en cámara: la carga la reemplaza y la OBT quedó con las mismas 59.181.090 filas.
- **Revisión del tuning del PSet 3 frente a los lotes.** Los cortes 4 y 5 de la CV del PSet 3 usaban los orígenes
  de los lotes 1 a 8. Se repitió la búsqueda con la CV antes de d_1858 (experimento `m5-forecast-tuning-limpio`):
  los hiperparámetros de la v3 empatan con el ganador limpio (WRMSSE 0,8073 frente a 0,8065, con una variación entre
  cortes de 0,016–0,018), así que la v3 y la simulación se mantienen. Detalle en el documento técnico, sección 10.
- **Logs de Kestra sin falsos errores.** Kestra marca como ERROR todo lo que una tarea escribe en la salida de
  error, así que las advertencias de Snowflake y de NumPy aparecían en rojo aunque la tarea terminara bien. Ahora
  se silencian en el código y las tareas Python declaran `pythonVersion: "3.12"`, la de la imagen; sin eso, Kestra
  avisaba en cada tarea que no podía deducirla. Las ejecuciones de la simulación conservan esas líneas; desde el
  12-dic, el log de `monitoreo` solo muestra la alerta.
- **Ejecución de `monitoreo` del lote 8 marcada como FAILED.** El reentrenamiento que lanzó terminó bien: la v5 se
  aprobó y quedó como champion. Lo que falló fue el flujo padre, que no pudo leer la salida `estado` del hijo,
  porque `reentrenamiento` se reinició dos veces durante la construcción (la v4 es el intento fallido). En los
  lotes 10 y 12 el ciclo terminó en verde, sin reinicios. La ejecución no se editó: queda como evidencia.
- **Frontend de reposición** (`frontend/`, http://localhost:3001). Muestra el pedido semanal de cada tienda y
  explica cada producto (venta esperada + colchón − inventario), con recálculo contra la API. Lo pide el uso real
  del modelo: el encargado no lee Swagger ni Grafana. Para leer el pedido se agregaron las rutas `GET /pedidos` y
  `GET /pedidos/{tienda}/{producto}`, que salen del registro SQLite de la API.
- **Grafana en lugar de Streamlit.** Decisión del equipo; Grafana lee una copia en Postgres de las tablas de
  monitoreo (Snowflake sigue siendo la fuente de verdad).
- **Estructura del repositorio:** el PSet 2 y el PSet 3 se movieron a `proyecto_final/`, con un solo
  `docker-compose.yml` (Kestra, Postgres, MLflow, API y Grafana).

## Feedback del profesor

- PSet 1: se incorporó por completo (tabla de la sección "PSet 1 → PSet 2", con el archivo de cada cambio).
- PSets 2 y 3: no hubo observaciones del profesor.
