import os

# Al importarse, MLflow imprime una pista sobre sus herramientas de ayuda (mlflow/agent/hint.py) si detecta ciertas
# variables de entorno de automatización; la variable MLFLOW_DISABLE_AGENT_HINT la desactiva. No informa nada del
# experimento y ensucia las salidas guardadas de los notebooks. Debe fijarse antes de importar mlflow, por eso va aquí.
os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")

# lightgbm debe cargarse antes que torch (lo trae chronos-forecasting): en macOS ambos incluyen su propia
# libomp y, si torch entra primero, el ajuste de LightGBM cierra el proceso. Importar `src` fija el orden.
import lightgbm  # noqa: F401
