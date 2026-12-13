"""API de predicción de demanda M5.

Ejecutar:  uvicorn api.main:app --host 0.0.0.0 --port 8000   (desde proyecto_final/)

Variables de entorno (todas se leen al arrancar):
  MODELO_URI            models:/m5-forecast-modelo@champion         modelo y alias a servir
  MODELO_RUTA_LOCAL     (vacía)                                     carpeta de un modelo exportado; sin MLflow
  MLFLOW_TRACKING_URI   (la define el entorno)                      servidor de MLflow
  INTERVALO_RECARGA_S   30                                          cada cuánto se revisa si el alias cambió
  MODO_RESPALDO         0                                           1 = arrancar respondiendo con la regla
  API_TOKEN             (sin valor: /admin y /registro rechazan todo) token del encabezado X-API-Token
  RUTA_REGISTRO         /datos/registro.sqlite                      base SQLite con predicciones y solicitudes
"""
from __future__ import annotations

import json
import logging
import math
import os
import secrets
import uuid
from collections import Counter
from contextlib import asynccontextmanager
from datetime import date, timedelta
from time import perf_counter

import pandas as pd
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from api.esquemas import RespuestaPrediccion, SolicitudPrediccion
from api.modelo import GestorModelo
from api.registro import Registro, ahora_utc
from src.features import FEATURES, FEATURES_CATEGORICAS

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("api")

URI_POR_DEFECTO = "models:/m5-forecast-modelo@champion"


def _verdadero(texto: str | None) -> bool:
    return (texto or "").strip().lower() in ("1", "true", "si", "sí", "yes")


# ---------------------------------------------------------------------------------------------
# Lógica de negocio (funciones puras, fáciles de probar)
# ---------------------------------------------------------------------------------------------
def construir_fila(datos: dict) -> pd.DataFrame:
    """DataFrame de una fila con las 26 features, en el orden y con los tipos de la firma del modelo.

    Las numéricas van como float64 (los nulos opcionales quedan NaN, que el imputador del pipeline reemplaza);
    las categóricas, como texto.
    """
    X = pd.DataFrame([{c: datos[c] for c in FEATURES}])
    numericas = [c for c in FEATURES if c not in FEATURES_CATEGORICAS]
    X[numericas] = X[numericas].astype("float64")
    return X


def decidir(punto_reorden: float, inventario_actual: float | None) -> tuple[str, int | None]:
    """Acción de negocio: (texto de la decisión, unidades a pedir o None si no se informó inventario)."""
    if inventario_actual is None:
        # El punto de reorden es una cantidad de unidades: se redondea hacia arriba (cubrir, no quedarse corto).
        return f"fijar el punto de reorden en {math.ceil(round(punto_reorden, 6))} unidades", None
    # round(..., 6) evita que 3,0000000000004 de error de coma flotante se convierta en "pedir 4".
    faltante = math.ceil(round(max(0.0, punto_reorden - inventario_actual), 6))
    if faltante == 0:
        return "no pedir: el inventario cubre el punto de reorden", 0
    return f"pedir {faltante} unidades", faltante


# Pedido de la semana (frontend): día 1 del calendario M5 y criterio de «requiere atención».
DIA_1 = date(2011, 1, 29)
CAMBIO_MINIMO = 10  # unidades: un cambio menor no merece revisión aunque el pedido se duplique


def fecha_de(d_num: int | None) -> str | None:
    return (DIA_1 + timedelta(days=d_num - 1)).isoformat() if d_num else None


def motivo_atencion(inventario: float | None, pedir: int | None, anterior: int | None) -> str | None:
    """Por qué una serie merece que el encargado la mire: agotada, o pedido doble o la mitad que la semana pasada."""
    if inventario == 0 and pedir:
        return "agotado"
    if anterior is not None and pedir is not None and abs(pedir - anterior) >= CAMBIO_MINIMO:
        if pedir >= 2 * anterior:
            return "subio"
        if 2 * pedir <= anterior:
            return "bajo"
    return None


def resumir_pedido(fila: dict, anterior: int | None) -> dict:
    """Fila del registro → producto del pedido, con su valor en USD y el motivo para revisarlo."""
    e, pedir = fila["entradas"], fila["unidades_a_pedir"]
    precio = e.get("precio")
    return {"item_id": fila["item_id"], "dept_id": fila["dept_id"], "inventario_actual": e.get("inventario_actual"),
            "ventas_7d": e.get("ventas_7d"), "prediccion": fila["prediccion"], "stock_seguridad": fila["stock_seguridad"],
            "punto_reorden": fila["punto_reorden"], "unidades_a_pedir": pedir, "precio": precio,
            "usd": round(pedir * precio, 2) if pedir is not None and precio is not None else None,
            "pedido_anterior": anterior, "atencion": motivo_atencion(e.get("inventario_actual"), pedir, anterior),
            "version_modelo": fila["version_modelo"], "respaldo": fila["respaldo"]}


# ---------------------------------------------------------------------------------------------
# Mensajes de error de validación en español
# ---------------------------------------------------------------------------------------------
def _mensaje_error(err: dict) -> str:
    campo = ".".join(str(p) for p in err["loc"] if p != "body")
    ctx, recibido = err.get("ctx", {}), err.get("input")
    plantillas = {
        "missing": f"falta el campo obligatorio '{campo}'",
        "extra_forbidden": f"el campo '{campo}' no está permitido",
        "greater_than_equal": f"'{campo}' debe ser mayor o igual a {ctx.get('ge')} (recibido: {recibido!r})",
        "greater_than": f"'{campo}' debe ser mayor que {ctx.get('gt')} (recibido: {recibido!r})",
        "less_than_equal": f"'{campo}' debe ser menor o igual a {ctx.get('le')} (recibido: {recibido!r})",
        "less_than": f"'{campo}' debe ser menor que {ctx.get('lt')} (recibido: {recibido!r})",
        "literal_error": f"'{campo}' tiene un valor no permitido (recibido: {recibido!r}); opciones: {str(ctx.get('expected')).replace(' or ', ' o ')}",
        "finite_number": f"'{campo}' debe ser un número finito (recibido: {recibido!r})",
        "string_too_short": f"'{campo}' no puede estar vacío",
        "string_too_long": f"'{campo}' es demasiado largo (máximo {ctx.get('max_length')} caracteres)",
        "json_invalid": "el cuerpo de la solicitud no es un JSON válido",
        "model_attributes_type": "el cuerpo de la solicitud debe ser un objeto JSON",
    }
    if err["type"] in plantillas:
        return plantillas[err["type"]]
    esperado = {"float_type": "un número decimal", "int_type": "un número entero", "string_type": "un texto",
                "bool_type": "verdadero o falso", "int_from_float": "un número entero", "int_parsing": "un número entero",
                "float_parsing": "un número decimal"}.get(err["type"])
    if esperado:
        return f"'{campo}' tiene un tipo incorrecto: se esperaba {esperado} (recibido: {recibido!r})"
    return f"'{campo}': {err['msg']}"


# ---------------------------------------------------------------------------------------------
# Aplicación
# ---------------------------------------------------------------------------------------------
class CuerpoRespaldo(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    activo: bool


def exigir_token(x_api_token: str | None = Header(None)) -> None:
    """Protege /admin y /registro. Sin API_TOKEN definida en el servidor se rechaza todo (no hay clave por defecto)."""
    esperado = os.environ.get("API_TOKEN", "")
    if not esperado:
        raise HTTPException(403, "Ruta deshabilitada: el servidor no tiene API_TOKEN definida.")
    if x_api_token is None or not secrets.compare_digest(x_api_token.encode(), esperado.encode()):
        raise HTTPException(401, "Token inválido o ausente: envíe el encabezado X-API-Token.")


def crear_app() -> FastAPI:
    @asynccontextmanager
    async def ciclo_de_vida(app: FastAPI):
        # La configuración se lee aquí (no al importar el módulo) para que cada arranque —y cada prueba— use su entorno.
        gestor = GestorModelo(
            uri=os.environ.get("MODELO_URI", URI_POR_DEFECTO),
            ruta_local=os.environ.get("MODELO_RUTA_LOCAL") or None,
            intervalo_s=float(os.environ.get("INTERVALO_RECARGA_S", "30")),
            modo_respaldo=_verdadero(os.environ.get("MODO_RESPALDO")),
            ruta_cuantiles=os.environ.get("CUANTILES_RUTA") or None)
        app.state.gestor = gestor
        app.state.registro = None
        app.state.error_registro = None
        try:
            app.state.registro = Registro(os.environ.get("RUTA_REGISTRO", "/datos/registro.sqlite"))
        except Exception as e:  # sin registro se sigue prediciendo, pero /salud lo informa
            app.state.error_registro = f"{type(e).__name__}: {e}"
            log.error("No se pudo abrir el registro: %s", app.state.error_registro)
        gestor.cargar()  # si falla, el servicio arranca en respaldo; el hilo reintenta
        gestor.iniciar_hilo()
        yield
        gestor.detener()
        if app.state.registro:
            app.state.registro.cerrar()

    app = FastAPI(title="API de predicción de demanda M5", version="1.0.0", lifespan=ciclo_de_vida,
                  description="Pronóstico de unidades a 7 días por serie y punto de reorden con stock de seguridad.")

    # ---------------------------------------------------------------- middleware y errores
    @app.middleware("http")
    async def registrar_solicitud(request: Request, call_next):
        """Guarda ruta, método, estado y latencia de TODA solicitud, incluidas las 4xx y 5xx."""
        t0 = perf_counter()
        try:
            respuesta = await call_next(request)
            status = respuesta.status_code
        except Exception:
            log.exception("Error no controlado en %s %s", request.method, request.url.path)
            respuesta = JSONResponse({"detail": "Error interno del servidor."}, status_code=500)
            status = 500
        registro = getattr(request.app.state, "registro", None)
        if registro is not None:
            try:
                ruta = getattr(request.scope.get("route"), "path", None) or request.url.path  # plantilla si existe
                registro.guardar_solicitud(ruta, request.method, status, round((perf_counter() - t0) * 1000, 3))
            except Exception:
                log.exception("No se pudo registrar la solicitud")
        return respuesta

    @app.exception_handler(RequestValidationError)
    async def error_de_validacion(request: Request, exc: RequestValidationError):
        errores = json.loads(json.dumps(exc.errors(), default=str))  # ctx puede traer objetos no serializables
        for e in errores:
            e.pop("url", None)
            if isinstance(e.get("input"), dict):  # error de nivel cuerpo (p. ej. campo faltante): no repetir toda la solicitud
                e.pop("input")
        mensaje = "; ".join(_mensaje_error(e) for e in errores)
        return JSONResponse({"mensaje": f"Solicitud inválida: {mensaje}", "detail": errores}, status_code=422)

    # ---------------------------------------------------------------- estado del servicio
    @app.get("/salud")
    def salud(request: Request):
        g: GestorModelo = request.app.state.gestor
        cargado = g.cargado
        return {"estado": "degradado" if g.respaldo_activo else "ok",
                "modelo_cargado": cargado is not None,
                "modo_respaldo": g.respaldo_activo,
                "motivo_respaldo": g.motivo_respaldo,
                "version_modelo": "regla_28d_div4" if g.respaldo_activo else cargado.version,
                "ultimo_error_carga": g.ultimo_error,
                "registro_disponible": request.app.state.registro is not None,
                "error_registro": request.app.state.error_registro,
                "hora_servidor": ahora_utc()}

    @app.get("/modelo")
    def modelo(request: Request):
        g: GestorModelo = request.app.state.gestor
        c = g.cargado
        return {"cargado": c is not None,
                "nombre": c.nombre if c else None,
                "version": c.version if c else None,
                "alias": c.alias if c else None,
                "run_id": c.run_id if c else None,
                "origen": c.origen if c else None,
                "cargado_en": c.cargado_en.isoformat(timespec="seconds") if c else None,
                "uri_configurada": g.ruta_local or g.uri,
                "respaldo": g.respaldo_activo}

    # ---------------------------------------------------------------- predicción
    @app.post("/predecir", response_model=RespuestaPrediccion)
    def predecir(solicitud: SolicitudPrediccion, request: Request):
        t0 = perf_counter()
        g: GestorModelo = request.app.state.gestor
        datos = solicitud.model_dump()
        r = g.pronosticar(construir_fila(datos), solicitud.dept_id)

        # Punto de reorden = pronóstico + q_dept · sqrt(escala): la acción de negocio del PSet 1.
        stock_seguridad = r.cuantil * math.sqrt(solicitud.escala)
        punto_reorden = r.prediccion + stock_seguridad
        decision, a_pedir = decidir(punto_reorden, solicitud.inventario_actual)
        respuesta = RespuestaPrediccion(
            id_prediccion=str(uuid.uuid4()), prediccion_unidades_7d=r.prediccion, stock_seguridad=stock_seguridad,
            punto_reorden=punto_reorden, decision=decision, unidades_a_pedir=a_pedir, version_modelo=r.version,
            run_id=r.run_id, respaldo=r.respaldo, latencia_ms=round((perf_counter() - t0) * 1000, 3))

        registro: Registro | None = request.app.state.registro
        if registro is not None:
            try:
                registro.guardar_prediccion({
                    "id": respuesta.id_prediccion, "ts": ahora_utc(), "item_id": solicitud.item_id,
                    "store_id": solicitud.store_id, "dept_id": solicitud.dept_id, "lote": solicitud.lote,
                    "origen": solicitud.origen, "entradas": datos, "prediccion": respuesta.prediccion_unidades_7d,
                    "stock_seguridad": stock_seguridad, "punto_reorden": punto_reorden, "decision": decision,
                    "unidades_a_pedir": a_pedir, "version_modelo": r.version, "run_id": r.run_id,
                    "respaldo": r.respaldo, "latencia_ms": respuesta.latencia_ms})
            except Exception:  # la predicción ya está calculada: se entrega y se deja constancia del fallo
                log.exception("No se pudo registrar la predicción %s", respuesta.id_prediccion)
        return respuesta

    # ---------------------------------------------------------------- administración (con token)
    @app.post("/admin/recargar", dependencies=[Depends(exigir_token)])
    def recargar(request: Request):
        """Fuerza la carga del modelo según el alias actual, sin esperar al hilo de revisión."""
        g: GestorModelo = request.app.state.gestor
        ok = g.cargar()
        c = g.cargado
        return {"recargado": ok, "version": c.version if c else None, "run_id": c.run_id if c else None,
                "error": g.ultimo_error, "respaldo": g.respaldo_activo}

    @app.post("/admin/respaldo", dependencies=[Depends(exigir_token)])
    def cambiar_respaldo(cuerpo: CuerpoRespaldo, request: Request):
        g: GestorModelo = request.app.state.gestor
        g.forzado = cuerpo.activo
        log.warning("Interruptor de respaldo %s", "ACTIVADO" if cuerpo.activo else "desactivado")
        return {"interruptor": g.forzado, "respaldo": g.respaldo_activo, "motivo_respaldo": g.motivo_respaldo}

    # ---------------------------------------------------------------- pedido de la semana (lectura, para el frontend)
    def _registro(request: Request) -> Registro:
        registro: Registro | None = request.app.state.registro
        if registro is None:
            raise HTTPException(503, f"El registro no está disponible: {request.app.state.error_registro}")
        return registro

    def _lote(registro: Registro, lote: int | None) -> int:
        if lote is not None:
            return lote
        ultimo = registro.ultimo_lote()
        if ultimo is None:
            raise HTTPException(404, "Todavía no hay pedidos registrados.")
        return ultimo["lote"]

    @app.get("/pedidos")
    def pedidos(request: Request, tienda: str | None = Query(None, min_length=1, max_length=16),
                lote: int | None = Query(None, ge=0)):
        """Pedido de una tienda en un lote (por defecto, el último), de mayor a menor valor, y el total por tienda."""
        registro = _registro(request)
        lote = _lote(registro, lote)
        todas = registro.pedido(lote)
        if not todas:
            raise HTTPException(404, f"No hay pedidos del lote {lote}.")
        tiendas: dict[str, dict] = {}
        for f in todas:
            t = tiendas.setdefault(f["store_id"], {"store_id": f["store_id"], "productos": 0, "unidades": 0, "usd": 0.0})
            t["productos"] += 1
            t["unidades"] += f["unidades_a_pedir"] or 0
            t["usd"] += (f["unidades_a_pedir"] or 0) * (f["entradas"].get("precio") or 0)
        tienda = tienda or min(tiendas)
        if tienda not in tiendas:
            raise HTTPException(404, f"La tienda {tienda} no tiene pedido en el lote {lote}.")
        anteriores = {f["item_id"]: f["unidades_a_pedir"] for f in registro.pedido(lote - 1, tienda)}
        filas = [f for f in todas if f["store_id"] == tienda]
        productos = sorted((resumir_pedido(f, anteriores.get(f["item_id"])) for f in filas),
                           key=lambda p: (-(p["usd"] or 0), p["item_id"]))
        return {"lote": lote, "origen": filas[0]["origen"], "fecha": fecha_de(filas[0]["origen"]), "tienda": tienda,
                "version_modelo": Counter(f["version_modelo"] for f in filas).most_common(1)[0][0],
                "unidades": tiendas[tienda]["unidades"], "usd": round(tiendas[tienda]["usd"], 2),
                "tiendas": [{**t, "usd": round(t["usd"], 2)} for _, t in sorted(tiendas.items())],
                "productos": productos}

    @app.get("/pedidos/{tienda}/{item_id}")
    def pedido_producto(request: Request, tienda: str, item_id: str, lote: int | None = Query(None, ge=0)):
        """Un producto del pedido, con las entradas con que se calculó (el frontend las reusa para recalcular)."""
        registro = _registro(request)
        lote = _lote(registro, lote)
        filas = registro.pedido(lote, tienda, item_id)
        if not filas:
            raise HTTPException(404, f"{item_id} no está en el pedido de {tienda} del lote {lote}.")
        anterior = registro.pedido(lote - 1, tienda, item_id)
        f = filas[0]
        return {**resumir_pedido(f, anterior[0]["unidades_a_pedir"] if anterior else None),
                "lote": lote, "origen": f["origen"], "fecha": fecha_de(f["origen"]), "tienda": tienda,
                "entradas": f["entradas"]}

    # ---------------------------------------------------------------- lectura incremental del registro (con token)
    def _leer(request: Request, tabla: str, desde_seq: int, limite: int):
        registro: Registro | None = request.app.state.registro
        if registro is None:
            raise HTTPException(503, f"El registro no está disponible: {request.app.state.error_registro}")
        filas = registro.leer(tabla, desde_seq, limite)
        return {"n": len(filas), "ultimo_seq": filas[-1]["seq"] if filas else desde_seq, "filas": filas}

    @app.get("/registro/predicciones", dependencies=[Depends(exigir_token)])
    def registro_predicciones(request: Request, desde_seq: int = Query(0, ge=0), limite: int = Query(1000, ge=1, le=10000)):
        return _leer(request, "predicciones", desde_seq, limite)

    @app.get("/registro/solicitudes", dependencies=[Depends(exigir_token)])
    def registro_solicitudes(request: Request, desde_seq: int = Query(0, ge=0), limite: int = Query(1000, ge=1, le=10000)):
        return _leer(request, "solicitudes", desde_seq, limite)

    return app


app = crear_app()
