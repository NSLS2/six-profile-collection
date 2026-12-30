"""Read-only SIX RIXSCAM CA monitor. Run with python -m scripts.rixscam_watch."""

import argparse
import errno
import json
import math
import multiprocessing
import select
import signal
import socket
import time
from datetime import UTC, datetime

from scripts.rixscam_log import Journal


PREFIX = "XF:02ID1-ES{RIXSCam}:"
PROBE_PV = PREFIX + "cam1:Acquire_RBV"
INTERVAL = 5.0
GET_TIMEOUT = 1.0
TEXT_LIMIT = 1024

# Allowlist record names: never subscribe to image2:ArrayData or an NDArray.
# AD paths/status messages can be strings or NUL-terminated CHAR records.
_PLUGIN = """EnableCallbacks_RBV BlockingCallbacks_RBV NDArrayPort_RBV ArrayCounter_RBV
             UniqueId_RBV QueueSize QueueUse QueueFree DroppedArrays_RBV"""
_RECORDS = {
    "cam1:": """Acquire Acquire_RBV AcquireBusy DetectorState_RBV StatusMessage_RBV
                ArrayCallbacks_RBV ArrayCounter_RBV NumImagesCounter_RBV TimeRemaining_RBV
                AcquireTime_RBV AcquirePeriod_RBV NumImages_RBV ImageMode_RBV TriggerMode_RBV
                TemperatureActual BinX_RBV BinY_RBV SizeX_RBV SizeY_RBV""",
    "HDF1:": _PLUGIN + """ Capture Capture_RBV NumCapture_RBV NumCaptured_RBV WriteFile_RBV
                          WriteStatus WriteMessage FileWriteMode_RBV FilePath_RBV
                          FilePathExists_RBV FileName_RBV FullFileName_RBV FileNumber_RBV""",
    "XIP1:": _PLUGIN + """ FRAMES_ACCUMULATED_RBV ALGORITHM OUTPUT_MODE COUNT_POSSIBLE_EVENT_RBV
                          COUNT_ACTUAL_2X2_RBV COUNT_ACTUAL_3X3_RBV SUM3X3_THRESHOLD_MINIMUM_RBV
                          SUM3X3_THRESHOLD_MAXIMUM_RBV""",
    "image2:": _PLUGIN + " ArraySize0_RBV ArraySize1_RBV",
}
PVS = tuple(PREFIX + group + record for group, names in _RECORDS.items() for record in names.split())
_TEXT = {"StatusMessage_RBV", "NDArrayPort_RBV", "WriteMessage", "FilePath_RBV", "FileName_RBV",
         "FullFileName_RBV"}


def _utc(epoch):
    return datetime.fromtimestamp(epoch, UTC).isoformat(timespec="microseconds")


def _reading(value, timestamp=None, status=None, severity=None, **unused):
    # Strict JSON even for an IOC reporting NaN or infinity. Leave enums numeric.
    if isinstance(value, float) and not math.isfinite(value):
        value = str(value)
    return dict(value=value, source_utc=_utc(timestamp) if timestamp is not None else None,
                alarm_status=status, alarm_severity=severity)


def _subscribe(ca, dbr, chid, pv, emit):
    native = ca.field_type(chid)
    count = ca.element_count(chid)
    if native < 0 or not count:  # disconnected during discovery; retry once connected
        return None
    text = native == dbr.CHAR and pv.rsplit(":", 1)[-1] in _TEXT
    if count > 1 and not text:
        raise ValueError(f"refusing non-text array of {count} elements")

    def changed(value, **metadata):
        fields = {}
        if text:
            raw = bytes((value,)) if isinstance(value, int) else bytes(value)
            content, nul, _ = raw.partition(b"\0")
            value = content.decode("utf-8", errors="replace")
            if not nul and count > TEXT_LIMIT:
                fields["text_truncated"] = True
        emit("ca_value", pv=pv, **_reading(value, **metadata), **fields)

    return ca.create_subscription(chid, use_time=True, ftype=native, count=min(count, TEXT_LIMIT),
                                  callback=changed)


def _probe(ca, dbr, chid, errors):
    """DBR_TIME get, never a monitor/cache lookup. A static record timestamp is OK."""
    if chid is None or not ca.isConnected(chid):
        return {"outcome": "disconnected"}
    try:
        data = ca.get_with_metadata(chid, ftype=dbr.TIME_LONG, count=1, timeout=GET_TIMEOUT)
    except errors as exc:
        return {"outcome": "error", "error": str(exc)}
    if data is None:
        return {"outcome": "no_reply"}
    return {"outcome": "reply", **_reading(**data)}


def _ca_worker(sock):
    # Only this child imports pyepics/opens channels. A stuck native call cannot
    # stall the journal/heartbeat or keep the operator's watcher alive past its limit.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    from epics import ca, dbr

    ca.PREEMPTIVE_CALLBACK = False  # dispatch callbacks on pend_event in this child
    errors = (ca.ChannelAccessException, ca.ChannelAccessGetFailure, ca.CASeverityException)
    ca.initialize_libca()
    dropped = 0

    def emit(event, **fields):
        nonlocal dropped
        packet = json.dumps(dict(event=event, receive_utc=_utc(time.time()),
                                 observer_drops=dropped, **fields), allow_nan=False).encode("utf-8")
        try:
            sock.send(packet, socket.MSG_DONTWAIT)
        except BlockingIOError:
            dropped += 1  # cumulative local event loss, distinct from IOC DroppedArrays_RBV

    def connection(pvname, conn, **unused):
        emit("ca_connection", pv=pvname, connected=conn)

    channels = {}
    subscriptions = {}  # retain ctypes callback references until ca_clear_subscription
    try:
        for pv in PVS:
            try:
                channels[pv] = ca.create_channel(pv, connect=False, callback=connection)
            except errors as exc:
                emit("ca_channel_error", pv=pv, error=str(exc))
        ca.flush_io()
        next_discovery = next_probe = 0
        while not select.select([sock], [], [], 0)[0]:  # parent stop request or EOF
            ca.pend_event(0.1)
            now = time.monotonic()
            if now >= next_discovery:
                for pv, chid in channels.items():
                    if pv in subscriptions or not ca.isConnected(chid):
                        continue  # missing optional records never wait on the core monitors
                    try:
                        ref = _subscribe(ca, dbr, chid, pv, emit)
                    except ValueError as exc:  # not scalar or bounded text; never request its value
                        emit("ca_channel_error", pv=pv, error=str(exc))
                        subscriptions[pv] = None
                    except errors as exc:
                        emit("ca_channel_error", pv=pv, error=str(exc))
                    else:
                        if ref is not None:
                            subscriptions[pv] = ref
                next_discovery = now + 1
            if now >= next_probe:
                start = time.monotonic()
                result = _probe(ca, dbr, channels.get(PROBE_PV), errors)
                emit("ca_probe", pv=PROBE_PV, elapsed_s=time.monotonic() - start,
                     disconnected=[p for p in PVS if p not in channels or not ca.isConnected(channels[p])],
                     **result)
                next_probe = time.monotonic() + INTERVAL
    finally:
        for ref in subscriptions.values():
            if ref is not None:
                ca.clear_subscription(ref[2])
        sock.close()


def _record(sock, journal, duration, clock=time.monotonic):
    """The recorder never calls CA and never waits for a value or probe to finish."""
    next_beat = clock()
    deadline = next_beat + duration
    last_probe = None
    while (now := clock()) < deadline:
        if now >= next_beat:
            journal("ca_heartbeat", last_probe_receive_utc=last_probe)
            next_beat = now + INTERVAL
        sock.settimeout(min(next_beat, deadline) - now)
        try:
            packet = sock.recv(65536)  # one complete bounded SOCK_SEQPACKET message
        except TimeoutError:
            continue
        if not packet:
            return "worker_exit"
        row = json.loads(packet)
        event = row.pop("event")
        if event == "ca_probe":
            last_probe = row["receive_utc"]
        journal(event, **row)
    return "duration"


def watch(log, session, seconds):
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("duration must be positive and finite")
    with Journal(log, session) as journal:
        journal("ca_start", pvs=PVS, probe_pv=PROBE_PV, interval_s=INTERVAL, duration_s=seconds)
        rx, tx = socket.socketpair(type=socket.SOCK_SEQPACKET)
        with rx, tx:
            child = multiprocessing.get_context("spawn").Process(target=_ca_worker, args=(tx,), daemon=True)
            child.start()
            tx.close()  # EOF on rx when the last worker descriptor closes
            reason = "interrupted"
            try:
                reason = _record(rx, journal, seconds)
            finally:
                # Wake a healthy worker, but don't wait on a wedged libca at exit.
                if reason != "worker_exit":
                    try:
                        rx.shutdown(socket.SHUT_WR)
                    except OSError as exc:
                        if exc.errno != errno.ENOTCONN:
                            raise
                child.join(timeout=1)
                if child.is_alive():
                    child.kill()
                    child.join(timeout=1)
                journal("ca_stop", reason=reason, worker_exitcode=child.exitcode)
    return int(reason == "worker_exit")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", required=True, help="new absolute JSONL file on a verified local disk")
    parser.add_argument("--session", required=True, help="shared diagnostic session label")
    parser.add_argument("--hours", type=float, required=True, help="positive finite recording duration")
    args = parser.parse_args(argv)
    def terminate(signum, frame):
        raise SystemExit(128 + signum)

    previous = signal.signal(signal.SIGTERM, terminate)
    try:
        return watch(args.log, args.session, args.hours * 3600)
    except ValueError as exc:
        parser.error(str(exc))
    except KeyboardInterrupt:
        return 130
    finally:
        signal.signal(signal.SIGTERM, previous)


if __name__ == "__main__":
    raise SystemExit(main())
