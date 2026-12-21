# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""JSONL process API and explicit offline pitch previews of RAW/EDU recordings."""
import argparse
import base64
from datetime import datetime
import json
from pathlib import Path
import sys
import uuid
import wave

from decoder_lab.output import new_output_directory
from ralcwi_lab import sha256
from .recordings import read_recording
from .runtime import DEFAULT_MATRIX, DEFAULT_PROFILE, ExternalDecoder, ProtocolError


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ProtocolError("Duplicate JSON key")
        result[key] = value
    return result


def reject_constant(value):
    raise ProtocolError(f"Non-finite JSON value: {value}")


def serve(runtime, reader, writer, max_line_bytes=65536):
    """One request/reply per UTF-8 line. Bad input does not advance a session."""
    while True:
        line = reader.readline(max_line_bytes+1)
        if not line:
            return
        try:
            if len(line) > max_line_bytes:
                while line and not line.endswith(b"\n"):
                    line = reader.readline(max_line_bytes+1)
                raise ProtocolError("Request line is too large")
            request = json.loads(line.decode("utf-8"), object_pairs_hook=unique_pairs, parse_constant=reject_constant)
            response = runtime.handle(request)
        except (ValueError, TypeError, KeyError, UnicodeError) as error:
            response = {"ok": False, "error": str(error), "compatible_speech_decoder": False}
        writer.write(json.dumps(response, ensure_ascii=True, allow_nan=False)+"\n")
        writer.flush()


def decode_recording(runtime, source, out, edu=None, max_seconds=600.):
    requests, provenance = read_recording(source, edu, max_seconds)
    folder = new_output_directory(out)
    runtime.handle({"op": "open", "session_id": "recording"})
    partial = folder/"APPROX_pitch_preview.partial.wav"
    pcm_file = wave.open(str(partial), "wb") if runtime.preview else None
    if pcm_file:
        pcm_file.setparams((1, 2, 44100, 0, "NONE", "not compressed"))
    cursor = 0

    def save_audio(audio):
        nonlocal cursor
        if audio is None or pcm_file is None:
            return None
        start = audio["start_sample"]
        if start < cursor:
            raise ProtocolError("Audio packet output is out of order")
        gap = start-cursor
        while gap:
            count = min(gap, 44100)
            pcm_file.writeframesraw(bytes(count*2))
            gap -= count
        raw = base64.b64decode(audio["pcm"], validate=True)
        if len(raw) != audio["sample_count"]*2:
            raise ProtocolError("PCM payload size mismatch")
        pcm_file.writeframesraw(raw)
        cursor = start+audio["sample_count"]
        return {key: value for key, value in audio.items() if key != "pcm"}

    try:
        with (folder/"packets.jsonl").open("x", encoding="utf-8") as stream:
            for request in requests:
                response = runtime.handle(request)
                response["audio"] = save_audio(response["audio"])
                stream.write(json.dumps(response, allow_nan=False)+"\n")
            closing = runtime.handle({"op": "close", "session_id": "recording"})
            closing["audio"] = save_audio(closing["audio"])
            stream.write(json.dumps(closing, allow_nan=False)+"\n")
    finally:
        if pcm_file:
            pcm_file.close()
    rendered = closing["statistics"]["preview_rendered_frames"]
    audio_name = None
    if pcm_file and rendered:
        audio_name = "APPROX_pitch_preview.wav"
        partial.rename(folder/audio_name)
    elif pcm_file:
        partial.unlink()  # this run's temporary, explicitly approximate file
    report = {"schema": "ralcwi-external-recording-v1", "capabilities": runtime.capabilities(),
        "provenance": provenance, "statistics": closing["statistics"],
        "audio_file": audio_name, "audio_time_preserved": True,
        "no_audio_file_reason": None if audio_name else "parameters_only" if not runtime.preview else "no_renderable_frames",
        "reference_WAV_or_MP3_read_at_inference": False, "source_payloads_modified": False,
        "receiver_integration_enabled": False, "radio_or_playback_commands_sent": False,
        "compatible_speech_decoder": False}
    report["output_sha256"] = {p.name: sha256(p) for p in folder.iterdir() if p.is_file()}
    (folder/"run.json").write_text(json.dumps(report, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("stdio", "decode", "capabilities"):
        command = commands.add_parser(name)
        command.add_argument("--matrix", type=Path, default=DEFAULT_MATRIX)
        command.add_argument("--profile", type=Path, default=DEFAULT_PROFILE)
        command.add_argument("--pitch-preview", action="store_true", help="Explicit approximate voiced, flat-envelope PCM")
        command.add_argument("--level-dbfs", type=float, default=-30.)
        command.add_argument("--min-good-packets", type=int, default=3, help="Consecutive accepted packets before preview PCM")
        if name == "decode":
            command.add_argument("source", type=Path)
            command.add_argument("--edu", type=Path)
            command.add_argument("--out", type=Path)
            command.add_argument("--max-seconds", type=float, default=600.)
    args = parser.parse_args(argv)
    try:
        runtime = ExternalDecoder.from_files(args.matrix, args.profile, pitch_preview=args.pitch_preview,
            level_dbfs=args.level_dbfs, min_good_packets=args.min_good_packets)
        if args.command == "stdio":
            serve(runtime, sys.stdin.buffer, sys.stdout)
        elif args.command == "capabilities":
            print(json.dumps(runtime.capabilities(), allow_nan=False))
        else:
            folder = args.out or Path(__file__).resolve().parents[1]/"results/external_decoder_runs"/(
                datetime.now().strftime("%Y%m%d_%H%M%S_")+uuid.uuid4().hex[:8])
            report = decode_recording(runtime, args.source, folder, args.edu, args.max_seconds)
            print(json.dumps({"out": str(folder.resolve()), "audio_file": report["audio_file"],
                **report["statistics"], "compatible_speech_decoder": False}, allow_nan=False))
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"RALCWI external decoder: {error}", file=sys.stderr)
        return 2
    return 0
