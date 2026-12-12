"""Validación temporal, métricas de pronóstico y métrica de negocio (inventario) del PSet 3."""
from __future__ import annotations

from time import perf_counter

import numpy as np
import pandas as pd
from sklearn.base import clone
from sklearn.model_selection import TimeSeriesSplit

from src import config
from src.features import FEATURES


# ---------------------------------------------------------------------------------------------
# Validación cruzada con ventana expansiva
# ---------------------------------------------------------------------------------------------
class CortesTemporales:
    """Cortes de validación compatibles con el argumento `cv` de scikit-learn.

    Parte los orígenes únicos de desarrollo (no las filas) con TimeSeriesSplit: el corte k valida
    4 orígenes consecutivos y entrena con todos los anteriores. Los orígenes de prueba se ignoran.
    `X` debe tener la columna `origen`; los índices devueltos son posicionales.
    """

    def split(self, X, y=None, groups=None):
        origen = X["origen"].to_numpy()
        unicos = np.unique(origen[origen < config.D_PRUEBA_INI])
        cortes = TimeSeriesSplit(n_splits=config.N_CORTES, test_size=config.ORIGENES_POR_CORTE)
        for ent, val in cortes.split(unicos):
            yield np.flatnonzero(np.isin(origen, unicos[ent])), np.flatnonzero(np.isin(origen, unicos[val]))

    def get_n_splits(self, X=None, y=None, groups=None):
        return config.N_CORTES


# ---------------------------------------------------------------------------------------------
# Métricas de pronóstico (funciones puras)
# ---------------------------------------------------------------------------------------------
def wrmsse(y, pred, escala, peso, serie) -> float:
    """Σ_i w_i · rmsse_i; rmsse_i = sqrt(media de (y − pred)² / escala) sobre las filas de la serie i.

    w_i es la parte del `peso` total que aporta la serie i (uniforme si el total es 0).
    """
    codigos, _ = pd.factorize(serie)
    n = codigos.max() + 1
    error2 = (np.asarray(y, float) - np.asarray(pred, float)) ** 2 / np.asarray(escala, float)
    rmsse = np.sqrt(np.bincount(codigos, weights=error2, minlength=n) / np.bincount(codigos, minlength=n))
    w = np.bincount(codigos, weights=np.asarray(peso, float), minlength=n)
    w = w / w.sum() if w.sum() > 0 else np.full(n, 1 / n)
    return float((w * rmsse).sum())


def wape(y, pred) -> float:
    y, pred = np.asarray(y, float), np.asarray(pred, float)
    return float(np.abs(y - pred).sum() / y.sum())


def sesgo(y, pred) -> float:
    """(Σ pred − Σ y) / Σ y: positivo si el modelo pronostica de más."""
    y, pred = np.asarray(y, float), np.asarray(pred, float)
    return float((pred.sum() - y.sum()) / y.sum())


def mae(y, pred) -> float:
    return float(np.abs(np.asarray(y, float) - np.asarray(pred, float)).mean())


def rmse(y, pred) -> float:
    return float(np.sqrt(((np.asarray(y, float) - np.asarray(pred, float)) ** 2).mean()))


# ---------------------------------------------------------------------------------------------
# Métrica de negocio: inventario
# ---------------------------------------------------------------------------------------------
def inventario(y, pred, escala, precio, segmento, nivel=config.NIVEL_SERVICIO, cuantiles=None) -> dict:
    """Punto de reorden con stock de seguridad por segmento, y su costo en dólares.

    z = (y − pred) / sqrt(escala). q_s es el cuantil `nivel` de z en cada segmento (si no se pasan
    `cuantiles`, se calibran con estos mismos datos); rop = pred + q_s · sqrt(escala).
    `exceso_usd` (dinero inmovilizado por encima de la demanda) es la métrica principal: a igual servicio,
    un modelo no gana por pronosticar de más. Los promedios son por fila.
    """
    y, pred, escala, precio = (np.asarray(a, float) for a in (y, pred, escala, precio))
    segmento = np.asarray(segmento)
    sigma = np.sqrt(escala)
    z = (y - pred) / sigma
    nombres, codigos = np.unique(segmento, return_inverse=True)
    if cuantiles is None:
        q_seg = np.array([np.quantile(z[codigos == i], nivel) for i in range(len(nombres))])
    else:
        q_seg = np.array([cuantiles[s] for s in nombres])  # un segmento ausente lanza KeyError
    q = q_seg[codigos]
    rop = pred + q * sigma
    return {
        "cuantiles": dict(zip(nombres.tolist(), q_seg.tolist())),
        "servicio": float((y <= rop).mean()),
        "exceso_usd": float((np.maximum(rop - y, 0) * precio).mean()),
        "faltante_usd": float((np.maximum(y - rop, 0) * precio).mean()),
        "ss_usd": float((q * sigma * precio).mean()),
        "rop_usd": float((rop * precio).mean()),
    }


# ---------------------------------------------------------------------------------------------
# Evaluación con los cortes temporales
# ---------------------------------------------------------------------------------------------
def metricas(sub: pd.DataFrame, pred) -> dict:
    """wrmsse, wape, sesgo y mae de `pred` sobre las filas de `sub` (necesita item_id, store_id, y, _escala y _peso)."""
    serie = sub["item_id"] + "|" + sub["store_id"]
    return {"wrmsse": wrmsse(sub["y"], pred, sub["_escala"], sub["_peso"], serie),
            "wape": wape(sub["y"], pred), "sesgo": sesgo(sub["y"], pred), "mae": mae(sub["y"], pred)}


def _corte(k, tabla, ent, val, pred_ent, pred_val, t_ajuste, t_pred, segmento="dept_id"):
    """Métricas de un corte (entrenamiento y validación) y sus predicciones fuera de muestra.

    `pred_ent=None` deja las métricas de entrenamiento en NaN. `segmento` es la columna de `tabla` por la que se
    calibra el cuantil de la métrica de negocio; `None` usa un solo segmento global.
    """
    validacion = tabla.iloc[val]
    seg = np.zeros(len(validacion), int) if segmento is None else validacion[segmento]
    negocio = inventario(validacion["y"], pred_val, validacion["_escala"], validacion["precio"], seg)
    fila = {"corte": k, "origen_val_ini": int(validacion["origen"].min()),
            "filas_entrenamiento": len(ent), "filas_validacion": len(val)}
    if pred_ent is None:
        fila |= {f"train_{n}": np.nan for n in ["wrmsse", "wape", "sesgo", "mae"]}
    else:
        fila |= {f"train_{n}": v for n, v in metricas(tabla.iloc[ent], pred_ent).items()}
    fila |= {f"cv_{n}": v for n, v in metricas(validacion, pred_val).items()}
    fila |= {f"cv_{n}": negocio[n] for n in ["servicio", "exceso_usd", "faltante_usd", "ss_usd", "rop_usd"]}
    fila |= {"segundos_ajuste": t_ajuste, "segundos_prediccion": t_pred}

    salida = validacion[["item_id", "store_id", "origen"]].copy()
    salida["corte"] = k
    salida["y"] = validacion["y"].to_numpy()
    salida["pred"] = pred_val
    salida[["_escala", "_peso", "precio", "dept_id"]] = validacion[["_escala", "_peso", "precio", "dept_id"]]
    return fila, salida


def evaluar_cv(modelo, tabla: pd.DataFrame, cortes=None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Ajusta una copia del modelo en cada corte. Devuelve (resumen por corte, predicciones fuera de muestra).

    Las columnas `train_*` y `cv_*` del resumen son las métricas en entrenamiento y en validación; la
    métrica de negocio se calibra con las propias filas de validación del corte (segmento `dept_id`).
    """
    cortes = CortesTemporales() if cortes is None else cortes
    filas, oof = [], []
    for k, (ent, val) in enumerate(cortes.split(tabla)):
        entrenamiento, validacion = tabla.iloc[ent], tabla.iloc[val]
        m = clone(modelo)
        t0 = perf_counter()
        m.fit(entrenamiento[FEATURES], entrenamiento["y"])
        t_ajuste = perf_counter() - t0
        pred_ent = m.predict(entrenamiento[FEATURES])
        t0 = perf_counter()
        pred_val = m.predict(validacion[FEATURES])
        t_pred = perf_counter() - t0
        fila, salida = _corte(k, tabla, ent, val, pred_ent, pred_val, t_ajuste, t_pred)
        filas.append(fila)
        oof.append(salida)
    return pd.DataFrame(filas), pd.concat(oof, ignore_index=True)


def evaluar_predicciones(tabla: pd.DataFrame, pred: pd.Series, cortes=None, solo_validacion: bool = False,
                         segmento: str | None = "dept_id") -> tuple[pd.DataFrame, pd.DataFrame]:
    """Mismo resultado que `evaluar_cv` para un predictor que no se ajusta (modelo fundacional, LLM).

    `pred` es una Serie con el mismo índice que `tabla`; solo se leen las filas de desarrollo que usan los cortes,
    y ninguna puede ser nula. Las métricas `train_*` se calculan con las filas de entrenamiento de cada corte
    (el predictor no aprende de ellas: es el mismo pronóstico hecho sobre esas filas); `segundos_ajuste` es 0.

    Con `solo_validacion=True` solo se lee la validación: las métricas `train_*` quedan en NaN y se evalúan
    únicamente las filas de validación que tienen pronóstico (un subconjunto de filas; las demás pueden ser
    nulas). Un corte sin ninguna fila pronosticada lanza ValueError. `segmento` es la columna que define los
    segmentos de la métrica de negocio (por defecto `dept_id`); `None` usa un solo segmento global.
    """
    if not pred.index.equals(tabla.index):
        raise ValueError("`pred` debe tener el mismo índice que `tabla`.")
    valores = pred.to_numpy(float)
    cortes = CortesTemporales() if cortes is None else cortes
    filas, oof = [], []
    for k, (ent, val) in enumerate(cortes.split(tabla)):
        if solo_validacion:
            val = val[~np.isnan(valores[val])]
            if len(val) == 0:
                raise ValueError(f"`pred` no tiene ninguna fila de validación en el corte {k}.")
            pred_ent = None
        else:
            if np.isnan(valores[ent]).any() or np.isnan(valores[val]).any():
                raise ValueError(f"`pred` tiene nulos en las filas del corte {k}.")
            pred_ent = valores[ent]
        fila, salida = _corte(k, tabla, ent, val, pred_ent, valores[val], 0.0, 0.0, segmento)
        filas.append(fila)
        oof.append(salida)
    return pd.DataFrame(filas), pd.concat(oof, ignore_index=True)


def resumir(resumen_por_corte: pd.DataFrame) -> dict:
    """Medias y desviaciones (muestral, ddof=1) entre cortes, y brecha = validación − entrenamiento."""
    r = resumen_por_corte
    out = {}
    for n in ["wrmsse", "wape", "sesgo", "mae"]:
        out[f"train_{n}"] = float(r[f"train_{n}"].mean())
    for c in [c for c in r.columns if c.startswith("cv_")]:
        out[f"{c}_media"] = float(r[c].mean())
        out[f"{c}_std"] = float(r[c].std(ddof=1))
    for n in ["wrmsse", "wape", "sesgo", "mae"]:
        out[f"brecha_{n}"] = out[f"cv_{n}_media"] - out[f"train_{n}"]
    out["segundos_ajuste_media"] = float(r["segundos_ajuste"].mean())
    return out


# ---------------------------------------------------------------------------------------------
# Métricas por lote (PSet 4): una fila por serie, columnas y, escala, peso, precio, dept_id
# ---------------------------------------------------------------------------------------------
def metricas_lote(lote: pd.DataFrame, pred, cuantiles: dict) -> dict:
    """Métrica técnica y de negocio de un lote con target.

    - wrmsse, wape, sesgo, mae: como en el PSet 3 (escala y peso calculados antes del origen).
    - exceso_usd, faltante_usd, servicio: con el punto de reorden del servicio en producción, es decir, con los
      cuantiles fijos del modelo (calibrados antes del corte), como se habría pedido de verdad.
    - exceso_igual_servicio_usd: exceso si el cuantil se recalibra en el propio lote para llegar justo al 95 %.
      No es operable (usa el target), pero compara modelos a igual servicio: es la que usa la regla de promoción.
    """
    pred = np.asarray(pred, float)
    serie = lote["item_id"] + "|" + lote["store_id"]
    fijo = inventario(lote["y"], pred, lote["escala"], lote["precio"], lote["dept_id"], cuantiles=cuantiles)
    igual = inventario(lote["y"], pred, lote["escala"], lote["precio"], lote["dept_id"])
    return {"wrmsse": wrmsse(lote["y"], pred, lote["escala"], lote["peso"], serie),
            "wape": wape(lote["y"], pred), "sesgo": sesgo(lote["y"], pred), "mae": mae(lote["y"], pred),
            "exceso_usd": fijo["exceso_usd"], "faltante_usd": fijo["faltante_usd"], "servicio": fijo["servicio"],
            "exceso_igual_servicio_usd": igual["exceso_usd"]}
