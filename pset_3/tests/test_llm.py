"""Pruebas del módulo de pronóstico con LLM. Ninguna llama a la API: el cliente se simula."""
import json
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from src import config, llm


def historia_desde_diario(diario: pd.DataFrame) -> pd.DataFrame:
    """Historia semanal (item_id, store_id, origen, total, valida) con semanas de 7 días ancladas en 1914."""
    d = diario[(diario["d_num"] >= 1) & (diario["d_num"] <= config.D_FIN)].copy()
    d["origen"] = config.D_PRUEBA_INI + 7 * ((d["d_num"] - config.D_PRUEBA_INI) // 7)
    d = d[d["origen"] + 6 <= config.D_FIN]  # solo semanas completas
    lanza = (d[~d["is_pre_launch"]].groupby(["item_id", "store_id"])["d_num"].min()
             .rename("lanzamiento").reset_index())
    h = d.groupby(["item_id", "store_id", "origen"], as_index=False)["units"].sum().rename(columns={"units": "total"})
    h = h.merge(lanza, on=["item_id", "store_id"], how="left")
    h["valida"] = h["origen"] >= h["lanzamiento"].fillna(np.inf)
    return h.drop(columns="lanzamiento")


@pytest.fixture(scope="module")
def historia(diario):
    return historia_desde_diario(diario)


@pytest.fixture
def fila(tabla):
    """Una fila de desarrollo con historia de sobra."""
    return tabla[(tabla["conjunto"] == "desarrollo") & (tabla["_semanas_historia"] >= 40)].iloc[0]


# ---------------------------------------------------------------------------------------------
# Cliente simulado
# ---------------------------------------------------------------------------------------------
class ClienteFalso:
    """Imita `cliente.messages.create`: responde con los textos dados, en orden (el último se repite)."""

    def __init__(self, textos=None, stop_reason="end_turn"):
        self.textos = textos or ['{"units": 12.5}']
        self.stop_reason = stop_reason
        self.llamadas = []
        self.messages = SimpleNamespace(create=self._crear)

    def _crear(self, **kwargs):
        self.llamadas.append(kwargs)
        texto = self.textos[min(len(self.llamadas) - 1, len(self.textos) - 1)]
        return SimpleNamespace(
            content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=texto)],
            stop_reason=self.stop_reason, stop_details=None,
            usage=SimpleNamespace(input_tokens=300, output_tokens=40))


@pytest.fixture
def cliente(monkeypatch):
    c = ClienteFalso()
    monkeypatch.setattr(llm, "_cliente", lambda: c)
    return c


def _filas(tabla, n=3):
    return tabla[(tabla["conjunto"] == "desarrollo") & (tabla["_semanas_historia"] >= 40)].head(n)


# ---------------------------------------------------------------------------------------------
# Fuga de información
# ---------------------------------------------------------------------------------------------
def test_prompt_no_usa_semanas_desde_el_origen(fila, historia):
    base = llm.construir_prompt(fila, historia)
    o = int(fila["origen"])
    mismo = (historia["item_id"] == fila["item_id"]) & (historia["store_id"] == fila["store_id"])

    # Alterar los totales de todas las semanas >= o (de todas las series) no cambia el prompt.
    h = historia.copy()
    h.loc[h["origen"] >= o, "total"] += 1000
    assert llm.construir_prompt(fila, h) == base

    # Alterar el objetivo de la fila tampoco.
    f = fila.copy()
    f["y"] = fila["y"] + 12345
    assert llm.construir_prompt(f, historia) == base

    # Alterar la semana o − 7 sí lo cambia.
    h = historia.copy()
    h.loc[mismo & (h["origen"] == o - 7), "total"] += 1000
    assert llm.construir_prompt(fila, h) != base


def test_prompt_contexto_y_anonimato(fila, historia):
    p = llm.construir_prompt(fila, historia)
    assert str(fila["item_id"]) not in p["user"] + p["system"]
    assert str(fila["store_id"]) not in p["user"] + p["system"]
    lineas = [l for l in p["user"].splitlines() if l[:2] == "20" and l[10:12] == ": "]
    assert len(lineas) == llm.SEMANAS_CONTEXTO_LLM
    ultima = pd.Timestamp(lineas[-1][:10])
    assert ultima == pd.Timestamp(fila["fecha_origen"]) - pd.Timedelta(days=7)  # la semana previa al origen
    assert pd.Timestamp(lineas[0][:10]) == ultima - pd.Timedelta(days=7 * (llm.SEMANAS_CONTEXTO_LLM - 1))


def test_prompt_ignora_semanas_no_validas(fila, historia):
    h = historia.copy()
    mismo = (h["item_id"] == fila["item_id"]) & (h["store_id"] == fila["store_id"])
    h.loc[mismo & (h["origen"] == int(fila["origen"]) - 7), "valida"] = False
    user = llm.construir_prompt(fila, h)["user"]
    lineas = [l for l in user.splitlines() if l[:2] == "20" and l[10:12] == ": "]
    assert pd.Timestamp(lineas[-1][:10]) == pd.Timestamp(fila["fecha_origen"]) - pd.Timedelta(days=14)


# ---------------------------------------------------------------------------------------------
# Selección de series
# ---------------------------------------------------------------------------------------------
def _tabla_sintetica():
    filas = []
    for dept, cat, tam in [("FOODS_1", "FOODS", 60), ("HOBBIES_1", "HOBBIES", 30), ("HOUSEHOLD_2", "HOUSEHOLD", 10)]:
        for i in range(tam):
            filas.append({"item_id": f"{dept}_{i:03d}", "store_id": "CA_1", "dept_id": dept, "cat_id": cat,
                          "state_id": "CA", "conjunto": "desarrollo"})
    filas.append({"item_id": "FOODS_1_999", "store_id": "CA_1", "dept_id": "FOODS_1", "cat_id": "FOODS",
                  "state_id": "CA", "conjunto": "prueba"})  # solo en prueba: no se elige
    t = pd.concat([pd.DataFrame(filas)] * 3)  # varias filas por serie (varios orígenes)
    return t.sample(frac=1, random_state=1).reset_index(drop=True)


def test_seleccion_estratificada_y_determinista():
    t = _tabla_sintetica()
    a = llm.seleccionar_series(t, n=10)
    assert len(a) == 10 and not a.duplicated(["item_id", "store_id"]).any()
    assert a["dept_id"].value_counts().to_dict() == {"FOODS_1": 6, "HOBBIES_1": 3, "HOUSEHOLD_2": 1}
    assert "FOODS_1_999" not in set(a["item_id"])
    pd.testing.assert_frame_equal(a, llm.seleccionar_series(t.sample(frac=1, random_state=7), n=10))
    assert not a.equals(llm.seleccionar_series(t, n=10, semilla=config.SEMILLA + 1))


def test_seleccion_minimo_uno_por_departamento():
    a = llm.seleccionar_series(_tabla_sintetica(), n=4)
    assert len(a) == 4 and set(a["dept_id"]) == {"FOODS_1", "HOBBIES_1", "HOUSEHOLD_2"}
    with pytest.raises(ValueError):
        llm.seleccionar_series(_tabla_sintetica(), n=2)


def test_seleccion_sobre_tabla_real(tabla):
    s = llm.seleccionar_series(tabla, n=10)
    assert len(s) == 10
    assert set(s["dept_id"]) == set(tabla[tabla["conjunto"] == "desarrollo"]["dept_id"])


# ---------------------------------------------------------------------------------------------
# Interpretación de la respuesta
# ---------------------------------------------------------------------------------------------
def test_interpretar():
    assert llm._interpretar('{"units": 17}') == 17.0
    assert llm._interpretar('{"units": 3.25}') == 3.25
    for malo in ["", "no sé", '{"units": "12"}', '{"otro": 1}', '{"units": null}', '{"units": true}', "[1]"]:
        with pytest.raises(ValueError):
            llm._interpretar(malo)


def test_prediccion_negativa_se_recorta(tabla, historia, cliente, tmp_path):
    cliente.textos = ['{"units": -4}']
    r = llm.pronosticar(_filas(tabla, 1), historia, ruta_cache=tmp_path / "c.jsonl")
    assert r["pred"].iloc[0] == 0.0


def test_parametros_de_la_llamada(tabla, historia, cliente, tmp_path):
    llm.pronosticar(_filas(tabla, 1), historia, ruta_cache=tmp_path / "c.jsonl")
    kw = cliente.llamadas[0]
    assert kw["model"] == llm.MODELO_LLM
    assert "temperature" not in kw and "thinking" not in kw
    assert kw["output_config"]["format"]["type"] == "json_schema"
    assert kw["max_tokens"] == llm.MAX_TOKENS


def test_respuesta_invalida_reintenta_una_vez_y_falla(tabla, historia, cliente, tmp_path):
    cliente.textos = ["no tengo idea"]
    ruta = tmp_path / "c.jsonl"
    with pytest.raises(ValueError, match="no interpretable"):
        llm.pronosticar(_filas(tabla, 1), historia, ruta_cache=ruta)
    assert len(cliente.llamadas) == 2  # el intento original y un reintento
    assert not ruta.exists() or ruta.read_text() == ""  # nada se rellena ni se guarda


def test_respuesta_invalida_y_luego_valida(tabla, historia, cliente, tmp_path):
    cliente.textos = ["¿?", '{"units": 9}']
    r = llm.pronosticar(_filas(tabla, 1), historia, ruta_cache=tmp_path / "c.jsonl")
    assert r["pred"].iloc[0] == 9.0 and len(cliente.llamadas) == 2
    assert llm.costo_cache(tmp_path / "c.jsonl")["tokens_entrada"] == 600  # se cuentan ambos intentos


def test_negativa_del_modelo_lanza_error(tabla, historia, monkeypatch, tmp_path):
    c = ClienteFalso(stop_reason="refusal")
    monkeypatch.setattr(llm, "_cliente", lambda: c)
    with pytest.raises(RuntimeError, match="rechazó"):
        llm.pronosticar(_filas(tabla, 1), historia, ruta_cache=tmp_path / "c.jsonl")
    assert len(c.llamadas) == 1


# ---------------------------------------------------------------------------------------------
# Caché
# ---------------------------------------------------------------------------------------------
def test_cache_segunda_llamada_no_usa_el_cliente(tabla, historia, cliente, tmp_path):
    ruta = tmp_path / "sub" / "c.jsonl"
    filas = _filas(tabla, 3)
    primera = llm.pronosticar(filas, historia, ruta_cache=ruta)
    n = len(cliente.llamadas)
    assert n == len(set(llm._clave(llm.MODELO_LLM, llm.construir_prompt(f, historia)) for _, f in filas.iterrows()))
    assert not primera["desde_cache"].any()

    segunda = llm.pronosticar(filas, historia, ruta_cache=ruta)
    assert len(cliente.llamadas) == n  # ninguna llamada nueva
    assert segunda["desde_cache"].all()
    pd.testing.assert_frame_equal(primera.drop(columns="desde_cache"), segunda.drop(columns="desde_cache"))
    assert list(segunda.columns) == ["item_id", "store_id", "origen", "pred", "desde_cache"]


def test_cache_sin_cliente_ni_api_key(tabla, historia, cliente, tmp_path, monkeypatch):
    ruta = tmp_path / "c.jsonl"
    llm.pronosticar(_filas(tabla, 2), historia, ruta_cache=ruta)

    def sin_cliente():
        raise AssertionError("no debe crearse un cliente si todo está en el caché")

    monkeypatch.setattr(llm, "_cliente", sin_cliente)
    assert llm.pronosticar(_filas(tabla, 2), historia, ruta_cache=ruta)["desde_cache"].all()


def test_formato_del_cache_y_costo(tabla, historia, cliente, tmp_path):
    ruta = tmp_path / "c.jsonl"
    filas = _filas(tabla, 3)
    llm.pronosticar(filas, historia, ruta_cache=ruta, max_concurrencia=3)
    lineas = [json.loads(l) for l in ruta.read_text(encoding="utf-8").splitlines()]
    assert len(lineas) == 3  # una línea por respuesta, sin mezclar escrituras concurrentes
    for r in lineas:
        assert set(r) == {"clave", "modelo", "system", "user", "respuesta_cruda", "pred",
                          "tokens_entrada", "tokens_salida", "fecha"}
        assert r["clave"] == llm._clave(r["modelo"], {"system": r["system"], "user": r["user"]})
    assert llm.costo_cache(ruta) == {"llamadas": 3, "tokens_entrada": 900, "tokens_salida": 120}
    assert llm.costo_cache(tmp_path / "no_existe.jsonl") == {"llamadas": 0, "tokens_entrada": 0, "tokens_salida": 0}


def test_clave_depende_del_modelo_y_del_prompt(fila, historia):
    p = llm.construir_prompt(fila, historia)
    assert llm._clave("a", p) != llm._clave("b", p)
    assert llm._clave("a", p) != llm._clave("a", {**p, "user": p["user"] + " "})


def test_costo_usd():
    assert llm.costo_usd(0, 0) == 0
    assert llm.costo_usd(1_000_000, 0) == pytest.approx(llm.PRECIO_ENTRADA_USD_MTOK)
    assert llm.costo_usd(0, 1_000_000) == pytest.approx(llm.PRECIO_SALIDA_USD_MTOK)
    assert llm.costo_usd(2_000, 500) == pytest.approx(
        (2_000 * llm.PRECIO_ENTRADA_USD_MTOK + 500 * llm.PRECIO_SALIDA_USD_MTOK) / 1e6)
