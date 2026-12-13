# Imagen de las tareas Python de Kestra. Solo dependencias: el código del repo se monta en /repo al ejecutar,
# así un cambio en src/ o monitoreo/ no exige reconstruir la imagen.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && git config --system --add safe.directory '*'
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
ENV PYTHONUNBUFFERED=1 MLFLOW_DISABLE_AGENT_HINT=1
WORKDIR /repo/proyecto_final
