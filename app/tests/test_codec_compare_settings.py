# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import json

from core.ui.codec_compare_settings import ComparePreferences


def test_preferences_merge_per_checkbox_across_windows_and_preserve_unknown_keys(tmp_path):
    path = tmp_path / 'prefs.json'
    path.write_text(json.dumps({'unrelated': 3}))
    first, second = ComparePreferences(path), ComparePreferences(path)
    first.update(codec='one', checked=False)
    second.update(codec='two', checked=True)
    first.update(soft_fec=True, match_volume=False)
    restored = ComparePreferences(path)
    assert restored.checked('one', True) is False
    assert restored.checked('two', False) is True and restored.soft_fec is True
    assert restored.values['unrelated'] == 3
    assert restored.match_volume is False


def test_missing_and_malformed_preferences_use_defaults(tmp_path):
    path = tmp_path / 'prefs.json'
    assert ComparePreferences(path).checked('new-codec', True)
    for data in ('[]', '{bad', '{"codecs": [], "soft_fec": "false"}', '{"codecs":{"one":1}}'):
        path.write_text(data)
        prefs = ComparePreferences(path)
        assert prefs.checked('one', False) is False and prefs.soft_fec is False
        assert prefs.match_volume is True


def test_repeats_default_range_and_round_trip(tmp_path):
    path = tmp_path / 'prefs.json'
    assert ComparePreferences(path).repeats == 3
    ComparePreferences(path).update(repeats=7)
    assert ComparePreferences(path).repeats == 7
    for bad in ('{"repeats": 0}', '{"repeats": 11}', '{"repeats": "5"}', '{"repeats": true}'):
        path.write_text(bad)
        assert ComparePreferences(path).repeats == 3
