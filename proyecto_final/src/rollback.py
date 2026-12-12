"""Rollback: mueve el alias `champion` a otra versión del registro y comprueba que la API la sirve, sin reconstruir
la imagen.

Uso: python -m src.rollback --version 3 [--motivo "..."]

1. Lee /modelo (versión que sirve la API ahora).
2. Mueve `champion` a la versión pedida y deja un tag `rollback` con el motivo y la versión anterior.
3. Pide a la API que recargue (POST /admin/recargar); sin esa llamada la API lo detecta sola en ≤ 30 s.
4. Vuelve a leer /modelo y falla si no muestra la versión nueva.
"""
import argparse
import os
from datetime import datetime, timezone

import requests
from mlflow import MlflowClient

from src import config

URL_API = os.environ.get("URL_API", "http://localhost:8000")


def modelo_en_api() -> dict:
    r = requests.get(f"{URL_API}/modelo", timeout=30)
    r.raise_for_status()
    return r.json()


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", required=True, type=int)
    p.add_argument("--motivo", default="rollback manual")
    args = p.parse_args(argv)

    antes = modelo_en_api()
    print(f"API antes:   versión {antes.get('version')} · run_id {antes.get('run_id')}")
    cliente = MlflowClient(os.environ["MLFLOW_TRACKING_URI"])
    anterior = cliente.get_model_version_by_alias(config.MODELO_REGISTRADO, "champion").version
    cliente.set_registered_model_alias(config.MODELO_REGISTRADO, "champion", str(args.version))
    cliente.set_model_version_tag(config.MODELO_REGISTRADO, str(args.version), "rollback",
                                  f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC desde v{anterior}: {args.motivo}")
    print(f"Registro:    champion v{anterior} → v{args.version}")

    r = requests.post(f"{URL_API}/admin/recargar", headers={"X-API-Token": os.environ["API_TOKEN"]}, timeout=120)
    r.raise_for_status()
    despues = modelo_en_api()
    print(f"API después: versión {despues.get('version')} · run_id {despues.get('run_id')}")
    if str(despues.get("version")) != str(args.version):
        # La API no cambia de modelo si la versión nueva no carga (p. ej., le falta cuantiles.json): sigue con la
        # anterior. Se devuelve el alias para que el registro no diga algo distinto de lo que se sirve.
        cliente.set_registered_model_alias(config.MODELO_REGISTRADO, "champion", str(anterior))
        cliente.delete_model_version_tag(config.MODELO_REGISTRADO, str(args.version), "rollback")
        raise SystemExit(f"La API no pudo cargar la versión {args.version} ({r.json().get('error')}); "
                         f"champion vuelve a v{anterior}.")


if __name__ == "__main__":
    main()
