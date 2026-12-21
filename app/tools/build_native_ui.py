# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Build the isolated native replay GUI using installed MSVC, Ninja and SDK.

Vendored Dear ImGui sources are hash-checked before compiling. No installation
or receiver launch is performed. Python is only needed by this build tool.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import re
import tempfile
import argparse

ROOT = Path(__file__).resolve().parents[2]


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', action='store_true', help='Build into bin/pending; activate on the next launch')
    args = parser.parse_args()
    native = ROOT / 'native_ui'
    destination = native / 'bin' / 'pending' if args.stage else native / 'bin'
    vendor = native / 'vendor/imgui'
    manifest = json.loads((vendor / 'UPSTREAM.json').read_text(encoding='utf-8'))
    json_vendor = native / 'vendor/json'
    json_manifest = json.loads((json_vendor / 'UPSTREAM.json').read_text(encoding='utf-8'))
    for relative, expected in json_manifest['files'].items():
        if hashlib.sha256((json_vendor / relative).read_bytes()).hexdigest() != expected:
            raise SystemExit(f'Vendored JSON source hash mismatch: {relative}')
    design = json.loads((native / 'design/manifest.json').read_text(encoding='utf-8'))
    if hashlib.sha256((native / 'src/legacy_design.hpp').read_bytes()).hexdigest() != design['header_sha256']:
        raise SystemExit('Generated legacy layout differs from its reference manifest')
    for relative, expected in design['files'].items():
        if hashlib.sha256((native / 'design' / relative).read_bytes()).hexdigest() != expected:
            raise SystemExit(f'Legacy design asset mismatch: {relative}')
    # design['sources'] records the Qt files the assets were exported from (STD-T98_grport_win); they are not
    # part of this distribution, so the exported assets above are the reference here.
    for relative, expected in manifest['files'].items():
        if hashlib.sha256((vendor / relative).read_bytes()).hexdigest() != expected:
            raise SystemExit(f'Vendored source hash mismatch: {relative}')
    finder = Path(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')) / 'Microsoft Visual Studio/Installer/vswhere.exe'
    instances = json.loads(subprocess.check_output([str(finder), '-latest', '-products', '*', '-requires', 'Microsoft.VisualStudio.Component.VC.Tools.x86.x64', '-format', 'json', '-utf8'], encoding='utf-8'))
    if not instances:
        raise SystemExit('MSVC C++ build tools not found')
    developer = Path(instances[0]['installationPath']) / 'Common7/Tools/VsDevCmd.bat'
    # Only the trusted installed tool path enters cmd; never print its env.
    output = subprocess.check_output(f'cmd.exe /d /s /c ""{developer}" -arch=x64 -host_arch=x64 >nul && set"', text=True)
    env = dict(os.environ)
    for line in output.splitlines():
        key, sep, value = line.partition('=')
        if sep and key:
            env[key.upper()] = value
    env['VSLANG'] = '1033'
    cmake = shutil.which('cmake')
    ninja = shutil.which('ninja')
    if not cmake or not ninja:
        raise SystemExit('CMake and Ninja are required')
    compiler = shutil.which('cl.exe', path=env.get('PATH'))
    if not compiler:
        raise SystemExit('MSVC developer environment did not expose cl.exe')
    build = native / 'build'
    if not build.resolve().is_relative_to(native.resolve()):
        raise SystemExit('Build directory resolves outside the native UI project')
    build.mkdir(exist_ok=True)
    # Some CMake/MSVC locale combinations decode /showIncludes incorrectly,
    # producing zero header dependencies and unsafe stale class layouts.
    with tempfile.TemporaryDirectory(prefix='include-probe-', dir=build) as probe:
        source = Path(probe) / 'probe.cpp'
        source.write_text('#include <stddef.h>\nint probe(){return 0;}\n', encoding='ascii')
        raw = subprocess.check_output([compiler, '/nologo', '/c', '/showIncludes', '/utf-8',
                                       str(source), '/Fo' + str(Path(probe) / 'probe.obj')], env=env, cwd=probe)
        try:
            output = raw.decode('utf-8')
        except UnicodeDecodeError:
            output = raw.decode('mbcs')
        prefix = None
        for line in output.splitlines():
            match = re.search(r'[A-Za-z]:[\\/].*stddef\.h', line)
            if match:
                prefix = line[:match.start()].rstrip() + ' '
                break
        if prefix is None:
            raise SystemExit('Cannot determine MSVC include dependency prefix')
    rules = build / 'CMakeFiles/rules.ninja'
    # CMake writes a localized prefix in the ANSI code page (cp932 on Japanese MSVC), not UTF-8.
    expected = 'msvc_deps_prefix = ' + prefix.rstrip()
    clean = rules.exists() and not any(expected.encode(codec) in rules.read_bytes() for codec in ('utf-8', 'mbcs'))
    python_sdk = Path(sys.base_prefix)
    if not (python_sdk/'include/Python.h').is_file() or not (python_sdk/'libs/python3.lib').is_file():
        python_sdk = Path(subprocess.check_output(['py','-3.12','-c','import sys; print(sys.base_prefix)'],text=True).strip())
    if not (python_sdk/'include/Python.h').is_file() or not (python_sdk/'libs/python3.lib').is_file():
        raise SystemExit('CPython SDK headers and stable import library are required')
    subprocess.run([cmake, '-S', str(native), '-B', str(build), '-G', 'Ninja', '-DCMAKE_BUILD_TYPE=Release',
                    f'-DCMAKE_CXX_COMPILER={compiler}', f'-DCMAKE_MAKE_PROGRAM={ninja}',
                    f'-DT98_RUNTIME_OUTPUT_DIRECTORY={destination.as_posix()}',
                    f'-DT98_SHOWINCLUDES_PREFIX={prefix}', f'-DT98_PYTHON_ROOT={python_sdk.as_posix()}'], env=env, check=True)
    command = [cmake, '--build', str(build), '--parallel', '2']
    if clean:
        command.append('--clean-first')
    result = subprocess.run(command, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace')
    (build / 'build.log').write_text(result.stdout, encoding='utf-8')
    lines = [line for line in result.stdout.splitlines() if 'including file:' not in line and 'インクルード ファイル:' not in line]
    print('\n'.join(lines[-35:] if result.returncode else lines[-5:]))
    result.check_returncode()
    dependencies = subprocess.check_output([ninja, '-C', str(build), '-t', 'deps'], env=env).decode('utf-8')
    if not re.search(r'multireceiver_native\.dir/src/main\.cpp\.obj: #deps [1-9]', dependencies):
        raise SystemExit('Native main.cpp header dependency tracking is missing')
    subprocess.run([str(Path(cmake).with_name('ctest.exe')), '--test-dir', str(build), '--output-on-failure'], env=env, check=True)
    # Side-by-side names allow a new audio build while the running library owns
    # the old DLL. Existing processes keep their current module until closed.
    audio_source = build / 'library_audio.dll'
    audio_hash = hashlib.sha256(audio_source.read_bytes()).hexdigest()
    audio_folder = ROOT / 'app/core/audio/native'
    audio_folder.mkdir(parents=True, exist_ok=True)
    audio_name = 'library_audio_' + audio_hash[:16] + '.dll'
    audio_target = audio_folder / audio_name
    if not audio_target.exists():
        shutil.copy2(audio_source, audio_target)
    if hashlib.sha256(audio_target.read_bytes()).hexdigest() != audio_hash:
        raise RuntimeError('Native library audio installation hash mismatch')
    audio_manifest = dict(abi=1, library=audio_name, sha256=audio_hash,
                          source_sha256=hashlib.sha256((native / 'src/library_audio.c').read_bytes()).hexdigest())
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=audio_folder,
                                     prefix='library_audio-', suffix='.json', delete=False) as temporary:
        json.dump(audio_manifest, temporary, indent=2)
    os.replace(temporary.name, audio_folder / 'library_audio.json')
    metadata_source = build / 'recording_metadata.dll'
    metadata_hash = hashlib.sha256(metadata_source.read_bytes()).hexdigest()
    metadata_name = 'recording_metadata_' + metadata_hash[:16] + '.dll'
    metadata_target = audio_folder / metadata_name
    if not metadata_target.exists():
        shutil.copy2(metadata_source, metadata_target)
    if hashlib.sha256(metadata_target.read_bytes()).hexdigest() != metadata_hash:
        raise RuntimeError('Native recording metadata installation hash mismatch')
    metadata_manifest = dict(version=1, library=metadata_name, sha256=metadata_hash)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=audio_folder,
                                     prefix='recording-metadata-', suffix='.json', delete=False) as temporary:
        json.dump(metadata_manifest, temporary, indent=2)
    os.replace(temporary.name, audio_folder / 'recording_metadata.json')
    decode_source = build / 'library_decode.dll'
    decode_hash = hashlib.sha256(decode_source.read_bytes()).hexdigest()
    decode_name = 'library_decode_' + decode_hash[:16] + '.dll'
    decode_target = audio_folder / decode_name
    if not decode_target.exists():
        shutil.copy2(decode_source, decode_target)
    if hashlib.sha256(decode_target.read_bytes()).hexdigest() != decode_hash:
        raise RuntimeError('Native library decoder installation hash mismatch')
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=audio_folder,
                                     prefix='library-decode-', suffix='.json', delete=False) as temporary:
        json.dump(dict(abi=1, library=decode_name, sha256=decode_hash), temporary, indent=2)
    os.replace(temporary.name, audio_folder / 'library_decode.json')
    dsp_source = build / 'listening_dsp.dll'
    dsp_hash = hashlib.sha256(dsp_source.read_bytes()).hexdigest()
    dsp_name = 'listening_dsp_' + dsp_hash[:16] + '.dll'
    dsp_target = audio_folder / dsp_name
    if not dsp_target.exists():
        shutil.copy2(dsp_source, dsp_target)
    if hashlib.sha256(dsp_target.read_bytes()).hexdigest() != dsp_hash:
        raise RuntimeError('Native listening DSP installation hash mismatch')
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=audio_folder,
                                     prefix='listening-dsp-', suffix='.json', delete=False) as temporary:
        json.dump(dict(abi=1, library=dsp_name, sha256=dsp_hash), temporary, indent=2)
    os.replace(temporary.name, audio_folder / 'listening_dsp.json')
    post_source = build / 'library_postprocess.dll'
    post_hash = hashlib.sha256(post_source.read_bytes()).hexdigest()
    post_name = 'library_postprocess_' + post_hash[:16] + '.dll'
    post_target = audio_folder / post_name
    if not post_target.exists():
        shutil.copy2(post_source, post_target)
    if hashlib.sha256(post_target.read_bytes()).hexdigest() != post_hash:
        raise RuntimeError('Native recording postprocess installation hash mismatch')
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=audio_folder,
                                     prefix='library-postprocess-', suffix='.json', delete=False) as temporary:
        json.dump(dict(abi=1, library=post_name, sha256=post_hash), temporary, indent=2)
    os.replace(temporary.name, audio_folder / 'library_postprocess.json')
    io_source = build / 'recording_io.dll'
    io_hash = hashlib.sha256(io_source.read_bytes()).hexdigest()
    io_name = 'recording_io_' + io_hash[:16] + '.dll'
    io_target = audio_folder / io_name
    if not io_target.exists():
        shutil.copy2(io_source, io_target)
    if hashlib.sha256(io_target.read_bytes()).hexdigest() != io_hash:
        raise RuntimeError('Native recording I/O installation hash mismatch')
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=audio_folder,
                                     prefix='recording-io-', suffix='.json', delete=False) as temporary:
        json.dump(dict(abi=1, library=io_name, sha256=io_hash), temporary, indent=2)
    os.replace(temporary.name, audio_folder / 'recording_io.json')
    framing_source = build / 'ipc_framing.dll'
    framing_hash = hashlib.sha256(framing_source.read_bytes()).hexdigest()
    framing_name = 'ipc_framing_' + framing_hash[:16] + '.dll'
    framing_target = audio_folder / framing_name
    if not framing_target.exists():
        shutil.copy2(framing_source, framing_target)
    if hashlib.sha256(framing_target.read_bytes()).hexdigest() != framing_hash:
        raise RuntimeError('Native IPC framing installation hash mismatch')
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=audio_folder,
                                     prefix='ipc-framing-', suffix='.json', delete=False) as temporary:
        json.dump(dict(abi=1, library=framing_name, sha256=framing_hash), temporary, indent=2)
    os.replace(temporary.name, audio_folder / 'ipc_framing.json')
    service_source = build / 'native_service.dll'
    service_hash = hashlib.sha256(service_source.read_bytes()).hexdigest()
    service_name = 'native_service_' + service_hash[:16] + '.dll'
    service_target = audio_folder / service_name
    if not service_target.exists():
        shutil.copy2(service_source, service_target)
    if hashlib.sha256(service_target.read_bytes()).hexdigest() != service_hash:
        raise RuntimeError('Native service installation hash mismatch')
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=audio_folder,
                                     prefix='native-service-', suffix='.json', delete=False) as temporary:
        json.dump(dict(abi=1, library=service_name, sha256=service_hash), temporary, indent=2)
    os.replace(temporary.name, audio_folder / 'native_service.json')
    json_source = build / 'receiver_json.pyd'
    json_hash = hashlib.sha256(json_source.read_bytes()).hexdigest()
    json_name = 'receiver_json_' + json_hash[:16] + '.pyd'
    json_target = audio_folder / json_name
    if not json_target.exists():
        shutil.copy2(json_source, json_target)
    if hashlib.sha256(json_target.read_bytes()).hexdigest() != json_hash:
        raise RuntimeError('Native JSON installation hash mismatch')
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=audio_folder,
                                     prefix='receiver-json-', suffix='.json', delete=False) as temporary:
        json.dump(dict(abi=1, library=json_name, sha256=json_hash), temporary, indent=2)
    os.replace(temporary.name, audio_folder / 'receiver_json.json')
    executable = destination / 'multireceiver_native.exe'
    report = dict(imgui_tag=manifest['tag'], imgui_commit=manifest['commit'],
                  executable_sha256=hashlib.sha256(executable.read_bytes()).hexdigest(),
                  compiler=instances[0]['displayName'], build_type='Release', runtime='static MSVC')
    (destination / 'build.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(executable)


if __name__ == '__main__':
    main()
