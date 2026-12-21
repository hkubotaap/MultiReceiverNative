# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Persistent recording details: restart reuse, source invalidation and cache failure recovery."""
import json
import os
from pathlib import Path
import sqlite3
import struct
import subprocess
import time

import pytest

ROOT=Path(__file__).resolve().parents[2]
EXE=ROOT/'native_ui/build/keytool_details.exe'
pytestmark=pytest.mark.skipif(not EXE.is_file(),reason='keytool_details not built')


def run(data,paths,inventory=True):
    start=time.monotonic()
    p=subprocess.run([str(EXE)],input=json.dumps(dict(data=str(data),paths=list(map(str,paths)),inventory=inventory)).encode(),capture_output=True,timeout=20)
    answer=json.loads(p.stdout)
    assert answer['ok'],answer
    answer['elapsed']=time.monotonic()-start
    return answer


def edu_text(crc=True,user=12):
    row=dict(type='frame',F=1,burst=0,missed=0,rich=dict(parityOK=True,M=3),
             sacch=dict(crcOK=crc,userCode=user,MakerCode=4,callStat=0))
    return json.dumps(row)+'\n'


@pytest.fixture
def recording(tmp_path):
    raw=tmp_path/'raw/2026-12-19/20261219_120000_000001_録音.t98raw'
    edu=tmp_path/'edu/2026-12-19'/raw.with_suffix('.jsonl').name
    raw.parent.mkdir(parents=True);edu.parent.mkdir(parents=True)
    h=bytearray(52);h[:8]=b'T98RAW03';struct.pack_into('<q',h,8,351293750)
    struct.pack_into('<II',h,24,4,9);h[48]=1
    raw.write_bytes(h+bytes(range(36)))
    edu.write_text(edu_text(),encoding='utf-8')
    return tmp_path,raw,edu


def changed(path,data):
    before=path.stat().st_mtime_ns
    path.write_bytes(data)
    os.utime(path,ns=(before+10000000,before+10000000))


def test_restart_reads_only_the_index(recording):
    data,raw,edu=recording
    original=(raw.read_bytes(),edu.read_bytes())
    cold=run(data,[raw]);warm=run(data,[raw])
    assert cold['stats']['enabled']
    assert cold['stats']['header_reads']==cold['stats']['summary_reads']==1
    assert cold['stats']['writes']==2
    assert warm['stats']['hits']==2
    assert warm['stats']['header_reads']==warm['stats']['summary_reads']==warm['stats']['writes']==0
    assert cold['rows']==warm['rows']
    assert (raw.read_bytes(),edu.read_bytes())==original


def test_edu_only_change_reuses_raw_header(recording):
    data,raw,edu=recording
    before=run(data,[raw])
    changed(edu,edu_text(False).encode())
    after=run(data,[raw])
    assert after['stats']['header_reads']==0 and after['stats']['summary_reads']==1
    assert after['rows'][0]['summary']['crc_pct']==0
    assert after['rows'][0]['summary']!=before['rows'][0]['summary']


def test_same_size_raw_header_change_is_detected(recording):
    data,raw,edu=recording
    before=run(data,[raw]);b=bytearray(raw.read_bytes());struct.pack_into('<q',b,8,351300000);changed(raw,b)
    after=run(data,[raw])
    assert after['stats']['header_reads']==1 and after['stats']['summary_reads']==0
    assert after['rows'][0]['header']['freq']==351300000
    assert after['rows'][0]['header']!=before['rows'][0]['header']


def test_edu_arriving_after_raw_is_detected(recording):
    data,raw,edu=recording;edu.unlink()
    assert run(data,[raw])['rows'][0]['summary'] is None
    edu.write_text(edu_text(False),encoding='utf-8')
    result=run(data,[raw])
    assert result['rows'][0]['summary']['crc_pct']==0 and result['stats']['summary_reads']==1


def test_nested_edu_has_priority_and_deletion_returns_to_flat_file(recording):
    data,raw,edu=recording
    flat=data/'edu'/edu.name
    flat.write_bytes(edu.read_bytes());edu.unlink()
    initial=run(data,[raw]);edu.write_text(edu_text(False),encoding='utf-8')
    assert run(data,[raw])['rows'][0]['summary']['crc_pct']==0
    edu.unlink()
    after=run(data,[raw])
    assert after['rows']==initial['rows'] and after['stats']['summary_reads']==0


def test_deleted_sources_are_removed_from_index(recording):
    data,raw,edu=recording;run(data,[raw]);raw.unlink();edu.unlink()
    run(data,[])
    with sqlite3.connect(data/'recording_details.sqlite3') as db:
        assert db.execute('select count(*) from detail_v1').fetchone()[0]==0


def test_bad_cached_payload_is_rebuilt_from_sources(recording):
    data,raw,edu=recording;initial=run(data,[raw])
    with sqlite3.connect(data/'recording_details.sqlite3') as db:db.execute("update detail_v1 set value='{}'")
    after=run(data,[raw])
    assert after['rows']==initial['rows']
    assert after['stats']['header_reads']==after['stats']['summary_reads']==1
    assert run(data,[raw])['stats']['writes']==0


def test_corrupt_database_falls_back_to_original_files(recording):
    data,raw,edu=recording;initial=run(data,[raw])
    (data/'recording_details.sqlite3').write_bytes(b'not a SQLite database')
    after=run(data,[raw])
    assert after['rows']==initial['rows'] and not after['stats']['enabled']


def test_unwritable_index_path_does_not_prevent_details(recording):
    data,raw,edu=recording;(data/'recording_details.sqlite3').mkdir()
    after=run(data,[raw])
    assert not after['stats']['enabled'] and after['rows'][0]['summary']['crc_pct']==100


def test_locked_index_does_not_wait_for_the_writer(recording):
    data,raw,edu=recording;initial=run(data,[raw])
    with sqlite3.connect(data/'recording_details.sqlite3') as db:
        db.execute('begin immediate')
        changed(edu,edu_text(False).encode())
        after=run(data,[raw])
        assert after['elapsed']<2 and after['rows'][0]['summary']['crc_pct']==0
        db.rollback()
    # A failed/busy cache write must not make the old summary appear current.
    assert run(data,[raw])['rows'][0]['summary']['crc_pct']==0


def test_explicit_detail_lookup_without_inventory_uses_the_same_index(recording):
    data,raw,edu=recording;initial=run(data,[raw]);after=run(data,[raw],inventory=False)
    assert after['rows']==initial['rows'] and after['stats']['hits']==2


def test_parser_schema_is_not_shared_with_older_cache_tables(recording):
    data,raw,edu=recording
    with sqlite3.connect(data/'recording_details.sqlite3') as db:
        db.execute('create table detail_v0 (old text)')
        db.execute("insert into detail_v0 values ('obsolete')")
    result=run(data,[raw])
    assert result['stats']['header_reads']==result['stats']['summary_reads']==1


def test_selected_detail_does_not_wait_for_the_full_list(recording):
    data,raw,edu=recording
    # Enough uncached work that a serialized detail request would finish after
    # the list. The assertion checks ordering, not a machine-specific time limit.
    content=edu_text()*20000
    paths=[]
    for i in range(16):
        path=raw.with_name(f'20261219_120000_{i:06d}_ch1.t98raw')
        path.write_bytes(raw.read_bytes())
        (edu.parent/path.with_suffix('.jsonl').name).write_text(content,encoding='utf-8')
        paths.append(path)
    tool=ROOT/'native_ui/build/keytool_browser.exe'
    request=dict(data=str(data),query=dict(date='20261219'),early_info=str(paths[-1]))
    p=subprocess.run([str(tool)],input=json.dumps(request).encode(),capture_output=True,timeout=60)
    reply=json.loads(p.stdout)
    assert reply['ok'],reply
    assert reply['early_info']['text'] and reply['early_info']['list_busy'],reply['early_info']
