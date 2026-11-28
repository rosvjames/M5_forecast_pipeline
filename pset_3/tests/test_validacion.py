"""Métricas, métrica de negocio y piezas del pipeline."""
import numpy as np
import pandas as pd
import pytest
from sklearn.base import clone
from sklearn.dummy import DummyRegressor
from sklearn.linear_model import Ridge

from src.features import FEATURES, FEATURES_NUMERICAS_SESGADAS
from src.pipeline import RecorteNoNegativo, construir_modelo, construir_preprocesador, construir_regla
from src.validacion import CortesTemporales, evaluar_cv, inventario, mae, metricas, resumir, sesgo, wape, wrmsse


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


def test_metricas_publica_agrupa_las_cuatro():
    sub = pd.DataFrame({"item_id": ["a", "a", "b", "b"], "store_id": ["s"] * 4, "y": [1.0, 3.0, 10.0, 10.0],
                        "_escala": [1.0, 1.0, 4.0, 4.0], "_peso": [1.0, 1.0, 3.0, 3.0]})
    pred = np.array([0.0, 3.0, 8.0, 14.0])
    m = metricas(sub, pred)
    assert set(m) == {"wrmsse", "wape", "sesgo", "mae"}
    assert m["wrmsse"] == pytest.approx(wrmsse(sub["y"], pred, sub["_escala"], sub["_peso"], sub["item_id"] + "|" + sub["store_id"]))
    assert m["wape"] == pytest.approx(wape(sub["y"], pred)) and m["sesgo"] == pytest.approx(sesgo(sub["y"], pred))
    assert m["mae"] == pytest.approx(mae(sub["y"], pred))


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


def test_log_features_false_no_aplica_log(tabla):
    chica = tabla[tabla["origen"] < 1300].dropna(subset=FEATURES_NUMERICAS_SESGADAS)
    sin = construir_preprocesador(log_features=False).fit(chica)
    con = construir_preprocesador(log_features=True).fit(chica)
    assert list(sin.get_feature_names_out()) == list(con.get_feature_names_out())
    cols = list(sin.get_feature_names_out())
    i = cols.index("sesgadas__ventas_28d")
    x = chica["ventas_28d"].to_numpy()
    np.testing.assert_allclose(sin.transform(chica)[:, i], (x - x.mean()) / x.std())
    lx = np.log1p(x)
    np.testing.assert_allclose(con.transform(chica)[:, i], (lx - lx.mean()) / lx.std())
    assert "log" not in sin.named_transformers_["sesgadas"].named_steps
    for log in (True, False):
        prep = construir_modelo(Ridge(), log_features=log).named_steps["prep"]
        pasos = next(t for n, t, _ in prep.transformers if n == "sesgadas").named_steps
        assert ("log" in pasos) is log


def test_indicadores_de_nulo(tabla):
    chica = tabla[tabla["origen"] < 1300]
    prep = construir_preprocesador().fit(chica)
    nombres = list(prep.get_feature_names_out())
    # un indicador por cada feature numérica con nulos al ajustar, y solo esas
    esperados = {f"{g}__missingindicator_{c}" for g, c in [("sesgadas", "ventas_91d"), ("sesgadas", "ventas_ly"),
                                                             ("otras", "precio_rel_91d")]}
    assert {n for n in nombres if "missingindicator" in n} == esperados
    assert chica["ventas_ly"].isna().any()
    ind = nombres.index("sesgadas__missingindicator_ventas_ly")
    # (a) columna con indicador que no trae nulos al predecir: el indicador es constante, no hay error
    sin_nulos = chica.dropna(subset=["ventas_ly"])
    z = prep.transform(sin_nulos)
    assert z.shape[1] == len(nombres) and np.isfinite(z).all() and np.unique(z[:, ind]).size == 1
    # el indicador marca exactamente las filas con nulo
    z = prep.transform(chica)
    assert np.array_equal(z[:, ind] > z[:, ind].min(), chica["ventas_ly"].isna().to_numpy())
    # (b) columna sin indicador que trae nulos al predecir: se imputa con la mediana del ajuste, mismas columnas
    prep2 = construir_preprocesador().fit(chica.dropna(subset=["ventas_ly"]))
    assert not any("missingindicator_ventas_ly" in n for n in prep2.get_feature_names_out())
    z2 = prep2.transform(chica)
    assert z2.shape[1] == len(prep2.get_feature_names_out()) and np.isfinite(z2).all()
    # el modelo completo también funciona en ambos casos
    for ajuste, nuevo in [(chica, sin_nulos), (sin_nulos, chica)]:
        pred = construir_modelo(Ridge()).fit(ajuste, ajuste["y"]).predict(nuevo)
        assert pred.shape == (len(nuevo),) and np.isfinite(pred).all()


def test_evaluar_predicciones_con_la_regla_igual_a_evaluar_cv(tabla):
    from src.validacion import evaluar_predicciones

    res_cv, oof_cv = evaluar_cv(construir_regla(), tabla)
    res, oof = evaluar_predicciones(tabla, tabla["ventas_28d"] / 4)
    sin_tiempo = [c for c in res_cv.columns if not c.startswith("segundos")]
    pd.testing.assert_frame_equal(res[sin_tiempo], res_cv[sin_tiempo], check_exact=True)
    assert (res["segundos_ajuste"] == 0).all()
    pd.testing.assert_frame_equal(oof, oof_cv, check_exact=True)


def test_evaluar_predicciones_exige_indice_y_sin_nulos(tabla):
    from src.validacion import evaluar_predicciones

    pred = tabla["ventas_28d"] / 4
    with pytest.raises(ValueError, match="índice"):
        evaluar_predicciones(tabla, pred.reset_index(drop=True).iloc[::-1])
    con_nulo = pred.copy()
    con_nulo.iloc[0] = np.nan  # la primera fila (origen más antiguo) está en el entrenamiento del primer corte
    with pytest.raises(ValueError, match="nulos"):
        evaluar_predicciones(tabla, con_nulo)


def _subconjunto(tabla, n=8):
    """Pronóstico de la regla solo en `n` filas de validación por corte; el resto, nulo."""
    pred = pd.Series(np.nan, index=tabla.index)
    base = tabla["ventas_28d"] / 4
    for _, val in CortesTemporales().split(tabla):
        pred.iloc[val[:n]] = base.iloc[val[:n]]
    return pred


def test_evaluar_predicciones_solo_validacion_deja_train_en_nan(tabla):
    from src.validacion import evaluar_predicciones

    res_cv, _ = evaluar_cv(construir_regla(), tabla)
    res, oof = evaluar_predicciones(tabla, tabla["ventas_28d"] / 4, solo_validacion=True)
    assert res[[f"train_{n}" for n in ["wrmsse", "wape", "sesgo", "mae"]]].isna().all().all()
    cv = [c for c in res_cv.columns if c.startswith("cv_")]  # la validación no cambia
    pd.testing.assert_frame_equal(res[cv], res_cv[cv], check_exact=True)
    assert np.isnan(resumir(res)["train_wrmsse"]) and np.isnan(resumir(res)["brecha_wrmsse"])


def test_evaluar_predicciones_subconjunto_de_filas(tabla):
    from src.validacion import evaluar_predicciones

    pred = _subconjunto(tabla)
    res, oof = evaluar_predicciones(tabla, pred, solo_validacion=True)
    assert (res["filas_validacion"] == 8).all() and len(oof) == 8 * len(res)
    assert not oof["pred"].isna().any()
    # sin solo_validacion, los nulos siguen siendo un error
    with pytest.raises(ValueError, match="nulos"):
        evaluar_predicciones(tabla, pred)
    # un corte sin ninguna fila pronosticada también lo es
    pred.iloc[CortesTemporales().split(tabla).__next__()[1]] = np.nan
    with pytest.raises(ValueError, match="ninguna fila"):
        evaluar_predicciones(tabla, pred, solo_validacion=True)


def test_evaluar_predicciones_segmento_global(tabla):
    from src.validacion import evaluar_predicciones

    pred = tabla["ventas_28d"] / 4
    por_dept, _ = evaluar_predicciones(tabla, pred, solo_validacion=True)  # segmento por defecto: dept_id
    glob, _ = evaluar_predicciones(tabla, pred, solo_validacion=True, segmento=None)
    # métricas de pronóstico iguales; la de negocio cambia porque el cuantil se calibra con todas las filas juntas
    pd.testing.assert_series_equal(glob["cv_wrmsse"], por_dept["cv_wrmsse"], check_exact=True)
    assert not np.allclose(glob["cv_exceso_usd"], por_dept["cv_exceso_usd"])
    # a mano para el primer corte: un solo cuantil sobre todas las filas de validación
    _, val = next(CortesTemporales().split(tabla))
    v = tabla.iloc[val]
    esperado = inventario(v["y"], pred.iloc[val], v["_escala"], v["precio"], np.zeros(len(v)))
    assert glob["cv_exceso_usd"].iloc[0] == pytest.approx(esperado["exceso_usd"])
    # y por una columna distinta
    por_cat, _ = evaluar_predicciones(tabla, pred, solo_validacion=True, segmento="cat_id")
    assert por_cat["cv_exceso_usd"].notna().all()
