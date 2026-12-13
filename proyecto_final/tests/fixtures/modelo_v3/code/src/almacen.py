"""Lectura y escritura de las tablas de producción en Snowflake (esquema config.ESQUEMA_PRODUCCION).

Todas las tablas del PSet 4 viven en M5.<ESQUEMA_PRODUCCION>: ENTRENAMIENTO_BASE, LOTES, TARGETS,
PREDICCIONES, SOLICITUDES, DESEMPENO, MONITOREO, ALERTAS y REENTRENAMIENTOS.
Los nombres de columnas se guardan en MAYÚSCULAS (convención de Snowflake) y se devuelven en minúsculas.
"""
from __future__ import annotations

from contextlib import contextmanager

import pandas as pd

from src import config
from src.datos import conectar


@contextmanager
def conexion():
    con = conectar()
    try:
        con.cursor().execute(f"USE SCHEMA {config.ESQUEMA_PRODUCCION}")
        yield con
    finally:
        con.close()


def leer(sql: str, params: tuple | dict | None = None, con=None) -> pd.DataFrame:
    """Ejecuta una consulta y devuelve un DataFrame con columnas en minúsculas."""
    def _leer(c):
        cur = c.cursor()
        cur.execute(sql, params)
        df = cur.fetch_pandas_all() if cur.description else pd.DataFrame()
        df.columns = [col.lower() for col in df.columns]
        return df

    if con is not None:
        return _leer(con)
    with conexion() as c:
        return _leer(c)


def ejecutar(sql: str, params: tuple | dict | None = None, con=None) -> None:
    if con is not None:
        con.cursor().execute(sql, params)
        return
    with conexion() as c:
        c.cursor().execute(sql, params)


def escribir(df: pd.DataFrame, tabla: str, modo: str = "agregar", con=None) -> int:
    """Escribe un DataFrame. modo="reemplazar" recrea la tabla; "agregar" la crea si no existe y añade filas.

    Devuelve el número de filas escritas.
    """
    from snowflake.connector.pandas_tools import write_pandas

    datos = df.copy()
    datos.columns = [str(c).upper() for c in datos.columns]

    def _escribir(c):
        ok, _, filas, _ = write_pandas(c, datos, tabla.upper(), auto_create_table=True,
                                       overwrite=(modo == "reemplazar"), use_logical_type=True,
                                       quote_identifiers=False)
        if not ok:
            raise RuntimeError(f"No se pudo escribir {tabla}")
        return filas

    if con is not None:
        return _escribir(con)
    with conexion() as c:
        return _escribir(c)


def borrar_donde(tabla: str, condicion: str, params: tuple | dict | None = None, con=None) -> None:
    """DELETE idempotente: permite re-procesar un lote sin duplicar filas (si la tabla no existe, no hace nada)."""
    def _borrar(c):
        cur = c.cursor()
        cur.execute("SELECT COUNT(*) FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s",
                    (config.ESQUEMA_PRODUCCION.upper(), tabla.upper()))
        if cur.fetchone()[0]:
            cur.execute(f"DELETE FROM {tabla.upper()} WHERE {condicion}", params)

    if con is not None:
        _borrar(con)
        return
    with conexion() as c:
        _borrar(c)
