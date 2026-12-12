#!/usr/bin/env bash
# Construye docs/PSet4_memo_<apellidos>.pdf: cuerpo (PSet4_memo_fuente.html) + anexos (memos de los PSets 1–3 y
# docs/cambios.md). Requiere Microsoft Edge (o Chrome con EDGE=...), pandoc y pdfunite (poppler).
#   bash docs/memo/construir_memo.sh   (desde proyecto_final/)
set -euo pipefail
cd "$(dirname "$0")"
EDGE="${EDGE:-/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge}"
TMP="$(mktemp -d)"
SALIDA="../PSet4_memo_Soto_Tulcan_Avalos_Quiroga_Bucheli.pdf"

imprimir() {  # $1 = html, $2 = pdf
  "$EDGE" --headless=new --disable-gpu --user-data-dir="$TMP/perfil" --no-pdf-header-footer \
    --print-to-pdf="$2" "file://$(cd "$(dirname "$1")" && pwd)/$(basename "$1")" >/dev/null 2>&1 &
  local p=$!
  for _ in $(seq 1 60); do [ -s "$2" ] && break; sleep 1; done
  sleep 2; kill "$p" 2>/dev/null || true
}

# Anexo D: cambios.md con el mismo estilo del cuerpo.
{
  echo '<!doctype html><html lang="es"><head><meta charset="utf-8"><title>Anexo D — cambios.md</title>'
  sed -n '/<style>/,/<\/style>/p' PSet4_memo_fuente.html
  echo '</head><body><p class="nota">Anexo D — <code>docs/cambios.md</code></p>'
  pandoc -f gfm -t html ../cambios.md
  echo '</body></html>'
} > "$TMP/anexo_d.html"

imprimir PSet4_memo_fuente.html "$TMP/cuerpo.pdf"
imprimir "$TMP/anexo_d.html" "$TMP/anexo_d.pdf"
pdfunite "$TMP/cuerpo.pdf" \
  ../historial/PSet1_memo_Soto_Tulcan_Avalos-Quiroga-Bucheli.pdf \
  ../historial/PSet2_memo_Soto_Tulcan_Avalos-Quiroga-Bucheli.pdf \
  ../historial/PSet3_memo_Soto_Tulcan_Avalos_Quiroga_Bucheli.pdf \
  "$TMP/anexo_d.pdf" "$SALIDA"
echo "cuerpo: $(pdfinfo "$TMP/cuerpo.pdf" | awk '/Pages/{print $2}') páginas; total: $(pdfinfo "$SALIDA" | awk '/Pages/{print $2}') → $SALIDA"
rm -rf "$TMP"
