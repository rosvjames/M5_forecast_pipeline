"""Genera los fixtures de las pruebas de la API (se ejecuta a mano; el resultado se versiona).

Uso (con MLflow arriba y la tabla semanal del PSet 3 como parquet):

    MLFLOW_TRACKING_URI=http://localhost:5001 \
        .venv/bin/python tests/fixtures/generar_fixtures.py RUTA/tabla_semanal.parquet

Produce, junto a este archivo:
  - modelo_v3/            el champion exportado con mlflow.sklearn.save_model (cloudpickle + código de src/);
  - cuantiles.json        los cuantiles de stock de seguridad de esa versión (artefacto de su corrida);
  - muestra.parquet       500 filas fijas de los lotes 1 a 4 (orígenes 1858 a 1879), semilla fija;
  - metrica_muestra.json  wrmsse del modelo registrado sobre la muestra (también se registra en MLflow como
                          `muestra_ci_wrmsse` en la corrida de la versión).
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import mlflow
import pandas as pd
from mlflow import MlflowClient

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))

from src import config  # noqa: E402
from src.features import FEATURES  # noqa: E402
from src.validacion import wrmsse  # noqa: E402

AQUI = Path(__file__).resolve().parent
VERSION = 3
SEMILLA_MUESTRA = 20261211
N_MUESTRA = 500
ORIGENES = (1858, 1879)  # lotes 1 a 4 del PSet 4
COLUMNAS = ["item_id", "store_id", "dept_id", "origen", "y", "_escala", "_peso", "precio", *FEATURES]


def main(ruta_tabla: str) -> None:
    cliente = MlflowClient()
    version = cliente.get_model_version(config.MODELO_REGISTRADO, str(VERSION))
    uri = f"models:/{config.MODELO_REGISTRADO}/{VERSION}"

    # --- muestra fija ---
    tabla = pd.read_parquet(ruta_tabla)
    candidatas = tabla[tabla["origen"].between(*ORIGENES)]
    muestra = candidatas.sample(n=N_MUESTRA, random_state=SEMILLA_MUESTRA)
    muestra = muestra[list(dict.fromkeys(COLUMNAS))].sort_values(["origen", "item_id", "store_id"]).reset_index(drop=True)
    muestra.to_parquet(AQUI / "muestra.parquet", index=False)

    # --- modelo exportado ---
    modelo = mlflow.sklearn.load_model(uri)
    firma = mlflow.models.get_model_info(uri).signature
    destino = AQUI / "modelo_v3"
    if destino.exists():
        shutil.rmtree(destino)  # solo la carpeta que este mismo script genera
    mlflow.sklearn.save_model(
        modelo, str(destino), signature=firma, input_example=muestra[FEATURES].head(5),
        code_paths=[str(RAIZ / "src")], serialization_format="cloudpickle",
        # Requisitos explícitos: evita que MLflow los infiera cargando el modelo de nuevo.
        pip_requirements=["mlflow==3.18.0", "scikit-learn==1.9.1", "lightgbm==4.7.0", "pandas==3.1.1",
                          "numpy==2.5.5", "cloudpickle"])

    # --- cuantiles de la versión ---
    ruta_q = mlflow.artifacts.download_artifacts(run_id=version.run_id, artifact_path="cuantiles.json")
    shutil.copy(ruta_q, AQUI / "cuantiles.json")

    # --- métrica de referencia: la produce el modelo REGISTRADO (no la copia exportada) ---
    pred = modelo.predict(muestra[FEATURES])
    valor = wrmsse(muestra["y"], pred, muestra["_escala"], muestra["_peso"], muestra["item_id"] + "|" + muestra["store_id"])
    referencia = {"version": VERSION, "run_id": version.run_id, "metrica": "wrmsse", "valor": valor,
                  "n_filas": len(muestra), "semilla_muestra": SEMILLA_MUESTRA, "origenes": list(ORIGENES),
                  "prediccion_total": float(pred.sum()), "y_total": float(muestra["y"].sum())}
    (AQUI / "metrica_muestra.json").write_text(json.dumps(referencia, indent=2))
    cliente.log_metric(version.run_id, "muestra_ci_wrmsse", valor)
    print(json.dumps(referencia, indent=2))


if __name__ == "__main__":
    main(sys.argv[1])
