"""Figuras del memo técnico (PSet 3). Se ejecuta desde pset_3/ con el intérprete del proyecto:

    .venv/bin/python docs/memo/figuras_memo.py

Fuentes: docs/corridas.csv (resultados y tuning), la muestra local de datos (EDA) y las salidas de
notebooks/05_seleccion.ipynb (sesgo por grupo e importancia por bloque). No escribe nada fuera de docs/memo/img/.
"""
import json
import re
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))
IMG = RAIZ / "docs" / "memo" / "img"
IMG.mkdir(parents=True, exist_ok=True)

AZUL, NARANJA, VERDE, GRIS, ROJO, MORADO = "#0072B2", "#E69F00", "#009E73", "#8c8c8c", "#D55E00", "#7b5ea7"
plt.rcParams.update({"font.size": 7.5, "axes.titlesize": 8, "axes.labelsize": 7.5, "xtick.labelsize": 7,
                     "ytick.labelsize": 7, "legend.fontsize": 7, "axes.spines.top": False,
                     "axes.spines.right": False, "figure.dpi": 200, "axes.grid": True,
                     "grid.color": "#e3e6ea", "grid.linewidth": 0.5, "axes.axisbelow": True})
ANCHO = 7.3  # pulgadas: ancho útil de la página carta con márgenes de 15 mm


def salidas(nb, celda_contiene):
    """Texto de salida (stdout o text/plain) de la primera celda de código cuyo texto de salida contiene la cadena."""
    cuaderno = json.loads((RAIZ / "notebooks" / nb).read_text(encoding="utf-8"))
    for c in cuaderno["cells"]:
        if c["cell_type"] != "code":
            continue
        for o in c.get("outputs", []):
            t = o.get("text") or o.get("data", {}).get("text/plain")
            t = "".join(t) if isinstance(t, list) else t
            if t and celda_contiene in t:
                return t
    raise KeyError(celda_contiene)


# ---------------------------------------------------------------------------------------------
# 1. EDA: distribución del objetivo, atípicos y mapa de calor de correlación (desarrollo)
# ---------------------------------------------------------------------------------------------
def figura_eda():
    from src import datos, features
    diario, _ = datos.cargar_datos()
    tabla = features.construir_tabla_semanal(diario)
    dev = tabla[tabla["conjunto"] == "desarrollo"]
    y = dev["y"]

    fig = plt.figure(figsize=(ANCHO, 2.75))
    gs = fig.add_gridspec(1, 3, width_ratios=[0.85, 0.95, 1.6], wspace=0.5)

    ax = fig.add_subplot(gs[0])
    ax.hist(y.clip(upper=y.quantile(0.99)), bins=60, color=AZUL)
    ax.set_yscale("log")
    ax.axvline(y.median(), color=NARANJA, lw=1)
    ax.text(y.median() + 3, ax.get_ylim()[1] * 0.45, f"mediana {y.median():.0f}", color=NARANJA, fontsize=7)
    ax.set_xlabel(f"y (unidades/semana, recortado al p99 = {y.quantile(0.99):.0f})")
    ax.set_ylabel("filas (escala log)")
    ax.set_title(f"(a) asimetría {y.skew():.1f}".replace(".", ","))

    ax = fig.add_subplot(gs[1])
    orden = dev.groupby("dept_id")["y"].median().sort_values().index.tolist()
    datos_caja = [dev.loc[dev["dept_id"] == d, "y"].to_numpy() for d in orden]
    ax.boxplot(datos_caja, orientation="horizontal", tick_labels=orden, whis=1.5, flierprops=dict(marker=".", ms=1.2, mfc=GRIS, mec="none"),
               boxprops=dict(color=AZUL), medianprops=dict(color=NARANJA), whiskerprops=dict(color=AZUL), capprops=dict(color=AZUL))
    ax.set_xscale("symlog", linthresh=10)
    ax.set_xlabel("y (symlog)")
    q1, q3 = y.quantile([0.25, 0.75])
    marca = ((y < q1 - 1.5 * (q3 - q1)) | (y > q3 + 1.5 * (q3 - q1))).mean() * 100
    ax.set_title(f"(b) IQR global marca {marca:.1f} %".replace(".", ","))

    ax = fig.add_subplot(gs[2])
    cols = ["ventas_7d", "ventas_28d", "ventas_91d", "ventas_ly", "dias_cero_28d", "dias_desde_venta",
            "tendencia", "precio", "snap_foods", "n_dias_evento"]
    m = dev[["y"] + cols].corr(method="spearman")
    im = ax.imshow(m.to_numpy(), cmap="RdBu_r", vmin=-1, vmax=1)
    ax.set_xticks(range(len(m)), m.columns, rotation=60, ha="right")
    ax.set_yticks(range(len(m)), m.columns)
    for i in range(len(m)):
        for j in range(len(m)):
            v = m.iat[i, j]
            if abs(v) >= 0.3 and i != j:
                ax.text(j, i, f"{v:.1f}".replace(".", ","), ha="center", va="center", fontsize=5.5,
                        color="white" if abs(v) > 0.55 else "#333")
    ax.grid(False)
    ax.set_title("(c) Spearman, desarrollo")
    cb = fig.colorbar(im, ax=ax, fraction=0.045, pad=0.02)
    cb.ax.tick_params(labelsize=6)
    fig.savefig(IMG / "eda_panel.png", bbox_inches="tight")
    plt.close(fig)
    print("eda_panel: filas desarrollo", len(dev), "mediana", y.median(), "asimetría", round(y.skew(), 3),
          "IQR %", round(marca, 3), "rho(y, ventas_28d)", round(m.loc["y", "ventas_28d"], 3))


# ---------------------------------------------------------------------------------------------
# 2. Resultados: entrenamiento frente a validación por modelo (corridas.csv)
# ---------------------------------------------------------------------------------------------
def cargar_corridas():
    d = pd.read_csv(RAIZ / "docs" / "corridas.csv")
    return d, d[d["tags.mlflow.parentRunId"].isna()].set_index("tags.mlflow.runName")


def figura_resultados():
    _, nh = cargar_corridas()
    modelos = ["regla_28d_div4", "ridge", "random_forest", "lightgbm", "mlp", "fundacional_chronos-2"]
    rot = ["regla\n(28d÷4)", "Ridge", "Random\nForest", "LightGBM", "MLP", "Chronos-2"]
    tr = nh.loc[modelos, "metrics.train_wrmsse"].to_numpy()
    cv = nh.loc[modelos, "metrics.cv_wrmsse_media"].to_numpy()
    sd = nh.loc[modelos, "metrics.cv_wrmsse_std"].to_numpy()
    fig, ax = plt.subplots(figsize=(ANCHO * 0.62, 2.35))
    x = np.arange(len(modelos))
    ax.bar(x - 0.2, tr, 0.38, color=GRIS, label="entrenamiento")
    ax.bar(x + 0.2, cv, 0.38, yerr=sd, capsize=2, color=AZUL, label="validación cruzada (media ± desv.)")
    for xi, a, b, sd_i in zip(x, tr, cv, sd):
        ax.text(xi - 0.2, a + 0.012, f"{a:.3f}".replace(".", ","), ha="center", fontsize=5.6)
        ax.text(xi + 0.2, b + sd_i + 0.02, f"{b:.3f}".replace(".", ","), ha="center", fontsize=5.6)
    ax.axhline(cv[0], color=ROJO, ls="--", lw=0.9)
    ax.set_xticks(x, rot)
    ax.set_ylabel("wrmsse (menor es mejor)")
    ax.set_ylim(0, 1.3)
    ax.legend(loc="upper center", frameon=False, ncol=2)
    dm = nh.loc["dummy_media"]
    ax.set_title("(dummy, fuera de escala: "
                 f"{dm['metrics.train_wrmsse']:.3f} y {dm['metrics.cv_wrmsse_media']:.3f})".replace(".", ","))
    fig.savefig(IMG / "resultados_train_cv.png", bbox_inches="tight")
    plt.close(fig)


# ---------------------------------------------------------------------------------------------
# 3. Tuning: historia de la optimización (corridas hijas)
# ---------------------------------------------------------------------------------------------
def figura_tuning():
    d, nh = cargar_corridas()
    padres = {"boosting": "tuning_boosting", "bagging": "tuning_bagging", "lineal": "tuning_lineal"}
    nombres = {"boosting": "LightGBM", "bagging": "RandomForest", "lineal": "Ridge"}
    regla = nh.loc["regla_28d_div4", "metrics.cv_wrmsse_media"]
    fig, axs = plt.subplots(1, 3, figsize=(ANCHO, 2.05))
    for ax, (fam, nom) in zip(axs, padres.items()):
        pid = nh.loc[nom, "run_id"]
        h = d[d["tags.mlflow.parentRunId"] == pid].sort_values("start_time")
        v = h["metrics.cv_wrmsse_media"].to_numpy()
        defecto = nh.loc[nom, "metrics.cv_wrmsse_defecto"]
        ax.scatter(range(len(v)), v, s=9, color=AZUL, label="configuración")
        ax.step(range(len(v)), np.minimum.accumulate(v), where="post", color=NARANJA, lw=1.4, label="mejor acumulado")
        ax.axhline(defecto, color="black", ls="--", lw=0.8, label="por defecto")
        if fam == "lineal":
            ax.set_ylim(0.855, 0.866)
        else:
            ax.set_ylim(v.min() - 0.004, min(v.max(), defecto + 0.06) + 0.004)
            if regla < ax.get_ylim()[1]:
                ax.axhline(regla, color=GRIS, ls=":", lw=1, label="regla")
        ax.set_title(f"{nombres[fam]} ({len(v)} configuraciones)")
        ax.set_xlabel("configuración (orden de evaluación)")
        if fam == "boosting":
            ax.set_ylabel("cv_wrmsse (media de 5 cortes)")
            ax.legend(frameon=False, loc="upper right", fontsize=6.3)
    fig.tight_layout()
    fig.savefig(IMG / "tuning_historia.png", bbox_inches="tight")
    plt.close(fig)
    print("tuning: n hijas por padre", [int((d["tags.mlflow.parentRunId"] == nh.loc[n, "run_id"]).sum()) for n in padres.values()])


# ---------------------------------------------------------------------------------------------
# 4. Decisión: sesgo por grupo (regla frente a campeón) e importancia por bloque
# ---------------------------------------------------------------------------------------------
GRUPOS = ["Tendencia Q1 (en caída)", "Tendencia Q2", "Tendencia Q3 (central)", "Tendencia Q4", "Tendencia Q5 (en subida)",
          "Semana con Navidad", "FOODS con día SNAP", "Semana con evento", "Semana normal",
          "0 días sin venta (28 d)", "1–7 días sin venta", "8–14 días sin venta", "15–21 días sin venta", "22–28 días sin venta"]


def figura_decision():
    t = salidas("05_seleccion.ipynb", "mejora wape (%)")
    filas = []
    for linea in t.splitlines():
        nums = re.findall(r"-?\d+\.\d+", linea)
        if len(nums) == 6 and not linea.startswith("dimensión"):
            filas.append([float(n) for n in nums])
    assert len(filas) == 14, len(filas)
    sesgo_gan = np.array([f[3] for f in filas])
    sesgo_reg = np.array([f[4] for f in filas])
    t2 = salidas("05_seleccion.ipynb", "% del aumento entre bloques")
    bloques = {}
    for linea in t2.splitlines():
        p = linea.split()
        if p and p[0] in {"historia", "intermitencia", "calendario", "categórica", "precio", "tendencia"} and len(p) == 5:
            bloques[p[0]] = float(p[4])
    assert len(bloques) == 6

    fig, (a, b) = plt.subplots(1, 2, figsize=(ANCHO, 2.7), gridspec_kw={"width_ratios": [1.7, 1], "wspace": 0.75})
    y = np.arange(len(GRUPOS))[::-1]
    a.barh(y + 0.2, sesgo_reg, 0.38, color=GRIS, label="regla de negocio")
    a.barh(y - 0.2, sesgo_gan, 0.38, color=AZUL, label="campeón (LightGBM ajustado)")
    a.axvline(0, color="black", lw=0.6)
    a.axvspan(-5, 5, color="#f1f1f1", zorder=0)
    a.set_yticks(y, GRUPOS)
    a.set_xlabel("sesgo en validación fuera de muestra (%; + pronostica de más)")
    a.legend(frameon=False, loc="upper center", bbox_to_anchor=(0.45, -0.2), ncol=2, fontsize=6.5)
    a.set_title("(a) Sesgo por grupo (banda gris: ±5 %)")
    orden = sorted(bloques, key=bloques.get)
    b.barh(orden, [bloques[k] for k in orden], color=VERDE)
    for i, k in enumerate(orden):
        b.text(bloques[k] + 1, i, f"{bloques[k]:.1f}".replace(".", ",") + " %", va="center", fontsize=6.5)
    b.set_xlim(0, 112)
    b.set_xlabel("% del aumento del wrmsse al barajar el bloque")
    b.set_title("(b) Importancia por permutación")
    fig.savefig(IMG / "decision_sesgo_importancia.png", bbox_inches="tight")
    plt.close(fig)
    print("decision: sesgo regla Q1/Q5/Navidad", sesgo_reg[[0, 4, 5]], "campeón", sesgo_gan[[0, 4, 5]], bloques)


if __name__ == "__main__":
    figura_resultados()
    figura_tuning()
    figura_decision()
    figura_eda()
