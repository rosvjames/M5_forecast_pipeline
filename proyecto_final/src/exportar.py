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
    # Bitácora de cada reentrenamiento en Snowflake: disparo, comparación y decisión humana.
    ("REENTRENAMIENTOS", "decisiones_reentrenamiento.csv", "ts"),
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


def exportar_corridas() -> tuple[int, int]:
    """corridas.csv: todas las corridas del experimento (PSet 3 y PSet 4). reentrenamientos.csv: solo las de
    fase = reentrenamiento, como pide el enunciado."""
    mlflow.set_tracking_uri(os.environ["MLFLOW_TRACKING_URI"])
    corridas = mlflow.search_runs(experiment_names=[config.EXPERIMENTO], max_results=50000).sort_values("start_time")
    corridas.to_csv(DESTINO / "corridas.csv", index=False)
    reentrenos = corridas[corridas["tags.fase"] == "reentrenamiento"].dropna(axis=1, how="all")
    reentrenos.to_csv(DESTINO / "reentrenamientos.csv", index=False)
    return len(corridas), len(reentrenos)


def main() -> None:
    DESTINO.mkdir(parents=True, exist_ok=True)
    for tabla, archivo, orden in TABLAS:
        print(f"{archivo}: {exportar_tabla(tabla, archivo, orden)} filas")
    n_corridas, n_reentrenos = exportar_corridas()
    print(f"corridas.csv: {n_corridas} filas; reentrenamientos.csv: {n_reentrenos} filas")


if __name__ == "__main__":
    main()
