"""Métricas, métrica de negocio y piezas del pipeline."""
import numpy as np
import pandas as pd
import pytest
from sklearn.base import clone
from sklearn.dummy import DummyRegressor
from sklearn.linear_model import Ridge

from src.features import FEATURES
from src.pipeline import RecorteNoNegativo, construir_modelo, construir_regla
from src.validacion import evaluar_cv, inventario, resumir, sesgo, wape, wrmsse


def test_wrmsse_a_mano():
    y, pred = np.array([1.0, 3.0, 10.0, 10.0]), np.array([0.0, 3.0, 8.0, 14.0])
    escala, peso = np.array([1.0, 1.0, 4.0, 4.0]), np.array([1.0, 1.0, 3.0, 3.0])
    serie = np.array(["a", "a", "b", "b"])
    rmsse_a, rmsse_b = np.sqrt((1 + 0) / 2), np.sqrt((4 / 4 + 16 / 4) / 2)
    esperado = 0.25 * rmsse_a + 0.75 * rmsse_b
    assert wrmsse(y, pred, escala, peso, serie) == pytest.approx(esperado)
    assert wrmsse(y, pred, escala, 0 * peso, serie) == pytest.approx((rmsse_a + rmsse_b) / 2)


def test_wape_y_sesgo():
    y, pred = np.array([2.0, 8.0]), np.array([4.0, 5.0])
    assert wape(y, pred) == pytest.approx(0.5)
    assert sesgo(y, pred) == pytest.approx(-0.1)


def _datos_inventario(n=4000, escala_constante=True):
    rng = np.random.default_rng(0)
    escala = np.full(n, 9.0) if escala_constante else rng.uniform(1, 100, n)
    pred = rng.uniform(5, 50, n)
    y = np.maximum(pred + rng.normal(0, 1, n) * np.sqrt(escala), 0)
    return y, pred, escala, rng.uniform(1, 10, n), rng.choice(["A", "B", "C"], n)


def test_inventario_servicio_calibrado():
    r = inventario(*_datos_inventario(escala_constante=False))
    assert r["servicio"] == pytest.approx(0.95, abs=0.002)
    assert set(r["cuantiles"]) == {"A", "B", "C"}


def test_inventario_exceso_invariante_a_sumar_una_constante():
    """Con la misma escala, sumar c al pronóstico baja el stock de seguridad pero no el rop ni el exceso."""
    y, pred, escala, precio, seg = _datos_inventario()
    base = inventario(y, pred, escala, precio, seg)
    mas = inventario(y, pred + 7.0, escala, precio, seg)
    assert mas["exceso_usd"] == pytest.approx(base["exceso_usd"])
    assert mas["rop_usd"] == pytest.approx(base["rop_usd"])
    assert mas["servicio"] == pytest.approx(base["servicio"])
    assert mas["ss_usd"] < base["ss_usd"]


def test_inventario_con_cuantiles_dados():
    y, pred, escala, precio, seg = _datos_inventario()
    q = inventario(y, pred, escala, precio, seg)["cuantiles"]
    igual = inventario(y, pred, escala, precio, seg, cuantiles=q)
    assert igual["cuantiles"] == q
    cero = inventario(y, pred, escala, precio, seg, cuantiles={s: 0.0 for s in q})
    assert cero["servicio"] == pytest.approx((y <= pred).mean())
    with pytest.raises(KeyError):
        inventario(y, pred, escala, precio, seg, cuantiles={"A": 0.0, "B": 0.0})


def test_recorte_no_negativo_clone_y_parametros():
    m = RecorteNoNegativo(Ridge(alpha=2.0))
    assert clone(m).get_params()["regresor__alpha"] == 2.0
    m.set_params(regresor__alpha=5.0)
    assert m.regresor.alpha == 5.0
    X = np.arange(10, dtype=float)[:, None]
    assert (RecorteNoNegativo(Ridge()).fit(X, 5.0 - X[:, 0]).predict(X) >= 0).all()


def test_modelos_sobre_la_tabla(tabla):
    chica = tabla[tabla["origen"] < 1300]
    X, y = chica, chica["y"]  # el DataFrame trae columnas de control: el preprocesador las descarta
    for log in (False, True):
        pred = construir_modelo(Ridge(), log_objetivo=log).fit(X, y).predict(X)
        assert pred.shape == (len(X),) and (pred >= 0).all()
    np.testing.assert_allclose(construir_regla().fit(X, y).predict(X), X["ventas_28d"] / 4)


def test_evaluar_cv_y_resumir(tabla):
    resumen, oof = evaluar_cv(construir_modelo(DummyRegressor()), tabla)
    assert list(resumen["corte"]) == [0, 1, 2, 3, 4]
    assert oof["corte"].nunique() == 5 and oof["origen"].max() < 1914
    assert (resumen["filas_entrenamiento"].diff().dropna() > 0).all()  # ventana expansiva
    res = resumir(resumen)
    assert res["brecha_wrmsse"] == pytest.approx(res["cv_wrmsse_media"] - res["train_wrmsse"])
    assert res["cv_wrmsse_std"] == pytest.approx(resumen["cv_wrmsse"].std(ddof=1))
