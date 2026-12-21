# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Build the standalone eye-pattern calculator; does not rebuild the RF DSP.

python tools/build_eye.py [--cc path/to/gcc]
"""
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
    parser.add_argument('--cc', type=Path)
    args = parser.parse_args()
    folder = Path(__file__).resolve().parents[1]/'core/rf/eye_native'
    source = folder/'eye.c'
    output = folder/('eye_pattern.dll' if os.name == 'nt' else 'libeye_pattern.so')
    candidates = [Path(sys.prefix)/'Library/mingw-w64/bin/gcc.exe',
                  Path.home()/'radioconda/Library/mingw-w64/bin/gcc.exe']
    compiler = str(args.cc) if args.cc else next((str(p) for p in candidates if p.is_file()), None)
    compiler = compiler or shutil.which('gcc') or shutil.which('cc')
    if compiler is None:
        raise SystemExit('C compiler not found; specify --cc')
    env = dict(os.environ)
    env['PATH'] = str(Path(compiler).resolve().parent)+os.pathsep+env.get('PATH', '')
    fd, stage = tempfile.mkstemp(prefix='eye-build-', suffix=output.suffix, dir=folder)
    os.close(fd)
    command = [compiler, '-std=c99', '-O3', '-Wall', '-Wextra', '-ffp-contract=off', '-shared',
               '-o', stage, str(source), '-lm']
    command += ['-static', '-static-libgcc'] if os.name == 'nt' else ['-fPIC']
    subprocess.run(command, env=env, check=True)
    os.replace(stage, output)
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    manifest = dict(command=command, compiler=subprocess.check_output([compiler, '--version'], env=env, text=True).splitlines()[0],
                    source_sha256=sha(source), dll_sha256=sha(output), abi=1)
    output.with_suffix('.build.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    print(output)


if __name__ == '__main__':
    main()
