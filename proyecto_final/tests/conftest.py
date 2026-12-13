"""Fixtures compartidas: submuestra de series del snapshot de desarrollo, cargada una vez por sesión."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src import config
from src.datos import cargar_datos
from src.features import construir_tabla_semanal


@pytest.fixture(scope="session")
def diario():
    """~50 series del snapshot de desarrollo, con todos sus días."""
    if not (config.RAIZ / "data" / "dev" / "obt_muestra.parquet").exists():
        # data/ no se versiona: en CI (o en un clon nuevo) no existe, y sin ella cargar_datos intentaría Snowflake.
        pytest.skip("falta el snapshot local data/dev/obt_muestra.parquet (no se versiona)")
    df, _ = cargar_datos(directorio=config.RAIZ / "data" / "dev")  # no depende de M5_DATOS_DEV
    llaves = df["item_id"].astype(str) + "|" + df["store_id"].astype(str)
    unicas = np.sort(llaves.unique())
    elegidas = np.random.default_rng(0).choice(unicas, size=50, replace=False)
    return df[llaves.isin(elegidas)].reset_index(drop=True)


@pytest.fixture(scope="session")
def tabla(diario):
    return construir_tabla_semanal(diario)


# ---------------------------------------------------------------------------------------------
# API de predicción (PSet 4): modelo exportado y muestra fija en tests/fixtures/, sin MLflow ni Snowflake
# ---------------------------------------------------------------------------------------------
DIR_FIXTURES = Path(__file__).resolve().parent / "fixtures"
TOKEN_PRUEBA = "token-de-prueba"


@pytest.fixture(scope="session")
def ruta_modelo():
    return DIR_FIXTURES / "modelo_v3"


@pytest.fixture(scope="session")
def muestra():
    """500 filas fijas de los lotes 1 a 4 (features, y, escala, peso, precio y llaves)."""
    return pd.read_parquet(DIR_FIXTURES / "muestra.parquet")


@pytest.fixture(scope="session")
def dir_fixtures():
    return DIR_FIXTURES


def _fila_a_cuerpo(fila, **extra) -> dict:
    """Fila de la muestra → cuerpo JSON de /predecir (NaN → null; tipos de numpy → tipos de Python)."""
    from src.features import FEATURES

    cuerpo = {c: (None if pd.isna(fila[c]) else (fila[c].item() if hasattr(fila[c], "item") else fila[c]))
              for c in FEATURES}
    cuerpo.update(item_id=str(fila["item_id"]), escala=float(fila["_escala"]))
    cuerpo.update(extra)
    return cuerpo


@pytest.fixture(scope="session")
def fila_a_cuerpo():
    return _fila_a_cuerpo


@pytest.fixture
def cuerpo_valido(muestra):
    # Una fila de FOODS_3 con todas las features presentes: sirve de base a las pruebas de contrato.
    fila = muestra[(muestra["dept_id"] == "FOODS_3") & muestra["ventas_91d"].notna() & muestra["ventas_ly"].notna()].iloc[0]
    return _fila_a_cuerpo(fila, lote=1, origen=int(fila["origen"]))


def _modulos_src() -> dict:
    return {k: v for k, v in sys.modules.items() if k == "src" or k.startswith("src.")}


def _restaurar_modulos_src(previos: dict) -> None:
    for nombre in [k for k in _modulos_src() if k not in previos]:
        del sys.modules[nombre]
    sys.modules.update(previos)


@pytest.fixture(scope="session")
def modelo(ruta_modelo):
    """El pipeline del fixture cargado una sola vez (con sys.modules protegido, ver `proteger_src`)."""
    import mlflow.sklearn

    previos = _modulos_src()
    try:
        return mlflow.sklearn.load_model(str(ruta_modelo))
    finally:
        _restaurar_modulos_src(previos)


@pytest.fixture
def proteger_src():
    """Devuelve `restaurar()`, que deja sys.modules como estaba al empezar la prueba (y se llama al terminar).

    MLflow, al cargar un modelo con `code_paths`, reemplaza el paquete `src` en sys.modules por la copia que
    viaja dentro del modelo. Se restaura para no alterar los módulos que ya importaron las demás pruebas.
    """
    previos = _modulos_src()

    def restaurar():
        _restaurar_modulos_src(previos)

    yield restaurar
    restaurar()


@pytest.fixture
def fabrica_cliente(monkeypatch, tmp_path, ruta_modelo, proteger_src):
    """Crea clientes de la API con su propio entorno. `crear(VARIABLE=valor, ...)`; None borra la variable.

    Por omisión: modelo del fixture (sin MLflow), registro en una carpeta temporal, token de prueba y respaldo apagado.
    """
    abiertos = []

    def crear(**entorno):
        from fastapi.testclient import TestClient

        from api.main import crear_app

        base = {"MODELO_RUTA_LOCAL": str(ruta_modelo), "RUTA_REGISTRO": str(tmp_path / "registro.sqlite"),
                "API_TOKEN": TOKEN_PRUEBA, "MODO_RESPALDO": "0", "MODELO_URI": None, "INTERVALO_RECARGA_S": None}
        for nombre, valor in {**base, **entorno}.items():
            monkeypatch.delenv(nombre, raising=False) if valor is None else monkeypatch.setenv(nombre, valor)
        cliente = TestClient(crear_app())
        cliente.__enter__()
        abiertos.append(cliente)
        proteger_src()
        return cliente

    yield crear
    for cliente in abiertos:
        cliente.__exit__(None, None, None)


@pytest.fixture
def cliente(fabrica_cliente):
    return fabrica_cliente()


@pytest.fixture
def encabezado_admin():
    return {"X-API-Token": TOKEN_PRUEBA}
