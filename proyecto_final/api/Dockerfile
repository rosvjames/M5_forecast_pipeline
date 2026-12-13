# API de predicción de demanda M5. Contexto de construcción: proyecto_final/
#   docker build -f api/Dockerfile -t m5-forecast-api .
FROM python:3.12-slim

# LightGBM necesita la biblioteca OpenMP (libgomp) del sistema.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app \
    MLFLOW_DISABLE_AGENT_HINT=1

# Primero las dependencias: la capa se reutiliza mientras no cambie requirements.txt.
COPY api/requirements.txt /app/api/requirements.txt
RUN pip install --no-cache-dir -r /app/api/requirements.txt

# El modelo (pickle) referencia clases de src/ (pipeline.py); MLflow las trae en el propio modelo,
# pero se copia src/ para que los nombres de las features salgan de la misma fuente que el entrenamiento.
COPY src/ /app/src/
COPY api/ /app/api/

# Usuario sin privilegios; /datos guarda el registro SQLite (se monta como volumen).
RUN useradd --system --uid 10001 --home-dir /app apiuser \
    && mkdir -p /datos && chown apiuser /datos
USER apiuser

EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=3 \
    CMD curl -fsS http://localhost:8000/salud || exit 1

CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
