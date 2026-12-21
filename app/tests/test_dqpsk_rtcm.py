# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import json
from pathlib import Path
import numpy as np
import pytest

from core.analysis.dqpsk_rtcm import (PN9, BurstReceiver, RtcmStream, SessionRecorder,
                                    decode_bits, decode_pich, parse_frequencies)
from core.analysis.dqpsk_fields import decode_packet
from core.analysis.rtcm import crc24q
from core.pipeline.stack_supervisor import StatusAggregator
from ipc.message_schema import StatusPacket, STATUS_SOURCE_RF


VECTORS = json.loads((Path(__file__).parent / 'fixtures/dqpsk_reference_vectors.json').read_text(encoding='utf-8'))


def unpack(value):
    return np.unpackbits(np.frombuffer(bytes.fromhex(value), dtype=np.uint8))


def test_pn9_and_crc_reference():
    assert ''.join(map(str, PN9[:64])) == VECTORS['pn9']['prefix_64_bits']
    assert crc24q(b'123456789') == 0xCDE703


def test_pich_reference_and_corruption():
    bits = unpack(VECTORS['pich']['encoded_120_bits_hex'])
    result = decode_pich(bits)
    assert result == dict(validated=True, csm='123456789', viterbi_errors=0, crc6_ok=True)
    bits[20] ^= 1
    assert not decode_pich(bits)['validated']


@pytest.mark.parametrize('vector', VECTORS['rtcm_packet_vectors'])
def test_rtcm_fields_and_crc_rejection(vector):
    packet = bytes.fromhex(vector['rtcm_packet_hex'])
    assert decode_packet(packet) == vector['expected_fields']
    bad = bytearray(packet)
    bad[6] ^= 1
    with pytest.raises(ValueError, match='CRC'):
        decode_packet(bad)


def test_rtcm_split_packets_and_resync():
    packets = [bytes.fromhex(v['rtcm_packet_hex']) for v in VECTORS['rtcm_packet_vectors']]
    bad = bytearray(packets[0])
    bad[5] ^= 1
    reader = RtcmStream()
    stream = b'garbage\xd3\xff\x00' + bytes(bad) + b''.join(packets)
    recovered = []
    for i in range(0, len(stream), 7):
        recovered.extend(reader.feed(stream[i:i + 7]))
    assert recovered == packets
    assert reader.crc_failures == 1
    assert not reader.buffer


def test_payload_pn9_continues_between_packets_and_drops_padding():
    packets = [bytes.fromhex(v['rtcm_packet_hex']) for v in VECTORS['rtcm_packet_vectors'][:2]]
    clear = np.unpackbits(np.frombuffer(b''.join(packets), np.uint8))
    whitened = clear ^ PN9[(231 + np.arange(len(clear))) % 511]
    sync = np.array([(0x1E56F >> i) & 1 for i in range(19, -1, -1)], np.uint8)
    bits = np.r_[np.zeros(5, np.uint8), sync, np.zeros(20, np.uint8), whitened, np.ones(3, np.uint8)]
    _, recovered, failures = decode_bits(bits)
    assert recovered == packets
    assert failures == 0


def test_frequency_selection_is_not_fixed():
    assert parse_frequencies('150.125, 351.20625, 460.0') == (150125000, 351206250, 460000000)
    for value in ('', 'nan', 'inf', '-1', ','.join(str(i) for i in range(1, 10))):
        with pytest.raises(ValueError):
            parse_frequencies(value)


def test_bandwidth_guard():
    from core.rf.dqpsk_options import validate_bandwidth
    validate_bandwidth((460000000,), 460040000, 256000)
    with pytest.raises(ValueError):
        validate_bandwidth((150000000,), 460040000, 256000)


def test_crc_valid_but_truncated_fields_are_preserved(tmp_path):
    payload = bytes.fromhex('3ed000')  # 1005, station 0, missing ECEF fields
    header = bytes([0xD3, 0, len(payload)]) + payload
    packet = header + crc24q(header).to_bytes(3, 'big')
    recorder = SessionRecorder(tmp_path, 150000000, save_iq=False)
    recorder.consume(dict(bits=np.zeros(24, np.uint8), packets=[packet], identities=[], crc_failures=0,
                          cfo_hz=0, concentration=.99, phase_rms_deg=1))
    recorder.close()
    assert (recorder.path / 'validated.rtcm3').read_bytes() == packet
    assert not recorder.latest['fields']['field_layout_ok']
    assert recorder.latest['fields']['crc24q_ok']


def test_rf_worker_gets_graceful_stop_marker(monkeypatch):
    from types import SimpleNamespace
    import core.pipeline.stack_supervisor as module
    waited = []
    monkeypatch.setattr(module, '_resolve_python', lambda *args, **kwargs: Path('python.exe'))
    monkeypatch.setattr(module, 'UdsSeqpacketReceiver', lambda *args: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(module, 'UdsSeqpacketServer', lambda *args: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(module, '_terminate_processes', lambda *args: None)

    def spawn(spec, **kwargs):
        class Process:
            pid = 123
            def poll(self):
                return None
            def wait(self, timeout):
                option = '--rf-stop-file' if spec.name == 'backend' else '--stop-file'
                assert Path(spec.args[spec.args.index(option) + 1]).exists()
                waited.append(spec.name)
        return Process(), None

    monkeypatch.setattr(module, '_spawn_process', spawn)
    supervisor = module.StackSupervisor(repo_root=Path(__file__).parents[1], no_secret=True, backend_args=['--dqpsk-rtcm', '--diversity-config', 'x.toml'])   # 2台受信 keeps the Python backend
    supervisor.start()
    backend = next(spec for spec in supervisor.process_specs if spec.name == 'backend')
    assert '--rf-stop-file' in backend.args
    supervisor.stop()
    assert waited == ['audio', 'backend']


def test_gap_discards_partial_acquisition():
    receiver = BurstReceiver(lambda result: None)
    receiver.feed(np.ones(1000, np.complex64))
    receiver.burst = [np.ones(768, np.complex64)]
    receiver.reset()
    assert not receiver.burst and not len(receiver.pending)
    assert receiver.previous == 0j and not np.any(receiver.zi)


def test_session_saves_packets_gaps_and_metadata(tmp_path):
    recorder = SessionRecorder(tmp_path, 460000000)
    packet = bytes.fromhex(VECTORS['rtcm_packet_vectors'][0]['rtcm_packet_hex'])
    recorder.feed_iq(np.ones(8, np.complex64), gap=5)
    recorder.consume(dict(bits=np.ones(3, np.uint8), packets=[packet], identities=[], crc_failures=0,
                          cfo_hz=50, concentration=.99, phase_rms_deg=1))
    recorder.close()
    metadata = json.loads((recorder.path / 'metadata.json').read_text(encoding='utf-8'))
    assert metadata['frequency_hz'] == 460000000
    assert metadata['dropped_samples'] == 5 and metadata['samples'] == 8
    assert metadata['packets'] == 1 and 'end_utc' in metadata
    assert (recorder.path / 'channel.cf32').stat().st_size == 64
    assert (recorder.path / 'validated.rtcm3').read_bytes() == packet
    events = [json.loads(line) for line in (recorder.path / 'analysis.jsonl').read_text(encoding='utf-8').splitlines()]
    assert [e['event'] for e in events] == ['gap', 'burst', 'packet']
    assert events[1]['valid_bits'] == 3


def test_analysis_only_creates_no_directory(tmp_path):
    recorder = SessionRecorder(tmp_path, 150000000, save_iq=False, save_data=False)
    recorder.feed_iq(np.ones(8, np.complex64))
    recorder.close()
    assert list(tmp_path.iterdir()) == []


def test_status_is_kept_per_frequency():
    aggregator = StatusAggregator()
    for frequency in (150000000, 460000000):
        packet = StatusPacket.from_dict(0, 0, STATUS_SOURCE_RF, 0, {'dqpsk': {'frequency_hz': frequency, 'packets': 2}})
        assert aggregator.apply_packet(packet)
    assert set(aggregator.dqpsk) == {150000000, 460000000}
