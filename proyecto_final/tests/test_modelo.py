"""El modelo exportado a tests/fixtures/ reproduce la métrica que el modelo registrado produjo sobre la muestra fija."""
import json

import mlflow.sklearn
import pytest

from src.features import FEATURES
from src.validacion import wrmsse

# Tolerancia: 1e-6 en términos absolutos sobre un wrmsse de ~0,64.
# - Por qué no exacto: la predicción de LightGBM suma árboles en coma flotante y el orden de la suma puede
#   variar con el número de hilos o la CPU; eso mueve el resultado en ~1e-12, no más.
# - Por qué no más holgada: cualquier cambio real del modelo (otra versión, otros hiperparámetros, otra
#   preparación de datos) mueve el wrmsse en el orden de 1e-3 a 1e-1, 3 a 5 órdenes de magnitud por encima.
#   1e-6 deja pasar el ruido numérico y detecta cualquier modelo distinto.
TOLERANCIA = 1e-6


def test_el_modelo_reproduce_la_metrica_registrada(ruta_modelo, muestra, dir_fixtures, proteger_src):
    modelo = mlflow.sklearn.load_model(str(ruta_modelo))
    pred = modelo.predict(muestra[FEATURES])
    serie = muestra["item_id"] + "|" + muestra["store_id"]
    valor = wrmsse(muestra["y"], pred, muestra["_escala"], muestra["_peso"], serie)
    ref = json.loads((dir_fixtures / "metrica_muestra.json").read_text())
    assert ref["metrica"] == "wrmsse" and ref["n_filas"] == len(muestra)
    assert valor == pytest.approx(ref["valor"], abs=TOLERANCIA)


def test_la_api_reproduce_las_predicciones_del_modelo(cliente, ruta_modelo, muestra, fila_a_cuerpo, proteger_src):
    """La API no debe alterar el pronóstico: mismas features, misma predicción que el modelo cargado directamente."""
    modelo = mlflow.sklearn.load_model(str(ruta_modelo))
    filas = muestra.iloc[:15]
    esperado = modelo.predict(filas[FEATURES])
    for (_, fila), pred in zip(filas.iterrows(), esperado):
        d = cliente.post("/predecir", json=fila_a_cuerpo(fila)).json()
        assert d["prediccion_unidades_7d"] == pytest.approx(pred, abs=1e-9)
