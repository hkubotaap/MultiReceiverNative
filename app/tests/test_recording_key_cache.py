# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import json
from pathlib import Path

import pytest

from core.crypto.secret_key import pack_secret_key
from core.secret.recording_keys import RecordingKeyCache as NativeOrReference, ReferenceRecordingKeyCache


@pytest.fixture(params=["default", "reference"])
def RecordingKeyCache(request):
    """Every test runs on the cache the receiver uses (C when installed) and on the Python reference."""
    return NativeOrReference if request.param == "default" else ReferenceRecordingKeyCache


def stamp(path):
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


@pytest.mark.parametrize("key", [301, pack_secret_key(10, 12345)])
@pytest.mark.parametrize("uc", [0, 511, None])
def test_cache_survives_restart_and_requires_exact_recording_and_scope(RecordingKeyCache, tmp_path, key, uc):
    raw = tmp_path / "raw" / "capture.t98raw"
    raw.parent.mkdir()
    raw.write_bytes(bytes(100))
    other = raw.with_name("other.t98raw")
    other.write_bytes(raw.read_bytes())
    cache_path = tmp_path / "recording_keys.json"
    cache = RecordingKeyCache(cache_path)
    before = stamp(raw)
    assert cache.remember(raw, 351050000, uc, key, before)
    restarted = RecordingKeyCache(cache_path)
    assert restarted.lookup(raw, 351050000, uc, before) == key
    assert restarted.lookup(other, 351050000, uc, stamp(other)) == 0
    assert restarted.lookup(raw, 351056250, uc, before) == 0
    assert restarted.lookup(raw, 351050000, 1, before) == 0
    raw.write_bytes(bytes(136))
    assert restarted.lookup(raw, 351050000, uc, before) == 0
    assert restarted.lookup(raw, 351050000, uc, stamp(raw)) == 0
    assert not restarted.remember(raw, 351050000, uc, key, before)


def test_cache_remains_portable_when_library_is_copied(RecordingKeyCache, tmp_path):
    import shutil
    original = tmp_path / "first"
    original.mkdir()
    raw = original / "capture.t98raw"
    raw.write_bytes(bytes(100))
    cache = RecordingKeyCache(original / "recording_keys.json")
    assert cache.remember(raw, 351050000, 0, 301, stamp(raw))
    copied = tmp_path / "copied"
    shutil.copytree(original, copied)
    assert RecordingKeyCache(copied / "recording_keys.json").lookup(
        copied / raw.name, 351050000, 0, stamp(copied / raw.name)) == 301


def test_corrupt_cache_and_invalid_cached_keys_are_ignored(RecordingKeyCache, tmp_path):
    raw = tmp_path / "capture.t98raw"
    raw.write_bytes(bytes(100))
    path = tmp_path / "recording_keys.json"
    for corrupt in ("{bad", "[]", '{"version": 2, "records": {}}'):
        path.write_text(corrupt, encoding="utf-8")
        assert RecordingKeyCache(path).lookup(raw, 351050000, 0, stamp(raw)) == 0
    cache = RecordingKeyCache(path)
    assert cache.remember(raw, 351050000, 0, 301, stamp(raw))
    data = json.loads(path.read_text(encoding="utf-8"))
    next(iter(data["records"].values()))["key"] = "16-12345"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert RecordingKeyCache(path).lookup(raw, 351050000, 0, stamp(raw)) == 0


def test_failed_cache_write_keeps_previous_file_and_memory(RecordingKeyCache, tmp_path):
    raw = tmp_path / "capture.t98raw"
    raw.write_bytes(bytes(100))
    path = tmp_path / "recording_keys.json"
    cache = RecordingKeyCache(path)
    assert cache.remember(raw, 351050000, 0, 301, stamp(raw))
    before = path.read_bytes()
    with open(path, "rb"):   # held without delete sharing: Windows refuses the replace
        assert not cache.remember(raw, 351050000, 0, 302, stamp(raw))
    assert path.read_bytes() == before
    assert cache.lookup(raw, 351050000, 0, stamp(raw)) == 301
    assert list(tmp_path.glob("*.tmp")) == []


def test_edu_updates_binding_changes_and_old_analysis_invalidate_production_cache(RecordingKeyCache, tmp_path):
    raw, edu = tmp_path / "capture.t98raw", tmp_path / "capture.jsonl"
    raw.write_bytes(bytes(100))
    edu.write_text("first")
    cache = RecordingKeyCache(tmp_path / "recording_keys.json")
    context = dict(analysis=2, edu=list(stamp(edu)), binding=12345)
    assert cache.remember(raw, 351050000, 0, 301, stamp(raw), context=context, metadata_path=edu)
    assert cache.lookup(raw, 351050000, 0, stamp(raw), context=context, metadata_path=edu) == 301
    assert cache.lookup(raw, 351050000, 0, stamp(raw), context={**context, "binding": 9}, metadata_path=edu) == 0
    assert cache.lookup(raw, 351050000, 0, stamp(raw), context={**context, "analysis": 3}, metadata_path=edu) == 0
    edu.write_text("updated metadata")
    assert cache.lookup(raw, 351050000, 0, stamp(raw), context=context, metadata_path=edu) == 0
    assert not cache.remember(raw, 351050000, 0, 301, stamp(raw), context=context, metadata_path=edu)
