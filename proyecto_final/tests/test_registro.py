"""Registro en SQLite y rutas protegidas con token (la lectura incremental que usa Kestra)."""
import sqlite3


def test_cada_prediccion_exitosa_queda_registrada(cliente, cuerpo_valido, encabezado_admin):
    r = cliente.post("/predecir", json={**cuerpo_valido, "inventario_actual": 1})
    d = r.json()
    filas = cliente.get("/registro/predicciones", headers=encabezado_admin).json()
    assert filas["n"] == 1 and filas["ultimo_seq"] == filas["filas"][0]["seq"]
    f = filas["filas"][0]
    assert f["id"] == d["id_prediccion"]
    assert (f["item_id"], f["store_id"], f["dept_id"]) == (cuerpo_valido["item_id"], cuerpo_valido["store_id"],
                                                           cuerpo_valido["dept_id"])
    assert (f["lote"], f["origen"]) == (1, cuerpo_valido["origen"])
    assert f["entradas"]["ventas_28d"] == cuerpo_valido["ventas_28d"] and f["entradas"]["inventario_actual"] == 1
    assert f["prediccion"] == d["prediccion_unidades_7d"] and f["punto_reorden"] == d["punto_reorden"]
    assert f["stock_seguridad"] == d["stock_seguridad"] and f["decision"] == d["decision"]
    assert f["unidades_a_pedir"] == d["unidades_a_pedir"] and f["version_modelo"] == d["version_modelo"]
    assert f["respaldo"] is False and f["latencia_ms"] == d["latencia_ms"]
    assert f["ts"].endswith("Z")


def test_lectura_incremental_con_desde_seq_y_limite(cliente, cuerpo_valido, encabezado_admin):
    for _ in range(5):
        cliente.post("/predecir", json=cuerpo_valido)
    todas = cliente.get("/registro/predicciones", headers=encabezado_admin).json()["filas"]
    assert [f["seq"] for f in todas] == sorted(f["seq"] for f in todas) and len(todas) == 5
    pagina = cliente.get("/registro/predicciones", params={"desde_seq": todas[1]["seq"], "limite": 2},
                         headers=encabezado_admin).json()
    assert [f["seq"] for f in pagina["filas"]] == [todas[2]["seq"], todas[3]["seq"]]
    assert pagina["ultimo_seq"] == todas[3]["seq"]
    vacia = cliente.get("/registro/predicciones", params={"desde_seq": todas[-1]["seq"]}, headers=encabezado_admin).json()
    assert vacia["n"] == 0 and vacia["ultimo_seq"] == todas[-1]["seq"]


def test_toda_solicitud_se_registra_incluidas_las_4xx(cliente, cuerpo_valido, encabezado_admin):
    cliente.get("/salud")
    cliente.post("/predecir", json=cuerpo_valido)                   # 200
    cliente.post("/predecir", json={**cuerpo_valido, "mes": 13})    # 422
    cliente.get("/no-existe")                                       # 404
    cliente.get("/registro/predicciones")                           # 401 (sin token)
    filas = cliente.get("/registro/solicitudes", headers=encabezado_admin).json()["filas"]
    vistas = [(f["metodo"], f["ruta"], f["status"]) for f in filas]
    assert vistas == [("GET", "/salud", 200), ("POST", "/predecir", 200), ("POST", "/predecir", 422),
                      ("GET", "/no-existe", 404), ("GET", "/registro/predicciones", 401)]
    assert all(f["latencia_ms"] >= 0 and f["ts"].endswith("Z") for f in filas)


def test_los_5xx_tambien_se_registran(cliente, cuerpo_valido, encabezado_admin, monkeypatch):
    def falla(*args, **kwargs):
        raise RuntimeError("fallo simulado del modelo")

    with monkeypatch.context() as m:  # solo este parche: undo() global también borraría el entorno del cliente
        m.setattr(cliente.app.state.gestor, "pronosticar", falla)
        assert cliente.post("/predecir", json=cuerpo_valido).status_code == 500
    filas = cliente.get("/registro/solicitudes", headers=encabezado_admin).json()["filas"]
    assert (filas[0]["ruta"], filas[0]["status"]) == ("/predecir", 500)
    # Una predicción que falló no es una predicción exitosa: no se registra.
    assert cliente.get("/registro/predicciones", headers=encabezado_admin).json()["n"] == 0


def test_el_registro_persiste_en_sqlite(cliente, cuerpo_valido, tmp_path):
    cliente.post("/predecir", json=cuerpo_valido)
    con = sqlite3.connect(tmp_path / "registro.sqlite")
    assert con.execute("SELECT COUNT(*) FROM predicciones").fetchone()[0] == 1
    assert con.execute("SELECT COUNT(*) FROM solicitudes").fetchone()[0] >= 1
    con.close()


def test_rutas_protegidas_exigen_token(cliente):
    for ruta in ("/registro/predicciones", "/registro/solicitudes"):
        assert cliente.get(ruta).status_code == 401
        assert cliente.get(ruta, headers={"X-API-Token": "otro"}).status_code == 401
    assert cliente.post("/admin/recargar").status_code == 401
    assert cliente.post("/admin/respaldo", json={"activo": True}).status_code == 401


def test_sin_api_token_en_el_servidor_se_rechaza_todo(fabrica_cliente):
    cliente = fabrica_cliente(API_TOKEN=None)
    # Ni siquiera un encabezado vacío o "adivinado" abre las rutas protegidas.
    for encabezado in ({}, {"X-API-Token": ""}, {"X-API-Token": "token-de-prueba"}):
        assert cliente.get("/registro/predicciones", headers=encabezado).status_code == 403
        assert cliente.post("/admin/respaldo", json={"activo": True}, headers=encabezado).status_code == 403
    assert cliente.get("/salud").status_code == 200  # las rutas públicas siguen funcionando
