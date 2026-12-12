"""Esquemas de entrada y salida de la API.

Los rangos son de DOMINIO (lo que tiene sentido para la variable), no los observados en el entrenamiento:
una venta no puede ser negativa, un mes está entre 1 y 12, un indicador es 0 o 1. Un valor fuera de dominio
es un error del cliente (422), no una extrapolación del modelo.

Los nombres y el orden de las features salen de `src.features.FEATURES`, la misma fuente que el entrenamiento;
una prueba (tests/test_contrato.py) comprueba que este esquema coincide con la firma del modelo registrado.
"""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

DEPARTAMENTOS = ("FOODS_1", "FOODS_2", "FOODS_3", "HOBBIES_1", "HOBBIES_2", "HOUSEHOLD_1", "HOUSEHOLD_2")
TIENDAS = ("CA_1", "CA_2", "CA_3", "CA_4", "TX_1", "TX_2", "TX_3", "WI_1", "WI_2", "WI_3")


def _entero_exacto(valor):
    """Acepta 3.0 como 3 (así envían los enteros algunas bases de datos y pandas), pero no 3.5 ni "3"."""
    if isinstance(valor, float) and valor.is_integer():
        return int(valor)
    return valor


# Decimal finito (JSON no admite NaN ni infinito, pero el analizador de Python sí: se rechazan igual).
_Decimal = dict(allow_inf_nan=False)
Entero = Annotated[int, BeforeValidator(_entero_exacto)]


class SolicitudPrediccion(BaseModel):
    """Una serie (producto × tienda) en un origen: sus 26 features más los datos de control."""

    # strict: "3" no es un número; extra="forbid": un campo mal escrito es un error, no se ignora en silencio.
    model_config = ConfigDict(extra="forbid", strict=True)

    # ---- Identificación y datos de control (no entran al modelo) ----
    item_id: str = Field(min_length=1, max_length=64, description="Producto, por ejemplo FOODS_3_090.")
    escala: float = Field(gt=0, **_Decimal, description="Escala de error de la serie (≥ 1 por construcción): "
                          "el stock de seguridad es q_dept · sqrt(escala).")
    inventario_actual: float | None = Field(None, ge=0, **_Decimal, description="Unidades en inventario hoy. "
                                            "Con él, la decisión dice cuántas unidades pedir.")
    lote: Entero | None = Field(None, ge=0, description="Lote de producción, para trazabilidad.")
    origen: Entero | None = Field(None, ge=0, description="Día de origen (d_num), para trazabilidad.")

    # ---- Historia de ventas (unidades por ventana previa al origen) ----
    ventas_7d: float = Field(ge=0, **_Decimal)
    ventas_14d: float = Field(ge=0, **_Decimal)
    ventas_28d: float = Field(ge=0, **_Decimal)
    ventas_56d: float = Field(ge=0, **_Decimal)
    ventas_91d: float | None = Field(None, ge=0, **_Decimal, description="Nula si hay menos de 13 semanas de historia.")
    ventas_ly: float | None = Field(None, ge=0, **_Decimal, description="Nula si hay menos de un año de historia.")
    desv_8s: float = Field(ge=0, **_Decimal)
    max_8s: float = Field(ge=0, **_Decimal)

    # ---- Intermitencia y tendencia ----
    semanas_cero_8s: Entero = Field(ge=0, le=8)
    dias_cero_28d: float = Field(ge=0, le=1, **_Decimal, description="Proporción de los 28 días previos sin ventas.")
    dias_desde_venta: Entero = Field(ge=1, le=91, description="Días desde la última venta, con tope en 91.")
    tendencia: float = Field(ge=0, **_Decimal)

    # ---- Precio ----
    precio: float = Field(gt=0, **_Decimal)
    precio_rel_91d: float | None = Field(None, gt=0, **_Decimal, description="Nula si hay menos de 91 días de precios.")

    # ---- Calendario de la semana objetivo ----
    n_dias_evento: Entero = Field(ge=0, le=7)
    evento_cultural: Entero = Field(ge=0, le=1)
    evento_nacional: Entero = Field(ge=0, le=1)
    evento_religioso: Entero = Field(ge=0, le=1)
    evento_deportivo: Entero = Field(ge=0, le=1)
    n_dias_snap: Entero = Field(ge=0, le=7)
    snap_foods: Entero = Field(ge=0, le=7)
    navidad_en_semana: Entero = Field(ge=0, le=1)
    mes: Entero = Field(ge=1, le=12)
    semana_del_anio: Entero = Field(ge=1, le=53)

    # ---- Categóricas (listas cerradas) ----
    dept_id: Literal[DEPARTAMENTOS]  # type: ignore[valid-type]
    store_id: Literal[TIENDAS]  # type: ignore[valid-type]


class RespuestaPrediccion(BaseModel):
    id_prediccion: str = Field(description="UUID de la predicción; es la llave en el registro.")
    prediccion_unidades_7d: float = Field(description="Unidades pronosticadas para los próximos 7 días.")
    stock_seguridad: float = Field(description="q_dept · sqrt(escala), en unidades.")
    punto_reorden: float = Field(description="Pronóstico + stock de seguridad, en unidades.")
    decision: str
    unidades_a_pedir: int | None = Field(description="Nulo si la solicitud no trae inventario_actual.")
    version_modelo: str
    run_id: str | None
    respaldo: bool = Field(description="Verdadero si la respuesta salió de la regla ventas_28d / 4 y no del modelo.")
    latencia_ms: float
