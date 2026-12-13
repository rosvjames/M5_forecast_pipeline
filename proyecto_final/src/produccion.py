"""Paso de producción de un lote (lo ejecuta kestra/produccion_lotes.yml, un lote a la vez).

  python -m src.produccion puntuar --lote K
      Lee el lote K de Snowflake (LOTES) y pide una predicción a la API por fila (/predecir), como lo haría el
      sistema de reposición cada lunes. Simula además un 0,5 % de solicitudes inválidas (tráfico real con
      errores: tienda inexistente, precio negativo, campo faltante) para que las métricas de 4xx sean reales.
      Inventario disponible (para la decisión "pedir N unidades"): en el lote 1 se supone una semana de stock
      al ritmo reciente (ventas_7d); desde el lote 2, lo que quedó del pedido anterior: max(0, punto de reorden
      del lote K−1 − demanda real del lote K−1). Esa demanda ya llegó: su horizonte terminó.
  python -m src.produccion cargar
      Copia a Snowflake lo que la API registró y aún no se cargó (PREDICCIONES y SOLICITUDES), usando la
      secuencia del registro como marca de agua (tabla CARGAS). Idempotente.
  python -m src.produccion reiniciar
      Borra las tablas de la simulación (PREDICCIONES, SOLICITUDES, CARGAS, DESEMPENO, MONITOREO, ALERTAS,
      REENTRENAMIENTOS) para volver a correr los 12 lotes desde cero. No toca LOTES, TARGETS ni el modelo.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import requests

from src import almacen, config
from src.features import FEATURES

URL_API = os.environ.get("URL_API", "http://localhost:8000")
HILOS = 8
FRACCION_INVALIDAS = 0.005
LIMITE_PAGINA = 10000  # máximo que acepta la API por consulta
TABLAS_SIMULACION = ["PREDICCIONES", "SOLICITUDES", "CARGAS", "DESEMPENO", "MONITOREO", "ALERTAS", "REENTRENAMIENTOS"]


def salida_kestra(**valores) -> None:
    """Kestra lee las salidas de un script desde una línea ::{"outputs": {...}}::"""
    print("::" + json.dumps({"outputs": valores}, default=str) + "::", flush=True)


def _a_json(v):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return None
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating,)):
        return float(v)
    return v


def leer_lote(k: int) -> pd.DataFrame:
    df = almacen.leer("SELECT * FROM LOTES WHERE lote = %s ORDER BY item_id, store_id", (k,))
    for c in FEATURES + ["escala"]:
        if c not in ("dept_id", "store_id"):
            df[c] = pd.to_numeric(df[c], errors="coerce").astype(float)
    return df


def inventario_disponible(k: int, lote: pd.DataFrame) -> pd.Series:
    llave = ["item_id", "store_id"]
    if k == 1:
        return lote["ventas_7d"].round().clip(lower=0)
    previo = almacen.leer("""
        SELECT p.item_id, p.store_id, p.punto_reorden, t.y
        FROM PREDICCIONES p JOIN TARGETS t
          ON t.lote = p.lote AND t.item_id = p.item_id AND t.store_id = p.store_id
        WHERE p.lote = %s
        QUALIFY ROW_NUMBER() OVER (PARTITION BY p.item_id, p.store_id ORDER BY p.seq DESC) = 1""", (k - 1,))
    m = lote[llave].merge(previo, on=llave, how="left")
    quedan = (np.ceil(pd.to_numeric(m["punto_reorden"])) - pd.to_numeric(m["y"])).clip(lower=0)
    return quedan.fillna(lote["ventas_7d"].round()).set_axis(lote.index)


def cuerpos(lote: pd.DataFrame, inventario: pd.Series) -> list[dict]:
    salida = []
    for i, fila in lote.iterrows():
        c = {f: _a_json(fila[f]) for f in FEATURES}
        c |= {"item_id": fila["item_id"], "escala": float(fila["escala"]),
              "inventario_actual": float(inventario.loc[i]), "lote": int(fila["lote"]), "origen": int(fila["origen"])}
        salida.append(c)
    return salida


def invalidos(cuerpos_validos: list[dict], k: int) -> list[dict]:
    rng = np.random.default_rng(config.SEMILLA + k)
    n = max(1, int(round(len(cuerpos_validos) * FRACCION_INVALIDAS)))
    elegidos = rng.choice(len(cuerpos_validos), size=n, replace=False)
    salida = []
    for j, idx in enumerate(elegidos):
        c = dict(cuerpos_validos[idx])
        tipo = j % 3
        if tipo == 0:
            c["store_id"] = "XX_9"  # categoría no vista
        elif tipo == 1:
            c["precio"] = -1.0  # fuera de rango
        else:
            c.pop("ventas_28d")  # campo faltante
        salida.append(c)
    return salida


def cmd_puntuar(args) -> None:
    k = args.lote
    lote = leer_lote(k)
    validos = cuerpos(lote, inventario_disponible(k, lote))
    solicitudes = validos + invalidos(validos, k)
    sesion = requests.Session()
    sesion.mount("http://", requests.adapters.HTTPAdapter(pool_connections=HILOS, pool_maxsize=HILOS))

    def enviar(cuerpo):
        r = sesion.post(f"{URL_API}/predecir", json=cuerpo, timeout=30)
        return r.status_code, (r.json() if r.headers.get("content-type", "").startswith("application/json") else None)

    inicio = datetime.now(timezone.utc)
    t0 = time.perf_counter()
    with ThreadPoolExecutor(HILOS) as ex:
        resultados = list(ex.map(enviar, solicitudes))
    fin = datetime.now(timezone.utc)
    codigos = pd.Series([c for c, _ in resultados]).value_counts().to_dict()
    respaldo = sum(1 for c, r in resultados if c == 200 and r and r.get("respaldo"))
    versiones = pd.Series([str(r.get("version_modelo")) for c, r in resultados if c == 200 and r]).value_counts().to_dict()
    print(f"lote {k}: {len(solicitudes)} solicitudes en {time.perf_counter() - t0:.1f} s; códigos {codigos}; "
          f"respaldo {respaldo}; versiones {versiones}")
    if codigos.get(200, 0) < len(validos):
        raise SystemExit(f"Solo {codigos.get(200, 0)} de {len(validos)} solicitudes válidas respondieron 200")
    salida_kestra(lote=k, inicio=inicio.isoformat(), fin=fin.isoformat(), solicitudes=len(solicitudes),
                  validas=len(validos), codigos=codigos, versiones=versiones)


# ------------------------------------------------------------------------------------------------
# Carga del registro de la API a Snowflake
# ------------------------------------------------------------------------------------------------
def _token() -> dict:
    return {"X-API-Token": os.environ["API_TOKEN"]}


def _marca(tabla: str) -> int:
    try:
        df = almacen.leer("SELECT MAX(ultimo_seq) AS m FROM CARGAS WHERE tabla = %s", (tabla,))
        return int(df["m"].iloc[0]) if len(df) and pd.notna(df["m"].iloc[0]) else 0
    except Exception:  # la tabla CARGAS aún no existe
        return 0


def _cargar(tabla: str, ruta: str) -> int:
    desde, total = _marca(tabla), 0
    while True:
        r = requests.get(f"{URL_API}{ruta}", params={"desde_seq": desde, "limite": LIMITE_PAGINA}, headers=_token(), timeout=60)
        r.raise_for_status()
        filas = r.json()
        filas = filas.get("filas", filas) if isinstance(filas, dict) else filas
        if not filas:
            break
        df = pd.DataFrame(filas)
        # La API guarda ts como texto ISO 8601 en UTC; en Snowflake va como TIMESTAMP (sin zona, UTC).
        df["ts"] = pd.to_datetime(df["ts"], utc=True).dt.tz_localize(None)
        if "respaldo" in df:
            df["respaldo"] = df["respaldo"].astype(bool)
        for c in df.columns:
            if df[c].map(lambda v: isinstance(v, (dict, list))).any():
                df[c] = df[c].map(json.dumps)
        almacen.escribir(df, tabla)
        desde = int(df["seq"].max())
        total += len(df)
        almacen.escribir(pd.DataFrame([{"tabla": tabla, "ultimo_seq": desde,
                                        "ts": datetime.now(timezone.utc).replace(tzinfo=None)}]), "CARGAS")
        # Cada consulta al registro es a su vez una solicitud registrada: siempre habrá al menos una fila nueva.
        # Una página incompleta significa que ya se alcanzó el final al momento de pedirla.
        if len(df) < LIMITE_PAGINA:
            break
    return total


def cmd_cargar(_args) -> None:
    n_pred = _cargar("PREDICCIONES", "/registro/predicciones")
    n_sol = _cargar("SOLICITUDES", "/registro/solicitudes")
    print(f"cargadas {n_pred} predicciones y {n_sol} solicitudes")
    salida_kestra(predicciones=n_pred, solicitudes=n_sol)


def _ultimo_seq(ruta: str) -> int:
    """Última secuencia que tiene hoy el registro de la API (recorre las páginas hasta la última)."""
    desde = 0
    while True:
        r = requests.get(f"{URL_API}{ruta}", params={"desde_seq": desde, "limite": LIMITE_PAGINA},
                         headers=_token(), timeout=60)
        r.raise_for_status()
        d = r.json()
        if d["n"] < LIMITE_PAGINA:
            return int(d["ultimo_seq"])
        desde = int(d["ultimo_seq"])


def cmd_reiniciar(_args) -> None:
    with almacen.conexion() as con:
        for t in TABLAS_SIMULACION:
            almacen.ejecutar(f"DROP TABLE IF EXISTS {t}", con=con)
    print("Tablas de la simulación borradas:", ", ".join(TABLAS_SIMULACION))
    # El registro de la API conserva lo anterior (pruebas, corridas previas): la nueva simulación carga solo
    # lo que se registre desde ahora.
    marcas = pd.DataFrame([{"tabla": t, "ultimo_seq": _ultimo_seq(r), "ts": datetime.now(timezone.utc).replace(tzinfo=None)}
                           for t, r in (("PREDICCIONES", "/registro/predicciones"),
                                        ("SOLICITUDES", "/registro/solicitudes"))])
    almacen.escribir(marcas, "CARGAS")
    print("Marcas de carga:", marcas[["tabla", "ultimo_seq"]].to_dict("records"))


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="comando", required=True)
    s = sub.add_parser("puntuar")
    s.add_argument("--lote", type=int, required=True)
    sub.add_parser("cargar")
    sub.add_parser("reiniciar")
    args = p.parse_args(argv)
    {"puntuar": cmd_puntuar, "cargar": cmd_cargar, "reiniciar": cmd_reiniciar}[args.comando](args)


if __name__ == "__main__":
    main()
