"""Registro de la API en SQLite: cada predicción exitosa y cada solicitud (de cualquier ruta y estado).

Kestra lo lee de forma incremental con `desde_seq` (la secuencia es AUTOINCREMENT: nunca se reutiliza) y lo
carga a Snowflake. SQLite basta porque hay un solo proceso escribiendo; WAL permite leer mientras se escribe.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("api.registro")

_ESQUEMA = """
CREATE TABLE IF NOT EXISTS predicciones (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE,
    ts TEXT NOT NULL,
    item_id TEXT NOT NULL,
    store_id TEXT NOT NULL,
    dept_id TEXT NOT NULL,
    lote INTEGER,
    origen INTEGER,
    entradas TEXT NOT NULL,
    prediccion REAL NOT NULL,
    stock_seguridad REAL NOT NULL,
    punto_reorden REAL NOT NULL,
    decision TEXT NOT NULL,
    unidades_a_pedir INTEGER,
    version_modelo TEXT NOT NULL,
    run_id TEXT,
    respaldo INTEGER NOT NULL,
    latencia_ms REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS solicitudes (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    ruta TEXT NOT NULL,
    metodo TEXT NOT NULL,
    status INTEGER NOT NULL,
    latencia_ms REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS predicciones_lote_tienda ON predicciones (lote, store_id, item_id, seq);
"""

TABLAS = ("predicciones", "solicitudes")


def ahora_utc() -> str:
    """Marca de tiempo UTC en ISO 8601 con milisegundos y sufijo Z."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class Registro:
    def __init__(self, ruta: str):
        self.ruta = ruta
        self._cerrojo = threading.Lock()  # una conexión compartida por todos los hilos de la API
        Path(ruta).parent.mkdir(parents=True, exist_ok=True)
        # isolation_level=None: modo autocommit, cada INSERT queda confirmado de inmediato.
        self._con = sqlite3.connect(ruta, check_same_thread=False, isolation_level=None)
        self._con.row_factory = sqlite3.Row
        self._con.execute("PRAGMA journal_mode=WAL")
        self._con.execute("PRAGMA synchronous=NORMAL")
        self._con.executescript(_ESQUEMA)

    def guardar_prediccion(self, p: dict) -> None:
        with self._cerrojo:
            self._con.execute(
                """INSERT INTO predicciones (id, ts, item_id, store_id, dept_id, lote, origen, entradas, prediccion,
                       stock_seguridad, punto_reorden, decision, unidades_a_pedir, version_modelo, run_id, respaldo,
                       latencia_ms)
                   VALUES (:id, :ts, :item_id, :store_id, :dept_id, :lote, :origen, :entradas, :prediccion,
                       :stock_seguridad, :punto_reorden, :decision, :unidades_a_pedir, :version_modelo, :run_id,
                       :respaldo, :latencia_ms)""",
                {**p, "entradas": json.dumps(p["entradas"], ensure_ascii=False), "respaldo": int(p["respaldo"])})

    def guardar_solicitud(self, ruta: str, metodo: str, status: int, latencia_ms: float) -> None:
        with self._cerrojo:
            self._con.execute("INSERT INTO solicitudes (ts, ruta, metodo, status, latencia_ms) VALUES (?, ?, ?, ?, ?)",
                              (ahora_utc(), ruta, metodo, status, latencia_ms))

    def leer(self, tabla: str, desde_seq: int, limite: int) -> list[dict]:
        """Filas con seq > desde_seq, en orden de secuencia."""
        if tabla not in TABLAS:  # el nombre de la tabla va en el SQL: solo se admiten las dos conocidas
            raise ValueError(f"tabla desconocida: {tabla}")
        with self._cerrojo:
            filas = self._con.execute(f"SELECT * FROM {tabla} WHERE seq > ? ORDER BY seq LIMIT ?",
                                      (desde_seq, limite)).fetchall()
        salida = []
        for f in filas:
            d = dict(f)
            if tabla == "predicciones":
                d["entradas"] = json.loads(d["entradas"])
                d["respaldo"] = bool(d["respaldo"])
            salida.append(d)
        return salida

    # ---- Pedido de la semana (lo lee el frontend) ----
    # El pedido de una serie en un lote es la PRIMERA predicción con inventario registrada para ella en ese lote: la que hizo el
    # proceso semanal. Las posteriores del mismo lote son pruebas o recálculos y no cambian el pedido.
    _PRIMERAS = """SELECT p.* FROM predicciones p JOIN (
                       SELECT MIN(seq) AS seq FROM predicciones WHERE lote = ? AND unidades_a_pedir IS NOT NULL {filtro}
                       GROUP BY store_id, item_id
                   ) u ON p.seq = u.seq"""

    def ultimo_lote(self) -> dict | None:
        with self._cerrojo:
            f = self._con.execute("SELECT lote, MIN(origen) AS origen FROM predicciones WHERE lote IS NOT NULL "
                                  "GROUP BY lote ORDER BY lote DESC LIMIT 1").fetchone()
        return dict(f) if f else None

    def pedido(self, lote: int, tienda: str | None = None, item_id: str | None = None) -> list[dict]:
        """Pedido de un lote: una fila por serie (de una tienda, o de un producto de una tienda, si se indican)."""
        filtro, params = "", [lote]
        if tienda is not None:
            filtro, params = filtro + " AND store_id = ?", params + [tienda]
        if item_id is not None:
            filtro, params = filtro + " AND item_id = ?", params + [item_id]
        with self._cerrojo:
            filas = self._con.execute(self._PRIMERAS.format(filtro=filtro), params).fetchall()
        salida = []
        for f in filas:
            d = dict(f)
            d["entradas"] = json.loads(d["entradas"])
            d["respaldo"] = bool(d["respaldo"])
            salida.append(d)
        return salida

    def cerrar(self) -> None:
        with self._cerrojo:
            self._con.close()
