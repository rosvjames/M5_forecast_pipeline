"""Carga, recarga en caliente y respaldo del modelo.

El modelo sale del Model Registry de MLflow por su alias (`models:/m5-forecast-modelo@champion`), así que
promover una versión nueva (mover el alias) no exige reconstruir la imagen: un hilo revisa el alias cada
`intervalo` segundos y recarga si cambió. Para pruebas y CI se puede cargar desde una carpeta local.

Respaldo: si el modelo no carga (o el interruptor está activo), el servicio responde con la regla de negocio
`ventas_28d / 4` y los cuantiles "regla", para no dejar al cliente sin respuesta.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

# Antes de usar MLflow: sin estos topes, un MLflow caído hace esperar minutos (7 reintentos con espera creciente).
os.environ.setdefault("MLFLOW_HTTP_REQUEST_MAX_RETRIES", "2")
os.environ.setdefault("MLFLOW_HTTP_REQUEST_TIMEOUT", "15")

log = logging.getLogger("api.modelo")

VERSION_REGLA = "regla_28d_div4"
CUANTILES_RESPALDO = Path(__file__).resolve().parent / "cuantiles_respaldo.json"
_PATRON_URI = re.compile(r"^models:/(?P<nombre>[^/@]+)@(?P<alias>[^/@]+)$")


@dataclass(frozen=True)
class ModeloCargado:
    pipeline: object
    cuantiles: dict  # {"modelo": {dept_id: q}, "regla": {dept_id: q}}
    nombre: str
    version: str
    alias: str | None
    run_id: str | None
    origen: str  # "mlflow" o "local"
    cargado_en: datetime


@dataclass(frozen=True)
class Resultado:
    prediccion: float
    cuantil: float
    version: str
    run_id: str | None
    respaldo: bool


class GestorModelo:
    def __init__(self, uri: str, ruta_local: str | None = None, intervalo_s: float = 30.0,
                 modo_respaldo: bool = False, ruta_cuantiles: str | None = None):
        self.uri = uri
        self.ruta_local = ruta_local or None
        self.intervalo_s = intervalo_s
        self.forzado = modo_respaldo  # interruptor de respaldo (variable MODO_RESPALDO o /admin/respaldo)
        self.ruta_cuantiles = ruta_cuantiles
        self.cargado: ModeloCargado | None = None
        self.ultimo_error: str | None = None
        # Cuantiles de la regla cuando no hay modelo (ni, por tanto, cuantiles.json de MLflow).
        self._cuantiles_respaldo = json.loads(CUANTILES_RESPALDO.read_text())
        self._cerrojo_carga = threading.Lock()
        self._parar = threading.Event()
        self._hilo: threading.Thread | None = None

    # ------------------------------------------------------------------ estado
    @property
    def respaldo_activo(self) -> bool:
        return self.forzado or self.cargado is None

    @property
    def motivo_respaldo(self) -> str | None:
        motivos = []
        if self.forzado:
            motivos.append("interruptor de respaldo activo (MODO_RESPALDO o /admin/respaldo)")
        if self.cargado is None:
            motivos.append(f"el modelo no cargó: {self.ultimo_error or 'aún sin intentar'}")
        return "; ".join(motivos) or None

    # ------------------------------------------------------------------ carga
    def cargar(self) -> bool:
        """Carga el modelo (local o desde MLflow) y lo deja en uso. Si falla, conserva el anterior."""
        with self._cerrojo_carga:
            try:
                nuevo = self._cargar_local() if self.ruta_local else self._cargar_mlflow()
            except Exception as e:  # cualquier fallo (red, artefacto, versión incompatible) debe degradar, no tumbar
                self.ultimo_error = f"{type(e).__name__}: {e}"[:500]
                log.error("No se pudo cargar el modelo: %s", self.ultimo_error)
                return False
            self.cargado = nuevo  # asignación atómica: las solicitudes en curso siguen con el objeto anterior
            self.ultimo_error = None
            log.info("Modelo en uso: %s versión %s (%s)", nuevo.nombre, nuevo.version, nuevo.origen)
            return True

    def _cargar_local(self) -> ModeloCargado:
        import mlflow.sklearn  # importación perezosa: el arranque no paga MLflow si se usa solo la regla

        ruta = Path(self.ruta_local)
        pipeline = mlflow.sklearn.load_model(str(ruta))
        # Los cuantiles viajan junto a la carpeta del modelo (así los exporta tests/fixtures/generar_fixtures.py).
        candidatos = [Path(self.ruta_cuantiles)] if self.ruta_cuantiles else [ruta / "cuantiles.json",
                                                                              ruta.parent / "cuantiles.json"]
        archivo = next((c for c in candidatos if c.exists()), None)
        cuantiles = json.loads(archivo.read_text()) if archivo else self._cuantiles_respaldo
        return ModeloCargado(pipeline, cuantiles, ruta.name, "local", None, None, "local", datetime.now(timezone.utc))

    def _resolver_alias(self):
        from mlflow import MlflowClient

        coincide = _PATRON_URI.match(self.uri)
        if not coincide:
            raise ValueError(f"MODELO_URI debe tener la forma models:/<nombre>@<alias>; recibido: {self.uri!r}")
        nombre, alias = coincide["nombre"], coincide["alias"]
        return nombre, alias, MlflowClient().get_model_version_by_alias(nombre, alias)

    def _cargar_mlflow(self) -> ModeloCargado:
        import mlflow.artifacts
        import mlflow.sklearn

        nombre, alias, version = self._resolver_alias()
        # Se carga por número de versión (no por alias): si el alias se mueve mientras se descarga, versión,
        # run_id y cuantiles siguen siendo coherentes entre sí.
        pipeline = mlflow.sklearn.load_model(f"models:/{nombre}/{version.version}")
        ruta_q = mlflow.artifacts.download_artifacts(run_id=version.run_id, artifact_path="cuantiles.json")
        cuantiles = json.loads(Path(ruta_q).read_text())
        return ModeloCargado(pipeline, cuantiles, nombre, str(version.version), alias, version.run_id, "mlflow",
                             datetime.now(timezone.utc))

    # ------------------------------------------------------------------ recarga en caliente
    def revisar_alias(self) -> bool:
        """Recarga si el alias apunta a otra versión (o si aún no hay modelo). Devuelve True si cargó algo."""
        if self.ruta_local:
            return False
        actual = self.cargado
        if actual is not None:
            try:
                _, _, version = self._resolver_alias()
            except Exception as e:  # MLflow inalcanzable: se sigue sirviendo el modelo que ya está en memoria
                self.ultimo_error = f"no se pudo consultar el alias: {type(e).__name__}: {e}"[:500]
                log.warning(self.ultimo_error)
                return False
            if str(version.version) == actual.version:
                self.ultimo_error = None
                return False
        return self.cargar()

    def iniciar_hilo(self) -> None:
        if self.ruta_local or self._hilo is not None:
            return
        self._hilo = threading.Thread(target=self._bucle, name="recarga-modelo", daemon=True)
        self._hilo.start()

    def _bucle(self) -> None:
        while not self._parar.wait(self.intervalo_s):
            try:
                self.revisar_alias()
            except Exception:  # el hilo nunca debe morir: la próxima vuelta reintenta
                log.exception("Falló la revisión del alias")

    def detener(self) -> None:
        self._parar.set()
        if self._hilo is not None:
            self._hilo.join(timeout=5)

    # ------------------------------------------------------------------ predicción
    def pronosticar(self, X: pd.DataFrame, dept_id: str) -> Resultado:
        """Pronóstico y cuantil de una fila. Toma una instantánea del estado: un cambio de modelo o de
        interruptor a mitad de camino no mezcla pronóstico de un modelo con cuantil de otro."""
        modelo, forzado = self.cargado, self.forzado
        if forzado or modelo is None:
            # Con modelo cargado se usan SUS cuantiles de regla (los de esa versión); sin él, la copia del repo.
            cuantiles = (modelo.cuantiles if modelo else self._cuantiles_respaldo)["regla"]
            return Resultado(float(X["ventas_28d"].iloc[0]) / 4, cuantiles[dept_id], VERSION_REGLA, None, True)
        pred = float(modelo.pipeline.predict(X)[0])
        return Resultado(pred, modelo.cuantiles["modelo"][dept_id], modelo.version, modelo.run_id, False)
