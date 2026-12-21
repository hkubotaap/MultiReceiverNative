# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Read actual RAW/EDU recordings without guessing missing quality metadata."""
import json
from pathlib import Path
import re

from ralcwi_lab import load_raw, sha256
from .runtime import MAX_INDEX, ProtocolError, integer, validate_packet


def paired_edu_path(raw):
    raw = Path(raw)
    candidates = [raw.with_suffix(".jsonl")]
    if raw.parent.parent.name == "raw":
        candidates.insert(0, raw.parent.parent.parent/"edu"/raw.parent.name/(raw.stem+".jsonl"))
    return next((p for p in candidates if p.is_file()), None)


def read_recording(source, edu=None, max_seconds=600.):
    source = Path(source).resolve()
    if not 0 < max_seconds <= 3600:
        raise ProtocolError("Recording duration limit must be in 0..3600 seconds")
    raw_payloads, raw_metadata = None, None
    if source.suffix.lower() == ".t98raw":
        if source.stat().st_size > 52+36*int(max_seconds/.08):
            raise ProtocolError("RAW recording exceeds the duration limit")
        raw_payloads, raw_metadata = load_raw(source)
        edu = Path(edu).resolve() if edu else paired_edu_path(source)
        if edu is None:
            raise ProtocolError("Matching EDU with full frame bits is required for RAW quality and timing")
    elif source.suffix.lower() == ".jsonl":
        if edu is not None:
            raise ProtocolError("--edu is only used with a RAW input")
        edu = source
    else:
        raise ProtocolError("Expected a codec-marked .t98raw or a .jsonl EDU recording")
    requests = []
    index = -1
    leading_missed = None
    with Path(edu).open(encoding="utf-8-sig") as stream:
        for line_number, line in enumerate(iter(lambda: stream.readline(65537), ""), 1):
            if len(line) > 65536:
                raise ProtocolError(f"EDU line {line_number} exceeds the size limit")
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict) or row.get("type") != "frame" or row.get("F") != 1:
                raise ProtocolError(f"Expected an EDU traffic frame at line {line_number}")
            rich, sacch = row.get("rich", {}), row.get("sacch", {})
            if not isinstance(rich, dict) or not isinstance(sacch, dict):
                raise ProtocolError(f"Missing control metadata at EDU line {line_number}")
            value = row.get("frame_dw_hex")
            if not isinstance(value, str) or not re.fullmatch(r"[0-9a-fA-F]{96}", value):
                raise ProtocolError(f"EDU line {line_number} lacks full frame_dw_hex; enable frame-bit recording")
            payload_hex = value[24:]
            if raw_payloads is not None:
                n = len(requests)
                if n >= len(raw_payloads) or raw_payloads[n].tobytes().hex() != payload_hex.lower():
                    raise ProtocolError(f"RAW/EDU payload mismatch at packet {n}")
            missed = integer(row.get("missed"), "EDU missed", 0, MAX_INDEX)
            if not requests:
                index = 0  # first recorded packet is the explicit time origin
                leading_missed = missed
            else:
                index += missed+1
            if (index+1)*.08 > max_seconds:
                raise ProtocolError("EDU time span, including missed packets, exceeds the duration limit")
            quality = {"crc_ok": sacch.get("crcOK"), "parity_ok": rich.get("parityOK"),
                       "mode": rich.get("M"), "sacch": {"MsgType": sacch.get("msgType"), "CallStat": sacch.get("callStat")}}
            if "bitErrors" in sacch:
                quality["control_bit_errors"] = sacch["bitErrors"]
            request = {"op": "packet", "session_id": "recording", "codec": row.get("codec"),
                       "packet_index": index, "payload_hex": payload_hex, "quality": quality}
            validate_packet(request)
            requests.append(request)
    if not requests or (raw_payloads is not None and len(requests) != len(raw_payloads)):
        raise ProtocolError("Empty recording or RAW/EDU frame counts differ")
    return requests, {"source_path": str(source), "source_sha256": sha256(source),
        "edu_path": str(edu), "edu_sha256": sha256(edu), "raw_metadata": raw_metadata,
        "RAW_EDU_payloads_verified_equal": raw_payloads is not None,
        "packets": len(requests), "duration_seconds": (index+1)*.08,
        "timing_source": "per-channel missed counts; shared seq counter is not used",
        "time_origin": "first recorded packet", "missed_before_first_recorded_packet": leading_missed,
        "leading_missed_outside_recording_not_filled": True,
        "control_bit_error_counts_available": all("control_bit_errors" in r["quality"] for r in requests),
        "soft_values_available": False, "cross_demod_agreement_available": False}
