# lightgbm debe cargarse antes que torch (lo trae chronos-forecasting): en macOS ambos incluyen su propia
# libomp y, si torch entra primero, el ajuste de LightGBM cierra el proceso. Importar `src` fija el orden.
import lightgbm  # noqa: F401
