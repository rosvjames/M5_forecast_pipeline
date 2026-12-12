"""Acceso a los datos del PSet 3: muestra de series clase A de M5.OBT.OBT_SALES.

Flujo: ingresos por serie (ventana ABC) → selección estratificada → descarga → tipos → snapshot local.
El snapshot (parquet + json) es lo que usan los notebooks; Snowflake solo se consulta al construirlo.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from src import config

# Las 40 columnas de la OBT, en el orden de spark/build_obt.py (sin store_state_id).
COLUMNAS = [
    "date_key", "date", "d", "d_num",
    "item_id", "dept_id", "cat_id",
    "store_id", "state_id",
    "units", "sell_price", "revenue",
    "wm_yr_wk", "wm_fiscal_year", "wm_week_of_year", "week_seq",
    "weekday", "wday", "is_weekend", "day_of_month", "month", "quarter", "year",
    "event_name_1", "event_type_1", "event_name_2", "event_type_2", "is_event_day", "n_events",
    "is_christmas_closed", "date_ly_364", "date_key_ly_364",
    "is_snap",
    "is_pre_launch", "is_store_closed", "is_sales_spike",
    "is_suspected_stockout_conservative", "is_suspected_stockout_nb",
    "week_idx", "_loaded_at",
]

FECHAS = ["date", "date_ly_364", "_loaded_at"]
ENTEROS = ["date_key", "d_num", "units", "wm_yr_wk", "wm_fiscal_year", "wm_week_of_year", "week_seq",
           "wday", "day_of_month", "month", "quarter", "year", "n_events", "week_idx"]
ENTEROS_NULOS = ["date_key_ly_364"]  # nulo el primer año (fuera del calendario)
DECIMALES = ["sell_price", "revenue"]  # nulos antes del lanzamiento del producto
BOOLEANOS = ["is_weekend", "is_event_day", "is_christmas_closed", "is_snap", "is_pre_launch", "is_store_closed",
             "is_sales_spike", "is_suspected_stockout_conservative", "is_suspected_stockout_nb"]
TEXTOS = ["d", "item_id", "dept_id", "cat_id", "store_id", "state_id", "weekday",
          "event_name_1", "event_type_1", "event_name_2", "event_type_2"]  # event_* nulos: día sin evento

ARCHIVO_PARQUET = "obt_muestra.parquet"
ARCHIVO_META = "obt_muestra.meta.json"
ARCHIVO_PERFIL = "obt_perfil.json"  # perfil de la tabla completa (solo existe si el snapshot vino de Snowflake)


# ---------------------------------------------------------------------------------------------
# Snowflake
# ---------------------------------------------------------------------------------------------
def conectar():
    """Abre la conexión a Snowflake con key-pair, según las variables de proyecto_final/.env."""
    import warnings

    import snowflake.connector
    from cryptography.hazmat.primitives import serialization
    from dotenv import load_dotenv

    # El conector avisa en cada conexión de un cambio futuro de un parámetro que no usamos. En Kestra todo lo que
    # sale por stderr se muestra como ERROR, así que este aviso llenaba el log de líneas rojas sin ser un error.
    warnings.filterwarnings("ignore", category=FutureWarning, module=r"snowflake\.connector")

    load_dotenv(config.RAIZ / ".env")
    variables = ["SNOWFLAKE_ACCOUNT", "SNOWFLAKE_USER", "SNOWFLAKE_ROLE", "SNOWFLAKE_WAREHOUSE",
                 "SNOWFLAKE_DATABASE", "SNOWFLAKE_PRIVATE_KEY_PATH"]
    faltan = [v for v in variables if not os.environ.get(v)]
    if faltan:
        raise RuntimeError(f"Faltan variables en proyecto_final/.env: {', '.join(faltan)}")

    ruta = Path(os.environ["SNOWFLAKE_PRIVATE_KEY_PATH"]).expanduser()
    if not ruta.is_absolute():
        ruta = config.RAIZ / ruta
    if not ruta.is_file():
        raise RuntimeError("No existe el archivo de llave privada indicado en SNOWFLAKE_PRIVATE_KEY_PATH")
    llave = serialization.load_pem_private_key(ruta.read_bytes(), password=None)
    # El conector pide la llave como bytes DER (PKCS8) sin cifrar.
    llave_der = llave.private_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    return snowflake.connector.connect(
        account=os.environ["SNOWFLAKE_ACCOUNT"],
        user=os.environ["SNOWFLAKE_USER"],
        role=os.environ["SNOWFLAKE_ROLE"],
        warehouse=os.environ["SNOWFLAKE_WAREHOUSE"],
        database=os.environ["SNOWFLAKE_DATABASE"],
        private_key=llave_der,
        session_parameters={"TIMEZONE": "UTC"},  # los timestamps con zona (_loaded_at) llegan en UTC
    )


def ingresos_por_serie(con) -> pd.DataFrame:
    """Ingreso de cada serie (item_id, store_id) en la ventana ABC. Una sola consulta agregada en Snowflake."""
    sql = f"""
        SELECT item_id, store_id, cat_id, SUM(revenue) AS ingreso
        FROM {config.TABLA_ORIGEN}
        WHERE d_num BETWEEN %(ini)s AND %(fin)s
        GROUP BY item_id, store_id, cat_id
    """
    cur = con.cursor()
    try:
        cur.execute(sql, {"ini": config.D_ABC_INI, "fin": config.D_ABC_FIN})
        ingresos = cur.fetch_pandas_all()
    finally:
        cur.close()
    ingresos.columns = ingresos.columns.str.lower()
    ingresos[["item_id", "store_id", "cat_id"]] = ingresos[["item_id", "store_id", "cat_id"]].astype("string")
    # SUM sobre NUMBER llega como decimal o float según el conector; sin ventas con precio queda nulo (= 0).
    ingresos["ingreso"] = pd.to_numeric(ingresos["ingreso"]).astype("float64").fillna(0.0)
    return ingresos


def descargar_muestra(con, series: pd.DataFrame) -> pd.DataFrame:
    """Baja todas las columnas y todos los días de las series elegidas (sin normalizar tipos)."""
    llaves = (series["item_id"].astype(str) + "|" + series["store_id"].astype(str)).tolist()
    # Los ids se insertan como literales: se valida su forma para que nada raro llegue al SQL.
    if not all(re.fullmatch(r"[A-Za-z0-9_|]+", k) for k in llaves):
        raise ValueError("Hay item_id o store_id con caracteres inesperados; no se arma la consulta.")
    lista = ", ".join(f"'{k}'" for k in llaves)
    sql = f"SELECT * FROM {config.TABLA_ORIGEN} WHERE item_id || '|' || store_id IN ({lista})"
    cur = con.cursor()
    try:
        cur.execute(sql)
        return cur.fetch_pandas_all()
    finally:
        cur.close()


def perfil_obt(con) -> dict:
    """Perfil de la OBT completa sin descargarla: filas, series, rango de fechas, tipo y nulos por columna.

    Una consulta agregada (nulos = COUNT(*) − COUNT(columna)) y un DESCRIBE TABLE para los tipos de Snowflake.
    Los nombres de columna se leen del DESCRIBE, así que sirve igual si la tabla las guarda en mayúsculas o minúsculas.
    """
    cur = con.cursor()
    try:
        cur.execute(f"DESCRIBE TABLE {config.TABLA_ORIGEN}")
        reales = {fila[0].lower(): (fila[0], str(fila[1])) for fila in cur.fetchall()}  # nombre → (exacto, tipo)
        faltan = [c for c in COLUMNAS if c not in reales]
        if faltan:
            raise RuntimeError(f"{config.TABLA_ORIGEN} no tiene las columnas esperadas: {faltan}")
        exactos = [reales[c][0] for c in COLUMNAS]
        if not all(re.fullmatch(r"[A-Za-z0-9_]+", n) for n in exactos):
            raise ValueError("Hay nombres de columna con caracteres inesperados; no se arma la consulta.")

        nulos = ", ".join(f'COUNT(*) - COUNT("{n}")' for n in exactos)  # una expresión por columna, en orden
        cur.execute(f'SELECT COUNT(*), COUNT(DISTINCT "{reales["item_id"][0]}", "{reales["store_id"][0]}"), '
                    f'MIN("{reales["date"][0]}"), MAX("{reales["date"][0]}"), {nulos} FROM {config.TABLA_ORIGEN}')
        fila = cur.fetchone()
    finally:
        cur.close()

    return {
        "tabla_origen": config.TABLA_ORIGEN,
        "fecha_consulta": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "filas": int(fila[0]),
        "series": int(fila[1]),
        "fecha_min": pd.Timestamp(fila[2]).date().isoformat(),
        "fecha_max": pd.Timestamp(fila[3]).date().isoformat(),
        "columnas": {c: {"tipo": reales[c][1], "nulos": int(n)} for c, n in zip(COLUMNAS, fila[4:])},
    }


def cargar_perfil(directorio: Path | str = config.DATA_DIR) -> dict | None:
    """Perfil de la OBT completa guardado junto al snapshot; None si no existe (fuente distinta de Snowflake)."""
    ruta = Path(directorio) / ARCHIVO_PERFIL
    return json.loads(ruta.read_text(encoding="utf-8")) if ruta.exists() else None


# ---------------------------------------------------------------------------------------------
# Selección de la muestra (función pura: sirve igual para Snowflake y para la fuente de desarrollo)
# ---------------------------------------------------------------------------------------------
def clase_a(ingresos: pd.DataFrame, umbral: float) -> pd.DataFrame:
    """Series de clase A: las de mayor ingreso hasta acumular `umbral` del total.

    Incluye la serie que hace cruzar el umbral. Desempate determinista por (item_id, store_id).
    """
    orden = ingresos.sort_values(["ingreso", "item_id", "store_id"], ascending=[False, True, True],
                                 kind="stable").reset_index(drop=True)
    acumulado = orden["ingreso"].cumsum().to_numpy()
    k = int(np.searchsorted(acumulado, umbral * orden["ingreso"].sum(), side="left")) + 1
    return orden.iloc[:k].copy()


def seleccionar_muestra(ingresos: pd.DataFrame, n_series: int, semilla: int, umbral: float) -> pd.DataFrame:
    """Muestra estratificada (store_id × cat_id) de la clase A, con asignación proporcional.

    `ingresos` trae item_id, store_id, cat_id e ingreso. Las cuotas suman exactamente `n_series`
    (método del mayor resto). Si `n_series` ≥ |clase A| se toma toda la clase A.
    Devuelve item_id, store_id, cat_id, ingreso y estrato, ordenado por (item_id, store_id).
    """
    if ingresos.duplicated(["item_id", "store_id"]).any():
        raise ValueError("`ingresos` tiene series repetidas (item_id, store_id).")
    a = clase_a(ingresos, umbral)
    a["estrato"] = a["store_id"].astype(str) + "|" + a["cat_id"].astype(str)
    a = a.sort_values(["item_id", "store_id"]).reset_index(drop=True)

    if n_series >= len(a):
        return a

    tamanos = a.groupby("estrato").size().sort_index()  # estratos en orden alfabético: orden fijo
    # Aritmética entera: sin errores de redondeo en las cuotas ni en los empates de resto.
    producto = tamanos.to_numpy() * n_series
    cuotas = producto // len(a)
    restos = producto % len(a)
    faltan = n_series - int(cuotas.sum())
    # Mayor resto primero; a igualdad de resto, el estrato que va antes alfabéticamente.
    for i in sorted(range(len(tamanos)), key=lambda i: (-restos[i], i))[:faltan]:
        cuotas[i] += 1

    rng = np.random.default_rng(semilla)
    elegidas = []
    for (estrato, grupo), cuota in zip(a.groupby("estrato", sort=True), cuotas):
        posiciones = np.sort(rng.choice(len(grupo), size=int(cuota), replace=False))
        elegidas.append(grupo.iloc[posiciones])
    return pd.concat(elegidas).sort_values(["item_id", "store_id"]).reset_index(drop=True)


# ---------------------------------------------------------------------------------------------
# Tipos, huella y snapshot
# ---------------------------------------------------------------------------------------------
def normalizar_tipos(df: pd.DataFrame) -> pd.DataFrame:
    """Deja nombres en minúsculas, las 40 columnas en el orden de la OBT y los mismos tipos sin importar la fuente.

    Fechas `datetime64[ns]`, enteros `int64` (`Int64` si admiten nulos), booleanos `bool`, decimales `float64`,
    identificadores `string`. Devuelve las filas ordenadas por (item_id, store_id, d_num).
    """
    df = df.copy()
    df.columns = [c.lower() for c in df.columns]
    faltan = [c for c in COLUMNAS if c not in df.columns]
    sobran = [c for c in df.columns if c not in COLUMNAS]
    if faltan or sobran:
        raise ValueError(f"Columnas distintas a las de la OBT. Faltan: {faltan}. Sobran: {sobran}.")
    df = df[COLUMNAS]

    for c in FECHAS:
        s = pd.to_datetime(df[c])
        if s.dt.tz is not None:
            s = s.dt.tz_convert("UTC").dt.tz_localize(None)
        df[c] = s.astype("datetime64[ns]")
    for c in ENTEROS:
        s = pd.to_numeric(df[c])
        if s.isna().any():
            raise ValueError(f"La columna {c} tiene nulos y se esperaba un entero sin nulos.")
        df[c] = s.astype("int64")
    for c in ENTEROS_NULOS:
        df[c] = pd.to_numeric(df[c]).astype("Int64")
    for c in DECIMALES:
        df[c] = pd.to_numeric(df[c]).astype("float64")
    for c in BOOLEANOS:
        if df[c].isna().any():
            raise ValueError(f"La columna {c} tiene nulos y se esperaba un booleano sin nulos.")
        df[c] = df[c].astype(bool)
    for c in TEXTOS:
        df[c] = df[c].astype("string")

    return df.sort_values(["item_id", "store_id", "d_num"]).reset_index(drop=True)


def huella(df: pd.DataFrame) -> str:
    """SHA-256 del contenido del DataFrame (no del archivo), estable ante el orden de las filas.

    Excluye `_loaded_at`: cambia en cada recarga del pipeline aunque los datos sean los mismos.
    """
    datos = df.drop(columns="_loaded_at").sort_values(["item_id", "store_id", "d_num"]).reset_index(drop=True)
    sha = hashlib.sha256()
    sha.update(",".join(datos.columns).encode())
    sha.update(pd.util.hash_pandas_object(datos, index=False).to_numpy().tobytes())
    return sha.hexdigest()


def crear_meta(df: pd.DataFrame, ingresos: pd.DataFrame, fuente: str, tabla_origen: str,
               n_series: int, semilla: int, umbral: float) -> dict:
    """Metadatos del snapshot (serializables a JSON). `df` ya normalizado; `ingresos` es el de las series totales."""
    return {
        "tabla_origen": tabla_origen,
        "fuente": fuente,  # "snowflake" o "dev_local"
        "fecha_corte": df["date"].max().date().isoformat(),
        "fecha_extraccion": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "carga_mas_reciente": df["_loaded_at"].max().isoformat(),
        "filas": int(len(df)),
        "series": int(df[["item_id", "store_id"]].drop_duplicates().shape[0]),
        "columnas": list(df.columns),
        "sha256": huella(df),
        "n_series": int(n_series),
        "semilla": int(semilla),
        "umbral_abc": float(umbral),
        "d_abc_ini": config.D_ABC_INI,
        "d_abc_fin": config.D_ABC_FIN,
        "series_clase_a": int(len(clase_a(ingresos, umbral))),
        "series_total": int(len(ingresos)),
    }


def guardar_snapshot(df: pd.DataFrame, meta: dict, directorio: Path | str) -> None:
    """Escribe obt_muestra.parquet y obt_muestra.meta.json en `directorio`."""
    directorio = Path(directorio)
    directorio.mkdir(parents=True, exist_ok=True)
    df.to_parquet(directorio / ARCHIVO_PARQUET, index=False, compression="zstd")
    (directorio / ARCHIVO_META).write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _construir_desde_snowflake(directorio: Path) -> None:
    con = conectar()
    try:
        ingresos = ingresos_por_serie(con)
        muestra = seleccionar_muestra(ingresos, config.N_SERIES, config.SEMILLA, config.UMBRAL_ABC)
        bruto = descargar_muestra(con, muestra)
        perfil = perfil_obt(con)
    finally:
        con.close()
    df = normalizar_tipos(bruto)
    esperadas = len(muestra) * config.D_FIN
    if len(df) != esperadas:
        raise RuntimeError(f"Se descargaron {len(df):,} filas y se esperaban {esperadas:,} "
                           f"({len(muestra):,} series × {config.D_FIN} días).")
    meta = crear_meta(df, ingresos, "snowflake", config.TABLA_ORIGEN,
                      config.N_SERIES, config.SEMILLA, config.UMBRAL_ABC)
    guardar_snapshot(df, meta, directorio)
    (directorio / ARCHIVO_PERFIL).write_text(json.dumps(perfil, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def cargar_datos(directorio: Path | str = config.DATA_DIR, refrescar: bool = False) -> tuple[pd.DataFrame, dict]:
    """Lee el snapshot de `directorio`; si no existe (o `refrescar=True`) lo construye desde Snowflake.

    Verifica que la huella del contenido coincide con la del meta. Devuelve (df, meta).
    """
    directorio = Path(directorio)
    if refrescar or not (directorio / ARCHIVO_PARQUET).exists():
        _construir_desde_snowflake(directorio)
    df = normalizar_tipos(pd.read_parquet(directorio / ARCHIVO_PARQUET))
    meta = json.loads((directorio / ARCHIVO_META).read_text(encoding="utf-8"))
    if huella(df) != meta["sha256"]:
        raise RuntimeError(f"La huella de {ARCHIVO_PARQUET} no coincide con la de {ARCHIVO_META}: "
                           "el snapshot cambió o está corrupto. Usa refrescar=True para reconstruirlo.")
    return df, meta
