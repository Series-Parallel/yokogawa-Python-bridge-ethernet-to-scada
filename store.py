"""Turns the 344 raw numbers into rows and writes them to SQL.

Table / column names are copied from the INSERT statements inside the
original exe, so SCADA can keep reading the same tables.

Behaviour copied from the exe ("latest snapshot" tables):
  tblMachineRecords        -> exactly 1 row, replaced every cycle
  tblMachineOddHarmonics   -> 25 rows (orders 1,3,...,49), replaced every cycle
  tblMachineEvenHarmonics  -> 25 rows (orders 2,4,...,50), replaced every cycle
The replace is done in ONE transaction, so SCADA never sees an empty table.

Extra (off by default): --history also appends every record to
tblMachineRecordsHistory, because the exe keeps no history.
"""
from __future__ import annotations

import math
import sqlite3
from datetime import datetime

from items import ELEMENTS, ERROR_VALUE, ITEMS, MAX_ORDER

# ---------------------------------------------------------------- columns --
_REC_GROUPS = [  # (column prefix, meter function)
    ("RMS-Voltage", "URMS"), ("RMS-Current", "IRMS"), ("RMS-Frequency", "FU"),
    ("RMS-Power-Active", "P"), ("RMS-Power-Reactive", "Q"),
    ("RMS-Power-Apparent", "S"),
    ("Peak-Voltage", "UPP"), ("Peak-Current", "IPP"),
    ("Mean-Voltage", "UMN"), ("Mean-Current", "IMN"),
    ("Power-Factor", "LAMB"), ("Phase-Angle", "PHI"),
]
RECORD_VALUE_COLS = [f"{p}-Element{e}" for p, _ in _REC_GROUPS for e in ELEMENTS]
RECORD_VALUE_COLS += ["Efficiency-n1", "Efficiency-n2"]
RECORD_COLS = ["ID"] + RECORD_VALUE_COLS + ["HarmonicsGroupID", "Timestamp"]

HARM_COLS = (["ID", "GroupID", "Order"]
             + [c for e in ELEMENTS for c in (f"UTHD-Element{e}", f"Voltage-Element{e}")]
             + ["Timestamp"]
             + [c for e in ELEMENTS for c in (f"ITHD-Element{e}", f"Current-Element{e}")])

REC_TABLE, ODD_TABLE, EVEN_TABLE = (
    "tblMachineRecords", "tblMachineOddHarmonics", "tblMachineEvenHarmonics")
HIST_TABLE = "tblMachineRecordsHistory"


# ----------------------------------------------------------------- decode --
def decode(values: list[float], legacy_sq_swap: bool = False) -> dict:
    """344 numbers -> {'record': {...}, 'harmonics': {order: {...}}}.

    legacy_sq_swap=True stores S in the 'Reactive' column and Q in 'Apparent'
    (what the brother's note literally says).  Default is the Yokogawa
    convention: S = apparent, Q = reactive.
    """
    if len(values) != len(ITEMS):
        raise ValueError(f"expected {len(ITEMS)} values, got {len(values)}")
    by_key = {}
    for it, v in zip(ITEMS, values):
        v = ERROR_VALUE if (v is None or math.isnan(v) or abs(v) > 9e36) else v
        by_key[(it.func, it.element, it.order)] = v

    rec = {}
    for prefix, func in _REC_GROUPS:
        src = func
        if legacy_sq_swap and func in ("Q", "S"):
            src = "S" if func == "Q" else "Q"
        for e in ELEMENTS:
            rec[f"{prefix}-Element{e}"] = by_key[(src, e, None)]
    rec["Efficiency-n1"] = by_key[("ETA1", None, None)]
    rec["Efficiency-n2"] = by_key[("ETA2", None, None)]

    harm = {}
    for n in range(1, MAX_ORDER + 1):
        row = {}
        for e in ELEMENTS:
            row[f"UTHD-Element{e}"] = by_key[("UTHD", 1, e)]
            row[f"Voltage-Element{e}"] = by_key[("UK", e, n)]
            row[f"ITHD-Element{e}"] = by_key[("ITHD", 1, e)]
            row[f"Current-Element{e}"] = by_key[("IHDFK", e, n)]
        harm[n] = row
    return {"record": rec, "harmonics": harm}


def parse_reply(text: str) -> list[float]:
    """'1.2E+02,NAN,...' -> [120.0, nan, ...]"""
    out = []
    for tok in text.strip().split(","):
        tok = tok.strip()
        try:
            out.append(float(tok))
        except ValueError:
            out.append(float("nan"))        # 'NAN', '---', empty ...
    return out


# ---------------------------------------------------------------- backends --
class Store:
    """Thin wrapper over sqlite3 or pyodbc (SQL Server)."""

    def __init__(self, conn, kind: str, history: bool = False):
        self.conn, self.kind, self.history = conn, kind, history
        self.ensure_schema()

    # -- constructors -----------------------------------------------------
    @classmethod
    def sqlite(cls, path: str, history: bool = False):
        return cls(sqlite3.connect(path, isolation_level=None), "sqlite", history)

    @classmethod
    def sqlserver(cls, conn_str: str, history: bool = False):
        import pyodbc                                   # pip install pyodbc
        return cls(pyodbc.connect(conn_str, autocommit=True), "mssql", history)

    # -- helpers ----------------------------------------------------------
    @staticmethod
    def _q(cols):
        return ",".join(f"[{c}]" for c in cols)

    def _type(self, col):
        if col in ("ID", "GroupID", "Order", "HarmonicsGroupID"):
            return "BIGINT" if col != "Order" else "INT"
        if col == "Timestamp":
            return "DATETIME2" if self.kind == "mssql" else "TEXT"
        return "FLOAT" if self.kind == "mssql" else "REAL"

    def _create(self, table, cols, extra=""):
        defs = ",".join(f"[{c}] {self._type(c)}" for c in cols) + extra
        if self.kind == "mssql":
            self.conn.execute(
                f"IF OBJECT_ID('{table}','U') IS NULL CREATE TABLE {table} ({defs})")
        else:
            self.conn.execute(f"CREATE TABLE IF NOT EXISTS {table} ({defs})")

    def ensure_schema(self):
        self._create(REC_TABLE, RECORD_COLS)
        self._create(ODD_TABLE, HARM_COLS)
        self._create(EVEN_TABLE, HARM_COLS)
        if self.history:
            cols = [c for c in RECORD_COLS if c != "ID"]
            ident = ("[HistoryID] INT IDENTITY(1,1) PRIMARY KEY,"
                     if self.kind == "mssql"
                     else "[HistoryID] INTEGER PRIMARY KEY AUTOINCREMENT,")
            defs = ident + ",".join(f"[{c}] {self._type(c)}" for c in cols)
            if self.kind == "mssql":
                self.conn.execute(f"IF OBJECT_ID('{HIST_TABLE}','U') IS NULL "
                                  f"CREATE TABLE {HIST_TABLE} ({defs})")
            else:
                self.conn.execute(f"CREATE TABLE IF NOT EXISTS {HIST_TABLE} ({defs})")

    # -- the one write per cycle -------------------------------------------
    def save(self, decoded: dict, when: datetime | None = None) -> int:
        when = when or datetime.now()
        ts = when.strftime("%Y-%m-%d %H:%M:%S.") + f"{when.microsecond // 1000:03d}"
        group_id = int(when.strftime("%y%m%d%H%M%S") + f"{when.microsecond // 1000:03d}")

        rec = decoded["record"]
        rec_row = [1] + [rec[c] for c in RECORD_VALUE_COLS] + [group_id, ts]
        ph = ",".join("?" * len(RECORD_COLS))

        c = self.conn
        c.execute("BEGIN TRANSACTION" if self.kind == "mssql" else "BEGIN")
        try:
            c.execute(f"DELETE FROM {REC_TABLE}")
            c.execute(f"INSERT INTO {REC_TABLE} ({self._q(RECORD_COLS)}) VALUES ({ph})",
                      rec_row)
            for table, parity in ((ODD_TABLE, 1), (EVEN_TABLE, 0)):
                c.execute(f"DELETE FROM {table}")
                rows = []
                for idx, n in enumerate(o for o in range(1, MAX_ORDER + 1)
                                        if o % 2 == parity):
                    h = decoded["harmonics"][n]
                    rows.append([idx + 1, group_id, n] + [
                        h[col] if col != "Timestamp" else ts
                        for col in HARM_COLS[3:]])
                c.executemany(
                    f"INSERT INTO {table} ({self._q(HARM_COLS)}) "
                    f"VALUES ({','.join('?' * len(HARM_COLS))})", rows)
            if self.history:
                hc = [col for col in RECORD_COLS if col != "ID"]
                c.execute(f"INSERT INTO {HIST_TABLE} ({self._q(hc)}) "
                          f"VALUES ({','.join('?' * len(hc))})", rec_row[1:])
            c.execute("COMMIT")
        except Exception:
            c.execute("ROLLBACK")
            raise
        return group_id

    def close(self):
        self.conn.close()
