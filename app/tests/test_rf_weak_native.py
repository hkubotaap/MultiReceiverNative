# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Weak bank including the RALCWI standard-filter override, on real saved IQ."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import numpy as np

import pytest

ROOT=Path(__file__).resolve().parents[2]
PROGRAM=ROOT/'diagnostics/native_multipath_20261216/rf_backend.exe'
PLANNER=ROOT/'native_ui/bin/pending/rfplan_plan.exe'
PYTHON=ROOT/'python/python.exe'
CAPTURE=ROOT/'data/iq_capture/20261118_130058.cf32'
pytestmark=pytest.mark.skipif(not all(p.exists() for p in (PROGRAM,PLANNER,PYTHON,CAPTURE)),reason='native candidates or capture unavailable')


@pytest.mark.parametrize('override',[False,True])
@pytest.mark.parametrize('dual',[False,True])
def test_weak_frame_bytes_match_the_reference(tmp_path,override,dual):
    meta=json.loads(Path(str(CAPTURE)+'.json').read_text())
    capture=tmp_path/'weak.cf32'
    with CAPTURE.open('rb') as source:capture.write_bytes(source.read(int(meta['sample_rate']*5)*8))
    original=iter(meta['args']);clean=[]
    for arg in original:
        if arg=='--ralcwi-frequencies': next(original,None)
        elif arg not in ('--weak-demod','--dual-demod'):clean.append(arg)
    args=clean+['--c-frontend','--c-chanbank','--dual-demod' if dual else '--weak-demod']
    if override:args+=['--ralcwi-frequencies','351287500']
    meta['args']=args;Path(str(capture)+'.json').write_text(json.dumps(meta))
    env={**os.environ,'STD_T98_RF_NATIVE_CORRELATOR':'0','PYTHONIOENCODING':'utf-8',
         'PATH':str(ROOT/'python/Library/bin')+os.pathsep+os.environ.get('PATH','')}
    construction=tmp_path/'construction.json'
    result=subprocess.run([str(PYTHON),str(ROOT/'app/tools/rf_replay_compare.py'),str(capture),'5','--json',
        '--construction-out',str(construction)],capture_output=True,env=env,timeout=120)
    assert result.returncode==0,result.stderr.decode('utf8','replace')
    expected=json.loads(result.stdout.splitlines()[-1])
    request=dict(args=args+['--replay',str(capture)],distribution_root=str(ROOT),custom_bands='',program_exists=True)
    result=subprocess.run([str(PLANNER)],input=json.dumps(request).encode(),capture_output=True,timeout=30)
    reply=json.loads(result.stdout);assert reply['kind']=='plan',reply
    assert reply['plan']['correlator']['threshold_ratio']==(.13 if dual else .10)
    # The standalone C++ filter designer has the existing GNU Radio float tolerance.
    # Feed identical coefficients to both runtimes to test the weak/override DSP byte-for-byte.
    exact=json.loads(construction.read_text())
    for section,keys in [('frontend',['pfb_taps','resampler_taps']),('bank',['resampler_taps','rx_taps'])]:
        for key in keys:
            actual=reply['plan'][section][key];wanted=exact[section][key]
            np.testing.assert_allclose(actual,wanted,rtol=0,atol=max(abs(v) for v in wanted)*2e-6)
            reply['plan'][section][key]=wanted
    if dual:
        reply['plan']['dual']['bank']['resampler_taps']=exact['weak_bank']['resampler_taps']
        reply['plan']['dual']['bank']['rx_taps']=exact['weak_bank']['rx_taps']
    if 'alternate' in reply['plan']['bank']:
        reply['plan']['bank']['alternate']['resampler_taps']=exact['alternate']['resampler_taps']
    plan=tmp_path/'plan.json';plan.write_text(json.dumps(reply['plan']))
    frames=tmp_path/'frames.bin'
    result=subprocess.run([str(PROGRAM),'--plan',str(plan),'--replay',str(capture),'--seconds','5','--sample-clock',
        '--frames-out',str(frames),'--status-out',str(tmp_path/'status.txt')],capture_output=True,env=env,timeout=120)
    assert result.returncode==0,result.stderr.decode('utf8','replace')
    assert hashlib.sha256(frames.read_bytes()).hexdigest()==expected['frames_digest'],(expected,result.stdout)
