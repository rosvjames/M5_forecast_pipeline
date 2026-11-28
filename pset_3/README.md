# PSet 3: experimentación y selección de modelos

Experimentación y selección de modelo de pronóstico sobre la tabla `M5.OBT.OBT_SALES` construida en el PSet 2 (ventas diarias de Walmart, dataset M5). Cada corrida (parámetros, métricas, artefactos y modelos) se registra en un servidor de MLflow local.

## Requisitos

- macOS o Linux con Docker y Docker Compose v2.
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

## Conexión a Snowflake

```bash
cp .env.example .env
```

Editar `.env` con la misma cuenta, usuario y llave del PSet 2 (`SNOWFLAKE_PRIVATE_KEY_PATH` debe ser la ruta absoluta a la llave `.p8`; la autenticación es por key-pair, sin contraseña). `.env` está ignorado por git. `MLFLOW_TRACKING_URI` ya apunta a `http://localhost:5001`.

## Orden de ejecución de los notebooks

Los notebooks viven en `notebooks/` y se ejecutan en este orden. Todos están pendientes.

1. `01_eda.ipynb` (pendiente)
2. `02_features.ipynb` (pendiente)
3. `03_baseline_candidatos.ipynb` (pendiente)
4. `04_tuning.ipynb` (pendiente)
5. `05_seleccion.ipynb` (pendiente)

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
├── docker-compose.yml   servidor de MLflow
├── .env.example         plantilla de variables de entorno
├── requirements.txt
├── notebooks/           pendiente
├── src/                 datos.py y pipeline.py (pendiente)
└── docs/                corridas.csv y memo en PDF (pendiente)
```
