"""Pruebas de comportamiento de negocio: lo que un analista de inventario esperaría del modelo y de la decisión.

Cada expectativa se midió primero sobre el modelo real (versión 3) y la muestra fija de 500 filas; solo se
escribió como prueba lo que de verdad se cumple. Lo que se midió y NO se cumple, y por eso no es prueba:
  - Monotonía fila por fila en las ventas: al subir las ventas ×1,5 baja el pronóstico en 2–3 % de las filas
    (con solo ventas_28d ×1,5, en 2,2 %; con solo ventas_7d, en 2,4 %). El árbol no es monótono: por eso las
    expectativas sobre ventas, precio y SNAP se exigen sobre el agregado, no sobre cada fila.
  - Precio fila por fila: con precio ×1,5 solo baja el pronóstico en ~66 % de las filas.
Mediciones sobre la muestra (suma del pronóstico frente a la base de 9.450 unidades):
  ventas recientes ×1,5 → +45 %; sin ventas en 28 días → −75 %; Navidad → −8 %; precio ×1,5 → −3 %;
  7 días SNAP en FOODS → +5 %.
"""
import numpy as np
import pytest

from src.features import FEATURES
from src.validacion import wrmsse

COLUMNAS_DE_VENTAS = ["ventas_7d", "ventas_14d", "ventas_28d", "ventas_56d", "ventas_91d", "ventas_ly", "desv_8s", "max_8s"]


@pytest.fixture
def base(modelo, muestra):
    X = muestra[FEATURES].copy()
    return X, modelo.predict(X)


# ---------------------------------------------------------------------------------------------
# Comportamiento del pronóstico
# ---------------------------------------------------------------------------------------------
def test_el_pronostico_nunca_es_negativo(base):
    assert (base[1] >= 0).all()


def test_subir_todas_las_ventas_recientes_no_baja_el_pronostico_agregado(modelo, base):
    X, pred = base
    X2 = X.copy()
    X2[COLUMNAS_DE_VENTAS] = X2[COLUMNAS_DE_VENTAS] * 1.5
    assert modelo.predict(X2).sum() >= pred.sum()


def test_una_serie_sin_ventas_en_28_dias_pronostica_poco(modelo, base):
    X, pred = base
    X2 = X.copy()
    X2[["ventas_7d", "ventas_14d", "ventas_28d", "desv_8s"]] = 0.0
    X2["dias_cero_28d"] = 1.0
    X2["dias_desde_venta"] = np.maximum(X2["dias_desde_venta"], 29)
    X2["semanas_cero_8s"] = np.maximum(X2["semanas_cero_8s"], 4)
    X2["tendencia"] = 1.0  # (0 + 1) / (0 / 4 + 1)
    sin_ventas = modelo.predict(X2)
    assert sin_ventas.sum() < 0.5 * pred.sum()  # medido: 25 %
    assert np.median(sin_ventas) < 0.5 * np.median(pred)  # medido: mediana 2,4 frente a 10,5 unidades


def test_la_semana_de_navidad_pronostica_menos(modelo, base):
    # Las tiendas cierran el 25 de diciembre: la semana que lo incluye vende menos.
    X, pred = base
    X2 = X.copy()
    X2["navidad_en_semana"] = 1.0
    navidad = modelo.predict(X2)
    assert navidad.sum() < pred.sum()
    assert (navidad < pred).mean() > 0.9  # medido: 99 % de las filas bajan


def test_un_precio_mayor_no_sube_el_pronostico_agregado(modelo, base):
    # Efecto modesto (−3 % con precio ×1,5; solo ~65 % de las filas bajan), por eso solo se exige el agregado.
    X, pred = base
    X2 = X.copy()
    X2["precio"] = X2["precio"] * 1.5
    X2["precio_rel_91d"] = X2["precio_rel_91d"] * 1.5
    assert modelo.predict(X2).sum() < pred.sum()


def test_mas_dias_snap_no_bajan_el_pronostico_de_alimentos(modelo, muestra, base):
    X, pred = base
    foods = muestra["dept_id"].str.startswith("FOODS").to_numpy()
    X2 = X.copy()
    X2["n_dias_snap"] = 7.0
    X2["snap_foods"] = np.where(foods, 7.0, 0.0)
    assert modelo.predict(X2)[foods].sum() >= pred[foods].sum()


def test_el_modelo_no_es_peor_que_la_regla_actual(base, muestra):
    # La regla de negocio vigente es ventas_28d / 4; el modelo debe mejorarla en la métrica del proyecto.
    _, pred = base
    serie = muestra["item_id"] + "|" + muestra["store_id"]
    modelo_ = wrmsse(muestra["y"], pred, muestra["_escala"], muestra["_peso"], serie)
    regla = wrmsse(muestra["y"], muestra["ventas_28d"] / 4, muestra["_escala"], muestra["_peso"], serie)
    assert modelo_ < regla  # medido: 0,643 frente a 0,730


# ---------------------------------------------------------------------------------------------
# Comportamiento de la decisión (a través de la API)
# ---------------------------------------------------------------------------------------------
def test_el_punto_de_reorden_nunca_es_menor_que_el_pronostico(cliente, muestra, fila_a_cuerpo):
    for _, fila in muestra.iloc[::10].iterrows():  # 50 filas repartidas por la muestra
        d = cliente.post("/predecir", json=fila_a_cuerpo(fila)).json()
        assert d["punto_reorden"] >= d["prediccion_unidades_7d"]
        assert d["stock_seguridad"] >= 0


def test_mas_inventario_nunca_pide_mas_unidades(cliente, muestra, fila_a_cuerpo):
    inventarios = [0, 1, 5, 20, 100, 1000]
    for _, fila in muestra.iloc[::25].iterrows():  # 20 series
        pedidos = [cliente.post("/predecir", json=fila_a_cuerpo(fila, inventario_actual=inv)).json()["unidades_a_pedir"]
                   for inv in inventarios]
        assert pedidos == sorted(pedidos, reverse=True), (fila["item_id"], pedidos)
        assert pedidos[-1] == 0  # con 1000 unidades ninguna de estas series necesita pedir


def test_una_escala_mayor_da_mas_stock_de_seguridad(cliente, cuerpo_valido):
    # La escala mide la volatilidad de la serie: más volatilidad, más colchón (q · sqrt(escala)).
    ss = [cliente.post("/predecir", json={**cuerpo_valido, "escala": e}).json()["stock_seguridad"] for e in (1, 4, 100)]
    assert ss[0] < ss[1] < ss[2]
    assert ss[1] == pytest.approx(2 * ss[0]) and ss[2] == pytest.approx(10 * ss[0])
