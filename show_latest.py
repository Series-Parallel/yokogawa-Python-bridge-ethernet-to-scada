"""Print what SCADA would see, and draw a picture of it.

    python show_latest.py [wt500_sim.db]      -> console report + wt500_sim.png
"""
import sqlite3
import sys

db = sys.argv[1] if len(sys.argv) > 1 else "wt500_sim.db"
con = sqlite3.connect(db)
con.row_factory = sqlite3.Row

print("Row counts:")
for t in ("tblMachineRecords", "tblMachineOddHarmonics",
          "tblMachineEvenHarmonics", "tblMachineRecordsHistory"):
    try:
        print(f"  {t:28s} {con.execute(f'select count(*) from {t}').fetchone()[0]}")
    except sqlite3.OperationalError:
        print(f"  {t:28s} (not created)")

rec = con.execute("select * from tblMachineRecords").fetchone()
print(f"\nLatest record  @ {rec['Timestamp']}   HarmonicsGroupID={rec['HarmonicsGroupID']}")
groups = ["RMS-Voltage", "RMS-Current", "RMS-Frequency", "RMS-Power-Active",
          "RMS-Power-Reactive", "RMS-Power-Apparent", "Peak-Voltage",
          "Peak-Current", "Mean-Voltage", "Mean-Current", "Power-Factor",
          "Phase-Angle"]
print(f"  {'':22s}{'Element1':>11s}{'Element2':>11s}{'Element3':>11s}")
for g in groups:
    v = [rec[f"{g}-Element{e}"] for e in (1, 2, 3)]
    print(f"  {g:22s}{v[0]:11.3f}{v[1]:11.3f}{v[2]:11.3f}")
print(f"  {'Efficiency n1 / n2':22s}{rec['Efficiency-n1']:11.3f}{rec['Efficiency-n2']:11.3f}")

# --- consistency checks that must hold for physical data -----------------
import math
ok = True
for e in (1, 2, 3):
    p = rec[f"RMS-Power-Active-Element{e}"]
    q = rec[f"RMS-Power-Reactive-Element{e}"]
    s = rec[f"RMS-Power-Apparent-Element{e}"]
    pf = rec[f"Power-Factor-Element{e}"]
    c1 = abs(math.hypot(p, q) - s) / s < 1e-3
    c2 = abs(p / s - pf) < 5e-3
    ok &= c1 and c2
    print(f"  check element {e}: sqrt(P^2+Q^2)=S {'OK' if c1 else 'FAIL'}, "
          f"P/S=PF {'OK' if c2 else 'FAIL'}")
print("All consistency checks passed" if ok else "SOME CHECKS FAILED")

odd = con.execute("select * from tblMachineOddHarmonics order by [Order]").fetchall()
even = con.execute("select * from tblMachineEvenHarmonics order by [Order]").fetchall()
print(f"\nOdd orders : {[r['Order'] for r in odd][:6]} ... {odd[-1]['Order']}  ({len(odd)} rows)")
print(f"Even orders: {[r['Order'] for r in even][:6]} ... {even[-1]['Order']}  ({len(even)} rows)")
print(f"UTHD el1/2/3 = {odd[0]['UTHD-Element1']:.2f} / {odd[0]['UTHD-Element2']:.2f} / "
      f"{odd[0]['UTHD-Element3']:.2f} %    ITHD = {odd[0]['ITHD-Element1']:.2f} / "
      f"{odd[0]['ITHD-Element2']:.2f} / {odd[0]['ITHD-Element3']:.2f} %")

# --- picture --------------------------------------------------------------
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

orders = sorted(odd + even, key=lambda r: r["Order"])
x = [r["Order"] for r in orders]
fig, ax = plt.subplots(2, 2, figsize=(13, 8))
cols = ["#2a6fdb", "#e0602a", "#2a9d6f"]

for e, c in zip((1, 2, 3), cols):
    ax[0][0].bar([o + (e - 2) * 0.27 for o in x[1:]],
                 [r[f"Voltage-Element{e}"] for r in orders[1:]],
                 width=0.27, color=c, label=f"Element {e}")
    ax[0][1].bar([o + (e - 2) * 0.27 for o in x[1:]],
                 [r[f"Current-Element{e}"] for r in orders[1:]],
                 width=0.27, color=c, label=f"Element {e}")
ax[0][0].set(title="Voltage harmonics (orders 2-50)", xlabel="order", ylabel="V")
ax[0][1].set(title="Current harmonics, % of fundamental (orders 2-50)",
             xlabel="order", ylabel="%")
ax[0][0].legend(); ax[0][1].legend()

try:
    h = con.execute("select * from tblMachineRecordsHistory order by HistoryID").fetchall()
    t = list(range(len(h)))
    for e, c in zip((1, 2, 3), cols):
        ax[1][0].plot(t, [r[f"RMS-Voltage-Element{e}"] for r in h], color=c, label=f"U{e}")
        ax[1][1].plot(t, [r[f"RMS-Power-Active-Element{e}"] / 1000 for r in h],
                      color=c, label=f"P{e}")
    ax[1][0].set(title="RMS voltage per cycle (history table)", xlabel="cycle", ylabel="V")
    ax[1][1].set(title="Active power per cycle (history table)", xlabel="cycle", ylabel="kW")
    ax[1][0].legend(); ax[1][1].legend()
except sqlite3.OperationalError:
    pass
for a in ax.flat:
    a.grid(alpha=.25)
fig.suptitle(f"Simulated WT500 data as stored in SQL  ({rec['Timestamp']})")
fig.tight_layout()
fig.savefig("wt500_sim.png", dpi=110)
print("\nSaved wt500_sim.png")
