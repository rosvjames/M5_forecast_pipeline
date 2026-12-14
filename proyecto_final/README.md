# M5 Forecast — Proyecto final (PSets 1 a 4)

Grupo: Isabella Tulcán, Gabriel Ávalos, Keoma Quiroga, David Bucheli, James Soto

Video de la demostración (4:41): https://youtu.be/xtCYDWPaYQ4

Pronóstico de la demanda de la semana siguiente por producto y tienda (dataset M5 de Walmart) para fijar el
**stock de seguridad y el punto de reorden** que cubren el 95 % de las semanas con el menor inventario posible.
La API recibe las features de una serie y su inventario actual y responde cuántas unidades pedir.

```
Kaggle → Kestra → BRONZE → dbt → SILVER → GOLD → Spark → OBT → notebooks + MLflow → Model Registry (@champion)
                                                                                         │
              Grafana ← Postgres ← MONITOREO / ALERTAS ← Kestra (lotes) → API FastAPI ←──┘
                                                │
                                 reentrenamiento → challenger → aprobación humana → @champion
```

| Documento | Contenido |
|---|---|
| [`docs/enfoque_proyecto.md`](docs/enfoque_proyecto.md) | Pregunta de negocio, métricas, baselines y censura (PSet 1 → 2) |
| [`docs/cambios.md`](docs/cambios.md) | Cada decisión que cambió entre PSets y por qué |
| [`docs/calidad_datos.md`](docs/calidad_datos.md) | Diagnóstico de calidad de los datos (PSet 2) |
| [`README_pset2.md`](README_pset2.md) | Detalle del pipeline de datos: modelo Gold, backfill, dbt, Spark, problemas frecuentes |
| [`README_pset3.md`](README_pset3.md) | Detalle de la experimentación: notebooks, guardas de MLflow, Windows |
| `docs/historial/` | Memos entregados en los PSets 1 a 3 |
| [`docs/PSet4_memo_Soto_Tulcan_Avalos_Quiroga_Bucheli.pdf`](docs/PSet4_memo_Soto_Tulcan_Avalos_Quiroga_Bucheli.pdf) | Documento técnico final (10 páginas + anexos) |

## Resultados

Simulación de 12 lotes semanales (d_1858 a d_1935, 3.000 series por lote, 36.000 predicciones), servidos por la
API y orquestados por Kestra. Desde el lote 6 se induce una deriva en FOODS: las ventas suben 40 % y luego 5 % por
semana. Las cifras salen de los CSV de `docs/` y del notebook
[`07_analisis_monitoreo`](notebooks/07_analisis_monitoreo.ipynb).

**Negocio.** La métrica es el exceso a igual servicio: el inventario que sobra, en USD por serie y semana, al
fijar el stock para cubrir el 95 % de las semanas. Menos es mejor. Se compara con la regla `ventas_28d/4`.

| Lotes | Modelo (versión) | Modelo | Regla | Ahorro | Servicio modelo / regla |
|---|---|---|---|---|---|
| 1–5, sin deriva | v3 | 44,18 | 47,38 | **3,20 (6,7 %)** | 0,945–0,959 / 0,944–0,965 |
| 6–12, con deriva | v3 → v5 → v6 | 57,52–71,32 | 61,62–70,48 | 2,07 (3,2 %) | 0,829–0,861 / 0,827–0,888 |
| 1–12 | | | | **2,54** | |

- El modelo necesita menos inventario que la regla en 11 de los 12 lotes. Solo pierde en el lote 11, por 0,85 USD.
- En las 3.000 series, el ahorro medio equivale a unos 7.600 USD menos de inventario inmovilizado. Suponiendo un
  costo de mantener inventario de 25 % anual, son unos 1.900 USD al año; es un supuesto porque M5 no trae costos.
- No reponer no inmoviliza nada, pero pierde entre 57 y 95 USD de venta por serie y semana.
- Con la deriva ningún método llega al 95 % de servicio. Los modelos reentrenados heredan los cuantiles del stock
  de seguridad calibrados antes de la deriva: el pronóstico se actualiza, pero el colchón no. Es la principal
  limitación y el primer paso a seguir.

**Monitoreo.** Hubo 64 alertas en los 12 lotes; las 22 de severidad alta aparecen todas desde el lote 7, cuando la
deriva ya está en las entradas. El PSI de FOODS llegó a 0,71. Hubo 4 falsas alarmas, todas de severidad baja:
`precio_rel_91d` en HOBBIES, en los lotes 5, 6, 11 y 12. La API respondió con una latencia p50 de 42–44 ms y p95 de
62–67 ms, 0,5 % de 4xx (las solicitudes inválidas enviadas a propósito) y 0 errores 5xx.

**Reentrenamiento.** El disparador pide 2 lotes seguidos con WRMSSE sobre 0,7857. Cada challenger se promueve solo
con aprobación humana en Kestra:

| Disparo (lote) | Cambio | Mejora en exceso (USD) | Regla (mejora > 0,70) | Decisión |
|---|---|---|---|---|
| 8 | v3 → v5 | +1,85 | Promover | Aprobado |
| 10 | v5 → v6 | +1,16 | Promover | Aprobado |
| 12 | v6 → v7 | +0,25 | No promover | Rechazado; sigue la v6 |

**Rollback.** Medido el 12-dic-2026 con 3 idas y vueltas entre la v6 y la v5, en la máquina local:

- **Con `src.rollback`:** 2,6–3,8 s de punta a punta, mediana 2,8 s, y la API sirve la versión pedida.
  - Unos 1,8 s son arrancar Python e importar MLflow.
  - La recarga del modelo en la API tarda unos 0,5 s.
- **Sin llamar a `/admin/recargar`:** el hilo de la API detecta el alias nuevo en 11 y 30 s, según en qué punto
  del intervalo de 30 s cae el cambio.

---

## Requisitos

- Docker con Compose v2 (Docker Desktop u OrbStack), con al menos **8 GB de RAM** asignados.
- [`uv`](https://docs.astral.sh/uv/) y Python 3.12 para los notebooks y las pruebas. En macOS, `brew install libomp`
  (LightGBM).
- Una cuenta de Snowflake con los roles `SYSADMIN` y `USERADMIN` (un trial sirve) y una cuenta de Kaggle.

## 1. Configuración

```bash
git clone https://github.com/rosvjames/M5_forecast_pipeline.git
cd M5_forecast_pipeline/proyecto_final
cp .env.example .env
```

Todos los valores van en `proyecto_final/.env`, que está en `.gitignore`. **Nunca lo subas al repositorio.**

1. **Snowflake.**
   1. Crea el par de llaves fuera del repositorio.
   2. Ejecuta [`snowflake/setup.sql`](snowflake/setup.sql) completo en una worksheet. Crea el warehouse, la base `M5`, los esquemas `BRONZE`, `SILVER`, `GOLD`, `OBT` y `PRODUCCION`, el rol `M5_PIPELINE` y el usuario de servicio.
   3. Registra la llave pública.

   Los comandos exactos están en [README_pset2.md, paso 2](README_pset2.md#2-snowflake).
2. **Kaggle.** Acepta las reglas de la competencia M5 y pon tu token en base64 en `SECRET_KAGGLE_API_TOKEN`
   ([paso 3](README_pset2.md#3-kaggle)).
3. **El resto de `.env`:**

| Variable | Valor |
|---|---|
| `SNOWFLAKE_ACCOUNT`, `SNOWFLAKE_USER`, `SNOWFLAKE_ROLE`, `SNOWFLAKE_WAREHOUSE`, `SNOWFLAKE_DATABASE` | Cuenta propia; el resto ya viene con los nombres de `setup.sql` |
| `SNOWFLAKE_PRIVATE_KEY_PATH` | Ruta **absoluta** a `rsa_key.p8` (dbt, Spark, notebooks y tareas de Kestra) |
| `SECRET_SNOWFLAKE_PRIVATE_KEY` | La misma llave en base64 (flows de ingesta de Kestra) |
| `SNOWFLAKE_ESQUEMA_PRODUCCION` | `PRODUCCION`: esquema de los lotes, predicciones, monitoreo y alertas |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Base interna de Kestra; también aloja la copia `tablero` que lee Grafana |
| `KESTRA_USER`, `KESTRA_PASSWORD` | Credenciales de la UI de Kestra (email; ≥ 8 caracteres con mayúscula y número) |
| `RUTA_REPO` | Ruta absoluta de la raíz del repositorio (la carpeta que contiene `proyecto_final/`) |
| `API_TOKEN` | Token de los endpoints `/admin` y `/registro` de la API. Genéralo con `openssl rand -hex 24` |
| `MODO_RESPALDO` | `0`. Con `1` la API arranca respondiendo con la regla de negocio |
| `GRAFANA_PASSWORD` | Contraseña del usuario `admin` de Grafana |
| `MLFLOW_TRACKING_URI` | `http://localhost:5001` (notebooks y scripts que corren en tu equipo) |
| `ANTHROPIC_API_KEY` | Vacía: el notebook 03 usa el caché `docs/llm_cache.jsonl` |

## 2. Levantar la infraestructura

```bash
docker compose up -d --build
```

Un solo comando levanta todo. El primer arranque de Kestra tarda unos minutos.

| Servicio | URL | Para qué |
|---|---|---|
| Kestra | http://localhost:8080 | Orquesta ingesta, transformación, lotes, monitoreo y reentrenamiento |
| Spark | http://localhost:8090 | Construye la OBT |
| MLflow | http://localhost:5001 | Corridas y Model Registry (`m5-forecast-modelo`) |
| Reposición | http://localhost:3001 | Frontend del encargado de tienda: pedido de la semana y detalle de cada producto |
| API | http://localhost:8000/docs | Servicio de predicción (FastAPI) |
| Grafana | http://localhost:3000 | Tablero de monitoreo (se ve sin iniciar sesión) |

Además corren servicios que terminan solos:

- `kestra-flujos` publica los flows de `kestra/` en Kestra; vuelve a ejecutarlo con `docker compose run --rm kestra-flujos` después de editar un flow.
- `tareas` construye la imagen `m5-tareas:local`, con la que Kestra corre las tareas de Python.

Entorno local para los notebooks y las pruebas:

```bash
uv venv --python 3.12 .venv
uv pip install -r requirements.txt --python .venv/bin/python
```

## 3. Orden de ejecución completo

### Fuente → Raw → Bronze

En Kestra, namespace `m5.pipeline`:

1. Ejecuta `ingest_raw`. Descarga M5 de Kaggle, sube los CSV al stage y carga `CALENDAR` y `SELL_PRICES`.
2. Haz el backfill de `load_sales_week` (semanas 0–277) desde **Triggers → weekly → Backfill executions**. Tarda unas 2 h 45 min.

Pasos y conteos esperados en [README_pset2.md, paso 7](README_pset2.md#7-cargar-la-capa-bronze-ingesta).

### Bronze → Silver → Gold → OBT

Al cargar la última semana, el flow `transform` corre solo: ejecuta `dbt build` (Silver, Gold y 133 tests) y
después `build_obt.py` en Spark, que escribe `M5.OBT.OBT_SALES` (59.181.090 filas). Para reconstruir a mano,
ejecuta `transform` con `force = true`.

### EDA, modelo y registro (notebooks)

Con MLflow arriba, ejecuta los notebooks en orden: `01_eda`, `02_features`, `03_baseline_candidatos`,
`04_tuning` y `05_seleccion`. El primero descarga de la OBT una muestra estratificada de 3.000 series de clase A.

```bash
for nb in 01_eda 02_features 03_baseline_candidatos 04_tuning 05_seleccion; do
  .venv/bin/jupyter nbconvert --to notebook --execute --inplace --ExecutePreprocessor.timeout=-1 notebooks/$nb.ipynb || break
done
```

El notebook 05 registra el ganador del PSet 3 (LightGBM) como versión 1 de `m5-forecast-modelo`. Los notebooks
03 a 05 no duplican corridas; para repetirlos, ver [README_pset3.md](README_pset3.md#guardas-cómo-repetir-una-ejecución).

### Modelo de producción y lotes

```bash
set -a; . ./.env; set +a
.venv/bin/python -m src.simulacion             # publica ENTRENAMIENTO_BASE, LOTES y TARGETS en Snowflake
.venv/bin/python -m src.reentrenar produccion  # entrena con corte d_1857 y lo registra como @champion
```

`src.simulacion` toma los 12 orígenes semanales posteriores al corte (d_1858 a d_1935) y separa las features
(LOTES) de los targets (TARGETS), porque el target de un lote llega una semana después. Desde el lote 6
(d_1893) induce una deriva en FOODS: las ventas suben 40 % y luego 5 % por semana.

`src.reentrenar produccion` reentrena el modelo con los mismos hiperparámetros del ganador del PSet 3, usando solo
datos hasta d_1857. Así ninguno de los 12 lotes cae dentro de su entrenamiento.

### API, simulación, monitoreo y reentrenamiento

En Kestra, namespace `m5.produccion`, ejecuta `produccion_lotes` con `lote_inicio = 1`, `lote_fin = 12` y
`reiniciar = true`. Por cada lote:

1. `puntuar`: lee el lote de Snowflake y llama a `POST /predecir` por cada serie (3.000 solicitudes, más 0,5 % de
   solicitudes inválidas a propósito). El inventario de cada serie es lo que quedó de la semana anterior.
2. `cargar_registro`: copia el registro de la API (predicciones y solicitudes) a `PREDICCIONES` y `SOLICITUDES`.
3. Subflow `monitoreo`:
   1. Calcula métricas de sistema, modelo, datos y deriva. También evalúa el lote anterior, cuyo target ya llegó.
   2. Guarda `MONITOREO`, `DESEMPENO` y `ALERTAS`.
   3. Copia esas tablas a Postgres para Grafana.
   4. Registra las alertas altas en el log de Kestra.
   5. Si se cumple el disparador, lanza `reentrenamiento`.
4. Subflow `reentrenamiento`:
   1. Entrena un challenger con los lotes cuyo target ya llegó.
   2. Lo compara con el champion en el último lote etiquetado y aplica la regla de promoción.
   3. **Se detiene en la tarea `aprobacion`.** En la ejecución pausada, pulsa *Resume*, marca `aprobado` y escribe el `motivo`.
   4. Si se aprueba, mueve el alias `champion` y la API carga el nuevo modelo sin reconstruir la imagen.

La simulación completa tarda unos 40 minutos más el tiempo de la aprobación.

## 4. Pruebas

```bash
.venv/bin/python -m pytest -q
```

| Archivo | Qué comprueba |
|---|---|
| `test_contrato.py` | 200 con el esquema esperado; 422 con campo faltante, tipo incorrecto o categoría desconocida |
| `test_modelo.py` | El modelo de `tests/fixtures/modelo_v3` reproduce el WRMSSE registrado en MLflow sobre `muestra.parquet` |
| `test_comportamiento.py` | Reglas de negocio que el modelo debe cumplir |
| `test_respaldo.py` | Si el modelo no carga, la API responde con la regla `ventas_28d/4` y lo indica |
| `test_registro.py` | Cada predicción queda registrada con id, timestamp, entradas, salida, versión y latencia |

El resto de las pruebas, del PSet 3, cubre features sin fuga, validación, tracking y tuning.

CI (`.github/workflows/ci.yml`) corre pytest y construye la imagen en cada push y pull request. Los dos workflows están en `.github/` de la raíz del repositorio, no en `proyecto_final/`: GitHub Actions solo los lee ahí.
CD (`cd.yml`) publica la imagen en `ghcr.io/rosvjames/m5-forecast-api:<sha>` en cada merge a `main` con CI en verde.
`docker-compose.yml` usa esa imagen: por defecto descarga `ghcr.io/rosvjames/m5-forecast-api:758a49b7c3f7…`, publicada con el merge del PR #3. Es pública, así que no pide credenciales. Es `linux/amd64`: en Apple Silicon corre emulada, porque el compose fija `platform: linux/amd64`.
Para otra versión publicada, pon su sha en `API_TAG` del `.env`. Para construirla desde el código, usa `API_TAG=local docker compose up -d --build api`.

## 5. Operación de la API

```bash
curl localhost:8000/salud
curl localhost:8000/modelo
curl -X POST localhost:8000/predecir -H "Content-Type: application/json" -d @tests/fixtures/solicitud_ejemplo.json
```

**Pedido de la semana** (lo lee el frontend; sin token, solo lectura):

```bash
curl "localhost:8000/pedidos?tienda=CA_1"          # último lote: productos de mayor a menor valor y total por tienda
curl localhost:8000/pedidos/CA_1/FOODS_3_785        # un producto, con las entradas con que se calculó
```

El pedido de una serie es la primera predicción con inventario de ese lote; los recálculos posteriores no lo
cambian. «Requiere atención» marca los productos agotados y los que piden al menos el doble o como mucho la mitad
que la semana anterior, con un cambio de 10 unidades o más.

**Frontend** (http://localhost:3001): React compilado con Vite y servido por nginx (`frontend/`). nginx reenvía a la
API solo `GET /pedidos`, `GET /salud` y `POST /predecir`; `/admin` y `/registro` no pasan por él. «Recalcular»
llama a `/predecir` con los datos corregidos y sin lote, así que no entra en las métricas del lote; si la API
rechaza los datos (422), la pantalla muestra su mensaje. «Confirmar pedido» es de demostración: solo queda
guardado en el navegador.

**Interruptor de respaldo** (regla de negocio en lugar del modelo):

```bash
curl -X POST localhost:8000/admin/respaldo -H "X-API-Token: $API_TOKEN" -H "Content-Type: application/json" -d '{"activo": true}'
```

También se activa al arrancar, con `MODO_RESPALDO=1`.

**Rollback** (volver a la versión anterior sin reconstruir la imagen):

```bash
set -a; . ./.env; set +a; export MLFLOW_TRACKING_URI=http://localhost:5001
.venv/bin/python -m src.rollback --version 3 --motivo "el challenger empeoró el servicio"
```

El script mueve el alias `champion`, llama a `/admin/recargar` y comprueba que `/modelo` muestre la versión
pedida; tarda unos 3 s (medición en [Resultados](#resultados)). Sin la llamada, la API detecta el cambio sola en
menos de 30 s. Si la versión no carga (por ejemplo,
porque no tiene `cuantiles.json`), la API sigue con la anterior y el script devuelve el alias a esa versión.

## 6. Evidencia

`python -m src.exportar` escribe en `docs/`:

| Archivo | Contenido |
|---|---|
| `corridas.csv` | Corridas del experimento, incluidas las del PSet 4 |
| `predicciones.csv` | Respuestas de la API |
| `monitoreo.csv` | Métricas de cada lote |
| `desempeno.csv` | Desempeño de cada lote |
| `alertas.csv` | Alertas disparadas |
| `reentrenamientos.csv` | Corridas de MLflow con `fase = reentrenamiento` |
| `decisiones_reentrenamiento.csv` | Bitácora de cada reentrenamiento: disparo, comparación, regla y decisión humana |

Cada predicción se rastrea así:

1. `version_modelo` y `run_id` llevan a la corrida en MLflow.
2. Esa corrida tiene los tags `tabla_obt` y `tablas_gold` (linaje) y el parámetro `datos_sha256`, el hash del snapshot de entrenamiento derivado de la OBT.

## 7. Apagar

```bash
docker compose down      # conserva los volúmenes (Kestra, MLflow, registro de la API, Grafana)
docker compose down -v   # BORRA además el historial de MLflow y el registro de predicciones
```

## Seguridad

- `.env`, las llaves (`*.p8`) y los tokens nunca se versionan.
- La API exige `X-API-Token` en `/admin` y `/registro`; sin token configurado, los rechaza.
- Snowflake se usa con un usuario de servicio y un rol de mínimo privilegio, nunca `ACCOUNTADMIN`.
- Los datos de M5 no están en el repositorio: las reglas de Kaggle no permiten redistribuirlos.
