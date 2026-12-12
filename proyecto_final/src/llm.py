"""Pronóstico de demanda con un LLM (Claude, vía la API de Anthropic).

El modelo recibe solo información anterior al origen (historia semanal reciente, precio vigente y calendario
de la semana objetivo) y devuelve un único número: las unidades de los próximos 7 días. Cada respuesta se
guarda en un caché JSONL: el notebook se puede re-ejecutar sin API key y da exactamente lo mismo, y los
prompts y respuestas quedan como evidencia. (La API no admite fijar temperatura ni semilla en este modelo,
así que el caché es lo que hace reproducible el experimento.)
"""
from __future__ import annotations

import hashlib
import json
import math
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from src import config

MODELO_LLM = "claude-opus-5-5"  # el modelo más capaz y reciente recomendado para uso general
# Precios de MODELO_LLM en USD por millón de tokens (sin caché de prompts ni descuentos). Fuente: tabla "Current Models"
# publicada por Anthropic, vigentes al 2026-11-03; hay que revisarlos si cambia MODELO_LLM o el precio.
PRECIO_ENTRADA_USD_MTOK = 4.00
PRECIO_SALIDA_USD_MTOK = 20.00
SEMANAS_CONTEXTO_LLM = 26  # semanas de historia que se muestran en el prompt
N_SERIES_LLM = 30  # series que se pronostican con el LLM
RUTA_CACHE = config.DIR_EVIDENCIA / "llm_cache.jsonl"

# Este modelo siempre piensa; el esfuerzo bajo y el tope de tokens mantienen la respuesta corta y barata.
# El tope incluye los tokens de razonamiento, por eso es mayor que la respuesta (un JSON de una línea).
ESFUERZO = "low"
MAX_TOKENS = 4000
INTENTOS_INTERPRETAR = 2  # una respuesta ilegible se reintenta una vez

_ESQUEMA = {
    "type": "object",
    "properties": {"units": {"type": "number"}},
    "required": ["units"],
    "additionalProperties": False,
}

_SYSTEM = (
    "You are a demand forecaster for a retail chain. You are given the weekly unit sales history of one "
    "product at one store, its current price and the calendar of the week to forecast. Predict the total "
    "units sold in that week (7 days). Answer only with the requested JSON, no explanations."
)

_TIPOS_EVENTO = {"evento_cultural": "Cultural", "evento_nacional": "National",
                 "evento_religioso": "Religious", "evento_deportivo": "Sporting"}

_ESCRITURA = threading.Lock()  # un solo escritor a la vez sobre el caché


# ---------------------------------------------------------------------------------------------
# Selección de series
# ---------------------------------------------------------------------------------------------
def seleccionar_series(tabla: pd.DataFrame, n: int = N_SERIES_LLM, semilla: int = config.SEMILLA) -> pd.DataFrame:
    """Elige `n` series de desarrollo, estratificadas por departamento (proporcional, mínimo 1 por departamento).

    Determinista: misma tabla, `n` y semilla dan las mismas series.
    """
    llaves = ["item_id", "store_id"]
    series = (tabla[tabla["conjunto"] == "desarrollo"]
              [llaves + ["dept_id", "cat_id", "state_id"]]
              .drop_duplicates(llaves).sort_values(llaves).reset_index(drop=True))
    tamanos = series["dept_id"].value_counts().sort_index()
    if n < len(tamanos):
        raise ValueError(f"n={n} no alcanza para 1 serie por departamento ({len(tamanos)} departamentos)")
    if n > len(series):
        raise ValueError(f"n={n} excede las {len(series)} series de desarrollo")

    # Cuota proporcional con mínimo 1 y tope en el tamaño del departamento; se ajusta hasta sumar n.
    cuota = n * tamanos / tamanos.sum()
    asignado = np.maximum(np.floor(cuota).astype(int), 1).clip(upper=tamanos)
    while asignado.sum() < n:
        hueco = (cuota - asignado).where(asignado < tamanos)
        asignado[hueco.idxmax()] += 1
    while asignado.sum() > n:
        exceso = (asignado - cuota).where(asignado > 1)
        asignado[exceso.idxmax()] -= 1

    rng = np.random.default_rng(semilla)
    elegidas = []
    for dept, k in asignado.items():  # orden alfabético de departamentos: la secuencia aleatoria es fija
        sub = series[series["dept_id"] == dept]
        elegidas.append(sub.iloc[np.sort(rng.choice(len(sub), size=int(k), replace=False))])
    return pd.concat(elegidas).sort_values(llaves).reset_index(drop=True)


# ---------------------------------------------------------------------------------------------
# Prompt
# ---------------------------------------------------------------------------------------------
def construir_prompt(fila: pd.Series, historia: pd.DataFrame) -> dict:
    """Arma `system` y `user` para una fila de la tabla de modelado, con solo información anterior al origen.

    `historia` trae item_id, store_id, origen, total y valida (una fila por serie × semana). Se usan las
    últimas SEMANAS_CONTEXTO_LLM semanas válidas con origen < el de la fila. No se usa `y` ni se incluyen
    los identificadores reales de producto y tienda.
    """
    o = int(fila["origen"])
    fecha_o = pd.Timestamp(fila["fecha_origen"])
    h = historia[(historia["item_id"] == fila["item_id"]) & (historia["store_id"] == fila["store_id"])
                 & historia["valida"] & (historia["origen"] < o)]
    h = h.sort_values("origen").tail(SEMANAS_CONTEXTO_LLM)
    lineas = [f"{(fecha_o - pd.Timedelta(days=o - int(s.origen))).date()}: {int(s.total)}"
              for s in h.itertuples()]

    precio = fila["precio"]
    texto_precio = f"Current price: {precio:.2f} USD.\n" if pd.notna(precio) else ""
    tipos = [etiqueta for col, etiqueta in _TIPOS_EVENTO.items() if fila[col] > 0]
    eventos = f"{int(fila['n_dias_evento'])} of 7 days"
    if tipos:
        eventos += f" (types: {', '.join(tipos)})"
    navidad = "yes, stores closed on Christmas" if fila["navidad_en_semana"] > 0 else "no"

    user = (
        f"Product: anonymized item of department {fila['dept_id']}, category {fila['cat_id']}. "
        f"Store state: {fila['state_id']}.\n"
        f"{texto_precio}\n"
        f"Weekly unit sales, oldest to newest (week start date: units):\n" + "\n".join(lineas) + "\n\n"
        f"Week to forecast: 7 days starting {fecha_o.date()}.\n"
        f"Event days: {eventos}.\n"
        f"SNAP days (food-stamp benefits in the state): {int(fila['n_dias_snap'])} of 7.\n"
        f"Includes Christmas: {navidad}.\n\n"
        f"Forecast the total units sold in the 7 days starting {fecha_o.date()}."
    )
    return {"system": _SYSTEM, "user": user}


# ---------------------------------------------------------------------------------------------
# Caché
# ---------------------------------------------------------------------------------------------
def _clave(modelo: str, prompt: dict) -> str:
    """sha256 del modelo y el prompt completo."""
    contenido = json.dumps([modelo, prompt["system"], prompt["user"]], ensure_ascii=False)
    return hashlib.sha256(contenido.encode("utf-8")).hexdigest()


def _leer_cache(ruta: Path) -> dict:
    """Lee el caché como {clave: registro}. Ignora una línea incompleta (escritura interrumpida)."""
    registros = {}
    if Path(ruta).exists():
        with open(ruta, encoding="utf-8") as f:
            for linea in f:
                try:
                    r = json.loads(linea)
                except json.JSONDecodeError:
                    continue
                registros[r["clave"]] = r
    return registros


def _guardar(ruta: Path, registro: dict) -> None:
    """Agrega una línea al caché (con candado: varios hilos pueden terminar a la vez)."""
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with _ESCRITURA, open(ruta, "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")


def costo_cache(ruta_cache: Path = RUTA_CACHE) -> dict:
    """Total de llamadas y de tokens de entrada y salida guardados en el caché."""
    registros = _leer_cache(ruta_cache).values()
    return {"llamadas": len(registros),
            "tokens_entrada": sum(r["tokens_entrada"] for r in registros),
            "tokens_salida": sum(r["tokens_salida"] for r in registros)}


def costo_usd(tokens_entrada: int, tokens_salida: int) -> float:
    """Costo en dólares de esos tokens al precio de MODELO_LLM (constantes PRECIO_*_USD_MTOK)."""
    return (tokens_entrada * PRECIO_ENTRADA_USD_MTOK + tokens_salida * PRECIO_SALIDA_USD_MTOK) / 1e6


# ---------------------------------------------------------------------------------------------
# Llamada a la API
# ---------------------------------------------------------------------------------------------
def _cliente():
    """Cliente de Anthropic con la llave de proyecto_final/.env. El SDK ya reintenta 429, 5xx y errores de red."""
    import anthropic
    from dotenv import load_dotenv

    load_dotenv(config.RAIZ / ".env")
    return anthropic.Anthropic(max_retries=5, timeout=120.0)


def _interpretar(texto: str) -> float:
    """Extrae el número del JSON {"units": x}. Lanza ValueError si no es un número finito."""
    try:
        valor = json.loads(texto)["units"]
    except (json.JSONDecodeError, KeyError, TypeError) as e:
        raise ValueError(f"respuesta no interpretable: {texto!r}") from e
    if isinstance(valor, bool) or not isinstance(valor, (int, float)) or not math.isfinite(valor):
        raise ValueError(f"respuesta no interpretable: {texto!r}")
    return float(valor)


def _consultar(cliente, modelo: str, prompt: dict) -> dict:
    """Una consulta al modelo. Reintenta una vez si la respuesta no se puede interpretar."""
    tok_in = tok_out = 0
    for intento in range(INTENTOS_INTERPRETAR):
        r = cliente.messages.create(
            model=modelo, max_tokens=MAX_TOKENS, system=prompt["system"],
            messages=[{"role": "user", "content": prompt["user"]}],
            output_config={"effort": ESFUERZO, "format": {"type": "json_schema", "schema": _ESQUEMA}},
        )
        tok_in += r.usage.input_tokens
        tok_out += r.usage.output_tokens
        if r.stop_reason == "refusal":  # reintentar no sirve: es una negativa del modelo
            raise RuntimeError(f"el modelo rechazó la consulta (stop_details={r.stop_details})")
        texto = "".join(b.text for b in r.content if b.type == "text")
        try:
            pred = _interpretar(texto)
            break
        except ValueError as e:
            if intento == INTENTOS_INTERPRETAR - 1:
                raise ValueError(f"{e} (stop_reason={r.stop_reason}; tras {INTENTOS_INTERPRETAR} intentos)") from e
    return {"respuesta_cruda": texto, "pred": max(pred, 0.0), "tokens_entrada": tok_in, "tokens_salida": tok_out}


def pronosticar(filas: pd.DataFrame, historia: pd.DataFrame, modelo: str = MODELO_LLM,
                ruta_cache: Path = RUTA_CACHE, max_concurrencia: int = 4) -> pd.DataFrame:
    """Pronostica `y` (unidades de los próximos 7 días) para cada fila, con caché en `ruta_cache`.

    Si la clave (modelo + prompt) está en el caché se devuelve lo guardado sin llamar a la API.
    Devuelve item_id, store_id, origen, pred, desde_cache en el orden de `filas`.
    """
    prompts = [construir_prompt(fila, historia) for _, fila in filas.iterrows()]
    claves = [_clave(modelo, p) for p in prompts]
    cache = _leer_cache(ruta_cache)

    pendientes = {}  # clave → prompt, sin repetir prompts idénticos
    for clave, prompt in zip(claves, prompts):
        if clave not in cache:
            pendientes.setdefault(clave, prompt)

    if pendientes:
        cliente = _cliente()
        abortar = threading.Event()  # tras el primer error no se lanzan más llamadas (cada una cuesta)

        def trabajo(clave: str, prompt: dict):
            if abortar.is_set():
                return None
            try:
                r = _consultar(cliente, modelo, prompt)
            except Exception:
                abortar.set()
                raise
            registro = {"clave": clave, "modelo": modelo, **prompt, **r,
                        "fecha": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            _guardar(ruta_cache, registro)  # se guarda apenas llega: un fallo posterior no pierde lo pagado
            return clave, registro

        with ThreadPoolExecutor(max_workers=max_concurrencia) as pool:
            futuros = [pool.submit(trabajo, c, p) for c, p in pendientes.items()]
        for futuro in futuros:
            futuro.result()  # relanza el primer error
        cache = _leer_cache(ruta_cache)

    salida = filas[["item_id", "store_id", "origen"]].reset_index(drop=True)
    salida["pred"] = [cache[c]["pred"] for c in claves]
    salida["desde_cache"] = [c not in pendientes for c in claves]
    return salida
