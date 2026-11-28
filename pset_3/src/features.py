"""Tabla de modelado semanal (PSet 3): una fila por serie (producto × tienda) y origen.

El objetivo `y` es la demanda acumulada de los 7 días [o, o+6]. Regla contra la fuga de datos:
toda feature usa solo días < o, salvo el calendario de la semana objetivo (se conoce de antemano).
Como los orígenes están a 7 días entre sí, toda ventana de historia coincide con semanas completas
de la rejilla, y basta trabajar con matrices serie × semana (y serie × día para los índices por día).
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

from src import config

TIPOS_EVENTO = {"evento_cultural": "Cultural", "evento_nacional": "National",
                "evento_religioso": "Religious", "evento_deportivo": "Sporting"}

# Cola larga (unidades y precio): reciben log1p antes de escalar.
FEATURES_NUMERICAS_SESGADAS = ["ventas_7d", "ventas_14d", "ventas_28d", "ventas_56d", "ventas_91d", "ventas_ly",
                               "desv_8s", "max_8s", "precio"]
FEATURES_NUMERICAS_OTRAS = ["semanas_cero_8s", "dias_cero_28d", "dias_desde_venta", "tendencia", "precio_rel_91d",
                            "n_dias_evento", *TIPOS_EVENTO, "n_dias_snap", "navidad_en_semana",
                            "mes", "semana_del_anio"]
FEATURES_CATEGORICAS = ["dept_id", "store_id"]
FEATURES = FEATURES_NUMERICAS_SESGADAS + FEATURES_NUMERICAS_OTRAS + FEATURES_CATEGORICAS

# Primer origen de la rejilla (d_3): la rejilla está anclada en la semana de la prueba.
PRIMER_ORIGEN = (config.D_PRUEBA_INI - 1) % 7 + 1


def origenes_rejilla() -> np.ndarray:
    """Orígenes de la tabla: de D_ENTRENA_INI al último con la semana objetivo completa, de 7 en 7."""
    return np.arange(config.D_ENTRENA_INI, config.D_FIN - config.HORIZONTE + 2, 7)


def _ventana_previa(m: np.ndarray, k: int) -> np.ndarray:
    """Ventanas de las k semanas anteriores a cada semana (S × semanas × k). NaN si la ventana sale del rango."""
    relleno = np.full((m.shape[0], k), np.nan)
    return sliding_window_view(np.concatenate([relleno, m], axis=1), k, axis=1)[:, : m.shape[1]]


def construir_tabla_semanal(diario: pd.DataFrame) -> pd.DataFrame:
    """Construye la tabla de modelado a partir de la tabla diaria (esquema de la OBT, rectangular)."""
    D, h = config.D_FIN, config.HORIZONTE
    llaves = diario.groupby(["item_id", "store_id"], sort=True).ngroup().to_numpy()
    S = int(llaves.max()) + 1
    col = diario["d_num"].to_numpy() - 1  # columna de cada día en las matrices serie × día

    def matriz(columna, dtype=float, vacio=0):
        m = np.full((S, D), vacio, dtype=dtype)
        m[llaves, col] = columna
        return m

    def booleano(serie):
        return serie.fillna(False).to_numpy(bool)

    unidades = matriz(diario["units"].to_numpy(float))
    precios = matriz(diario["sell_price"].to_numpy(float), vacio=np.nan)
    ingreso = np.nan_to_num(matriz(diario["revenue"].to_numpy(float), vacio=np.nan))  # sin precio no hay ingreso
    pre = matriz(diario["is_pre_launch"].to_numpy(bool), bool)

    # Lanzamiento: primer día con is_pre_launch == False (una serie que nunca lanza queda sin filas).
    lanza = np.where((~pre).any(axis=1), (~pre).argmax(axis=1) + 1, D + 1)

    # ---- Semanas de la rejilla: la semana m cubre los días PRIMER_ORIGEN + 7m .. +6 ----
    nsem = (D - PRIMER_ORIGEN + 1) // 7
    ini = PRIMER_ORIGEN + 7 * np.arange(nsem)  # d_num del primer día de cada semana
    dias_sem = slice(PRIMER_ORIGEN - 1, PRIMER_ORIGEN - 1 + 7 * nsem)

    def por_semana(m, op=np.sum):
        return op(m[:, dias_sem].reshape(S, nsem, 7), axis=2)

    valida = ini[None, :] >= lanza[:, None]  # semana empieza en o después del lanzamiento
    total = por_semana(unidades)
    total_v = np.where(valida, total, np.nan)  # semanas previas al lanzamiento: NaN, nunca un cero falso
    ceros_v = np.where(valida, (total == 0).astype(float), np.nan)
    dias_cero_v = np.where(valida, por_semana(unidades == 0), np.nan)

    # ---- Features de historia, por semana m (se leen las semanas < m) ----
    f = {}
    for nombre, k in [("ventas_7d", 1), ("ventas_14d", 2), ("ventas_28d", 4), ("ventas_56d", 8), ("ventas_91d", 13)]:
        f[nombre] = _ventana_previa(total_v, k).sum(axis=2)
    f["ventas_ly"] = np.concatenate([np.full((S, 52), np.nan), total_v[:, :-52]], axis=1)  # semana de o − 364
    ult8 = _ventana_previa(total_v, 8)
    f["desv_8s"] = ult8.std(axis=2)
    f["max_8s"] = ult8.max(axis=2)
    f["semanas_cero_8s"] = _ventana_previa(ceros_v, 8).sum(axis=2)
    f["dias_cero_28d"] = _ventana_previa(dias_cero_v, 4).sum(axis=2) / 28
    f["tendencia"] = (f["ventas_7d"] + 1) / (f["ventas_28d"] / 4 + 1)

    # Escala: error cuadrático medio del pronóstico "igual a la semana pasada" en las semanas válidas < o.
    pares = valida[:, :-1]  # la diferencia (m' − 1, m') es válida si m' − 1 lo es
    dif2 = np.where(pares, (total[:, 1:] - total[:, :-1]) ** 2, 0.0)
    acum_dif2 = np.cumsum(dif2, axis=1)  # columna j: pares (i, i + 1) con i ≤ j
    acum_n = np.cumsum(pares, axis=1)
    semanas_validas = np.cumsum(valida, axis=1) - valida  # semanas válidas estrictamente antes de m

    # ---- Selección de orígenes y lectura de las matrices ----
    origen = origenes_rejilla()
    m = (origen - PRIMER_ORIGEN) // 7
    d0 = origen - 2  # columna del día o − 1 (último día de historia)

    historia = {k: v[:, m] for k, v in f.items()}
    # Pares hasta (m − 2, m − 1): el par (m − 1, m) usaría el total de la semana objetivo.
    with np.errstate(invalid="ignore", divide="ignore"):
        escala = np.maximum(acum_dif2[:, m - 2] / acum_n[:, m - 2], 1.0)

    # Días desde la última venta (tope 91). Sin ventas desde el lanzamiento se cuenta desde el día previo a él.
    dias = np.arange(1, D + 1)
    valido_dia = dias[None, :] >= lanza[:, None]
    ultima = np.maximum.accumulate(np.where((unidades > 0) & valido_dia, dias[None, :], 0), axis=1)
    ultima = np.maximum(ultima[:, d0], (lanza - 1)[:, None])
    historia["dias_desde_venta"] = np.minimum(origen[None, :] - ultima, 91)

    # Precio del día o − 1 y su razón con el promedio de los 91 días previos (ignora huecos de precio).
    suma_p = np.concatenate([np.zeros((S, 1)), np.cumsum(np.nan_to_num(precios), axis=1)], axis=1)
    n_p = np.concatenate([np.zeros((S, 1)), np.cumsum(~np.isnan(precios), axis=1)], axis=1)
    lo = np.maximum(origen - 92, 0)
    with np.errstate(invalid="ignore", divide="ignore"):
        media_91 = (suma_p[:, origen - 1] - suma_p[:, lo]) / (n_p[:, origen - 1] - n_p[:, lo])
    media_91 = np.where(origen[None, :] - 91 >= lanza[:, None], media_91, np.nan)
    historia["precio"] = precios[:, d0]
    historia["precio_rel_91d"] = historia["precio"] / media_91

    suma_i = np.concatenate([np.zeros((S, 1)), np.cumsum(ingreso, axis=1)], axis=1)
    peso = suma_i[:, origen - 1] - suma_i[:, origen - 29]

    # ---- Calendario de la semana objetivo [o, o+6] (se conoce de antemano) ----
    calendario = {"n_dias_evento": por_semana(matriz(diario["is_event_day"].to_numpy(bool), bool))[:, m],
                  "n_dias_snap": por_semana(matriz(diario["is_snap"].to_numpy(bool), bool))[:, m],
                  "navidad_en_semana": por_semana(matriz(diario["is_christmas_closed"].to_numpy(bool), bool),
                                                  np.any)[:, m]}
    for nombre, tipo in TIPOS_EVENTO.items():
        es_tipo = booleano((diario["event_type_1"] == tipo) | (diario["event_type_2"] == tipo))
        calendario[nombre] = por_semana(matriz(es_tipo, bool), np.any)[:, m]
    calendario["mes"] = matriz(diario["month"].to_numpy(), np.int16)[:, origen - 1]
    calendario["semana_del_anio"] = matriz(diario["wm_week_of_year"].to_numpy(), np.int16)[:, origen - 1]

    # ---- Objetivo y banderas de quiebre de la semana objetivo (solo análisis) ----
    y = total[:, m]
    quiebre = {nombre: por_semana(matriz(diario[col_q].to_numpy(bool), bool))[:, m]
               for nombre, col_q in [("_dias_quiebre_cons", "is_suspected_stockout_conservative"),
                                     ("_dias_quiebre_nb", "is_suspected_stockout_nb")]}

    # ---- Filas: pares (serie, origen) con historia suficiente ----
    n_hist = semanas_validas[:, m]
    s_idx, o_idx = np.nonzero(n_hist >= config.MIN_SEMANAS_HISTORIA)

    primera = np.unique(llaves, return_index=True)[1]  # una fila diaria por serie, para sus atributos fijos
    atributos = diario.iloc[primera].reset_index(drop=True)
    fechas = np.empty(D, dtype="datetime64[ns]")
    fechas[col] = diario["date"].to_numpy()

    tabla = {c: atributos[c].astype(str).to_numpy()[s_idx] for c in
             ["item_id", "store_id", "dept_id", "cat_id", "state_id"]}
    tabla["origen"] = origen[o_idx]
    tabla["fecha_origen"] = fechas[origen[o_idx] - 1]
    tabla["y"] = y[s_idx, o_idx].astype(float)
    tabla["_escala"] = escala[s_idx, o_idx]
    tabla["_peso"] = peso[s_idx, o_idx]
    tabla["_semanas_historia"] = n_hist[s_idx, o_idx].astype(float)
    for nombre, valores in quiebre.items():
        tabla[nombre] = valores[s_idx, o_idx].astype(float)
    for nombre, valores in {**historia, **calendario}.items():
        tabla[nombre] = valores[s_idx, o_idx].astype("float64")
    tabla["conjunto"] = np.where(tabla["origen"] >= config.D_PRUEBA_INI, "prueba", "desarrollo")

    tabla = pd.DataFrame(tabla)
    # dept_id y store_id son a la vez llaves y features categóricas: aparecen una sola vez.
    columnas = list(dict.fromkeys(
        ["item_id", "store_id", "dept_id", "cat_id", "state_id", "origen", "fecha_origen", "y",
         "_escala", "_peso", "_semanas_historia", "_dias_quiebre_cons", "_dias_quiebre_nb"]
        + FEATURES + ["conjunto"]))
    return tabla[columnas].sort_values("origen", kind="stable").reset_index(drop=True)
