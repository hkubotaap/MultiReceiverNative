# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Both native receiver pipelines, selection, and secondary failure without SDR hardware."""
import json
import os
import struct
import subprocess
from copy import deepcopy

import pytest

from test_rf_weak_native import ROOT, PROGRAM, PLANNER, CAPTURE, pytestmark


def run(tmp_path, plan, name):
    path=tmp_path/(name+'.json');path.write_text(json.dumps(plan))
    frames=tmp_path/(name+'.bin')
    env={**os.environ,'PATH':str(ROOT/'python/Library/bin')+os.pathsep+os.environ.get('PATH','')}
    result=subprocess.run([str(PROGRAM),'--plan',str(path),'--replay',str(CAPTURE),'--seconds','5',
        '--sample-clock','--frames-out',str(frames),'--status-out',str(tmp_path/(name+'.txt'))],
        capture_output=True,env=env,timeout=45)
    assert result.returncode==0,result.stderr.decode('utf8','replace')
    return frames.read_bytes(),result.stderr


def packets(wire):
    at=0
    while at<len(wire):
        size,=struct.unpack_from('<I',wire,at);at+=4
        assert size>=216 and at+size<=len(wire)
        yield wire[at:at+size];at+=size


@pytest.fixture
def plan():
    meta=json.loads((CAPTURE.parent/(CAPTURE.name+'.json')).read_text())
    request=dict(args=meta['args']+['--c-frontend','--c-chanbank','--replay',str(CAPTURE)],
        distribution_root=str(ROOT),custom_bands='',program_exists=True)
    result=subprocess.run([str(PLANNER)],input=json.dumps(request).encode(),capture_output=True,timeout=30)
    reply=json.loads(result.stdout);assert reply['kind']=='plan',reply
    return reply['plan']


def test_secondary_failure_preserves_primary_frames(tmp_path,plan):
    expected,_=run(tmp_path,plan,'single')
    partner=deepcopy(plan);partner['replay']['path']=str(tmp_path/'missing.cf32')
    plan['diversity']={'secondary_plan':json.dumps(partner)}
    actual,log=run(tmp_path,plan,'failed-secondary')
    assert actual==expected
    assert b'continuing on primary' in log


@pytest.mark.parametrize('dual',[False,True])
def test_two_native_receivers_combine_candidates(tmp_path,plan,dual):
    if dual:
        weak=deepcopy(plan['bank']);corr=deepcopy(plan['correlator']);corr['threshold_ratio']=.10
        plan['dual']={'bank':weak,'correlator':corr}
    plan['diversity']={'secondary_plan':json.dumps(plan)}
    wire,log=run(tmp_path,plan,'pair')
    output=list(packets(wire));assert len(output)>30
    sizes=[len(p)-24 for p in output]
    assert max(sizes)>=(768 if dual else 384), (sizes,log)
    assert max(sizes)<=8*192
    assert [struct.unpack_from('<I',p,4)[0] for p in output]==list(range(len(output)))


def test_diversity_plan_preserves_independent_radio_settings(tmp_path):
    profile=tmp_path/'second.toml'
    profile.write_text('[sdr]\ndriver="rtlsdr"\ndevice_args="serial=SECOND"\ntuner_gain=20.0\nsample_rate=2400000.0\n')
    args=['--c-frontend','--c-chanbank','--device-args','serial=FIRST','--diversity-config',str(profile),'--dual-demod']
    request=dict(args=args,distribution_root=str(ROOT),custom_bands='',program_exists=True)
    result=subprocess.run([str(PLANNER)],input=json.dumps(request).encode(),capture_output=True,timeout=30)
    reply=json.loads(result.stdout);assert reply['kind']=='plan',reply
    partner=json.loads(reply['plan']['diversity']['secondary_plan'])
    assert partner['sdr']['serial']=='SECOND'
    assert partner['frontend']['input_rate']==2400000
    assert partner['bank']['channels']==reply['plan']['bank']['channels']
    assert 'dual' in partner


def test_two_synthetic_radios_follow_band_and_stop_together(tmp_path,plan):
    import time
    from ipc.message_schema import ControlBandPacket
    from ipc.transport import _tcp
    from test_rf_backend_program import _free_port
    plan.pop('replay',None)
    plan['sdr'].update(driver='test',serial='',sample_rate=plan['frontend']['input_rate'],hackrf=None)
    plan['gain']['auto']=False
    plan['dual']={'bank':deepcopy(plan['bank']),'correlator':deepcopy(plan['correlator'])}
    plan['dual']['correlator']['threshold_ratio']=.10
    plan['diversity']={'secondary_plan':json.dumps(plan)}
    path=tmp_path/'live.json';path.write_text(json.dumps(plan))
    stop=tmp_path/'stop'
    endpoint=f'127.0.0.1:{_free_port()}'
    control=_tcp.UdsSeqpacketServer(endpoint)
    env={**os.environ,'PATH':str(ROOT/'python/Library/bin')+os.pathsep+os.environ.get('PATH','')}
    process=subprocess.Popen([str(PROGRAM),'--plan',str(path),'--radio','--seconds','30',
        '--frames-out',str(tmp_path/'live.bin'),'--app-root',str(ROOT/'app'),'--stop-file',str(stop),
        '--control-socket',endpoint],stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env)
    try:
        deadline=time.monotonic()+10
        center=plan['monitors']['rf_freq']+125000
        while not control.send(ControlBandPacket(center,61).encode()):
            assert time.monotonic()<deadline
            time.sleep(.02)
        time.sleep(1.5);stop.touch()
        out,err=process.communicate(timeout=10)
        assert process.returncode==0,err
        assert out.count(f'Band switched: {center/1e6:.5f} MHz, 61 ch'.encode())==2,(out,err)
        assert b'continuing on primary' in err
    finally:
        if process.poll() is None:process.kill();process.wait()
        control.close()
