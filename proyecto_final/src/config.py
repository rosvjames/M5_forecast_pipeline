"""Constantes del proyecto (PSet 3). Todo el código lee de aquí; no se repiten números en otros archivos."""
import os
from pathlib import Path

# ---------- Rutas (relativas a este archivo, no al directorio de trabajo) ----------
RAIZ = Path(__file__).resolve().parent.parent  # proyecto_final/
DATA_DIR = RAIZ / "data"  # snapshot local de la muestra (no se versiona)



def relativa(ruta) -> str:
    """Ruta relativa a proyecto_final/, para mostrarla en las salidas de los notebooks sin rutas absolutas de la máquina.

    Siempre con "/" (también en Windows), para que las salidas guardadas no cambien según el sistema operativo.
    """
    try:
        return Path(ruta).absolute().relative_to(RAIZ).as_posix()
    except ValueError:
        return Path(ruta).name


# ---------- Fuente ----------
TABLA_ORIGEN = "M5.OBT.OBT_SALES"  # una fila por producto × tienda × día (PSet 2)

# ---------- Prueba final ----------
D_PRUEBA_INI = 1914  # primer día de la prueba: últimos 28 días (d_1914..d_1941)
D_FIN = 1941  # último día con ventas observadas

# ---------- Validación ----------
HORIZONTE = 7  # días que se pronostican desde cada origen
N_CORTES = 5  # cortes de validación de 28 días, inmediatamente antes de la prueba
ORIGENES_POR_CORTE = 4  # orígenes por corte (28 días / horizonte de 7)
D_VALIDACION_INI = 1774  # = 1914 − 5 × 28: primer día de validación

# ---------- Selección de series (clase A) ----------
# Ventana de 364 días anterior a la validación: la selección no usa información del futuro.
D_ABC_INI = 1410
D_ABC_FIN = 1773
UMBRAL_ABC = 0.80  # la clase A acumula hasta este % del ingreso de la ventana
N_SERIES = 3000  # tamaño de la muestra estratificada de la clase A
SEMILLA = 42  # semilla del sorteo (misma entrada y semilla → mismas series)

# ---------- Tabla de modelado semanal ----------
SEMANAS_ENTRENAMIENTO = 104  # semanas de orígenes de desarrollo (2 años)
D_ENTRENA_INI = D_PRUEBA_INI - 7 * SEMANAS_ENTRENAMIENTO  # = 1186: primer origen de desarrollo
MIN_SEMANAS_HISTORIA = 8  # una fila exige al menos estas semanas completas desde el lanzamiento

# ---------- Métrica de negocio ----------
NIVEL_SERVICIO = 0.95  # probabilidad objetivo de cubrir la demanda de la semana

# ---------- Modelo fundacional (zero-shot) ----------
MODELO_FUNDACIONAL = "amazon/chronos-2"  # elegido por factibilidad: ~306 mil pronósticos en menos de 20 min (mps)
SEMANAS_CONTEXTO_FUNDACIONAL = 104  # semanas de historia que ve el modelo en cada pronóstico

# ---------- MLflow ----------
EXPERIMENTO = "m5-forecast"
MODELO_REGISTRADO = "m5-forecast-modelo"

# ---------- Modo desarrollo ----------
# Solo para trabajar sin conexión a Snowflake: M5_DATOS_DEV=1 usa la copia local de data/dev y un
# experimento aparte, para que sus corridas no se mezclen con las del experimento real.
# Lo que produce (caché del LLM, corridas.csv) tampoco va a docs/: nunca se confunde con evidencia.
DIR_EVIDENCIA = RAIZ / "docs"  # salidas versionadas: corridas.csv y caché de respuestas del LLM
if os.environ.get("M5_DATOS_DEV") == "1":
    DATA_DIR = RAIZ / "data" / "dev"
    DIR_EVIDENCIA = DATA_DIR
    EXPERIMENTO = "m5-forecast-dev"
    MODELO_REGISTRADO = "m5-forecast-modelo-dev"
# Solo para ensayos: permite dirigir las corridas a otro experimento sin tocar el oficial.
EXPERIMENTO = os.environ.get("M5_EXPERIMENTO", EXPERIMENTO)

# ---------- Ajuste de hiperparámetros ----------
# 30 configuraciones por modelo es el valor oficial (mínimo del enunciado); la variable solo sirve para ensayos rápidos.
N_CONFIG_TUNING = int(os.environ.get("M5_N_CONFIG", 30))

# ---------- Producción simulada (PSet 4) ----------
# M5 termina en d_1941 y la prueba del PSet 3 solo tiene 4 orígenes; el enunciado pide al menos 8 lotes.
# El modelo de producción usa los hiperparámetros del champion y se entrena con objetivos que terminan
# a más tardar en d_1857; los 12 orígenes semanales siguientes (d_1858 … d_1935) son los lotes.
CORTE_PRODUCCION = 1857  # último día que ve el entrenamiento del modelo de producción
N_LOTES = 12
ORIGENES_LOTES = [CORTE_PRODUCCION + 1 + 7 * i for i in range(N_LOTES)]  # lote k (1..12) → origen
# El target de un lote llega un horizonte (7 días) después de su predicción: con lotes semanales,
# al procesar el lote k ya se conoce el target del lote k − 1, nunca el del lote k.
RETRASO_TARGET_LOTES = 1

# Deriva inducida (documentada en docs/cambios.md y en el documento técnico): desde el origen del lote 6, la
# demanda de FOODS salta un 40 % y luego crece 5 % por semana (p. ej., cierra un competidor cercano y la tienda
# gana clientes que siguen llegando). Los lotes 1–5 quedan intactos; el lote 6 ve la deriva solo en su target
# (entradas estables, desempeño cae) y desde el lote 7 también en sus entradas.
LOTE_DERIVA = 6
SALTO_DERIVA = 1.40  # multiplicador de la primera semana
CRECIMIENTO_SEMANAL_DERIVA = 0.05  # +5 % por semana desde la segunda, compuesto
CATEGORIA_DERIVA = "FOODS"

# Snowflake: esquema de las tablas de producción (lotes, targets, PREDICCIONES, MONITOREO, ALERTAS...).
ESQUEMA_PRODUCCION = os.environ.get("SNOWFLAKE_ESQUEMA_PRODUCCION", "PRODUCCION")
