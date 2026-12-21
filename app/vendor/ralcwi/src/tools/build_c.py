# Copyright (C) 2026 RALCWI test codec contributors
# SPDX-License-Identifier: GPL-3.0-only
# See LICENSE and NOTICE.md at the project root.

"""Build the C port: c/ralcwi.c -> ralcwi/_ralcwic.dll (or .so).

    python tools/build_c.py

Windows: uses gcc from radioconda's MinGW (its bin dir must be on PATH, otherwise cc1 crashes) when run
with radioconda's python, or any gcc on PATH. Elsewhere: cc/gcc on PATH.
A DLL loaded by a running program cannot be overwritten on Windows but can be renamed: the new library is
built beside it and swapped in, the old one is left as _ralcwic.old-*.dll (removed on a later build when free).
"""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SRC = ROOT/"c"/"ralcwi.c"
OUT = ROOT/"ralcwi"/("_ralcwic.dll" if os.name == "nt" else "_ralcwic.so")


def install(new, target):
    """Move ``new`` to ``target``; a target in use is renamed aside first. Stale renamed copies are removed."""
    for old in target.parent.glob(target.stem+".old-*"+target.suffix):
        try:
            old.unlink()
        except OSError:
            pass                                          # still loaded somewhere
    if target.exists():
        try:
            target.unlink()
        except OSError:
            target.rename(target.with_name(f"{target.stem}.old-{time.strftime('%Y%m%d%H%M%S')}{target.suffix}"))
    new.replace(target)


def main():
    env = dict(os.environ)
    candidates = [Path(sys.prefix)/"Library"/"mingw-w64"/"bin", Path.home()/"radioconda"/"Library"/"mingw-w64"/"bin"]
    for mingw in candidates:
        if os.name == "nt" and mingw.exists():
            env["PATH"] = str(mingw)+os.pathsep+env.get("PATH", "")
            break
    cc = shutil.which("gcc", path=env["PATH"]) or shutil.which("cc", path=env["PATH"])
    if not cc:
        sys.exit("no C compiler (gcc) found")
    tmp = OUT.with_name(OUT.stem+".new"+OUT.suffix)
    cmd = [cc, "-std=c99", "-O3", "-Wall", "-Wextra", "-shared", "-o", str(tmp), str(SRC), "-lm"]
    if os.name == "nt":
        cmd[5:5] = ["-static", "-static-libgcc"]
    else:
        cmd.insert(5, "-fPIC")
    subprocess.run(cmd, check=True, env=env)
    install(tmp, OUT)
    print(f"built {OUT}")


if __name__ == "__main__":
    main()
