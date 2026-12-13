"""Ajuste de hiperparámetros: espacios, regla de selección, reproducibilidad y registro anidado."""
import mlflow
import numpy as np
import optuna
import pandas as pd
import pytest
from sklearn.linear_model import Ridge

from src import config, tuning
from src.features import FEATURES
from src.pipeline import construir_modelo
from src.tracking import registrar_corrida
from src.validacion import evaluar_cv

META = {"tabla_origen": "PRUEBA", "fuente": "prueba", "fecha_corte": "2016-05-22", "sha256": "0" * 64}


@pytest.fixture()
def servidor(tmp_path):
    previo = mlflow.get_tracking_uri()
    mlflow.set_tracking_uri(f"sqlite:///{tmp_path / 'mlflow.db'}")
    exp = mlflow.create_experiment("prueba-tuning", artifact_location=(tmp_path / "artefactos").as_uri())
    mlflow.set_experiment("prueba-tuning")
    yield exp
    mlflow.set_tracking_uri(previo)


def _estudio(seed=config.SEMILLA):
    return optuna.create_study(direction="minimize", sampler=optuna.samplers.TPESampler(seed=seed))


@pytest.mark.parametrize("familia", list(tuning.ESTIMADORES))
def test_espacio_construye_y_ajusta(familia):
    """Con varias configuraciones propuestas, el estimador se construye y se ajusta con 200 filas."""
    rng = np.random.default_rng(0)
    X, y = rng.normal(size=(200, 5)), rng.poisson(5, size=200).astype(float)
    estudio = _estudio()
    for _ in range(6):
        trial = estudio.ask()
        hp = tuning.espacio(familia, trial)
        tuning.ESTIMADORES[familia](**hp).fit(X, y)
        estudio.tell(trial, 0.0)


@pytest.mark.parametrize("familia", list(tuning.ESTIMADORES))
def test_espacios_describen_lo_que_se_propone(familia):
    """La tabla ESPACIOS (que se muestra en el notebook) coincide con lo que `espacio` pide al trial."""
    estudio, pedidos = _estudio(), set()
    for _ in range(40):
        trial = estudio.ask()
        tuning.espacio(familia, trial)
        pedidos |= set(trial.params)
        estudio.tell(trial, 0.0)
    assert pedidos == set(tuning.ESPACIOS[familia].index)
    assert set(tuning.ESPACIOS[familia].columns) == {"rango", "escala", "justificación"}


def test_tweedie_solo_con_su_objetivo():
    estudio = _estudio()
    for _ in range(40):
        trial = estudio.ask()
        hp = tuning.espacio("boosting", trial)
        assert ("tweedie_variance_power" in hp) == (hp["objective"] == "tweedie")
        estudio.tell(trial, 0.0)


@pytest.mark.parametrize("familia", list(tuning.ESTIMADORES))
def test_misma_semilla_mismas_configuraciones(familia):
    def objetivo(trial):  # determinista: depende solo de lo propuesto
        tuning.espacio(familia, trial)
        return sum(v for v in trial.params.values() if isinstance(v, (int, float)) and not isinstance(v, bool))

    def proponer():
        estudio = _estudio()
        estudio.optimize(objetivo, n_trials=15)
        return [t.params for t in estudio.trials]

    assert proponer() == proponer()


def _corridas(filas):
    return pd.DataFrame(filas, columns=["tags.fase", "tags.familia", "metrics.cv_wrmsse_media"])


def test_candidatos_excluye_fundacional_y_elige_los_tres_mejores():
    corridas = _corridas([("candidato", "fundacional", 0.50), ("candidato", "boosting", 0.82), ("candidato", "bagging", 0.83),
                          ("candidato", "lineal", 0.86), ("candidato", "red_neuronal", 0.91),
                          ("baseline", "regla_negocio", 0.60), ("preparacion", "boosting", 0.70)])
    elegidos = tuning.candidatos_a_ajustar(corridas)
    assert list(elegidos["tags.familia"]) == ["boosting", "bagging", "lineal"]


def test_candidatos_insuficientes():
    with pytest.raises(ValueError):
        tuning.candidatos_a_ajustar(_corridas([("candidato", "fundacional", 0.5), ("candidato", "lineal", 0.8)]))


def test_comparacion_pareada():
    p = tuning.comparacion_pareada([1.0, 1.0, 1.0, 1.0], [0.9, 0.8, 1.1, 0.9])
    assert p["media"] == pytest.approx(0.075) and p["ganados"] == 3 and p["cortes"] == 4
    assert p["std"] == pytest.approx(np.std([0.1, 0.2, -0.1, 0.1], ddof=1))


def test_ajustar_registra_padre_e_hijas(servidor, tabla):
    modelo = construir_modelo(Ridge(), log_objetivo=False, log_features=False)
    resumen, oof = evaluar_cv(modelo, tabla)
    registrar_corrida("ridge", modelo, tabla, META, resumen, oof, "candidato", "lineal", config.SEMILLA, registrar_modelo=False)
    corridas = mlflow.search_runs([servidor], filter_string="tags.fase = 'candidato'")
    defecto = corridas.iloc[0]

    r = tuning.ajustar("lineal", tabla, META, defecto, n_config=2)

    todas = mlflow.search_runs([servidor], filter_string="tags.fase = 'tuning'")
    padres, hijas = todas[todas["tags.rol"] == "padre"], todas[todas["tags.rol"] == "hija"]
    assert len(padres) == 1 and len(hijas) == 2
    assert set(hijas["tags.mlflow.parentRunId"]) == {r["run_id_padre"]} == set(padres["run_id"])
    assert set(hijas["run_id"]) == set(r["run_ids_hijas"])
    assert set(hijas["params.trial"]) == {"0", "1"} and (hijas["tags.familia"] == "lineal").all()
    assert hijas["metrics.cv_wrmsse_media"].notna().all() and hijas["metrics.segundos_ajuste_corte_media"].notna().all()
    assert not hijas["metrics.segundos_entrenamiento"].notna().any()  # las hijas no re-ajustan ni guardan modelo

    p = padres.iloc[0]
    mejor = hijas["metrics.cv_wrmsse_media"].min()
    assert p["metrics.cv_wrmsse_media"] == pytest.approx(mejor)
    assert p["metrics.cv_wrmsse_defecto"] == pytest.approx(defecto["metrics.cv_wrmsse_media"])
    assert p["metrics.mejora_wrmsse"] == pytest.approx(p["metrics.cv_wrmsse_defecto"] - mejor)
    assert p["metrics.mejora_supera_desviacion"] == float(p["metrics.mejora_wrmsse"] > p["metrics.cv_wrmsse_std"])
    assert p["params.n_config"] == "2" and p["metrics.segundos_busqueda"] > 0 and p["metrics.segundos_entrenamiento"] > 0
    assert p["metrics.cortes_ganados"] in range(6)

    cargado = mlflow.sklearn.load_model(r["model_uri"])
    assert cargado.predict(tabla[FEATURES].head(5)).shape == (5,)
    assert list(r["configuraciones"]["trial"]) == [0, 1]
