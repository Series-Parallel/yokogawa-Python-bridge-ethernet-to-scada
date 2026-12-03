"""Meter back-ends: a real WT500 over Ethernet (VXI-11) and a simulator.

Both expose the same tiny interface, so the rest of the program never knows
which one it is talking to:

    meter.open()            connect
    meter.write(cmd)        send a command
    meter.query(cmd) -> str send a command, return the reply text
    meter.close()
"""
from __future__ import annotations

import math
import random
import re
import time

from items import ELEMENTS, ITEMS, MAX_ORDER, Item


class MeterError(Exception):
    pass


# --------------------------------------------------------------------------
# Real instrument
# --------------------------------------------------------------------------
class VisaMeter:
    """WT500 over Ethernet using pyvisa + pyvisa-py (pure Python VXI-11)."""

    def __init__(self, ip: str, timeout_ms: int = 5000):
        self.ip, self.timeout_ms = ip, timeout_ms
        self._rm = self._inst = None

    def open(self):
        try:
            import pyvisa
        except ImportError as exc:                      # pragma: no cover
            raise MeterError("pip install pyvisa pyvisa-py") from exc
        try:
            self._rm = pyvisa.ResourceManager("@py")    # pyvisa-py backend
            self._inst = self._rm.open_resource(f"TCPIP::{self.ip}::INSTR")
            self._inst.timeout = self.timeout_ms
            self._inst.read_termination = "\n"
            self._inst.write_termination = "\n"
        except Exception as exc:
            raise MeterError(f"cannot connect to {self.ip}: {exc}") from exc

    def write(self, cmd: str):
        try:
            self._inst.write(cmd)
        except Exception as exc:
            raise MeterError(f"write failed: {exc}") from exc

    def query(self, cmd: str) -> str:
        try:
            return self._inst.query(cmd)
        except Exception as exc:
            raise MeterError(f"no response to {cmd!r}: {exc}") from exc

    def close(self):
        for obj in (self._inst, self._rm):
            try:
                obj and obj.close()
            except Exception:
                pass
        self._inst = self._rm = None


# --------------------------------------------------------------------------
# Simulator
# --------------------------------------------------------------------------
_ITEM_RE = re.compile(r"ITEM(\d+)\s+([A-Z0-9]+),(\d*),?(\d*)")


class SimMeter:
    """Pretends to be a WT500 measuring a loaded three-phase transformer.

    It understands exactly the commands the bridge sends (FORMAT, NUMBER,
    ITEMn ..., VALUE?) and answers VALUE? with a comma separated ASCII list,
    in the order the ITEMs were configured - like the real instrument.

    fault_rate: probability per query that the "cable is pulled", to
                demonstrate the reconnect logic.
    """

    def __init__(self, fault_rate: float = 0.0, seed: int | None = None):
        self.fault_rate = fault_rate
        self.rng = random.Random(seed)
        self.connected = False
        self.items: dict[int, Item] = {}
        self.count = 0
        self.t0 = time.time()
        self.fail_next_open = False

    # -- connection -------------------------------------------------------
    def open(self):
        if self.fail_next_open:
            self.fail_next_open = False
            raise MeterError("simulated: connection refused")
        self.connected = True
        self.items.clear()

    def close(self):
        self.connected = False

    def _check(self):
        if not self.connected:
            raise MeterError("not connected")

    # -- SCPI-ish interface ----------------------------------------------
    def write(self, cmd: str):
        self._check()
        if cmd.startswith(":NUMERIC:NORMAL:NUMBER"):
            self.count = int(cmd.rstrip(";").split()[-1])
        elif cmd.startswith(":NUMERIC:NORMAL:ITEM"):
            for m in _ITEM_RE.finditer(cmd):
                n, func, el, order = m.groups()
                self.items[int(n)] = Item(int(n), func,
                                          int(el) if el else None,
                                          int(order) if order else None)

    def query(self, cmd: str) -> str:
        self._check()
        if self.rng.random() < self.fault_rate:
            self.connected = False
            raise MeterError("simulated: connection lost")
        if cmd.strip() != ":NUMERIC:NORMAL:VALUE?":
            return ""
        snap = self._snapshot()
        out = []
        for n in range(1, self.count + 1):
            it = self.items.get(n)
            v = snap(it) if it else float("nan")
            out.append("NAN" if math.isnan(v) else f"{v:.4E}")
        return ",".join(out)

    # -- physics ----------------------------------------------------------
    def _snapshot(self):
        """Build one consistent set of electrical quantities, return lookup."""
        r = self.rng
        t = time.time() - self.t0
        # Slow load swing 70-95 % of 60 A rating, plus small noise.
        load = 0.82 + 0.12 * math.sin(t / 7.0)
        per = {}
        for e in ELEMENTS:
            ph = (e - 1) * 0.004                      # slight phase imbalance
            u = 230.0 * (1 + 0.004 * math.sin(t / 5 + e)) + r.gauss(0, 0.15)
            i = 60.0 * (load - ph) + r.gauss(0, 0.08)
            lam = min(0.995, 0.88 + 0.03 * math.sin(t / 9 + e) + r.gauss(0, 0.001))
            phi = math.degrees(math.acos(lam))        # lagging load
            s, p = u * i, u * i * lam
            q = math.sqrt(max(s * s - p * p, 0.0))
            # Harmonics: odd orders dominate, voltage ~1/n^2, current ~1/n.
            uk, ik = {}, {}
            uk[1], ik[1] = u, 100.0                   # fundamental, %HDF = 100
            for n in range(2, MAX_ORDER + 1):
                odd = n % 2 == 1
                base_u = (2.0 if odd else 0.15) / n ** 1.4      # % of fundamental
                base_i = (8.0 if odd else 0.6) / n ** 1.1
                uk[n] = u * base_u / 100 * (1 + r.gauss(0, 0.03))
                ik[n] = base_i * (1 + r.gauss(0, 0.04))
            uthd = 100 * math.sqrt(sum(uk[n] ** 2 for n in range(2, MAX_ORDER + 1))) / u
            ithd = math.sqrt(sum(ik[n] ** 2 for n in range(2, MAX_ORDER + 1)))
            kv = math.sqrt(1 + (uthd / 100) ** 2)
            ki = math.sqrt(1 + (ithd / 100) ** 2)
            per[e] = dict(
                URMS=u, IRMS=i, FU=50.0 + r.gauss(0, 0.003),
                P=p, S=s, Q=q,
                UPP=u * math.sqrt(2) * (1 + 0.1 * uthd / 100),   # +peak
                IPP=i * math.sqrt(2) * (ki / 1.0) * 0.99,
                UMN=u * 0.9003, IMN=i * 0.9003,                  # rectified mean
                LAMB=lam, PHI=phi, UTHD=uthd, ITHD=ithd, uk=uk, ik=ik)
        eta1 = 98.4 + 0.3 * math.sin(t / 11) + r.gauss(0, 0.02)
        eta2 = 97.8 + 0.3 * math.sin(t / 13) + r.gauss(0, 0.02)

        def lookup(it: Item) -> float:
            f = it.func
            if f == "ETA1":
                return eta1
            if f == "ETA2":
                return eta2
            d = per[it.element]
            if f == "UK":
                return d["uk"][it.order]
            if f == "IHDFK":
                return d["ik"][it.order]
            if f in ("UTHD", "ITHD"):
                # exe sends UTHD,1,<k> for k=1..3: treat <k> as the element
                return per[it.order or it.element][f]
            return d[f]

        return lookup
