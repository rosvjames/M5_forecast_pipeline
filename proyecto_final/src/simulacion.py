"""Simulación de producción (PSet 4): construye los 12 lotes semanales y los publica en Snowflake.

Lote k = origen semanal config.ORIGENES_LOTES[k − 1]: 3.000 filas (una por serie), con las mismas 26 features
del PSet 3. Los lotes vienen del mismo snapshot de la OBT que usó el PSet 3 (huella sha256 en el meta).

Tablas que se publican (esquema config.ESQUEMA_PRODUCCION):
- ENTRENAMIENTO_BASE: filas de entrenamiento del modelo de producción (objetivo que termina ≤ CORTE_PRODUCCION).
- LOTES: features de cada lote, sin el target. Es lo que lee el flujo produccion_lotes.
- TARGETS: el target de cada lote. El flujo solo lo usa cuando ya "llegó" (un lote después).

Deriva inducida: desde el día ORIGENES_LOTES[LOTE_DERIVA − 1] (origen del lote 6), las unidades diarias de
FOODS se multiplican por SALTO_DERIVA · (1 + CRECIMIENTO_SEMANAL_DERIVA)^(semana − 1): semana 1 ×1,40, semana 2
×1,47, semana 3 ×1,54… Las unidades extra se sortean con Poisson para que sigan siendo enteras; el precio no
cambia y el ingreso se recalcula. Como las features se reconstruyen desde la tabla diaria alterada, la deriva
llega a las entradas y al target de forma coherente: el lote 6 la ve solo en su target (sus entradas son de días
anteriores al origen) y del lote 7 en adelante también en sus entradas. Persiste hasta el lote 12 (cambio de
régimen, no un pico aislado). Los lotes 1–5 no se alteran.

Uso: python -m src.simulacion
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from src import almacen, config, datos, features

COLUMNAS_LLAVE = ["lote", "origen", "item_id", "store_id"]
COLUMNAS_CONTROL = ["escala", "peso", "cat_id"]
# store_id es llave y feature a la vez: se lista una sola vez.
FEATURES_SIN_LLAVE = [f for f in features.FEATURES if f not in COLUMNAS_LLAVE]


def dia_inicio_deriva() -> int:
    return config.ORIGENES_LOTES[config.LOTE_DERIVA - 1]


def inducir_deriva(diario: pd.DataFrame, semilla: int = config.SEMILLA) -> pd.DataFrame:
    """Copia de la tabla diaria con el salto y el crecimiento sostenido de la categoría config.CATEGORIA_DERIVA."""
    rng = np.random.default_rng(semilla)
    alt = diario.copy()
    ini = dia_inicio_deriva()
    m = ((alt["cat_id"] == config.CATEGORIA_DERIVA) & (alt["d_num"] >= ini)).to_numpy()
    semanas = ((alt.loc[m, "d_num"].to_numpy() - ini) // 7 + 1).astype(float)
    factor = config.SALTO_DERIVA * (1 + config.CRECIMIENTO_SEMANAL_DERIVA) ** (semanas - 1)
    u = alt.loc[m, "units"].to_numpy(float)
    alt.loc[m, "units"] = (u + rng.poisson(u * (factor - 1))).astype(alt["units"].dtype)
    alt.loc[m, "revenue"] = alt.loc[m, "units"].to_numpy(float) * alt.loc[m, "sell_price"].to_numpy(float)
    return alt


def _con_control(tabla: pd.DataFrame) -> pd.DataFrame:
    t = tabla.rename(columns={"_escala": "escala", "_peso": "peso"}).copy()
    t["cat_id"] = t["dept_id"].str.rsplit("_", n=1).str[0]
    return t


def construir(diario: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Devuelve ENTRENAMIENTO_BASE, LOTES y TARGETS (sin publicar)."""
    base = _con_control(features.construir_tabla_semanal(diario))
    entrenamiento = base[(base["origen"] >= config.D_ENTRENA_INI)
                         & (base["origen"] + config.HORIZONTE - 1 <= config.CORTE_PRODUCCION)]
    entrenamiento = entrenamiento[["origen", "item_id", "store_id", *FEATURES_SIN_LLAVE, *COLUMNAS_CONTROL, "y"]]

    alterada = _con_control(features.construir_tabla_semanal(inducir_deriva(diario)))
    lotes = alterada[alterada["origen"].isin(config.ORIGENES_LOTES)].copy()
    lotes.insert(0, "lote", lotes["origen"].map({o: k + 1 for k, o in enumerate(config.ORIGENES_LOTES)}))
    lotes["deriva_inducida"] = lotes["lote"] >= config.LOTE_DERIVA
    targets = lotes[COLUMNAS_LLAVE + ["y"]].copy()
    lotes = lotes[COLUMNAS_LLAVE + FEATURES_SIN_LLAVE + COLUMNAS_CONTROL + ["deriva_inducida"]]
    return {"ENTRENAMIENTO_BASE": entrenamiento.reset_index(drop=True),
            "LOTES": lotes.sort_values(["lote", "item_id", "store_id"]).reset_index(drop=True),
            "TARGETS": targets.sort_values(["lote", "item_id", "store_id"]).reset_index(drop=True)}


def publicar(tablas: dict[str, pd.DataFrame], meta: dict) -> dict[str, int]:
    """Reemplaza las tres tablas en Snowflake y anota la huella del snapshot del que salieron."""
    filas = {}
    with almacen.conexion() as con:
        for nombre, df in tablas.items():
            d = df.copy()
            d["snapshot_sha256"] = meta["sha256"]
            filas[nombre] = almacen.escribir(d, nombre, modo="reemplazar", con=con)
    return filas


def main() -> None:
    diario, meta = datos.cargar_datos()
    tablas = construir(diario)
    for nombre, df in tablas.items():
        print(f"{nombre}: {df.shape[0]:,} filas × {df.shape[1]} columnas")
    print("Publicando en Snowflake, esquema", config.ESQUEMA_PRODUCCION, "...")
    print(publicar(tablas, meta))


if __name__ == "__main__":
    main()
