"""Fixtures compartidas: submuestra de series del snapshot de desarrollo, cargada una vez por sesión."""
import numpy as np
import pytest

from src import config
from src.datos import cargar_datos
from src.features import construir_tabla_semanal


@pytest.fixture(scope="session")
def diario():
    """~50 series del snapshot de desarrollo, con todos sus días."""
    df, _ = cargar_datos(directorio=config.RAIZ / "data" / "dev")  # no depende de M5_DATOS_DEV
    llaves = df["item_id"].astype(str) + "|" + df["store_id"].astype(str)
    unicas = np.sort(llaves.unique())
    elegidas = np.random.default_rng(0).choice(unicas, size=50, replace=False)
    return df[llaves.isin(elegidas)].reset_index(drop=True)


@pytest.fixture(scope="session")
def tabla(diario):
    return construir_tabla_semanal(diario)
