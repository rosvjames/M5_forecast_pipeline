import { useCallback, useEffect, useState } from 'react'
import { leerPedido, leerSalud } from './api.js'
import { Chevron } from './iconos.jsx'
import Pedido from './Pedido.jsx'
import Detalle from './Detalle.jsx'

// Rutas por hash: #/?tienda=CA_1&q=…&filtro=…   y   #/producto/CA_1/FOODS_3_785
function leerRuta() {
  const [camino, q = ''] = (location.hash.replace(/^#/, '') || '/').split('?')
  const m = camino.match(/^\/producto\/([^/]+)\/([^/]+)/)
  return { producto: m ? { tienda: decodeURIComponent(m[1]), item: decodeURIComponent(m[2]) } : null,
           params: new URLSearchParams(q) }
}

export function enlaceLista(tienda, extra = {}) {
  const p = new URLSearchParams({ tienda, ...Object.fromEntries(Object.entries(extra).filter(([, v]) => v)) })
  return '#/?' + p.toString()
}
export const enlaceProducto = (tienda, item) => `#/producto/${encodeURIComponent(tienda)}/${encodeURIComponent(item)}`

function useRuta() {
  const [ruta, setRuta] = useState(leerRuta)
  useEffect(() => {
    const cambio = () => { setRuta(leerRuta()); window.scrollTo(0, 0) }
    window.addEventListener('hashchange', cambio)
    return () => window.removeEventListener('hashchange', cambio)
  }, [])
  return ruta
}

// Estado del servicio: se consulta al abrir y cada 15 s (el interruptor de respaldo puede cambiar en cualquier momento).
function useSalud() {
  const [salud, setSalud] = useState(null)
  useEffect(() => {
    let vivo = true
    const leer = () => leerSalud().then(s => vivo && setSalud(s)).catch(() => vivo && setSalud({ caida: true }))
    leer()
    const t = setInterval(leer, 15000)
    return () => { vivo = false; clearInterval(t) }
  }, [])
  return salud
}

function EstadoModelo({ salud, pedido }) {
  if (!salud) return null
  const respaldo = salud.caida || salud.modo_respaldo
  const version = salud.version_modelo
  const delPedido = pedido && pedido.version_modelo !== version && !respaldo
    ? ` El pedido de esta semana lo calculó la versión ${pedido.version_modelo}.` : ''
  return (
    <details className="modelo">
      <summary><span className={'punto' + (respaldo ? ' punto--respaldo' : '')} />
        {salud.caida ? 'Sin conexión' : respaldo ? 'Modo respaldo' : `Modelo v${version}`}</summary>
      <div className="modelo__panel">
        {salud.caida
          ? <><strong>No hay conexión con el servicio</strong><p>No se pueden recalcular pedidos hasta que vuelva.</p></>
          : respaldo
            ? <><strong>El modelo no está disponible</strong><p>Los recálculos salen de una regla simple: las ventas de
              los últimos 28 días, divididas entre 4. Revísalos con más atención que de costumbre.</p></>
            : <><strong>Modelo v{version} activo</strong><p>Los pedidos los calcula la versión {version} del modelo de
              pronóstico. Si dejara de responder, se usaría una regla simple: las ventas de 28 días, divididas
              entre 4.{delPedido}</p></>}
      </div>
    </details>
  )
}

export function AvisoRespaldo({ salud }) {
  if (!salud?.modo_respaldo) return null
  return (
    <div className="aviso-respaldo" role="status"><span className="punto punto--respaldo" />
      <p><strong>Modo respaldo.</strong> El modelo no está disponible. Los recálculos salen de una regla simple: las
        ventas de 28 días, divididas entre 4.</p></div>
  )
}

export default function App() {
  const { producto, params } = useRuta()
  const salud = useSalud()
  const tienda = producto?.tienda || params.get('tienda') || localStorage.getItem('tienda') || ''
  const [pedido, setPedido] = useState(null)
  const [error, setError] = useState(null)
  const [intento, setIntento] = useState(0)

  useEffect(() => {
    let vivo = true
    setError(null)
    leerPedido(tienda || undefined)
      .then(d => { if (vivo) { setPedido(d); localStorage.setItem('tienda', d.tienda) } })
      .catch(e => {
        if (!vivo) return
        // Tienda inexistente o mal escrita (en la URL o la guardada): se vuelve a la tienda por defecto.
        if (tienda && (e.status === 404 || e.status === 422)) {
          localStorage.removeItem('tienda')
          location.hash = '#/'
          return
        }
        setError(e)
      })
    return () => { vivo = false }
  }, [tienda, intento])

  const reintentar = useCallback(() => setIntento(i => i + 1), [])
  const actual = pedido && (!tienda || pedido.tienda === tienda) ? pedido : null

  useEffect(() => {
    document.title = producto ? `${producto.item}, pedido de la semana` : 'Reposición: pedido de la semana'
  }, [producto])

  const cambiarTienda = e => { location.hash = enlaceLista(e.target.value) }

  return (
    <>
      <header className="barra">
        <div className="barra__izq">
          <a className="marca" href={actual ? enlaceLista(actual.tienda) : '#/'}>Reposición</a>
          {actual && (
            <label className="tienda">
              <span className="oculto">Tienda</span>
              <select value={actual.tienda} onChange={cambiarTienda}>
                {actual.tiendas.map(t => <option key={t.store_id} value={t.store_id}>Tienda {t.store_id}</option>)}
              </select>
              <Chevron />
            </label>
          )}
        </div>
        <EstadoModelo salud={salud} pedido={actual} />
      </header>
      <main className="pagina">
        {error && !actual
          ? <div className="vacio"><p className="vacio__t">No se pudo cargar el pedido</p>
              <p className="vacio__d">{error.message}</p>
              <button className="btn" type="button" onClick={reintentar}>Reintentar</button></div>
          : !actual
            ? <p className="cargando">Cargando el pedido…</p>
            : producto
              ? <Detalle key={producto.item} pedido={actual} item={producto.item} salud={salud} />
              : <Pedido pedido={actual} params={params} salud={salud} />}
      </main>
    </>
  )
}
