"""Deriva de datos y calidad de las entradas de un lote frente a la distribución de entrenamiento.

Decisiones (justificadas en el documento técnico, sección 7):
- Referencia: las últimas 52 semanas de ENTRENAMIENTO_BASE (un ciclo anual completo y el nivel de ventas más
  reciente). Con las 104 semanas, el crecimiento histórico de las ventas sube el PSI de `ventas_ly` a 0,15–0,23
  en lotes sin alterar; con 52 semanas baja a 0,07–0,10.
- El PSI se calcula por categoría (FOODS, HOBBIES, HOUSEHOLD) además de en el total: una deriva que afecta a una
  categoría se diluye en el total (la deriva inducida en FOODS nunca pasa de 0,15 en el total).
- Features con alerta: las de historia, intermitencia, tendencia y precio. Se miden pero no alertan:
  `ventas_ly` (la misma semana del año anterior es estacional por construcción: en HOBBIES da PSI de 0,25–0,29 en
  lotes sin alterar) y el calendario (un lote es una sola semana: todas sus filas comparten mes, eventos y SNAP,
  así que su "deriva" es el calendario mismo, no un problema de datos).
- PSI con 10 intervalos por deciles de la referencia, más un intervalo para nulos; proporciones con piso 1e-4
  para que un intervalo vacío no dé infinito.
- Kolmogorov-Smirnov (numéricas) y chi-cuadrado (categóricas) como respaldo: con 1.000 filas por categoría
  detectan diferencias mínimas (p < 0,001 casi siempre), por eso deciden el PSI y la prueba solo acompaña.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

from src import config

FEATURES_ALERTA = ["ventas_7d", "ventas_14d", "ventas_28d", "ventas_56d", "ventas_91d", "desv_8s", "max_8s",
                   "semanas_cero_8s", "dias_cero_28d", "dias_desde_venta", "tendencia", "precio", "precio_rel_91d"]
FEATURES_SOLO_MEDIDAS = ["ventas_ly"]
CALENDARIO = ["n_dias_evento", "evento_cultural", "evento_nacional", "evento_religioso", "evento_deportivo",
              "n_dias_snap", "snap_foods", "navidad_en_semana", "mes", "semana_del_anio"]
CATEGORICAS = ["dept_id", "store_id"]
SEGMENTOS = ["TOTAL", "FOODS", "HOBBIES", "HOUSEHOLD"]
SEMANAS_REFERENCIA = 52
N_INTERVALOS = 10
PISO = 1e-4


def referencia(base: pd.DataFrame) -> pd.DataFrame:
    """Últimas SEMANAS_REFERENCIA semanas de orígenes del entrenamiento del modelo de producción."""
    ultimo = config.CORTE_PRODUCCION - config.HORIZONTE + 1
    return base[base["origen"] > ultimo - 7 * SEMANAS_REFERENCIA]


def psi(ref, actual, n_intervalos: int = N_INTERVALOS) -> float:
    ref = pd.Series(ref, dtype=float)
    actual = pd.Series(actual, dtype=float)
    cortes = np.unique(np.nanquantile(ref.dropna(), np.linspace(0, 1, n_intervalos + 1)))
    cortes[0], cortes[-1] = -np.inf, np.inf

    def proporciones(x):
        c = pd.cut(x.dropna(), cortes, include_lowest=True).value_counts(sort=False).to_numpy(float)
        c = np.append(c, x.isna().sum())
        # Una muestra vacía (sin filas en el segmento) da 0/0 = NaN y el PSI queda NaN, como antes; solo se calla
        # el RuntimeWarning, que Kestra mostraba como ERROR.
        with np.errstate(invalid="ignore", divide="ignore"):
            return np.clip(c / c.sum(), PISO, None)

    p, q = proporciones(ref), proporciones(actual)
    return float(np.sum((q - p) * np.log(q / p)))


def psi_categorica(ref, actual) -> float:
    categorias = sorted(set(pd.Series(ref).dropna()) | set(pd.Series(actual).dropna()))
    p = pd.Series(ref).value_counts(normalize=True).reindex(categorias, fill_value=0).clip(lower=PISO).to_numpy()
    q = pd.Series(actual).value_counts(normalize=True).reindex(categorias, fill_value=0).clip(lower=PISO).to_numpy()
    return float(np.sum((q - p) * np.log(q / p)))


def ks_p(ref, actual) -> float:
    a, b = pd.Series(ref, dtype=float).dropna(), pd.Series(actual, dtype=float).dropna()
    if len(a) == 0 or len(b) == 0:
        return float("nan")
    return float(stats.ks_2samp(a, b).pvalue)


def chi2_p(ref, actual) -> float:
    categorias = sorted(set(pd.Series(ref).dropna()) | set(pd.Series(actual).dropna()))
    tabla = np.array([pd.Series(ref).value_counts().reindex(categorias, fill_value=0).to_numpy(),
                      pd.Series(actual).value_counts().reindex(categorias, fill_value=0).to_numpy()])
    tabla = tabla[:, tabla.sum(axis=0) > 0]
    if tabla.shape[1] < 2:
        return 1.0
    return float(stats.chi2_contingency(tabla).pvalue)


def _segmento(df: pd.DataFrame, seg: str) -> pd.DataFrame:
    return df if seg == "TOTAL" else df[df["cat_id"] == seg]


def deriva_lote(ref: pd.DataFrame, lote: pd.DataFrame) -> pd.DataFrame:
    """Una fila por (segmento, feature): psi, p-valor de la prueba y si la feature puede alertar."""
    filas = []
    for seg in SEGMENTOS:
        r, a = _segmento(ref, seg), _segmento(lote, seg)
        for f in FEATURES_ALERTA + FEATURES_SOLO_MEDIDAS + CALENDARIO:
            filas.append({"segmento": seg, "feature": f, "psi": psi(r[f], a[f]), "prueba": "ks",
                          "p_valor": ks_p(r[f], a[f]), "alerta_habilitada": f in FEATURES_ALERTA})
        for f in CATEGORICAS:
            filas.append({"segmento": seg, "feature": f, "psi": psi_categorica(r[f], a[f]), "prueba": "chi2",
                          "p_valor": chi2_p(r[f], a[f]), "alerta_habilitada": seg == "TOTAL"})
    return pd.DataFrame(filas)


def calidad_lote(ref: pd.DataFrame, lote: pd.DataFrame) -> pd.DataFrame:
    """Faltantes por feature (y su exceso sobre la referencia), fuera del rango visto y categorías no vistas."""
    filas = []
    for f in FEATURES_ALERTA + FEATURES_SOLO_MEDIDAS + CALENDARIO:
        a, r = pd.to_numeric(lote[f], errors="coerce"), pd.to_numeric(ref[f], errors="coerce")
        lo, hi = r.min(), r.max()
        filas.append({"feature": f, "faltantes_pct": float(a.isna().mean() * 100),
                      "faltantes_ref_pct": float(r.isna().mean() * 100),
                      "fuera_rango_pct": float(((a < lo) | (a > hi)).mean() * 100), "no_vistas": 0})
    for f in CATEGORICAS:
        vistas = set(ref[f].dropna())
        filas.append({"feature": f, "faltantes_pct": float(lote[f].isna().mean() * 100), "faltantes_ref_pct": 0.0,
                      "fuera_rango_pct": 0.0, "no_vistas": int((~lote[f].isin(vistas) & lote[f].notna()).sum())})
    return pd.DataFrame(filas)
