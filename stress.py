"""Run with %run stress.py from initialized SIX IPython; observers are externally owned."""

import json
import tempfile
import time
from pathlib import Path

from plans.rixscam_stress import rixscam_stress
from scripts.rixscam_report import report, rows


def _session(paths):
    labels = []
    for path in paths:
        with path.open() as stream:
            row = json.loads(stream.readline())
        if row['event'] != 'journal_open' or not row['session']:
            raise ValueError(f'Not an observer journal: {path}')
        labels.append(row['session'])
    if labels[0] != labels[1]:
        raise ValueError('CA and storage journals belong to different sessions')
    return labels[0]


def _guided(engine, det):
    directory = Path(input('Directory containing your running observers’ ca.jsonl and storage.jsonl: ').strip())
    observers = [directory / name for name in ('ca.jsonl', 'storage.jsonl')]
    session = _session(observers)
    print(f"Observer session: {session}. Proposal: {engine.md['data_session']}. Writer: {det.hdf5.write_path_template}")
    per_trigger = int(det.cam.num_images.get())
    if per_trigger < 1:
        raise ValueError('Camera NumImages must be positive')
    exposure = float(det.cam.acquire_time.get())
    period = float(det.cam.acquire_period.get())
    suggested = max(120, int(1.5 * (exposure + (per_trigger - 1) * max(period, exposure))) + 30)
    points = max(1, 512 // per_trigger)
    print(f'Camera unchanged: {per_trigger} frames/trigger, {exposure:g} s exposure, {period:g} s period.')
    timeout = float(input(f'Seconds to wait for one trigger (not exposure time). Enter for {suggested}: ') or suggested)
    if input(f'Observers healthy? Type y to take {per_trigger} camera-only frames then {per_trigger} file frames; Enter quits: ').strip().lower() != 'y':
        return
    local = Path(tempfile.mkdtemp(prefix='rixscam-plan.', dir='/var/tmp'))
    print(f'Operator plan logs: {local}', flush=True)

    def acquire(name, **settings):
        if any(s.tripped for s in engine.suspenders):
            raise RuntimeError('Not starting: a RunEngine suspender is tripped')
        path = local / f'{name}.jsonl'
        try:
            engine(rixscam_stress(det, session=session, log=path, trigger_timeout=timeout, **settings))
        finally:
            if path.exists():
                report(path, observers, window=30)
        print('Closed file blocks (block, expected frames, reader path):')
        report(path, assets=True)
        return path

    pilot = acquire('pilot', modes=('camera', 'files'), max_frames=2 * per_trigger, points_per_run=1, hours=.25)
    blocks = [(r['mode'], r['frames']) for r in rows(pilot) if r['event'] == 'block_acquired']
    if blocks != [('camera', per_trigger), ('files', per_trigger)]:
        raise RuntimeError(f'Incomplete pilot: {blocks}')
    print('Verify the listed pilot file from your storage account before continuing.')
    cap = input(f'Pilot file verified and camera idle? Enter additional frame cap to START overnight '
                f'(files only, {points} triggers/run, up to 8 hours); Enter alone finishes: ').strip()
    if cap:
        acquire('overnight', modes=('files',), max_frames=int(cap), points_per_run=points, hours=8, delay=0)


if __name__ == '__main__':
    from IPython import get_ipython
    shell = get_ipython()
    if shell is None or not {'RE', 'rixscam'} <= shell.user_ns.keys():
        raise SystemExit('Use %run stress.py in initialized SIX IPython, from the checkout root.')
    _guided(shell.user_ns['RE'], shell.user_ns['rixscam'])
