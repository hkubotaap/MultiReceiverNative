# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Recording-only engine choices, real worker PCM, cancellation, and failures (no sound output)."""
import json
import os
from pathlib import Path
import struct
import subprocess
import time

import numpy as np
import pytest

ROOT=Path(__file__).resolve().parents[2]
EXE=ROOT/'native_ui/build/keytool_engines.exe'
PYTHON=ROOT/'python/python.exe'
HELPER=ROOT/'app/tools/keytool_engine_render.py'
pytestmark=pytest.mark.skipif(not EXE.is_file(),reason='keytool_engines not built')


def native(request):
    done=subprocess.run([str(EXE)],input=json.dumps(request).encode(),capture_output=True,timeout=60)
    return json.loads(done.stdout)


@pytest.mark.parametrize('codec', ['ambe2','ralcwi'])
@pytest.mark.parametrize('ambe,ralcwi', [('inherit','inherit'),('auto','auto'),
    ('independent-c','codebook_slots'),('inherit','neural_v5b'),('independent-phase','inherit')])
def test_separate_engine_preferences_preserve_receiver_options(codec,ambe,ralcwi):
    config=dict(library_playback_engine=ambe,library_ralcwi_playback_engine=ralcwi,vol=85,filters={'crc':True})
    options=dict(playback_engine='independent-baseline',ralcwi_playback_engine='neural_v6',speaker_agc=False)
    result=native(dict(config=config,options=options,codec=codec))
    assert result['ok'] and result['config']==config
    assert result['options']==dict(options,playback_engine=options['playback_engine'] if ambe=='inherit' else ambe,
        ralcwi_playback_engine=options['ralcwi_playback_engine'] if ralcwi=='inherit' else ralcwi)
    choice=result['options']['ralcwi_playback_engine' if codec=='ralcwi' else 'playback_engine']
    assert result['worker']==(choice!='auto')


def test_old_config_keeps_existing_settings():
    result=native(dict(config={'library_speaker':'USB|MME','vol':100}))
    assert not result['worker']
    assert result['config']['library_speaker']=='USB|MME'
    assert result['config']['library_playback_engine']==result['config']['library_ralcwi_playback_engine']=='inherit'


@pytest.fixture
def recording(tmp_path):
    raw=tmp_path/'入力 録音.t98raw'
    header=bytearray(52);header[:8]=b'T98RAW03'
    struct.pack_into('<q',header,8,351293750);struct.pack_into('<II',header,24,4,9)
    header[48]=1
    payload=np.random.default_rng(31).integers(0,256,36*8,dtype=np.uint8).tobytes()
    raw.write_bytes(header+payload)
    return raw


def helper(raw,tmp_path,options):
    request=tmp_path/'要求.json'
    request.write_text(json.dumps(dict(raw=str(raw),edu='',secret=False,key=0,options=options)),encoding='utf-8')
    done=subprocess.run([str(PYTHON),str(HELPER),str(request)],cwd=ROOT,capture_output=True,timeout=60)
    messages=[json.loads(x) for x in done.stdout.splitlines()]
    return done.returncode,messages


@pytest.mark.parametrize('engine',['independent-c','independent-phase','independent-phase-shelf'])
def test_selected_ambe_stream_matches_helper_pcm(recording,tmp_path,engine):
    opts=dict(playback_engine=engine,speaker_agc=False,listen_preserve_audio=True,playback_quality_min_percent=0)
    status,messages=helper(recording,tmp_path,opts)
    assert status==0,messages
    expected=b''.join(bytes.fromhex(x['pcm']) for x in messages if 'pcm' in x)
    out=tmp_path/'selected.pcm'
    result=native(dict(repo=str(ROOT),raw=str(recording),options=opts,out=str(out)))
    assert result['ok'],result
    assert result['samples']==8*3840 and result['pieces']>=2
    assert out.read_bytes()==expected


def test_distinct_ambe_engines_change_decoded_audio(recording,tmp_path):
    waves=[]
    for engine in ('independent-c','independent-phase-shelf'):
        status,messages=helper(recording,tmp_path,dict(playback_engine=engine,speaker_agc=False,
            listen_preserve_audio=True,playback_quality_min_percent=0))
        assert status==0,messages
        waves.append(b''.join(bytes.fromhex(x['pcm']) for x in messages if 'pcm' in x))
    assert waves[0]!=waves[1]


@pytest.mark.parametrize('engine',['codebook_slots','codebook_radio'])
def test_ralcwi_uses_selected_decoder(recording,tmp_path,engine):
    data=bytearray(recording.read_bytes());data[49]=1;recording.write_bytes(data)
    opts=dict(ralcwi_playback_engine=engine,speaker_agc=False,ralcwi_fec=False)
    status,messages=helper(recording,tmp_path,opts)
    assert status==0,messages
    expected=b''.join(bytes.fromhex(x['pcm']) for x in messages if 'pcm' in x)
    result=native(dict(repo=str(ROOT),raw=str(recording),options=opts,out=str(tmp_path/'ralcwi.pcm')))
    assert result['ok'],result
    assert (tmp_path/'ralcwi.pcm').read_bytes()==expected and result['samples']>0


def test_unknown_engine_is_reported_without_fallback(recording,tmp_path):
    result=native(dict(repo=str(ROOT),raw=str(recording),options={'playback_engine':'missing-engine'},out=str(tmp_path/'bad.pcm')))
    assert not result['ok'] and '未知の再生エンジン' in result['error']
    assert not (tmp_path/'bad.pcm').read_bytes()


def test_cancel_render_returns_promptly(recording,tmp_path):
    begin=time.monotonic()
    result=native(dict(repo=str(ROOT),raw=str(recording),options={'playback_engine':'independent-c'},
        out=str(tmp_path/'cancelled.pcm'),cancel_after=.01))
    assert result['ok'] and result['cancelled']
    assert time.monotonic()-begin<3


def test_missing_runtime_is_reported(recording,tmp_path):
    result=native(dict(repo=str(tmp_path),raw=str(recording),out=str(tmp_path/'missing.pcm'),options={'playback_engine':'independent-c'}))
    assert not result['ok'] and '再生ワーカーがありません' in result['error']


@pytest.mark.parametrize('codec,engine',[('ambe2','independent-phase-shelf'),('ralcwi','codebook_slots')])
def test_player_dispatches_the_selected_engine_without_audio_output(recording,tmp_path,codec,engine):
    tool=ROOT/'native_ui/build/keytool_player.exe'
    data=bytearray(recording.read_bytes());data[49]=1 if codec=='ralcwi' else 0;recording.write_bytes(data)
    field='ralcwi_playback_engine' if codec=='ralcwi' else 'playback_engine'
    opts={field:engine,'speaker_agc':False,'listen_preserve_audio':True,'playback_quality_min_percent':0}
    status,messages=helper(recording,tmp_path,opts)
    assert status==0,messages
    expected=b''.join(bytes.fromhex(x['pcm']) for x in messages if 'pcm' in x)
    request=dict(raw=str(recording),repo=str(ROOT),key=0,options=opts,headless=True,out48=str(tmp_path/'player.pcm'))
    result=subprocess.run([str(tool)],input=json.dumps(request).encode(),capture_output=True,timeout=30)
    reply=json.loads(result.stdout)
    assert reply['ok'] and not reply['error'],reply
    assert (tmp_path/'player.pcm').read_bytes()==expected and reply['decoded']==len(expected)//2


@pytest.mark.parametrize('engine',['neural-gpu-v2','ambe2-neurodec'])
def test_real_batch_models_reach_the_player(recording,tmp_path,engine):
    # Contains a trusted speech block; ensure this tests inference, not only mute timing.
    data=recording.read_bytes()[:52]+bytes(range(36))*4
    recording.write_bytes(data)
    out=tmp_path/'batch-player.pcm'
    request=dict(raw=str(recording),repo=str(ROOT),key=0,headless=True,decode_timeout=120.,out48=str(out),
        options=dict(playback_engine=engine,speaker_agc=False,listen_preserve_audio=True,playback_quality_min_percent=0))
    result=subprocess.run([str(ROOT/'native_ui/build/keytool_player.exe')],input=json.dumps(request).encode(),capture_output=True,timeout=150)
    reply=json.loads(result.stdout)
    assert reply['ok'] and not reply['error'],reply
    pcm=np.fromfile(out,dtype='<i2')
    assert reply['decoded']==len(pcm)==4*3840 and np.any(pcm)
