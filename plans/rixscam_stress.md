# SIX RIXSCAM overnight hang test

Run from the acquisition **Linux** host using the locked SIX profile. No root, IOC restart, Windows script, or Windows installation is needed. The test correlates three independent local journals: the last operation Bluesky attempted, what the Windows IOC reported over Channel Access, and what a separate Linux client observed on the acquisition export. A hung `RE` is not the logger for the other two.

## Before taking data

1. Arrange an exclusive commissioning window, operator-approved detector duty cycle, safe beam/shutter state, active SIX test proposal, storage allowance and on-call contact. No other acquisition, cleaning, or plugin reconfiguration during the test. Use the normal SIX procedure to leave the camera idle (`Acquire_RBV=0`) and `HDF1:Capture_RBV=0`. The plan **refuses** to take over an active camera/writer. It does not set HV, cooling, timing-generator outputs, shutter positions, motors, exposure, trigger source, or NumImages. Normal detector triggering can still drive configured hardware outputs. Don't disable safety interlocks or the profile's suspenders to make the test run.
2. In the initialized SIX session, check `whichproposal()`, `RE.md['cycle']`, `rixscam.hdf5.write_path_template`, `rixscam.hdf5.read_path_template`, and `rixscam.hdf5.reg_root`. Use the supported `sync_experiment(...)` if the proposal needs changing. The writer uses `Z:\<cycle>\<data_session>\assets\rixscam\...`; the Linux reader uses `/nsls2/data/six/proposals/<cycle>/<data_session>/assets/rixscam/...`. Confirm that **this IOC account's** `Z:` and this Linux mount refer to the intended NetApp volume. A drive letter doesn't identify a transport: record whether the Windows mapping uses SMB or NFS. Don't redirect production resources to a Windows-only path.
3. Retain the historical workload where known: exposure, period, images per trigger, ROI/binning, image vs centroid, illumination, run length, and gaps. Record versions/configuration and the migration date. A dark test can exercise file traffic without reproducing an illuminated centroid workload. Record the Linux and Windows UTC clocks/offsets. All journals have a session label, observer UTC and monotonic time; CA value records also carry IOC source time. A stale source timestamp alone is not a hang.
4. Budget quota **before** choosing `max_frames`. Full-frame uint16 at 1648 × 1608 is 5,299,968 bytes/frame before HDF5 overhead, centroid documents, replicas, or backups. Use the actual pilot file size, include headroom, and check both proposal quota and local log space. `df`/`available_bytes` is not a quota check. `max_frames` caps frames across **both** arms; `points_per_run × NumImages` caps frames per HDF5 stream/file. The plan stops at the earlier of its frame budget and its time limit. Never rely on compression or on a timeout as a capacity limit.

### Shutdown: check admission before calling `RE(...)`

The default SIX profile installs **three** software beam-availability suspenders (`startup/98-suspenders.py`): `ring_suspender` trips below 450 mA (resume threshold 470 mA), `fe_shut_suspender` trips on a high `XF:02ID-PPS{Sh:FE}Pos-Sts`, and `shutterb_suspender` trips on a high `shutterb.status`. All three have a 600 s recovery delay. Inspect the **actual** session, including any additional installed suspenders, from the idle IPython prompt:

```python
for suspender in RE.suspenders:
    print('TRIPPED' if suspender.tripped else 'not tripped', repr(suspender))
```

A pre-tripped suspender can hold the RunEngine **before the plan opens its journal or starts its eight-hour clock**. Do not submit an overnight run and leave it waiting: it could start later, outside the commissioning window. For detector-only dark operation, have SIX operations select the approved shutdown configuration and confirm which beam-availability checks apply. Do not blanket-clear suspenders, open shutters, or change PPS/interlocks. If no approved configuration is available, run the independent observers and storage probe only; that tests the storage path, not detector reliability. Once admitted, complete the attended pilot before leaving the run unattended.
## Start both observers first

From the checkout root, in a persistent Linux shell (e.g. an approved tmux session), use the same label for all three logs. Use an existing **dedicated, writable scratch directory** on the same acquisition export, not the HDF5 data directory. Confirm the server/export with the beamline or storage team; don't infer it from the directory name.

```bash
umask 077
export SESSION="six-rixs-$(date -u +%Y%m%dT%H%M%SZ)"
export LOCAL=$(mktemp -d /var/tmp/rixscam.XXXXXXXX)
printf 'SESSION=%s  LOCAL=%s\n' "$SESSION" "$LOCAL"
# Set SCRATCH and NFS_SOURCE to the approved absolute directory and exact server:/export.
findmnt -T "$SCRATCH" -o TARGET,SOURCE,FSTYPE
findmnt -T "$LOCAL" -o TARGET,SOURCE,FSTYPE
pixi run --locked -e terminal python -m scripts.rixscam_watch \
  --session "$SESSION" --log "$LOCAL/ca.jsonl" --hours 9 &
CA_JOB=$!
pixi run --locked -e terminal python -m scripts.rixscam_storage probe \
  --session "$SESSION" --log "$LOCAL/storage.jsonl" --scratch-dir "$SCRATCH" \
  --expect-source "$NFS_SOURCE" --interval 60 --timeout 20 --duration 32400 &
STORAGE_JOB=$!
```

Choose a **local** log volume; home, the checkout and the Tiled backup directory may themselves be network mounts. `findmnt` (Linux util-linux) must be available. A RAM-backed `/var/tmp` will not survive a reboot: prefer a local persistent disk or copy logs off after recovery. Each invocation exclusively creates a new log. Keep the original UTC logs and the shell/RE console output. No `sudo`, remount, cache drop, or writes to existing science files.

Wait for `ca_probe` with `outcome:"reply"` and `storage_worker_exit` with `outcome:"ok"` (`tail -f "$LOCAL"/*.jsonl`, Ctrl-C only stops `tail`). Verify that camera Acquire/ArrayCounter, HDF1 NumCaptured/Capture/WriteStatus, and XIP/image2 counters where relevant are connected. Optional absent PVs appear in `disconnected`. The watcher never requests the Image2 payload. The storage probe creates one exclusive 4 KiB file, times write/fsync/readback/unlink, and reports mount identity and available mount-wide NFS RPC deltas. It deliberately refuses a non-NFS scratch mount. A login on a different client or a different volume is not an equivalent control.

## Pilot, then overnight

Import in the **already initialized** SIX IPython session with this checkout root on `sys.path` (e.g. `%cd /path/to/six-profile-collection`). Supply the values printed by the observer shell; don't start another RunEngine. Example for an attended two-point pilot with `NumImages=1`:

```python
from pathlib import Path
from plans.rixscam_stress import rixscam_stress

session = input('Observer SESSION: ').strip()
local = Path(input('Observer LOCAL: ').strip())
RE(rixscam_stress(rixscam, session=session, log=local/'pilot.jsonl',
                  modes=('camera', 'files'), points_per_run=1, max_frames=2,
                  hours=0.25, trigger_timeout=120, writer_timeout=30))
```

For multi-image triggers use a pilot `max_frames` of at least `2 × NumImages`. Set `trigger_timeout` above the **whole train**, trigger latency, worst expected exposure/readout and centroid delivery; 120 s is not appropriate for a 600 s exposure. Check both pilot runs, one closed readable HDF5 asset (verification below), counters, restored callbacks/image mode and idle capture. If a required PV, dataset layout or mapping doesn't match this IOC, stop and investigate rather than running blind. Never prime a plugin or change trigger mode automatically.

- **`files`** uses the real `rixscam.stage/trigger/read/unstage` and the normal asset documents, paths and subscribers. With `centroid_enable=True`, trigger success requires **both** the Acquire falling edge and the expected number of Image2 callbacks. `HDF1:` is the image stream; `HDF2:` is not used in this profile. The plan checks HDF1 captured-frame count, drop-count change and write status at block end, then checks capture/status after close. This avoids waiting for storage between every trigger and masking a backlog.
- **`camera`** uses the same `cam1:` multiple-image acquisition and Acquire falling edge, stages **no file plugins**, and temporarily sets `cam1:ArrayCallbacks=0`. It records camera counters, verifies `NumImagesCounter_RBV` and emits no image/datum. Unstage restores the original callbacks and image mode. This arm removes **all NDArray consumers**, not just NFS: a difference localizes a fault downstream but is not an NFS verdict. Use only with authorization to suppress callbacks for the whole camera.

For the overnight test, use repeated matched blocks; change the following cap and timings to the approved pilot values. Leave time after the plan for independent observers to record recovery:

```python
RE(rixscam_stress(rixscam, session=session, log=local/'overnight.jsonl',
                  modes=('files', 'camera'), hours=8, max_frames=2400,
                  points_per_run=20, trigger_timeout=120, writer_timeout=30, delay=0))
```

If the original failure required sustained uninterrupted writing, use `modes=('files',)` and the historical block length first; use matched camera blocks in a separate labeled run. `points_per_run=1` stresses open/close and stage/unstage instead. Changing block length, mode, cadence and storage all at once defeats comparison. For an attended follow-up, compare the profile's supported image vs centroid modes with otherwise matched exposures. Record the original mode and restore it with the normal SIX procedure. Verify **staged** callback enables in the CA log; ophyd plugin staging can enable plugins even if the Python centroid wait is disabled.

## Stop, preserve, verify

- At the first observed plan fault there is **no automatic retry, IOC reboot or resume**. A trigger wait timeout is not proof of a detector hang. The plan logs the phase before cleanup, requests `Acquire=0` for an interrupted trigger, and attempts normal unstage. Standard staging sets file name/number/path for the new asset; it does not promise to restore the previous filename. The time limit prevents *new* shots, not in-flight work. Old-style synchronous stage/unstage, CA calls, baseline reads, or document subscribers can still block the RE; `trigger_timeout` bounds the **status wait**, not those calls.
- For an attended stop use the normal Bluesky interruption procedure; if paused, `RE.abort()` rather than replaying a diagnostic exposure. Do not force-kill a writing IOC or clear suspenders. If synchronous cleanup cannot progress, leave observers running and escalate with the last UTC, UID, PV state and paths. Before returning control, verify Acquire and HDF1 Capture are idle, writer closed, callbacks, image mode, centroid mode and camera housekeeping/cleaning state are appropriate; use the approved SIX recovery procedure if not. Do not assume restoration across a dead IOC.
- Let both observers outlive the incident. Ctrl-C in their foreground sessions or send SIGTERM to the observer processes if stopping early; never signal the IOC. A storage timeout logs PID, exact target and last phase. The supervisor continues heartbeat and starts no replacement while that worker is stuck. If it remains in Linux D state, don't launch another probe. After recovery inspect only the exact logged `.rixscam-probe-…` file; never sweep production data.

Summarize the plan and print the UTC window around the first plan error or incomplete operation. `--window` is seconds on each side; widen it past `trigger_timeout` to see what preceded a timeout. Use `pilot.jsonl` for the pilot.

```bash
pixi run --locked -e terminal python -m scripts.rixscam_report \
  "$LOCAL/overnight.jsonl" "$LOCAL/ca.jsonl" "$LOCAL/storage.jsonl" --window 30
```

Compare successful count and p50/p95/max times **by mode and phase**. An unfinished `begin` matters even without a RunStop. A `run_start`/`block_start` without `stage` may instead be baseline/subscriber work. Check `observer_drops` (local recorder overflow, not IOC drops), heartbeat gaps and disconnected PVs before interpreting missing transitions. Independent logs share the session label; use separate labels for separate experiments.

After unstage, verify the Linux reader can open `/entry/data/data`, sees the expected leading frame count and can read the first and last scalar corners. This does not read every pixel or prove media durability. This loop checks only completed, successfully closed blocks, one at a time. It stops on the first error; do not retry a timed-out verifier while its worker remains stuck.

```bash
(
  set -e
  PLAN="$LOCAL/overnight.jsonl"    # or pilot.jsonl
  pixi run --locked -e terminal python -m scripts.rixscam_report --assets "$PLAN" > "$PLAN.assets.tsv"
  while IFS=$'\t' read -r block frames file; do
    pixi run --locked -e terminal python -m scripts.rixscam_storage verify \
      --session "$SESSION" --log "$PLAN.verify-$block.jsonl" \
      --file "$file" --expected-frames "$frames"
  done < "$PLAN.assets.tsv"
)
```

A `files` run that saved events should have a corresponding resource. An empty manifest is **not** a passed verification. For an incomplete run, preserve `FullFileName_RBV`, resource/UID if emitted, and the observed vs expected frames. Do not open a still-writing file. Confirm close with the operator before read-only inspection. Preserve records from the IOC console/Windows Event Viewer around the same UTC interval. If already available to the IOC user, Windows Performance Monitor's process working set/threads/CPU, network, and mapped-share counters are valuable additional evidence; record to local disk, not `Z:`. No script runs on the disconnected Windows machine.

## Interpreting an incident

| Observation at the same time | What it supports / next discriminator |
|---|---|
| `camera` also stalls; fresh CA gets reply; Acquire remains high, camera counters don't advance; storage probes OK | Upstream of the file plugins. Check external trigger delivery, exposure timing, camera/driver and IOC console. A responsive CA server is not proof the detector thread is alive. |
| Camera advances or finishes, HDF1 lags/errors, queue use/drops grow, and Linux fsync/metadata stalls or NFS RPC retransmissions/timeouts rise | Independent evidence for a shared storage/network-path fault. Give storage staff exact server/export, client, operation, filename, time and RPC deltas; request NetApp per-volume/client latency and network events. Counters are mount-wide, not charged to this detector. Blocking plugins can also stall the *camera* counter. |
| HDF1 alone lags/errors; Linux scratch probe is healthy | Inspect HDF1 `WriteMessage`, path-exists, disk quota, permissions, producer port, blocking mode and Windows `Z:` session/mapping. Linux cache/transport and a 4 KiB probe do not exonerate Windows I/O or sustained HDF5 load. A supervised comparison on a separately approved writer destination with valid reader mapping can distinguish plugin from destination. |
| Acquire falls, HDF1 reaches expected count, CA stays responsive, but `trigger_wait` times out in centroid mode | Investigate XIP/Image2 routing, dropped/overwritten monitor updates, CA payload limits and callback delivery to ophyd. Image2 counter increments are **not** proof that Python received every centroid array. Compare an attended image-mode run. |
| `trigger` itself raises a None/status error before `trigger_wait`, with a very fast Acquire falling edge | Preserve the traceback. The production mixin returns `self._status` after issuing Acquire and generating a datum; the falling-edge callback clears that field. This ordering is a candidate for a software race, not evidence of a storage timeout. |
| Independent CA fresh gets stop replying/disconnect across plugins while storage continues | IOC process/host, CA network or observer connection; not enough evidence to distinguish them. Check another read-only client and Windows process/event history. A heartbeat with no new `last_probe_receive_utc` can instead be a wedged observer worker. |
| Driver, writer, file verification and fresh gets look healthy; plan is in `read_save`, run open/close, or suspended | Investigate profile baseline, suspenders and console, centroid serialization, callbacks/catalog/backups and acquisition-host resources. A successful RunStop is not a verified file; a delayed catalog is not a failed acquisition. |
| Both arms and verified files are healthy all night | Report frames, elapsed exposure/load, block lengths, modes, latency distributions, storage identity and observation gaps. **Not reproduced on NetApp under these conditions** is the conclusion; it does not prove Lustre caused the old incident or that an intermittent fault is fixed. |
