// Cliente de la API. En el contenedor nginx reenvía /api/ a la API; en desarrollo lo hace Vite.
const BASE = '/api'

async function pedir(ruta, opciones) {
  const r = await fetch(BASE + ruta, opciones)
  const cuerpo = await r.json().catch(() => null)
  if (!r.ok) {
    const error = new Error(cuerpo?.mensaje || (typeof cuerpo?.detail === 'string' ? cuerpo.detail : `Error ${r.status}`))
    error.status = r.status
    error.cuerpo = cuerpo
    throw error
  }
  return cuerpo
}

export const leerSalud = () => pedir('/salud')
export const leerPedido = tienda => pedir('/pedidos' + (tienda ? `?tienda=${encodeURIComponent(tienda)}` : ''))
export const leerProducto = (tienda, item) => pedir(`/pedidos/${encodeURIComponent(tienda)}/${encodeURIComponent(item)}`)
export const predecir = cuerpo =>
  pedir('/predecir', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(cuerpo) })
