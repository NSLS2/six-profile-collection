# Run the SIX RIXSCAM stress test

Run both terminals from this checkout on the acquisition Linux host. Use the commissioning proposal’s RIXSCAM detector data directory. The storage probe creates and removes its own temporary file alongside the detector files. Start with the camera/writer idle and enough space for the frame budget. Only steps 2 and 4 take exposures.

## 1. Shell: start the observers

```bash
read -r -p 'Commissioning detector data directory (absolute Linux path): ' DATA_DIR
pixi run --locked -e terminal bash scripts/rixscam-observe.sh "$DATA_DIR"
```

Leave this shell running. Paste the three Python lines it prints into your **already initialized SIX IPython**. They define `session` and `local`. All three journals go in `local`.

## 2. SIX IPython: run the attended pilot

This pilot takes one camera-only trigger (callbacks off, no file) and one normal file-writing trigger. Use it only if both modes are approved. Run this setup once:

```python
import json
import sys
from subprocess import run
from plans.rixscam_stress import rixscam_stress

whichproposal()
print(RE.md['cycle'], rixscam.hdf5.write_path_template, rixscam.hdf5.read_path_template)

def latest_probe(filename, event):
    path = local / filename
    if path.exists():
        with path.open() as stream:
            latest = None
            for line in stream:
                if line.endswith('\n'):
                    row = json.loads(line)
                    if row['event'] == event:
                        latest = row
            return latest or {}
    return {}

ca = latest_probe('ca.jsonl', 'ca_probe')
storage = latest_probe('storage.jsonl', 'storage_worker_exit')
print('CA:', ca.get('outcome'), 'Disconnected:', ca.get('disconnected'))
print('Storage:', storage.get('outcome'))
```

Proceed only with the intended proposal/paths, CA `reply`, required camera/writer PVs connected, and storage `ok`. If either result is `None`, rerun the last four lines after startup. Choose a trigger timeout longer than the **whole image train plus readout**.

```python
trigger_timeout = float(input('Trigger timeout in seconds (from your workload): '))

def acquire(name, **settings):
    tripped = [repr(s) for s in RE.suspenders if s.tripped]
    if tripped:
        raise RuntimeError(f'Not starting: tripped suspenders: {tripped}')
    RE(rixscam_stress(rixscam, session=session, log=local / f'{name}.jsonl',
                      trigger_timeout=trigger_timeout, **settings))

pilot_frames = 2 * int(rixscam.cam.num_images.get())
print('Pilot frame budget (both modes combined):', pilot_frames)
```

When that budget and the camera configuration are correct:

```python
acquire('pilot', modes=('camera', 'files'), points_per_run=1, max_frames=pilot_frames, hours=0.25)
```

## 3. SIX IPython: check the result

Define these helpers once. `report` reads local logs only. `verify` checks closed HDF5 files from successful blocks, one at a time; it stops on the first failure.

```python
def report(name):
    run([sys.executable, '-m', 'scripts.rixscam_report', local / f'{name}.jsonl',
         local / 'ca.jsonl', local / 'storage.jsonl', '--window', '30'], check=True)

def verify(name):
    plan = local / f'{name}.jsonl'
    assets = run([sys.executable, '-m', 'scripts.rixscam_report', '--assets', plan],
                 check=True, capture_output=True, text=True).stdout.splitlines()
    if not assets:
        raise RuntimeError('No successfully closed file blocks to verify')
    for asset in assets:
        block, frames, path = asset.split('\t', 2)
        run([sys.executable, '-m', 'scripts.rixscam_storage', 'verify', '--session', session,
             '--log', local / f'{name}.verify-{block}.jsonl', '--file', path,
             '--expected-frames', frames], check=True)

report('pilot')
verify('pilot')
```

Expect **two successful pilot runs**, `session_end` with `pilot_frames` frames, and a successful file check. Confirm callbacks/image mode restored and camera/writer idle before continuing. If the pilot failed, stop here; don't retry a stuck writer or verifier.

## 4. SIX IPython: run overnight, then check the files

Enter the total frame budget approved against proposal quota using the pilot file size. This alternates file-writing and camera-only blocks of up to 20 triggers each. The observers run for nine hours **from step 1**; leave enough observing time for the run and recovery.

```python
cap = int(input('Approved total frame cap: '))
acquire('overnight', modes=('files', 'camera'), points_per_run=20, hours=8, max_frames=cap)
```

After the run returns:

```python
report('overnight')
verify('overnight')
```

**If acquisition hangs:** leave the observers running. Use the normal SIX interruption procedure; if paused, use `RE.abort()` rather than replaying an exposure. If IPython is blocked, run the report from another checkout shell using the log directory printed in step 1:

```bash
read -r -p 'Local log directory: ' LOCAL
pixi run --locked -e terminal python -m scripts.rixscam_report \
  "$LOCAL/overnight.jsonl" "$LOCAL/ca.jsonl" "$LOCAL/storage.jsonl"
```

Use `pilot.jsonl` instead if the pilot hung. Preserve the logs and console output for SIX operations. When observation is finished, Ctrl-C in the **observer shell** stops both observers; it does not stop acquisition.
