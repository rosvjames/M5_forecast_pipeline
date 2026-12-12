import { useEffect, useState } from 'react'
import { leerProducto, predecir } from './api.js'
import { AvisoRespaldo, enlaceLista, enlaceProducto } from './App.jsx'
import { dec1, dec2, familia, miles, r1 } from './formato.js'
import { Der, Izq } from './iconos.jsx'

const NOMBRES = { inventario_actual: 'El inventario', ventas_7d: 'Lo vendido' }

// Texto del campo → valor para la API. No se valida aquí: lo valida la API y su respuesta 422 se muestra tal cual.
function aNumero(texto) {
  const t = texto.trim().replace(',', '.')
  const n = Number(t)
  return t === '' || Number.isNaN(n) ? texto : n
}

// Mensaje para el encargado a partir del detalle del 422; el literal de la API se muestra aparte.
function mensajesHumanos(cuerpo) {
  const errores = {}
  for (const e of cuerpo?.detail || []) {
    const campo = e.loc?.[e.loc.length - 1]
    if (!NOMBRES[campo]) continue
    errores[campo] = e.type === 'greater_than_equal'
      ? `${NOMBRES[campo]} no puede ser negativo: escribe 0 o más.`
      : `${NOMBRES[campo]} tiene que ser un número, por ejemplo 12.`
  }
  return errores
}

function Estante({ inv, reorden, pedir }) {
  const hay = Math.min(inv, reorden), hueco = Math.max(0, reorden - inv)
  return (
    <div className="estante" role="img"
      aria-label={`De las ${dec1(reorden)} unidades que conviene tener, hay ${miles(inv)} en tienda${pedir ? ` y se piden ${miles(pedir)}` : ''}.`}>
      <div className="estante__pista">
        {hay > 0 && <span className="hay" style={{ flex: hay }} />}
        {hueco > 0 && <span className="hueco" style={{ flex: hueco }} />}
      </div>
      <div className="estante__pie"><span><b>{miles(inv)}</b> en tienda</span>
        <span>{pedir > 0 ? <><b>{miles(pedir)}</b> por pedir</> : 'estante cubierto'}</span></div>
    </div>
  )
}

function Cuenta({ c, tuyo }) {
  // La cuenta se enseña con un decimal; el colchón se deriva para que la suma cuadre a la vista.
  const reorden = r1(c.punto_reorden), venta = r1(c.prediccion), colchon = r1(reorden - venta)
  const falta = r1(reorden - c.inventario), sobra = c.pedir === 0
  const n = (v, op) => <dd>{op && <i>{op}</i>}<span>{dec1(v)}</span></dd>
  return (
    <dl className="cuenta">
      <div><dt>Venta esperada en 7 días</dt>{n(venta)}</div>
      <div><dt>Colchón de seguridad<small>para no quedarse sin producto en 95 de cada 100 semanas</small></dt>{n(colchon, '+')}</div>
      <div className="suma"><dt>Punto de reorden<small>lo que conviene tener al empezar la semana</small></dt>{n(reorden)}</div>
      <div className={tuyo ? 'tuyo' : ''}><dt>Inventario en tienda{tuyo && <small>tu dato</small>}</dt>{n(c.inventario, '−')}</div>
      <div className="suma"><dt>{sobra ? 'Sobra' : 'Falta'}</dt>{n(Math.abs(falta))}</div>
      {!sobra && <div className="pide"><dt>Se pide, en unidades enteras</dt><dd>{miles(c.pedir)}</dd></div>}
    </dl>
  )
}

export default function Detalle({ pedido, item, salud }) {
  const { tienda, productos } = pedido
  const i = productos.findIndex(p => p.item_id === item)
  const [producto, setProducto] = useState(null)
  const [error, setError] = useState(null)
  const [campos, setCampos] = useState({ inv: '', ventas: '' })
  const [recalculo, setRecalculo] = useState(null)   // respuesta de /predecir con los datos del encargado
  const [rechazo, setRechazo] = useState(null)       // {errores, literal} de un 422
  const [enviando, setEnviando] = useState(false)

  useEffect(() => {
    let vivo = true
    leerProducto(tienda, item).then(p => {
      if (!vivo) return
      setProducto(p)
      setCampos({ inv: String(p.inventario_actual ?? ''), ventas: String(p.ventas_7d ?? '') })
    }).catch(e => vivo && setError(e))
    return () => { vivo = false }
  }, [tienda, item])

  const volver = sessionStorage.getItem('lista')?.includes(`tienda=${tienda}`) ? sessionStorage.getItem('lista') : enlaceLista(tienda)
  if (error) return (
    <div className="vacio"><p className="vacio__t">El producto «{item}» no está en el pedido de esta semana</p>
      <p className="vacio__d">{error.message}</p><a className="btn" href={volver}>Volver al pedido de la semana</a></div>
  )
  if (!producto) return <p className="cargando">Cargando el producto…</p>

  const base = { inventario: producto.inventario_actual, prediccion: producto.prediccion,
                 punto_reorden: producto.punto_reorden, pedir: producto.unidades_a_pedir }
  const c = recalculo ? { inventario: recalculo.inventario, prediccion: recalculo.prediccion_unidades_7d,
                          punto_reorden: recalculo.punto_reorden, pedir: recalculo.unidades_a_pedir } : base
  const cambiado = campos.inv.trim() !== String(producto.inventario_actual) || campos.ventas.trim() !== String(producto.ventas_7d)

  async function recalcular(e) {
    e.preventDefault()
    const inv = aNumero(campos.inv), ventas = aNumero(campos.ventas)
    setEnviando(true)
    try {
      // lote nulo: un recálculo no es parte del pedido semanal y no entra en las métricas del lote.
      const r = await predecir({ ...producto.entradas, inventario_actual: inv, ventas_7d: ventas, lote: null })
      setRechazo(null)
      setRecalculo({ ...r, inventario: inv })
    } catch (err) {
      if (err.status === 422) setRechazo({ errores: mensajesHumanos(err.cuerpo), literal: err.message })
      else setRechazo({ errores: {}, literal: err.message })
    } finally {
      setEnviando(false)
    }
  }
  function restaurar(e) {
    e.preventDefault()
    setRecalculo(null); setRechazo(null)
    setCampos({ inv: String(producto.inventario_actual), ventas: String(producto.ventas_7d) })
  }

  const ir = j => (j < 0 || j >= productos.length ? { 'aria-disabled': true } : { href: enlaceProducto(tienda, productos[j].item_id) })
  const campo = (id, clave, nombre) => {
    const mal = rechazo?.errores[clave]
    return (
      <label className={'campo' + (mal ? ' campo--mal' : '')}>
        <span className="campo__nombre">{nombre}</span>
        <span className="campo__caja"><input name={id} type="text" inputMode="decimal" value={campos[id]}
          onChange={e => setCampos(s => ({ ...s, [id]: e.target.value }))}
          {...(mal ? { 'aria-invalid': true, 'aria-describedby': 'error-ajuste' } : {})} /><span>unidades</span></span>
      </label>
    )
  }
  const humano = rechazo && Object.values(rechazo.errores).join(' ')

  return (
    <>
      <AvisoRespaldo salud={salud} />
      <div className="detalle">
        <nav className="migas" aria-label="Recorrer el pedido">
          <a className="volver" href={volver}><Izq />Pedido de la semana</a>
          <div className="paso"><span>{miles(i + 1)} de {miles(productos.length)}</span>
            <a {...ir(i - 1)} aria-label="Producto anterior"><Izq /></a><a {...ir(i + 1)} aria-label="Producto siguiente"><Der /></a></div>
        </nav>

        <section className="respuesta" aria-label="Pedido del producto">
          <h1>{producto.item_id}</h1><p className="respuesta__fam">{familia(producto.dept_id)}</p>
          {c.pedir > 0
            ? <><p className="decision">Pedir<br /><b>{miles(c.pedir)}</b>unidades</p>
                <p className="respuesta__valor">{miles(c.pedir * producto.precio)} USD, a {dec2(producto.precio)} USD la unidad</p></>
            : <><p className="decision decision--no">No pedir</p>
                <p className="respuesta__valor">Las {miles(c.inventario)} unidades en tienda cubren la semana.</p></>}
          {producto.pedido_anterior != null &&
            <p className="respuesta__antes">La semana pasada se pidieron {miles(producto.pedido_anterior)}.</p>}
        </section>

        <div>
          <section className="razon" aria-labelledby="t-razon">
            <h2 id="t-razon">{c.pedir > 0 ? `Por qué ${miles(c.pedir)}` : 'Por qué no hace falta pedir'}</h2>
            <Estante inv={c.inventario} reorden={r1(c.punto_reorden)} pedir={c.pedir} />
            <Cuenta c={c} tuyo={!!recalculo && recalculo.inventario !== producto.inventario_actual} />
          </section>

          <section className="ajuste" aria-labelledby="t-ajuste">
            <h2 id="t-ajuste">Si tus datos son otros</h2>
            <p className="ajuste__ayuda">Corrige lo que contaste o lo que se vendió, y recalcula el pedido.</p>
            <form onSubmit={recalcular} noValidate>
              <div className="ajuste__campos">
                {campo('inv', 'inventario_actual', 'Inventario en tienda')}
                {campo('ventas', 'ventas_7d', 'Vendido en los últimos 7 días')}
                {humano && <p className="ajuste__error" id="error-ajuste" role="alert">{humano}</p>}
                <button className={'btn' + (cambiado || rechazo ? ' btn--accion' : '')} type="submit" disabled={enviando}>
                  {enviando ? 'Calculando…' : 'Recalcular'}</button>
              </div>
            </form>
            {rechazo
              ? <p className="ajuste__nota">El pedido sigue en {miles(c.pedir)} unidades. El servicio respondió: <q>{rechazo.literal}</q>.</p>
              : recalculo &&
                <p className="ajuste__nota"><b>Recalculado con tus datos</b> por {recalculo.respaldo ? 'la regla de respaldo' : `el modelo v${recalculo.version_modelo}`}.
                  {' '}El pedido de la semana era de {miles(producto.unidades_a_pedir)} unidades.{' '}
                  <a href="#" onClick={restaurar}>Volver al pedido de la semana</a></p>}
          </section>
        </div>
      </div>
    </>
  )
}
