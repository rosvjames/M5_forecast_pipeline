"""Regla de promoción y evaluación de champion y challenger (src/reentrenar.py), sin MLflow ni Snowflake."""
import json

import pytest

from src import reentrenar


def _metricas(exceso, wrmsse):
    return {"exceso_igual_servicio_usd": exceso, "wrmsse": wrmsse}


@pytest.mark.parametrize("champion, challenger, promover", [
    # Mejora el exceso en más de una desviación de la CV y no empeora el wrmsse: se promueve.
    (_metricas(50.0, 0.90), _metricas(49.0, 0.85), True),
    # Mejora el exceso, pero menos que la desviación de la CV del PSet 3 (0,70 USD): es ruido entre pliegues, no se promueve.
    (_metricas(50.0, 0.90), _metricas(49.9, 0.85), False),
    # Mejora el exceso pero empeora el wrmsse: no se promueve.
    (_metricas(50.0, 0.90), _metricas(45.0, 0.95), False),
    # Igual en todo: no se promueve (la mejora debe ser estricta).
    (_metricas(50.0, 0.90), _metricas(50.0, 0.90), False),
])
def test_regla_de_promocion(champion, challenger, promover):
    decision = reentrenar.regla_promocion(champion, challenger, desviacion_cv=0.70)
    assert decision["promover"] is promover
    assert decision["umbral_usd"] == 0.70
    assert "exceso a igual servicio" in decision["detalle"]


def test_evaluar_usa_el_cuantiles_json_de_la_version(ruta_modelo, muestra, dir_fixtures, proteger_src):
    """El cuantiles.json de una versión guarda los cuantiles del modelo y de la regla: `evaluar` debe tomar los del
    modelo. (El primer reentrenamiento de la simulación falló justo aquí, con KeyError: 'FOODS_1'.)"""
    cuantiles = json.loads((dir_fixtures / "cuantiles.json").read_text())
    assert set(cuantiles) == {"modelo", "regla"}
    lote = muestra.rename(columns={"_escala": "escala", "_peso": "peso"})
    m = reentrenar.evaluar(str(ruta_modelo), lote, cuantiles)
    assert {"wrmsse", "servicio", "exceso_usd", "exceso_igual_servicio_usd"} <= set(m)
    assert 0 <= m["servicio"] <= 1 and m["exceso_igual_servicio_usd"] > 0
