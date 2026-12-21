# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Startup model loading is optional and the File menu persists the choice."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

pytest.importorskip('key_tool')
APP = Path(__file__).resolve().parents[1]
SCRIPT = r'''
import json
import key_tool
started = []
class Thread:
    def __init__(self, target, **kwargs):
        self.target = target
    def start(self):
        started.append(self.target)
key_tool.threading.Thread = Thread
key_tool.KeyTool._refresh_files = lambda self: None
tool = key_tool.KeyTool()
tool.withdraw()
tool.update()
preloaded = any(target == tool._prewarm_vf for target in started)
menubar = tool.nametowidget(tool.cget('menu'))
file_index = next(i for i in range(menubar.index('end') + 1)
                  if menubar.type(i) == 'cascade' and menubar.entrycget(i, 'label') == 'ファイル')
file_menu = tool.nametowidget(menubar.entrycget(file_index, 'menu'))
index = next(i for i in range(file_menu.index('end') + 1)
             if file_menu.type(i) == 'checkbutton' and 'VoiceFixer' in file_menu.entrycget(i, 'label'))
initial = tool.vf_startupvar.get()
file_menu.invoke(index)
with open(key_tool.CONFIG_PATH, encoding='utf-8') as stream:
    saved = json.load(stream)
assert saved['voicefixer_preload'] == (not initial)
assert saved['unrelated_setting'] == 'preserved'
assert len(started) == (2 if initial else 1)  # menu changes apply on next startup
tool._on_close()
with open(key_tool.CONFIG_PATH, encoding='utf-8') as stream:
    saved_after_close = json.load(stream)
assert saved_after_close['voicefixer_preload'] == (not initial)
print('RESULT' + json.dumps({'initial': initial, 'preloaded': preloaded}))
'''


@pytest.mark.parametrize('setting', [None, True, False])
def test_voicefixer_startup_setting_and_file_menu(tmp_path, setting):
    config = {'unrelated_setting': 'preserved'}
    if setting is not None:
        config['voicefixer_preload'] = setting
    (tmp_path / 'key_tool_config.json').write_text(json.dumps(config), encoding='utf-8')
    env = dict(os.environ, STD_T98_DATA_DIR=str(tmp_path), PYTHONIOENCODING='utf-8')
    done = subprocess.run([sys.executable, '-B', '-c', SCRIPT], cwd=APP, env=env,
                          capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert done.returncode == 0, done.stdout + done.stderr
    line = next(line for line in done.stdout.splitlines() if line.startswith('RESULT'))
    result = json.loads(line[len('RESULT'):])
    expected = setting is not False
    assert result == {'initial': expected, 'preloaded': expected}
