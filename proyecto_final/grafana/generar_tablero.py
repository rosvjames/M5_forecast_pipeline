"""Genera grafana/dashboards/monitoreo.json (tablero lote por lote). Uso: python grafana/generar_tablero.py

Cada lote es una semana real de 2016 (lote 1 = 2016-02-29): el eje x es la fecha del origen del lote.
Las alertas de severidad alta y los reentrenamientos se marcan como anotaciones verticales en todas las series.
Fuente: base `tablero` de Postgres (copia de Snowflake que hace monitoreo/tablero.py).
"""
import json
from pathlib import Path

DS = {"type": "grafana-postgresql-datasource", "uid": "tablero"}
FEATURES_ALERTA = ["ventas_7d", "ventas_14d", "ventas_28d", "ventas_56d", "ventas_91d", "desv_8s", "max_8s",
                   "semanas_cero_8s", "dias_cero_28d", "dias_desde_venta", "tendencia", "precio", "precio_rel_91d"]
LISTA = ", ".join(f"'{f}'" for f in FEATURES_ALERTA)
_id = iter(range(1, 1000))


def consulta(sql: str, ref: str = "A", formato: str = "time_series") -> dict:
    return {"refId": ref, "datasource": DS, "rawQuery": True, "editorMode": "code", "format": formato,
            "rawSql": " ".join(sql.split())}


def metrica(tipo: str, nombres: dict, segmento: str = "TOTAL") -> list[dict]:
    """Una consulta por métrica de MONITOREO (tipo, metrica) → serie con nombre legible."""
    return [consulta(f"""SELECT fecha_lote AS time, valor AS "{leyenda}" FROM monitoreo
                         WHERE tipo = '{tipo}' AND metrica = '{m}' AND segmento = '{segmento}' ORDER BY 1""",
                     chr(65 + i)) for i, (m, leyenda) in enumerate(nombres.items())]


def serie(titulo, consultas, x, y, w=12, h=8, unidad="short", umbral=None, descripcion="", decimales=None,
          min_=None, max_=None) -> dict:
    defaults = {"unit": unidad, "custom": {"drawStyle": "line", "lineWidth": 2, "pointSize": 7, "showPoints": "always",
                                            "spanNulls": True}}
    if decimales is not None:
        defaults["decimals"] = decimales
    if min_ is not None:
        defaults["min"] = min_
    if max_ is not None:
        defaults["max"] = max_
    if umbral is not None:
        defaults["thresholds"] = {"mode": "absolute", "steps": [{"color": "transparent", "value": None},
                                                                {"color": "red", "value": umbral}]}
        defaults["custom"]["thresholdsStyle"] = {"mode": "dashed"}
    return {"id": next(_id), "type": "timeseries", "title": titulo, "description": descripcion, "datasource": DS,
            "gridPos": {"x": x, "y": y, "w": w, "h": h}, "targets": consultas,
            "fieldConfig": {"defaults": defaults, "overrides": []},
            "options": {"legend": {"displayMode": "list", "placement": "bottom"}, "tooltip": {"mode": "multi"}}}


def fila(titulo, y) -> dict:
    return {"id": next(_id), "type": "row", "title": titulo, "collapsed": False, "gridPos": {"x": 0, "y": y, "w": 24, "h": 1}}


def tabla(titulo, sql, x, y, w=24, h=8, descripcion="") -> dict:
    return {"id": next(_id), "type": "table", "title": titulo, "description": descripcion, "datasource": DS,
            "gridPos": {"x": x, "y": y, "w": w, "h": h}, "targets": [consulta(sql, formato="table")],
            "options": {"showHeader": True, "cellHeight": "sm"}, "fieldConfig": {"defaults": {}, "overrides": []}}


def dato(titulo, sql, x, y, w=6, h=4, unidad="short", color="blue") -> dict:
    return {"id": next(_id), "type": "stat", "title": titulo, "datasource": DS, "gridPos": {"x": x, "y": y, "w": w, "h": h},
            "targets": [consulta(sql, formato="table")],
            "fieldConfig": {"defaults": {"unit": unidad, "color": {"mode": "fixed", "fixedColor": color}}, "overrides": []},
            "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "/.*/", "values": False},
                        "colorMode": "background", "graphMode": "none", "textMode": "value"}}


def desempeno(metrica_, leyenda, predictor, ref):
    return consulta(f"""SELECT fecha_lote AS time, {metrica_} AS "{leyenda}" FROM desempeno
                        WHERE segmento = 'TOTAL' AND predictor = '{predictor}' ORDER BY 1""", ref)


def constante(valor, leyenda, ref):
    return consulta(f"""SELECT fecha_lote AS time, {valor}::float AS "{leyenda}" FROM desempeno
                        WHERE segmento = 'TOTAL' AND predictor = 'modelo' ORDER BY 1""", ref)


paneles = []
y = 0
paneles += [
    dato("Lotes procesados", "SELECT COUNT(DISTINCT lote) FROM monitoreo WHERE tipo = 'modelo'", 0, y),
    dato("Alertas de severidad alta", "SELECT COUNT(*) FROM alertas WHERE severidad = 'Alta'", 6, y, color="red"),
    dato("Reentrenamientos decididos", "SELECT COUNT(*) FROM reentrenamientos WHERE estado IN ('aprobado', 'rechazado')",
         12, y, color="purple"),
    dato("Versión en producción (último lote)",
         "SELECT version_modelo FROM desempeno WHERE predictor = 'modelo' AND segmento = 'TOTAL' ORDER BY lote DESC LIMIT 1",
         18, y, color="green"),
]
y += 4
paneles.append(fila("Negocio: ¿vale la pena actuar según el modelo?", y)); y += 1
paneles += [
    serie("Exceso de inventario a igual servicio (USD por serie y semana)",
          [desempeno("exceso_igual_servicio_usd", "Modelo", "modelo", "A"),
           desempeno("exceso_igual_servicio_usd", "Regla ventas_28d/4", "regla", "B")], 0, y, unidad="currencyUSD",
          descripcion="Dinero inmovilizado por encima de la demanda si ambos cubren el 95 % de las semanas. Menos es mejor."),
    serie("Servicio logrado (objetivo 0,95)",
          [desempeno("servicio", "Modelo", "modelo", "A"), desempeno("servicio", "Regla", "regla", "B"),
           constante(0.95, "Objetivo", "C")], 12, y, unidad="percentunit", decimales=1, min_=0.75, max_=1,
          descripcion="Fracción de series cuya demanda quedó cubierta por el punto de reorden que se pidió."),
]
y += 8
paneles += [
    serie("Faltante (USD por serie y semana)",
          [desempeno("faltante_usd", "Modelo", "modelo", "A"), desempeno("faltante_usd", "Regla", "regla", "B")],
          0, y, unidad="currencyUSD", descripcion="Ventas perdidas valoradas al precio: el error caro."),
    serie("Sesgo del pronóstico", [desempeno("sesgo", "Modelo", "modelo", "A"), desempeno("sesgo", "Regla", "regla", "B")],
          12, y, unidad="percentunit", decimales=1, descripcion="Negativo: se pronostica de menos."),
]
y += 8
paneles.append(fila("Modelo: desempeño técnico y predicciones", y)); y += 1
paneles += [
    serie("wrmsse por lote (cuando llega el target)",
          [desempeno("wrmsse", "Modelo", "modelo", "A"), desempeno("wrmsse", "Regla", "regla", "B")], 0, y, umbral=0.7857,
          descripcion="Umbral: media + 2 desviaciones del wrmsse por origen en la CV del PSet 3 (0,7857)."),
    serie("Distribución de las predicciones (unidades en 7 días)",
          metrica("modelo", {"pred_p50": "Mediana", "pred_media": "Media", "pred_p90": "Percentil 90"}), 12, y),
]
y += 8
paneles += [
    serie("Tasa de cada decisión", metrica("modelo", {"tasa_pedir": "Pedir", "tasa_no_pedir": "No pedir",
                                                      "tasa_respaldo": "Con respaldo (regla)"}),
          0, y, unidad="percentunit", decimales=1),
    serie("Unidades pedidas por serie", metrica("modelo", {"unidades_pedidas_media": "Media"}), 12, y),
]
y += 8
paneles.append(fila("Deriva de datos", y)); y += 1
paneles += [
    serie("PSI máximo por categoría (features con alerta)",
          [consulta(f"""SELECT fecha_lote AS time, MAX(valor) AS "{seg}" FROM monitoreo
                        WHERE tipo = 'deriva' AND metrica = 'psi' AND segmento = '{seg}' AND feature IN ({LISTA})
                        GROUP BY 1 ORDER BY 1""", chr(65 + i)) for i, seg in enumerate(["FOODS", "HOBBIES", "HOUSEHOLD", "TOTAL"])],
          0, y, umbral=0.25, decimales=3,
          descripcion="Alerta alta con PSI > 0,25 (línea roja); moderada entre 0,10 y 0,25. ventas_ly y el calendario se miden pero no alertan."),
    serie("PSI de FOODS por feature",
          [consulta(f"""SELECT fecha_lote AS time, feature AS metric, valor FROM monitoreo
                        WHERE tipo = 'deriva' AND metrica = 'psi' AND segmento = 'FOODS' AND feature IN ({LISTA})
                        ORDER BY 1""")], 12, y, umbral=0.25, decimales=3),
]
y += 8
paneles += [
    serie("Calidad de datos: faltantes y fuera de rango (máximo entre features)",
          [consulta("""SELECT fecha_lote AS time, MAX(valor) AS "Faltantes (%)" FROM monitoreo WHERE tipo = 'datos'
                       AND metrica = 'faltantes_pct' GROUP BY 1 ORDER BY 1""", "A"),
           consulta("""SELECT fecha_lote AS time, MAX(valor) AS "Fuera de rango (%)" FROM monitoreo WHERE tipo = 'datos'
                       AND metrica = 'fuera_rango_pct' GROUP BY 1 ORDER BY 1""", "B"),
           consulta("""SELECT fecha_lote AS time, SUM(valor) AS "Categorías no vistas" FROM monitoreo WHERE tipo = 'datos'
                       AND metrica = 'categorias_no_vistas' GROUP BY 1 ORDER BY 1""", "C")], 0, y),
    serie("Desempeño por categoría (wrmsse del modelo)",
          [consulta(f"""SELECT fecha_lote AS time, wrmsse AS "{seg}" FROM desempeno WHERE predictor = 'modelo'
                        AND segmento = '{seg}' ORDER BY 1""", chr(65 + i)) for i, seg in enumerate(["FOODS", "HOBBIES", "HOUSEHOLD"])],
          12, y, umbral=0.7857),
]
y += 8
paneles.append(fila("Sistema: API de predicción", y)); y += 1
paneles += [
    serie("Latencia de /predecir", metrica("sistema", {"latencia_p50_ms": "p50", "latencia_p95_ms": "p95"}), 0, y, w=8, unidad="ms"),
    serie("Tasa de errores", metrica("sistema", {"tasa_4xx": "4xx", "tasa_5xx": "5xx"}), 8, y, w=8, unidad="percentunit", decimales=2),
    serie("Volumen de solicitudes por lote", metrica("sistema", {"solicitudes": "Solicitudes"}), 16, y, w=8),
]
y += 8
paneles.append(fila("Alertas y reentrenamientos", y)); y += 1
paneles += [
    tabla("Alertas", """SELECT lote, severidad, alerta_id, segmento, feature, ROUND(valor::numeric, 4) AS valor, umbral,
                        destinatario, mensaje, accion FROM alertas ORDER BY lote, severidad""", 0, y, h=10),
]
y += 10
paneles += [
    tabla("Reentrenamientos", """SELECT lote_actual AS lote, estado, motivo_disparo, version_champion, version_challenger,
                                 ROUND(wrmsse_champion::numeric, 4) AS wrmsse_champion,
                                 ROUND(wrmsse_challenger::numeric, 4) AS wrmsse_challenger,
                                 ROUND(exceso_igual_servicio_champion::numeric, 3) AS exceso_champion,
                                 ROUND(exceso_igual_servicio_challenger::numeric, 3) AS exceso_challenger,
                                 regla_recomienda_promover, motivo_decision FROM reentrenamientos ORDER BY ts""", 0, y, h=7),
]

anotaciones = [
    {"name": "Alertas altas", "enable": True, "iconColor": "red", "datasource": DS,
     "target": consulta("""SELECT fecha_lote AS time, 'Lote ' || lote || ': ' || mensaje AS text, alerta_id AS tags
                           FROM alertas WHERE severidad = 'Alta' ORDER BY 1""", formato="table")},
    {"name": "Reentrenamientos", "enable": True, "iconColor": "purple", "datasource": DS,
     "target": consulta("""SELECT fecha_lote AS time, 'Reentrenamiento (' || estado || '): ' || COALESCE(motivo_disparo, '')
                           || ' — ' || COALESCE(motivo_decision, '') AS text, estado AS tags
                           FROM reentrenamientos WHERE estado IN ('aprobado', 'rechazado') ORDER BY 1""", formato="table")},
]

tablero = {
    "uid": "monitoreo-m5", "title": "Monitoreo M5: producción simulada lote por lote", "editable": True,
    "schemaVersion": 41, "version": 1, "refresh": "1m", "timezone": "utc",
    "time": {"from": "2016-02-24T00:00:00Z", "to": "2016-05-31T00:00:00Z"},
    "description": "Cada punto es un lote semanal (fecha del origen). Desempeño y negocio aparecen en la fecha del lote "
                   "evaluado, una semana después de su predicción. Anotaciones: alertas altas (rojo) y reentrenamientos (morado).",
    "annotations": {"list": anotaciones}, "panels": paneles,
}
Path(__file__).with_name("dashboards").joinpath("monitoreo.json").write_text(json.dumps(tablero, indent=2, ensure_ascii=False))
print(f"{len(paneles)} paneles escritos en grafana/dashboards/monitoreo.json")
