"""Preprocesamiento y modelos del PSet 3. Todo modelo es un Pipeline que recibe el DataFrame crudo de features."""
from __future__ import annotations

import numpy as np
from sklearn.base import BaseEstimator, RegressorMixin, clone
from sklearn.compose import ColumnTransformer, TransformedTargetRegressor
from sklearn.impute import SimpleImputer
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import FunctionTransformer, OneHotEncoder, StandardScaler

from src.features import FEATURES_CATEGORICAS, FEATURES_NUMERICAS_OTRAS, FEATURES_NUMERICAS_SESGADAS


def construir_preprocesador() -> ColumnTransformer:
    """Imputa con la mediana, aplica log1p a las de cola larga y escala; codifica las categóricas.

    `remainder="drop"`: las columnas de control (`_escala`, `y`, llaves...) nunca llegan al modelo.
    """
    sesgadas = Pipeline([("imputar", SimpleImputer(strategy="median")),
                         ("log", FunctionTransformer(np.log1p)),
                         ("escalar", StandardScaler())])
    otras = Pipeline([("imputar", SimpleImputer(strategy="median")), ("escalar", StandardScaler())])
    return ColumnTransformer([
        ("sesgadas", sesgadas, FEATURES_NUMERICAS_SESGADAS),
        ("otras", otras, FEATURES_NUMERICAS_OTRAS),
        ("categoricas", OneHotEncoder(handle_unknown="ignore", sparse_output=False), FEATURES_CATEGORICAS),
    ], remainder="drop")


class RecorteNoNegativo(RegressorMixin, BaseEstimator):
    """Envuelve un regresor y recorta sus predicciones a ≥ 0: la demanda no puede ser negativa."""

    def __init__(self, regresor):
        self.regresor = regresor

    def fit(self, X, y):
        self.regresor_ = clone(self.regresor).fit(X, y)
        return self

    def predict(self, X):
        return np.maximum(self.regresor_.predict(X), 0.0)


def construir_modelo(estimador, log_objetivo: bool = False) -> Pipeline:
    """Preprocesador + estimador (con recorte a ≥ 0). Con `log_objetivo` se entrena sobre log1p(y)."""
    if log_objetivo:
        estimador = TransformedTargetRegressor(regressor=estimador, func=np.log1p, inverse_func=np.expm1)
    return Pipeline([("prep", construir_preprocesador()), ("modelo", RecorteNoNegativo(estimador))])


class ReglaMediaMovil(RegressorMixin, BaseEstimator):
    """Regla de negocio actual: media de los últimos 28 días proyectada a 7. No aprende nada."""

    def fit(self, X, y=None):
        self.n_features_in_ = X.shape[1]  # marca de ajuste que exige scikit-learn
        return self

    def predict(self, X):
        return X["ventas_28d"].to_numpy(float) / 4


def construir_regla() -> Pipeline:
    return Pipeline([("regla", ReglaMediaMovil())])
