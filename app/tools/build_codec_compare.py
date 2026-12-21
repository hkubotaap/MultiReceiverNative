# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Build optional comparison DLLs with MinGW; never changes the live codec.

Run from the distribution root. Sources are pinned by their current Git HEAD
and copied, including licenses, beside the DLLs. No download is done here.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "app/vendor/codec_compare"


def revision(path):
    return subprocess.check_output(["git", "-c", f"safe.directory={path.as_posix()}",
                                    "-C", str(path), "rev-parse", "HEAD"], text=True).strip()


def portable(command):
    """Record the command without local absolute paths (ROOT-relative, bare cc)."""
    out = [Path(command[0]).name]
    for arg in command[1:]:
        path = Path(arg)
        if not path.is_absolute():
            out.append(arg)
            continue
        try:
            out.append(path.resolve().relative_to(ROOT.resolve()).as_posix())
        except ValueError:
            out.append(path.name)
    return out


def build(cc, mbelib, neo, neo_build, opendmr, ambe2c):
    OUT.mkdir(parents=True, exist_ok=True)
    bridge = ROOT / "app/tools/codec_compare_bridge.c"
    specs = [
        ("mbelib", mbelib, "https://github.com/szechyjs/mbelib", [
            "-I", str(mbelib), *map(str, mbelib.glob("*.c"))]),
        ("mbelib-neo", neo, "https://github.com/arancormonk/mbelib-neo", [
            "-DCOMPARE_NEO", "-I", str(neo / "include"),
            "-L", str(neo_build), "-lmbe-neo"]),
        ("opendmr", opendmr, "https://github.com/MW0MWZ/OpenDMR", [
            "-DCOMPARE_OPENDMR", "-DMBE_STATIC", "-I", str(opendmr / "decoder"),
            *map(str, (opendmr / "decoder").glob("*.c"))]),
        ("ambe2-c", ambe2c, "https://github.com/tallcat4/ambe2-c", [
            "-DCOMPARE_AMBE2C", "-I", str(ambe2c / "decoder/include"), "-I", str(ambe2c / "decoder/src"),
            *map(str, (ambe2c / "decoder/src").glob("*.c"))]),
    ]
    manifest = {}
    for name, source, url, args in specs:
        destination = OUT / f"{name}.dll"
        command = [str(cc), "-O3", "-std=gnu11", "-shared", "-static-libgcc",
                   str(bridge), *args, "-lm", "-o", str(destination)]
        env = dict(os.environ)
        env["PATH"] = str(cc.parent) + os.pathsep + env.get("PATH", "")
        subprocess.run(command, check=True, env=env)
        # Retain complete upstream source (except Git internals/build outputs).
        shutil.copytree(source, OUT / "sources" / name, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns(".git", "build", "*.o", "*.obj"))
        manifest[name] = {"url": url, "commit": revision(source),
                          "sha256": hashlib.sha256(destination.read_bytes()).hexdigest(),
                          "command": portable(command)}
        print(f"Built {name}: {manifest[name]['commit']}", flush=True)
    shutil.copy2(neo_build / "libmbe-neo.dll", OUT)
    # This pinned neo build uses the MinGW runtime DLL.
    shutil.copy2(cc.parent / "libgcc_s_seh-1.dll", OUT)
    shutil.copy2(cc.parent / "libwinpthread-1.dll", OUT)
    pffft = neo_build / "_deps/mbelib_pffft-src"
    if pffft.is_dir():
        shutil.copytree(pffft, OUT / "sources/pffft", dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns(".git", "build", "*.o", "*.obj"))
    for name in ("gcc-libs", "winpthreads"):
        licenses = cc.parent.parent / "share/licenses" / name
        if licenses.is_dir():
            shutil.copytree(licenses, OUT / "licenses" / name, dirs_exist_ok=True)
    manifest["dependencies"] = {
        name: hashlib.sha256((OUT / name).read_bytes()).hexdigest()
        for name in ("libmbe-neo.dll", "libgcc_s_seh-1.dll", "libwinpthread-1.dll")}
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cc", type=Path, default=Path.home() / "radioconda/Library/mingw-w64/bin/gcc.exe")
    parser.add_argument("--mbelib", type=Path, default=ROOT / "diagnostics/codec_sources/mbelib")
    parser.add_argument("--neo", type=Path, default=ROOT / "diagnostics/voice_20261016/mbelib-neo")
    parser.add_argument("--neo-build", type=Path, default=ROOT / "diagnostics/voice_20261016/mbelib-build-mingw")
    parser.add_argument("--opendmr", type=Path, default=ROOT / "diagnostics/codec_sources/OpenDMR")
    parser.add_argument("--ambe2c", type=Path, default=ROOT / "diagnostics/codec_sources/ambe2-c")
    args = parser.parse_args()
    build(args.cc, args.mbelib, args.neo, args.neo_build, args.opendmr, args.ambe2c)
