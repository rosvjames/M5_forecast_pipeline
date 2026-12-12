"""Exporta la evidencia de la producción simulada a docs/*.csv (entregable del PSet 4).

Uso: python -m src.exportar

Fuentes: las tablas de Snowflake del esquema de producción y el experimento de MLflow. Los CSV se versionan:
quien revise el proyecto no necesita acceso a Snowflake ni a MLflow para ver qué pasó en cada lote.
"""
import json
import os

import mlflow

from src import almacen, config

DESTINO = config.RAIZ / "docs"

# (tabla de Snowflake, archivo, orden)
TABLAS = [
    ("PREDICCIONES", "predicciones.csv", "lote, item_id, store_id, seq"),
    ("MONITOREO", "monitoreo.csv", "lote, tipo, metrica, segmento, feature"),
    ("DESEMPENO", "desempeno.csv", "lote, segmento, predictor"),
    ("ALERTAS", "alertas.csv", "lote, severidad, alerta_id, segmento, feature"),
    ("REENTRENAMIENTOS", "reentrenamientos.csv", "ts"),
]


def exportar_tabla(tabla: str, archivo: str, orden: str) -> int:
    df = almacen.leer(f"SELECT * FROM {tabla} ORDER BY {orden}")
    if tabla == "PREDICCIONES":
        # Las 26 entradas de cada solicitud ya están en LOTES; aquí basta la respuesta de la API. Se conserva solo
        # inventario_actual, que no está en LOTES.
        df["inventario_actual"] = df.pop("entradas").map(
            lambda e: (json.loads(e) if isinstance(e, str) else e).get("inventario_actual"))
    df.to_csv(DESTINO / archivo, index=False)
    return len(df)


def exportar_corridas() -> int:
    mlflow.set_tracking_uri(os.environ["MLFLOW_TRACKING_URI"])
    corridas = mlflow.search_runs(experiment_names=[config.EXPERIMENTO], max_results=50000)
    # Todas las corridas del experimento: las del PSet 3 (baseline, candidatos, tuning, final) y las del PSet 4
    # (fase = produccion y fase = reentrenamiento).
    corridas.sort_values("start_time").to_csv(DESTINO / "corridas.csv", index=False)
    return len(corridas)


def main() -> None:
    DESTINO.mkdir(parents=True, exist_ok=True)
    for tabla, archivo, orden in TABLAS:
        print(f"{archivo}: {exportar_tabla(tabla, archivo, orden)} filas")
    print(f"corridas.csv: {exportar_corridas()} filas")


if __name__ == "__main__":
    main()
