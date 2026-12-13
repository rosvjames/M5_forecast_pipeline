"""Monitoreo de un lote: métricas de sistema, de modelo y de datos, deriva, alertas y disparador de reentrenamiento.

  python -m monitoreo.alertas --lote K --inicio <ISO> --fin <ISO>
      Lo ejecuta kestra/monitoreo.yml después de puntuar el lote K. Calcula:
      - sistema: latencia p50/p95, tasa de 4xx y 5xx y volumen de las solicitudes del lote (ventana inicio–fin);
      - modelo: distribución de las predicciones del lote K y tasa de cada decisión; desempeño técnico y de
        negocio del lote K − 1, cuyo target acaba de llegar (también el de la regla de negocio, para la sección 9);
      - datos: faltantes, valores fuera del rango visto en entrenamiento y categorías no vistas del lote K;
      - deriva: PSI por feature y categoría con KS / chi-cuadrado de respaldo (monitoreo/deriva.py).
      Escribe MONITOREO (formato largo), DESEMPENO y ALERTAS, y decide si se reentrena.
  python -m monitoreo.alertas --lote 13 --solo-desempeno
      Tras el último lote: evalúa el desempeño del lote 12 cuando llega su target.

Disparadores del reentrenamiento (sección 7.1). La deriva de datos sola nunca reentrena.
- Desempeño: el wrmsse supera UMBRAL_WRMSSE en los N_LOTES_DESEMPENO lotes etiquetados más recientes, todos
  posteriores al último reentrenamiento.
- Calendario: pasaron LOTES_CALENDARIO lotes desde la puesta en producción o desde el último reentrenamiento.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from monitoreo import deriva
from src import almacen, config, validacion
from src.features import FEATURES
from src.produccion import salida_kestra

# Referencia de deriva conceptual: wrmsse por origen de la CV temporal del champion del PSet 3 (versión 1,
# 5 cortes × 4 orígenes), solo los 12 orígenes cuyo objetivo termina antes del corte de producción (d_1857).
# Media 0,6809 y desviación 0,0524 (las calcula referencia_desempeno()). Un lote es un origen, por eso la
# referencia es por origen y no por corte de 4 orígenes (el cv_wrmsse de 0,807 mezcla 4 semanas).
WRMSSE_REF_MEDIA = 0.6809
WRMSSE_REF_DESV = 0.0524
UMBRAL_WRMSSE = round(WRMSSE_REF_MEDIA + 2 * WRMSSE_REF_DESV, 4)  # 0,7857
N_LOTES_DESEMPENO = 2
LOTES_CALENDARIO = 8

# Plantilla de alertas (sección 6.3): métrica, umbral, ventana, severidad, quién la recibe y acción.
ALERTAS = [
    {"id": "psi_alto", "metrica": "PSI de una feature de historia, intermitencia o precio, por categoría",
     "umbral": "> 0,25", "ventana": "1 lote", "severidad": "Alta", "destinatario": "Equipo de datos",
     "accion": "Revisar la fuente (¿error de carga o cambio real de la demanda?) y mirar el desempeño del lote "
               "cuando llegue su target; no reentrena por sí sola"},
    {"id": "psi_moderado", "metrica": "PSI de una feature de historia, intermitencia o precio, por categoría",
     "umbral": "0,10 – 0,25", "ventana": "1 lote", "severidad": "Baja", "destinatario": "Equipo de datos (log)",
     "accion": "Registrar y vigilar el siguiente lote"},
    {"id": "faltantes", "metrica": "Faltantes de una feature por encima de los de la referencia",
     "umbral": "> 5 puntos porcentuales", "ventana": "1 lote", "severidad": "Alta", "destinatario": "Equipo de datos",
     "accion": "Revisar la ingesta (Kestra/dbt) antes de usar el lote; si persiste, modo respaldo"},
    {"id": "categoria_no_vista", "metrica": "Filas con dept_id o store_id no vistos en entrenamiento",
     "umbral": "> 0", "ventana": "1 lote", "severidad": "Alta", "destinatario": "Equipo de datos",
     "accion": "Esas filas se predicen sin la categoría (OneHot la ignora): revisar el maestro de tiendas"},
    {"id": "fuera_rango", "metrica": "Filas con una feature fuera del rango visto en entrenamiento",
     "umbral": "> 1 %", "ventana": "1 lote", "severidad": "Media", "destinatario": "Equipo de datos",
     "accion": "Revisar si son valores reales (el árbol extrapola plano) o errores de la fuente"},
    {"id": "wrmsse_lote", "metrica": "wrmsse del lote (cuando llega su target)",
     "umbral": f"> {UMBRAL_WRMSSE} (media + 2 desv. de la CV por origen)", "ventana": "1 lote",
     "severidad": "Media", "destinatario": "Equipo de datos", "accion": "Vigilar: si se repite, se reentrena"},
    {"id": "wrmsse_sostenido", "metrica": "wrmsse del lote",
     "umbral": f"> {UMBRAL_WRMSSE}", "ventana": f"{N_LOTES_DESEMPENO} lotes seguidos", "severidad": "Alta",
     "destinatario": "Equipo de datos y responsable de abastecimiento",
     "accion": "Dispara kestra/reentrenamiento.yml (challenger + aprobación humana)"},
    {"id": "servicio_bajo", "metrica": "Servicio logrado con el punto de reorden del modelo",
     "umbral": "< 0,90 (objetivo 0,95)", "ventana": "1 lote", "severidad": "Alta",
     "destinatario": "Responsable de abastecimiento",
     "accion": "Revisar faltantes por departamento; subir el stock de seguridad a mano mientras se reentrena"},
    {"id": "sesgo", "metrica": "Sesgo del pronóstico del lote", "umbral": "|sesgo| > 10 %", "ventana": "1 lote",
     "severidad": "Media", "destinatario": "Equipo de datos", "accion": "Revisar si la demanda cambió de nivel"},
    {"id": "peor_que_regla", "metrica": "Exceso a igual servicio del modelo frente a la regla de negocio",
     "umbral": "modelo > regla", "ventana": "2 lotes seguidos", "severidad": "Alta",
     "destinatario": "Responsable de abastecimiento",
     "accion": "Criterio de retirada: activar el interruptor de respaldo (regla) hasta que un reentrenamiento "
               "aprobado vuelva a superar a la regla"},
    {"id": "latencia_p95", "metrica": "Latencia p95 de /predecir", "umbral": "> 250 ms", "ventana": "1 lote",
     "severidad": "Media", "destinatario": "Plataforma", "accion": "Revisar recursos del contenedor de la API"},
    {"id": "errores_5xx", "metrica": "Tasa de respuestas 5xx", "umbral": "> 1 %", "ventana": "1 lote",
     "severidad": "Alta", "destinatario": "Plataforma", "accion": "Revisar logs de la API; si el modelo falla, modo respaldo"},
    {"id": "errores_4xx", "metrica": "Tasa de respuestas 4xx", "umbral": "> 5 %", "ventana": "1 lote",
     "severidad": "Media", "destinatario": "Equipo de datos",
     "accion": "Revisar qué campo rechaza la validación (cambio de contrato en el cliente)"},
]
POR_ID = {a["id"]: a for a in ALERTAS}


def referencia_desempeno(run_id: str = "99727a2e225644c2a3c778adc6b1bfa4") -> dict:
    """Recalcula WRMSSE_REF_MEDIA y WRMSSE_REF_DESV desde las predicciones fuera de muestra del PSet 3."""
    import mlflow
    oof = pd.read_parquet(mlflow.artifacts.download_artifacts(run_id=run_id, artifact_path="oof.parquet"))
    oof = oof[oof["origen"] + config.HORIZONTE - 1 <= config.CORTE_PRODUCCION]
    w = oof.groupby("origen").apply(lambda d: validacion.wrmsse(d["y"], d["pred"], d["_escala"], d["_peso"],
                                                                d["item_id"] + "|" + d["store_id"]))
    return {"media": float(w.mean()), "desv": float(w.std()), "n_origenes": int(len(w))}


# ------------------------------------------------------------------------------------------------
# Lectura
# ------------------------------------------------------------------------------------------------
NUMERICAS = [f for f in FEATURES if f not in ("dept_id", "store_id")]


def _num(df: pd.DataFrame, columnas) -> pd.DataFrame:
    for c in columnas:
        if c in df and c not in ("dept_id", "store_id"):
            df[c] = pd.to_numeric(df[c], errors="coerce").astype(float)
    return df


def leer_base() -> pd.DataFrame:
    return _num(almacen.leer("SELECT * FROM ENTRENAMIENTO_BASE"), FEATURES + ["y", "escala", "peso", "origen"])


def leer_lote(k: int) -> pd.DataFrame:
    return _num(almacen.leer("SELECT * FROM LOTES WHERE lote = %s", (k,)), FEATURES + ["escala", "peso"])


def leer_predicciones(k: int) -> pd.DataFrame:
    df = almacen.leer("""SELECT * FROM PREDICCIONES WHERE lote = %s
                         QUALIFY ROW_NUMBER() OVER (PARTITION BY item_id, store_id ORDER BY seq DESC) = 1""", (k,))
    return _num(df, ["prediccion", "stock_seguridad", "punto_reorden", "unidades_a_pedir", "latencia_ms"])


# ------------------------------------------------------------------------------------------------
# Métricas
# ------------------------------------------------------------------------------------------------
def metricas_sistema(inicio: str, fin: str) -> dict:
    def ts(x):
        return pd.Timestamp(x).tz_convert("UTC").tz_localize(None).to_pydatetime()
    s = almacen.leer("SELECT * FROM SOLICITUDES WHERE ts >= %s AND ts <= %s AND ruta = '/predecir'",
                     (ts(inicio), ts(fin)))
    if s.empty:
        return {}
    status = pd.to_numeric(s["status"])
    lat = pd.to_numeric(s["latencia_ms"])
    return {"latencia_p50_ms": float(lat.quantile(0.5)), "latencia_p95_ms": float(lat.quantile(0.95)),
            "tasa_4xx": float(((status >= 400) & (status < 500)).mean()), "tasa_5xx": float((status >= 500).mean()),
            "solicitudes": float(len(s))}


def metricas_predicciones(pred: pd.DataFrame) -> dict:
    p = pred["prediccion"]
    pide = pred["decision"].str.startswith("pedir")
    return {"pred_media": float(p.mean()), "pred_p50": float(p.quantile(0.5)), "pred_p90": float(p.quantile(0.9)),
            "tasa_pedir": float(pide.mean()), "tasa_no_pedir": float((~pide).mean()),
            "unidades_pedidas_media": float(pred["unidades_a_pedir"].fillna(0).mean()),
            "tasa_respaldo": float(pred["respaldo"].astype(str).str.lower().isin(["true", "1"]).mean()),
            "predicciones": float(len(pred))}


def desempeno(k: int) -> pd.DataFrame | None:
    """Desempeño del lote k (ya llegó su target): modelo en producción y regla de negocio, global y por categoría."""
    pred = leer_predicciones(k)
    if pred.empty:
        return None
    lote = leer_lote(k)
    y = _num(almacen.leer("SELECT item_id, store_id, y FROM TARGETS WHERE lote = %s", (k,)), ["y"])
    d = lote.merge(y, on=["item_id", "store_id"]).merge(
        pred[["item_id", "store_id", "prediccion", "punto_reorden", "version_modelo"]],
        on=["item_id", "store_id"])
    version = d["version_modelo"].astype(str).mode().iloc[0]
    q_regla = json.loads(open(_cuantiles_regla()).read())["regla"]
    filas = []
    for seg, s in [("TOTAL", d)] + [(c, d[d["cat_id"] == c]) for c in ("FOODS", "HOBBIES", "HOUSEHOLD")]:
        if s.empty:
            continue
        # Modelo: el punto de reorden registrado por la API es el que se habría usado de verdad.
        sigma = np.sqrt(s["escala"])
        rop = s["punto_reorden"]
        m = validacion.metricas_lote(s, s["prediccion"], {k2: 0.0 for k2 in s["dept_id"].unique()})
        m |= {"exceso_usd": float((np.maximum(rop - s["y"], 0) * s["precio"]).mean()),
              "faltante_usd": float((np.maximum(s["y"] - rop, 0) * s["precio"]).mean()),
              "servicio": float((s["y"] <= rop).mean())}
        regla = s["ventas_28d"] / 4
        r = validacion.metricas_lote(s, regla, q_regla)
        for quien, met in (("modelo", m), ("regla", r)):
            filas.append({"lote": k, "segmento": seg, "predictor": quien,
                          "version_modelo": version if quien == "modelo" else "regla_28d_div4", **met})
    return pd.DataFrame(filas)


def _cuantiles_regla() -> str:
    """Cuantiles de la regla calibrados antes del corte (artefacto de la corrida del modelo de producción)."""
    import mlflow
    from src.reentrenar import configurar
    cliente = configurar()
    corrida = mlflow.search_runs(experiment_names=[config.EXPERIMENTO], filter_string="tags.fase = 'produccion'",
                                 order_by=["start_time ASC"], max_results=1)
    del cliente
    return mlflow.artifacts.download_artifacts(run_id=corrida["run_id"].iloc[0], artifact_path="cuantiles.json")


# ------------------------------------------------------------------------------------------------
# Alertas y disparador
# ------------------------------------------------------------------------------------------------
def _alerta(k, id_, valor, mensaje, segmento=None, feature=None) -> dict:
    a = POR_ID[id_]
    return {"lote": k, "alerta_id": id_, "metrica": a["metrica"], "segmento": segmento, "feature": feature,
            "valor": float(valor), "umbral": a["umbral"], "ventana": a["ventana"], "severidad": a["severidad"],
            "destinatario": a["destinatario"], "accion": a["accion"], "mensaje": mensaje}


def evaluar_alertas(k: int, sistema: dict, der: pd.DataFrame, cal: pd.DataFrame, des: pd.DataFrame | None,
                    historial: pd.DataFrame) -> list[dict]:
    al = []
    habilitadas = der[der["alerta_habilitada"].astype(bool)] if not der.empty else der
    for f in habilitadas.itertuples():
        if f.psi > 0.25:
            al.append(_alerta(k, "psi_alto", f.psi, f"PSI {f.psi:.3f} en {f.feature} ({f.segmento}); "
                                                   f"{f.prueba} p = {f.p_valor:.2g}", f.segmento, f.feature))
        elif f.psi > 0.10:
            al.append(_alerta(k, "psi_moderado", f.psi, f"PSI {f.psi:.3f} en {f.feature} ({f.segmento})",
                              f.segmento, f.feature))
    for f in cal.itertuples():
        if f.feature in deriva.FEATURES_ALERTA + deriva.CATEGORICAS:
            if f.faltantes_pct - f.faltantes_ref_pct > 5:
                al.append(_alerta(k, "faltantes", f.faltantes_pct, f"{f.faltantes_pct:.1f} % de faltantes en {f.feature} "
                                                                   f"(referencia {f.faltantes_ref_pct:.1f} %)", feature=f.feature))
            if f.no_vistas > 0:
                al.append(_alerta(k, "categoria_no_vista", f.no_vistas, f"{f.no_vistas} filas con {f.feature} no visto",
                                  feature=f.feature))
            if f.fuera_rango_pct > 1:
                al.append(_alerta(k, "fuera_rango", f.fuera_rango_pct, f"{f.fuera_rango_pct:.1f} % de filas con "
                                                                      f"{f.feature} fuera del rango de entrenamiento",
                                  feature=f.feature))
    if sistema:
        if sistema["latencia_p95_ms"] > 250:
            al.append(_alerta(k, "latencia_p95", sistema["latencia_p95_ms"], f"p95 {sistema['latencia_p95_ms']:.0f} ms"))
        if sistema["tasa_5xx"] > 0.01:
            al.append(_alerta(k, "errores_5xx", sistema["tasa_5xx"], f"{sistema['tasa_5xx']:.1%} de 5xx"))
        if sistema["tasa_4xx"] > 0.05:
            al.append(_alerta(k, "errores_4xx", sistema["tasa_4xx"], f"{sistema['tasa_4xx']:.1%} de 4xx"))
    if des is not None:
        m = des[(des["segmento"] == "TOTAL") & (des["predictor"] == "modelo")].iloc[0]
        r = des[(des["segmento"] == "TOTAL") & (des["predictor"] == "regla")].iloc[0]
        kl = int(m["lote"])
        if m["wrmsse"] > UMBRAL_WRMSSE:
            al.append(_alerta(k, "wrmsse_lote", m["wrmsse"], f"wrmsse {m['wrmsse']:.3f} en el lote {kl} "
                                                             f"(umbral {UMBRAL_WRMSSE})"))
        if m["servicio"] < 0.90:
            al.append(_alerta(k, "servicio_bajo", m["servicio"], f"servicio {m['servicio']:.3f} en el lote {kl}"))
        if abs(m["sesgo"]) > 0.10:
            al.append(_alerta(k, "sesgo", m["sesgo"], f"sesgo {m['sesgo']:+.1%} en el lote {kl}"))
        previo = historial[(historial["lote"] == kl - 1)]
        if m["exceso_igual_servicio_usd"] > r["exceso_igual_servicio_usd"] and not previo.empty and \
                previo["modelo_peor_que_regla"].iloc[0]:
            al.append(_alerta(k, "peor_que_regla", m["exceso_igual_servicio_usd"] - r["exceso_igual_servicio_usd"],
                              f"el modelo inmoviliza más que la regla a igual servicio en los lotes {kl - 1} y {kl}"))
    return al


def decidir_reentrenamiento(k: int, historial: pd.DataFrame) -> tuple[bool, str]:
    """historial: desempeño TOTAL del modelo por lote etiquetado (lote, wrmsse). k: lote que se está procesando."""
    try:
        previos = almacen.leer("SELECT MAX(lote_actual) AS u FROM REENTRENAMIENTOS")
        ultimo = int(previos["u"].iloc[0]) if pd.notna(previos["u"].iloc[0]) else 0
    except Exception:
        ultimo = 0
    # Solo los lotes posteriores a la última decisión de reentrenamiento: el lote en que se decidió ya lo había
    # predicho el champion anterior. Si se aprobó, cuentan solo los lotes del modelo nuevo; si se rechazó, hacen
    # falta dos lotes nuevos para volver a disparar, en lugar de repetir la misma evidencia.
    recientes = historial[historial["lote"] > ultimo].sort_values("lote").tail(N_LOTES_DESEMPENO)
    if len(recientes) == N_LOTES_DESEMPENO and (recientes["wrmsse"] > UMBRAL_WRMSSE).all() \
            and recientes["lote"].diff().dropna().eq(1).all():
        lotes = ", ".join(str(int(x)) for x in recientes["lote"])
        valores = ", ".join(f"{x:.3f}" for x in recientes["wrmsse"])
        return True, f"desempeño: wrmsse {valores} > {UMBRAL_WRMSSE} en los lotes {lotes}"
    if k - max(ultimo, 1) >= LOTES_CALENDARIO:
        return True, f"calendario: {k - max(ultimo, 1)} lotes desde el último entrenamiento"
    return False, "sin disparador"


def _largo(k: int, tipo: str, metricas: dict, segmento: str = "TOTAL", feature: str | None = None,
           lote_metrica: int | None = None) -> list[dict]:
    return [{"lote": k, "lote_metrica": lote_metrica or k, "tipo": tipo, "segmento": segmento, "feature": feature,
             "metrica": n, "valor": float(v)} for n, v in metricas.items() if v is not None and not pd.isna(v)]


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--lote", type=int, required=True)
    p.add_argument("--inicio")
    p.add_argument("--fin")
    p.add_argument("--solo-desempeno", action="store_true")
    a = p.parse_args(argv)
    k = a.lote
    ts = datetime.now(timezone.utc).replace(tzinfo=None)
    filas, sistema = [], {}
    der = cal = pd.DataFrame()

    if not a.solo_desempeno:
        sistema = metricas_sistema(a.inicio, a.fin) if a.inicio and a.fin else {}
        filas += _largo(k, "sistema", sistema)
        pred = leer_predicciones(k)
        filas += _largo(k, "modelo", metricas_predicciones(pred))
        ref = deriva.referencia(leer_base())
        lote = leer_lote(k)
        der = deriva.deriva_lote(ref, lote)
        cal = deriva.calidad_lote(ref, lote)
        for f in der.itertuples():
            filas += _largo(k, "deriva", {"psi": f.psi, f"{f.prueba}_p_valor": f.p_valor}, f.segmento, f.feature)
        for f in cal.itertuples():
            filas += _largo(k, "datos", {"faltantes_pct": f.faltantes_pct, "fuera_rango_pct": f.fuera_rango_pct,
                                         "categorias_no_vistas": f.no_vistas}, "TOTAL", f.feature)

    # Desempeño del lote que acaba de recibir su target.
    k_target = k - config.RETRASO_TARGET_LOTES
    des = desempeno(k_target) if k_target >= 1 else None
    if des is not None:
        almacen.borrar_donde("DESEMPENO", "lote = %s", (k_target,))
        almacen.escribir(des.assign(ts=ts), "DESEMPENO")
        for f in des.itertuples():
            met = {c: getattr(f, c) for c in ("wrmsse", "wape", "sesgo", "mae", "exceso_usd", "faltante_usd",
                                              "servicio", "exceso_igual_servicio_usd")}
            filas += _largo(k, "desempeno_" + f.predictor, met, f.segmento, None, lote_metrica=k_target)

    try:
        h = almacen.leer("SELECT lote, segmento, predictor, wrmsse, exceso_igual_servicio_usd FROM DESEMPENO")
    except Exception:
        h = pd.DataFrame(columns=["lote", "segmento", "predictor", "wrmsse", "exceso_igual_servicio_usd"])
    h = _num(h, ["lote", "wrmsse", "exceso_igual_servicio_usd"])
    tot = h[h["segmento"] == "TOTAL"]
    hm = tot[tot["predictor"] == "modelo"][["lote", "wrmsse", "exceso_igual_servicio_usd"]]
    hr = tot[tot["predictor"] == "regla"][["lote", "exceso_igual_servicio_usd"]].rename(
        columns={"exceso_igual_servicio_usd": "regla"})
    historial = hm.merge(hr, on="lote", how="left")
    historial["modelo_peor_que_regla"] = historial["exceso_igual_servicio_usd"] > historial["regla"]

    alertas = evaluar_alertas(k, sistema, der, cal, des, historial) if not a.solo_desempeno else \
        evaluar_alertas(k, {}, pd.DataFrame(columns=["alerta_habilitada", "segmento", "feature"]),
                        pd.DataFrame(columns=["feature"]), des, historial)
    reentrenar, motivo = (False, "último lote: no hay lote siguiente que servir") if a.solo_desempeno else \
        decidir_reentrenamiento(k, historial)
    if reentrenar and motivo.startswith("desempeño"):
        alertas.append(_alerta(k, "wrmsse_sostenido", historial.sort_values("lote")["wrmsse"].iloc[-1], motivo))

    almacen.borrar_donde("MONITOREO", "lote = %s", (k,))
    almacen.borrar_donde("ALERTAS", "lote = %s", (k,))
    if filas:
        almacen.escribir(pd.DataFrame(filas).assign(ts=ts), "MONITOREO")
    if alertas:
        almacen.escribir(pd.DataFrame(alertas).assign(ts=ts), "ALERTAS")

    for al in alertas:
        print(f"[ALERTA {al['severidad'].upper()}] lote {k}: {al['mensaje']} → {al['destinatario']}: {al['accion']}")
    print(f"lote {k}: {len(filas)} métricas, {len(alertas)} alertas; reentrenar = {reentrenar} ({motivo})")
    salida_kestra(lote=k, alertas=len(alertas), alertas_altas=sum(al["severidad"] == "Alta" for al in alertas),
                  reentrenar=reentrenar, motivo=motivo)


if __name__ == "__main__":
    main()
