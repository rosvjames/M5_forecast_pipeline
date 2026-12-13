"""Figuras del documento técnico del PSet 4, a partir de la evidencia exportada en docs/*.csv.

    python docs/memo/figuras_pset4.py   (desde proyecto_final/)
"""
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

import sys
RAIZ0 = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ0))
from monitoreo.deriva import FEATURES_ALERTA  # noqa: E402

RAIZ = Path(__file__).resolve().parents[2]
DOCS = RAIZ / "docs"
SALIDA = DOCS / "memo" / "img"
SALIDA.mkdir(parents=True, exist_ok=True)

AZUL, VERDE, GRIS, ROJO, MORADO = "#1f6fb2", "#2e8b57", "#7b8794", "#c0392b", "#7d3c98"
plt.rcParams.update({"font.family": "Helvetica", "font.size": 9, "axes.spines.top": False,
                     "axes.spines.right": False, "axes.titlesize": 9.5, "axes.titleweight": "bold"})

des = pd.read_csv(DOCS / "desempeno.csv")
tot = des[des["segmento"] == "TOTAL"]
mod = tot[tot["predictor"] == "modelo"].set_index("lote").sort_index()
reg = tot[tot["predictor"] == "regla"].set_index("lote").sort_index()
lotes = mod.index

# Versión que predijo cada lote y lote en que entra cada versión aprobada.
version = mod["version_modelo"].astype(str)
entradas = [(int(k), v) for k, v in version.items() if k > lotes.min() and v != version[k - 1]]


def marcar(ax, texto_y):
    ax.axvspan(5.5, lotes.max() + 0.5, color="#fdf2e9", zorder=0)
    ax.text(5.6, texto_y, "deriva\nen FOODS", fontsize=7.5, color="#a04000", va="top")
    for k, v in entradas:
        ax.axvline(k - 0.5, color=MORADO, lw=1.1, ls="--")
        ax.text(k - 0.45, texto_y, f"entra\nv{v}", fontsize=7.5, color=MORADO, va="top")
    ax.set_xticks(list(lotes))
    ax.set_xlabel("lote (semana)")


# 1. Resultado de negocio lote por lote.
fig, ax = plt.subplots(1, 2, figsize=(10.5, 3.1))
ax[0].plot(lotes, mod["exceso_igual_servicio_usd"], "o-", color=AZUL, label="modelo (versión vigente)")
ax[0].plot(lotes, reg["exceso_igual_servicio_usd"], "s-", color=VERDE, label="regla ventas_28d / 4")
ax[0].set_ylabel("USD por serie y semana")
ax[0].set_title("(a) Exceso de inventario a igual servicio (95 %)")
marcar(ax[0], 74)
ax[0].set_ylim(40, 75)
ax[0].legend(loc="lower right", fontsize=7.5, frameon=False)
ax[1].plot(lotes, mod["servicio"], "o-", color=AZUL, label="modelo")
ax[1].plot(lotes, reg["servicio"], "s-", color=VERDE, label="regla")
ax[1].axhline(0.95, color=GRIS, lw=1, ls="--")
ax[1].axhline(0.90, color=ROJO, lw=0.8, ls=":")
ax[1].text(0.6, 0.962, "objetivo 0,95", fontsize=7.5, color=GRIS, va="bottom")
ax[1].text(0.6, 0.898, "alerta < 0,90", fontsize=7.5, color=ROJO, va="top")
ax[1].set_title("(b) Servicio logrado con el punto de reorden")
marcar(ax[1], 0.995)
ax[1].set_ylim(0.78, 1.0)
fig.tight_layout()
fig.savefig(SALIDA / "p4_negocio.png", dpi=220)
plt.close(fig)

# 2. Monitoreo: deriva conceptual (wrmsse) y deriva de datos (PSI máximo por categoría).
mon = pd.read_csv(DOCS / "monitoreo.csv")
psi = (mon[(mon["metrica"] == "psi") & (mon["segmento"] != "TOTAL") & mon["feature"].isin(FEATURES_ALERTA)]
       .groupby(["lote", "segmento"])["valor"].max().unstack())
fig, ax = plt.subplots(1, 2, figsize=(10.5, 3.1))
ax[0].plot(lotes, mod["wrmsse"], "o-", color=AZUL, label="modelo")
ax[0].plot(lotes, reg["wrmsse"], "s-", color=VERDE, label="regla")
ax[0].axhline(0.7857, color=ROJO, lw=1, ls="--")
ax[0].text(0.6, 0.795, "umbral 0,7857 (media + 2 desv. de la CV)", fontsize=7.5, color=ROJO, va="bottom")
ax[0].set_title("(a) WRMSSE por lote, cuando llega el target")
marcar(ax[0], 1.37)
ax[0].set_ylim(0.6, 1.38)
ax[0].legend(loc="center left", fontsize=7.5, frameon=False)
colores = {"FOODS": ROJO, "HOBBIES": "#d4a017", "HOUSEHOLD": AZUL}
for cat in psi.columns:
    ax[1].plot(psi.index, psi[cat], "o-", color=colores.get(cat, GRIS), label=cat, ms=4)
ax[1].axhline(0.25, color=ROJO, lw=1, ls="--")
ax[1].axhline(0.10, color=GRIS, lw=0.8, ls=":")
ax[1].text(0.6, 0.26, "alta > 0,25", fontsize=7.5, color=ROJO, va="bottom")
ax[1].text(0.6, 0.11, "baja 0,10–0,25", fontsize=7.5, color=GRIS, va="bottom")
ax[1].set_title("(b) PSI máximo entre las features con alerta, por categoría")
marcar(ax[1], 0.78)
ax[1].set_ylim(0, 0.8)
ax[1].legend(loc="center left", fontsize=7.5, frameon=False)
fig.tight_layout()
fig.savefig(SALIDA / "p4_monitoreo.png", dpi=220)
plt.close(fig)
print("figuras en", SALIDA)
