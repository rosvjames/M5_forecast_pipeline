"""Genera docs/img/modelo_dimensional.svg: star schema de GOLD (dbt/models/marts). Uso: python3 docs/img/modelo_dimensional.py"""
from pathlib import Path

W, H = 1100, 560


def tabla(x, y, w, titulo, filas, cls):
    h = 30 + 19 * len(filas) + 8
    out = [f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" class="{cls}"/>',
           f'<text x="{x + w / 2}" y="{y + 20}" text-anchor="middle" font-weight="600">{titulo}</text>',
           f'<line x1="{x}" y1="{y + 28}" x2="{x + w}" y2="{y + 28}" class="sep"/>']
    for i, f in enumerate(filas):
        out.append(f'<text x="{x + 10}" y="{y + 46 + i * 19}" class="col">{f}</text>')
    return "\n".join(out), h


def linea(x1, y1, x2, y2, txt, tx, ty):
    return (f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" class="rel"/>'
            f'<text x="{tx}" y="{ty}" text-anchor="middle" class="lbl">{txt}</text>')


s = [f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" font-family="Helvetica, Arial, sans-serif" font-size="13" fill="#1f2933">
<style>
.fact{{fill:#e3ecfb;stroke:#3f6bb0;stroke-width:1.4}}
.dim{{fill:#e4f3e7;stroke:#3f8a52;stroke-width:1.2}}
.sep{{stroke:#9aa5b1;stroke-width:1}}
.rel{{stroke:#52606d;stroke-width:1.4}}
.col{{font-family:Menlo, Consolas, monospace;font-size:12px}}
.lbl{{font-size:11.5px;fill:#3e4c59}}
.ttl{{font-size:13px;font-weight:600;fill:#52606d}}
</style>
<rect width="{W}" height="{H}" fill="#ffffff"/>
<text x="20" y="28" class="ttl">Esquema GOLD (Snowflake) · grano del hecho: un producto × una tienda × un día (59.181.090 filas)</text>''']

fact, hf = tabla(390, 120, 320, "fact_sales", [
    "PK date_key, item_id, store_id", "FK state_id (con date_key → SNAP)", "units · sell_price · revenue",
    "is_pre_launch · is_store_closed", "is_suspected_stockout_conservative", "is_suspected_stockout_nb",
    "is_sales_spike · week_idx (linaje)"], "fact")
s.append(fact)
dd, _ = tabla(30, 60, 290, "dim_date (1.969 filas)", [
    "PK date_key (YYYYMMDD)", "date · d · wm_yr_wk · week_seq", "event_name_1 · event_type_1",
    "is_christmas_closed", "is_forecast_horizon", "FK date_key_ly_364"], "dim")
s.append(dd)
di, _ = tabla(780, 60, 290, "dim_item (3.049 filas)", ["PK item_id", "dept_id · cat_id"], "dim")
s.append(di)
ds, _ = tabla(780, 400, 290, "dim_store (10 filas)", ["PK store_id", "state_id"], "dim")
s.append(ds)
dds, _ = tabla(30, 400, 290, "dim_date_state (5.907 filas)", ["PK date_key, state_id", "is_snap"], "dim")
s.append(dds)

s.append(linea(320, 140, 390, 160, "date_key", 352, 140))
s.append(linea(710, 150, 780, 110, "item_id", 750, 120))
s.append(linea(710, 270, 780, 420, "store_id", 762, 340))
s.append(linea(320, 420, 390, 270, "date_key + state_id", 300, 345))
s.append(f'<text x="550" y="{530}" text-anchor="middle" class="lbl">Todas las relaciones son muchos a uno desde '
         f'fact_sales; el precio se unió por (item, store, wm_yr_wk) en Silver, con test de unicidad.</text>')
s.append(f'<text x="550" y="{548}" text-anchor="middle" class="lbl">Spark une el hecho con las cuatro '
         f'dimensiones y escribe OBT.OBT_SALES con el mismo grano y el mismo conteo de filas.</text>')
s.append('</svg>')
Path(__file__).with_name("modelo_dimensional.svg").write_text("\n".join(s))
print("ok")
