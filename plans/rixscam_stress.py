"""Opt-in SIX commissioning plan. Import in an initialized SIX session; no startup side effects."""

from contextlib import contextmanager
from functools import partial
from itertools import cycle
from math import isfinite
from time import monotonic

import bluesky.plan_stubs as bps
import bluesky.preprocessors as bpp
from ophyd.areadetector import AreaDetector
from ophyd.areadetector.trigger_mixins import SingleTrigger
from ophyd.device import Staged
from ophyd.status import Status

from scripts.rixscam_log import Journal


class _CameraOnly(SingleTrigger, AreaDetector):
    """Same cam1 and Acquire falling-edge status, but no file/centroid plugins or datums."""

    def __init__(self, prefix, *, name):
        super().__init__(prefix, name=name, read_attrs=["cam.num_images_counter", "cam.array_counter"],
                         configuration_attrs=["cam.acquire_time", "cam.acquire_period", "cam.num_images",
                                              "cam.trigger_mode"])
        self.stage_sigs["cam.array_callbacks"] = 0

    def trigger(self):
        if self._staged != Staged.yes:
            raise RuntimeError("Camera-only acquisition requires staged callback suppression")
        # SingleTrigger's falling-edge callback clears self._status. A fast exposure
        # can complete before put returns; return the status for THIS exposure.
        status = self._status = Status(obj=self)
        self.cam.acquire.put(1, wait=False)
        return status


@contextmanager
def _phase(record, phase, **fields):
    # A start without an end/error localizes a synchronous call that never returned.
    record("begin", phase=phase, **fields)
    start = monotonic()
    try:
        yield
    except Exception as exc:
        record("error", phase=phase, error=repr(exc), elapsed_s=monotonic() - start, **fields)
        raise
    else:
        record("end", phase=phase, elapsed_s=monotonic() - start, **fields)


def _writer_complete(hdf, expected, initial_drops, timeout):
    """Observe the staged stream, not the filesystem. Allow a backlog until block end."""
    deadline = monotonic() + timeout
    while True:
        if (yield from bps.rd(hdf.write_status)) != 0:
            message = yield from bps.rd(hdf.write_message)
            raise OSError(f"HDF1 WriteStatus reports an error: {message}")
        drops = yield from bps.rd(hdf.dropped_arrays)
        if drops != initial_drops:
            raise RuntimeError(f"HDF1 DroppedArrays changed from {initial_drops} to {drops}")
        captured = yield from bps.rd(hdf.num_captured)
        if captured == expected:
            return
        if captured > expected:
            raise RuntimeError(f"HDF1 captured {captured} frames; expected {expected}")
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError(f"HDF1 NumCaptured={captured}; expected {expected} after {timeout} s")
        yield from bps.sleep(min(0.25, remaining))


def _acquire_block(det, target, mode, points, fpp, deadline, trigger_timeout, writer_timeout,
                   delay, record):
    hdf = det.hdf5
    acquired = 0

    def body():
        nonlocal acquired
        with _phase(record, "stage"):
            yield from bps.stage(target)
        if mode == "files":
            with _phase(record, "writer_armed"):
                if not (yield from bps.rd(hdf.capture)):
                    raise RuntimeError("HDF1 did not arm capture")
                initial_drops = yield from bps.rd(hdf.dropped_arrays)
        for point in range(1, points + 1):
            yield from bps.checkpoint()
            if monotonic() >= deadline:
                break
            # Never rewind and duplicate a physical exposure or a filestore datum.
            yield from bps.clear_checkpoint()
            try:
                group = "rixscam-stress-trigger"
                with _phase(record, "trigger", point=point):
                    yield from bps.trigger(target, group=group)
                with _phase(record, "trigger_wait", point=point):
                    yield from bps.wait(group, timeout=trigger_timeout)
            except Exception:
                # Preflight required idle Acquire. End only this test's exposure before
                # unstage restores camera callbacks/image mode or closes a stream.
                with _phase(record, "stop_acquire", point=point):
                    yield from bps.abs_set(target.cam.acquire, 0, wait=True, timeout=trigger_timeout)
                raise
            with _phase(record, "read_save", point=point):
                yield from bps.create(name="primary")
                try:
                    reading = yield from bps.read(target)
                    if mode == "camera":
                        actual = reading[target.cam.num_images_counter.name]["value"]
                        if actual != fpp:
                            raise RuntimeError(f"Camera reported {actual} images; expected {fpp}")
                except Exception:
                    yield from bps.drop()
                    raise
                yield from bps.save()
            acquired += 1
            if delay and point < points:
                yield from bps.sleep(min(delay, max(0, deadline - monotonic())))
        if acquired and mode == "files":
            with _phase(record, "writer_drain", expected_frames=acquired * fpp):
                yield from _writer_complete(hdf, acquired * fpp, initial_drops, writer_timeout)

    def cleanup():
        with _phase(record, "unstage"):
            yield from bps.unstage(target)

    yield from bpp.finalize_wrapper(body(), cleanup())
    if mode == "files":
        with _phase(record, "writer_close"):
            if (yield from bps.rd(hdf.capture)):
                raise RuntimeError("HDF1 Capture still active after unstage")
            if (yield from bps.rd(hdf.write_status)) != 0:
                message = yield from bps.rd(hdf.write_message)
                raise OSError(f"HDF1 write error after unstage: {message}")
    record("block_acquired", points=acquired, frames=acquired * fpp)
    return acquired


def rixscam_stress(det, *, session, log, max_frames, hours=8, modes=("files",),
                   points_per_run=20, trigger_timeout=120, writer_timeout=30, delay=0):
    """Cycle through modes, one staged Bluesky run per block, until the first limit or fault.

    Pass the initialized SIX ``rixscam``. ``files`` uses its current production trigger,
    readout and asset paths; ``camera`` suppresses NDArray callbacks (no image assets).
    Exposure, NumImages, trigger source and centroid selection are operator-owned.
    ``max_frames`` counts both arms. Hours limit admission, not cleanup/in-flight work.
    Seconds for timeouts and delay (between points in a block). Exclusive idle access
    and a fresh absolute local JSONL path required. See plans/rixscam_stress.md.
    """
    modes = tuple(modes)
    if not modes or any(m not in ("files", "camera") for m in modes):
        raise ValueError("modes must be a nonempty sequence of 'files' and/or 'camera'")
    if any(type(n) is not int or n < 1 for n in (max_frames, points_per_run)):
        raise ValueError("max_frames and points_per_run must be positive integers")
    if not all(isfinite(t) and t > 0 for t in (hours, trigger_timeout, writer_timeout)):
        raise ValueError("hours and timeouts must be finite and positive")
    if not isfinite(delay) or delay < 0:
        raise ValueError("delay must be finite and nonnegative")

    with Journal(log, session) as journal:
        journal("session_start", prefix=det.prefix, hours=hours, max_frames=max_frames,
                modes=list(modes), points_per_run=points_per_run, delay=delay,
                trigger_timeout=trigger_timeout, writer_timeout=writer_timeout)
        deadline = monotonic() + hours * 3600
        completed = 0
        control = None
        try:
            for block, mode in enumerate(cycle(modes), 1):
                if monotonic() >= deadline:
                    break
                record = partial(journal, block=block, mode=mode)
                with _phase(record, "preflight"):
                    if (yield from bps.rd(det.cam.acquire)) or (yield from bps.rd(det.hdf5.capture)):
                        raise RuntimeError("Camera or HDF1 busy: obtain exclusive idle access first")
                    fpp = int((yield from bps.rd(det.cam.num_images)))
                    if fpp <= 0 or (not completed and fpp > max_frames):
                        raise ValueError(f"Cannot admit NumImages={fpp} with max_frames={max_frames}")
                    points = min(points_per_run, (max_frames - completed) // fpp)
                    if points == 0:
                        break
                    exposure = float((yield from bps.rd(det.cam.acquire_time)))
                    period = float((yield from bps.rd(det.cam.acquire_period)))
                    centroid = bool((yield from bps.rd(det.centroid_enable)))
                    if exposure + (fpp - 1) * max(period, exposure) >= trigger_timeout:
                        raise ValueError("trigger_timeout must exceed the exposure train plus readout margin")
                    if mode == "camera" and control is None:
                        control = _CameraOnly(det.prefix, name=f"{det.name}_camera_only")
                md = dict(plan_name="rixscam_stress", stress_session=session, stress_block=block,
                          stress_mode=mode, frames_per_point=fpp, max_points_in_block=points,
                          exposure_s=exposure, period_s=period, profile_centroid_enabled=centroid)
                record("block_start", **md)

                def collect_doc(name, doc):
                    if name == "start":
                        record("run_start", uid=doc["uid"], scan_id=doc.get("scan_id"))
                    elif name == "resource":
                        record("resource", uid=doc["uid"], root=doc["root"], path=doc["resource_path"])
                    elif name == "stop":
                        record("run_stop", uid=doc["run_start"], status=doc["exit_status"],
                               reason=doc.get("reason", ""))

                target = det if mode == "files" else control

                def run_body():
                    nonlocal completed
                    n = yield from _acquire_block(det, target, mode, points, fpp, deadline,
                                                  trigger_timeout, writer_timeout, delay, record)
                    completed += n * fpp

                yield from bpp.subs_wrapper(bpp.run_wrapper(run_body(), md=md), collect_doc)
                if completed >= max_frames:
                    break
        except Exception as exc:
            journal("session_failed", error=repr(exc), completed_block_frames=completed)
            raise
        journal("session_end", frames=completed)
