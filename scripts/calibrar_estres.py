r"""Calibra los golpes de estres (peores caidas historicas) del factor IA, del resto del S&P 500 y de SPY.

Uso: ``.venv\Scripts\python.exe scripts/calibrar_estres.py`` (offline, desde ``cache/bars``). Canastas con igual ponderacion y rebalanceo
diario; universo = constituyentes actuales del S&P 500 (sesgo de supervivencia). Ver ``docs/CALIBRACION_ESTRES.md``.
"""

import glob
import os
from pathlib import Path

import pandas as pd
import yaml

ROOT = str(Path(__file__).resolve().parents[1]) + "/"
BARS = ROOT + "cache/bars/"
cfg = yaml.safe_load(open(ROOT + "config/factors.yaml", encoding="utf-8"))
factor = cfg["factors"]["ia_ampliada"]["tickers"]


def close(t):
    try:
        d = pd.read_csv(BARS + t + ".csv", parse_dates=["date"]).set_index("date")["close"]
        return d[~d.index.duplicated()]
    except Exception:
        return None


spy = close("SPY")
idx = spy.index
allc = {}
for p in glob.glob(BARS + "*.csv"):
    t = os.path.basename(p)[:-4]
    if t in {"SPY", "QQQ", "SOXX", "GLD", "IAU"} or t.startswith("^") or "=" in t:
        continue
    s = close(t)
    if s is not None and s.count() > 400:
        allc[t] = s.reindex(idx)
px = pd.DataFrame(allc)
ret = px.pct_change(fill_method=None)


def basket(names):
    names = [n for n in names if n in ret.columns]
    r = ret[names].mean(axis=1, skipna=True)  # igual ponderado, rebalanceo diario
    return r.fillna(0.0), names


def report(label, r):
    eq = (1 + r).cumprod()
    dd = eq / eq.cummax() - 1
    # peor retorno a 5, 20 y 60 ruedas y peor caida pico-fondo en 60/120 ruedas
    roll = {n: (eq / eq.shift(n) - 1).min() * 100 for n in (5, 20, 60)}
    dd60 = (eq / eq.rolling(60).max() - 1).min() * 100
    dd120 = (eq / eq.rolling(120).max() - 1).min() * 100
    y22 = eq["2022"]
    d22 = (y22 / y22.cummax() - 1).min() * 100
    print(
        f"{label:38s} maxDD {dd.min() * 100:6.1f}  60r(pico) {dd60:6.1f}  120r(pico) {dd120:6.1f}  "
        f"peor5r {roll[5]:6.1f}  peor20r {roll[20]:6.1f}  peor60r {roll[60]:6.1f}  2022 {d22:6.1f}"
    )


fr, fn = basket(factor)
print("factor IA miembros con datos:", len(fn), fn)
others = [t for t in px.columns if t not in factor]
orr, _ = basket(others)
spyr = spy.pct_change().fillna(0.0)
report("Factor IA (igual ponderado)", fr)
report("Resto S&P 500 (igual ponderado)", orr)
report("SPY", spyr)
# desde 2010 para evitar el hueco de 2008-2009 de pocos miembros
for lab, r in (("Factor IA", fr), ("Resto S&P 500", orr), ("SPY", spyr)):
    report(lab + " (2009+)", r["2009":])
mine = ["GROY", "MELI", "GOOGL", "MUX", "NU", "DXCM"]
mr, mn = basket(mine)
report("Tus otras (" + ",".join(mn) + ")", mr)
# episodio actual: desde el maximo del 6-oct-2026
for lab, r in (("Factor IA", fr), ("Resto S&P 500", orr), ("SPY", spyr)):
    e = (1 + r["2026-10-06":]).cumprod()
    print(f"  desde 2026-10-06 {lab}: {(e.iloc[-1] - 1) * 100:.1f} %  (minimo {(e.min() - 1) * 100:.1f} %)")
