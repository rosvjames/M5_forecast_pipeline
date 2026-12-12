"""Copia de las tablas de monitoreo de Snowflake a Postgres para el tablero de Grafana.

Snowflake es la fuente de verdad. Grafana no tiene un conector de Snowflake gratuito (el oficial es de la
edición Enterprise y el de la comunidad ya no se distribuye), así que al final de cada monitoreo se copian las
tablas pequeñas del tablero (MONITOREO, DESEMPENO, ALERTAS, REENTRENAMIENTOS) a la base `tablero` del Postgres
del docker-compose, reemplazándolas completas. Cada lote recibe la fecha de su origen (lote 1 = 2016-02-29), así
Grafana dibuja las series en el tiempo real de la simulación y marca alertas y reentrenamientos como anotaciones.

  python -m monitoreo.tablero
"""
from __future__ import annotations

import os
from datetime import date, timedelta

import pandas as pd
from sqlalchemy import create_engine, text

from src import almacen, config

TABLAS = ["MONITOREO", "DESEMPENO", "ALERTAS", "REENTRENAMIENTOS"]
DIA_1 = date(2011, 1, 29)  # d_1 de M5


def fecha_lote(lote) -> pd.Timestamp:
    """Fecha del origen del lote (lote 13 = la semana después del último, cuando llega su target)."""
    origen = config.CORTE_PRODUCCION + 1 + 7 * (int(lote) - 1)
    return pd.Timestamp(DIA_1 + timedelta(days=origen - 1))


def _motor(base: str):
    usuario, clave = os.environ["POSTGRES_USER"], os.environ["POSTGRES_PASSWORD"]
    host = os.environ.get("POSTGRES_HOST", "postgres")
    return create_engine(f"postgresql+psycopg://{usuario}:{clave}@{host}:5432/{base}")


def asegurar_base() -> None:
    with _motor(os.environ["POSTGRES_DB"]).connect().execution_options(isolation_level="AUTOCOMMIT") as c:
        if not c.execute(text("SELECT 1 FROM pg_database WHERE datname = 'tablero'")).scalar():
            c.execute(text("CREATE DATABASE tablero"))


def main() -> None:
    asegurar_base()
    motor = _motor("tablero")
    for t in TABLAS:
        try:
            df = almacen.leer(f"SELECT * FROM {t}")
        except Exception as e:  # la tabla aún no existe (p. ej., REENTRENAMIENTOS antes del primero)
            print(f"{t}: sin datos ({type(e).__name__})")
            continue
        for col in ("lote", "lote_metrica", "lote_actual", "lote_evaluacion"):
            if col in df:
                df[col] = pd.to_numeric(df[col], errors="coerce")
        base = "lote_metrica" if "lote_metrica" in df else ("lote_actual" if "lote_actual" in df else "lote")
        df["fecha_lote"] = df[base].map(lambda v: fecha_lote(v) if pd.notna(v) else pd.NaT)
        df.to_sql(t.lower(), motor, if_exists="replace", index=False)
        print(f"{t}: {len(df)} filas copiadas a Postgres (tablero.{t.lower()})")


if __name__ == "__main__":
    main()
