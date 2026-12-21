# Copyright (C) 2026 RALCWI test codec contributors
# SPDX-License-Identifier: GPL-3.0-only
# See LICENSE and NOTICE.md at the package root.

"""Build the ralcwi_v5L fork's C port: src/c/ralcwi.c -> _ralcwi_v5Lc.dll (or .so) in the package directory.

    python src/tools/build_c.py

Same compiler and flags as D:/ai/ralcwi/impl/tools/build_c.py (radioconda MinGW gcc on Windows). The DLL has its own
name so it can be loaded beside the original _ralcwic.dll; a DLL in use is renamed aside, not overwritten.
"""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

PKG = Path(__file__).resolve().parents[2]
SRC = PKG / "src" / "c" / "ralcwi.c"
OUT = PKG / ("_ralcwi_v5Lc.dll" if os.name == "nt" else "_ralcwi_v5Lc.so")


def main():
    env = dict(os.environ)
    for mingw in (Path(sys.prefix) / "Library" / "mingw-w64" / "bin", Path.home() / "radioconda" / "Library" / "mingw-w64" / "bin"):
        if os.name == "nt" and mingw.exists():
            env["PATH"] = str(mingw) + os.pathsep + env.get("PATH", "")
            break
    cc = shutil.which("gcc", path=env["PATH"]) or shutil.which("cc", path=env["PATH"])
    if not cc:
        sys.exit("no C compiler (gcc) found")
    tmp = OUT.with_name(OUT.stem + ".new" + OUT.suffix)
    cmd = [cc, "-std=c99", "-O3", "-Wall", "-Wextra", "-shared", "-o", str(tmp), str(SRC), "-lm"]
    if os.name == "nt":
        cmd[5:5] = ["-static", "-static-libgcc"]
    else:
        cmd.insert(5, "-fPIC")
    subprocess.run(cmd, check=True, env=env)
    if OUT.exists():
        try:
            OUT.unlink()
        except OSError:
            OUT.rename(OUT.with_name(f"{OUT.stem}.old-{time.strftime('%Y%m%d%H%M%S')}{OUT.suffix}"))
    tmp.replace(OUT)
    print(f"built {OUT}")


if __name__ == "__main__":
    main()
