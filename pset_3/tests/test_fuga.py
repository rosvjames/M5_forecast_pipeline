"""Pruebas de que la tabla de modelado no usa información del futuro (días ≥ origen)."""
import numpy as np
import pandas as pd
import pytest
from sklearn.model_selection import TimeSeriesSplit

from src import config
from src.features import FEATURES, construir_tabla_semanal
from src.validacion import CortesTemporales

# Un origen de desarrollo temprano, uno de validación (corte 2) y uno de prueba.
ORIGENES_ALTERADOS = [1200, 1830, 1928]
CONTROL = ["_escala", "_peso", "_semanas_historia"]
LLAVES = ["item_id", "store_id"]


def _alterar_futuro(diario, o, rng):
    """Copia del diario con ruido en unidades, precio, ingreso y banderas de quiebre desde el día o."""
    d = diario.copy()
    f = (d["d_num"] >= o).to_numpy()
    n = int(f.sum())
    d.loc[f, "units"] = rng.integers(0, 500, n)
    d.loc[f, "sell_price"] = d.loc[f, "sell_price"] * rng.uniform(0.2, 5.0, n)  # nulo sigue nulo
    d.loc[f, "revenue"] = d.loc[f, "revenue"] * rng.uniform(0.2, 5.0, n)
    for c in ["is_suspected_stockout_conservative", "is_suspected_stockout_nb"]:
        d.loc[f, c] = rng.random(n) < 0.5
    return d


def _filas(tabla, o):
    return tabla[tabla["origen"] == o].sort_values(LLAVES).reset_index(drop=True)


@pytest.mark.parametrize("o", ORIGENES_ALTERADOS)
def test_futuro_alterado_no_cambia_features(diario, tabla, o):
    original = _filas(tabla, o)
    assert len(original) > 20  # el origen tiene filas: la prueba no es vacía
    alterada = _filas(construir_tabla_semanal(_alterar_futuro(diario, o, np.random.default_rng(o))), o)
    assert original[LLAVES].equals(alterada[LLAVES])
    for c in FEATURES + CONTROL:
        pd.testing.assert_series_equal(original[c], alterada[c], check_exact=True, obj=f"{c} (origen {o})")
    assert (original["y"] != alterada["y"]).any()  # el futuro sí cambió: y lo refleja


def test_sensibilidad_ultimo_dia_de_historia(diario, tabla):
    """Alterar units del día o − 1 sí cambia las features: el test anterior detectaría una fuga."""
    o = 1830
    d = diario.copy()
    d.loc[d["d_num"] == o - 1, "units"] += 50
    original, alterada = _filas(tabla, o), _filas(construir_tabla_semanal(d), o)
    cambian = [c for c in FEATURES if c not in ("dept_id", "store_id")
               and not original[c].equals(alterada[c])]
    assert {"ventas_7d", "ventas_14d", "ventas_28d", "tendencia", "dias_cero_28d"} <= set(cambian)


def test_cortes_respetan_el_tiempo(tabla):
    cortes = list(CortesTemporales().split(tabla))
    assert len(cortes) == config.N_CORTES
    for k, (ent, val) in enumerate(cortes):
        ini_val = tabla["origen"].iloc[val].min()
        assert ini_val == config.D_VALIDACION_INI + 28 * k
        assert tabla["origen"].iloc[ent].max() < ini_val
        # la semana objetivo de todo origen de entrenamiento termina antes de la validación
        assert (tabla["origen"].iloc[ent] + config.HORIZONTE - 1).max() < ini_val
        assert set(tabla["origen"].iloc[val].unique()) == {ini_val + 7 * i for i in range(4)}
        assert not set(ent) & set(val)


def test_cortes_coinciden_con_timeseriessplit(tabla):
    dev = tabla[tabla["conjunto"] == "desarrollo"]
    unicos = np.sort(dev["origen"].unique())
    assert len(unicos) == config.SEMANAS_ENTRENAMIENTO
    esperados = list(TimeSeriesSplit(n_splits=5, test_size=4).split(unicos))
    obtenidos = list(CortesTemporales().split(tabla))
    for (e_ent, e_val), (ent, val) in zip(esperados, obtenidos):
        assert set(tabla["origen"].iloc[ent].unique()) == set(unicos[e_ent])
        assert set(tabla["origen"].iloc[val].unique()) == set(unicos[e_val])
        # cada origen aporta todas sus filas
        assert len(ent) == dev["origen"].isin(unicos[e_ent]).sum()
        assert len(val) == dev["origen"].isin(unicos[e_val]).sum()


def test_prueba_fuera_de_los_cortes(tabla):
    prueba = np.flatnonzero((tabla["conjunto"] == "prueba").to_numpy())
    assert len(prueba) > 0
    usados = set()
    for ent, val in CortesTemporales().split(tabla):
        usados |= set(ent) | set(val)
    assert not usados & set(prueba)
    assert sorted(tabla.loc[prueba, "origen"].unique()) == [1914, 1921, 1928, 1935]


def test_objetivo_es_la_suma_de_los_siete_dias(diario, tabla):
    muestra = tabla.sample(150, random_state=1)
    for r in muestra.itertuples():
        dias = diario[(diario["item_id"] == r.item_id) & (diario["store_id"] == r.store_id)
                      & diario["d_num"].between(r.origen, r.origen + 6)]
        assert len(dias) == 7
        assert dias["units"].sum() == r.y
