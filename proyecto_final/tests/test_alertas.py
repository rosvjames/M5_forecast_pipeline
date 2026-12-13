"""Disparador de reentrenamiento por desempeño sostenido (monitoreo/alertas.decidir_reentrenamiento)."""
import pandas as pd
import pytest

from monitoreo import alertas


def _historial(lotes, wrmsse):
    return pd.DataFrame({"lote": lotes, "wrmsse": wrmsse})


@pytest.fixture
def ultimo_reentrenamiento(monkeypatch):
    def fijar(lote):
        monkeypatch.setattr(alertas.almacen, "leer", lambda sql, *a, **k: pd.DataFrame({"u": [lote]}))
    return fijar


def test_dispara_con_dos_lotes_seguidos_sobre_el_umbral(ultimo_reentrenamiento):
    ultimo_reentrenamiento(None)
    alto = alertas.UMBRAL_WRMSSE + 0.1
    disparo, motivo = alertas.decidir_reentrenamiento(8, _historial([5, 6, 7], [0.6, alto, alto]))
    assert disparo and motivo.startswith("desempeño") and "6, 7" in motivo


def test_no_cuenta_el_lote_que_predijo_el_champion_anterior(ultimo_reentrenamiento):
    # Reentrenamiento decidido en el lote 8: el lote 8 lo predijo el modelo anterior y no debe contar.
    ultimo_reentrenamiento(8)
    alto = alertas.UMBRAL_WRMSSE + 0.1
    disparo, _ = alertas.decidir_reentrenamiento(10, _historial([7, 8, 9], [alto, alto, alto]))
    assert not disparo
    disparo, motivo = alertas.decidir_reentrenamiento(11, _historial([7, 8, 9, 10], [alto] * 4))
    assert disparo and "9, 10" in motivo


def test_no_dispara_si_un_lote_queda_bajo_el_umbral(ultimo_reentrenamiento):
    ultimo_reentrenamiento(None)
    alto = alertas.UMBRAL_WRMSSE + 0.1
    disparo, _ = alertas.decidir_reentrenamiento(8, _historial([6, 7], [alto, alertas.UMBRAL_WRMSSE - 0.1]))
    assert not disparo
