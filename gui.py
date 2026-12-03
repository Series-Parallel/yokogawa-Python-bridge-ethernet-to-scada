"""Simple live viewer for the WT500 bridge (tkinter, no extra packages).

    python gui.py              # opens the window
    python gui.py --sim        # pre-select the simulator and start at once

It runs the same read -> decode loop as bridge.py in a background thread and
shows the latest values for all 3 elements plus a harmonics bar chart.
Tick "Save to SQLite" to also write the snapshot tables like bridge.py does.
"""
from __future__ import annotations

import argparse
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk

from items import MAX_ORDER, VALUE_QUERY, setup_commands
from meters import MeterError, SimMeter, VisaMeter
from store import Store, decode, parse_reply

ROWS = [  # label, record column prefix, unit, decimals
    ("RMS Voltage", "RMS-Voltage", "V", 2),
    ("RMS Current", "RMS-Current", "A", 3),
    ("Frequency", "RMS-Frequency", "Hz", 3),
    ("Active power P", "RMS-Power-Active", "W", 1),
    ("Reactive power Q", "RMS-Power-Reactive", "var", 1),
    ("Apparent power S", "RMS-Power-Apparent", "VA", 1),
    ("Peak voltage (+)", "Peak-Voltage", "V", 2),
    ("Peak current (+)", "Peak-Current", "A", 3),
    ("Mean voltage", "Mean-Voltage", "V", 2),
    ("Mean current", "Mean-Current", "A", 3),
    ("Power factor", "Power-Factor", "", 4),
    ("Phase angle", "Phase-Angle", "deg", 2),
]
ERR = -999777.0
COLORS = {"Voltage": "#2a6fdb", "Current": "#e0602a"}


class Worker(threading.Thread):
    """Reads the meter forever and pushes decoded snapshots to a queue."""

    def __init__(self, meter, interval, save, out: queue.Queue):
        super().__init__(daemon=True)
        self.meter, self.interval, self.save, self.out = meter, interval, save, out
        self.stop_event = threading.Event()

    def run(self):
        store = Store.sqlite("wt500_sim.db") if self.save else None   # same thread
        connected = False
        while not self.stop_event.is_set():
            t0 = time.time()
            try:
                if not connected:
                    self.out.put(("status", "Connecting..."))
                    self.meter.open()
                    for cmd in setup_commands():
                        self.meter.write(cmd)
                    connected = True
                    self.out.put(("status", "Connected"))
                dec = decode(parse_reply(self.meter.query(VALUE_QUERY)))
                if store:
                    store.save(dec)
                self.out.put(("data", dec))
            except MeterError as exc:
                connected = False
                self.meter.close()
                self.out.put(("status", f"Connection lost - retrying ({exc})"))
                self.stop_event.wait(2.0)
                continue
            except Exception as exc:                                   # noqa: BLE001
                self.out.put(("status", f"Error: {exc}"))
                self.stop_event.wait(2.0)
                continue
            self.stop_event.wait(max(0.0, self.interval - (time.time() - t0)))
        self.meter.close()
        if store:
            store.close()
        self.out.put(("status", "Stopped"))


class App(tk.Tk):
    def __init__(self, args):
        super().__init__()
        self.title("WT500 live values")
        self.geometry("920x640")
        self.q: queue.Queue = queue.Queue()
        self.worker: Worker | None = None
        self.last = None
        self.count = 0

        # ---- control bar ----
        bar = ttk.Frame(self, padding=8)
        bar.pack(fill="x")
        ttk.Label(bar, text="Source").pack(side="left")
        self.source = tk.StringVar(value="Simulator" if args.sim else "Real meter")
        ttk.Combobox(bar, textvariable=self.source, width=11, state="readonly",
                     values=("Simulator", "Real meter")).pack(side="left", padx=4)
        ttk.Label(bar, text="IP").pack(side="left", padx=(8, 0))
        self.ip = tk.StringVar(value=args.ip)
        ttk.Entry(bar, textvariable=self.ip, width=15).pack(side="left", padx=4)
        ttk.Label(bar, text="Interval s").pack(side="left", padx=(8, 0))
        self.interval = tk.StringVar(value=str(args.interval))
        ttk.Entry(bar, textvariable=self.interval, width=5).pack(side="left", padx=4)
        self.save = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text="Save to SQLite", variable=self.save).pack(
            side="left", padx=8)
        self.btn = ttk.Button(bar, text="Start", command=self.toggle)
        self.btn.pack(side="left", padx=4)
        self.status = ttk.Label(bar, text="Idle", foreground="#555")
        self.status.pack(side="right")

        # ---- values table ----
        cols = ("quantity", "e1", "e2", "e3", "unit")
        self.tree = ttk.Treeview(self, columns=cols, show="headings", height=15)
        for c, t, w in zip(cols, ("Quantity", "Element 1", "Element 2",
                                  "Element 3", "Unit"), (190, 130, 130, 130, 60)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="w" if c == "quantity" else "e")
        self.tree.pack(fill="x", padx=8)
        for label, _, unit, _ in ROWS:
            self.tree.insert("", "end", iid=label, values=(label, "-", "-", "-", unit))
        self.tree.insert("", "end", iid="eff", values=("Efficiency n1 / n2", "-", "-", "", "%"))
        self.tree.insert("", "end", iid="thd_u", values=("Voltage THD", "-", "-", "-", "%"))
        self.tree.insert("", "end", iid="thd_i", values=("Current THD", "-", "-", "-", "%"))

        # ---- harmonics ----
        hb = ttk.Frame(self, padding=(8, 8, 8, 0))
        hb.pack(fill="x")
        ttk.Label(hb, text="Harmonics").pack(side="left")
        self.kind = tk.StringVar(value="Voltage")
        self.elem = tk.IntVar(value=1)
        for k in ("Voltage", "Current"):
            ttk.Radiobutton(hb, text=k, variable=self.kind, value=k,
                            command=self.draw_harmonics).pack(side="left", padx=6)
        for e in (1, 2, 3):
            ttk.Radiobutton(hb, text=f"Element {e}", variable=self.elem, value=e,
                            command=self.draw_harmonics).pack(side="left", padx=6)
        self.canvas = tk.Canvas(self, height=170, bg="white", highlightthickness=1,
                                highlightbackground="#ccc")
        self.canvas.pack(fill="both", expand=True, padx=8, pady=8)
        self.canvas.bind("<Configure>", lambda _e: self.draw_harmonics())
        self.after(100, self.poll)

        if args.sim:
            self.after(200, self.toggle)

    # ---- start / stop ----
    def toggle(self):
        if self.worker and self.worker.is_alive():
            self.worker.stop_event.set()
            self.btn.config(text="Start")
            return
        try:
            interval = max(0.1, float(self.interval.get()))
        except ValueError:
            interval = 1.0
        meter = (SimMeter(0.0, seed=None) if self.source.get() == "Simulator"
                 else VisaMeter(self.ip.get().strip()))
        self.worker = Worker(meter, interval, self.save.get(), self.q)
        self.worker.start()
        self.btn.config(text="Stop")

    # ---- UI updates ----
    def poll(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "status":
                    self.status.config(text=payload)
                else:
                    self.count += 1
                    self.last = payload
                    self.status.config(text=f"Live - update #{self.count}  "
                                            f"{time.strftime('%H:%M:%S')}")
                    self.show(payload)
        except queue.Empty:
            pass
        self.after(100, self.poll)

    @staticmethod
    def fmt(v, d):
        return "n/a" if v == ERR else f"{v:.{d}f}"

    def show(self, dec):
        rec = dec["record"]
        for label, prefix, unit, d in ROWS:
            vals = [self.fmt(rec[f"{prefix}-Element{e}"], d) for e in (1, 2, 3)]
            self.tree.item(label, values=(label, *vals, unit))
        self.tree.item("eff", values=("Efficiency n1 / n2",
                                      self.fmt(rec["Efficiency-n1"], 3),
                                      self.fmt(rec["Efficiency-n2"], 3), "", "%"))
        h1 = dec["harmonics"][1]
        self.tree.item("thd_u", values=("Voltage THD", *[
            self.fmt(h1[f"UTHD-Element{e}"], 2) for e in (1, 2, 3)], "%"))
        self.tree.item("thd_i", values=("Current THD", *[
            self.fmt(h1[f"ITHD-Element{e}"], 2) for e in (1, 2, 3)], "%"))
        self.draw_harmonics()

    def draw_harmonics(self):
        c = self.canvas
        c.delete("all")
        if not self.last:
            c.create_text(20, 20, anchor="nw", text="Press Start to see harmonics",
                          fill="#888")
            return
        kind, e = self.kind.get(), self.elem.get()
        key = f"{kind}-Element{e}"
        vals = [self.last["harmonics"][n][key] for n in range(2, MAX_ORDER + 1)]
        vals = [0.0 if v == ERR else v for v in vals]
        unit = "V" if kind == "Voltage" else "% of fundamental"
        w, h = c.winfo_width(), c.winfo_height()
        left, right, top, bottom = 60, 10, 24, 28
        top_v = max(max(vals), 1e-9) * 1.1
        c.create_text(left, 4, anchor="nw", fill="#333",
                      text=f"{kind} harmonics, element {e}, orders 2-{MAX_ORDER} ({unit})")
        c.create_line(left, top, left, h - bottom, fill="#999")
        c.create_line(left, h - bottom, w - right, h - bottom, fill="#999")
        for i in range(5):
            y = h - bottom - (h - bottom - top) * i / 4
            c.create_line(left - 3, y, left, y, fill="#999")
            c.create_text(left - 6, y, anchor="e", fill="#555",
                          text=f"{top_v * i / 4:.3g}")
        slot = (w - left - right) / len(vals)
        for i, v in enumerate(vals):
            x0 = left + i * slot + 1
            y = h - bottom - (h - bottom - top) * v / top_v
            c.create_rectangle(x0, y, x0 + slot - 2, h - bottom,
                               fill=COLORS[kind], outline="")
            n = i + 2
            if n % 5 == 0 or n == 2:
                c.create_text(x0 + slot / 2, h - bottom + 4, anchor="n",
                              fill="#555", text=str(n))


def main():
    try:                                     # crisp text + correct size on Windows
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--sim", action="store_true")
    ap.add_argument("--ip", default="192.168.1.49")
    ap.add_argument("--interval", type=float, default=1.0)
    ap.add_argument("--shot", help="(testing) save a screenshot to this file and exit")
    args = ap.parse_args()
    app = App(args)
    if args.shot:
        def snap():
            from PIL import ImageGrab
            app.attributes("-topmost", True)      # make sure nothing covers us
            app.lift()
            app.update()
            time.sleep(0.5)
            app.update_idletasks()
            x, y = app.winfo_rootx(), app.winfo_rooty()
            ImageGrab.grab((x, y, x + app.winfo_width(), y + app.winfo_height())).save(args.shot)
            app.destroy()
        app.after(3500, snap)
    app.mainloop()


if __name__ == "__main__":
    main()
