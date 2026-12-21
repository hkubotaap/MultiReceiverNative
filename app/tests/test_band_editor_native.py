# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""帯域の管理 in C++ (native_ui/src/band_editor.cpp) against the real controller catalog and channel_plan."""
import json
from pathlib import Path
import subprocess

import pytest

from core.ui.controller import Controller, Preferences

ROOT = Path(__file__).resolve().parents[1]
EDITOR = ROOT.parent / 'native_ui/build/native_band_editor_test.exe'


@pytest.fixture
def controller(tmp_path):
    from core.rf import channel_plan as plan
    from core.ui.sleep_prevention import SleepInhibitor
    c = Controller(ROOT, preferences=Preferences(memory=True), profile_directory=tmp_path, mock=True,
                   sleep_inhibitor=SleepInhibitor(supported=False))
    try:
        yield c
    finally:
        plan.reload_bands(tmp_path / 'none.json')   # back to the built-in bands for the other tests


def run(catalog, ops, in_use=''):
    if not EDITOR.is_file():
        pytest.skip('Build the native UI first (app/tools/build_native_ui.py)')
    request = json.dumps(dict(catalog=catalog, in_use=in_use, ops=ops), ensure_ascii=False).encode('utf-8')
    out = subprocess.run([str(EDITOR), '--script'], input=request, capture_output=True, check=True)
    return [json.loads(line) for line in out.stdout.decode('utf-8').splitlines()]


def test_edit_save_and_reload_through_the_controller(controller):
    from core.rf import channel_plan as plan
    controller._apply(dict(action='band_manager', open=True))
    catalog = json.loads(controller.status_bytes[5:])['band_manager']
    opened, *steps = run(catalog, [
        dict(op='update', field='name', value='x'),
        dict(op='add'),
        dict(op='update', field='name', value='　業務 "469"\\ '),
        dict(op='update', field='count', value=16),
        dict(op='update', field='group', value='業務'),
        dict(op='update', field='memo', value='改行\nと\tタブ\x01\t'),   # stripped at both ends, as before
        dict(op='save'),
    ])
    assert opened['selected'] == '351' and not opened['editable'] and len(opened['entries']) == len(plan.BUILTIN_BANDS)
    assert opened['entries'][0]['text'] == '351MHz 登録局（97ch）　（組み込み）\n    351.03125–351.63125 MHz・97ch'
    assert opened['preview'] == 'ch 名: 3T CH71（351.03125 MHz）～ 3T CH70（351.63125 MHz）'
    assert opened['width'] == '606.25 kHz（97 ch × 6.25 kHz）　中心 351.33125 MHz'
    assert not steps[0]['ok'] and steps[0]['message'].startswith('組み込みの帯域は変更できません')
    edited = steps[4]
    assert edited['entries'][-1]['text'] == '業務 "469"\\　＊\n    469.00000–469.09375 MHz・16ch'
    assert edited['preview'] == 'ch 名: 業務 CH01（469.00000 MHz）～ 業務 CH16（469.09375 MHz）'
    saved = steps[-1]
    assert saved['ok'] and saved['message'] == '保存しました。' and saved['saved_keys'] == ['u1'] and not saved['dirty']

    # The file is what channel_plan.save_custom_specs writes for the same bands, byte for byte.
    path = Path(catalog['path'])
    spec = plan.CustomBandSpec('u1', '業務 "469"\\', 469_000_000, 16, '業務', 1, '改行\nと\tタブ\x01')
    reference = path.with_name('reference.json')
    plan.save_custom_specs([spec], reference)
    assert path.read_bytes() == reference.read_bytes()
    assert plan.load_custom_specs(path) == [spec]

    controller._apply(dict(action='bands_saved', keys=saved['saved_keys']))
    assert plan.BANDS_BY_KEY['u1'].channels[-1].label == '業務 CH16'
    assert json.loads(controller.status_bytes[5:])['band_manager']['custom'] == [spec.to_dict()]


def test_a_built_in_copy_and_the_refusals(controller):
    controller._apply(dict(action='band_manager', open=True))
    catalog = json.loads(controller.status_bytes[5:])['band_manager']
    catalog['custom'] = [dict(key='u1', name='既存', first_hz=469_000_000, count=5, group='', first_number=1, memo='')]
    opened, *steps = run(catalog, [
        dict(op='select', key='468'), dict(op='duplicate'),
        dict(op='save'),
        dict(op='update', field='name', value='既存'), dict(op='save'),
        dict(op='select', key='u1'), dict(op='delete'),
    ], in_use='u1')
    assert opened['selected'] == 'u1' and opened['editable']
    copy = steps[1]
    assert copy['selected'] == 'u2' and copy['form'] == dict(
        name='468MHz 免許局 中継用（10ch）（コピー）', first_mhz=468.796875, count=10, last_mhz=468.853125,
        group='468中継', first_number=1, memo='')
    assert steps[2]['ok']   # a copy's name differs from the built-in's
    assert not steps[4]['ok'] and steps[4]['message'] == '同じ名前の帯域があります: 既存' and steps[4]['selected'] == 'u2'
    assert not steps[6]['ok'] and steps[6]['message'].startswith('受信中の帯域は削除できません')
