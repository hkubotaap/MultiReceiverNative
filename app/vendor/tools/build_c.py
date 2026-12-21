# Copyright (C) 2026 AMBE+2 PC reference codec contributors
# SPDX-License-Identifier: GPL-3.0-only
# See LICENSE and NOTICE.md at the project root.

"""Build the merged C port: _ambe2cshelf / _ambe2phaseshelf (.dll or .so).

    python tools/build_c.py            # regenerates c/ambe2_tables.h first

Windows: uses gcc from radioconda's MinGW (its bin dir must be on PATH, otherwise
cc1 crashes), or any gcc on PATH. Elsewhere: cc/gcc on PATH.
"""
import os
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SRC = ROOT / "c" / "ambe2.c"
OUT = ROOT / "ambe2" / ("_ambe2cshelf.dll" if os.name == "nt" else "_ambe2cshelf.so")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cc", type=Path, help="C compiler (e.g. radioconda MinGW gcc.exe)")
    parser.add_argument("--variant", choices=("reference", "phase", "all"), default="reference")
    args = parser.parse_args()
    subprocess.run([sys.executable, str(HERE / "gen_c_tables.py")], check=True)
    env = dict(os.environ)
    mingw = Path(sys.prefix) / "Library" / "mingw-w64" / "bin"
    if os.name == "nt" and mingw.exists():
        env["PATH"] = str(mingw) + os.pathsep + env.get("PATH", "")
    if args.cc:
        env["PATH"] = str(args.cc.resolve().parent) + os.pathsep + env.get("PATH", "")
    cc = str(args.cc) if args.cc else shutil.which("gcc", path=env["PATH"]) or shutil.which("cc", path=env["PATH"])
    if not cc:
        sys.exit("no C compiler (gcc) found")
    for variant in (("reference", "phase") if args.variant == "all" else (args.variant,)):
        output = OUT if variant == "reference" else OUT.with_name("_ambe2phaseshelf" + OUT.suffix)
        cmd = [cc, "-std=c99", "-O2", "-Wall", "-Wextra", "-shared", "-o", str(output), str(SRC), "-lm"]
        if variant == "phase":
            cmd.insert(1, "-DAMBE2_EXPERIMENTAL_PHASE=1")
        if os.name == "nt":
            cmd += ["-static", "-static-libgcc"]
        else:
            cmd += ["-fPIC"]
        subprocess.run(cmd, check=True, env=env)
        manifest = {"variant": variant, "command": cmd,
                    "compiler": subprocess.check_output([cc, "--version"], env=env, text=True).splitlines()[0],
                    "dll_sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
                    "sources_sha256": {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
                                       for p in (SRC, SRC.with_suffix(".h"), SRC.with_name("ambe2_tables.h"))}}
        output.with_suffix(".build.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        print(f"built {output}")


if __name__ == "__main__":
    main()
