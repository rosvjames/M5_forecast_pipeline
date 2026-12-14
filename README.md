# M5 Forecast Pipeline — Proyecto final de Ciencia de Datos

Grupo: Isabella Tulcán, Gabriel Ávalos, Keoma Quiroga, David Bucheli, James Soto · USFQ

El proyecto pronostica la demanda de la semana siguiente de cada producto en cada tienda (dataset M5) y la
convierte en una orden de reposición: «pedir N unidades». **Resultado:** con la demanda estable, el modelo
necesita 6,7 % menos inventario que la regla actual (3,20 USD por serie y semana) con el mismo 95 % de servicio,
y le gana en 11 de los 12 lotes simulados.

## Entregables

| Entregable | Dónde |
|---|---|
| Video de la demostración (4:41) | https://youtu.be/xtCYDWPaYQ4 |
| Documento técnico | [`proyecto_final/docs/PSet4_memo_Soto_Tulcan_Avalos_Quiroga_Bucheli.pdf`](proyecto_final/docs/PSet4_memo_Soto_Tulcan_Avalos_Quiroga_Bucheli.pdf) |
| Presentación ejecutiva | [`proyecto_final/docs/PSet4_presentacion_Soto_Tulcan_Avalos_Quiroga_Bucheli.pdf`](proyecto_final/docs/PSet4_presentacion_Soto_Tulcan_Avalos_Quiroga_Bucheli.pdf) |
| Cómo reproducirlo desde cero | [`proyecto_final/README.md`](proyecto_final/README.md) |
| Evidencia de la simulación (CSV) | [`proyecto_final/docs/`](proyecto_final/docs/): predicciones, monitoreo, alertas, corridas y reentrenamientos |
| Correcciones y cambios de decisión | [`proyecto_final/docs/cambios.md`](proyecto_final/docs/cambios.md) |
| Memos y pitch de los PSets 1 a 3 | [`proyecto_final/docs/historial/`](proyecto_final/docs/historial/) |

Todo el código vive en [`proyecto_final/`](proyecto_final/): ingesta con Kestra, Snowflake, dbt y Spark;
experimentación con MLflow; API de predicción, simulación de producción, monitoreo con Grafana y reentrenamiento
con aprobación humana. Todo se levanta con un solo `docker compose`.

Los flujos de GitHub Actions están en `.github/workflows/` de la raíz porque GitHub solo los ejecuta desde ahí;
trabajan sobre `proyecto_final/`. CI corre las pruebas en cada push y pull request. CD publica la imagen de la API
en `ghcr.io/rosvjames/m5-forecast-api:<sha>` en cada merge a `main`.
