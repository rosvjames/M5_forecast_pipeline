"""Rutas de lectura del pedido de la semana (las usa el frontend) y el criterio de «requiere atención»."""
import pytest

from api.main import fecha_de, motivo_atencion


@pytest.mark.parametrize("inventario, pedir, anterior, esperado", [
    (0, 5, None, "agotado"),        # sin inventario y con pedido
    (0, 0, None, None),             # agotado pero no se pide: nada que revisar
    (10, 40, 15, "subio"),          # más del doble y al menos 10 unidades de cambio
    (10, 12, 5, None),              # más del doble, pero solo 7 unidades: no merece revisión
    (10, 20, 45, "bajo"),           # menos de la mitad
    (10, 30, 45, None),             # cambio moderado
    (10, 30, None, None),           # sin semana anterior
])
def test_motivo_de_atencion(inventario, pedir, anterior, esperado):
    assert motivo_atencion(inventario, pedir, anterior) == esperado


def test_fecha_del_calendario_m5():
    assert fecha_de(1) == "2011-01-29" and fecha_de(1935) == "2016-05-16"  # el lote 12 empieza un lunes


def test_el_pedido_es_la_primera_prediccion_del_lote(cliente, cuerpo_valido):
    tienda, item = cuerpo_valido["store_id"], cuerpo_valido["item_id"]
    cliente.post("/predecir", json={**cuerpo_valido, "lote": 2, "inventario_actual": 0})            # semana anterior
    primera = cliente.post("/predecir", json={**cuerpo_valido, "lote": 3, "inventario_actual": 1}).json()
    cliente.post("/predecir", json={**cuerpo_valido, "lote": 3, "inventario_actual": 500})          # recálculo del lote
    cliente.post("/predecir", json={**cuerpo_valido, "lote": None, "inventario_actual": 0})         # recálculo del frontend
    d = cliente.get("/pedidos").json()                                     # sin parámetros: último lote, primera tienda
    assert (d["lote"], d["tienda"], d["fecha"]) == (3, tienda, fecha_de(cuerpo_valido["origen"]))
    [p] = d["productos"]
    assert p["unidades_a_pedir"] == primera["unidades_a_pedir"] and p["inventario_actual"] == 1
    assert p["usd"] == pytest.approx(primera["unidades_a_pedir"] * cuerpo_valido["precio"], abs=0.01)
    assert d["unidades"] == p["unidades_a_pedir"] and d["tiendas"][0]["productos"] == 1
    assert p["pedido_anterior"] is not None

    detalle = cliente.get(f"/pedidos/{tienda}/{item}").json()
    assert detalle["unidades_a_pedir"] == p["unidades_a_pedir"]
    # Las entradas guardadas son un cuerpo válido de /predecir: el frontend las reusa para recalcular.
    assert cliente.post("/predecir", json={**detalle["entradas"], "lote": None}).status_code == 200


def test_pedidos_inexistentes_dan_404(cliente, cuerpo_valido):
    assert cliente.get("/pedidos").status_code == 404                     # registro vacío
    cliente.post("/predecir", json={**cuerpo_valido, "inventario_actual": 1})
    assert cliente.get("/pedidos", params={"tienda": "XX_9"}).status_code == 404
    assert cliente.get("/pedidos", params={"lote": 99}).status_code == 404
    assert cliente.get(f"/pedidos/{cuerpo_valido['store_id']}/NO_EXISTE").status_code == 404
