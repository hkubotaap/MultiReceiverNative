# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""4FSK GNSS streams: framing, integrity, positions and loss boundaries."""
import json
import math
from pathlib import Path
import struct
import subprocess
import sys

import pytest

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
sys.path.insert(0, str(Path(__file__).parent))
from core.analysis.data_stream import analyse
from core.analysis.rtcm import decode_rtcm
from test_data_stream import BitWriter, msg_1005, nmea, rtcm_frame, ubx, write_recording, X, Y, Z

EXE = APP.parent / "native_ui/build/keytool_anatomy.exe"
pytestmark = pytest.mark.skipif(not EXE.exists(), reason="keytool_anatomy is not built")


def run(raw, edu, **options):
    request = dict(raw=str(raw), edu=str(edu), gps=True, indices=[], **options)
    result = subprocess.run([str(EXE)], input=json.dumps(request).encode(), capture_output=True, timeout=30)
    reply = json.loads(result.stdout)
    assert reply["ok"], reply
    return reply["gps"]


def patch_rows(edu, callback):
    rows = [json.loads(line) for line in edu.read_text().splitlines()]
    for i, row in enumerate(rows):
        callback(i, row)
    edu.write_text("\n".join(json.dumps(row) for row in rows) + "\n")


GGA = "GPGGA,123519,3540.800,N,13945.600,E,4,12,0.9,40.0,M,35.0,M,,"


def nav_pvt(lat=35.68, lon=139.76, fix=3, flags=1, tow=10000, invalid_llh=False):
    body = bytearray(92)
    struct.pack_into("<I", body, 0, tow)
    struct.pack_into("<HBBBBBB", body, 4, 2026, 12, 16, 12, 35, 19, 3)
    body[20:24] = bytes((fix, flags, 0, 14))
    struct.pack_into("<iiiiII", body, 24, round(lon * 1e7), round(lat * 1e7), 75000, 40000, 500, 1000)
    body[78] = int(invalid_llh)
    return ubx(1, 7, body)


def posllh(lat=35.68, lon=139.76, tow=10000):
    return ubx(1, 2, struct.pack("<IiiiiII", tow, round(lon * 1e7), round(lat * 1e7), 75000, 40000, 500, 1000))


def test_known_stream_matches_the_existing_python_scanner(tmp_path):
    raw, edu = write_recording(tmp_path, b"\x11" * 7 + msg_1005() + nmea(GGA) + nav_pvt())
    reference = analyse([(raw, edu)]).messages
    result = run(raw, edu)
    assert [(m["protocol"], m["type"], m["status"]) for m in result["messages"]] == [(m.protocol, m.msg_type, m.status) for m in reference]
    assert result["data_frames"] > 1
    assert {p["kind"] for p in result["positions"]} == {"reference_station_ARP", "receiver"}
    gga = next(m for m in result["messages"] if m["protocol"] == "NMEA")
    assert gga["end_frame"] > gga["frame"]
    assert gga["fields"]["lat"] == pytest.approx(35.68)
    assert gga["fields"]["height_reference"] == "MSL"
    assert gga["fields"]["ellipsoid_height_m"] == 75


def test_rtcm_1005_ecef_and_geodetic_position_match_python(tmp_path):
    raw, edu = write_recording(tmp_path, msg_1005())
    result = run(raw, edu)
    fields = result["messages"][0]["fields"]
    reference = decode_rtcm(msg_1005()[3:-3])
    assert fields["station"] == 333
    assert fields["ecef_x_m"] == pytest.approx(X) and fields["ecef_y_m"] == pytest.approx(Y)
    assert fields["lat"] == pytest.approx(reference["lat"], abs=1e-7)
    assert fields["lon"] == pytest.approx(reference["lon"], abs=1e-7)
    assert fields["height_m"] == pytest.approx(reference["height_m"], abs=.001)
    assert result["positions"][0]["kind"] == "reference_station_ARP"


def test_rtcm_1006_keeps_antenna_height_separate_from_arp(tmp_path):
    w = BitWriter().u(1006, 12).u(7, 12).u(0, 6).u(1, 1).u(0, 1).u(0, 1).u(1, 1)
    w.s(round(X * 1e4), 38).u(0, 2).s(round(Y * 1e4), 38).u(0, 2).s(round(Z * 1e4), 38).u(12345, 16)
    packet = rtcm_frame(w.bytes())
    fields = run(*write_recording(tmp_path, packet))["messages"][0]["fields"]
    assert fields["antenna_height_m"] == pytest.approx(1.2345)
    assert fields["height_m"] == pytest.approx(decode_rtcm(packet[3:-3])["height_m"], abs=.001)


@pytest.mark.parametrize("point", [(0, 0, 10), (90, 0, 15), (-90, 0, 20), (-33.8688, 151.2093, 58)])
def test_rtcm_coordinates_include_poles_and_southern_hemisphere(tmp_path, point):
    from test_data_stream import llh_to_ecef
    x, y, z = llh_to_ecef(*point)
    w = BitWriter().u(1005, 12).u(1, 12).u(0, 6).u(1, 1).u(0, 1).u(0, 1).u(1, 1)
    w.s(round(x * 1e4), 38).u(0, 2).s(round(y * 1e4), 38).u(0, 2).s(round(z * 1e4), 38)
    fields = run(*write_recording(tmp_path, rtcm_frame(w.bytes())))["messages"][0]["fields"]
    assert fields["lat"] == pytest.approx(point[0], abs=1e-7)
    assert fields["height_m"] == pytest.approx(point[2], abs=.001)


@pytest.mark.parametrize("packet", [msg_1005(), nmea(GGA), nav_pvt()])
def test_bad_checksum_never_publishes_coordinates(tmp_path, packet):
    broken = bytearray(packet)
    broken[10] ^= 1
    result = run(*write_recording(tmp_path, broken))
    assert result["counts"]["crc_ng"] == 1 and not result["positions"]
    assert "lat" not in result["messages"][0]["fields"]


@pytest.mark.parametrize("quality", [0, 6, 7, 8])
def test_nmea_non_fix_and_estimated_modes_are_not_trusted(tmp_path, quality):
    packet = nmea(GGA.replace(",4,12,", f",{quality},12,"))
    result = run(*write_recording(tmp_path, packet))
    assert result["counts"]["ok"] == 1 and not result["positions"]
    assert result["messages"][0]["fields"]["position_valid"] is False


@pytest.mark.parametrize("coords", ["3560.000,N,13945.600,E", "9100.000,N,13945.600,E", "3540.800,X,13945.600,E", "3540.800,N,18100.000,E"])
def test_invalid_nmea_coordinates_are_not_trusted(tmp_path, coords):
    result = run(*write_recording(tmp_path, nmea(GGA.replace("3540.800,N,13945.600,E", coords))))
    assert result["counts"]["ok"] == 1 and not result["positions"]


def test_rmc_reports_south_west_and_rejects_void_status(tmp_path):
    rmc = "GNRMC,120000,A,3345.000,S,07040.000,W,10.0,123.0,161226,,,A"
    result = run(*write_recording(tmp_path, nmea(rmc)))
    fields = result["messages"][0]["fields"]
    assert fields["lat"] == pytest.approx(-33.75) and fields["lon"] == pytest.approx(-70 - 40 / 60)
    assert fields["speed_m_s"] == pytest.approx(5.14444444444)
    result = run(*write_recording(tmp_path, nmea(rmc.replace(",A,3345", ",V,3345"))))
    assert not result["positions"]


@pytest.mark.parametrize("options", [dict(fix=0), dict(fix=1), dict(fix=5), dict(flags=0), dict(invalid_llh=True), dict(lat=91)])
def test_ubx_invalid_fix_and_invalid_llh_are_not_trusted(tmp_path, options):
    result = run(*write_recording(tmp_path, nav_pvt(**options)))
    assert result["counts"]["ok"] == 1 and not result["positions"]


def test_ubx_nav_pvt_coordinates_scaling_and_altitude_reference(tmp_path):
    fields = run(*write_recording(tmp_path, nav_pvt()))["messages"][0]["fields"]
    assert fields["lat"] == pytest.approx(35.68) and fields["lon"] == pytest.approx(139.76)
    assert fields["height_m"] == 75 and fields["height_msl_m"] == 40
    assert fields["h_accuracy_m"] == .5 and fields["satellites"] == 14
    assert fields["utc"] == "2026-12-16 12:35:19"


def test_posllh_needs_preceding_fix_status_at_the_same_epoch(tmp_path):
    result = run(*write_recording(tmp_path, posllh()))
    assert not result["positions"] and result["messages"][0]["fields"]["fix_valid"] is None
    status = ubx(1, 3, struct.pack("<IBBBBII", 10000, 3, 1, 0, 0, 0, 0))
    result = run(*write_recording(tmp_path, status + posllh(tow=11000)))
    assert len(result["positions"]) == 1
    result = run(*write_recording(tmp_path, status + posllh(tow=12000)))
    assert not result["positions"]
    result = run(*write_recording(tmp_path, posllh() + status))
    assert not result["positions"]  # Never borrow future status.


def test_missing_frame_breaks_a_gnss_message_instead_of_stitching(tmp_path):
    stream = b"\0" * 30 + msg_1005() + b"\0" * 100
    result = run(*write_recording(tmp_path, stream, skip_after=0))
    assert not result["positions"] and result["counts"]["incomplete"] >= 1


def test_shared_seq_jumps_do_not_break_a_gnss_message(tmp_path):
    result = run(*write_recording(tmp_path, b"\0" * 30 + msg_1005(), seq_step=11))
    assert len(result["positions"]) == 1 and result["segments"] == 1


@pytest.mark.parametrize("cause", ["voice", "parity", "csm", "user"])
def test_voice_untrusted_frames_and_sender_changes_break_continuity(tmp_path, cause):
    raw, edu = write_recording(tmp_path, b"\0" * 30 + nmea(GGA) + b"\0" * 72, sacch=dict(userCode=1))
    def patch(i, row):
        if cause == "voice" and i == 1: row["rich"]["M"] = 3
        if cause == "parity" and i == 1: row["rich"]["parityOK"] = False
        if cause == "csm": row["csm"] = "200000001" if i == 0 else "200000002"
        if cause == "user": row["sacch"]["userCode"] = 1 if i == 0 else 2
    patch_rows(edu, patch)
    assert not run(raw, edu)["positions"]


@pytest.mark.parametrize("mode", [1, 2])
def test_mixed_voice_data_uses_only_the_data_half(tmp_path, mode):
    packet = msg_1005()
    chunks = [packet[i:i + 18].ljust(18, b"\0") for i in range(0, len(packet), 18)]
    data = b"".join(chunk + bytes(18) if mode == 1 else bytes(18) + chunk for chunk in chunks)
    raw, edu = write_recording(tmp_path, data, mode=mode)
    result = run(raw, edu)
    assert len(result["positions"]) == 1 and result["data_bytes"] == 18 * len(chunks)


def test_malformed_json_and_raw_mismatch_do_not_fake_a_stream(tmp_path):
    raw, edu = write_recording(tmp_path, msg_1005())
    with edu.open("a") as stream: stream.write("broken JSON\n")
    assert "error" in run(raw, edu)
    raw, edu = write_recording(tmp_path, nmea(GGA))
    raw.write_bytes(raw.read_bytes() + bytes(36))
    assert run(raw, edu)["data_bytes"] == 0


def test_message_limit_is_explicit_and_cancellation_returns_no_partial_result(tmp_path):
    raw, edu = write_recording(tmp_path, msg_1005() * 5)
    result = run(raw, edu, gps_limit=2)
    assert result["truncated"] and len(result["messages"]) == 2
    assert run(raw, edu, gps_cancel_after=3) is None


def test_saved_dewhitened_frame_bits_work_without_a_raw_file(tmp_path):
    from test_keytool_anatomy_native import rich_bits
    raw, edu = write_recording(tmp_path, nmea(GGA))
    payload = raw.read_bytes()[52:]
    def patch(i, row):
        frame = payload[i * 36:(i + 1) * 36]
        bits = "0" * 20 + rich_bits(1, 0) + "0" * 60 + "".join(f"{b:08b}" for b in frame)
        row["frame_dw_hex"] = f"{int(bits, 2):096X}"
    patch_rows(edu, patch)
    assert len(run("", edu)["positions"]) == 1


def test_old_missing_loss_metadata_does_not_use_seq_as_a_gap(tmp_path):
    result = run(*write_recording(tmp_path, b"\0" * 30 + nmea(GGA), with_missed=False, seq_step=17))
    assert result["segments"] == 1 and len(result["positions"]) == 1


def test_posllh_cannot_borrow_fix_status_from_before_a_transport_gap(tmp_path):
    status = ubx(1, 3, struct.pack("<IBBBBII", 10000, 3, 1, 0, 0, 0, 0))
    raw, edu = write_recording(tmp_path, status.ljust(36, b"\0") + posllh())
    patch_rows(edu, lambda i, row: row.update(missed=1 if i else 0))
    result = run(raw, edu)
    assert result["counts"]["ok"] == 2 and not result["positions"]


def test_short_crc_valid_rtcm_is_not_a_valid_position(tmp_path):
    packet = rtcm_frame(BitWriter().u(1005, 12).u(1, 12).bytes())
    result = run(*write_recording(tmp_path, packet))
    assert result["counts"]["ok"] == 1 and not result["positions"]
    assert result["messages"][0]["fields"]["field_layout_ok"] is False


def test_zero_ecef_coordinates_are_not_a_location(tmp_path):
    w = BitWriter().u(1005, 12).u(1, 12).u(0, 6).u(1, 1).u(0, 1).u(0, 1).u(1, 1)
    w.s(0, 38).u(0, 2).s(0, 38).u(0, 2).s(0, 38)
    result = run(*write_recording(tmp_path, rtcm_frame(w.bytes())))
    assert result["counts"]["ok"] == 1 and not result["positions"]


def test_checked_sync_station_change_breaks_the_stream(tmp_path):
    raw, edu = write_recording(tmp_path, b"\0" * 30 + nmea(GGA))
    def patch(i, row):
        if i < 2:
            row["sync"] = [dict(csm="200000001" if i == 0 else "200000002", parityOK=True, crcOK=True, errors=0)]
    patch_rows(edu, patch)
    assert not run(raw, edu)["positions"]
