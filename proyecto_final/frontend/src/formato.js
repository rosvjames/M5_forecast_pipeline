// Formato en español: miles con punto (también en 4 cifras, como en una hoja de pedido) y decimales con coma.
export const miles = n => String(Math.round(n)).replace(/\B(?=(\d{3})+(?!\d))/g, '.')
export const r1 = x => Math.round(x * 10) / 10
export const dec1 = x => { const [e, d] = Math.abs(r1(x)).toFixed(1).split('.'); return miles(e) + ',' + d }
export const dec2 = x => x.toFixed(2).replace('.', ',')

const FAMILIA = { FOODS: 'Alimentos', HOUSEHOLD: 'Hogar', HOBBIES: 'Pasatiempos' }
export const familia = dept => { const [f, n] = dept.split('_'); return `${FAMILIA[f]} ${n}` }
export const FAMILIAS = [['FOODS', 'Alimentos'], ['HOUSEHOLD', 'Hogar'], ['HOBBIES', 'Pasatiempos']]

const DIAS = ['Domingo', 'Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado']
const MESES = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre',
  'noviembre', 'diciembre']
export function fechaLarga(iso) {
  const [a, m, d] = iso.split('-').map(Number)
  const f = new Date(a, m - 1, d)
  return `${DIAS[f.getDay()]} ${d} de ${MESES[m - 1]}`
}
export const hora = iso => new Date(iso).toLocaleTimeString('es', { hour: '2-digit', minute: '2-digit' })

// Motivo de «requiere atención» que calcula la API.
export function motivo(p) {
  if (p.atencion === 'agotado') return 'Agotado en tienda'
  if (p.atencion === 'subio') return `Sube de ${miles(p.pedido_anterior)} a ${miles(p.unidades_a_pedir)}`
  if (p.atencion === 'bajo') return `Baja de ${miles(p.pedido_anterior)} a ${miles(p.unidades_a_pedir)}`
  return ''
}
