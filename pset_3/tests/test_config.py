"""Utilidades de config."""
from src import config


def test_relativa_dentro_y_fuera_de_la_raiz(tmp_path):
    assert config.relativa(config.RAIZ / "docs" / "corridas.csv") == "docs/corridas.csv"
    assert config.relativa(config.RAIZ / ".venv" / "bin" / "python") == ".venv/bin/python"
    fuera = tmp_path / "x.txt"
    assert config.relativa(fuera) == "x.txt"
