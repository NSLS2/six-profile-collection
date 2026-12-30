"""Run with %run stress.py from initialized SIX IPython; observers are externally owned."""

import json
import tempfile
import bluesky.plan_stubs as bps
import bluesky.preprocessors as bpp
from bluesky.plans import count
from scripts.rixscam_log import Journal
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


def _macro_test(engine, det, local, session, flush, catalog):
    """Match the detector portion of rixs_one_energy_1, without beamline moves."""
    if any(s.tripped for s in engine.suspenders) or det.cam.acquire.get() or det.hdf5.capture.get():
        raise RuntimeError('Not starting: check suspenders and obtain idle camera/writer')
    original = det.cam.acquire_time.get()
    completed = []
    with Journal(local / 'macro.jsonl', session) as record:
        def scans():
            yield from bps.mv(det.cam.acquire_time, 2)
            for cycle in range(1, 31):
                primary = set()
                events = 0
                frames = 60 * int((yield from bps.rd(det.cam.num_images)))

                def observe(name, doc):
                    nonlocal events
                    if name == 'start':
                        record('run_start', cycle=cycle, uid=doc['uid'], scan_id=doc['scan_id'], expected_frames=frames)
                    elif name == 'descriptor' and doc['name'] == 'primary':
                        primary.add(doc['uid'])
                    elif name in ('event', 'event_page') and doc['descriptor'] in primary:
                        events += 1 if name == 'event' else len(doc['seq_num'])
                    elif name == 'resource':
                        path = str(Path(doc['root']) / doc['resource_path'])
                        record('resource', cycle=cycle, path=path, expected_frames=frames)
                    elif name == 'stop':
                        record('run_stop', cycle=cycle, uid=doc['run_start'], status=doc['exit_status'],
                               reason=doc['reason'], primary_events=events)

                uid = yield from bpp.subs_wrapper(count([det], num=60, md={'stress_session': session,
                                                                          'stress_cycle': cycle}), observe)
                print(f'Cycle {cycle}/30: {uid}, {events}/60 primary events')
                if events != 60:
                    raise RuntimeError(f'{uid}: expected 60 primary events, emitted {events}')
                completed.append(uid)

        engine(bpp.finalize_wrapper(scans(), bps.mv(det.cam.acquire_time, original)))
        flush()
        for uid in completed:
            run = catalog[uid]
            primary = set()
            n = 0
            for name, doc in run.documents(fill=False):
                if name == 'descriptor' and doc['name'] == 'primary':
                    primary.add(doc['uid'])
                elif name in ('event', 'event_page') and doc['descriptor'] in primary:
                    n += 1 if name == 'event' else len(doc['seq_num'])
            record('catalog_check', uid=uid, primary_events=n)
            if n != 60:
                raise RuntimeError(f'{uid}: emitted 60 events, catalog shows {n}')


def _guided(engine, det, flush=None, catalog=None):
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
    while True:
        choice = input(f'After file verification: 1 = macro-style (START 30 scans × 60 triggers, 2 s exposure, '
                       f'{1800 * per_trigger} frames; restore exposure afterward); '
                       '2 = sustained overnight; Enter = finish: ').strip()
        if not choice:
            return
        if choice == '1':
            _macro_test(engine, det, local, session, flush, catalog)
            return
        if choice == '2':
            cap = input(f'Enter additional frame cap to START overnight ({points} triggers/run, up to 8 hours); '
                        'Enter cancels: ').strip()
            if cap:
                acquire('overnight', modes=('files',), max_frames=int(cap), points_per_run=points, hours=8, delay=0)
            return
        print('Choose 1, 2, or Enter.')


if __name__ == '__main__':
    from IPython import get_ipython
    shell = get_ipython()
    if shell is None or not {'RE', 'rixscam'} <= shell.user_ns.keys():
        raise SystemExit('Use %run stress.py in initialized SIX IPython, from the checkout root.')
    _guided(shell.user_ns['RE'], shell.user_ns['rixscam'], shell.user_ns['flush_tiled'], shell.user_ns['db'])
