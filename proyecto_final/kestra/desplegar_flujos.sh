#!/bin/sh
# Publica todos los flujos de esta carpeta en Kestra por la API. Lo ejecuta el servicio kestra-flujos del compose.
# La importación crea el flujo si no existe y lo actualiza si cambió (idempotente).
set -e
URL="${KESTRA_URL:-http://kestra:8080}"
AUTH="$KESTRA_USER:$KESTRA_PASSWORD"

echo "Esperando a Kestra en $URL ..."
until curl -sf -o /dev/null -u "$AUTH" "$URL/api/v1/main/flows/search"; do sleep 3; done

fallos=0
for f in /flujos/*.yml; do
  code=$(curl -s -o /tmp/respuesta -w '%{http_code}' -u "$AUTH" -F "fileUpload=@$f" "$URL/api/v1/main/flows/import")
  echo "$(basename "$f") -> HTTP $code $(cat /tmp/respuesta)"
  [ "$code" -lt 300 ] || fallos=$((fallos + 1))
done
echo "Flujos con error: $fallos"
exit "$fallos"
