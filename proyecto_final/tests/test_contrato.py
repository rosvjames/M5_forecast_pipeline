"""Contrato de la API: qué acepta, qué responde y que su esquema coincide con la firma del modelo."""
import math
import types
import typing
import uuid

import pytest

from api.esquemas import DEPARTAMENTOS, TIENDAS, SolicitudPrediccion
from src.features import FEATURES

CAMPOS_RESPUESTA = {"id_prediccion", "prediccion_unidades_7d", "stock_seguridad", "punto_reorden", "decision",
                    "unidades_a_pedir", "version_modelo", "run_id", "respaldo", "latencia_ms"}
CAMPOS_DE_CONTROL = {"item_id", "escala", "inventario_actual", "lote", "origen"}
OPCIONALES_DEL_MODELO = {"ventas_91d", "ventas_ly", "precio_rel_91d"}  # nulos: el pipeline los imputa


# ---------------------------------------------------------------------------------------------
# Respuestas correctas
# ---------------------------------------------------------------------------------------------
def test_entrada_valida_responde_200_con_el_esquema_esperado(cliente, cuerpo_valido):
    r = cliente.post("/predecir", json=cuerpo_valido)
    assert r.status_code == 200, r.text
    d = r.json()
    assert set(d) == CAMPOS_RESPUESTA
    uuid.UUID(d["id_prediccion"])  # lanza ValueError si no es un UUID
    assert d["prediccion_unidades_7d"] >= 0
    assert d["stock_seguridad"] > 0
    assert d["punto_reorden"] == pytest.approx(d["prediccion_unidades_7d"] + d["stock_seguridad"])
    assert d["respaldo"] is False
    assert d["version_modelo"] == "local"  # el modelo del fixture se carga desde una carpeta
    assert d["latencia_ms"] > 0
    # Sin inventario_actual no hay cuánto pedir: la decisión es fijar el punto de reorden.
    assert d["unidades_a_pedir"] is None
    assert d["decision"] == f"fijar el punto de reorden en {math.ceil(d['punto_reorden'])} unidades"


def test_con_inventario_bajo_pide_la_diferencia_redondeada_hacia_arriba(cliente, cuerpo_valido):
    d = cliente.post("/predecir", json={**cuerpo_valido, "inventario_actual": 2.0}).json()
    esperado = math.ceil(d["punto_reorden"] - 2.0)
    assert d["unidades_a_pedir"] == esperado > 0
    assert d["decision"] == f"pedir {esperado} unidades"


def test_con_inventario_suficiente_no_pide(cliente, cuerpo_valido):
    d = cliente.post("/predecir", json={**cuerpo_valido, "inventario_actual": 100000}).json()
    assert d["unidades_a_pedir"] == 0
    assert d["decision"] == "no pedir: el inventario cubre el punto de reorden"


def test_los_opcionales_nulos_del_modelo_se_aceptan(cliente, cuerpo_valido):
    cuerpo = {**cuerpo_valido, **{c: None for c in OPCIONALES_DEL_MODELO}}
    r = cliente.post("/predecir", json=cuerpo)
    assert r.status_code == 200, r.text


def test_acepta_enteros_enviados_como_decimales_exactos(cliente, cuerpo_valido):
    # Pandas y algunas bases de datos entregan 5 como 5.0: es el mismo entero.
    r = cliente.post("/predecir", json={**cuerpo_valido, "mes": 5.0, "navidad_en_semana": 0.0, "lote": 3.0})
    assert r.status_code == 200, r.text


def test_salud_y_modelo(cliente):
    salud = cliente.get("/salud").json()
    assert salud["estado"] == "ok" and salud["modelo_cargado"] is True and salud["modo_respaldo"] is False
    assert salud["motivo_respaldo"] is None
    modelo = cliente.get("/modelo").json()
    assert modelo["cargado"] is True and modelo["origen"] == "local"
    assert {"nombre", "version", "alias", "run_id", "cargado_en"} <= set(modelo)


# ---------------------------------------------------------------------------------------------
# Entradas inválidas: 422 con un mensaje que nombra el campo
# ---------------------------------------------------------------------------------------------
def _comprobar_422(r, campo):
    assert r.status_code == 422, r.text
    cuerpo = r.json()
    assert campo in cuerpo["mensaje"], cuerpo["mensaje"]  # mensaje legible
    assert any(campo in e["loc"] for e in cuerpo["detail"])  # detalle estándar de FastAPI


@pytest.mark.parametrize("campo", ["ventas_7d", "precio", "dept_id", "store_id", "escala", "item_id", "mes"])
def test_campo_faltante(cliente, cuerpo_valido, campo):
    cuerpo = {k: v for k, v in cuerpo_valido.items() if k != campo}
    r = cliente.post("/predecir", json=cuerpo)
    _comprobar_422(r, campo)
    assert "falta" in r.json()["mensaje"]


@pytest.mark.parametrize("campo, valor", [
    ("ventas_28d", "muchas"),   # texto donde va un número
    ("precio", True),           # un booleano no es un número
    ("mes", 5.5),               # decimal donde va un entero
    ("mes", "5"),               # los números como texto se rechazan (modo estricto)
    ("dept_id", 7),             # número donde va un texto
    ("evento_cultural", None),  # nulo en un campo que no admite nulos
])
def test_tipo_incorrecto(cliente, cuerpo_valido, campo, valor):
    _comprobar_422(cliente.post("/predecir", json={**cuerpo_valido, campo: valor}), campo)


@pytest.mark.parametrize("campo, valor", [("dept_id", "TOYS_1"), ("store_id", "NY_1"), ("dept_id", "foods_3")])
def test_categoria_desconocida(cliente, cuerpo_valido, campo, valor):
    r = cliente.post("/predecir", json={**cuerpo_valido, campo: valor})
    _comprobar_422(r, campo)
    assert "no permitido" in r.json()["mensaje"]


@pytest.mark.parametrize("campo, valor", [
    ("ventas_7d", -1),
    ("ventas_91d", -0.5),
    ("precio", 0),
    ("dias_cero_28d", 1.5),
    ("dias_cero_28d", -0.1),
    ("semanas_cero_8s", 9),
    ("dias_desde_venta", 0),
    ("dias_desde_venta", 92),
    ("mes", 13),
    ("mes", 0),
    ("semana_del_anio", 54),
    ("evento_nacional", 2),
    ("navidad_en_semana", -1),
    ("n_dias_snap", 8),
    ("escala", 0),
    ("escala", -3),
    ("inventario_actual", -1),
    ("lote", -1),
])
def test_valor_fuera_de_rango(cliente, cuerpo_valido, campo, valor):
    _comprobar_422(cliente.post("/predecir", json={**cuerpo_valido, campo: valor}), campo)


def test_campo_desconocido_se_rechaza(cliente, cuerpo_valido):
    r = cliente.post("/predecir", json={**cuerpo_valido, "ventas_7dd": 3})
    _comprobar_422(r, "ventas_7dd")


def test_cuerpo_que_no_es_json(cliente):
    r = cliente.post("/predecir", content="esto no es json", headers={"Content-Type": "application/json"})
    assert r.status_code == 422
    assert "JSON" in r.json()["mensaje"]


def test_un_rechazo_no_deja_filas_en_el_registro_de_predicciones(cliente, cuerpo_valido, encabezado_admin):
    cliente.post("/predecir", json={**cuerpo_valido, "mes": 13})
    assert cliente.get("/registro/predicciones", headers=encabezado_admin).json()["n"] == 0


# ---------------------------------------------------------------------------------------------
# El esquema de Pydantic coincide con la firma del modelo
# ---------------------------------------------------------------------------------------------
def _tipo_de_firma(anotacion) -> str:
    """'double' o 'string', como los nombra MLflow, a partir de la anotación de un campo de Pydantic."""
    if typing.get_origin(anotacion) is typing.Annotated:
        return _tipo_de_firma(typing.get_args(anotacion)[0])
    if typing.get_origin(anotacion) in (typing.Union, types.UnionType):  # X | None
        tipos = {_tipo_de_firma(a) for a in typing.get_args(anotacion) if a is not type(None)}
        assert len(tipos) == 1, f"unión con tipos mezclados: {anotacion}"
        return tipos.pop()
    if typing.get_origin(anotacion) is typing.Literal:
        assert all(isinstance(v, str) for v in typing.get_args(anotacion))
        return "string"
    if anotacion in (int, float):
        return "double"  # los enteros del dominio viajan al modelo como double
    raise AssertionError(f"anotación sin equivalente en la firma: {anotacion}")


def test_el_esquema_coincide_con_la_firma_del_modelo(ruta_modelo):
    from mlflow.models import Model

    firma = Model.load(str(ruta_modelo)).signature
    en_firma = {e.name: e.type.name for e in firma.inputs.inputs}
    campos = SolicitudPrediccion.model_fields

    # Mismos nombres (salvo los campos de control, que no entran al modelo). El orden de los campos del esquema
    # no importa (la API arma el DataFrame en el orden de FEATURES), pero FEATURES sí debe ser el de la firma.
    assert set(campos) - CAMPOS_DE_CONTROL == set(en_firma)
    assert list(en_firma) == FEATURES

    # Mismos tipos.
    for nombre, tipo in en_firma.items():
        assert _tipo_de_firma(campos[nombre].annotation) == tipo, nombre

    # Solo son opcionales las features que el pipeline sabe imputar; todas las demás son obligatorias.
    opcionales = {n for n in en_firma if not campos[n].is_required()}
    assert opcionales == OPCIONALES_DEL_MODELO


def test_las_categorias_del_esquema_cubren_las_de_la_muestra(muestra):
    assert set(muestra["dept_id"]) <= set(DEPARTAMENTOS)
    assert set(muestra["store_id"]) <= set(TIENDAS)
