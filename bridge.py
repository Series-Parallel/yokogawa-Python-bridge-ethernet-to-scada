"""WT500 -> SQL bridge (Python replacement for PerfectSystemApp.exe).

Examples
--------
Simulation, no hardware, SQLite file:
    python bridge.py --sim --cycles 20 --interval 0.5

Real meter, SQL Server:
    python bridge.py --ip 192.168.1.49 ^
        --mssql "DRIVER={ODBC Driver 17 for SQL Server};SERVER=...;DATABASE=PerfectSystemDb;UID=...;PWD=..."
"""
from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import time

from items import VALUE_QUERY, setup_commands
from meters import MeterError, SimMeter, VisaMeter
from store import Store, decode, parse_reply

log = logging.getLogger("bridge")
_stop = False


def _on_signal(*_):
    global _stop
    _stop = True


def connect_and_configure(meter):
    meter.open()
    for cmd in setup_commands():
        meter.write(cmd)
    log.info("Machine connected successfully, %d items configured", 344)


def run(meter, store, interval, cycles, legacy_swap, retry_delay):
    done = 0
    connected = False
    while not _stop and (cycles is None or done < cycles):
        t0 = time.time()
        try:
            if not connected:
                connect_and_configure(meter)
                connected = True
            reply = meter.query(VALUE_QUERY)
            values = parse_reply(reply)
            gid = store.save(decode(values, legacy_swap))
            done += 1
            bad = sum(1 for v in values if v != v)
            log.info("cycle %d saved (group %s)%s", done, gid,
                     f", {bad} NaN values stored as -999777" if bad else "")
        except MeterError as exc:
            log.warning("Connection lost: %s - trying to reconnect in %.1fs",
                        exc, retry_delay)
            connected = False
            meter.close()
            time.sleep(retry_delay)
            continue
        except Exception:
            log.exception("Unhandled error in cycle")
            time.sleep(retry_delay)
            continue
        time.sleep(max(0.0, interval - (time.time() - t0)))
    meter.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--sim", action="store_true", help="use the simulated meter")
    ap.add_argument("--fault-rate", type=float, default=0.0,
                    help="simulator: chance per read of a dropped connection")
    ap.add_argument("--ip", default=os.getenv("WT500_IP", "192.168.1.49"))
    ap.add_argument("--mssql", default=os.getenv("WT500_MSSQL"),
                    help="ODBC connection string for SQL Server")
    ap.add_argument("--sqlite", default="wt500_sim.db",
                    help="SQLite file when --mssql is not given")
    ap.add_argument("--interval", type=float, default=1.0, help="seconds per cycle")
    ap.add_argument("--cycles", type=int, default=None, help="stop after N cycles")
    ap.add_argument("--retry-delay", type=float, default=2.0)
    ap.add_argument("--history", action="store_true",
                    help="also append every record to tblMachineRecordsHistory")
    ap.add_argument("--legacy-sq-swap", action="store_true",
                    help="store S as Reactive and Q as Apparent (brother's note)")
    ap.add_argument("--log-file", default=None)
    args = ap.parse_args(argv)

    handlers = [logging.StreamHandler(sys.stdout)]
    if args.log_file:
        handlers.append(logging.FileHandler(args.log_file))
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s.%(msecs)03d - %(message)s",
                        datefmt="%H:%M:%S")

    meter = SimMeter(args.fault_rate, seed=1) if args.sim else VisaMeter(args.ip)
    store = (Store.sqlserver(args.mssql, args.history) if args.mssql
             else Store.sqlite(args.sqlite, args.history))

    signal.signal(signal.SIGINT, _on_signal)
    log.info("Bridge start: meter=%s store=%s", "SIM" if args.sim else args.ip,
             "SQL Server" if args.mssql else args.sqlite)
    run(meter, store, args.interval, args.cycles, args.legacy_sq_swap,
        args.retry_delay)
    store.close()
    log.info("Bridge stopped")


if __name__ == "__main__":
    main()
