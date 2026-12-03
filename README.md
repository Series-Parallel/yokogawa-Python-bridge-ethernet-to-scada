# WT500 -> SQL bridge (Python)

Replaces `PerfectSystemApp.exe`: reads 344 values from a Yokogawa WT500 over
Ethernet and keeps the latest snapshot in SQL Server for SCADA.

| File | Role |
|---|---|
| `items.py`  | The 344-item map (reverse-engineered from the exe) + SCPI setup commands |
| `meters.py` | `VisaMeter` (real WT500, VXI-11) and `SimMeter` (simulator) |
| `store.py`  | Decode values, write `tblMachineRecords` / `Odd` / `Even` harmonics tables |
| `bridge.py` | Main loop with auto-reconnect and logging |
| `gui.py` | Live viewer window (tkinter): all values for 3 elements + harmonics chart |
| `show_latest.py` | Prints the DB contents, runs sanity checks, draws `wt500_sim.png` |

## Simulation (no hardware)
    python bridge.py --sim --cycles 40 --interval 0.25 --fault-rate 0.05 --history
    python show_latest.py

## Live GUI
    python gui.py --sim          # simulator
    python gui.py --ip 192.168.1.49   # then choose "Real meter" and press Start

![GUI](docs/gui.png)

## Real meter + SQL Server
    pip install -r requirements.txt
    python bridge.py --ip 192.168.1.49 --mssql "DRIVER={ODBC Driver 17 for SQL Server};SERVER=...;DATABASE=PerfectSystemDb;UID=...;PWD=..."

(or set `WT500_IP` / `WT500_MSSQL` environment variables so no password is on the command line)

## Still to verify on the real meter
1. SCPI syntax was taken from the exe, not checked against the WT500 manual.
2. `UTHD,1,1..3` / `ITHD,1,1..3` - the exe sends these literally; confirm what they return.
3. Power columns: default is S = Apparent, Q = Reactive (Yokogawa convention).
   `--legacy-sq-swap` reproduces the swapped naming from the original note.
4. Harmonics option on the meter must be installed/enabled.
5. Column types of the real SCADA tables (this code creates its own only if they don't exist).
