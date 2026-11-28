"""Las features vectorizadas coinciden con un cálculo directo, fila por fila, sobre el diario."""
from types import SimpleNamespace

import numpy as np

from src import config
from src.features import CATALOGO, FEATURES, construir_tabla_semanal, origenes_rejilla


def _directo(diario, r):
    """Features y control de una fila, con bucles sobre los días de la serie (sin matrices)."""
    s = diario[(diario["item_id"] == r.item_id) & (diario["store_id"] == r.store_id)].set_index("d_num")
    o = r.origen
    lanza = s.index[~s["is_pre_launch"]].min()
    u = s["units"]

    def semana(ini):  # total de la semana [ini, ini+6]; NaN si empieza antes del lanzamiento
        return u.loc[ini:ini + 6].sum() if ini >= lanza else np.nan

    def ventana(k):
        return np.array([semana(o - 7 * i) for i in range(1, k + 1)])

    historia = [o - 7 * i for i in range(1, 300) if o - 7 * i >= lanza and o - 7 * i >= 3]
    totales = [semana(i) for i in sorted(historia)]
    sc = {"ventas_7d": ventana(1).sum(), "ventas_14d": ventana(2).sum(), "ventas_28d": ventana(4).sum(),
          "ventas_56d": ventana(8).sum(), "ventas_91d": ventana(13).sum(), "ventas_ly": semana(o - 364),
          "desv_8s": ventana(8).std(), "max_8s": ventana(8).max(), "semanas_cero_8s": (ventana(8) == 0).sum(),
          "dias_cero_28d": (u.loc[o - 28:o - 1] == 0).mean() if o - 28 >= lanza else np.nan}
    ventas = u.loc[lanza:o - 1]
    ultima = ventas.index[ventas > 0].max() if (ventas > 0).any() else lanza - 1
    sc["dias_desde_venta"] = min(o - ultima, 91)
    sc["tendencia"] = (sc["ventas_7d"] + 1) / (sc["ventas_28d"] / 4 + 1)
    sc["precio"] = s.loc[o - 1, "sell_price"]
    sc["precio_rel_91d"] = sc["precio"] / s.loc[o - 91:o - 1, "sell_price"].mean() if o - 91 >= lanza else np.nan
    sem = s.loc[o:o + 6]
    sc["n_dias_evento"] = sem["is_event_day"].sum()
    for nombre, tipo in [("evento_cultural", "Cultural"), ("evento_nacional", "National"),
                         ("evento_religioso", "Religious"), ("evento_deportivo", "Sporting")]:
        sc[nombre] = float(((sem["event_type_1"] == tipo) | (sem["event_type_2"] == tipo)).any())
    sc["n_dias_snap"] = sem["is_snap"].sum()
    sc["snap_foods"] = sc["n_dias_snap"] if s["cat_id"].iloc[0] == "FOODS" else 0.0
    sc["navidad_en_semana"] = float(sem["is_christmas_closed"].any())
    sc["mes"] = s.loc[o, "month"]
    sc["semana_del_anio"] = s.loc[o, "wm_week_of_year"]
    sc["_semanas_historia"] = len(historia)
    sc["_peso"] = s.loc[o - 28:o - 1, "revenue"].sum()
    dif2 = np.diff(totales) ** 2
    sc["_escala"] = max(dif2.mean(), 1.0)
    sc["y"] = sem["units"].sum()
    return sc


def test_features_coinciden_con_calculo_directo(diario, tabla):
    # sobre todo filas con historia corta (ventanas con NaN) y las de calendario especial
    corta = tabla[(tabla["_semanas_historia"] < 20)]
    resto = tabla.sample(120, random_state=3)
    muestra = corta.sample(min(len(corta), 80), random_state=3)
    for fila in muestra.to_dict("records") + resto.to_dict("records"):
        r = SimpleNamespace(**fila)
        esperado = _directo(diario, r)
        for nombre, valor in esperado.items():
            np.testing.assert_allclose(getattr(r, nombre), valor, rtol=1e-9, equal_nan=True,
                                       err_msg=f"{nombre} en {r.item_id} {r.store_id} origen {r.origen}")


def test_estructura_de_la_tabla(tabla):
    assert set(tabla["origen"]) <= set(origenes_rejilla().tolist())
    assert tabla["origen"].min() == config.D_ENTRENA_INI and tabla["origen"].max() == 1935
    assert (tabla["_semanas_historia"] >= config.MIN_SEMANAS_HISTORIA).all()
    assert (tabla["_escala"] >= 1.0).all()
    assert not tabla.duplicated(["item_id", "store_id", "origen"]).any()
    numericas = [c for c in FEATURES if c not in ("dept_id", "store_id")]
    assert all(tabla[c].dtype == np.float64 for c in numericas)
    assert all(isinstance(v, str) for v in tabla["dept_id"].head())


def test_snap_foods_solo_en_foods(diario, tabla):
    foods = tabla["cat_id"] == "FOODS"
    assert foods.any() and (~foods).any() and (tabla.loc[foods, "n_dias_snap"] > 0).any()  # la prueba no es vacía
    np.testing.assert_array_equal(tabla.loc[foods, "snap_foods"], tabla.loc[foods, "n_dias_snap"])
    assert (tabla.loc[~foods, "snap_foods"] == 0).all()
    # cálculo directo sobre el diario: días SNAP de [o, o + 6] de una serie FOODS con semanas SNAP
    r = tabla[foods & (tabla["n_dias_snap"] > 0)].iloc[len(tabla) // 100 % 50]
    s = diario[(diario["item_id"] == r["item_id"]) & (diario["store_id"] == r["store_id"])]
    assert s[s["d_num"].between(r["origen"], r["origen"] + 6)]["is_snap"].sum() == r["snap_foods"] > 0


def test_catalogo_completo():
    assert set(CATALOGO) == set(FEATURES)
    bloques = {"historia", "intermitencia", "tendencia", "precio", "calendario", "categórica"}
    for nombre, c in CATALOGO.items():
        assert set(c) == {"bloque", "definicion", "disponible"}, nombre
        assert c["bloque"] in bloques and c["definicion"].strip() and c["disponible"].strip(), nombre


def test_historia_semanal_coincide_con_y(diario, tabla):
    """El total de la semana que empieza en `origen` es el `y` de la tabla; las semanas previas al lanzamiento no son válidas."""
    from src.features import historia_semanal

    h = historia_semanal(diario)
    assert list(h.columns) == ["item_id", "store_id", "origen", "total", "valida"] and h["valida"].dtype == bool
    assert len(h) == diario[["item_id", "store_id"]].drop_duplicates().shape[0] * len(h["origen"].unique())
    muestra = tabla.sample(500, random_state=0)
    unido = muestra.merge(h, on=["item_id", "store_id", "origen"], how="left", validate="one_to_one")
    assert unido["total"].notna().all() and unido["valida"].all()
    np.testing.assert_array_equal(unido["total"].to_numpy(), unido["y"].to_numpy())
    assert (~h["valida"]).any()  # hay semanas previas al lanzamiento
