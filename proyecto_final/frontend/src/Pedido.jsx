import { Fragment, useEffect, useMemo, useState } from 'react'
import { AvisoRespaldo, enlaceLista, enlaceProducto } from './App.jsx'
import { FAMILIAS, familia, fechaLarga, hora, miles, motivo } from './formato.js'
import { Abajo, Der, Lupa } from './iconos.jsx'

const PAGINA = 50

function Fila({ p, tienda, conMotivo }) {
  const inv = p.inventario_actual, fam = familia(p.dept_id)
  return (
    <li><a className="fila" href={enlaceProducto(tienda, p.item_id)}>
      <span className="f-id">{p.item_id}</span>
      {conMotivo
        ? <span className={'f-fam f-motivo' + (p.atencion === 'agotado' ? ' agotado' : '')}>{motivo(p)}</span>
        : <span className="f-fam">{fam}</span>}
      <span className="f-movil">{conMotivo ? motivo(p) : <>{fam}, {inv === 0 ? <em>agotado</em> : `${miles(inv)} en tienda`}</>}</span>
      {/* Con el filtro de atención el motivo ya dice «agotado»: la columna muestra solo el número. */}
      <span className={'num f-inv' + (inv === 0 && !conMotivo ? ' agotado' : '')}>{inv === 0 && !conMotivo ? 'Agotado' : miles(inv)}</span>
      <span className="num f-pedir">{miles(p.unidades_a_pedir)}</span>
      <span className="num f-valor">{miles(p.usd)}<span className="f-usd"> USD</span></span>
      <Der /></a></li>
  )
}

// «Confirmar pedido» es de demostración: solo deja constancia en este navegador; no envía nada a ningún sistema.
function useConfirmacion(lote, tienda) {
  const clave = `confirmado:${lote}:${tienda}`
  const [cuando, setCuando] = useState(() => localStorage.getItem(clave))
  useEffect(() => setCuando(localStorage.getItem(clave)), [clave])
  const confirmar = () => { const t = new Date().toISOString(); localStorage.setItem(clave, t); setCuando(t) }
  const deshacer = () => { localStorage.removeItem(clave); setCuando(null) }
  return [cuando, confirmar, deshacer]
}

export default function Pedido({ pedido, params, salud }) {
  const [q, setQ] = useState(params.get('q') || '')
  const [filtro, setFiltro] = useState(params.get('filtro') || '')
  const [visibles, setVisibles] = useState(PAGINA)
  const [confirmado, confirmar, deshacer] = useConfirmacion(pedido.lote, pedido.tienda)
  const { productos, tienda } = pedido

  // La búsqueda y el filtro viven en la URL (sin crear historial) para volver del detalle al mismo listado.
  useEffect(() => {
    const h = enlaceLista(tienda, { q: q.trim(), filtro })
    history.replaceState(null, '', h)
    sessionStorage.setItem('lista', h)
  }, [q, filtro, tienda])
  useEffect(() => setVisibles(PAGINA), [q, filtro, tienda])

  const atencion = useMemo(() => productos.filter(p => p.atencion).length, [productos])
  const filas = useMemo(() => {
    const t = q.trim().toLowerCase()
    return productos.filter(p => (!t || p.item_id.toLowerCase().includes(t))
      && (!filtro || (filtro === 'atencion' ? p.atencion : p.dept_id.startsWith(filtro))))
  }, [productos, q, filtro])

  const boton = (clave, texto, extra) => (
    <button type="button" aria-pressed={filtro === clave} onClick={() => setFiltro(clave)}>{texto}{extra}</button>
  )
  const conMotivo = filtro === 'atencion'
  const nombreFiltro = filtro === 'atencion' ? 'requiere atención' : FAMILIAS.find(f => f[0] === filtro)?.[1]

  return (
    <>
      <AvisoRespaldo salud={salud} />
      <header className="hoja">
        <div>
          <h1>Pedido de la semana</h1>
          <p className="hoja__fecha">{fechaLarga(pedido.fecha)}
            {confirmado && <span className="hoja__confirmado"><span className="punto" />Confirmado</span>}</p>
        </div>
        <div className="hoja__total">
          <p className="hoja__cifra"><b>{miles(pedido.unidades)}</b> unidades</p>
          <p className="hoja__para">para {miles(productos.length)} productos, por {miles(pedido.usd)} USD</p>
        </div>
      </header>

      <section aria-label="Productos del pedido">
        <div className="herramientas">
          <label className="buscar"><span className="oculto">Buscar producto por código</span><Lupa />
            <input type="search" placeholder="Buscar por código" value={q} autoComplete="off"
              onChange={e => setQ(e.target.value)} /></label>
          <div className="familias" role="group" aria-label="Filtrar">
            {boton('', 'Todos')}
            {boton('atencion', 'Requiere atención', <span className="cuenta-atencion">{atencion}</span>)}
            {FAMILIAS.map(([clave, texto]) => <Fragment key={clave}>{boton(clave, texto)}</Fragment>)}
          </div>
        </div>

        {filas.length ? (
          <>
            <div className="cab" aria-hidden="true"><span>Producto</span>
              <span className="solo-esc">{conMotivo ? 'Motivo' : 'Familia'}</span>
              <span className="num solo-esc">En tienda</span><span className="num">Pedir</span>
              <span className="num solo-esc cab__orden">Valor, USD <Abajo /></span></div>
            <ul className="lista">
              {filas.slice(0, visibles).map(p => <Fila key={p.item_id} p={p} tienda={tienda} conMotivo={conMotivo} />)}
            </ul>
            <div className="lista__pie">
              <span>{miles(Math.min(visibles, filas.length))} de {miles(filas.length)} productos
                {q || filtro ? '' : ', de mayor a menor valor'}</span>
              {visibles < filas.length &&
                <button className="btn" type="button" onClick={() => setVisibles(v => v + PAGINA)}>Mostrar 50 más</button>}
            </div>
          </>
        ) : (
          <div className="vacio">
            <p className="vacio__t">Ningún producto coincide con «{q.trim() || nombreFiltro}»</p>
            <p className="vacio__d">Busca por código, por ejemplo FOODS_3, o vuelve a la lista completa.</p>
            <button className="btn" type="button" onClick={() => { setQ(''); setFiltro('') }}>Ver todos los productos</button>
          </div>
        )}

        <div className={'confirmar' + (confirmado ? ' confirmar--hecho' : '')}>
          {confirmado
            ? <p><b>Pedido confirmado</b> a las {hora(confirmado)}: {miles(pedido.unidades)} unidades de {tienda}.</p>
            : <p><b>¿Revisaste el pedido?</b> {atencion ? `Hay ${miles(atencion)} productos que requieren atención.` : 'No hay productos que requieran atención.'}</p>}
          <div className="acciones">
            {confirmado
              ? <button className="btn" type="button" onClick={deshacer}>Deshacer</button>
              : <>
                  {atencion > 0 && filtro !== 'atencion' &&
                    <button className="btn" type="button" onClick={() => { setFiltro('atencion'); window.scrollTo(0, 0) }}>Revisar los {miles(atencion)}</button>}
                  <button className="btn btn--accion" type="button" onClick={confirmar}>Confirmar pedido</button>
                </>}
          </div>
        </div>
      </section>
    </>
  )
}
