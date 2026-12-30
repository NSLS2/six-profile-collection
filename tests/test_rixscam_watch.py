"""CA watcher failure modes, without importing pyepics or accessing an IOC."""

import json
from types import SimpleNamespace

import pytest

from scripts import rixscam_watch as watch


def test_quiet_or_wedged_ca_worker_cannot_suppress_local_heartbeats():
    class SilentAfterProbe:
        now = 0.0
        packet = b'{"event":"ca_probe","receive_utc":"2026-12-30T00:00:00+00:00","outcome":"no_reply"}'

        def settimeout(self, timeout):
            self.timeout = timeout

        def recv(self, size):
            if self.packet:
                packet, self.packet = self.packet, None
                return packet
            self.now += self.timeout
            raise TimeoutError

    sock = SilentAfterProbe()
    records = []
    def journal(event, **fields):
        records.append((sock.now, event, fields))

    reason = watch._record(sock, journal, duration=2.5 * watch.INTERVAL, clock=lambda: sock.now)
    assert reason == "duration"
    assert [r[1] for r in records] == ["ca_heartbeat", "ca_probe", "ca_heartbeat", "ca_heartbeat"]
    assert records[0][2]["last_probe_receive_utc"] is None
    assert records[-1][2]["last_probe_receive_utc"] == records[1][2]["receive_utc"]
    assert records[-1][0] == 2 * watch.INTERVAL


def test_failed_network_read_does_not_reuse_preceding_success():
    connected = True
    responses = iter([dict(value=0, timestamp=1, severity=0, status=0), None, RuntimeError("lost access")])
    def get(chid, *, ftype, count, timeout):
        response = next(responses)
        if isinstance(response, Exception):
            raise response
        return response

    ca = SimpleNamespace(isConnected=lambda chid: connected, get_with_metadata=get)
    def probe():
        return watch._probe(ca, SimpleNamespace(TIME_LONG=19), 1, (RuntimeError,))

    response = probe()
    assert response["outcome"] == "reply" and response["value"] == 0
    assert response["source_utc"] == "1970-01-01T00:00:01.000000+00:00"
    assert probe() == {"outcome": "no_reply"}
    assert probe() == {"outcome": "error", "error": "lost access"}
    connected = False
    assert probe() == {"outcome": "disconnected"}


def test_only_bounded_text_arrays_are_observed():
    path = b"Z:\\data\\capture.h5"
    text_pv = watch.PREFIX + "HDF1:FullFileName_RBV"
    def subscribe(chid, *, callback, count, **unused):
        assert count <= watch.TEXT_LIMIT
        callback(path + b"\0ignored", timestamp=0)

    ca = SimpleNamespace(field_type=lambda _: 4, element_count=lambda _: 10000,
                         create_subscription=subscribe)
    dbr = SimpleNamespace(CHAR=4)
    emitted = []
    def emit(event, **row):
        emitted.append(json.loads(json.dumps({"event": event, **row}, allow_nan=False)))

    watch._subscribe(ca, dbr, 1, text_pv, emit)
    assert emitted[0]["pv"] == text_pv and emitted[0]["value"] == path.decode()
    assert emitted[0]["source_utc"] == "1970-01-01T00:00:00.000000+00:00"
    with pytest.raises(ValueError, match="refusing non-text array"):
        watch._subscribe(ca, dbr, 2, watch.PREFIX + "image2:ArrayData", emit)
    assert len(emitted) == 1
