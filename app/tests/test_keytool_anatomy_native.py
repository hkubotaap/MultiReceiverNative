# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Native frame anatomy: original bits, provenance and C decoding against Python."""
import json
from pathlib import Path
import random
import struct
import subprocess
import sys

import pytest

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
from core.protocol.pich import encode_coded_tch, decode_nonvoice_tch, decode_pich
from core.protocol.rich import decode_rich
from core.protocol.sacch import decode_sacch
from vendor.ambe2 import bitio

EXE = APP.parent / "native_ui/build/keytool_anatomy.exe"
pytestmark = pytest.mark.skipif(not EXE.exists(), reason="keytool_anatomy is not built")


def run(edu, raw="", **args):
    result = subprocess.run([str(EXE)], input=json.dumps(dict(edu=str(edu), raw=str(raw), **args)).encode(), capture_output=True, timeout=30)
    reply = json.loads(result.stdout)
    assert reply["ok"], reply
    return reply


def write_edu(tmp_path, frames, header=None):
    path = tmp_path / "capture.jsonl"
    rows = ([dict(type="header", **header)] if header else []) + frames
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8-sig")
    return path


def write_raw(tmp_path, frames, version=3, csm="200000001", codec=0):
    path = tmp_path / "capture.t98raw"
    header = struct.pack("<8sqqII", f"T98RAW0{version}".encode(), 351275000, 1700000000000, 4, 9)
    if version >= 2:
        header += csm.encode().ljust(16, b"\0")
    if version >= 3:
        header += bytes((2, codec, 0, 0))
    path.write_bytes(header + b"".join(frames))
    return path


def voice(**extra):
    return dict(F=1, rich=dict(F=1, M=3, parityOK=True), sacch=dict(crcOK=True, userCode=7), **extra)


def control(csm, crc=True, parity=True):
    return dict(F=0, rich=dict(F=0, M=3, parityOK=parity), pich=dict(csm=csm, crcOK=crc))


def test_never_borrows_csm_from_future_or_unchecked_control(tmp_path):
    edu = write_edu(tmp_path, [voice(), control("200000001"), voice(), control("200000002", crc=False), voice(), control("2A0000001"), voice()])
    frames = run(edu)["frames"]
    assert [f["csm"] for f in frames] == ["", "200000001", "200000001", "200000001", "200000001", "200000001", "200000001"]
    assert frames[2]["csm_frame"] == 1
    assert frames[3]["recorded"]["pich"]["csm"] == "200000002"


@pytest.mark.parametrize("version", [1, 2, 3])
def test_raw_header_context_and_exact_tch_bits(tmp_path, version):
    payload = bytes(range(36))
    edu = write_edu(tmp_path, [voice()])
    raw = write_raw(tmp_path, [payload], version=version)
    reply = run(edu, raw)
    assert reply["aligned"]
    frame = reply["frames"][0]
    assert frame["csm"] == ("" if version == 1 else "200000001")
    assert frame["sections"][3]["bits"] == "".join(f"{b:08b}" for b in payload[:18])
    assert "raw" in frame["sections"][3]["source"]
    assert frame["whole_bits"][:96] == "?" * 96
    assert all(not section["received_bits"] for section in frame["sections"])


def test_mismatched_raw_frames_are_never_assigned(tmp_path):
    edu = write_edu(tmp_path, [voice(), voice()])
    raw = write_raw(tmp_path, [bytes(36)])
    reply = run(edu, raw)
    assert not reply["aligned"] and reply["warnings"]
    assert all(not f["sections"][3]["bits"] for f in reply["frames"])


def test_malformed_lines_disable_raw_alignment_without_losing_other_frames(tmp_path):
    edu = write_edu(tmp_path, [voice()])
    with edu.open("a") as stream:
        stream.write("not JSON\n")
    raw = write_raw(tmp_path, [bytes(36)])
    reply = run(edu, raw)
    assert reply["count"] == 1 and reply["malformed"] == 1 and not reply["aligned"]


def test_partial_raw_tail_disables_alignment(tmp_path):
    edu = write_edu(tmp_path, [voice()])
    raw = write_raw(tmp_path, [bytes(36)])
    with raw.open("ab") as stream:
        stream.write(b"x")
    assert not run(edu, raw)["aligned"]


def test_original_and_dewhitened_bits_remain_distinct(tmp_path):
    rx, dw = "AB" * 48, "CD" * 48
    row = voice(frame_rx_hex=rx, frame_dw_hex=dw)
    reply = run(write_edu(tmp_path, [row]))["frames"][0]
    bits = f"{int(dw, 16):0384b}"
    received = f"{int(rx, 16):0384b}"
    assert reply["whole_bits"] == bits and reply["received_bits"] == received
    for section, (first, length) in zip(reply["sections"], [(0, 20), (20, 16), (36, 60), (96, 144), (240, 144)]):
        assert section["bits"] == bits[first:first + length]
        assert section["received_bits"] == received[first:first + length]


def test_saved_sections_take_precedence_and_rx_only_supplies_sw(tmp_path):
    row = voice(frame_dw_hex="0" * 96, rich_bits="1" * 16)
    other = voice(frame_rx_hex="F" * 96)
    frames = run(write_edu(tmp_path, [row, other]))["frames"]
    assert frames[0]["sections"][1]["bits"] == "1" * 16
    assert frames[1]["sections"][0]["bits"] == "1" * 20
    assert all(not s["bits"] for s in frames[1]["sections"][1:])


def test_original_field_names_normalize_without_inventing_missing_values(tmp_path):
    row = dict(F=1, rich=dict(Parity_OK=True, M=3), sacch=dict(CRC_OK=False, UserCode=12, BitErrors=4))
    frame = run(write_edu(tmp_path, [row]))["frames"][0]
    assert frame["recorded"]["sacch"]["userCode"] == 12
    assert "makerCode" not in frame["recorded"]["sacch"]
    assert not frame["sections"][2]["bits"] and "decoded" not in frame["sections"][2]


@pytest.mark.parametrize("seed", range(5))
def test_rich_and_sacch_hard_decoding_matches_python(tmp_path, seed):
    rng = random.Random(seed)
    rich = "".join(rng.choice("01") for _ in range(16))
    sacch = "".join(rng.choice("01") for _ in range(60))
    sections = run(write_edu(tmp_path, [voice(rich_bits=rich, sacch_bits=sacch)]))["frames"][0]["sections"]
    have = sections[1]["decoded"]
    want = decode_rich(rich)
    for key, value in want.items():
        assert have[{"Parity_OK": "parityOK", "Parity": "parity"}.get(key, key)] == value
    have, want = sections[2]["decoded"], decode_sacch(sacch)
    for key, value in want.items():
        canonical = {"CRC_OK": "crcOK", "MsgType": "msgType", "CallStat": "callStat", "UserCode": "userCode", "MakerCode": "makerCode", "BitErrors": "bitErrors", "CRC_Recv": "crcRecv", "CRC_Calc": "crcCalc"}.get(key, key)
        assert have[canonical] == value


@pytest.mark.parametrize("mode", [0, 1, 2, 4])
def test_nonvoice_tch_payload_and_crc_match_python(tmp_path, mode):
    message = "".join(f"{n:08b}" for n in range(10))
    bits = encode_coded_tch(message)
    row = dict(F=1, rich=dict(F=1, M=mode, parityOK=True), tch1_bits=bits, tch2_bits=bits)
    sections = run(write_edu(tmp_path, [row]))["frames"][0]["sections"]
    region = 4 if mode == 2 else 3
    have, want = sections[region]["decoded"], decode_nonvoice_tch(bits)
    assert have["payload_hex"] == want["data"].hex().upper()
    assert have["crcOK"] == want["CRC_OK"] and have["bitErrors"] == want["BitErrors"]


def test_pich_decoding_and_unchecked_allocation(tmp_path):
    message = "".join(f"{int(c):04b}" for c in "200100002") + "0" * 44
    bits = encode_coded_tch(message)
    row = dict(F=0, rich=dict(F=0, M=3, parityOK=True), tch1_bits=bits)
    have = run(write_edu(tmp_path, [row]))["frames"][0]["sections"][3]["decoded"]
    assert have["csm"] == "200100002" and have["crcOK"] and have["decimal_csm"]
    assert have["bitErrors"] == decode_pich(bits)["BitErrors"]
    row["rich"]["parityOK"] = False
    section = run(write_edu(tmp_path, [row]))["frames"][0]["sections"][3]
    assert "decoded" not in section and "不明" in section["allocation"]


def test_voice_fec_matches_python_and_ralcwi_is_never_decoded_as_ambe(tmp_path):
    payload = random.Random(9).randbytes(18)
    bits = "".join(f"{byte:08b}" for byte in payload)
    have = run(write_edu(tmp_path, [voice(tch1_bits=bits)]))["frames"][0]["sections"][3]["decoded"]
    for n, block in enumerate(have["blocks"]):
        reference = bitio.fec_decode(bitio.dibit36_to_c(payload[n * 9:(n + 1) * 9]))
        assert (block["e0"], block["e1"], block["failure"]) == (reference.e0, reference.e1, reference.failure)
        assert len(block["info49"]) == 49
    section = run(write_edu(tmp_path, [voice(tch1_bits=bits, codec="ralcwi")]))["frames"][0]["sections"][3]
    assert "decoded" not in section and "RALCWI" in section["allocation"]


def test_missing_file_returns_a_useful_error(tmp_path):
    reply = subprocess.run([str(EXE)], input=json.dumps(dict(edu=str(tmp_path / "missing.jsonl"))).encode(), capture_output=True)
    result = json.loads(reply.stdout)
    assert not result["ok"] and "開けません" in result["error"]


def rich_bits(f, mode, parity=True):
    bits = [f, 0, 0, *map(int, f"{mode:03b}"), 0]
    bits.append((sum(bits) % 2) ^ (not parity))
    return "".join("10" if bit else "00" for bit in bits)


def test_allocation_uses_redecoded_rich_and_never_an_unchecked_candidate(tmp_path):
    tch = encode_coded_tch("0" * 80)
    row = voice(rich_bits=rich_bits(1, 4), tch1_bits=tch)
    frame = run(write_edu(tmp_path, [row]))["frames"][0]
    assert frame["sections"][3]["decoded"]["type"] == "DATA"
    assert frame["recorded"]["rich"]["M"] == 3
    row["rich_bits"] = rich_bits(1, 4, parity=False)
    section = run(write_edu(tmp_path, [row]))["frames"][0]["sections"][3]
    assert "decoded" not in section and "不明" in section["allocation"]


def test_field_bit_positions_and_missing_values_are_explicit(tmp_path):
    frame = run(write_edu(tmp_path, [voice(rich_bits=rich_bits(1, 3))]))["frames"][0]
    rich, sacch = frame["sections"][1:3]
    assert [(f["offset"], f["length"]) for f in rich["fields"]] == [(0, 2), (2, 2), (4, 2), (6, 6), (12, 2), (14, 2)]
    assert [(f["offset"], f["length"]) for f in sacch["fields"]] == [(0, 1), (1, 2), (3, 5), (8, 2), (10, 9), (19, 7)]
    assert sacch["fields"][4]["bits"] == "000000111"  # Recorded UC, explicitly a reconstruction.
    assert sacch["fields"][5]["bits"] == "?" * 7 and sacch["fields"][5]["value"] is None
    assert not sacch["bits"]


@pytest.mark.parametrize("malformed", [None, 42, [], "broken"])
def test_malformed_section_metadata_does_not_crash(tmp_path, malformed):
    reply = run(write_edu(tmp_path, [dict(F=1, rich=malformed, sacch=malformed, pich=malformed)]))
    frame = reply["frames"][0]
    assert frame["csm"] == "" and all(not s["bits"] for s in frame["sections"])


def test_non_t98_voice_codec_is_not_sent_to_ambe_fec(tmp_path):
    frame = run(write_edu(tmp_path, [voice(tch1_bits="0" * 144, codec="tokuder")]))["frames"][0]
    assert "decoded" not in frame["sections"][3]


def test_data_with_errors_matches_python_candidate_not_a_claimed_payload(tmp_path):
    rng = random.Random(77)
    bits = list(encode_coded_tch("01" * 40))
    for n in rng.sample(range(144), 25):
        bits[n] = "0" if bits[n] == "1" else "1"
    bits = "".join(bits)
    row = dict(F=1, rich=dict(F=1, M=4, parityOK=True), tch1_bits=bits)
    decoded = run(write_edu(tmp_path, [row]))["frames"][0]["sections"][3]["decoded"]
    want = decode_nonvoice_tch(bits)
    assert decoded["crcOK"] == want["CRC_OK"]
    assert decoded["payload_hex"] == want["data"].hex().upper()


def data_frame(first=b"ABCDEFGHIJ", second=b"0123456789", mode=4, parity=True):
    row = dict(F=1, rich=dict(F=1, M=mode, parityOK=parity))
    if first is not None:
        row["tch1_bits"] = encode_coded_tch("".join(f"{b:08b}" for b in first))
    if second is not None:
        row["tch2_bits"] = encode_coded_tch("".join(f"{b:08b}" for b in second))
    return row


def summary_for(tmp_path, frames, **args):
    return run(write_edu(tmp_path, frames), summary=True, indices=[], **args)["summary"]


def test_overview_groups_identical_data_and_links_every_occurrence(tmp_path):
    summary = summary_for(tmp_path, [data_frame(), voice(), data_frame(), data_frame(first=b"XXXXXXXXXX")])
    assert summary["total"] == 4 and summary["data_frames"] == 3
    assert summary["kinds"]["VOICE"] == 1 and summary["kinds"]["DATA"] == 3
    assert summary["data_checked"] == summary["data_passed"] == 6
    assert summary["data_failed"] == summary["data_unavailable"] == 0
    groups = {(g["region"], g["payload_hex"]): g for g in summary["payloads"]}
    first = groups[(3, b"ABCDEFGHIJ".hex().upper())]
    assert first["frames"] == [0, 2] and first["count"] == 2 and (first["first"], first["last"]) == (0, 2)
    assert groups[(4, b"0123456789".hex().upper())]["frames"] == [0, 2, 3]
    assert groups[(-1, b"ABCDEFGHIJ0123456789".hex().upper())]["frames"] == [0, 2]
    assert sum(summary["kinds"].values()) == summary["total"]


def test_overview_never_joins_halves_from_different_frames(tmp_path):
    summary = summary_for(tmp_path, [data_frame(mode=1), data_frame(mode=2)])
    assert summary["data_checked"] == 2
    assert summary["kinds"]["VOICE+DATA"] == 2
    assert {p["region"] for p in summary["payloads"]} == {3, 4}
    assert all(len(p["payload_hex"]) == 20 for p in summary["payloads"])


def test_overview_excludes_control_and_untrusted_allocation(tmp_path):
    control_row = data_frame()
    control_row["F"] = control_row["rich"]["F"] = 0
    summary = summary_for(tmp_path, [control_row, data_frame(parity=False), voice()])
    assert summary["data_checked"] == 0 and not summary["payloads"]
    assert summary["kinds"]["CTRL"] == summary["kinds"]["UNKNOWN"] == summary["kinds"]["VOICE"] == 1
    assert summary["recorded_checks"]["SACCH"] == dict(passed=1, failed=0, unknown=2)


def test_overview_does_not_promote_bad_crc_candidates(tmp_path):
    row = data_frame()
    row["tch2_bits"] = "1" * 144
    assert not decode_nonvoice_tch(row["tch2_bits"])["CRC_OK"]
    summary = summary_for(tmp_path, [row])
    assert summary["data_checked"] == 2 and summary["data_failed"] == 1 and summary["data_passed"] == 1
    assert len(summary["payloads"]) == 1 and summary["payloads"][0]["region"] == 3


def test_overview_reports_missing_bits_and_preserves_unknown_checks(tmp_path):
    summary = summary_for(tmp_path, [data_frame(first=None, second=None), dict(F=1)])
    assert summary["data_unavailable"] == 2 and summary["data_checked"] == 0
    assert summary["received_frames"] == 0 and all(count == 0 for count in summary["bit_coverage"].values())
    assert summary["recorded_checks"]["PICH"] == dict(passed=0, failed=0, unknown=2)


def test_overview_prioritizes_saved_rich_and_reports_classification_difference(tmp_path):
    row = data_frame()
    row["rich"]["M"] = 3
    row["rich_bits"] = rich_bits(1, 4)
    summary = summary_for(tmp_path, [row])
    assert summary["kinds"]["DATA"] == 1 and summary["role_mismatches"] == 1
    assert summary["data_passed"] == 2 and summary["bit_coverage"]["RICH"] == 1


def test_overview_is_empty_for_an_empty_recording(tmp_path):
    summary = summary_for(tmp_path, [])
    assert summary["total"] == 0 and summary["payloads"] == []
    assert sum(summary["kinds"].values()) == 0


@pytest.mark.parametrize("after", [0, 1, 3])
def test_cancelled_overview_never_returns_a_partial_tally(tmp_path, after):
    summary = summary_for(tmp_path, [data_frame() for _ in range(5)], summary_cancel_after=after)
    assert summary is None


@pytest.mark.parametrize("evidence", [dict(parityOK=False, errors=0), dict(parityOK=True, errors=-1), dict(parityOK=True, errors="broken")])
def test_bad_sync_evidence_does_not_replace_station_context(tmp_path, evidence):
    frames = [control("200000001"), voice(sync=[dict(csm="200000002", crcOK=True, **evidence)])]
    assert run(write_edu(tmp_path, frames))["frames"][1]["csm"] == "200000001"
