# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Measure EDU preparation only, without rendering or opening an audio device."""
import argparse
import ctypes as ct
import hashlib
import json
from pathlib import Path
import statistics
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.audio import native_recording
from core.audio.offline_render import load_edu_rows, max_frames, available
from core.audio.recording_metadata import _metadata_library
from post_decode import read_raw


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw", type=Path)
    parser.add_argument("edu", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--baseline-name", help="Previous hash-named DLL in app/core/audio/native")
    parser.add_argument("--repeats", type=int, default=15)
    args = parser.parse_args()
    if args.repeats < 3:
        parser.error("--repeats must be at least 3")
    args.output_dir.mkdir(parents=True, exist_ok=False)
    _, frames, _, _ = read_raw(args.raw)
    count = len(frames)
    folder = Path(native_recording.__file__).with_name("native")
    manifest = json.loads((folder / "recording_metadata.json").read_text(encoding="utf-8"))
    mapping = native_recording.koeori_c.project_root() / native_recording.FOLDER / "interleave.bin"
    libraries = {"native": manifest["library"]}
    if args.baseline_name:
        libraries["baseline"] = args.baseline_name
    methods, hashes = {}, {}
    outputs = {name: args.output_dir / (name + ".bin") for name in ["python", *libraries]}

    def python():
        outputs["python"].unlink(missing_ok=True)
        rows = load_edu_rows(args.edu)
        native_recording.metadata_snapshot(outputs["python"], rows, count)
        return {"max_frames": max_frames(frames, rows), "available": available(rows)}

    methods["python"] = python
    for label, name in libraries.items():
        # Loader validates the filename and binary hash before opening it.
        if Path(name).name != name:
            raise ValueError("Baseline must be a DLL filename")
        hashes[label] = hashlib.sha256((folder / name).read_bytes()).hexdigest()
        library = _metadata_library(name, hashes[label])

        def native(library=library, label=label):
            n, bound, flags, error = ct.c_uint(), ct.c_uint64(), ct.c_uint(), ct.create_string_buffer(1024)
            result = library.recording_metadata_write(str(args.raw.resolve()), str(args.edu.resolve()),
                str(mapping.resolve()), str(outputs[label].resolve()), ct.byref(n), ct.byref(bound),
                ct.byref(flags), error, len(error))
            if result:
                raise RuntimeError(error.value.decode("utf-8", "replace"))
            assert n.value == count
            return {"max_frames": bound.value, "available": dict(soft_voice_fec=bool(flags.value & 1),
                flywheel_recovery=bool(flags.value & 2), pitch_plc=bool(flags.value & 4))}

        methods[label] = native
    expected = python()
    for method in methods.values():
        assert method() == expected
    samples = {name: [] for name in methods}
    names = list(methods)
    # Rotate order to reduce systematic cache/CPU-clock bias.
    for iteration in range(args.repeats + 2):
        offset = iteration % len(names)
        for name in names[offset:] + names[:offset]:
            started = time.perf_counter()
            assert methods[name]() == expected
            elapsed = (time.perf_counter() - started) * 1000
            if iteration >= 2:
                samples[name].append(elapsed)
    reference = outputs["python"].read_bytes()
    assert all(path.read_bytes() == reference for path in outputs.values())
    report = dict(scope="EDU parse + snapshot + UI summary; excludes synthesis, output and UI",
        frames=count, repeats=args.repeats, dll_sha256=hashes, exact_snapshot=True,
        timing_ms={name: dict(median=round(statistics.median(values), 3),
                             min=round(min(values), 3), samples=values) for name, values in samples.items()})
    (args.output_dir / "result.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({name: values["median"] for name, values in report["timing_ms"].items()}))


if __name__ == "__main__":
    main()
