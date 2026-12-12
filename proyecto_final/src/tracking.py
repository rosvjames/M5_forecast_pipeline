"""Registro de corridas en MLflow (PSet 3)."""
from __future__ import annotations

import os
import subprocess
import tempfile
from contextlib import nullcontext
from math import isnan
from pathlib import Path
from time import perf_counter

import mlflow
import mlflow.data
import mlflow.sklearn
from dotenv import load_dotenv
from mlflow.models import infer_signature
from sklearn.base import clone
from sklearn.compose import TransformedTargetRegressor

from src import config
from src.features import FEATURES
from src.pipeline import RecorteNoNegativo
from src.validacion import resumir


def configurar(experimento: str = config.EXPERIMENTO) -> None:
    """Lee proyecto_final/.env, fija el servidor de MLflow y el experimento."""
    load_dotenv(config.RAIZ / ".env")
    mlflow.set_tracking_uri(os.environ["MLFLOW_TRACKING_URI"])
    mlflow.set_experiment(experimento)


def commit_git() -> str:
    """Hash corto de HEAD; con sufijo `-dirty` si hay cambios sin commitear en `src/`.

    Solo `src/` cuenta: es el código que determina los resultados. Los notebooks no, porque ejecutarlos
    reescribe sus salidas y, de contarlos, todas las corridas posteriores al primer notebook saldrían
    `-dirty` aunque el código no hubiera cambiado.
    """
    def git(*args):
        return subprocess.run(["git", *args], cwd=config.RAIZ, capture_output=True, text=True, check=True).stdout.strip()

    hash_corto = git("rev-parse", "--short", "HEAD")
    sucio = git("status", "--porcelain", "--", "src")
    return hash_corto + ("-dirty" if sucio else "")


def _estimador_final(modelo):
    """(estimador de fondo, log_objetivo, log_features): sin el recorte ni el envoltorio del objetivo.

    Los dos indicadores son bool, o "no_aplica" si el modelo no tiene preprocesador (la regla de negocio).
    """
    if modelo is None:  # predictor sin objeto scikit-learn (modelo fundacional, LLM)
        return None, "no_aplica", "no_aplica"
    e = modelo.steps[-1][1]
    if "prep" in modelo.named_steps:
        sesgadas = next(t for n, t, _ in modelo.named_steps["prep"].transformers if n == "sesgadas")
        log_features = "log" in sesgadas.named_steps
    else:
        return e, "no_aplica", "no_aplica"
    if isinstance(e, RecorteNoNegativo):
        e = e.regresor
    if isinstance(e, TransformedTargetRegressor):
        return e.regressor, True, log_features
    return e, False, log_features


def registrar_corrida(nombre, modelo, tabla, meta, resumen_por_corte, oof, fase, familia, semilla,
                      registrar_modelo=True, anidada=False, parametros_extra=None, tags_extra=None,
                      en_curso=False) -> dict:
    """Crea una corrida con parámetros, métricas, tags y artefactos. Devuelve {"run_id", "model_uri"}.

    Con `registrar_modelo=True` re-ajusta el modelo con todo el desarrollo (mide `segundos_entrenamiento`)
    y lo guarda; sin él no hay ajuste final (es lo que se usa al hacer tuning). `train_*` es la media
    entre cortes del error en entrenamiento (si es NaN, porque solo se evaluó la validación, no se registra).
    Con `modelo=None` (predictor sin objeto scikit-learn) no hay hiperparámetros `hp_*`, ni ajuste final,
    ni modelo registrado (se ignora `registrar_modelo`); `estimador`, `log_objetivo` y `log_features` salen de `parametros_extra` o quedan en "no_aplica".
    `segundos_cv` suma ajuste y predicción de validación; `segundos_ajuste_corte_media` es el ajuste medio por corte.
    Con `en_curso=True` no abre una corrida: registra todo en la corrida activa (es lo que hace el tuning con su padre).
    """
    desarrollo = tabla[tabla["conjunto"] == "desarrollo"]
    res = resumir(resumen_por_corte)
    estimador, log_objetivo, log_features = _estimador_final(modelo)

    with (nullcontext(mlflow.active_run()) if en_curso else mlflow.start_run(run_name=nombre, nested=anidada)) as run:
        params = {} if estimador is None else {f"hp_{k}": str(v) for k, v in estimador.get_params(deep=False).items()}
        params |= {"estimador": "no_aplica" if estimador is None else type(estimador).__name__,
                   "semilla": semilla, "log_objetivo": log_objetivo,
                   "log_features": log_features, "n_features": len(FEATURES),
                   "n_cortes": len(resumen_por_corte), "horizonte": config.HORIZONTE,
                   "datos_tabla_origen": meta["tabla_origen"], "datos_fuente": meta["fuente"],
                   "datos_fecha_corte": meta["fecha_corte"], "datos_sha256": meta["sha256"],
                   "datos_filas_desarrollo": len(desarrollo),
                   "datos_series": desarrollo[["item_id", "store_id"]].drop_duplicates().shape[0]}
        mlflow.log_params(params | (parametros_extra or {}))
        mlflow.set_tags({"fase": fase, "familia": familia, "git_commit": commit_git(), **(tags_extra or {})})

        dataset = mlflow.data.from_pandas(desarrollo, source=meta["tabla_origen"], targets="y",
                                          name="tabla_semanal_desarrollo", digest=meta["sha256"][:16])
        mlflow.log_input(dataset, context="desarrollo")

        claves = [f"{pre}_{n}" for n in ["wrmsse", "wape", "sesgo", "mae"] for pre in ("train", "brecha")]
        claves += [f"cv_{n}_{est}" for n in ["wrmsse", "wape", "sesgo", "mae", "exceso_usd"] for est in ("media", "std")]
        claves += ["cv_ss_usd_media", "cv_faltante_usd_media"]
        mlflow.log_metrics({k: res[k] for k in claves if not isnan(res[k])})  # sin entrenamiento: train_* y brecha_* en NaN
        mlflow.log_metric("segundos_cv", float((resumen_por_corte["segundos_ajuste"]
                                                + resumen_por_corte["segundos_prediccion"]).sum()))
        mlflow.log_metric("segundos_ajuste_corte_media", float(resumen_por_corte["segundos_ajuste"].mean()))
        for fila in resumen_por_corte.itertuples():
            for n in ["wrmsse", "wape", "sesgo", "exceso_usd"]:
                mlflow.log_metric(f"corte_{n}", getattr(fila, f"cv_{n}"), step=fila.corte)
            if not isnan(fila.train_wrmsse):
                mlflow.log_metric("corte_train_wrmsse", fila.train_wrmsse, step=fila.corte)

        with tempfile.TemporaryDirectory() as tmp:
            ruta = Path(tmp) / "oof.parquet"
            oof.to_parquet(ruta, index=False)
            mlflow.log_artifact(str(ruta))

        model_uri = None
        if registrar_modelo and modelo is not None:
            # Ajuste final con todo el desarrollo: es el modelo que se guarda.
            final = clone(modelo)
            t0 = perf_counter()
            final.fit(desarrollo[FEATURES], desarrollo["y"])
            mlflow.log_metric("segundos_entrenamiento", perf_counter() - t0)
            ejemplo = desarrollo[FEATURES].head(5)
            t0 = perf_counter()
            # cloudpickle y no skops (el formato por defecto): skops rechaza nuestras clases y, al importarse,
            # carga torch antes que lightgbm, y esa combinación de libomp cierra el proceso en macOS.
            info = mlflow.sklearn.log_model(final, name="modelo", signature=infer_signature(ejemplo, final.predict(ejemplo)),
                                            input_example=ejemplo, code_paths=[str(config.RAIZ / "src")],
                                            serialization_format="cloudpickle")
            mlflow.log_metric("segundos_registro_modelo", perf_counter() - t0)  # serializar y subir el modelo
            model_uri = info.model_uri
    return {"run_id": run.info.run_id, "model_uri": model_uri}
