"""Respaldo (fallback): sin modelo, o con el interruptor activo, la API responde con la regla ventas_28d / 4."""
import json
import math
from datetime import datetime, timezone

import pytest

from api import modelo as modulo_modelo
from api.modelo import GestorModelo, ModeloCargado

REGLA = "regla_28d_div4"


def _cuantiles_regla() -> dict:
    return json.loads(modulo_modelo.CUANTILES_RESPALDO.read_text())["regla"]


def _comprobar_respuesta_de_regla(d, cuerpo):
    pred = cuerpo["ventas_28d"] / 4
    ss = _cuantiles_regla()[cuerpo["dept_id"]] * math.sqrt(cuerpo["escala"])
    assert d["respaldo"] is True and d["version_modelo"] == REGLA and d["run_id"] is None
    assert d["prediccion_unidades_7d"] == pytest.approx(pred)
    assert d["stock_seguridad"] == pytest.approx(ss)
    assert d["punto_reorden"] == pytest.approx(pred + ss)


def test_si_el_modelo_no_carga_se_responde_con_la_regla(fabrica_cliente, cuerpo_valido, tmp_path):
    cliente = fabrica_cliente(MODELO_RUTA_LOCAL=str(tmp_path / "no_existe"))
    r = cliente.post("/predecir", json={**cuerpo_valido, "inventario_actual": 0})
    assert r.status_code == 200, r.text
    d = r.json()
    _comprobar_respuesta_de_regla(d, cuerpo_valido)
    assert d["unidades_a_pedir"] == math.ceil(d["punto_reorden"])

    salud = cliente.get("/salud").json()
    assert salud["estado"] == "degradado" and salud["modelo_cargado"] is False and salud["modo_respaldo"] is True
    assert "el modelo no cargó" in salud["motivo_respaldo"] and salud["ultimo_error_carga"]
    assert salud["version_modelo"] == REGLA
    assert cliente.get("/modelo").json()["cargado"] is False


def test_una_prediccion_de_respaldo_queda_marcada_en_el_registro(fabrica_cliente, cuerpo_valido, tmp_path, encabezado_admin):
    cliente = fabrica_cliente(MODELO_RUTA_LOCAL=str(tmp_path / "no_existe"))
    cliente.post("/predecir", json=cuerpo_valido)
    fila = cliente.get("/registro/predicciones", headers=encabezado_admin).json()["filas"][0]
    assert fila["respaldo"] is True and fila["version_modelo"] == REGLA


def test_el_interruptor_por_endpoint_activa_y_desactiva_el_respaldo(cliente, cuerpo_valido, encabezado_admin):
    con_modelo = cliente.post("/predecir", json=cuerpo_valido).json()
    assert con_modelo["respaldo"] is False

    r = cliente.post("/admin/respaldo", json={"activo": True}, headers=encabezado_admin)
    assert r.status_code == 200 and r.json()["interruptor"] is True and r.json()["respaldo"] is True
    _comprobar_respuesta_de_regla(cliente.post("/predecir", json=cuerpo_valido).json(), cuerpo_valido)
    salud = cliente.get("/salud").json()
    assert salud["modo_respaldo"] is True and "interruptor" in salud["motivo_respaldo"]
    assert salud["modelo_cargado"] is True  # el modelo sigue en memoria, listo para volver

    r = cliente.post("/admin/respaldo", json={"activo": False}, headers=encabezado_admin)
    assert r.json()["respaldo"] is False
    despues = cliente.post("/predecir", json=cuerpo_valido).json()
    assert despues["respaldo"] is False
    assert despues["prediccion_unidades_7d"] == pytest.approx(con_modelo["prediccion_unidades_7d"])


def test_el_interruptor_valida_su_cuerpo(cliente, encabezado_admin):
    assert cliente.post("/admin/respaldo", json={"activo": "si"}, headers=encabezado_admin).status_code == 422
    assert cliente.post("/admin/respaldo", json={}, headers=encabezado_admin).status_code == 422


def test_modo_respaldo_desde_el_entorno_al_arrancar(fabrica_cliente, cuerpo_valido):
    cliente = fabrica_cliente(MODO_RESPALDO="1")
    _comprobar_respuesta_de_regla(cliente.post("/predecir", json=cuerpo_valido).json(), cuerpo_valido)


def test_al_quitar_el_interruptor_con_el_modelo_caido_se_sigue_en_respaldo(fabrica_cliente, cuerpo_valido, tmp_path, encabezado_admin):
    cliente = fabrica_cliente(MODELO_RUTA_LOCAL=str(tmp_path / "no_existe"), MODO_RESPALDO="1")
    r = cliente.post("/admin/respaldo", json={"activo": False}, headers=encabezado_admin).json()
    assert r["interruptor"] is False and r["respaldo"] is True  # sin modelo no hay nada a qué volver


def test_recargar_recupera_el_modelo_cuando_vuelve(fabrica_cliente, cuerpo_valido, tmp_path, ruta_modelo, encabezado_admin):
    cliente = fabrica_cliente(MODELO_RUTA_LOCAL=str(tmp_path / "no_existe"))
    assert cliente.post("/predecir", json=cuerpo_valido).json()["respaldo"] is True
    cliente.app.state.gestor.ruta_local = str(ruta_modelo)  # "el modelo vuelve a estar disponible"
    r = cliente.post("/admin/recargar", headers=encabezado_admin).json()
    assert r["recargado"] is True and r["respaldo"] is False
    assert cliente.post("/predecir", json=cuerpo_valido).json()["respaldo"] is False


def test_recargar_con_error_conserva_el_modelo_anterior(cliente, cuerpo_valido, encabezado_admin):
    cliente.app.state.gestor.ruta_local = "/ruta/que/no/existe"
    r = cliente.post("/admin/recargar", headers=encabezado_admin).json()
    assert r["recargado"] is False and r["error"] and r["respaldo"] is False
    assert cliente.post("/predecir", json=cuerpo_valido).json()["respaldo"] is False


# ---------------------------------------------------------------------------------------------
# Recarga en caliente por cambio de alias (con MLflow simulado: estas pruebas no usan el servidor)
# ---------------------------------------------------------------------------------------------
class _Version:
    def __init__(self, version):
        self.version, self.run_id = version, f"run-{version}"


def _gestor_simulado(monkeypatch, versiones: list):
    """Gestor cuyo alias va devolviendo las versiones de la lista y cuya carga solo anota la versión."""
    gestor = GestorModelo(uri="models:/m5-forecast-modelo@champion", intervalo_s=0.05)
    monkeypatch.setattr(gestor, "_resolver_alias", lambda: ("m5-forecast-modelo", "champion", _Version(versiones[0])))

    def cargar_falso():
        v = str(versiones[0])
        return ModeloCargado(object(), {"modelo": {}, "regla": {}}, "m5-forecast-modelo", v, "champion", f"run-{v}",
                             "mlflow", datetime.now(timezone.utc))

    monkeypatch.setattr(gestor, "_cargar_mlflow", cargar_falso)
    return gestor


def test_revisar_alias_recarga_solo_si_cambia_la_version(monkeypatch):
    versiones = [3]
    gestor = _gestor_simulado(monkeypatch, versiones)
    assert gestor.revisar_alias() is True and gestor.cargado.version == "3"  # primera carga
    assert gestor.revisar_alias() is False  # mismo alias, misma versión: no recarga
    versiones[0] = 4  # el alias se movió (se promovió otra versión)
    assert gestor.revisar_alias() is True and gestor.cargado.version == "4"
    assert gestor.cargado.run_id == "run-4"


def test_si_mlflow_cae_se_sigue_sirviendo_el_modelo_en_memoria(monkeypatch):
    gestor = _gestor_simulado(monkeypatch, [3])
    gestor.revisar_alias()

    def sin_conexion():
        raise ConnectionError("MLflow no responde")

    monkeypatch.setattr(gestor, "_resolver_alias", sin_conexion)
    assert gestor.revisar_alias() is False
    assert gestor.cargado.version == "3" and not gestor.respaldo_activo
    assert "MLflow no responde" in gestor.ultimo_error


def test_el_hilo_de_recarga_detecta_el_cambio_de_alias(monkeypatch):
    import time

    versiones = [3]
    gestor = _gestor_simulado(monkeypatch, versiones)
    gestor.cargar()
    gestor.iniciar_hilo()
    try:
        versiones[0] = 5
        limite = time.monotonic() + 5
        while gestor.cargado.version != "5" and time.monotonic() < limite:
            time.sleep(0.02)
        assert gestor.cargado.version == "5"
    finally:
        gestor.detener()


def test_uri_con_formato_invalido_se_reporta_como_error_de_carga():
    gestor = GestorModelo(uri="models:/m5-forecast-modelo/3")  # falta el @alias
    assert gestor.cargar() is False
    assert "MODELO_URI" in gestor.ultimo_error and gestor.respaldo_activo
