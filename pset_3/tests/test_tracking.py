"""Registro de corridas: parámetros y métricas que dependen del modelo y de `registrar_modelo`."""
import mlflow
import pytest
from sklearn.dummy import DummyRegressor

from src.features import FEATURES
from src.pipeline import construir_modelo, construir_regla
from src.tracking import registrar_corrida
from src.validacion import evaluar_cv

META = {"tabla_origen": "PRUEBA", "fuente": "prueba", "fecha_corte": "2016-05-22", "sha256": "0" * 64}


@pytest.fixture()
def servidor(tmp_path):
    previo = mlflow.get_tracking_uri()
    mlflow.set_tracking_uri(f"sqlite:///{tmp_path / 'mlflow.db'}")
    mlflow.create_experiment("prueba-tracking", artifact_location=(tmp_path / "artefactos").as_uri())
    mlflow.set_experiment("prueba-tracking")
    yield
    mlflow.set_tracking_uri(previo)


def _registrar(tabla, modelo, **kw):
    resumen, oof = evaluar_cv(modelo, tabla)
    r = registrar_corrida("prueba", modelo, tabla, META, resumen, oof, "prueba", "prueba", 0, **kw)
    return mlflow.get_run(r["run_id"]).data, resumen


def test_corrida_sin_ajuste_final(servidor, tabla):
    datos, resumen = _registrar(tabla, construir_modelo(DummyRegressor(), log_objetivo=True, log_features=False),
                                registrar_modelo=False)
    assert datos.params["log_features"] == "False" and datos.params["log_objetivo"] == "True"
    assert datos.params["n_features"] == str(len(FEATURES))
    assert "segundos_entrenamiento" not in datos.metrics
    assert datos.metrics["segundos_ajuste_corte_media"] == pytest.approx(resumen["segundos_ajuste"].mean())


def test_corrida_con_modelo_y_log_features(servidor, tabla):
    datos, _ = _registrar(tabla, construir_modelo(DummyRegressor()), registrar_modelo=True)
    assert datos.params["log_features"] == "True" and datos.params["log_objetivo"] == "False"
    assert datos.metrics["segundos_entrenamiento"] > 0 and "segundos_ajuste_corte_media" in datos.metrics


def test_regla_no_aplica_logs(servidor, tabla):
    datos, _ = _registrar(tabla, construir_regla(), registrar_modelo=False)
    assert datos.params["log_features"] == "no_aplica" and datos.params["log_objetivo"] == "no_aplica"
