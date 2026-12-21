# SPDX-License-Identifier: MIT; see ../core/crypto/native/LICENSE.
"""Build the standalone C privacy engine: python tools/build_secret.py [--cc gcc]."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cc", type=Path)
    args = parser.parse_args()
    folder = Path(__file__).resolve().parents[1] / "core/crypto/native"
    output = folder / ("t98_secret.dll" if os.name == "nt" else "libt98_secret.so")
    candidates = [Path(sys.prefix) / "Library/mingw-w64/bin/gcc.exe",
                  Path.home() / "radioconda/Library/mingw-w64/bin/gcc.exe"]
    compiler = str(args.cc) if args.cc else next((str(p) for p in candidates if p.is_file()), None)
    compiler = compiler or shutil.which("gcc") or shutil.which("cc")
    if compiler is None:
        raise SystemExit("C compiler not found; specify --cc")
    env = dict(os.environ)
    env["PATH"] = str(Path(compiler).resolve().parent) + os.pathsep + env.get("PATH", "")
    fd, stage = tempfile.mkstemp(prefix="secret-build-", suffix=output.suffix, dir=folder)
    os.close(fd)
    command = [compiler, "-std=c99", "-O3", "-Wall", "-Wextra", "-Werror", "-shared",
               "-o", stage, str(folder / "secret.c"), "-lm"]
    command += ["-static", "-static-libgcc"] if os.name == "nt" else ["-fPIC"]
    try:
        subprocess.run(command, env=env, check=True)
        os.replace(stage, output)
    finally:
        if os.path.exists(stage):
            os.unlink(stage)
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    manifest = dict(abi=1, command=command,
                    compiler=subprocess.check_output([compiler, "--version"], env=env, text=True).splitlines()[0],
                    sources_sha256={p.name: sha(p) for p in (folder / "secret.c", folder / "secret.h")},
                    dll_sha256=sha(output))
    output.with_suffix(".build.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()
