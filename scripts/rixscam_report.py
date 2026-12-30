"""Summarize a local plan journal and correlate a fault window without touching the export."""

import argparse
import json
import math
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path


def rows(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            # A process can die during its final write. Do not hide interior corruption.
            if not line.endswith("\n"):
                print(f"Ignoring incomplete last record in {path}", file=sys.stderr)
                return
            yield json.loads(line)


def report(plan, observers=(), *, window=15, assets=False):
    durations = defaultdict(list)
    resources = {}
    acquired = {}
    closed = set()
    last = first_error = pending = None
    for row in rows(plan):
        last = row
        kind, block = row["event"], row.get("block")
        if kind == "begin":
            pending = row
        elif kind == "end":
            durations[row["mode"], row["phase"]].append(row["elapsed_s"])
            pending = None
        elif kind in ("error", "session_failed") and first_error is None:
            first_error = row
        elif kind == "resource":
            resources[block] = Path(row["root"]) / row["path"]
        elif kind == "block_acquired" and row["mode"] == "files" and row["frames"]:
            acquired[block] = row["frames"]
        elif kind == "run_stop" and row["status"] == "success":
            closed.add(block)
    if last is None:
        raise ValueError(f"Empty plan journal: {plan}")
    if assets:
        # A failed/partial block needs manual inspection, not an invented expected count.
        missing = (acquired.keys() & closed) - resources.keys()
        if missing:
            raise ValueError(f"Successful file blocks with frames but no resource: {sorted(missing)}")
        for block, frames in acquired.items():
            if block in closed:
                print(f"{block}\t{frames}\t{resources[block]}")
        return

    print(f"Session {last['session']}: {len(closed)} successful runs; last record: {json.dumps(last)}")
    print("mode\tphase\tn\tp50_s\tp95_s\tmax_s")
    for (mode, phase), values in sorted(durations.items()):
        values.sort()
        n = len(values)
        print(f"{mode}\t{phase}\t{n}\t{values[(n-1)//2]:.3f}\t{values[math.ceil(.95*n)-1]:.3f}\t{values[-1]:.3f}")
    observer_fault = None
    for path in observers:
        counts = Counter()
        drops = 0
        for row in rows(path):
            if row["session"] != last["session"]:
                continue
            kind = row["event"]
            if kind in ("ca_probe", "storage_worker_exit"):
                counts[row["outcome"]] += 1
            drops = max(drops, row.get("observer_drops", 0))
            if kind in ("storage_error", "storage_timeout") and observer_fault is None:
                observer_fault = row
        print(f"{path.name}: probe/worker outcomes={dict(counts)}; local dropped observations={drops}")
    if last["event"] == "session_end" and not first_error and not observer_fault:
        return
    incident = first_error or pending or observer_fault or last
    print("Fault or last incomplete operation:", json.dumps(incident))
    if not observers:
        return
    center = datetime.fromisoformat(incident["utc"]).timestamp()
    matches = []
    for path in (plan, *observers):
        for row in rows(path):
            if row["session"] == last["session"]:
                ts = datetime.fromisoformat(row["utc"]).timestamp()
                if abs(ts - center) <= window:
                    matches.append((ts, path, row))
    for _, path, row in sorted(matches, key=lambda match: match[0]):
        print(f"{path.name}\t{json.dumps(row)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("observers", nargs="*", type=Path)
    parser.add_argument("--window", type=float, default=15, help="seconds either side of the fault")
    parser.add_argument("--assets", action="store_true", help="TSV: successful block, expected frames, Linux file")
    args = parser.parse_args()
    report(args.plan, args.observers, window=args.window, assets=args.assets)
