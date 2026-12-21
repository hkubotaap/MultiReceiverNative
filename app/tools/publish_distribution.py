# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Refresh selected vocoders, publish the canonical runtime tree, and verify hashes.

No configuration or received data is copied. --plan prepares a reviewable file
manifest without writing to the destination; the identical command without
--plan performs the update. New worker codecs must declare their bundle hook.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import importlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'app'))
EXCLUDED = {'__pycache__', '.git', '.pytest_cache', '.mypy_cache', '.ruff_cache', 'node_modules'}


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def tree(folder):
    for current, directories, files in os.walk(folder):
        directories[:] = sorted(name for name in directories if name not in EXCLUDED
                                and not (Path(current) / name).is_symlink()
                                and not (Path(current) / name).is_junction())
        for name in sorted(files):
            if not name.endswith(('.pyc', '.pyo', '.log')):
                yield Path(current) / name


def inside(root, relative):
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError(f'Path escapes destination: {relative}')
    return path


def copy_changed(source, target, expected=None):
    expected = expected or digest(source)
    if target.is_file() and target.stat().st_size == source.stat().st_size and digest(target) == expected:
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + '.publishing')
    shutil.copyfile(source, temporary)
    if digest(temporary) != expected:
        raise RuntimeError(f'Copy verification failed: {target}')
    os.replace(temporary, target)
    return True


@contextmanager
def project_sources(ambe, ralcwi):
    overrides = {'AMBE_AI_ROOT': str(ambe), 'RALCWI_AI_ROOT': str(ralcwi)}
    before = {key: os.environ.get(key) for key in overrides}
    os.environ.update(overrides)
    try:
        yield
    finally:
        for key, value in before.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def collect_vocoders(ambe, ralcwi):
    from core.analysis.codec_comparison import _WORKER_MODULES
    from core.audio import neural_ralcwi
    roots = {'ambe_ai': ambe.resolve(), 'ralcwi_ai': ralcwi.resolve()}
    files = {name: set() for name in roots}
    with project_sources(ambe, ralcwi):
        for name in sorted(set(_WORKER_MODULES.values())):
            module = importlib.import_module('core.analysis.' + name)
            if not hasattr(module, 'PACKAGE_NAME') or not callable(getattr(module, 'bundle_files', None)):
                raise ValueError(f'{name}: add PACKAGE_NAME and bundle_files before publishing this vocoder')
            required = module.bundle_files()
            if module.PACKAGE_NAME is not None:
                if module.PACKAGE_NAME not in files:
                    raise ValueError(f'Unknown vocoder package: {module.PACKAGE_NAME}')
                files[module.PACKAGE_NAME].update(Path(path).resolve() for path in required)
        files['ralcwi_ai'].update(Path(path).resolve() for path in neural_ralcwi.bundle_files())
    for name, root in roots.items():
        runtime = root / ('research/table_free_decoder' if name == 'ambe_ai' else 'ralcwi_ai')
        if not runtime.is_dir():
            raise FileNotFoundError(runtime)
        files[name].update(path.resolve() for path in tree(runtime)
                           if path.suffix.lower() in {'.py', '.dll', '.pyd', '.c', '.h'})
        for title in ('LICENSE', 'NOTICE.md', 'README.md', 'VOCODER_HANDOFF.md', 'NCD_STREAM.md',
                      'NCD_LUT_CPU.md', 'NCD_LUT_RALCWI.md', 'HANDOFF_RADIO_VOCODER.md'):
            if (root / title).is_file():
                files[name].add(root / title)
        if (root / 'licenses').is_dir():
            files[name].update(tree(root / 'licenses'))
        for path in files[name]:
            if not path.is_relative_to(root) or not path.is_file():
                raise ValueError(f'Missing or external dependency in {name}: {path}')
    return roots, files


def refresh_vocoders(ambe, ralcwi):
    roots, groups = collect_vocoders(ambe, ralcwi)
    manifest = {'schema': 1, 'packages': {}, 'files': {}}
    for name, files in groups.items():
        manifest['packages'][name] = {'root': name, 'files': len(files)}
        for source in sorted(files):
            relative = Path(name) / source.relative_to(roots[name])
            target = inside(ROOT / 'vocoders', relative)
            sha = digest(source)
            copy_changed(source, target, sha)
            manifest['files'][relative.as_posix()] = {'sha256': sha, 'bytes': source.stat().st_size}
    destination = ROOT / 'vocoders' / 'manifest.json'
    destination.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    return manifest


TOKUDER_MODEL = 'tokuder48_causal_v1'
TOKUDER_NOTICE = """# TOKUDER（STD-T99）デコーダー

`{model}.tkw` は、tokuder-neurodec（https://github.com/tallcat4/tokuder-neurodec、GPL-3.0-or-later）の
学習済みモデル `models/{model}.pt` の重みを、`app/tools/export_tokuder_weights.py` で書き出したものです
（`native_ui/src/tokuder_core.c` が読みます）。`{model}.json` は元のモデルの構成と評価値、`LICENSE` は元のライセンスです。

- 元のコードと重みはGPL-3.0-or-laterです。Cで実装し直した `tokuder_core.c` も、これに従います。
- 学習データにはJVS・JSUTを含みます（元のREADMEの注記を参照）。再配布の可否は利用者が確認してください。
- 重みを書き出し直すには、PyTorchのあるPythonで `app/tools/export_tokuder_weights.py` を実行します。
"""


def refresh_tokuder(source):
    """vocoders/tokuder: the C decoder's weights (exported from the model when missing or older), the model's
    description, its licence and a notice. ``source`` is the tokuder-neurodec folder; without it the snapshot
    already here is kept."""
    folder = ROOT / 'vocoders' / 'tokuder'
    folder.mkdir(parents=True, exist_ok=True)
    weights = folder / (TOKUDER_MODEL + '.tkw')
    model = source / 'models' / (TOKUDER_MODEL + '.pt')
    if model.is_file():
        if not weights.is_file() or weights.stat().st_mtime < model.stat().st_mtime:
            exporter = ROOT / 'app' / 'tools' / 'export_tokuder_weights.py'
            subprocess.run([sys.executable, '-B', str(exporter), str(model), str(weights)], check=True)
    elif not weights.is_file():
        raise FileNotFoundError(f'TOKUDER weights: {weights} (or the model under {source})')
    for name, target in (('LICENSE', 'LICENSE'), (f'models/{TOKUDER_MODEL}.json', TOKUDER_MODEL + '.json')):
        if (source / name).is_file():
            copy_changed(source / name, folder / target)
    (folder / 'NOTICE.md').write_text(TOKUDER_NOTICE.format(model=TOKUDER_MODEL), encoding='utf-8')
    return {path.name for path in tree(folder)}


def tokuder_files():
    """The published files of vocoders/tokuder (relative path in the installation -> source)."""
    folder = ROOT / 'vocoders' / 'tokuder'
    return {'vocoders/tokuder/' + source.relative_to(folder).as_posix(): source for source in tree(folder)}         if folder.is_dir() else {}


def release_files():
    files = {}
    for folder in ('app', 'native_ui/design', 'native_ui/data'):
        for source in tree(ROOT / folder):
            relative = source.relative_to(ROOT)
            if relative.parts[:2] == ('app', 'tests'):
                continue
            files[relative.as_posix()] = source
    # Python's headers, static libraries, SDK docs and conda build metadata are
    # development assets. Keep all interpreter/package data and runtime DLLs.
    for source in (ROOT / 'python').iterdir():
        if source.is_file():
            files[source.relative_to(ROOT).as_posix()] = source
    for folder in ('DLLs', 'Lib', 'Library/bin', 'Library/plugins'):
        for source in tree(ROOT / 'python' / folder):
            files[source.relative_to(ROOT).as_posix()] = source
    for folder in (ROOT / 'python/Library/lib').glob('t*'):
        if folder.is_dir() and folder.name.startswith(('tcl', 'tk')):
            for source in tree(folder):
                files[source.relative_to(ROOT).as_posix()] = source
    for source in tree(ROOT / 'research/ralcwi'):
        relative = source.relative_to(ROOT)
        if 'results' not in relative.parts and source.suffix.lower() in {'.py', '.npz', '.json', '.dll', '.c', '.h', '.md'}:
            files[relative.as_posix()] = source
    for source in tree(ROOT / 'installer/assets'):
        files[source.relative_to(ROOT / 'installer/assets').as_posix()] = source
    for name in ('README.md', 'DCR_Receiver.bat', 'DCR_Receiver_cpp_controller.bat', 'DCR_Receiver_demo.bat', 'DCR_Replay.bat', 'RALCWI_Preview.bat'):
        files[name] = ROOT / name
    # An open development UI may keep the previous executable locked.
    for name in ('multireceiver_native.exe', 'build.json'):
        pending = ROOT / 'native_ui/bin/pending' / name
        files['native_ui/bin/' + name] = pending if pending.is_file() else ROOT / 'native_ui/bin' / name
    if (ROOT / 'native_ui/bin/controller_native.exe').is_file():   # the C++ controller (DCR_Receiver_cpp_controller.bat starts the window with it)
        files['native_ui/bin/controller_native.exe'] = ROOT / 'native_ui/bin/controller_native.exe'
    for name in ('radio_bench_native.exe',):
        pending = ROOT / 'native_ui/bin/pending' / name
        current = ROOT / 'native_ui/bin' / name
        if pending.is_file() or current.is_file():
            files['native_ui/bin/' + name] = pending if pending.is_file() else current
    for source in (ROOT / 'native_ui/bin').glob('*.dll'):
        files['native_ui/bin/' + source.name] = source
    manifest_path = ROOT / 'vocoders/manifest.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    files['vocoders/manifest.json'] = manifest_path
    files['vocoders/README.md'] = ROOT / 'vocoders/README.md'
    for relative in manifest['files']:
        files['vocoders/' + relative] = inside(ROOT / 'vocoders', relative)
    files.update(tokuder_files())   # TOKUDER's weights and licence: not an AMBE / RALCWI worker package
    return files


def verify(destination, manifest):
    def check(item):
        relative, expected = item
        target = inside(destination, relative)
        if not target.is_file() or target.stat().st_size != expected['bytes'] or digest(target) != expected['sha256']:
            return relative
        return None
    with ThreadPoolExecutor(max_workers=4) as pool:
        return [relative for relative in pool.map(check, manifest['files'].items()) if relative is not None]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--destination', type=Path, default=Path('D:/STD-T98_grport_win'))
    parser.add_argument('--ambe-source', type=Path, default=ROOT.parent / 'ambe_ai')
    parser.add_argument('--ralcwi-source', type=Path, default=ROOT.parent / 'RALCWI_AI')
    parser.add_argument('--tokuder-source', type=Path, default=ROOT.parent / 'tokuder-neurodec')
    parser.add_argument('--plan', action='store_true')
    parser.add_argument('--verify', action='store_true', help='Verify installed files against its release manifest')
    parser.add_argument('--no-refresh', action='store_true', help='Use the already frozen local vocoder snapshot')
    args = parser.parse_args()
    destination = args.destination.resolve()
    if args.verify:
        manifest = json.loads((destination / 'distribution_manifest.json').read_text(encoding='utf-8'))
        mismatches = verify(destination, manifest)
        print(json.dumps({'verified': not mismatches, 'mismatches': mismatches}, ensure_ascii=True))
        return int(bool(mismatches))
    if destination == ROOT or destination.is_relative_to(ROOT) or destination.parent == destination:
        raise ValueError('Publish to a separate installation directory')
    if not args.no_refresh:
        refresh_vocoders(args.ambe_source, args.ralcwi_source)
        refresh_tokuder(args.tokuder_source)
    sources = release_files()
    manifest = {'schema': 1, 'files': {}}
    def record(item):
        relative, source = item
        return relative, {'sha256': digest(source), 'bytes': source.stat().st_size}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for index, (relative, record_value) in enumerate(pool.map(record, sorted(sources.items())), 1):
            manifest['files'][relative] = record_value
            if index % 2000 == 0:
                print(json.dumps({'hashed': index, 'total': len(sources)}), flush=True)
    plan_path = ROOT / 'diagnostics/distribution/package_plan.json'
    plan_path.parent.mkdir(parents=True, exist_ok=True)
    plan_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    total = sum(entry['bytes'] for entry in manifest['files'].values())
    print(json.dumps({'files': len(sources), 'bytes': total, 'destination': str(destination),
                      'plan': str(plan_path), 'plan_only': args.plan}), flush=True)
    if args.plan:
        return 0
    def publish(item):
        relative, source = item
        return copy_changed(source, inside(destination, relative), manifest['files'][relative]['sha256'])
    changed = 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        for index, was_changed in enumerate(pool.map(publish, sorted(sources.items())), 1):
            changed += was_changed
            if index % 2000 == 0:
                print(json.dumps({'checked': index, 'changed': changed}), flush=True)
    if verify(destination, manifest):
        raise RuntimeError('Published tree differs from the prepared source manifest')
    temporary = destination / 'distribution_manifest.json.publishing'
    temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(temporary, destination / 'distribution_manifest.json')
    print(json.dumps({'published': True, 'changed': changed, 'verified_files': len(sources)}), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
