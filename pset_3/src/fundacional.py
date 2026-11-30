"""Pronóstico zero-shot con un modelo fundacional de series de tiempo de la familia Chronos (PSet 3).

No se ajusta nada: para cada fila (serie, origen) el modelo recibe los totales semanales de la serie en las
semanas válidas anteriores al origen y pronostica a 1 paso el total de la semana siguiente (= `y`).
Pronóstico puntual: la mediana (cuantil 0,5). Ninguno de los dos modelos entrega una media: en Chronos-2 y en
Chronos-Bolt el «mean» de `predict_quantiles` es el cuantil 0,5.
Regla contra la fuga: jamás entra al contexto una semana con `origen` ≥ el de la fila.
"""
from __future__ import annotations

import logging
from functools import lru_cache

import numpy as np
import pandas as pd
import torch

from src import config
from src.features import PRIMER_ORIGEN


@lru_cache(maxsize=2)
def cargar_pipeline(modelo_id: str, dispositivo: str):
    """Descarga (la primera vez) y carga el pipeline de Chronos en `dispositivo` ("cpu" o "mps")."""
    # Ruido de la carga que no informa nada del modelo ni de los datos (queda en las salidas guardadas de los notebooks):
    # aviso de Hugging Face por no usar HF_TOKEN, barras «Loading weights» y una nota de torch sobre redirecciones en macOS.
    from huggingface_hub.utils import logging as hf_logging
    from transformers.utils import logging as tf_logging

    hf_logging.set_verbosity_error()
    tf_logging.disable_progress_bar()
    logging.getLogger("torch.distributed.elastic.multiprocessing.redirects").setLevel(logging.ERROR)
    from chronos import BaseChronosPipeline

    return BaseChronosPipeline.from_pretrained(modelo_id, device_map=dispositivo, dtype=torch.float32)


def _matriz_historia(historia: pd.DataFrame) -> tuple[np.ndarray, pd.MultiIndex]:
    """Matriz serie × semana de totales (NaN en las semanas no válidas) y el índice de series."""
    semana = ((historia["origen"].to_numpy() - PRIMER_ORIGEN) // 7).astype(int)
    series = pd.MultiIndex.from_frame(historia[["item_id", "store_id"]].drop_duplicates())
    s = series.get_indexer(pd.MultiIndex.from_frame(historia[["item_id", "store_id"]]))
    m = np.full((len(series), semana.max() + 1), np.nan)
    ok = historia["valida"].to_numpy(bool)
    m[s[ok], semana[ok]] = historia["total"].to_numpy(float)[ok]
    return m, series


def pronosticar(historia: pd.DataFrame, filas: pd.DataFrame, modelo_id: str = config.MODELO_FUNDACIONAL,
                semanas_contexto: int = config.SEMANAS_CONTEXTO_FUNDACIONAL, lote: int = 1024,
                dispositivo: str = "cpu") -> np.ndarray:
    """Pronóstico a 1 paso (total de la semana que empieza en el origen) para cada fila de `filas`.

    `historia` es la salida de `features.historia_semanal`; `filas` trae `item_id`, `store_id` y `origen`.
    El contexto de cada fila son los totales de las semanas válidas con origen < el de la fila (las últimas
    `semanas_contexto` como máximo); las semanas no válidas llegan como NaN, que Chronos trata como dato faltante.
    Devuelve un arreglo alineado con `filas`, recortado a ≥ 0.
    """
    matriz, series = _matriz_historia(historia)
    s = series.get_indexer(pd.MultiIndex.from_frame(filas[["item_id", "store_id"]]))
    if (s < 0).any():
        raise ValueError("Hay filas cuya serie no está en `historia`.")
    origen = filas["origen"].to_numpy()
    if ((origen - PRIMER_ORIGEN) % 7).any():
        raise ValueError("Hay orígenes fuera de la rejilla semanal.")
    m = (origen - PRIMER_ORIGEN) // 7  # semana de cada fila: el contexto termina en la semana m − 1

    pipeline = cargar_pipeline(modelo_id, dispositivo)
    paso = np.arange(-semanas_contexto, 0)
    extra = {"batch_size": lote} if type(pipeline).__name__ == "Chronos2Pipeline" else {}
    salida = np.empty(len(filas))
    # En macOS, con lightgbm ya cargado (`import src` lo carga primero), la inferencia de torch con varios hilos
    # cierra el proceso (dos copias de libomp, tanto en "cpu" como en "mps"): se usa un solo hilo y se restaura.
    hilos = torch.get_num_threads()
    torch.set_num_threads(1)
    with torch.inference_mode():
        for i in range(0, len(filas), lote):
            col = m[i:i + lote, None] + paso[None, :]  # semanas m − k .. m − 1: nunca una semana ≥ m
            ctx = np.where(col >= 0, matriz[s[i:i + lote, None], np.clip(col, 0, None)], np.nan)
            entrada = torch.as_tensor(ctx, dtype=torch.float32)
            if type(pipeline).__name__ == "Chronos2Pipeline":
                entrada = entrada[:, None, :]  # (lote, variables = 1, historia)
            _, media = pipeline.predict_quantiles(entrada, prediction_length=1, quantile_levels=[0.5], **extra)
            salida[i:i + lote] = torch.cat([t.reshape(-1) for t in media]).numpy()
    torch.set_num_threads(hilos)
    return np.maximum(salida, 0.0)
