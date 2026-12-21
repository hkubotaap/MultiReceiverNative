# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Data-frame payload analysis: extraction, gaps, RTCM3/NMEA/UBX decoding."""
import json
import math
import struct

from core.analysis.data_stream import (FRAME_BYTES, analyse, base_positions, crc24q, data_slots, decode_rtcm,
                                       ecef_to_llh, read_recording, segments, type_table)


class BitWriter:
    def __init__(self):
        self.bits = []

    def u(self, value, count):
        self.bits += [(value >> (count - 1 - i)) & 1 for i in range(count)]
        return self

    def s(self, value, count):
        return self.u(value & ((1 << count) - 1), count)

    def bytes(self):
        bits = self.bits + [0] * (-len(self.bits) % 8)
        return bytes(int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8))


def rtcm_frame(body):
    head = bytes([0xD3, len(body) >> 8, len(body) & 0xFF]) + body
    return head + crc24q(head).to_bytes(3, "big")


# Tokyo Station area, WGS84 ECEF (m)
X, Y, Z = -3959897.9, 3352425.8, 3697446.6


def msg_1005(station=333):
    w = BitWriter().u(1005, 12).u(station, 12).u(0, 6).u(1, 1).u(1, 1).u(0, 1).u(1, 1)
    w.s(round(X * 1e4), 38).u(0, 2).s(round(Y * 1e4), 38).u(0, 2).s(round(Z * 1e4), 38)
    return rtcm_frame(w.bytes())


def msg_long(msg_type=1004, size=200):
    return rtcm_frame(BitWriter().u(msg_type, 12).u(333, 12).bytes() + bytes(size - 3))


def nmea(body):
    checksum = 0
    for b in body.encode():
        checksum ^= b
    return f"${body}*{checksum:02X}\r\n".encode()


def ubx(cls, mid, payload):
    a = b = 0
    for byte in bytes([cls, mid, len(payload) & 0xFF, len(payload) >> 8]) + payload:
        a = (a + byte) & 0xFF
        b = (b + a) & 0xFF
    return b"\xb5\x62" + bytes([cls, mid, len(payload) & 0xFF, len(payload) >> 8]) + payload + bytes([a, b])


def write_recording(tmp_path, stream, name="rec", skip_after=None, mode=0, with_missed=True, seq_step=1,
                    sacch=None):
    """Pack ``stream`` into data-mode frames (all 4 slots data).

    ``skip_after``: drop the frame after this one (recorded as "missed" on the next
    frame when ``with_missed``). ``seq_step`` > 1 imitates other channels' frames
    taking shared sequence numbers in between (not a loss).
    """
    stream += bytes(-len(stream) % FRAME_BYTES)
    chunks = [stream[i:i + FRAME_BYTES] for i in range(0, len(stream), FRAME_BYTES)]
    raw = tmp_path / f"{name}.t98raw"
    edu = tmp_path / f"{name}.jsonl"
    header = struct.pack("<8sqqII16sB3x", b"T98RAW03", 351275000, 1_700_000_000_000, 4, 9, b"", 1)
    payload, lines, seq, pending_loss = bytearray(), [], 100, 0
    for index, chunk in enumerate(chunks):
        if skip_after is not None and index == skip_after + 1:
            seq += seq_step     # this frame was never received
            pending_loss += 1
            continue
        payload += chunk
        line = {"type": "frame", "seq": seq, "rich": {"F": 1, "parityOK": True, "M": mode}, "sacch": {"crcOK": True, **(sacch or {})}}
        if with_missed:
            line["missed"] = pending_loss
        pending_loss = 0
        lines.append(json.dumps(line))
        seq += seq_step
    raw.write_bytes(header + payload)
    edu.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return raw, edu


def test_data_slots_follow_the_rich_mode():
    assert data_slots(3) == ()             # voice in all slots
    assert data_slots(0) == (0, 1, 2, 3)   # all data
    assert data_slots(1) == (0, 1)         # second half is voice
    assert data_slots(2) == (2, 3)


def llh_to_ecef(lat, lon, height):
    a, f = 6378137.0, 1 / 298.257223563
    e2 = f * (2 - f)
    lat, lon = math.radians(lat), math.radians(lon)
    n = a / math.sqrt(1 - e2 * math.sin(lat) ** 2)
    return ((n + height) * math.cos(lat) * math.cos(lon), (n + height) * math.cos(lat) * math.sin(lon),
            (n * (1 - e2) + height) * math.sin(lat))


def test_ecef_to_llh_round_trip_point():
    for point in ((35.681236, 139.767125, 40.0), (-33.8688, 151.2093, 58.0), (64.1466, -21.9426, 10.0)):
        lat, lon, height = ecef_to_llh(*llh_to_ecef(*point))
        assert abs(lat - point[0]) < 1e-8 and abs(lon - point[1]) < 1e-8 and abs(height - point[2]) < 1e-3


def test_rtcm_1005_fields():
    fields = decode_rtcm(msg_1005()[3:-3])
    assert fields["type"] == 1005 and fields["station"] == 333
    assert math.isclose(fields["ecef_x"], X, abs_tol=1e-3) and math.isclose(fields["ecef_z"], Z, abs_tol=1e-3)
    assert fields["systems"] == "GPS/GLONASS"


def test_messages_found_across_slot_and_frame_boundaries(tmp_path):
    stream = b"\x11" * 7 + msg_1005() + nmea("GPGGA,123519,3540.800,N,13945.600,E,4,12,0.9,40.0,M,,M,,") + \
        ubx(0x01, 0x07, bytes(92)) + b"\x00" * 5
    raw, edu = write_recording(tmp_path, stream)
    result = analyse([(raw, edu)])
    kinds = [(m.protocol, m.msg_type, m.status) for m in result.messages]
    assert kinds == [("RTCM3", "1005", "ok"), ("NMEA", "GPGGA", "ok"), ("UBX", "0107", "ok")]
    gga = result.messages[1].fields
    assert abs(gga["lat"] - 35.68) < 1e-6 and gga["fix"] == "4"
    assert base_positions(result.messages)[333]["station"] == 333


def test_a_missing_frame_marks_the_long_message_incomplete(tmp_path):
    # A 200-byte message spans ~6 frames; frame 2 is lost.
    stream = msg_1005() + msg_long() + msg_1005()
    raw, edu = write_recording(tmp_path, stream, skip_after=1)
    header, frames = read_recording(raw, edu)
    parts = segments(frames)
    assert len(parts) == 2 and parts[1].gap_before == 1
    result = analyse([(raw, edu)])
    assert result.missing_frames == 1
    statuses = [(m.msg_type, m.status) for m in result.messages]
    assert ("1004", "incomplete") in statuses
    assert ("1004", "ok") not in statuses             # never glued across the gap
    table = {row[1]: row for row in type_table(result.messages)}
    assert table["1004"][3] == 0 and table["1004"][4] == 1


def test_voice_frames_carry_no_data(tmp_path):
    raw, edu = write_recording(tmp_path, msg_1005(), mode=3)
    result = analyse([(raw, edu)])
    assert result.data_frames == 0 and result.messages == []


def test_shared_sequence_jumps_are_not_losses(tmp_path):
    # Other channels' frames take sequence numbers in between: no split, no loss.
    stream = msg_1005() + msg_long() + msg_1005()
    raw, edu = write_recording(tmp_path, stream, seq_step=7)
    result = analyse([(raw, edu)])
    assert result.missing_frames == 0
    assert [(m.msg_type, m.status) for m in result.messages] == [("1005", "ok"), ("1004", "ok"), ("1005", "ok")]


def test_old_recordings_without_missed_are_not_split(tmp_path):
    stream = msg_1005() + msg_long() + msg_1005()
    raw, edu = write_recording(tmp_path, stream, skip_after=1, with_missed=False)
    result = analyse([(raw, edu)])
    assert result.missing_frames is None                       # unknown, not guessed from seq
    assert len(segments(read_recording(raw, edu)[1])) == 1
    statuses = [(m.msg_type, m.status) for m in result.messages]
    assert ("1004", "ok") not in statuses                      # the CRC still rejects it


def test_bit_error_rate_from_idle_fill(tmp_path):
    import random
    rng = random.Random(3)
    fill = bytearray(b"\xff" * (FRAME_BYTES * 200))
    flips = 0
    for i in range(len(fill)):
        for bit in range(8):
            if rng.random() < 0.01:
                fill[i] &= ~(1 << bit) & 0xFF
                flips += 1
    raw, edu = write_recording(tmp_path, bytes(fill))
    result = analyse([(raw, edu)])
    true_ber = flips / (len(fill) * 8)
    assert abs(result.bit_error_rate - true_ber) < 0.003


def test_ascii_runs_found_across_frames(tmp_path):
    header = b"\x01ABCDE#\x00YZ#\xff\x01"
    stream = b"\xff" * 40 + header + msg_1005() + b"\xff" * 30 + header + b"\xff" * 40
    raw, edu = write_recording(tmp_path, stream)
    result = analyse([(raw, edu)])
    texts = [run.text for run in result.ascii]
    assert texts.count("ABCDE#") == 2
    first = result.ascii[0]
    assert first.frame == 40 // FRAME_BYTES and abs(first.time_s - first.frame * 0.08) < 1e-9
    assert len(result.segments) == 1 and result.segments[0][1].data.startswith(stream)   # last frame zero-padded


# --- field decoding (core.analysis.rtcm) ---------------------------------------------

from core.analysis.rtcm import expected_body_length, lock_time_s, receive_delay  # noqa: E402


def body_of(frame):
    return frame[3:-3]


def msg_1004(tow_ms=345_600_123, sats=((5, 45.0, 40.0), (12, 38.5, 0.0))):
    w = BitWriter().u(1004, 12).u(333, 12).u(tow_ms, 30).u(0, 1).u(len(sats), 5).u(0, 1).u(0, 3)
    for sat, cnr1, cnr2 in sats:
        w.u(sat, 6).u(0, 1).u(1_000_000, 24).s(0, 20).u(30, 7).u(70, 8).u(round(cnr1 * 4), 8)
        w.u(0, 2).s(0, 14).s(0, 20).u(10, 7).u(round(cnr2 * 4), 8)
    return rtcm_frame(w.bytes())


def test_gps_observations_per_satellite():
    body = body_of(msg_1004())
    fields = decode_rtcm(body)
    assert fields["station"] == 333 and fields["satellites"] == 2 and fields["sat_ids"] == [5, 12]
    assert fields["epoch_s"] == 345600.123 and fields["epoch_text"].startswith("木 00:00:00.123")   # 4 days after Sunday 0h
    first, second = fields["sats"]
    assert first["cnr_l1"] == 45.0 and first["cnr_l2"] == 40.0 and second["cnr_l2"] is None
    assert first["lock_l1_s"] == 36 and first["lock_l2_s"] == 10
    assert abs(first["pseudorange_m"] - (70 * 299792.458 + 20000)) < 0.01
    assert expected_body_length(body) == len(body)


def test_glonass_observations_frequency_channel_and_moscow_time():
    w = BitWriter().u(1012, 12).u(333, 12).u(3 * 3600_000, 27).u(0, 1).u(1, 5).u(0, 1).u(0, 3)
    w.u(7, 6).u(0, 1).u(9, 5).u(0, 25).s(0, 20).u(0, 7).u(1, 7).u(160, 8).u(0, 2).s(0, 14).s(0, 20).u(0, 7).u(0, 8)
    body = body_of(rtcm_frame(w.bytes()))
    fields = decode_rtcm(body)
    sat = fields["sats"][0]
    assert sat["sat"] == 7 and sat["freq_ch"] == 2 and sat["cnr_l1"] == 40.0
    assert "UTC 00:00:00.000" in fields["epoch_text"]
    assert expected_body_length(body) == len(body)


def test_1013_schedule_and_leap_seconds():
    w = BitWriter().u(1013, 12).u(333, 12).u(61316, 16).u(3600, 17).u(2, 5).u(18, 8)
    w.u(1004, 12).u(1, 1).u(10, 16).u(1005, 12).u(0, 1).u(300, 16)
    body = body_of(rtcm_frame(w.bytes()))
    fields = decode_rtcm(body)
    assert fields["date"] == "2026-10-03" and fields["utc_time"] == "01:00:00.000" and fields["leap_seconds"] == 18
    assert [(s["type"], s["sync"], s["interval_s"]) for s in fields["schedule"]] == [(1004, True, 1.0), (1005, False, 30.0)]
    assert expected_body_length(body) == len(body)


def test_1014_auxiliary_station_offsets():
    w = BitWriter().u(1014, 12).u(3, 8).u(1, 4).u(2, 5).u(100, 12).u(101, 12).s(-400, 20).s(800, 21).s(-12345, 23)
    body = body_of(rtcm_frame(w.bytes()))
    fields = decode_rtcm(body)
    assert (fields["network_id"], fields["master_station"], fields["aux_station"]) == (3, 100, 101)
    assert fields["dlat_deg"] == -0.01 and fields["dlon_deg"] == 0.02 and abs(fields["dh_m"] + 12.345) < 1e-9
    assert expected_body_length(body) == len(body)


def test_1019_gps_orbit_elements():
    w = BitWriter().u(1019, 12).u(17, 6).u(300, 10).u(2, 4).u(0, 2).s(0, 14).u(77, 8).u(450, 16)
    w.s(0, 8).s(0, 16).s(0, 22).u(333, 10).s(0, 16).s(0, 16).s(0, 32).s(0, 16)
    w.u(round(0.01 * 2 ** 33), 32).s(0, 16).u(round(5153.6 * 2 ** 19), 32).u(450, 16)
    w.s(0, 16).s(0, 32).s(0, 16).s(round(55 / 180 * 2 ** 31), 32).s(0, 16).s(0, 32).s(0, 24).s(0, 8).u(0, 6).u(0, 1).u(0, 1)
    body = body_of(rtcm_frame(w.bytes()))
    assert len(body) == 61 and expected_body_length(body) == 61
    fields = decode_rtcm(body)
    assert (fields["satellite"], fields["iode"], fields["iodc"], fields["toe_s"]) == (17, 77, 333, 7200)
    assert abs(fields["semi_major_km"] - 26559.6) < 0.05 and fields["eccentricity"] == 0.01
    assert abs(fields["inclination_deg"] - 55) < 0.001 and fields["health"] == 0


def test_1020_glonass_position_is_sign_magnitude():
    def sm(w, value, bits):
        return w.u(1 if value < 0 else 0, 1).u(abs(value), bits - 1)
    w = BitWriter().u(1020, 12).u(4, 6).u(5, 5).u(0, 1).u(1, 1).u(0, 2).u((13 << 7) | (45 << 1) | 1, 12)
    w.u(0, 1).u(0, 1).u(54, 7)
    for km in (-12000, 15000, 16000):
        sm(w, 0, 24); sm(w, km * 2 ** 11, 27); sm(w, 0, 5)
    w.u(0, 360 - len(w.bits))
    body = body_of(rtcm_frame(w.bytes()))
    assert len(body) == 45 and expected_body_length(body) == 45
    fields = decode_rtcm(body)
    assert fields["freq_ch"] == -2 and fields["tk"] == "13:45:30" and fields["tb"] == "13:30"
    assert (fields["x_km"], fields["y_km"], fields["z_km"]) == (-12000, 15000, 16000)
    assert abs(fields["radius_km"] - 25000) < 0.1


def test_1021_transformation_names_and_parameters():
    w = BitWriter().u(1021, 12).u(8, 5)
    for c in b"ITRF2014":
        w.u(c, 8)
    w.u(7, 5)
    for c in b"JGD2011":
        w.u(c, 8)
    w.u(1, 8).u(0, 10).u(0, 5).u(0, 4).u(1, 2).s(0, 19).s(0, 20).u(0, 14).u(0, 14)
    w.s(1234, 23).s(-5, 23).s(0, 23).s(50000, 32).s(0, 32).s(0, 32).s(-100000, 25)
    fields = decode_rtcm(body_of(rtcm_frame(w.bytes())))
    assert fields["source_name"] == "ITRF2014" and fields["target_name"] == "JGD2011"
    assert fields["dx_m"] == 1.234 and fields["dy_m"] == -0.005 and fields["r1_arcsec"] == 1.0 and fields["ds_ppm"] == -1.0


def test_lock_time_indicator():
    assert [lock_time_s(i) for i in (0, 23, 24, 48, 72, 96, 120, 127)] == [0, 23, 24, 72, 168, 360, 744, 937]


def test_damaged_message_is_reported_as_crc_ng(tmp_path):
    good = msg_1005()
    bad = bytearray(good)
    bad[10] ^= 0x04                                   # one bit error in the body
    noise = bytes([0xD3, 0x00, 0x13]) + bytes(25)     # declares 19 bytes, but is no 1005/1006
    raw, edu = write_recording(tmp_path, bytes(bad) + noise + good)
    result = analyse([(raw, edu)])
    assert [(m.msg_type, m.status) for m in result.messages] == [("1005", "crc_ng"), ("1005", "ok")]
    assert result.messages[0].summary.startswith("[CRC NG")
    assert base_positions(result.messages)[333]["station"] == 333    # only from the good one
    assert type_table(result.messages)[0][3:6] == (1, 0, 1)


def test_senders_and_receive_delay(tmp_path):
    start_unix = 1_700_000_000.0                       # write_recording's start_ms
    tow_ms = round(((start_unix - 2.0 - 315964800 + 18) % 604800) * 1000)
    raw, edu = write_recording(tmp_path, msg_1004(tow_ms=tow_ms), sacch={"userCode": 442, "makerCode": 4})
    result = analyse([(raw, edu)])
    assert result.senders.most_common(1)[0][0] == (442, 4)
    assert abs(result.messages[0].fields["delay_s"] - 2.0) < 0.01
    assert receive_delay({"time_system": "GLONASST", "epoch_s": 86399.0}, 86400 * 10 - 10800 + 1.0) == 2.0


def write_dqpsk_session(tmp_path, packets, rate=38400):
    """A π/4-DQPSK receiver session folder: metadata.json + analysis.jsonl ((sample_offset, bytes) packets)."""
    folder = tmp_path / "20261009_153607_000000_351.200000MHz"
    folder.mkdir()
    (folder / "metadata.json").write_text(json.dumps({
        "frequency_hz": 351200000.0, "sample_rate_hz": rate, "csm": "123456789",
        "start_utc": "2026-10-09T06:36:07+00:00"}), encoding="utf-8")
    lines = [json.dumps({"event": "burst", "sample_offset": 0})]
    lines += [json.dumps({"event": "packet", "sample_offset": offset, "packet_hex": data.hex()}) for offset, data in packets]
    (folder / "analysis.jsonl").write_text("\n".join(lines) + "\n{\"event\": \"pac", encoding="utf-8")
    return str(folder)


def test_dqpsk_session_packets_are_messages_at_their_burst_time(tmp_path):
    session = write_dqpsk_session(tmp_path, [(38400, msg_1005()), (38400, msg_1005()), (5 * 38400, msg_1005())])
    analysis = analyse([(session, None)])
    assert analysis.recordings[0]["kind"] == "dqpsk"
    assert analysis.recordings[0]["start_ms"] == 1791527767000
    assert analysis.frames == 3 and analysis.bit_error_rate is None
    assert [m.status for m in analysis.messages] == ["ok"] * 3
    assert [m.time_s for m in analysis.messages] == [1.0, 1.0, 5.0]
    assert [m.frame for m in analysis.messages] == [0, 1, 2]
    assert len(analysis.segments) == 2      # one per burst
