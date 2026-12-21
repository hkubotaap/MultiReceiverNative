# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import importlib.util
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.audio import vocoder_paths

SOURCE = Path(__file__).resolve().parents[1] / 'tools/publish_distribution.py'
SPEC = importlib.util.spec_from_file_location('receiver_publisher', SOURCE)
publisher = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(publisher)


def test_bundled_paths_follow_relocation_and_explicit_overrides_win(tmp_path, monkeypatch):
    monkeypatch.setattr(vocoder_paths, 'DISTRIBUTION', tmp_path / 'moved receiver')
    monkeypatch.delenv('AMBE_AI_ROOT', raising=False)
    root = vocoder_paths.DISTRIBUTION / 'vocoders/ambe_ai'
    root.mkdir(parents=True)
    assert vocoder_paths.project_root('ambe_ai', 'AMBE_AI_ROOT', 'ambe_ai') == root.resolve()
    monkeypatch.setenv('AMBE_AI_ROOT', str(tmp_path / 'explicit'))
    assert vocoder_paths.project_root('ambe_ai', 'AMBE_AI_ROOT', 'ambe_ai') == (tmp_path / 'explicit').resolve()


def test_hash_publish_and_verify_preserve_user_data(tmp_path):
    source = tmp_path / 'source'
    source.write_bytes(b'new version')
    target = tmp_path / 'installation'
    (target / 'data').mkdir(parents=True)
    user_data = target / 'data/recording.raw'
    user_data.write_bytes(b'keep recording')
    sha = publisher.digest(source)
    assert publisher.copy_changed(source, target / 'app/engine.py', sha)
    assert not publisher.copy_changed(source, target / 'app/engine.py', sha)
    manifest = {'files': {'app/engine.py': {'sha256': sha, 'bytes': source.stat().st_size}}}
    assert publisher.verify(target, manifest) == []
    (target / 'app/engine.py').write_bytes(b'old version')
    assert publisher.verify(target, manifest) == ['app/engine.py']
    assert user_data.read_bytes() == b'keep recording'


def test_bundle_paths_cannot_escape_the_installation(tmp_path):
    with pytest.raises(ValueError, match='escapes'):
        publisher.inside(tmp_path, '../outside')


def test_installed_copy_can_verify_itself_without_being_allowed_to_publish_to_itself(tmp_path, monkeypatch):
    (tmp_path / 'distribution_manifest.json').write_text(json.dumps({'files': {}}))
    monkeypatch.setattr(publisher, 'ROOT', tmp_path)
    monkeypatch.setattr(publisher.sys, 'argv', ['publisher', '--destination', str(tmp_path), '--verify'])
    assert publisher.main() == 0
    monkeypatch.setattr(publisher.sys, 'argv', ['publisher', '--destination', str(tmp_path)])
    with pytest.raises(ValueError, match='separate'):
        publisher.main()


def test_new_worker_without_bundle_declaration_fails_before_publishing(tmp_path, monkeypatch):
    from core.analysis import codec_comparison
    monkeypatch.setattr(codec_comparison, '_WORKER_MODULES', {'new': 'new_worker'})
    monkeypatch.setattr(publisher.importlib, 'import_module', lambda name: SimpleNamespace())
    monkeypatch.setenv('AMBE_AI_ROOT', 'original')
    with pytest.raises(ValueError, match='bundle_files'):
        publisher.collect_vocoders(tmp_path / 'ambe', tmp_path / 'ralcwi')
    assert os.environ['AMBE_AI_ROOT'] == 'original'


def test_release_tree_copies_new_app_files_automatically_and_omits_private_data(tmp_path, monkeypatch):
    monkeypatch.setattr(publisher, 'ROOT', tmp_path)
    for name in ('app/new_engine.py', 'app/tests/test_private.py', 'app/__pycache__/cache.pyc',
                 'python/python.exe', 'python/include/header.h', 'python/Lib/new_package/data.json',
                 'native_ui/bin/multireceiver_native.exe', 'native_ui/bin/build.json',
                 'vocoders/manifest.json', 'vocoders/README.md', 'config/settings.json', 'data/call.wav'):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{}' if name.endswith('.json') else 'test')
    (tmp_path / 'vocoders/manifest.json').write_text(json.dumps({'files': {}}))
    files = publisher.release_files()
    assert 'app/new_engine.py' in files and 'python/Lib/new_package/data.json' in files
    assert all(name not in files for name in ('app/tests/test_private.py', 'app/__pycache__/cache.pyc',
                                             'python/include/header.h', 'config/settings.json', 'data/call.wav'))


def test_tokuder_weights_and_licence_are_published(tmp_path, monkeypatch):
    """vocoders/tokuder (the C decoder's weights, the licence and a notice) goes into the installation."""
    root = tmp_path / 'receiver'
    folder = root / 'vocoders/tokuder'
    folder.mkdir(parents=True)
    (folder / 'tokuder48_causal_v1.tkw').write_bytes(b'TKW1weights')
    source = tmp_path / 'tokuder-neurodec'
    (source / 'models').mkdir(parents=True)
    (source / 'LICENSE').write_text('GNU GENERAL PUBLIC LICENSE', encoding='utf-8')
    (source / 'models/tokuder48_causal_v1.json').write_text('{"name": "tokuder48_causal_v1"}', encoding='utf-8')
    monkeypatch.setattr(publisher, 'ROOT', root)
    kept = publisher.refresh_tokuder(source)                      # no .pt: the snapshot here is kept, the rest is copied
    assert kept == {'tokuder48_causal_v1.tkw', 'LICENSE', 'tokuder48_causal_v1.json', 'NOTICE.md'}
    assert 'GPL-3.0' in (folder / 'NOTICE.md').read_text(encoding='utf-8')
    files = publisher.tokuder_files()
    assert set(files) == {'vocoders/tokuder/' + name for name in kept}
    assert files['vocoders/tokuder/tokuder48_causal_v1.tkw'].read_bytes() == b'TKW1weights'
    (folder / 'tokuder48_causal_v1.tkw').unlink()
    with pytest.raises(FileNotFoundError):
        publisher.refresh_tokuder(tmp_path / 'nowhere')           # neither weights nor a model: say so


def test_tokuder_export_runs_when_the_weights_are_missing(tmp_path, monkeypatch):
    root = tmp_path / 'receiver'
    (root / 'app/tools').mkdir(parents=True)
    (root / 'app/tools/export_tokuder_weights.py').write_text(
        'import sys, pathlib\npathlib.Path(sys.argv[2]).write_bytes(b"exported from " + pathlib.Path(sys.argv[1]).read_bytes())\n',
        encoding='utf-8')
    source = tmp_path / 'tokuder-neurodec'
    (source / 'models').mkdir(parents=True)
    (source / 'models/tokuder48_causal_v1.pt').write_bytes(b"model")
    monkeypatch.setattr(publisher, 'ROOT', root)
    publisher.refresh_tokuder(source)
    assert (root / 'vocoders/tokuder/tokuder48_causal_v1.tkw').read_bytes() == b'exported from model'
