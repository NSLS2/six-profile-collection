"""Independent Linux-side RIXSCAM storage diagnostics (no IOC or RunEngine access).

Run ``python -m scripts.rixscam_storage probe --help`` or use ``verify --help``
in the locked profile. Use a NEW local log for each invocation. Probe only in a dedicated,
operator-controlled scratch directory on the acquisition export. A killed or
uninterruptible worker may leave its *logged* unique pathname behind. Inspect
it after recovery; this tool never scans or sweeps the directory. Do not launch
another observer while an old worker is stuck. Linux readback may be cached;
this tests this client's path, not the Windows IOC's path or media durability.
"""

import argparse
from contextlib import contextmanager
import json
import math
import os
import re
import select
import signal
import socket
import stat
import sys
import time
import uuid


PROBE_BYTES = 4096
DATASET = '/entry/data/data'


@contextmanager
def _phase(emit, name):
    start = time.monotonic()
    emit('phase_start', phase=name)
    try:
        yield
    except Exception as exc:
        emit('phase_end', phase=name, elapsed_s=time.monotonic() - start,
             ok=False, error=str(exc), error_type=type(exc).__name__)
        raise
    else:
        emit('phase_end', phase=name, elapsed_s=time.monotonic() - start, ok=True)


def _unescape(path):
    return re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), path)


def _mount_info(fd):
    # Identify the actual opened object, even for nested/bind mounts, symlinks in
    # a parent component, or a recently replaced mount. No path prefix matching.
    with open(f'/proc/self/fdinfo/{fd}') as info:
        mount_id = next((line.split()[1] for line in info if line.startswith('mnt_id:')), None)
    with open('/proc/self/mountinfo', errors='surrogateescape') as mounts:
        for line in mounts:
            if line.partition(' ')[0] != mount_id:
                continue
            mount, fs = line.rstrip('\n').split(' - ', 1)
            fields = mount.split()
            fstype, source, options = fs.split(maxsplit=2)
            return dict(mount_id=mount_id, mountpoint=_unescape(fields[4]), root=_unescape(fields[3]),
                        fstype=fstype, source=_unescape(source),
                        options=options.split(',') if fstype in ('nfs', 'nfs4') else [])
    raise RuntimeError('cannot identify open file descriptor in /proc/self/mountinfo')


_RPC_FIELDS = ('ops', 'transmissions', 'major_timeouts', 'bytes_sent', 'bytes_received',
               'queue_ms', 'rtt_ms', 'execute_ms', 'errors')


def _rpc_counts(lines, mount):
    active = False
    counts = {}
    for line in lines:
        if line.startswith('device '):
            if active:
                break
            match = re.match(r'device (.*?) mounted on (.*?) with fstype (\S+)', line)
            active = bool(match and _unescape(match[1]) == mount['source'] and
                          _unescape(match[2]) == mount['mountpoint'] and match[3] == mount['fstype'])
        elif active:
            op, _, fields = line.strip().partition(':')
            if op in ('READ', 'WRITE', 'COMMIT', 'GETATTR', 'LOOKUP', 'REMOVE'):
                counts.update({f'{op}.{key}': int(n) for key, n in zip(_RPC_FIELDS, fields.split())})
    return counts


def _delta(previous, sample):
    if previous is None or sample['mount'] != previous['mount']:
        return None
    old, new = previous['counts'], sample['counts']
    if new.keys() != old.keys() or any(new[k] < old[k] for k in new):
        return None  # baseline changed; never present a negative delta as a rate
    return {k: new[k] - old[k] for k in new}


def _probe(args, emit, name):
    with _phase(emit, 'open_scratch'):
        directory = os.open(args.scratch_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        with _phase(emit, 'identify_mount'):
            mount = _mount_info(directory)
            emit('mount', **mount)
            if mount['fstype'] not in ('nfs', 'nfs4'):
                raise ValueError(f"refusing to write on non-NFS mount: {mount['fstype']}")
            if args.expect_source is not None and args.expect_source != mount['source']:
                raise ValueError(f"NFS source {mount['source']!r} does not match --expect-source")
        with _phase(emit, 'mountstats'):
            try:
                with open('/proc/self/mountstats', errors='surrogateescape') as stats:
                    counts = _rpc_counts(stats, mount)
            except (OSError, ValueError) as exc:
                emit('nfs_stats_unavailable', reason=str(exc))
            else:
                if counts:
                    emit('nfs_stats', mount=[mount[k] for k in ('mount_id', 'source', 'root', 'mountpoint')],
                         counts=counts)
                else:
                    emit('nfs_stats_unavailable', reason='no matching per-operation RPC counters')
        with _phase(emit, 'space'):
            try:
                fs = os.fstatvfs(directory)
            except OSError as exc:
                emit('space_unavailable', reason=str(exc))
            else:
                emit('space', available_bytes=fs.f_bavail * fs.f_frsize)

        payload = os.urandom(PROBE_BYTES)
        with _phase(emit, 'create'):
            fd = os.open(name, os.O_EXCL | os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600,
                         dir_fd=directory)
        # Only after O_EXCL succeeds do we have anything to clean up.
        identity = None
        try:
            try:
                with _phase(emit, 'identify_file'):
                    identity = os.fstat(fd)
                with _phase(emit, 'write'):
                    n = os.write(fd, payload)
                    if n != len(payload):
                        raise OSError(f'short write: {n} of {len(payload)} bytes')
                with _phase(emit, 'fsync'):
                    os.fsync(fd)
                with _phase(emit, 'readback'):
                    if os.pread(fd, PROBE_BYTES, 0) != payload:
                        raise OSError('probe payload mismatch')
            finally:
                with _phase(emit, 'close_file'):
                    os.close(fd)
        finally:
            if identity is not None:
                with _phase(emit, 'delete'):
                    if not os.path.samestat(identity, os.stat(name, dir_fd=directory, follow_symlinks=False)):
                        raise RuntimeError('refusing to unlink a replaced probe file')
                    os.unlink(name, dir_fd=directory)
    finally:
        with _phase(emit, 'close_scratch'):
            os.close(directory)


def _verify(args, emit):
    with _phase(emit, 'load_h5py'):
        import h5py

    with _phase(emit, 'open_file'):
        fd = os.open(args.file, os.O_RDONLY | os.O_NONBLOCK)
    try:
        with _phase(emit, 'identify_file'):
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise ValueError('expected a regular closed HDF5 file')
            emit('mount', **_mount_info(fd))
            emit('file', size_bytes=info.st_size, mtime_ns=info.st_mtime_ns)
        with _phase(emit, 'open_hdf5'):
            file = h5py.File(f'/proc/self/fd/{fd}', 'r')
        try:
            with _phase(emit, 'dataset'):
                data = file[DATASET]
                shape = data.shape
                emit('dataset', path=DATASET, shape=shape, dtype=str(data.dtype), expected_frames=args.expected_frames)
                if not shape or shape[0] != args.expected_frames:
                    raise ValueError(f'expected {args.expected_frames} frames on axis 0, found shape {shape}')
                if not all(shape) or data.dtype.kind not in 'biuf':
                    raise ValueError('expected nonempty numeric frame data')
            with _phase(emit, 'sample'):
                # Read only scalar corners (possibly decompressing their chunks), never whole frames.
                for index in dict.fromkeys([(0,) * len(shape), tuple(n - 1 for n in shape)]):
                    value = data[index].item()
                    if data.dtype.kind == 'f':
                        value = float(value)
                        if not math.isfinite(value):
                            value = str(value)
                    emit('sample', index=index, value=value)
        finally:
            with _phase(emit, 'close_hdf5'):
                file.close()
    finally:
        with _phase(emit, 'close_file'):
            os.close(fd)


class _Worker:
    """Single-threaded Linux supervisor. Never join a potentially D-state child."""

    def __init__(self, args, name):
        self.started = time.monotonic()
        self.phase = 'worker_start'
        self.timed_out = False
        self.status = None
        rx, tx = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        try:
            self.pid = os.fork()
        except OSError:
            rx.close()
            tx.close()
            raise
        if self.pid == 0:
            rx.close()
            # Supervisor owns signals, journal, deadlines, and process lifetime.
            signal.signal(signal.SIGINT, signal.SIG_IGN)
            signal.signal(signal.SIGTERM, signal.SIG_DFL)

            def emit(event, **fields):
                tx.send(json.dumps(dict(event=event, worker_monotonic=time.monotonic(), **fields),
                                   allow_nan=False).encode())

            status = 1
            try:
                if args.command == 'probe':
                    _probe(args, emit, name)
                else:
                    _verify(args, emit)
                status = 0
            except Exception as exc:
                emit('error', error_type=type(exc).__name__, error=str(exc), errno=getattr(exc, 'errno', None))
            finally:
                os._exit(status)  # no inherited signal/journal/atexit cleanup
        tx.close()
        rx.setblocking(False)
        self.rx = rx
        self.eof = False

    def drain(self, record):
        while not self.eof:
            try:
                packet = self.rx.recv(65536)
            except BlockingIOError:
                return
            if not packet:
                self.eof = True
            else:
                fields = json.loads(packet)
                event = fields.pop('event')
                if event == 'phase_start':
                    self.phase = fields['phase']
                record(event, **fields)

    def poll(self):
        if self.status is None:
            pid, status = os.waitpid(self.pid, os.WNOHANG)
            if pid:
                self.status = os.waitstatus_to_exitcode(status)
        return self.status

    def kill(self):
        if self.status is not None:
            return  # reaped: PID is no longer ours
        try:
            os.kill(self.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def _monitor(args, journal, stopping):
    probe = args.command == 'probe'
    target = args.scratch_dir if probe else args.file
    began = next_start = next_heartbeat = time.monotonic()
    end = began + args.duration if probe and args.duration is not None else math.inf
    worker = previous = None
    attempt = code = 0

    def record(event, **fields):
        nonlocal previous
        if event == 'nfs_stats':
            fields['delta'] = _delta(previous, fields)
            fields['delta_interval_s'] = (fields['worker_monotonic'] - previous['worker_monotonic']
                                          if fields['delta'] is not None else None)
            previous = fields
        journal(f'storage_{event}', attempt=attempt, pid=worker.pid, **fields)

    journal('storage_start', mode=args.command, target=target, timeout_s=args.timeout, heartbeat_s=args.heartbeat,
            **(dict(bytes_per_probe=PROBE_BYTES, interval_s=args.interval, duration_s=args.duration,
                    expect_source=args.expect_source) if probe else dict(expected_frames=args.expected_frames)))
    try:
        while True:
            now = time.monotonic()
            if worker is not None:
                worker.drain(record)
                exit_code = worker.poll()
                if exit_code is not None:
                    worker.drain(record)  # include final queued events before logging exit
                    record('worker_exit', exit_code=exit_code, elapsed_s=now - worker.started,
                           outcome='timeout' if worker.timed_out else ('ok' if exit_code == 0 else 'error'))
                    worker.rx.close()
                    worker = None
                    if exit_code and not code:
                        code = 1
                    if not probe:
                        break
                    next_start = now + args.interval
                elif not worker.timed_out and now - worker.started >= args.timeout:
                    worker.timed_out = True
                    code = 124
                    record('timeout', phase=worker.phase, elapsed_s=now - worker.started)
                    if not probe:
                        break  # bounded verify; finally kills without joining
                    worker.kill()
            if stopping() or now >= end:
                break
            if worker is None and now >= next_start:
                attempt += 1
                name = '.rixscam-probe-' + uuid.uuid4().hex if probe else None
                path = os.path.join(target, name) if probe else target
                journal('storage_attempt', attempt=attempt, target=path)  # log name before O_EXCL
                worker = _Worker(args, name)
                record('worker_start', target=path)
            if now >= next_heartbeat:
                journal('storage_heartbeat', attempt=attempt, pid=worker.pid if worker else None,
                        phase=worker.phase if worker else 'idle', timed_out=bool(worker and worker.timed_out),
                        elapsed_s=max(0, now - worker.started) if worker else None)
                next_heartbeat = now + args.heartbeat
            # No blocking waitpid, target stat, file cleanup, or network calls here.
            wake = min(next_heartbeat, end, time.monotonic() + 0.25)
            if worker is None:
                wake = min(wake, next_start)
            elif not worker.timed_out:
                wake = min(wake, worker.started + args.timeout)
            read_fds = [worker.rx] if worker and not worker.eof else []
            select.select(read_fds, [], [], max(0, wake - time.monotonic()))
    finally:
        if worker is not None:
            worker.kill()
            reaped = worker.poll() is not None
            worker.rx.close()
            journal('storage_worker_aborted', attempt=attempt, pid=worker.pid, phase=worker.phase,
                    reaped=reaped, timed_out=worker.timed_out)
        sig = stopping()
        if sig:
            code = 128 + sig
        journal('storage_stop', attempts=attempt, exit_code=code, signal=sig or None)
    return code


def _seconds(text):
    value = float(text)
    if value <= 0 or not math.isfinite(value):
        raise argparse.ArgumentTypeError('expected finite positive seconds')
    return value


def _absolute(text):
    if not os.path.isabs(text):
        raise argparse.ArgumentTypeError('expected an absolute path')
    return text  # lexical validation only: target resolution belongs in child


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    probe = sub.add_parser('probe', help='periodically test an existing dedicated NFS scratch directory')
    verify = sub.add_parser('verify', help='read a single CLOSED RIXSCAM HDF5 asset; never scans a directory')
    for p in (probe, verify):
        p.add_argument('--session', required=True, help='shared overnight session label')
        p.add_argument('--log', required=True, type=_absolute, help='new JSONL path on a verified local disk')
        p.add_argument('--timeout', type=_seconds, default=20, help='total worker deadline in seconds (default 20)')
        p.add_argument('--heartbeat', type=_seconds, default=5, help='local heartbeat interval in seconds (default 5)')
    probe.add_argument('--scratch-dir', required=True, type=_absolute, help='existing dedicated directory on the NFS export')
    probe.add_argument('--expect-source', help='refuse writes unless kernel mount source exactly matches (server:/export)')
    probe.add_argument('--interval', type=_seconds, default=60, help='seconds between completed probe and next probe (default 60)')
    probe.add_argument('--duration', type=_seconds, help='total observing time in seconds (default: until interrupted)')
    verify.add_argument('--file', required=True, type=_absolute, help='explicit Linux reader path after writer close')
    verify.add_argument('--expected-frames', type=int, required=True, help='expected positive axis-0 length of /entry/data/data')
    args = parser.parse_args(argv)
    if sys.platform != 'linux':
        parser.error('this observer requires Linux')
    if args.command == 'verify' and args.expected_frames < 1:
        parser.error('--expected-frames must be positive')
    from scripts.rixscam_log import Journal

    caught = 0

    def stop(sig, frame):
        nonlocal caught
        caught = sig

    with Journal(args.log, args.session) as journal:
        handlers = {sig: signal.signal(sig, stop) for sig in (signal.SIGINT, signal.SIGTERM)}
        try:
            return _monitor(args, journal, lambda: caught)
        finally:
            for sig, handler in handlers.items():
                signal.signal(sig, handler)


if __name__ == '__main__':
    sys.exit(main())
