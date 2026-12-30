import json

import pytest
from bluesky import RunEngine
from ophyd import Component as Cpt, Device, Signal
from ophyd.sim import make_fake_device
from ophyd.status import Status

from plans import rixscam_stress as stress
from scripts.rixscam_report import report, rows


class Cam(Device):
    acquire = Cpt(Signal, value=0)
    acquire_period = Cpt(Signal, value=0)
    acquire_time = Cpt(Signal, value=0)
    num_images = Cpt(Signal, value=2)


class Writer(Device):
    capture = Cpt(Signal, value=0)
    num_captured = Cpt(Signal, value=0)
    dropped_arrays = Cpt(Signal, value=0)
    write_status = Cpt(Signal, value=0)
    write_message = Cpt(Signal, value="volume full")


class Detector(Device):
    cam = Cpt(Cam, "cam1:")
    hdf5 = Cpt(Writer, "HDF1:")
    centroid_enable = Cpt(Signal, value=True)
    image = Cpt(Signal, value=0)

    def __init__(self, **kwargs):
        super().__init__("SIM:", read_attrs=["image"], **kwargs)
        self.stage_sigs.update({self.hdf5.capture: 1, self.hdf5.num_captured: 0})
        self.triggers = 0
        self.fault = None

    def trigger(self):
        self.triggers += 1
        self.cam.acquire.put(1)
        status = Status()
        if self.fault == "acquire":
            return status
        self.cam.acquire.put(0)
        if self.fault != "short":
            self.hdf5.num_captured.put(self.hdf5.num_captured.get() + self.cam.num_images.get())
        if self.fault == "centroid":
            return status  # Driver and writer finished, Image2 did not.
        if self.fault == "writer":
            self.hdf5.write_status.put(1)
        self.image.put(self.triggers)
        status.set_finished()
        return status


@pytest.fixture
def rig(tmp_path):
    det = Detector(name="rixscam")
    engine = RunEngine({})
    docs = []
    engine.subscribe(lambda name, doc: docs.append((name, doc)))
    log = tmp_path / "plan.jsonl"

    def run(**kw):
        opts = dict(log=log, session="test", max_frames=6, points_per_run=2,
                    trigger_timeout=1, writer_timeout=.01)
        return engine(stress.rixscam_stress(det, **(opts | kw)))

    return det, run, docs, log


def test_paired_acquisitions_and_frame_budget(rig, monkeypatch):
    det, run, docs, log = rig
    ctl = make_fake_device(stress._CameraOnly)(det.prefix, name="ctl")
    ctl.cam.array_callbacks.sim_put(1)
    ctl.cam.image_mode.sim_put(2)
    ctl.cam.num_images.sim_put(2)
    control_exposures = []

    def acquire(value, **kwargs):
        ctl.cam.acquire.sim_put(value)
        if value:
            control_exposures.append((ctl.cam.array_callbacks.get(), det.hdf5.capture.get()))
            ctl.cam.num_images_counter.sim_put(2)
            ctl.cam.array_counter.sim_put(ctl.cam.array_counter.get() + 2)
            ctl.cam.acquire.sim_put(0)

    ctl.cam.acquire.sim_set_putter(acquire)
    monkeypatch.setattr(stress, "_CameraOnly", lambda prefix, name: ctl)
    run(modes=("files", "camera"), max_frames=7)
    assert [doc["stress_mode"] for name, doc in docs if name == "start"] == ["files", "camera"]
    events = [doc["data"] for name, doc in docs if name == "event"]
    assert [data[det.image.name] for data in events[:2]] == [1, 2]
    assert events[2][ctl.cam.num_images_counter.name] == 2
    assert control_exposures == [(0, 0)]
    assert ctl.cam.array_callbacks.get() == 1 and ctl.cam.image_mode.get() == 2
    assert det.hdf5.capture.get() == 0 and list(rows(log))[-1]["frames"] == 6


@pytest.mark.parametrize(("fault", "error", "phase"), [
    ("acquire", TimeoutError, "trigger_wait"), ("centroid", TimeoutError, "trigger_wait"),
    ("short", TimeoutError, "writer_drain"), ("writer", OSError, "writer_drain"),
])
def test_first_fault_stops_run_and_releases_capture(rig, fault, error, phase):
    det, run, docs, log = rig
    det.fault = fault
    with pytest.raises(error):
        run(trigger_timeout=.01, points_per_run=1)
    assert det.triggers == 1
    assert det.cam.acquire.get() == det.hdf5.capture.get() == 0
    assert [doc["exit_status"] for name, doc in docs if name == "stop"] == ["fail"]
    records = list(rows(log))
    assert next(row for row in records if row["event"] == "error")["phase"] == phase
    assert records[-1]["event"] == "session_failed"


def test_writer_can_catch_up_after_the_last_exposure(rig, monkeypatch):
    det, run, docs, log = rig
    det.fault = "short"
    captured = det.hdf5.num_captured
    observed = []
    read = captured.read

    def lagging_capture():
        observed.append(det.triggers)
        if len(observed) == 2:
            captured.put(4)
        return read()

    monkeypatch.setattr(captured, "read", lagging_capture)
    run(max_frames=4)
    assert observed == [2, 2]
    assert [doc["exit_status"] for name, doc in docs if name == "stop"] == ["success"]
    assert list(rows(log))[-1]["frames"] == 4


def test_refuses_busy_writer_without_touching_it(rig):
    det, run, docs, log = rig
    det.hdf5.capture.put(1)
    with pytest.raises(RuntimeError, match="exclusive idle"):
        run()
    assert not docs and det.triggers == 0 and det.hdf5.capture.get() == 1
    with pytest.raises(FileExistsError):
        run()
    assert list(rows(log))[-1]["event"] == "session_failed"


def test_deadline_between_points(rig, monkeypatch):
    det, run, docs, log = rig
    monkeypatch.setattr(stress, "monotonic", lambda: 10 * det.triggers)
    run(hours=5 / 3600)
    assert det.triggers == 1
    assert [doc["exit_status"] for name, doc in docs if name == "stop"] == ["success"]
    assert list(rows(log))[-1]["frames"] == 2


def test_report_correlates_first_fault_not_cleanup(rig, tmp_path, capsys):
    det, run, _, log = rig
    det.fault = "writer"
    with pytest.raises(OSError):
        run()
    fault = next(row for row in rows(log) if row["event"] == "error")
    other = tmp_path / "storage.jsonl"
    other.write_text(json.dumps(dict(session="test", utc=fault["utc"], event="probe_delay")) + "\n")
    report(log, [other])
    text = capsys.readouterr().out
    assert "writer_drain" in text and "storage.jsonl\t" in text and "probe_delay" in text


def test_manifest_excludes_partial_assets(tmp_path, capsys):
    path = tmp_path / "log"
    records = [dict(event="resource", root="/assets", path=f"{b}.h5", block=b) for b in (1, 2)]
    records += [dict(event="block_acquired", frames=12, block=1, mode="files"),
                dict(event="run_stop", status="success", block=1)]
    path.write_text("".join(json.dumps(row) + "\n" for row in records))
    report(path, assets=True)
    assert capsys.readouterr().out == "1\t12\t/assets/1.h5\n"
    path.write_text("".join(json.dumps(row) + "\n" for row in records[1:]))
    with pytest.raises(ValueError, match="no resource: \\[1\\]"):
        report(path, assets=True)
