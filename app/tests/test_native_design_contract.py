# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_design_assets_match_their_frozen_files():
    folder = ROOT / 'native_ui/design'
    contract = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
    assert hashlib.sha256((ROOT / 'native_ui/src/legacy_design.hpp').read_bytes()).hexdigest() == contract['header_sha256']
    # contract['sources'] names the Qt files of STD-T98_grport_win the assets came from; not bundled here.
    for name, expected in contract['files'].items():
        assert hashlib.sha256((folder / name).read_bytes()).hexdigest() == expected
    assert len(contract['card_layouts']) == 9
    assert contract['label_order'][2] == '_rx'
    for mode, labels in enumerate(contract['card_layouts']):
        assert labels[0]['font'] in ('HGP明朝E', 'HGPMinchoE')
        assert labels[0]['size'] == 23 and labels[0]['stretch'] == .8
        assert labels[2]['rect'][2] == 155
        assert labels[3]['visible'] == (mode not in (0, 8))
    assert contract['sprite_widths'] == [12, 20, 32, 48]
