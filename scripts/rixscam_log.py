"""Local, line-buffered evidence independent of the proposal mount and catalog."""

import json
import os
import socket
import subprocess
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path


@contextmanager
def Journal(log, session):
    path = Path(log)
    if not path.is_absolute() or not session.strip():
        raise ValueError("Supply an absolute local log path and a nonempty session label")
    # Resolve the existing parent (including symlinks/bind mounts), not a new file.
    fs = subprocess.check_output(
        ["findmnt", "-n", "-o", "FSTYPE", "-T", path.parent], text=True, timeout=5
    ).strip()
    if fs not in {"ext2", "ext3", "ext4", "xfs", "btrfs", "zfs", "tmpfs", "overlay"}:
        raise ValueError(f"Choose a local log directory; {path.parent} has filesystem {fs!r}")
    with path.open("x", encoding="utf-8", buffering=1) as stream:
        def record(event, **fields):
            row = dict(utc=datetime.now(UTC).isoformat(), monotonic=time.monotonic(),
                       session=session, event=event, **fields)
            stream.write(json.dumps(row, allow_nan=False) + "\n")

        record("journal_open", hostname=socket.gethostname(), pid=os.getpid(), filesystem=fs)
        yield record
