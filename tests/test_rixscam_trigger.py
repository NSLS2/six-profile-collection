import ast
from pathlib import Path
import time as ttime

import numpy as np
import pytest
from bluesky import RunEngine
from bluesky.plans import count
from bluesky.utils import FailedStatus
from ophyd import Component as Cpt, Device, Signal
from ophyd.areadetector.trigger_mixins import ADTriggerStatus, SingleTrigger
from ophyd.device import Staged
from ophyd.status import Status
from ophyd.utils import StatusTimeoutError


source_path = Path(__file__).parents[1] / "startup" / "22-rixscam.py"
with source_path.open() as source_file:
    source_tree = ast.parse(source_file.read())
trigger_classes = [node for node in source_tree.body
                   if isinstance(node, ast.ClassDef)
                   and node.name in {"RIXSCamTriggerStatus", "RIXSSingleTrigger"}]
namespace = dict(ADTriggerStatus=ADTriggerStatus, SingleTrigger=SingleTrigger,
                 Staged=Staged, Status=Status,
                 StatusTimeoutError=StatusTimeoutError, np=np, ttime=ttime)
exec(compile(ast.Module(body=trigger_classes, type_ignores=[]),
             str(source_path), "exec"), namespace)


class SimCamera(Device):
    acquire = Cpt(Signal, value=0)
    image_mode = Cpt(Signal, value=1)
    array_counter = Cpt(Signal, value=0)
    num_images_counter = Cpt(Signal, value=0)
    num_images = Cpt(Signal, value=1)
    acquire_time = Cpt(Signal, value=0)
    acquire_period = Cpt(Signal, value=0)


class SimImage(Device):
    array_data = Cpt(Signal, value=np.empty((7, 0)))


class SimStorage(Device):
    def generate_datum(self, *args):
        pass


class SimRIXSCam(namespace["RIXSSingleTrigger"], Device):
    cam = Cpt(SimCamera, "")
    image2 = Cpt(SimImage, "")
    hdf5 = Cpt(SimStorage, "")
    centroid_enable = Cpt(Signal, value=False)
    xip_centroid_columns = (
        "x", "y", "x_eta", "y_eta", "y_eta_iso", "sum_regions", "XIP_mode",
    )


@pytest.fixture
def camera():
    detector = SimRIXSCam(name="rixscam", read_attrs=[])
    yield detector
    detector.unstage()


@pytest.mark.parametrize("exposure, period, frames, expected", [
    (2, 3, 4, 42), (3, 2, 4, 42), (2, 3, 1, 33),
])
def test_trigger_statuses_use_expected_batch_timeout(
        camera, exposure, period, frames, expected):
    camera.cam.acquire_time.put(exposure)
    camera.cam.acquire_period.put(period)
    camera.cam.num_images.put(frames)
    camera.centroid_enable.put(True)
    camera.stage()

    status = camera.trigger()

    assert camera._status.timeout == pytest.approx(expected)
    assert camera._centroid_status.timeout == pytest.approx(expected)
    for _ in range(frames):
        camera.image2.array_data.put(np.ones((7, 2)))
    camera.cam.acquire.put(0)
    status.wait(timeout=2)
    assert status.success


def test_centroid_timeout_reports_observed_frames(camera, capsys):
    camera.centroid_enable.put(True)
    camera.cam.num_images.put(3)
    camera.acquisition_timeout_margin = 0.02
    camera.stage()

    camera.trigger()
    centroid_status = camera._centroid_status
    camera.image2.array_data.put(np.ones((7, 2)))

    with pytest.raises(StatusTimeoutError):
        centroid_status.wait(timeout=2)
    output = capsys.readouterr().out
    assert "observed 1 of 3 centroid frames" in output
    assert camera._centroid_status is None


def test_normal_completion_succeeds_before_timeout(camera):
    camera.centroid_enable.put(True)
    camera.stage()

    status = camera.trigger()
    camera.image2.array_data.put(np.ones((7, 2)))
    camera.cam.acquire.put(0)

    status.wait(timeout=2)
    assert status.success


def test_run_engine_aborts_and_unstages_on_timeout(camera):
    camera.acquisition_timeout_margin = 0.02
    engine = RunEngine({})

    with pytest.raises(FailedStatus):
        engine(count([camera]))

    assert camera._staged == Staged.no
    assert engine.state == "idle"