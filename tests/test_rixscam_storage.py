import os
from pathlib import Path
import signal
import time
from types import SimpleNamespace

import pytest


@pytest.fixture
def storage(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from scripts import rixscam_storage
    return rixscam_storage


class Events(list):
    def __call__(self, event, **fields):
        self.append((event, fields))

    def rows(self, event):
        return [fields for name, fields in self if name == event]


@pytest.fixture
def scratch(storage, tmp_path, monkeypatch):
    # Kernel mount identity is the only NFS prerequisite. Exercise real POSIX
    # I/O in a private test directory, never a beamline export or live IOC.
    mount = dict(mount_id='123', mountpoint=str(tmp_path), root='/',
                 source='test:/scratch', options=[], fstype='nfs4')
    monkeypatch.setattr(storage, '_mount_info', lambda fd: mount)
    return SimpleNamespace(command='probe', scratch_dir=str(tmp_path), expect_source='test:/scratch',
                           timeout=5, interval=1, duration=3, heartbeat=0.05)


def test_probe_checks_payload_and_removes_only_own_file(storage, scratch, tmp_path, monkeypatch):
    science = tmp_path / 'keep.h5'
    science.write_bytes(b'untouched')
    read = os.pread
    payloads = []

    def capture(fd, size, offset):
        data = read(fd, size, offset)
        payloads.append(data)
        return data

    monkeypatch.setattr(os, 'pread', capture)
    events = Events()
    storage._probe(scratch, events, 'unique-probe')
    assert len(payloads) == 1 and len(payloads[0]) == storage.PROBE_BYTES
    assert list(tmp_path.iterdir()) == [science]
    assert science.read_bytes() == b'untouched'
    assert events.rows('space')[0]['available_bytes'] >= 0
    phases = {r['phase'] for r in events.rows('phase_end') if r['ok'] and r['elapsed_s'] >= 0}
    assert {'create', 'write', 'fsync', 'readback', 'close_file', 'delete'} <= phases


def test_probe_rejects_mount_and_name_collisions(storage, scratch, tmp_path, monkeypatch):
    existing = tmp_path / 'old'
    existing.write_bytes(b'preserve')
    for fstype, source, match in [('ext4', 'test:/scratch', 'non-NFS'),
                                   ('nfs4', 'other:/export', 'source')]:
        monkeypatch.setattr(storage, '_mount_info', lambda fd: dict(fstype=fstype, source=source))
        events = Events()
        with pytest.raises(ValueError, match=match):
            storage._probe(scratch, events, 'new')
        assert not (tmp_path / 'new').exists()
        assert 'create' not in [r['phase'] for r in events.rows('phase_start')]
    monkeypatch.setattr(storage, '_mount_info', lambda fd: dict(fstype='nfs4', source=scratch.expect_source,
                                                                mountpoint=str(tmp_path)))
    with pytest.raises(FileExistsError):
        storage._probe(scratch, Events(), existing.name)
    assert existing.read_bytes() == b'preserve'


def test_corrupt_readback_is_failure_and_probe_is_removed(storage, scratch, tmp_path, monkeypatch):
    monkeypatch.setattr(os, 'pread', lambda fd, size, offset: b'bad read')
    events = Events()
    with pytest.raises(OSError, match='payload mismatch'):
        storage._probe(scratch, events, 'probe')
    assert not (tmp_path / 'probe').exists()
    assert [r['phase'] for r in events.rows('phase_end') if not r['ok']] == ['readback']


def test_mountstats_match_escaped_mount_and_handle_resets(storage):
    stats = r'''device test:/x mounted on /other with fstype nfs4 statvers=1.1
            WRITE: 999 999 1 200000 200 30 90 120 0
        device test:/x mounted on /scratch\040dir with fstype nfs4 statvers=1.1
            WRITE: 7 9 2 1200 31 3 8 12 0
            READ: 10 12 1 66 41 6 10 15
        device test:/y mounted on /third with fstype nfs4 statvers=1.1
            WRITE: 250 260 2 12000 310 3 8 12 0'''
    mount = dict(source='test:/x', mountpoint='/scratch dir', fstype='nfs4')
    counts = storage._rpc_counts((s.lstrip() for s in stats.splitlines()), mount)
    assert counts['WRITE.ops'] == 7
    assert counts['WRITE.transmissions'] == 9
    assert counts['WRITE.major_timeouts'] == 2
    assert counts['READ.execute_ms'] == 15
    snapshot = dict(mount='101', counts=counts)
    next_counts = {**counts, 'WRITE.major_timeouts': 3, 'READ.execute_ms': 20}
    newer = dict(mount='101', counts=next_counts)
    delta = storage._delta(snapshot, newer)
    assert delta['WRITE.major_timeouts'] == 1 and delta['READ.execute_ms'] == 5
    assert storage._delta(newer, snapshot) is None
    assert storage._delta(snapshot, {**newer, 'mount': '102'}) is None


def test_supervisor_keeps_logging_without_spawning_over_stuck_worker(storage, scratch, monkeypatch):
    def blocked(args, emit, name):
        emit('phase_start', phase='fsync')
        time.sleep(2)  # much longer than the deadlines, but finite even on regression

    monkeypatch.setattr(storage, '_probe', blocked)
    scratch.interval = 0.01
    scratch.timeout = 0.4
    scratch.heartbeat = 0.03
    events = Events()
    real_kill = os.kill

    def stuck_on_timeout(pid, sig):
        # A real SIGKILL cannot interrupt Linux D state. Deliver it only on
        # final shutdown so the test exercises that state without a stuck FS.
        if len([r for r in events.rows('storage_heartbeat') if r['timed_out']]) >= 2:
            real_kill(pid, sig)

    monkeypatch.setattr(os, 'kill', stuck_on_timeout)

    def stopping():
        return signal.SIGTERM if len([r for r in events.rows('storage_heartbeat') if r['timed_out']]) >= 2 else 0

    try:
        assert storage._monitor(scratch, events, stopping) == 128 + signal.SIGTERM
        starts = events.rows('storage_worker_start')
        assert len(starts) == 1
        assert events.rows('storage_timeout')[0]['phase'] == 'fsync'
        after = [r for r in events.rows('storage_heartbeat') if r['timed_out']]
        assert len(after) >= 2 and all(r['pid'] == starts[0]['pid'] for r in after)
    finally:
        for row in events.rows('storage_worker_start'):
            try:
                pid, _ = os.waitpid(row['pid'], os.WNOHANG)
                if not pid:
                    real_kill(row['pid'], signal.SIGKILL)
                    os.waitpid(row['pid'], 0)
            except ChildProcessError:
                pass  # supervisor already reaped the test worker


def test_verify_reads_corners_and_reports_bad_frame_count(storage, tmp_path):
    import h5py
    import numpy as np

    path = tmp_path / 'closed.h5'
    with h5py.File(path, 'w') as f:
        f[storage.DATASET] = np.arange(12, dtype='uint16').reshape(2, 2, 3)
    args = SimpleNamespace(command='verify', file=str(path), expected_frames=2, timeout=8, heartbeat=0.1)
    original = path.read_bytes()
    events = Events()
    assert storage._monitor(args, events, lambda: 0) == 0
    assert events.rows('storage_dataset')[0]['shape'] == [2, 2, 3]
    assert [(r['index'], r['value']) for r in events.rows('storage_sample')] == [([0, 0, 0], 0), ([1, 1, 2], 11)]
    args.expected_frames = 3
    events = Events()
    assert storage._monitor(args, events, lambda: 0) == 1
    assert 'expected 3 frames' in events.rows('storage_error')[0]['error']
    assert events.rows('storage_worker_exit')[0]['outcome'] == 'error'
    assert path.read_bytes() == original
