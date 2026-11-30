"""El pronóstico fundacional no ve semanas ≥ al origen de la fila."""
import numpy as np
import pytest

from src import config, features
from src.fundacional import pronosticar

MODELO = "amazon/chronos-bolt-small"  # el más pequeño: la prueba solo verifica el contexto, no la exactitud


def _historia_alterada(h, o, rng):
    h = h.copy()
    f = (h["origen"] >= o).to_numpy()
    h.loc[f, "total"] = rng.integers(0, 10_000, int(f.sum()))
    return h


@pytest.mark.parametrize("o", [1200, 1830])
def test_futuro_alterado_no_cambia_el_pronostico(diario, tabla, o):
    h = features.historia_semanal(diario)
    filas = tabla[tabla["origen"] == o][["item_id", "store_id", "origen"]].head(12).reset_index(drop=True)
    assert len(filas) == 12
    original = pronosticar(h, filas, MODELO, 104, 16, "cpu")
    alterada = pronosticar(_historia_alterada(h, o, np.random.default_rng(o)), filas, MODELO, 104, 16, "cpu")
    np.testing.assert_array_equal(original, alterada)
    assert np.isfinite(original).all() and (original >= 0).all()


def test_sensibilidad_a_la_semana_previa(diario, tabla):
    """Alterar la semana o − 7 sí cambia el pronóstico: el test anterior detectaría una fuga."""
    o = 1830
    h = features.historia_semanal(diario)
    filas = tabla[tabla["origen"] == o][["item_id", "store_id", "origen"]].head(12).reset_index(drop=True)
    h2 = h.copy()
    h2.loc[h2["origen"] == o - 7, "total"] += 500
    assert (pronosticar(h, filas, MODELO, 104, 16, "cpu") != pronosticar(h2, filas, MODELO, 104, 16, "cpu")).any()


def test_semanas_no_validas_no_entran(diario, tabla):
    """El cero previo al lanzamiento no es dato: marcarlo como válido cambia el pronóstico de una serie nueva."""
    h = features.historia_semanal(diario)
    nuevas = tabla[(tabla["origen"] == 1200) & (tabla["_semanas_historia"] < 20)][["item_id", "store_id", "origen"]]
    if nuevas.empty:
        pytest.skip("la muestra no tiene series nuevas en el origen 1200")
    filas = nuevas.head(8).reset_index(drop=True)
    h2 = h.copy()
    h2["valida"] = True
    assert (pronosticar(h, filas, MODELO, 104, 16, "cpu") != pronosticar(h2, filas, MODELO, 104, 16, "cpu")).any()
