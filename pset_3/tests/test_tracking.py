"""Registro de corridas: parámetros y métricas que dependen del modelo y de `registrar_modelo`."""
import subprocess

import mlflow
import pytest
from sklearn.dummy import DummyRegressor

from src import config
from src.features import FEATURES
from src.pipeline import construir_modelo, construir_regla
from src.tracking import commit_git, registrar_corrida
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


def test_corrida_sin_modelo(servidor, tabla):
    from src.validacion import evaluar_predicciones

    resumen, oof = evaluar_predicciones(tabla, tabla["ventas_28d"] / 4)
    extra = {"estimador": "chronos", "hp_contexto": "104"}
    r = registrar_corrida("prueba", None, tabla, META, resumen, oof, "prueba", "fundacional", 0, parametros_extra=extra)
    assert r["model_uri"] is None
    datos = mlflow.get_run(r["run_id"]).data
    assert datos.params["estimador"] == "chronos" and datos.params["hp_contexto"] == "104"
    assert datos.params["log_features"] == "no_aplica" and datos.params["log_objetivo"] == "no_aplica"
    assert not [k for k in datos.params if k.startswith("hp_") and k != "hp_contexto"]
    assert "segundos_entrenamiento" not in datos.metrics and datos.metrics["segundos_ajuste_corte_media"] == 0
    assert "cv_wrmsse_media" in datos.metrics and datos.tags["familia"] == "fundacional"
    assert any(a.path == "oof.parquet" for a in mlflow.MlflowClient().list_artifacts(r["run_id"]))
    # sin parametros_extra, el estimador queda "no_aplica"
    r2 = registrar_corrida("prueba2", None, tabla, META, resumen, oof, "prueba", "fundacional", 0, registrar_modelo=True)
    assert mlflow.get_run(r2["run_id"]).data.params["estimador"] == "no_aplica" and r2["model_uri"] is None


def test_corrida_solo_validacion_no_registra_metricas_de_entrenamiento(servidor, tabla):
    from src.validacion import evaluar_predicciones

    resumen, oof = evaluar_predicciones(tabla, tabla["ventas_28d"] / 4, solo_validacion=True, segmento=None)
    r = registrar_corrida("prueba", None, tabla, META, resumen, oof, "prueba", "llm_prompting", 0)
    datos = mlflow.get_run(r["run_id"]).data
    assert not [k for k in datos.metrics if k.startswith(("train_", "brecha_", "corte_train_"))]
    assert datos.metrics["cv_wrmsse_media"] == pytest.approx(resumen["cv_wrmsse"].mean())
    assert "cv_exceso_usd_media" in datos.metrics and "corte_wrmsse" in datos.metrics


def test_commit_git_solo_marca_dirty_por_src(tmp_path, monkeypatch):
    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=tmp_path, check=True, capture_output=True)

    for carpeta in ("src", "notebooks"):
        (tmp_path / carpeta).mkdir()
        (tmp_path / carpeta / "a.txt").write_text("1")
    git("init")
    git("add", ".")
    git("commit", "-m", "inicial")
    monkeypatch.setattr(config, "RAIZ", tmp_path)
    limpio = commit_git()
    assert not limpio.endswith("-dirty")
    (tmp_path / "notebooks" / "a.txt").write_text("salidas nuevas")  # ejecutar un notebook no ensucia
    assert commit_git() == limpio
    (tmp_path / "src" / "a.txt").write_text("codigo nuevo")
    assert commit_git() == limpio + "-dirty"
