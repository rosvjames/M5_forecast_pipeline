# PSet 3: experimentación y selección de modelos

Experimentación y selección de modelo de pronóstico sobre la tabla `M5.OBT.OBT_SALES` construida en el PSet 2 (ventas diarias de Walmart, dataset M5). Cada corrida (parámetros, métricas, artefactos y modelos) se registra en un servidor de MLflow local.

## Requisitos

- macOS, Linux o Windows (ver [En Windows](#en-windows-powershell)) con Docker y Docker Compose v2.
- [`uv`](https://docs.astral.sh/uv/) y Python 3.12 (no se usa el Python del sistema).
- En macOS, `libomp` para LightGBM: `brew install libomp`.
- Acceso a la cuenta de Snowflake del PSet 2, con la misma llave `.p8`.

## Crear el entorno

Desde `pset_3/`:

```bash
uv venv --python 3.12 .venv
uv pip install -r requirements.txt --python .venv/bin/python
source .venv/bin/activate
```

Las versiones están fijas en `requirements.txt`. La versión de `mlflow` debe coincidir con el tag de la imagen en `docker-compose.yml`.

## Levantar MLflow

```bash
docker compose up -d
```

La interfaz y la API quedan en <http://localhost:5001> (el puerto 5000 lo ocupa AirPlay en macOS). Comprobar el estado con `docker compose ps`: el servicio `mlflow` debe aparecer como `healthy`. Las corridas y el registro de modelos se guardan en el volumen `mlflow_data` (SQLite + artefactos servidos por el propio servidor), por lo que sobreviven a reinicios.

Este `docker-compose.yml` es independiente del de la raíz (Kestra, PSet 2): se ejecuta siempre desde `pset_3/`.

## Conexión a Snowflake y API de Anthropic

```bash
cp .env.example .env
```

Editar `.env` con la misma cuenta, usuario y llave del PSet 2 (`SNOWFLAKE_PRIVATE_KEY_PATH` debe ser la ruta absoluta a la llave `.p8`; la autenticación es por key-pair, sin contraseña). `.env` está ignorado por git. `MLFLOW_TRACKING_URI` ya apunta a `http://localhost:5001`.

La primera vez que un notebook pide los datos, construye `data/obt_muestra.parquet` (y su `.meta.json`) con una muestra estratificada de series de `M5.OBT.OBT_SALES` descargada desde Snowflake; las ejecuciones siguientes lo reutilizan sin conectarse. Para reconstruirlo, borrar `data/`.

`ANTHROPIC_API_KEY` solo la usa el notebook 03, y únicamente si falta alguna respuesta en `docs/llm_cache.jsonl` (cada pronóstico del LLM se guarda ahí). Con el caché completo no hace falta y puede quedar sin valor.

## Orden de ejecución de los notebooks

Los notebooks viven en `notebooks/` y se ejecutan en este orden; cada uno depende de los anteriores (03 a 05 leen y escriben corridas en MLflow, que debe estar levantado).

| # | Notebook | Qué hace | Tiempo aprox. |
|---|---|---|---|
| 1 | `01_eda.ipynb` | Análisis exploratorio de la demanda semanal por serie. | segundos (la primera vez, más por la descarga de Snowflake) |
| 2 | `02_features.ipynb` | Catálogo de features, features derivadas del EDA, codificación y prueba de no fuga. | ~1 min |
| 3 | `03_baseline_candidatos.ipynb` | Líneas base (ingenua y regla de negocio), preparación de datos y cinco candidatos (Ridge, Random Forest, LightGBM, MLP y un modelo fundacional zero-shot), más un pronóstico con un LLM. | ~25 min |
| 4 | `04_tuning.ipynb` | Ajuste de hiperparámetros (30 configuraciones por modelo) de los tres mejores candidatos entrenables. | ~1,5 a 2 h |
| 5 | `05_seleccion.ipynb` | Elige ganador y segundo con la validación, compara con la regla de negocio, los evalúa una sola vez en la prueba, mide costo y explicabilidad, los registra (`champion` y `challenger`), reproduce la métrica en un proceso limpio y exporta `docs/corridas.csv`. | ~1 min |
| 6 | `06_validacion_complementaria.ipynb` | Comprobaciones que no cambian ninguna decisión ni escriben corridas; lee los hiperparámetros de `docs/corridas.csv`, así que cualquier integrante lo puede correr con su propia OBT, sin el MLflow del experimento: CV temporal frente a CV al azar (`docs/validacion_esquemas.csv`), desempate por `exceso_usd` con el cuantil calibrado fuera de muestra, MLP con el objetivo escalado y reproducción de la métrica del campeón desde cero (o con el modelo del registro, si hay un MLflow con él). | ~15 a 45 min |

Para ejecutarlos todos en orden y guardar las salidas en los propios archivos (desde `pset_3/`, con MLflow levantado):

```bash
for nb in 01_eda 02_features 03_baseline_candidatos 04_tuning 05_seleccion 06_validacion_complementaria; do
  .venv/bin/jupyter nbconvert --to notebook --execute --inplace \
    --ExecutePreprocessor.timeout=-1 notebooks/$nb.ipynb || break
done
```

Antes de ejecutar, hacer commit de los cambios en `src/`: cada corrida guarda el hash del commit en el tag `git_commit` y lo marca `-dirty` si `src/` tiene cambios sin commitear.

### Guardas: cómo repetir una ejecución

Los notebooks 03, 04 y 05 se niegan a duplicar corridas (no borran nada). Para repetir uno, borrar antes lo que escribió, en la interfaz de MLflow o con `MlflowClient`:

- **03:** las corridas del experimento `m5-forecast` con tag `fase` en `baseline`, `preparacion`, `candidato` y `llm`.
- **04:** las corridas con `fase = tuning` (padres e hijas).
- **05:** la corrida con `fase = final` y todas las versiones del modelo registrado `m5-forecast-modelo`.

Repetir un notebook obliga a repetir los siguientes. Los notebooks 01, 02 y 06 no escriben en MLflow y se pueden repetir libremente (el 06 usa el registro del 05 solo si está disponible).

### En Windows (PowerShell)

El código no depende del sistema operativo (las rutas usan `pathlib`). Cambian solo los comandos:

| macOS / Linux | Windows (PowerShell) |
|---|---|
| `uv pip install -r requirements.txt --python .venv/bin/python` | `uv pip install -r requirements.txt --python .venv\Scripts\python.exe` |
| `source .venv/bin/activate` | `.venv\Scripts\Activate.ps1` |
| `brew install libomp` | No hace falta: la rueda de LightGBM para Windows ya trae OpenMP. |
| `.venv/bin/jupyter ...`, `.venv/bin/pytest ...` | `.venv\Scripts\jupyter ...`, `.venv\Scripts\pytest ...` |
| `SNOWFLAKE_PRIVATE_KEY_PATH=/ruta/absoluta/rsa_key.p8` | `SNOWFLAKE_PRIVATE_KEY_PATH=C:/Users/<usuario>/ruta/rsa_key.p8` (con `/` o con `\\`) |

Para ejecutar todos los notebooks en orden:

```powershell
foreach ($nb in "01_eda", "02_features", "03_baseline_candidatos", "04_tuning", "05_seleccion", "06_validacion_complementaria") {
  .venv\Scripts\jupyter nbconvert --to notebook --execute --inplace --ExecutePreprocessor.timeout=-1 "notebooks/$nb.ipynb"
  if ($LASTEXITCODE -ne 0) { break }
}
```

Docker Desktop debe estar abierto para `docker compose up -d`. Chronos-2 elige solo el dispositivo (`mps` en Mac; en Windows y Linux, `cpu`), así que en Windows el modelo fundacional del notebook 03 tarda más.

## Experimento y modelo registrado

Las corridas van al experimento `m5-forecast`. El notebook 05 registra el ganador y el segundo como versiones del modelo `m5-forecast-modelo`, con los alias `champion` y `challenger`; cargar el ganador: `mlflow.sklearn.load_model("models:/m5-forecast-modelo@champion")`.

`M5_DATOS_DEV=1` ejecuta con una copia local para trabajar sin conexión; no produce evidencia.

## Pruebas

```bash
.venv/bin/pytest tests/ -q
```

Cubren la construcción de features y la ausencia de fuga, la validación y las métricas, el registro de corridas y el tuning, el modelo fundacional y el LLM. Usan una submuestra del snapshot `data/dev/` (si no existe, se construye desde Snowflake), así que necesitan la conexión a Snowflake la primera vez.

## Apagar

```bash
docker compose stop      # detiene el servidor y conserva todo
docker compose down      # elimina el contenedor y conserva el volumen
docker compose down -v   # elimina además el volumen
```

Advertencia: `docker compose down -v` borra el historial de corridas y el registro de modelos de forma irreversible.

## Estructura

```
pset_3/
├── docker-compose.yml      servidor de MLflow
├── .env.example            plantilla de variables de entorno
├── requirements.txt
├── pytest.ini
├── notebooks/              los seis notebooks, en orden de ejecución
├── src/                    código reutilizado por los notebooks
│   ├── config.py           constantes (rutas, validación, MLflow)
│   ├── datos.py            snapshot de la muestra desde Snowflake
│   ├── features.py         tabla de modelado semanal
│   ├── pipeline.py         preprocesamiento, modelos y regla de negocio
│   ├── validacion.py       cortes temporales, métricas y métrica de negocio
│   ├── tracking.py         registro de corridas en MLflow
│   ├── tuning.py           ajuste de hiperparámetros con Optuna
│   ├── fundacional.py      modelo fundacional (zero-shot)
│   └── llm.py              pronóstico con un LLM (API de Anthropic)
├── tests/                  pruebas con pytest
├── data/                   snapshot local de la muestra (no se versiona)
└── docs/
    ├── figuras/            gráficos generados por los notebooks
    ├── llm_cache.jsonl     respuestas del LLM (evita repetir llamadas a la API)
    ├── corridas.csv        todas las corridas del experimento (lo exporta el notebook 05)
    └── validacion_esquemas.csv  CV temporal frente a CV al azar (lo escribe el notebook 06)
```
