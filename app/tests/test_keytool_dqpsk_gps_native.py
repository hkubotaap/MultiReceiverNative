# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Saved DQPSK packets, PN9 bursts and IQ replay through the native GPS inspector."""
import json
import subprocess

import numpy as np
import pytest
from test_keytool_gps_native import EXE, msg_1005
from test_dqpsk_native import _bits, _burst_bits, _modulate

pytestmark = pytest.mark.skipif(not EXE.exists(), reason="keytool_anatomy is not built")


def session(tmp_path, events=(), **meta):
    tmp_path.mkdir(exist_ok=True)
    (tmp_path / "metadata.json").write_text(json.dumps(dict(
        frequency_hz=351162500, sample_rate_hz=38400, format="complex64_le_I+jQ",
        start_utc="2026-11-13T01:50:35+00:00", csm="987654321", **meta)), encoding="utf8")
    (tmp_path / "analysis.jsonl").write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf8")
    return tmp_path


def run(path, **options):
    result = subprocess.run([str(EXE)], input=json.dumps(dict(dqpsk=str(path), gps=True, indices=[], **options)).encode(), capture_output=True, timeout=60)
    return json.loads(result.stdout)


def packet(data=None, offset=38400):
    return dict(event="packet", sample_offset=offset, packet_hex=(msg_1005() if data is None else data).hex())


def test_packets_recheck_crc_and_keep_sample_time(tmp_path):
    result = run(session(tmp_path, [packet()]), gps_index=True, mode=2)
    assert result["ok"] and result["matches"]
    gps = result["gps"]
    assert gps["transport"] == "pi/4-DQPSK PN9 RTCM"
    assert gps["counts"]["ok"] == 1
    assert len(gps["positions"]) == 1
    message = gps["messages"][0]
    assert message["time_s"] == 1 and message["sample_offset"] == 38400
    assert message["csm"] == ""  # metadata's final CSM is not historical evidence
    assert message["fields"]["position_kind"] == "reference_station_ARP"
    assert result["gps_index"]["transport"] == "DQPSK"


def test_bad_crc_never_becomes_a_position(tmp_path):
    bad = bytearray(msg_1005()); bad[-1] ^= 1
    gps = run(session(tmp_path, [packet(bad)]))["gps"]
    assert gps["counts"]["crc_ng"] == 1
    assert not gps["positions"]


def test_fragments_from_distinct_events_are_not_joined(tmp_path):
    data = msg_1005()
    gps = run(session(tmp_path, [packet(data[:12]), packet(data[12:], 76800)]))["gps"]
    assert gps["counts"]["ok"] == 0 and not gps["positions"]


def burst_event(bits, offset=38400):
    return dict(event="burst", sample_offset=offset, valid_bits=len(bits),
                raw_bits_hex=np.packbits(np.asarray(bits, dtype=np.uint8)).tobytes().hex(), identities=[])


def test_saved_burst_runs_native_pn9_and_pich_decoder(tmp_path):
    event = burst_event(_burst_bits(np.random.default_rng(4)))
    result = run(session(tmp_path, [event]))
    assert result["ok"]
    assert result["gps"]["counts"]["ok"] > 1
    assert all(m["csm"] == "123456789" for m in result["gps"]["messages"])
    assert any(p["kind"] == "reference_station_ARP" for p in result["gps"]["positions"])


def test_saved_burst_does_not_duplicate_saved_packet(tmp_path):
    event = burst_event(_burst_bits(np.random.default_rng(4)))
    assert run(session(tmp_path, [event, packet()]))["gps"]["counts"]["ok"] == 1


def test_csm_requires_a_valid_identity_at_the_same_offset(tmp_path):
    event = dict(event="burst", sample_offset=38400, identities=[dict(validated=True, viterbi_errors=0, crc6_ok=True, csm="123456789")])
    result = run(session(tmp_path, [event, packet(), packet(offset=76800)]))
    assert [m["csm"] for m in result["gps"]["messages"]] == ["123456789", ""]


def test_conflicting_identities_remain_unknown(tmp_path):
    ids = [dict(validated=True, viterbi_errors=0, crc6_ok=True, csm=csm) for csm in ["123456789", "234567890"]]
    result = run(session(tmp_path, [dict(event="burst", sample_offset=38400, identities=ids), packet()]))
    assert result["gps"]["messages"][0]["csm"] == ""


def test_partial_json_does_not_discard_independent_valid_packet(tmp_path):
    root = session(tmp_path, [packet()])
    with (root / "analysis.jsonl").open("a") as out:
        out.write('{"event":')
    result = run(root)
    assert result["ok"] and result["malformed"] == 1 and result["warnings"]
    assert result["gps"]["counts"]["ok"] == 1


def test_rtcm_file_fallback_does_not_invent_timing(tmp_path):
    root = session(tmp_path)
    (root / "validated.rtcm3").write_bytes(msg_1005())
    result = run(root)
    message = result["gps"]["messages"][0]
    assert message["status"] == "ok" and message["time_s"] is None and message["sample_offset"] is None


def test_empty_capture_can_be_found_for_iq_replay(tmp_path):
    result = run(session(tmp_path), gps_index=True, mode=3)
    assert result["ok"] and result["matches"]
    assert not result["gps"]["messages"]


def test_iq_replay_decodes_synthetic_radio_burst(tmp_path):
    root = session(tmp_path)
    rng = np.random.default_rng(4)
    _modulate(_burst_bits(rng), rng).tofile(root / "channel.cf32")
    result = run(root, replay_iq=True)
    assert result["ok"], result
    assert result["header"]["source"] == "IQ再復調"
    assert result["gps"]["counts"]["ok"] > 1
    assert result["gps"]["positions"]
    assert (root / "analysis.jsonl").read_bytes() == b""


def test_iq_replay_cancellation(tmp_path):
    root = session(tmp_path)
    np.zeros(10000, np.complex64).tofile(root / "channel.cf32")
    result = run(root, replay_iq=True, load_cancel_after=2)
    assert result["cancelled"] and result["gps"] is None


@pytest.mark.parametrize("rate", [0, -1, 48000])
def test_iq_replay_requires_the_supported_rate(tmp_path, rate):
    root = session(tmp_path)
    meta = json.loads((root / "metadata.json").read_text()); meta["sample_rate_hz"] = rate
    (root / "metadata.json").write_text(json.dumps(meta))
    assert not run(root, replay_iq=True)["ok"]


def test_bad_iq_tail_is_reported(tmp_path):
    root = session(tmp_path)
    (root / "channel.cf32").write_bytes(b"123")
    assert not run(root, replay_iq=True)["ok"]


def test_invalid_packet_hex_is_reported(tmp_path):
    root = session(tmp_path, [dict(event="packet", sample_offset=0, packet_hex="not hex")])
    assert not run(root)["ok"]
