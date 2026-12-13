"""Construye docs/PSet4_presentacion_<apellidos>.pdf: presentación ejecutiva de 12 diapositivas (11 + anexo).

Lee las cifras lote por lote de docs/desempeno.csv, dibuja los gráficos en SVG, escribe presentacion.html
y lo imprime con Microsoft Edge en modo headless (o Chrome con EDGE=...).
    python3 docs/presentacion/construir_presentacion.py   (desde proyecto_final/)
"""
import csv
import os
import subprocess
import tempfile
import time
from pathlib import Path

AQUI = Path(__file__).resolve().parent
DOCS = AQUI.parent
SALIDA = DOCS / "PSet4_presentacion_Soto_Tulcan_Avalos_Quiroga_Bucheli.pdf"
EDGE = os.environ.get("EDGE", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge")

NAVY, TEAL, GRIS, NARANJA, ROJO, TINTA = "#14284b", "#1f8a6e", "#98a2ae", "#d9772b", "#b8402f", "#1f2933"


def num(x, d=2):
    return f"{x:,.{d}f}".replace(",", "X").replace(".", ",").replace("X", ".")


# ---------- datos ----------
filas = [r for r in csv.DictReader(open(DOCS / "desempeno.csv")) if r["segmento"] == "TOTAL"]
lotes = sorted({int(r["lote"]) for r in filas})
dato = {(int(r["lote"]), r["predictor"]): r for r in filas}
exc = {p: [float(dato[(l, p)]["exceso_igual_servicio_usd"]) for l in lotes] for p in ("modelo", "regla")}
srv = {p: [float(dato[(l, p)]["servicio"]) for l in lotes] for p in ("modelo", "regla")}
falt = {p: [float(dato[(l, p)]["faltante_usd"]) for l in lotes] for p in ("modelo", "regla")}

est = slice(0, 5)  # lotes 1–5: demanda estable
m_est = sum(exc["modelo"][est]) / 5
r_est = sum(exc["regla"][est]) / 5
ahorro_est = r_est - m_est
ahorro_pct = ahorro_est / r_est * 100
f_m, f_r = sum(falt["modelo"][est]) / 5, sum(falt["regla"][est]) / 5
ahorro_todo = sum(r - m for r, m in zip(exc["regla"], exc["modelo"])) / len(lotes)
gana = sum(m < r for m, r in zip(exc["modelo"], exc["regla"]))
peor = [(l, m - r) for l, m, r in zip(lotes, exc["modelo"], exc["regla"]) if m >= r]
assert len(lotes) == 12 and gana == 11 and len(peor) == 1


# ---------- gráficos ----------
def grafico_exceso():
    W, H, x0, x1, y0, y1 = 1136, 380, 64, 990, 44, 326
    lo, hi = 40, 75
    X = lambda l: x0 + (l - 1) * (x1 - x0) / 11
    Y = lambda v: y1 - (v - lo) * (y1 - y0) / (hi - lo)
    s = [f'<svg viewBox="0 0 {W} {H}" width="{W}" height="{H}" font-family="Avenir Next, Helvetica, sans-serif">']
    s.append(f'<rect x="{X(5.5)}" y="{y0 - 10}" width="{X(12) - X(5.5) + 24}" height="{y1 - y0 + 10}" fill="#f6e3d1"/>')
    s.append(f'<text x="{X(5.5)}" y="{y0 - 20}" font-size="15" fill="{NARANJA}" font-weight="600">La demanda de alimentos sube 40 % y sigue creciendo</text>')
    for v in range(40, 76, 5):
        s.append(f'<line x1="{x0}" x2="{x1 + 24}" y1="{Y(v)}" y2="{Y(v)}" stroke="#ddd8cf" stroke-width="1"/>')
        s.append(f'<text x="{x0 - 10}" y="{Y(v) + 5}" font-size="14" fill="#6b7480" text-anchor="end">{v}</text>')
    for l in lotes:
        s.append(f'<text x="{X(l)}" y="{y1 + 24}" font-size="14" fill="#6b7480" text-anchor="middle">{l}</text>')
    s.append(f'<text x="{(x0 + x1) / 2}" y="{y1 + 48}" font-size="14" fill="#6b7480" text-anchor="middle">Semana</text>')
    # modelos nuevos en uso
    for l, txt in ((9, "1.er modelo"), (11, "2.º modelo")):
        s.append(f'<line x1="{X(l) - 14}" x2="{X(l) - 14}" y1="{y0}" y2="{y1}" stroke="{NAVY}" stroke-dasharray="4 4" stroke-width="1.5"/>')
        s.append(f'<text x="{X(l) - 22}" y="{Y(44)}" font-size="13" fill="{NAVY}" text-anchor="end">{txt}</text>')
        s.append(f'<text x="{X(l) - 22}" y="{Y(44) + 17}" font-size="13" fill="{NAVY}" text-anchor="end">nuevo en uso</text>')
    for p, color, ancho in (("regla", GRIS, 3), ("modelo", TEAL, 4.5)):
        pts = " ".join(f"{X(l)},{Y(v)}" for l, v in zip(lotes, exc[p]))
        s.append(f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="{ancho}" stroke-linejoin="round"/>')
        for l, v in zip(lotes, exc[p]):
            s.append(f'<circle cx="{X(l)}" cy="{Y(v)}" r="{5 if p == "modelo" else 4}" fill="{color}"/>')
    s.append(f'<text x="{X(12) + 14}" y="{Y(exc["regla"][-1]) - 6}" font-size="17" fill="#6b7480" font-weight="600">Regla actual</text>')
    s.append(f'<text x="{X(12) + 14}" y="{Y(exc["modelo"][-1]) + 20}" font-size="17" fill="{TEAL}" font-weight="700">Modelo</text>')
    # brecha en régimen estable
    s.append(f'<text x="{X(3)}" y="{Y(r_est) - 18}" font-size="16" fill="{TEAL}" font-weight="700" text-anchor="middle">{num(ahorro_est)} USD menos por semana</text>')
    l11, d11 = peor[0]
    s.append(f'<text x="{X(l11) - 22}" y="{Y(exc["modelo"][l11 - 1]) - 4}" font-size="13" fill="{ROJO}" text-anchor="end">única semana peor: +{num(d11)}</text>')
    s.append("</svg>")
    return "".join(s)


def grafico_servicio():
    W, H, x0, x1, y0, y1 = 540, 300, 52, 470, 14, 250
    lo, hi = 0.80, 1.00
    X = lambda l: x0 + (l - 1) * (x1 - x0) / 11
    Y = lambda v: y1 - (v - lo) * (y1 - y0) / (hi - lo)
    s = [f'<svg viewBox="0 0 {W} {H}" width="{W}" height="{H}" font-family="Avenir Next, Helvetica, sans-serif">']
    s.append(f'<rect x="{X(5.5)}" y="{y0}" width="{X(12) - X(5.5) + 14}" height="{y1 - y0}" fill="#f6e3d1"/>')
    for v in (0.80, 0.85, 0.90, 0.95, 1.00):
        s.append(f'<line x1="{x0}" x2="{x1 + 14}" y1="{Y(v)}" y2="{Y(v)}" stroke="#ddd8cf"/>')
        s.append(f'<text x="{x0 - 8}" y="{Y(v) + 5}" font-size="13" fill="#6b7480" text-anchor="end">{int(round(v * 100))} %</text>')
    s.append(f'<line x1="{x0}" x2="{x1 + 14}" y1="{Y(0.95)}" y2="{Y(0.95)}" stroke="{NAVY}" stroke-width="2" stroke-dasharray="6 4"/>')
    s.append(f'<text x="{X(7)}" y="{Y(0.95) - 8}" font-size="13" fill="{NAVY}" font-weight="600">meta 95 %</text>')
    s.append(f'<line x1="{x0}" x2="{x1 + 14}" y1="{Y(0.90)}" y2="{Y(0.90)}" stroke="{ROJO}" stroke-width="1.5" stroke-dasharray="3 4"/>')
    s.append(f'<text x="{X(6.4)}" y="{Y(0.90) - 8}" font-size="13" fill="{ROJO}">alerta 90 %</text>')
    for p, color, ancho in (("regla", GRIS, 2.5), ("modelo", TEAL, 4)):
        pts = " ".join(f"{X(l)},{Y(v)}" for l, v in zip(lotes, srv[p]))
        s.append(f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="{ancho}" stroke-linejoin="round"/>')
    for l in (1, 6, 12):
        s.append(f'<text x="{X(l)}" y="{y1 + 22}" font-size="13" fill="#6b7480" text-anchor="middle">sem. {l}</text>')
    s.append("</svg>")
    return "".join(s)


def diagrama():
    W, H = 1136, 340

    def caja(x, y, w, h, titulo, sub, color=NAVY, relleno="#ffffff"):
        return (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="{relleno}" stroke="{color}" stroke-width="2.5"/>'
                f'<text x="{x + w / 2}" y="{y + h / 2 - (6 if sub else -6)}" font-size="19" font-weight="700" fill="{color}" text-anchor="middle">{titulo}</text>'
                + (f'<text x="{x + w / 2}" y="{y + h / 2 + 20}" font-size="15" fill="#4a5562" text-anchor="middle">{sub}</text>' if sub else ""))

    def flecha(x1, y1, x2, y2, color="#4a5562"):
        return f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" stroke-width="2.5" marker-end="url(#p)"/>'

    s = [f'<svg viewBox="0 0 {W} {H}" width="{W}" height="{H}" font-family="Avenir Next, Helvetica, sans-serif">',
         '<defs><marker id="p" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto">'
         '<path d="M0,0 L10,5 L0,10 z" fill="#4a5562"/></marker></defs>']
    s.append('<text x="0" y="22" font-size="15" fill="#6b7480" font-weight="600" letter-spacing="1">CADA LUNES</text>')
    s.append(caja(0, 40, 236, 92, "Ventas de la semana", "10 tiendas, 3.000 productos-tienda"))
    s.append(flecha(236, 86, 290, 86))
    s.append(caja(292, 40, 250, 92, "Pronóstico + colchón", "demanda de los próximos 7 días", TEAL))
    s.append(flecha(542, 86, 596, 86))
    s.append(caja(598, 40, 236, 92, "Orden «pedir N»", "una por producto y tienda", TEAL))
    s.append(flecha(834, 86, 888, 86))
    s.append(caja(890, 40, 246, 92, "Responsable", "revisa las categorías con alerta", NARANJA, "#fbefe4"))
    s.append('<text x="0" y="214" font-size="15" fill="#6b7480" font-weight="600" letter-spacing="1">CADA SEMANA, EN PARALELO</text>')
    s.append(caja(0, 232, 236, 92, "Vigilancia", "datos, error y servicio"))
    s.append(flecha(236, 278, 290, 278))
    s.append(caja(292, 232, 250, 92, "Alerta", "2 semanas con error alto", ROJO))
    s.append(flecha(542, 278, 596, 278))
    s.append(caja(598, 232, 236, 92, "Modelo candidato", "entrenado con lo reciente"))
    s.append(flecha(834, 278, 888, 278))
    s.append(caja(890, 232, 246, 92, "Aprobación", "una persona decide", NARANJA, "#fbefe4"))
    # la aprobación cambia el modelo que pronostica
    s.append(f'<path d="M1013,232 L1013,182 L417,182 L417,138" fill="none" stroke="{NARANJA}" stroke-width="2.5" stroke-dasharray="7 5" marker-end="url(#p)"/>')
    s.append(f'<text x="715" y="172" font-size="15" fill="{NARANJA}" text-anchor="middle">si aprueba, el modelo nuevo pronostica desde la semana siguiente</text>')
    s.append("</svg>")
    return "".join(s)


# ---------- diapositivas ----------
def pie(n, oscuro=False):
    c = "#9fb0c8" if oscuro else "#8a929c"
    return f'<div class="pie" style="color:{c}"><span>Reposición semanal con pronóstico de demanda · PSet 4</span><span>{n}</span></div>'


D = []

D.append(f"""
<section class="s oscuro">
  <div class="k" style="color:#7fd1b6">Proyecto final · Ciencia de Datos · USFQ</div>
  <h1 class="portada">Pedir lo justo cada lunes</h1>
  <p class="sub">Pronóstico de demanda para la reposición semanal de 3.000 combinaciones de producto y tienda</p>
  <div class="gancho"><b>−{num(ahorro_pct, 1)} %</b><span>de inventario con el mismo servicio al cliente,<br>en 12 semanas de operación simulada</span></div>
  <p class="autores">Isabella Tulcán · Gabriel Ávalos · Keoma Quiroga · David Bucheli · James Soto<br>12 de diciembre de 2026</p>
  {pie(1, True)}
</section>""")

D.append(f"""
<section class="s">
  <div class="k">El problema</div>
  <h1>Cada lunes, el responsable de abastecimiento decide cuánto pedir de cada producto en cada tienda</h1>
  <div class="dos">
    <div class="tarjeta" style="border-top-color:{NARANJA}"><h3>Si pide de más</h3>
      <p>El dinero queda inmovilizado en bodega, ocupa espacio y, en alimentos, se pierde por merma.</p>
      <p class="quien">Lo pagan abastecimiento y finanzas.</p></div>
    <div class="tarjeta" style="border-top-color:{ROJO}"><h3>Si pide de menos</h3>
      <p>El cliente no encuentra el producto y la tienda pierde la venta y su margen.</p>
      <p class="quien">Lo pagan el cliente y la tienda. <b>Es el error caro.</b></p></div>
  </div>
  <div class="banda"><b>Hoy se usa una regla:</b> «lo vendido en las últimas 4 semanas, dividido para 4». Es fácil de aplicar,
  pero se atrasa cuando la demanda sube o baja.</div>
  <div class="datos"><span><b>10</b> tiendas en California, Texas y Wisconsin</span><span><b>3.000</b> productos-tienda entre los que más venden (el 80 % del ingreso)</span><span><b>1</b> decisión por semana</span></div>
  {pie(2)}
</section>""")

D.append(f"""
<section class="s">
  <div class="k">Qué cambió en la decisión</div>
  <h1>El responsable ya no calcula: recibe la orden lista y revisa solo lo que se sale de lo normal</h1>
  <div class="cambio">
    <table class="ta">
      <tr><th></th><th>Antes</th><th>Ahora</th></tr>
      <tr><td>Cuánto pedir</td><td>La misma regla para todos los productos</td><td><b>Pronóstico de la semana siguiente más un colchón</b> calibrado por departamento para que 95 de cada 100 clientes encuentren el producto</td></tr>
      <tr><td>Qué recibe</td><td>Un promedio que él convierte en pedido</td><td><b>La orden: «pedir 20 unidades»</b>, ya descontado lo que hay en bodega</td></tr>
      <tr><td>Rol de la persona</td><td>Revisar toda la salida</td><td><b>Aprobar cada cambio de modelo</b> y revisar las categorías con alerta</td></tr>
    </table>
    <div class="ejemplo">
      <div class="k" style="margin:0 0 10px">Ejemplo real</div>
      <p class="ej-t">Alimentos · tienda CA_1</p>
      <div class="fila"><span>Ventas esperadas</span><b>19 u</b></div>
      <div class="fila"><span>+ Colchón de seguridad</span><b>11 u</b></div>
      <div class="fila"><span>− En bodega</span><b>10 u</b></div>
      <div class="orden">Pedir 20 unidades</div>
    </div>
  </div>
  <p class="nota">Frente al pitch: el horizonte pasó de 28 a 7 días porque la orden se decide cada semana, y el éxito se mide en dólares de inventario
  con el mismo servicio, no en faltantes simulados.</p>
  {pie(3)}
</section>""")

D.append(f"""
<section class="s">
  <div class="k">Valor generado</div>
  <h1>Con el mismo servicio al cliente, el modelo necesita {num(ahorro_pct, 1)} % menos inventario que la regla actual</h1>
  <div class="valor">
    <div class="grande"><b>{num(ahorro_est)} USD</b><span>menos inventario por producto-tienda, cada semana</span>
      <small>{num(m_est)} frente a {num(r_est)} USD en las semanas 1 a 5, con demanda estable</small></div>
    <div class="stats">
      <div><b>95 %</b><span>de los clientes encuentra el producto con ambos métodos: el ahorro no se paga con faltantes.</span></div>
      <div><b>−{num((f_r - f_m) / f_r * 100, 0)} %</b><span>de venta perdida por faltantes ({num(f_m)} frente a {num(f_r)} USD por producto-tienda y semana).</span></div>
      <div><b>≈ {num(round(ahorro_todo * 3000, -2), 0)} USD</b><span>menos inventario inmovilizado en las 3.000 series, en promedio de las 12 semanas. Mantenerlo
      cuesta ≈ 1.900 USD al año (supuesto: 25 % anual).</span></div>
    </div>
  </div>
  <p class="nota">No reponer no es alternativa: perdería entre 57 y 61 USD de venta por producto-tienda y semana. Los datos no traen costos,
  así que el inventario se valora a precio de venta.</p>
  {pie(4)}
</section>""")

D.append(f"""
<section class="s">
  <div class="k">12 semanas de operación simulada</div>
  <h1>El modelo pidió menos inventario que la regla en {gana} de 12 semanas, incluso con un cambio fuerte de la demanda</h1>
  <div class="graf">{grafico_exceso()}</div>
  <p class="nota" style="margin-top:4px">Inventario que sobra con el mismo servicio, en USD por producto-tienda y semana. Desde la semana 6 la demanda de alimentos
  sube 40 % y crece 5 % cada semana, como si cerrara un competidor cercano: lo provocamos a propósito para probar las alertas.</p>
  {pie(5)}
</section>""")

D.append(f"""
<section class="s">
  <div class="k">El cambio de demanda</div>
  <h1>El sistema detectó el cambio y propuso modelos nuevos, pero el servicio no volvió al 95 %</h1>
  <div class="dos" style="grid-template-columns: 1fr 540px; gap:40px; margin-top:0">
    <div class="linea">
      <div><b>Semana 6</b><span>Alimentos venden 40 % más. Nadie lo podía prever: el servicio cae a 83 % con ambos métodos.</span></div>
      <div><b>Semana 7</b><span>Alerta: los datos de alimentos ya no se parecen a los históricos y el error del pronóstico sube.</span></div>
      <div><b>Semana 8</b><span>Segunda semana con error alto: el sistema entrena un modelo nuevo y espera. Una persona lo aprueba y opera desde la semana 9, sin detener el servicio.</span></div>
      <div><b>Semanas 10 y 12</b><span>Dos propuestas más: una aprobada y otra rechazada, porque ahorraba solo 0,25 USD, menos que la variación normal entre semanas (0,70 USD).</span></div>
    </div>
    <div><div class="mini-t">Clientes que encuentran el producto <span style="color:#1f8a6e;margin-left:14px">━ Modelo</span> <span style="color:#98a2ae;margin-left:8px">━ Regla</span></div>{grafico_servicio()}</div>
  </div>
  <div class="banda" style="background:#f6e3d1;color:#6b3a12;margin-top:14px;font-size:17.5px;padding:14px 22px"><b>Por qué no se recuperó:</b> el colchón de seguridad se calibró antes del cambio y cada
  modelo nuevo lo heredó. En alimentos, 24 de cada 100 clientes no encontraron el producto. Corregirlo es el primer ajuste que recomendamos.</div>
  {pie(6)}
</section>""")

D.append(f"""
<section class="s">
  <div class="k">Cómo funciona</div>
  <h1>Cada semana el sistema produce las órdenes solo; una persona interviene en dos puntos</h1>
  <div class="graf" style="margin-top:30px">{diagrama()}</div>
  <p class="nota">En naranja, las decisiones de una persona. Todo se levanta con un solo comando y cada orden queda registrada con la versión
  del modelo que la produjo. El diagrama técnico está en el anexo.</p>
  {pie(7)}
</section>""")

D.append(f"""
<section class="s">
  <div class="k">Controles</div>
  <h1>Ningún modelo nuevo entra sin aprobación, y volver atrás toma 3 segundos</h1>
  <div class="tres">
    <div class="tarjeta" style="border-top-color:{NARANJA}"><b class="cifra">2 de 3</b>
      <p>propuestas de modelo aprobadas. La rechazada pronosticaba mejor, pero ahorraba solo 0,25 USD: no justificaba el cambio.</p></div>
    <div class="tarjeta" style="border-top-color:{NAVY}"><b class="cifra">3 s</b>
      <p>para volver a la versión anterior del modelo, sin reinstalar nada (mediana de 3 pruebas: 2,8 s).</p></div>
    <div class="tarjeta" style="border-top-color:{TEAL}"><b class="cifra">1 clic</b>
      <p>para que la regla actual reemplace al modelo de inmediato. Las órdenes siguen saliendo, con el mismo formato.</p></div>
  </div>
  <div class="banda">Cada orden queda registrada con la versión que la produjo: cualquier pedido se puede auditar hasta los datos con que se entrenó ese modelo.</div>
  {pie(8)}
</section>""")

D.append(f"""
<section class="s">
  <div class="k">Riesgos</div>
  <h1>Qué riesgos quedan y cómo los vigilamos cada semana</h1>
  <table class="ta riesgos">
    <tr><th>Riesgo</th><th>Señal que lo detecta</th><th>Respuesta</th></tr>
    <tr><td><b>Cambio brusco de la demanda</b> (competidor, promoción)</td><td>Menos de 90 de cada 100 clientes encuentran el producto en una semana</td><td>Aviso a abastecimiento: subir el colchón a mano mientras se prepara un modelo nuevo</td></tr>
    <tr><td><b>El modelo deja de ganarle a la regla</b></td><td>Dos semanas seguidas pidiendo más inventario que la regla, aun después de actualizarlo</td><td>Se activa el interruptor: la regla actual vuelve a dar las órdenes</td></tr>
    <tr><td><b>Datos de entrada rotos</b></td><td>Productos o tiendas desconocidos, datos faltantes o valores fuera de lo habitual</td><td>Aviso al equipo de datos antes de entrenar nada con esos datos</td></tr>
    <tr><td><b>Faltantes concentrados</b> en un grupo</td><td>Alimentos en Wisconsin: 6,1 USD de faltante por semana, frente a 4,4–4,9 en los otros estados</td><td>Leer el servicio por categoría y estado: un faltante de alimentos pesa más en un hogar que depende de ayuda alimentaria</td></tr>
    <tr><td><b>Las ventas no son la demanda</b></td><td>Cuando un producto se agota, la venta perdida no queda registrada</td><td>El servicio real puede ser menor que el medido: se necesitan datos de inventario</td></tr>
  </table>
  {pie(9)}
</section>""")

D.append(f"""
<section class="s">
  <div class="k">Recomendación</div>
  <h1>Recomendamos ajustar el modelo y probarlo en un piloto antes de escalar</h1>
  <div class="pasos">
    <div><span class="n">1</span><b>Ajustar</b><p>Recalibrar el colchón de seguridad cada vez que se actualiza el modelo. Es la causa de que el servicio no se recuperara.</p></div>
    <div><span class="n">2</span><b>Piloto de 8 semanas</b><p>En tiendas reales, con la regla como respaldo y aprobación humana. Éxito: 95 % de servicio con menos inventario que la regla en al menos 6 de las 8 semanas.</p></div>
    <div><span class="n">3</span><b>Escalar</b><p>A los productos de baja rotación (el 20 % restante del ingreso), que hoy no están evaluados.</p></div>
  </div>
  <div class="dos chica" style="margin-top:18px">
    <div class="tarjeta"><h3>Qué se necesita</h3><ul>
      <li>Inventario real y costo de compra por producto.</li>
      <li>Calendario de promociones y de aperturas o cierres de competidores.</li>
      <li>Un responsable que apruebe cada cambio de modelo.</li>
      <li>Servidores estables: hoy todo corre en un equipo local.</li></ul></div>
    <div class="tarjeta" style="border-top-color:{TEAL}"><h3>Por qué no retirarlo</h3>
      <p>Ganó a la regla en {gana} de 12 semanas, incluso con el cambio de demanda, y si deja de hacerlo se vuelve a la regla en un clic.
      El riesgo de seguir es bajo; el de no ajustar el colchón, no.</p></div>
  </div>
  {pie(10)}
</section>""")

D.append(f"""
<section class="s oscuro">
  <div class="k" style="color:#7fd1b6">En resumen</div>
  <h1 style="color:#fff">¿Valió la pena actuar según la predicción? Sí, con condiciones.</h1>
  <div class="resumen">
    <div><b>Con demanda estable</b><span>{num(ahorro_pct, 1)} % menos inventario con el mismo 95 % de servicio y menos faltantes que la regla.</span></div>
    <div><b>Con un cambio fuerte</b><span>Sigue necesitando menos inventario ({gana} de 12 semanas), pero ningún método sostiene el servicio: hay que ajustar el colchón.</span></div>
    <div><b>Con control</b><span>Una persona aprueba cada cambio, volver atrás toma 3 segundos y la regla actual siempre está a un clic.</span></div>
  </div>
  <div class="paso"><b>Siguiente paso</b>Ajustar el colchón de seguridad y lanzar un piloto de 8 semanas en tiendas reales.</div>
  {pie(11, True)}
</section>""")

D.append(f"""
<section class="s">
  <div class="k">Anexo · detalle técnico</div>
  <h1 style="font-size:30px">Arquitectura y métricas técnicas, cada una con su consecuencia</h1>
  <div class="dos" style="grid-template-columns: 640px 1fr; gap:28px; margin-top:12px">
    <div><img src="../arquitectura.png" style="width:640px;border:1px solid #ddd8cf;border-radius:6px">
      <p class="nota" style="margin-top:6px">Datos (Kaggle → Snowflake: Bronze, Silver, Gold → OBT con Spark), modelado (MLflow) y producción
      (Kestra, API FastAPI, monitoreo y Grafana), en un solo <i>docker compose</i>.</p></div>
    <table class="ta anexo">
      <tr><th>Métrica técnica</th><th>Consecuencia de negocio</th></tr>
      <tr><td>Error del pronóstico (WRMSSE): 0,755 frente a 0,816 de la regla</td><td>Un error 7,5 % menor permite un colchón más chico con el mismo servicio</td></tr>
      <tr><td>Deriva de datos (PSI &gt; 0,25 en alimentos)</td><td>Los datos cambiaron: el equipo revisa la fuente antes de reentrenar</td></tr>
      <tr><td>Reentrenamiento: error &gt; 0,786 dos semanas seguidas</td><td>Se propone un modelo nuevo solo si la caída se sostiene</td></tr>
      <tr><td>Promoción: ahorro &gt; 0,70 USD (variación normal)</td><td>Solo se cambia de modelo si el ahorro no es ruido</td></tr>
      <tr><td>Latencia p95 de 62–67 ms; 0 errores de servidor</td><td>Las 3.000 órdenes de la semana salen en segundos</td></tr>
    </table>
  </div>
  {pie(12)}
</section>""")

CSS = f"""
@page {{ size: 1280px 720px; margin: 0; }}
* {{ box-sizing: border-box; }}
html, body {{ margin: 0; -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
body {{ font-family: "Avenir Next", Helvetica, sans-serif; color: {TINTA}; }}
.s {{ width: 1280px; height: 720px; position: relative; overflow: hidden; page-break-after: always; background: #f7f5f0; padding: 52px 72px 60px; }}
.s.oscuro {{ background: {NAVY}; color: #fff; }}
.k {{ font-size: 15px; font-weight: 600; letter-spacing: .09em; text-transform: uppercase; color: {TEAL}; margin-bottom: 12px; }}
h1 {{ font-size: 36px; line-height: 1.16; font-weight: 700; color: {NAVY}; margin: 0 0 26px; max-width: 1080px; letter-spacing: -.01em; }}
h1.portada {{ font-size: 68px; color: #fff; margin: 90px 0 16px; }}
.sub {{ font-size: 27px; color: #cdd8e8; margin: 0; max-width: 900px; line-height: 1.3; }}
.gancho {{ display: flex; align-items: center; gap: 24px; margin-top: 54px; border-left: 5px solid #7fd1b6; padding-left: 24px; }}
.gancho b {{ font-size: 64px; color: #7fd1b6; }}
.gancho span {{ font-size: 21px; color: #e6edf5; line-height: 1.35; }}
.autores {{ position: absolute; bottom: 58px; left: 72px; font-size: 17px; color: #9fb0c8; line-height: 1.5; margin: 0; }}
.pie {{ position: absolute; left: 72px; right: 72px; bottom: 22px; display: flex; justify-content: space-between; font-size: 13px; }}
.dos {{ display: grid; grid-template-columns: 1fr 1fr; gap: 28px; }}
.tres {{ display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 26px; margin-top: 10px; }}
.tarjeta {{ background: #fff; border-top: 6px solid {NAVY}; border-radius: 8px; padding: 22px 26px; box-shadow: 0 1px 3px rgba(0,0,0,.06); }}
.tarjeta h3 {{ margin: 0 0 10px; font-size: 24px; color: {NAVY}; }}
.tarjeta p, .tarjeta li {{ font-size: 19px; line-height: 1.4; margin: 0 0 8px; }}
.tarjeta ul {{ margin: 0; padding-left: 22px; }}
.chica .tarjeta {{ padding: 16px 24px; }}
.chica .tarjeta p, .chica .tarjeta li {{ font-size: 17px; margin-bottom: 5px; }}
.chica .tarjeta h3 {{ font-size: 21px; margin-bottom: 8px; }}
.tarjeta .quien {{ color: #5b6570; font-size: 17px; margin: 12px 0 0; }}
.cifra {{ display: block; font-size: 54px; color: {NAVY}; margin-bottom: 8px; }}
.banda {{ margin-top: 26px; background: #e7ecf2; color: {NAVY}; border-radius: 8px; padding: 18px 24px; font-size: 19px; line-height: 1.4; }}
.datos {{ display: grid; grid-template-columns: 1fr 1.25fr 1fr; gap: 36px; margin-top: 30px; font-size: 17px; color: #4a5562; line-height: 1.35; }}
.datos b {{ display: block; font-size: 34px; color: {NAVY}; margin-bottom: 2px; }}
.cambio {{ display: grid; grid-template-columns: 1fr 330px; gap: 32px; align-items: start; }}
.ta {{ border-collapse: collapse; width: 100%; font-size: 18px; background: #fff; border-radius: 8px; overflow: hidden; }}
.ta th {{ background: {NAVY}; color: #fff; text-align: left; padding: 12px 16px; font-size: 17px; }}
.ta td {{ padding: 13px 16px; border-bottom: 1px solid #ebe7df; vertical-align: top; line-height: 1.35; }}
.ta td:first-child {{ color: {NAVY}; font-weight: 600; }}
.cambio .ta td:nth-child(2) {{ color: #6b7480; width: 24%; }}
.cambio .ta td:first-child {{ width: 19%; }}
.riesgos td {{ font-size: 16.5px; padding: 11px 16px; }}
.riesgos td:first-child {{ font-weight: 400; width: 27%; }}
.anexo td {{ font-size: 15.5px; padding: 10px 14px; }}
.anexo td:first-child {{ font-weight: 400; color: {TINTA}; }}
.ejemplo {{ background: #fff; border-radius: 8px; padding: 22px 24px; border: 2px solid {TEAL}; }}
.ej-t {{ font-size: 20px; font-weight: 700; color: {NAVY}; margin: 0 0 14px; }}
.fila {{ display: flex; justify-content: space-between; white-space: nowrap; font-size: 19px; padding: 6px 0; border-bottom: 1px dashed #d8d3c9; }}
.orden {{ margin-top: 16px; background: {TEAL}; color: #fff; font-weight: 700; font-size: 23px; text-align: center; border-radius: 6px; padding: 12px; }}
.nota {{ font-size: 15px; color: #5b6570; line-height: 1.4; margin: 20px 0 0; max-width: 1120px; }}
.valor {{ display: grid; grid-template-columns: 440px 1fr; gap: 44px; align-items: start; }}
.grande {{ background: {NAVY}; color: #fff; border-radius: 10px; padding: 34px 32px; }}
.grande b {{ display: block; font-size: 74px; color: #7fd1b6; line-height: 1; }}
.grande span {{ display: block; font-size: 24px; margin-top: 14px; line-height: 1.3; }}
.grande small {{ display: block; font-size: 16px; color: #9fb0c8; margin-top: 16px; line-height: 1.4; }}
.stats > div {{ display: grid; grid-template-columns: 250px 1fr; gap: 18px; align-items: baseline; padding: 14px 0; border-bottom: 1px solid #ddd8cf; }}
.stats b {{ font-size: 36px; color: {TEAL}; white-space: nowrap; }}
.stats span {{ font-size: 18px; line-height: 1.4; }}
.graf {{ margin-top: 0; }}
.linea > div {{ display: grid; grid-template-columns: 150px 1fr; gap: 14px; padding: 8px 0; border-bottom: 1px solid #ddd8cf; }}
.linea b {{ color: {NARANJA}; font-size: 18px; }}
.linea span {{ font-size: 16.5px; line-height: 1.38; }}
.mini-t {{ font-size: 16px; font-weight: 600; color: {NAVY}; margin: 6px 0 0 52px; }}
.pasos {{ display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 24px; }}
.pasos > div {{ background: #fff; border-radius: 8px; padding: 20px 24px; position: relative; }}
.pasos .n {{ display: inline-block; width: 34px; height: 34px; border-radius: 50%; background: {TEAL}; color: #fff; text-align: center; line-height: 34px; font-weight: 700; margin-right: 10px; }}
.pasos b {{ font-size: 23px; color: {NAVY}; }}
.pasos p {{ font-size: 17px; line-height: 1.38; margin: 10px 0 0; }}
.resumen {{ display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 32px; margin-top: 56px; }}
.resumen > div {{ border-top: 4px solid #7fd1b6; padding-top: 18px; }}
.paso {{ margin-top: 64px; background: #1f8a6e; border-radius: 10px; padding: 22px 30px; font-size: 24px; color: #fff; }}
.paso b {{ display: block; font-size: 15px; letter-spacing: .09em; text-transform: uppercase; color: #d4f1e6; margin-bottom: 6px; }}
.resumen b {{ display: block; font-size: 25px; color: #7fd1b6; margin-bottom: 12px; }}
.resumen span {{ font-size: 22px; line-height: 1.45; color: #e6edf5; }}
"""

html = f"""<!doctype html><html lang="es"><head><meta charset="utf-8">
<title>PSet 4 — Presentación ejecutiva</title><style>{CSS}</style></head><body>{''.join(D)}</body></html>"""
html = html.replace(" %", "\u00a0%")
(AQUI / "presentacion.html").write_text(html, encoding="utf-8")

with tempfile.TemporaryDirectory() as tmp:
    pdf = Path(tmp) / "p.pdf"
    p = subprocess.Popen([EDGE, "--headless=new", "--disable-gpu", f"--user-data-dir={tmp}/perfil", "--no-pdf-header-footer",
                          f"--print-to-pdf={pdf}", (AQUI / "presentacion.html").as_uri()],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(60):
        if pdf.exists() and pdf.stat().st_size > 0:
            break
        time.sleep(1)
    time.sleep(2)
    p.kill()
    SALIDA.write_bytes(pdf.read_bytes())
paginas = subprocess.run(["pdfinfo", str(SALIDA)], capture_output=True, text=True).stdout
print([l for l in paginas.splitlines() if l.startswith("Pages")][0], "→", SALIDA)
