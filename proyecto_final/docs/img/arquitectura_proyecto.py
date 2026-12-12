"""Genera docs/img/arquitectura_proyecto.svg: arquitectura del proyecto completo (fuente → API → monitoreo →
reentrenamiento). Uso: python3 docs/img/arquitectura_proyecto.py (el PNG docs/arquitectura.png se exporta del SVG)."""
from pathlib import Path

W, H = 1400, 735


def box(x, y, w, h, lines, cls):
    out = [f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" class="{cls}"/>']
    cy = y + h / 2 - (len(lines) - 1) * 9
    for i, t in enumerate(lines):
        fw = ' font-weight="600"' if i == 0 else ''
        out.append(f'<text x="{x + w / 2}" y="{cy + i * 18 + 4.5}" text-anchor="middle"{fw}>{t}</text>')
    return "\n".join(out)


def label(x, y, lines, anchor="middle"):
    return "\n".join(f'<text x="{x}" y="{y + i * 15}" text-anchor="{anchor}" class="lbl">{t}</text>'
                     for i, t in enumerate(lines))


def arrow(*pts, dash=False, cls="arr"):
    d = ' stroke-dasharray="6 4"' if dash else ''
    camino = " L".join(f"{x},{y}" for x, y in pts)
    return f'<path d="M{camino}" class="{cls}"{d} marker-end="url(#ah)"/>'


def banda(y, h, titulo):
    return (f'<rect x="12" y="{y}" width="{W - 24}" height="{h}" rx="10" class="grp"/>'
            f'<text x="28" y="{y + 22}" class="ttl">{titulo}</text>')


s = [f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" font-family="Helvetica, Arial, sans-serif" font-size="13" fill="#1f2933">
<defs><marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#52606d"/></marker></defs>
<style>
.grp{{fill:#fafafa;stroke:#9aa5b1;stroke-width:1.2}}
.ext{{fill:#f0f1f3;stroke:#7b8794;stroke-width:1.2}}
.tool{{fill:#e3ecfb;stroke:#3f6bb0;stroke-width:1.2}}
.data{{fill:#e4f3e7;stroke:#3f8a52;stroke-width:1.2}}
.hum{{fill:#fdf1dc;stroke:#c77c02;stroke-width:1.2}}
.arr{{stroke:#52606d;stroke-width:1.5;fill:none}}
.lbl{{font-size:12px;fill:#3e4c59}}
.ttl{{font-size:13px;font-weight:600;fill:#52606d}}
</style>
<rect width="{W}" height="{H}" fill="#ffffff"/>''']

# Banda 1: datos (PSet 2)
s.append(banda(12, 190, "1 · Datos (PSet 2): ingesta semanal, capas y OBT en Snowflake"))
s.append(box(30, 70, 130, 80, ["Kaggle", "M5 (CSV)"], "ext"))
s.append(box(200, 60, 200, 100, ["Kestra", "ingest_raw · load_sales_week", "transform (dbt + Spark)"], "tool"))
capas = [(440, ["BRONZE", "SALES_RAW (ancho)", "retries + backfill"]), (660, ["SILVER", "formato largo", "flags de calidad"]),
         (880, ["GOLD", "star schema", "fact: item × tienda × día"]), (1100, ["OBT", "OBT_SALES", "59,2 M filas"])]
for x, lines in capas:
    s.append(box(x, 60, 180, 100, lines, "data"))
s.append(arrow((160, 110), (198, 110)))
s.append(arrow((400, 110), (438, 110)))
s.append(arrow((620, 110), (658, 110))); s.append(label(639, 100, ["dbt"]))
s.append(arrow((840, 110), (878, 110))); s.append(label(859, 100, ["dbt"]))
s.append(arrow((1060, 110), (1098, 110))); s.append(label(1079, 100, ["Spark"]))

# Banda 2: modelado (PSet 3)
s.append(banda(214, 140, "2 · Modelado (PSet 3): experimentos y registro"))
s.append(box(880, 250, 200, 86, ["Notebooks 01–05", "3.000 series de clase A", "EDA · candidatos · tuning"], "tool"))
s.append(box(1130, 250, 240, 86, ["MLflow", "corridas + Model Registry", "m5-forecast-modelo@champion"], "tool"))
s.append(arrow((1190, 160), (1190, 200), (980, 200), (980, 248))); s.append(label(1000, 192, ["muestra"], "start"))
s.append(arrow((1080, 293), (1128, 293))); s.append(label(1104, 283, ["registra"]))

# Banda 3: producción (PSet 4)
s.append(banda(366, 357, "3 · Producción simulada (PSet 4): un lote = una semana"))
s.append(box(30, 420, 200, 96, ["Kestra", "produccion_lotes", "lee el lote, llama a la API"], "tool"))
s.append(box(30, 600, 200, 76, ["LOTES · TARGETS", "(Snowflake; target +1 lote)"], "data"))
s.append(box(300, 420, 220, 96, ["API FastAPI", "/predecir → «pedir N unidades»", "respaldo: ventas_28d / 4"], "tool"))
s.append(box(300, 600, 220, 76, ["GitHub Actions", "CI: pytest · CD: imagen GHCR"], "ext"))
s.append(box(590, 420, 220, 96, ["PREDICCIONES", "SOLICITUDES (Snowflake)", "versión + run_id por fila"], "data"))
s.append(box(590, 600, 220, 76, ["Grafana", "(copia en Postgres)"], "tool"))
s.append(box(880, 420, 200, 96, ["Kestra monitoreo", "sistema · modelo · datos", "PSI (KS, χ² de respaldo)"], "tool"))
s.append(box(880, 600, 200, 76, ["MONITOREO · DESEMPENO", "ALERTAS (Snowflake)"], "data"))
s.append(box(1130, 420, 240, 96, ["Kestra reentrenamiento", "challenger + regla de promoción", "lotes etiquetados, peso 20"], "tool"))
s.append(box(1130, 600, 240, 76, ["Persona responsable", "aprueba o rechaza (pausa)"], "hum"))

s.append(arrow((130, 598), (130, 518))); s.append(label(140, 562, ["lee"], "start"))
s.append(arrow((230, 468), (298, 468))); s.append(label(264, 458, ["3.000"])); s.append(label(264, 486, ["solicitudes"]))
s.append(arrow((410, 598), (410, 518))); s.append(label(420, 562, ["imagen"], "start"))
s.append(arrow((520, 468), (588, 468))); s.append(label(554, 458, ["registro"]))
s.append(arrow((810, 468), (878, 468)))
s.append(arrow((980, 518), (980, 598))); s.append(label(990, 562, ["guarda"], "start"))
s.append(arrow((878, 638), (812, 638))); s.append(label(845, 628, ["copia"]))
s.append(arrow((1080, 468), (1128, 468))); s.append(label(1104, 545, ["disparador: 2 lotes"]))
s.append(label(1104, 560, ["con wrmsse > 0,7857"]))
s.append(arrow((1250, 518), (1250, 598)))
s.append(arrow((1370, 650), (1388, 650), (1388, 293), (1372, 293))); s.append(label(1380, 548, ["si aprueba:"], "end"))
s.append(label(1380, 563, ["mueve @champion"], "end"))
# La API carga el alias champion del registro (y lo vuelve a revisar cada 30 s)
s.append(arrow((1150, 338), (1150, 396), (410, 396), (410, 418), dash=True))
s.append(label(760, 390, ["la API carga @champion (sin reconstruir la imagen)"]))
s.append('</svg>')

Path(__file__).with_name("arquitectura_proyecto.svg").write_text("\n".join(s))
print("ok")
