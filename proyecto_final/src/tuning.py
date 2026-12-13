"""Ajuste de hiperparámetros (PSet 3): Optuna con TPE, una corrida hija de MLflow por configuración."""
from __future__ import annotations

from time import perf_counter

import mlflow
import numpy as np
import optuna
import pandas as pd
from lightgbm import LGBMRegressor
from mlflow import MlflowClient
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import Ridge
from sklearn.neural_network import MLPRegressor

from src import config, tracking
from src.pipeline import construir_modelo
from src.validacion import evaluar_cv, resumir

FASE = "tuning"
N_MODELOS = 3  # cuántos candidatos entrenables se ajustan

# ---------------------------------------------------------------------------------------------
# Espacios de búsqueda. Una sola fuente: `espacio` los recorre y el notebook los muestra como tabla.
# Cada hiperparámetro: nombre, tipo ("float", "int" o "cat"), límites (o `opciones`), `log` (escala logarítmica),
# `condicion` opcional ((otro hiperparámetro, valor)) y la justificación del rango y la escala.
# ---------------------------------------------------------------------------------------------
def _p(nombre, tipo, justificacion, bajo=None, alto=None, log=False, opciones=None, condicion=None):
    return {"nombre": nombre, "tipo": tipo, "bajo": bajo, "alto": alto, "log": log, "opciones": opciones,
            "condicion": condicion, "justificacion": justificacion}


CAPAS = {"64": (64,), "128": (128,), "64-32": (64, 32), "128-64": (128, 64)}

_ESPACIOS = {
    "boosting": [
        _p("learning_rate", "float", "Actúa de forma multiplicativa (0,01 a 0,02 pesa como 0,1 a 0,2): escala log; el defecto (0,1) queda dentro.",
           0.01, 0.3, log=True),
        _p("n_estimators", "int", "Se compensa con la tasa de aprendizaje; de 100 (defecto) a 10 veces más, sin parada temprana.", 100, 1000),
        _p("num_leaves", "int", "Complejidad de cada árbol; el efecto es relativo (8 a 16 pesa más que 248 a 256): escala log; incluye el defecto (31).",
           8, 256, log=True),
        _p("min_child_samples", "int", "Filas mínimas por hoja, regularización principal contra hojas con pocas series; escala log; defecto 20.",
           5, 200, log=True),
        _p("subsample", "float", "Fracción de filas por árbol: por debajo de 0,5 el ruido supera el beneficio; 1,0 es el defecto.", 0.5, 1.0),
        _p("colsample_bytree", "float", "Fracción de features por árbol, decorrelaciona los árboles; mismo rango que `subsample`.", 0.5, 1.0),
        _p("reg_lambda", "float", "Regularización L2 de las hojas; va de casi nula a fuerte, en órdenes de magnitud: escala log; defecto 0.",
           1e-3, 10.0, log=True),
        _p("objective", "cat", "El EDA mostró cola larga y 11 % de ceros: Poisson y Tweedie modelan conteos no negativos; regression es el defecto.",
           opciones=["regression", "poisson", "tweedie"]),
        _p("tweedie_variance_power", "float", "Entre 1 (Poisson) y 2 (gamma), sin los extremos; solo existe con objective=tweedie.",
           1.1, 1.9, condicion=("objective", "tweedie")),
    ],
    "bagging": [
        _p("n_estimators", "int", "Más árboles reducen la varianza con rendimientos decrecientes; el techo lo fija el costo de ajuste.", 100, 300),
        _p("max_depth", "int", "El defecto (sin límite) sobreajusta; un tope de 6 a 30 cubre desde árboles someros hasta casi profundos.", 6, 30),
        _p("min_samples_leaf", "int", "Regularización principal: el efecto es relativo (1 a 2 pesa más que 49 a 50): escala log; 1 es el defecto.",
           1, 50, log=True),
        _p("max_features", "float", "Fracción de features por división; menos features decorrelacionan los árboles; 1,0 es el defecto.", 0.2, 1.0),
        _p("max_samples", "float", "Fracción de filas por árbol (bootstrap); menos filas bajan el costo y el sobreajuste.", 0.3, 0.8),
    ],
    "lineal": [
        _p("alpha", "float", "Penalización L2: cubre de casi nula a dominante sobre características estandarizadas (siete órdenes de magnitud): escala log.",
           1e-2, 1e5, log=True),
        _p("positive", "cat", "Forzar coeficientes no negativos regulariza y evita pronósticos extremos; es una decisión binaria.",
           opciones=[False, True]),
    ],
    "red_neuronal": [
        _p("hidden_layer_sizes", "cat", "Arquitecturas pequeñas: con cientos de miles de filas, más capacidad sobreajusta y cuesta tiempo.",
           opciones=list(CAPAS)),
        _p("alpha", "float", "Penalización L2 de los pesos; órdenes de magnitud: escala log; el defecto (1e-4) queda dentro.", 1e-5, 1e-1, log=True),
        _p("learning_rate_init", "float", "Paso inicial de Adam; órdenes de magnitud: escala log; el defecto (1e-3) queda dentro.", 1e-4, 1e-2, log=True),
        _p("batch_size", "cat", "Lotes grandes aceleran cada época; 256 da más actualizaciones, 1024 menos ruido.", opciones=[256, 1024]),
    ],
}

ESTIMADORES = {"boosting": LGBMRegressor, "bagging": RandomForestRegressor, "lineal": Ridge, "red_neuronal": MLPRegressor}
FIJOS = {"boosting": {"subsample_freq": 1, "random_state": config.SEMILLA, "verbose": -1},
          "bagging": {"n_jobs": -1, "random_state": config.SEMILLA},
          "lineal": {},
          "red_neuronal": {"early_stopping": True, "max_iter": 100, "random_state": config.SEMILLA}}

ESPACIOS = {f: pd.DataFrame([{"hiperparámetro": p["nombre"],
                              "rango": (", ".join(map(str, p["opciones"])) if p["tipo"] == "cat" else f"{p['bajo']:g} a {p['alto']:g}")
                                       + (f" (solo si {p['condicion'][0]}={p['condicion'][1]})" if p["condicion"] else ""),
                              "escala": "categórica" if p["tipo"] == "cat" else ("log" if p["log"] else "lineal"),
                              "justificación": p["justificacion"]} for p in ps]).set_index("hiperparámetro")
            for f, ps in _ESPACIOS.items()}


def espacio(familia: str, trial: optuna.trial.Trial) -> dict:
    """Hiperparámetros propuestos por `trial`, listos para `ESTIMADORES[familia](**hp)` (incluye los fijos)."""
    hp = {}
    for p in _ESPACIOS[familia]:
        if p["condicion"] and hp[p["condicion"][0]] != p["condicion"][1]:
            continue
        n = p["nombre"]
        if p["tipo"] == "cat":
            hp[n] = trial.suggest_categorical(n, p["opciones"])
        elif p["tipo"] == "int":
            hp[n] = trial.suggest_int(n, p["bajo"], p["alto"], log=p["log"])
        else:
            hp[n] = trial.suggest_float(n, p["bajo"], p["alto"], log=p["log"])
    if "hidden_layer_sizes" in hp:
        hp["hidden_layer_sizes"] = CAPAS[hp["hidden_layer_sizes"]]
    return hp | FIJOS[familia]


# ---------------------------------------------------------------------------------------------
# Qué se ajusta
# ---------------------------------------------------------------------------------------------
def candidatos_a_ajustar(corridas: pd.DataFrame) -> pd.DataFrame:
    """Los N_MODELOS candidatos entrenables con menor `cv_wrmsse_media` (filas de `mlflow.search_runs`).

    El modelo fundacional (y cualquier familia sin espacio de búsqueda) queda fuera: es zero-shot, no tiene
    hiperparámetros que entrenar.
    """
    cand = corridas[(corridas["tags.fase"] == "candidato") & corridas["tags.familia"].isin(ESTIMADORES)]
    if len(cand) < N_MODELOS:
        raise ValueError(f"Hay {len(cand)} candidatos entrenables y se necesitan {N_MODELOS}.")
    return cand.sort_values("metrics.cv_wrmsse_media").head(N_MODELOS)


def comparacion_pareada(cv_defecto, cv_ajustado) -> dict:
    """Diferencia por corte defecto − ajustado (positiva: el ajustado es mejor): media, desviación y cortes ganados."""
    d = np.asarray(cv_defecto, float) - np.asarray(cv_ajustado, float)
    return {"media": float(d.mean()), "std": float(d.std(ddof=1)), "ganados": int((d > 0).sum()), "cortes": len(d)}


def _cv_por_corte(run_id: str, metrica="corte_wrmsse") -> np.ndarray:
    historia = sorted(MlflowClient().get_metric_history(run_id, metrica), key=lambda m: m.step)
    return np.array([m.value for m in historia])


# ---------------------------------------------------------------------------------------------
# Búsqueda
# ---------------------------------------------------------------------------------------------
def ajustar(familia: str, tabla: pd.DataFrame, meta: dict, corrida_defecto: pd.Series,
            n_config: int = config.N_CONFIG_TUNING) -> dict:
    """Busca hiperparámetros de `familia` con Optuna (TPE) y registra el resultado en MLflow.

    `corrida_defecto` es la fila de `mlflow.search_runs` de la corrida candidata (sin ajustar) de la familia:
    de ella salen `log_features`, `log_objetivo` y la referencia contra la que se mide la mejora. Cada
    configuración es una corrida hija anidada; la corrida padre guarda la mejor (métricas de CV, `oof.parquet`
    y el modelo ajustado con todo el desarrollo). Devuelve el estudio, la tabla de configuraciones, los ids de
    corridas y los resultados de la mejor.
    """
    prep = {"log_objetivo": corrida_defecto["params.log_objetivo"] == "True",
            "log_features": corrida_defecto["params.log_features"] == "True"}
    defecto_id = corrida_defecto["run_id"]
    filas, hijas, mejor = [], [], {}
    t0 = perf_counter()

    def objetivo(trial):
        modelo = construir_modelo(ESTIMADORES[familia](**espacio(familia, trial)), **prep)
        resumen, oof = evaluar_cv(modelo, tabla)
        r = tracking.registrar_corrida(f"{familia}_{trial.number:02d}", modelo, tabla, meta, resumen, oof, FASE, familia,
                                       config.SEMILLA, registrar_modelo=False, anidada=True,
                                       parametros_extra={"trial": trial.number}, tags_extra={"rol": "hija"})
        res = resumir(resumen)
        hijas.append(r["run_id"])
        filas.append({"trial": trial.number, **trial.params, "run_id": r["run_id"],
                      **{k: res[k] for k in ["cv_wrmsse_media", "cv_wrmsse_std", "train_wrmsse", "brecha_wrmsse",
                                              "cv_sesgo_media", "cv_exceso_usd_media", "segundos_ajuste_media"]}})
        if not mejor or res["cv_wrmsse_media"] < mejor["res"]["cv_wrmsse_media"]:
            mejor.update(modelo=modelo, resumen=resumen, oof=oof, res=res, trial=trial.number)
        return res["cv_wrmsse_media"]

    optuna.logging.set_verbosity(optuna.logging.WARNING)
    estudio = optuna.create_study(direction="minimize", sampler=optuna.samplers.TPESampler(seed=config.SEMILLA))
    with mlflow.start_run(run_name=f"tuning_{familia}") as padre:
        mlflow.set_tags({"fase": FASE, "familia": familia, "rol": "padre"})
        estudio.optimize(objetivo, n_trials=n_config)
        segundos_busqueda = perf_counter() - t0
        res = mejor["res"]
        mejora = float(corrida_defecto["metrics.cv_wrmsse_media"] - res["cv_wrmsse_media"])
        pareado = comparacion_pareada(_cv_por_corte(defecto_id), mejor["resumen"]["cv_wrmsse"])
        supera = mejora > res["cv_wrmsse_std"]  # criterio del enunciado: la mejora debe exceder la desviación entre cortes
        r = tracking.registrar_corrida(f"tuning_{familia}", mejor["modelo"], tabla, meta, mejor["resumen"], mejor["oof"],
                                       FASE, familia, config.SEMILLA, registrar_modelo=True, en_curso=True,
                                       parametros_extra={"n_config": n_config, "mejor_trial": mejor["trial"],
                                                         "sampler": "TPESampler", "corrida_defecto": defecto_id},
                                       tags_extra={"rol": "padre"})
        mlflow.log_metrics({"cv_wrmsse_defecto": float(corrida_defecto["metrics.cv_wrmsse_media"]),
                            "mejora_wrmsse": mejora, "mejora_supera_desviacion": float(supera),
                            "mejora_pareada_media": pareado["media"], "mejora_pareada_std": pareado["std"],
                            "cortes_ganados": pareado["ganados"], "segundos_busqueda": segundos_busqueda})
    tabla_config = pd.DataFrame(filas).sort_values("trial").reset_index(drop=True)
    return {"estudio": estudio, "configuraciones": tabla_config, "run_id_padre": padre.info.run_id, "run_ids_hijas": hijas,
            "model_uri": r["model_uri"], "mejor_trial": mejor["trial"], "resumen_por_corte": mejor["resumen"],
            "res": res, "mejora": mejora, "supera_desviacion": supera, "pareado": pareado,
            "segundos_busqueda": segundos_busqueda, "preparacion": prep}
