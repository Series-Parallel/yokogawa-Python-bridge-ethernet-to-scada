"""Item map: the 344 values read from the WT500 on every cycle.

Reverse-engineered from the strings inside PerfectSystemApp.exe, so the
numbering matches what the original app sends:

    ITEM1-3     URMS   elements 1..3        ITEM31-33   LAMB (power factor)
    ITEM4-6     IRMS                        ITEM34-36   PHI  (phase angle)
    ITEM7-9     FU     (frequency)          ITEM37-38   ETA1, ETA2
    ITEM10-12   P      (active power)       ITEM39-41   UTHD
    ITEM13-15   S      (apparent power)     ITEM42-191  UK    (V harmonics, 3 x 50)
    ITEM16-18   Q      (reactive power)     ITEM192-194 ITHD
    ITEM19-21   UPP    (+peak voltage)      ITEM195-344 IHDFK (I harmonics, 3 x 50)
    ITEM22-24   IPP    (+peak current)
    ITEM25-27   UMN    (mean voltage)
    ITEM28-30   IMN    (mean current)

NOTE on UTHD/ITHD: the original exe sends "UTHD,1,1 / UTHD,1,2 / UTHD,1,3"
(and the same for ITHD).  We mirror that literally; this code treats the three
values as THD of element 1, 2, 3.  Confirm on the real meter.
"""
from __future__ import annotations

from dataclasses import dataclass

ELEMENTS = (1, 2, 3)
MAX_ORDER = 50


@dataclass(frozen=True)
class Item:
    number: int      # ITEM<n>
    func: str        # URMS, IRMS, UK, ...
    element: int | None
    order: int | None

    @property
    def command(self) -> str:
        """The text the WT500 expects for this item, e.g. 'ITEM42 UK,1,1'."""
        e = "" if self.element is None else str(self.element)
        if self.element is None:                      # ETA1 / ETA2 take no args
            return f"ITEM{self.number} {self.func},"
        o = "" if self.order is None else str(self.order)
        return f"ITEM{self.number} {self.func},{e},{o}"


def build_items() -> list[Item]:
    items: list[Item] = []

    def add(func, element, order=None):
        items.append(Item(len(items) + 1, func, element, order))

    for func in ("URMS", "IRMS", "FU", "P", "S", "Q", "UPP", "IPP",
                 "UMN", "IMN", "LAMB", "PHI"):
        for e in ELEMENTS:
            add(func, e)
    add("ETA1", None)
    add("ETA2", None)
    for e in ELEMENTS:
        add("UTHD", 1, e)            # mirrors exe: UTHD,1,1 / 1,2 / 1,3 (see note)
    for e in ELEMENTS:
        for n in range(1, MAX_ORDER + 1):
            add("UK", e, n)
    for e in ELEMENTS:
        add("ITHD", 1, e)
    for e in ELEMENTS:
        for n in range(1, MAX_ORDER + 1):
            add("IHDFK", e, n)
    return items


ITEMS: list[Item] = build_items()
assert len(ITEMS) == 344, len(ITEMS)

# What the original exe writes to SQL when the meter returns nothing / NaN.
ERROR_VALUE = -999777.0


def setup_commands(chunk: int = 20) -> list[str]:
    """SCPI commands to configure the meter once after connecting."""
    cmds = [":NUMERIC:FORMAT ASCII;", f":NUMERIC:NORMAL:NUMBER {len(ITEMS)};"]
    for i in range(0, len(ITEMS), chunk):
        part = ITEMS[i:i + chunk]
        cmds.append(":NUMERIC:NORMAL:" + ";".join(it.command for it in part) + ";")
    return cmds


VALUE_QUERY = ":NUMERIC:NORMAL:VALUE?"
