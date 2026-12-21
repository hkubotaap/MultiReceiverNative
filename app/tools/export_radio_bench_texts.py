# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Generate native radio tab copy from the reference UI (development only)."""
import json
from pathlib import Path
import sys

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
from core.ui import radio_bench_options as options

NAMES = ('NOTE', 'RECEIVE_TITLE', 'RECEIVE_NOTE', 'DEVICE_TIP', 'INPUT_REFRESH_TIP',
         'CHANNEL_TIP', 'FREQUENCY_TIP', 'METER_TIP', 'SEND_TITLE', 'SEND_WARNING',
         'OUTPUT_TIP', 'OUTPUT_REFRESH_TIP', 'LEVEL_TIP', 'TEST_TIP', 'TEST_CONFIRM')


def source():
    texts = {name.lower(): getattr(options, name) for name in NAMES}
    return ('// Generated from core.ui.radio_bench_options; UI text only.\nR"radio('
            + json.dumps(texts, ensure_ascii=False) + ')radio"\n')


if __name__ == '__main__':
    (APP.parent / 'native_ui/audio/radio_bench_texts.inc').write_text(source(), encoding='utf-8')
