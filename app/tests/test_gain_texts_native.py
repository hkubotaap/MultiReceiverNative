# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""ゲインの動き words in C++ (native_ui/src/gain_texts.cpp) against what the Python controller used to send.

The expected texts were produced by the former app/app/gain_history.py mode_text / gain_text / decision_text
(one case per decision); the thresholds are the ones the controller sends now.
"""
import json
from pathlib import Path
import subprocess

import pytest

from app.gain_history import GainHistory

EXE = Path(__file__).resolve().parents[2] / 'native_ui/build/native_gain_texts_test.exe'
BASE = dict(seq=1, rms_dbfs=-30., clip=0., gain_db=30., auto=True)
CASES = [
    ({'auto': False, 'rms_dbfs': -40.25},
     ('手動（30 dB 固定）', '30 dB', '入力 -40.2 dBFS：静かな範囲です（自動ゲインは使っていません）')),
    ({'hw_agc': True, 'rms_dbfs': -10.0, 'clip': 0.002},
     ('RTL-SDRのAGC（チューナが自分でゲインを決める）', '30 dB', '入力 -10.0 dBFS・振り切れ 0.20%：過入力の目安を超えています（自動ゲインは使っていません）')),
    ({'decision': 'clip', 'rms_dbfs': -8.0, 'clip': 0.0125, 'step_db': -8, 'hackrf': True, 'squelch_db': -55.5},
     ('ソフトウェア自動ゲイン', '30 dB（HackRF: LNA・VGA・AMP の合計）　実効スケルチ -56 dB', '入力 -8.0 dBFS・振り切れ 1.25%：振り切れが 0.1% 以上 → すぐ -8 dB')),
    ({'decision': 'hot', 'rms_dbfs': -12.0, 'step_db': -4, 'call_hold': True, 'call': False},
     ('ソフトウェア自動ゲイン', '30 dB', '入力 -12.0 dBFS：-18 dBFS より強い → -4 dB。通話中は上げない：通話なし')),
    ({'decision': 'restore', 'step_db': 6},
     ('ソフトウェア自動ゲイン', '30 dB', '入力 -30.0 dBFS：強い局が去った → 強い局が来る前のゲインへ戻した（+6 dB）')),
    ({'decision': 'quiet', 'rms_dbfs': -41.0, 'step_db': 2},
     ('ソフトウェア自動ゲイン', '30 dB', '入力 -41.0 dBFS：-36 dBFS 未満が 3 秒続いた → +2 dB')),
    ({'decision': 'quiet_wait', 'rms_dbfs': -40.0, 'quiet': 1.9},
     ('ソフトウェア自動ゲイン', '30 dB', '入力 -40.0 dBFS：静か（-36 dBFS 未満）。あと 2 秒続けば +2 dB')),
    ({'decision': 'limit', 'ceiling_db': 30},
     ('ソフトウェア自動ゲイン', '30 dB', '入力 -30.0 dBFS：静かだが、設定した上限 30 dB に達している → そのまま')),
    ({'decision': 'limit', 'ceiling_db': 40},
     ('ソフトウェア自動ゲイン', '30 dB', '入力 -30.0 dBFS：変えたいがゲインの上限・下限に達している')),
    ({'decision': 'ceiling', 'ceiling_db': 24.5, 'step_db': -5.5},
     ('ソフトウェア自動ゲイン', '30 dB', '入力 -30.0 dBFS：設定した上限 24.5 dB まで下げた（-5.5 dB）')),
    ({'decision': 'hot_wait', 'rms_dbfs': -15.0},
     ('ソフトウェア自動ゲイン', '30 dB', '入力 -15.0 dBFS：-18 dBFS より強いが通話中・振り切れなし → 2 秒続いたら下げる')),
    ({'decision': 'call_hold', 'call_hold': True, 'call': True},
     ('ソフトウェア自動ゲイン', '30 dB', '入力 -30.0 dBFS：静かだが通話中 → 通話が途切れてから +2 dB。通話中は上げない：通話あり')),
    ({'decision': 'amp_on', 'rms_dbfs': -45.0},
     ('ソフトウェア自動ゲイン', '30 dB', '入力 -45.0 dBFS：LNA・VGA が上限で静か → AMP をオン')),
    ({'decision': 'amp_off', 'rms_dbfs': -5.0, 'clip': 0.5},
     ('ソフトウェア自動ゲイン', '30 dB', '入力 -5.0 dBFS・振り切れ 50.00%：過入力 → AMP をオフ（15 秒は戻さない）')),
    ({'decision': 'hold', 'restore_to': 36},
     ('ソフトウェア自動ゲイン', '30 dB', '入力 -30.0 dBFS：適正な範囲（-36〜-18 dBFS）→ そのまま。強い局の前の 36 dB へ戻す準備中（戻したときの予測レベルが -24 dBFS 以下で 2 秒続けば戻す）')),
    ({'decision': None, 'gain_db': 1234567},
     ('ソフトウェア自動ゲイン', '1.23457e+06 dB', '入力 -30.0 dBFS：適正な範囲（-36〜-18 dBFS）→ そのまま')),
]


def test_native_words_match_the_former_controller_texts():
    if not EXE.is_file():
        pytest.skip('Build the native UI first (app/tools/build_native_ui.py)')
    history = GainHistory()
    for seq, (fields, _expected) in enumerate(CASES, 1):
        assert history.feed(dict(BASE, **fields, seq=seq), float(seq))
    view = history.view(len(CASES) + 1.)
    states = [state for _t, state in history.entries]
    request = json.dumps(dict(limits=view['limits'], states=states)).encode('utf-8')
    out = json.loads(subprocess.run([str(EXE), '--script'], input=request, capture_output=True, check=True).stdout)
    assert [tuple(row) for row in out] == [expected for _fields, expected in CASES]
    assert view['state'] == states[-1] and len(view['points']) == len(CASES)
