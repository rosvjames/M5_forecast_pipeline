"""Entrenamiento del modelo de producción y reentrenamiento con challenger (PSet 4).

Tres comandos (los usan el README y el flujo kestra/reentrenamiento.yml):

  python -m src.reentrenar produccion
      Modelo de producción: hiperparámetros del champion del PSet 3 (versión 1), entrenado con
      ENTRENAMIENTO_BASE (objetivos que terminan ≤ config.CORTE_PRODUCCION). Se registra con alias champion.

  python -m src.reentrenar challenger --lote-actual K --motivo "..."
      Al procesar el lote K ya llegaron los targets de los lotes 1..K−1. El lote de evaluación es K−1 (el
      etiquetado más reciente); el challenger se entrena con ENTRENAMIENTO_BASE + lotes 1..K−2, misma
      preparación (src/pipeline.py) e hiperparámetros del champion, sin repetir el tuning. Se registra con
      alias challenger y tag fase=reentrenamiento. Champion y challenger se evalúan en el lote K−1, que
      ninguno de los dos vio. Imprime la recomendación de la regla de promoción.

  python -m src.reentrenar decidir --version V --aprobado true|false --motivo "..." [--lote-actual K]
      Decisión humana después de la pausa: si se aprueba, el alias champion pasa a la versión V; si no, el
      champion queda intacto y se registra el motivo. Ambas quedan en la tabla REENTRENAMIENTOS.

Regla de promoción (sección 4 del enunciado): el challenger reemplaza al champion si, en el mismo lote de
evaluación, su exceso de inventario a igual servicio (95 %) es menor que el del champion por más de una
desviación estándar de la CV del champion en esa métrica (cv_exceso_usd_std del PSet 3), y su wrmsse no es
peor. Ventana de reentrenamiento: todo el histórico, con peso PESO_LOTES_RECIENTES en cada fila de los lotes
recientes (ver docs/cambios.md).
"""
from __future__ import annotations

import argparse
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import mlflow
import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor
from mlflow import MlflowClient
from mlflow.models import infer_signature

from src import almacen, config, pipeline, validacion
from src.features import FEATURES

RUN_CHAMPION_PSET3 = "99727a2e225644c2a3c778adc6b1bfa4"  # LightGBM ajustado, versión 1 del registro
RUN_REGLA_PSET3 = "8908a669a88f411e9676392f42119054"  # regla ventas_28d / 4 (sus predicciones fuera de muestra)
PESO_LOTES_RECIENTES = 20.0  # cada fila de un lote reciente pesa como 20 semanas del histórico
LINAJE = {"tabla_obt": config.TABLA_ORIGEN,
          "tablas_gold": "M5.GOLD.FACT_SALES, M5.GOLD.DIM_DATE, M5.GOLD.DIM_ITEM, M5.GOLD.DIM_STORE, "
                         "M5.GOLD.DIM_DATE_STATE"}


# ------------------------------------------------------------------------------------------------
# MLflow
# ------------------------------------------------------------------------------------------------
def configurar() -> MlflowClient:
    from dotenv import load_dotenv
    load_dotenv(config.RAIZ / ".env")
    mlflow.set_tracking_uri(os.environ["MLFLOW_TRACKING_URI"])
    mlflow.set_experiment(config.EXPERIMENTO)
    return MlflowClient()


def _valor(v: str):
    if v == "None":
        return None
    for tipo in (int, float):
        try:
            return tipo(v)
        except ValueError:
            pass
    return v


def hiperparametros(cliente: MlflowClient, run_id: str) -> dict:
    """Hiperparámetros del estimador (parámetros hp_* de la corrida)."""
    params = cliente.get_run(run_id).data.params
    return {k[3:]: _valor(v) for k, v in params.items() if k.startswith("hp_")}


def version_por_alias(cliente: MlflowClient, alias: str):
    return cliente.get_model_version_by_alias(config.MODELO_REGISTRADO, alias)


def cuantiles_de_version(cliente: MlflowClient, version) -> dict:
    ruta = mlflow.artifacts.download_artifacts(run_id=version.run_id, artifact_path="cuantiles.json")
    return json.loads(Path(ruta).read_text())


def cuantiles_oof(run_id: str, corte: int) -> dict:
    """Cuantil del 95 % del error normalizado por departamento, solo con predicciones fuera de muestra cuyo
    objetivo termina a más tardar en `corte` (el modelo de producción no vio nada posterior)."""
    oof = pd.read_parquet(mlflow.artifacts.download_artifacts(run_id=run_id, artifact_path="oof.parquet"))
    oof = oof[oof["origen"] + config.HORIZONTE - 1 <= corte]
    return validacion.inventario(oof["y"], oof["pred"], oof["_escala"], oof["precio"], oof["dept_id"])["cuantiles"]


# ------------------------------------------------------------------------------------------------
# Datos y modelo
# ------------------------------------------------------------------------------------------------
def leer_base() -> pd.DataFrame:
    return almacen.leer("SELECT * FROM ENTRENAMIENTO_BASE")


def leer_lotes_etiquetados(hasta_lote: int) -> pd.DataFrame:
    """Lotes 1..hasta_lote con su target (solo los que ya llegaron)."""
    return almacen.leer("""
        SELECT l.*, t.y FROM LOTES l
        JOIN TARGETS t ON t.lote = l.lote AND t.item_id = l.item_id AND t.store_id = l.store_id
        WHERE l.lote <= %s""", (hasta_lote,))


def _tipos(df: pd.DataFrame) -> pd.DataFrame:
    """Snowflake devuelve NUMBER como objetos/decimales: se fijan los tipos del PSet 3."""
    d = df.copy()
    for c in FEATURES + ["y", "escala", "peso"]:
        if c in d and c not in ("dept_id", "store_id"):
            d[c] = pd.to_numeric(d[c], errors="coerce").astype(float)
    for c in ("dept_id", "store_id", "item_id"):
        d[c] = d[c].astype(str)
    return d


def entrenar(tabla: pd.DataFrame, hp: dict, pesos=None):
    modelo = pipeline.construir_modelo(LGBMRegressor(**hp), log_features=False)
    kwargs = {} if pesos is None else {"modelo__sample_weight": np.asarray(pesos, float)}
    return modelo.fit(tabla[FEATURES], tabla["y"], **kwargs)


def registrar(modelo, tabla: pd.DataFrame, nombre: str, fase: str, motivo: str, alias: str, cuantiles: dict,
              params_extra: dict, tags_extra: dict | None = None) -> dict:
    """Registra corrida + versión del modelo y mueve `alias` a la versión nueva."""
    cliente = MlflowClient()
    from src.tracking import commit_git
    with mlflow.start_run(run_name=nombre) as run:
        mlflow.log_params({f"hp_{k}": str(v) for k, v in hp_de(modelo).items()})
        mlflow.log_params({"estimador": "LGBMRegressor", "log_features": False, "log_objetivo": False,
                           "n_features": len(FEATURES), "horizonte": config.HORIZONTE,
                           "datos_filas_entrenamiento": len(tabla), **params_extra})
        mlflow.set_tags({"fase": fase, "familia": "boosting", "motivo": motivo, "git_commit": commit_git(),
                         **LINAJE, **(tags_extra or {})})
        with tempfile.TemporaryDirectory() as tmp:
            ruta = Path(tmp) / "cuantiles.json"
            ruta.write_text(json.dumps(cuantiles, indent=2))
            mlflow.log_artifact(str(ruta))
        ejemplo = tabla[FEATURES].head(5)
        info = mlflow.sklearn.log_model(modelo, name="modelo",
                                        signature=infer_signature(ejemplo, modelo.predict(ejemplo)),
                                        input_example=ejemplo, code_paths=[str(config.RAIZ / "src")],
                                        serialization_format="cloudpickle",
                                        registered_model_name=config.MODELO_REGISTRADO)
    version = info.registered_model_version
    cliente.set_registered_model_alias(config.MODELO_REGISTRADO, alias, version)
    cliente.update_model_version(config.MODELO_REGISTRADO, version, description=f"{fase}: {motivo}")
    return {"run_id": run.info.run_id, "version": int(version)}


def hp_de(modelo) -> dict:
    return modelo.named_steps["modelo"].regresor.get_params(deep=False)


# ------------------------------------------------------------------------------------------------
# Comandos
# ------------------------------------------------------------------------------------------------
def cmd_produccion(_args) -> dict:
    cliente = configurar()
    hp = hiperparametros(cliente, RUN_CHAMPION_PSET3)
    base = _tipos(leer_base())
    modelo = entrenar(base, hp)
    cuantiles = {"modelo": cuantiles_oof(RUN_CHAMPION_PSET3, config.CORTE_PRODUCCION),
                 "regla": cuantiles_oof(RUN_REGLA_PSET3, config.CORTE_PRODUCCION)}
    res = registrar(modelo, base, "produccion_corte_d1857", fase="produccion",
                    motivo=f"modelo de producción: hiperparámetros de la versión 1, objetivos hasta d_{config.CORTE_PRODUCCION}",
                    alias="champion", cuantiles=cuantiles,
                    params_extra={"corte_entrenamiento": config.CORTE_PRODUCCION, "ventana": "historico",
                                  "lotes_en_entrenamiento": "ninguno", "run_hiperparametros": RUN_CHAMPION_PSET3,
                                  "tabla_entrenamiento": f"M5.{config.ESQUEMA_PRODUCCION}.ENTRENAMIENTO_BASE",
                                  "datos_sha256": str(base["snapshot_sha256"].iloc[0])})
    print(json.dumps(res))
    return res


def evaluar(modelo_uri: str, lote: pd.DataFrame, cuantiles: dict) -> dict:
    """Métricas de un modelo en un lote etiquetado. `cuantiles` es el cuantiles.json de la versión: se usan los
    del modelo (por departamento), con los que la API fija el stock de seguridad."""
    m = mlflow.sklearn.load_model(modelo_uri)
    return validacion.metricas_lote(lote, m.predict(lote[FEATURES]), cuantiles["modelo"])


def regla_promocion(m_champion: dict, m_challenger: dict, desviacion_cv: float) -> dict:
    mejora = m_champion["exceso_igual_servicio_usd"] - m_challenger["exceso_igual_servicio_usd"]
    no_empeora = m_challenger["wrmsse"] <= m_champion["wrmsse"]
    promover = bool(mejora > desviacion_cv and no_empeora)
    texto = (f"exceso a igual servicio: champion {m_champion['exceso_igual_servicio_usd']:.3f} USD, challenger "
             f"{m_challenger['exceso_igual_servicio_usd']:.3f} USD (mejora {mejora:+.3f}; umbral {desviacion_cv:.3f}); "
             f"wrmsse champion {m_champion['wrmsse']:.4f}, challenger {m_challenger['wrmsse']:.4f}")
    return {"promover": promover, "mejora_usd": mejora, "umbral_usd": desviacion_cv, "detalle": texto}


def cmd_challenger(args) -> dict:
    cliente = configurar()
    k = args.lote_actual
    lote_eval, ultimo_entrena = k - config.RETRASO_TARGET_LOTES, k - config.RETRASO_TARGET_LOTES - 1
    if lote_eval < 1:
        raise SystemExit("Todavía no llegó el target de ningún lote: no hay con qué reentrenar ni evaluar.")
    champion = version_por_alias(cliente, "champion")
    hp = hiperparametros(cliente, champion.run_id)
    cuantiles = cuantiles_de_version(cliente, champion)

    base = _tipos(leer_base())
    etiquetados = _tipos(leer_lotes_etiquetados(lote_eval))
    recientes = etiquetados[etiquetados["lote"] <= ultimo_entrena]
    evaluacion = etiquetados[etiquetados["lote"] == lote_eval]
    tabla = pd.concat([base.assign(lote=0), recientes], ignore_index=True)
    pesos = np.where(tabla["lote"] > 0, PESO_LOTES_RECIENTES, 1.0)
    modelo = entrenar(tabla, hp, pesos)

    res = registrar(modelo, tabla, f"reentrenamiento_lote_{k:02d}", fase="reentrenamiento", motivo=args.motivo,
                    alias="challenger", cuantiles=cuantiles,
                    params_extra={"lote_actual": k, "lote_evaluacion": lote_eval,
                                  "lotes_en_entrenamiento": f"1..{ultimo_entrena}" if ultimo_entrena >= 1 else "ninguno",
                                  "ventana": f"historico + lotes recientes con peso {PESO_LOTES_RECIENTES:g}",
                                  "peso_lotes_recientes": PESO_LOTES_RECIENTES,
                                  "run_hiperparametros": champion.run_id, "version_champion": champion.version,
                                  "tabla_entrenamiento": f"M5.{config.ESQUEMA_PRODUCCION}.ENTRENAMIENTO_BASE + LOTES",
                                  "datos_sha256": str(base["snapshot_sha256"].iloc[0])},
                    tags_extra={"lote_disparo": str(k)})
    uri_challenger = f"models:/{config.MODELO_REGISTRADO}/{res['version']}"
    m_ch = evaluar(f"models:/{config.MODELO_REGISTRADO}/{champion.version}", evaluacion, cuantiles)
    m_cl = evaluar(uri_challenger, evaluacion, cuantiles)
    desviacion = cliente.get_run(RUN_CHAMPION_PSET3).data.metrics["cv_exceso_usd_std"]
    decision = regla_promocion(m_ch, m_cl, desviacion)
    with mlflow.start_run(run_id=res["run_id"]):
        mlflow.log_metrics({f"eval_{k2}_challenger": v for k2, v in m_cl.items()}
                           | {f"eval_{k2}_champion": v for k2, v in m_ch.items()}
                           | {"regla_promover": float(decision["promover"])})
    salida = {"lote_actual": k, "lote_evaluacion": lote_eval, "motivo": args.motivo,
              "version_champion": int(champion.version), "version_challenger": res["version"],
              "run_id_challenger": res["run_id"], "champion": m_ch, "challenger": m_cl, **decision}
    _registrar_reentrenamiento(salida, estado="pendiente", aprobado=None, motivo_decision="esperando aprobación")
    print(json.dumps(salida, default=float))
    from src.produccion import salida_kestra
    salida_kestra(version_challenger=res["version"], version_champion=int(champion.version),
                  recomienda_promover=decision["promover"], detalle=decision["detalle"], lote_evaluacion=lote_eval)
    return salida


def _registrar_reentrenamiento(s: dict, estado: str, aprobado, motivo_decision: str) -> None:
    fila = pd.DataFrame([{
        "ts": datetime.now(timezone.utc).replace(tzinfo=None), "lote_actual": s["lote_actual"],
        "lote_evaluacion": s.get("lote_evaluacion"), "motivo_disparo": s.get("motivo"),
        "version_champion": s.get("version_champion"), "version_challenger": s.get("version_challenger"),
        "run_id_challenger": s.get("run_id_challenger"),
        "wrmsse_champion": s.get("champion", {}).get("wrmsse"), "wrmsse_challenger": s.get("challenger", {}).get("wrmsse"),
        "exceso_igual_servicio_champion": s.get("champion", {}).get("exceso_igual_servicio_usd"),
        "exceso_igual_servicio_challenger": s.get("challenger", {}).get("exceso_igual_servicio_usd"),
        "regla_recomienda_promover": s.get("promover"), "detalle_regla": s.get("detalle"),
        "estado": estado,
        # 1 / 0, o vacío mientras está pendiente: la primera fila (pendiente) fija el tipo NUMBER de la columna.
        "aprobado": None if aprobado is None else int(bool(aprobado)), "motivo_decision": motivo_decision}])
    almacen.escribir(fila, "REENTRENAMIENTOS")


def cmd_decidir(args) -> dict:
    cliente = configurar()
    aprobado = args.aprobado.lower() in ("true", "1", "si", "sí", "yes")
    anterior = version_por_alias(cliente, "champion")
    if aprobado:
        cliente.set_registered_model_alias(config.MODELO_REGISTRADO, "champion", str(args.version))
        cliente.set_model_version_tag(config.MODELO_REGISTRADO, str(args.version), "aprobacion", args.motivo)
        estado = "aprobado"
    else:
        cliente.set_model_version_tag(config.MODELO_REGISTRADO, str(args.version), "rechazo", args.motivo)
        estado = "rechazado"
    s = {"lote_actual": args.lote_actual, "version_champion": int(anterior.version),
         "version_challenger": int(args.version)}
    _registrar_reentrenamiento(s, estado=estado, aprobado=aprobado, motivo_decision=args.motivo)
    salida = {"estado": estado, "champion_anterior": int(anterior.version),
              "champion_actual": int(version_por_alias(cliente, "champion").version)}
    print(json.dumps(salida))
    from src.produccion import salida_kestra
    salida_kestra(**salida)
    return salida


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="comando", required=True)
    sub.add_parser("produccion")
    c = sub.add_parser("challenger")
    c.add_argument("--lote-actual", type=int, required=True)
    c.add_argument("--motivo", required=True)
    d = sub.add_parser("decidir")
    d.add_argument("--version", type=int, required=True)
    d.add_argument("--aprobado", required=True)
    d.add_argument("--motivo", required=True)
    d.add_argument("--lote-actual", type=int, default=None)
    args = p.parse_args(argv)
    {"produccion": cmd_produccion, "challenger": cmd_challenger, "decidir": cmd_decidir}[args.comando](args)


if __name__ == "__main__":
    main()
