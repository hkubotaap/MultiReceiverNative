# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import json
from pathlib import Path
import tempfile
from unittest.mock import patch
import wave
from core.audio import repair_output
from core.audio.repair_job import RepairJob


def header():return b'T98RAW03'+bytes(40)+b'\2'+bytes(3)


def test_native_and_reference_counts_output_and_post_close_lifetime():
    native=repair_output.library
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder);products=[]
        for mode in (0,1):
            edu,wav=root/(str(mode)+'.edu'),root/(str(mode)+'.wav')
            with patch.object(repair_output,'library',native if mode==0 else lambda:None):
                with repair_output.repair_outputs(edu,wav) as (metadata,output):
                    job=RepairJob(output,header(),3*640)
                    if mode==0:assert job.output is not None
                    output.setnchannels(1);output.setsampwidth(2);output.setframerate(8000)
                    metadata.write('{"type":"header"}\n');assert job.index==0
                    for i,reason in enumerate(('Key required','Playing','Call state pending')):
                        assert job.index==i
                        job.capture({'reason':reason})
                        output.writeframesraw(b'ab'*640);job.complete_frame()
                        metadata.write(json.dumps({'type':'frame','seq':i})+'\n')
                        assert job.index==i+1
                    job.check(b'')
                # C pointers have been detached; cached scalar state is safe.
                assert job.index==3 and job.waited
                if mode==0:assert job.output.job_status is None and job.output.handle is None
            products.append((edu.read_bytes(),wav.read_bytes()))
        assert products[0]==products[1]
        with wave.open(str(root/'0.wav'),'rb') as output:assert output.getnframes()==3*640


def test_bad_header_tail_and_missing_samples_never_finish_stages():
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder)
        for case in ('header','tail','samples'):
            edu,wav=root/(case+'.edu'),root/(case+'.wav')
            try:
                with repair_output.repair_outputs(edu,wav) as (metadata,output):
                    job=RepairJob(output,b'bad' if case=='header' else header(),640)
                    if case=='tail':
                        output.writeframesraw(b'ab'*640);metadata.write('{}\n')
                        job.check(b'x')
                    else:job.check(b'')
            except ValueError as exc:
                assert ('closed secret' if case=='header' else 'timeline') in str(exc)
            else:raise AssertionError('invalid job accepted')
            edu.unlink();wav.unlink()


def test_incomplete_decoded_pcm_rejected_before_count_commit():
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder)
        try:
            with repair_output.repair_outputs(root/'edu',root/'wav') as (metadata,output):
                job=RepairJob(output,header(),640)
                output.writeframesraw(b'ab'*639);metadata.write('{}\n')
        except OSError:pass
        else:raise AssertionError('short decoded burst accepted')
        assert job.index==0 and not job.waited


def test_old_job_capability_preserves_python_control_with_native_io():
    dll=repair_output.library()
    class Old:
        def __getattr__(self,name):
            if name.startswith('listening_dsp_repair_job_'):raise AttributeError(name)
            return getattr(dll,name)
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder)
        with patch.object(repair_output,'library',lambda:Old()):
            with repair_output.repair_outputs(root/'edu',root/'wav') as (metadata,output):
                job=RepairJob(output,header(),640);assert job.output is None
                job.capture({'reason':'Key required'})
                output.writeframesraw(b'ab'*640);job.complete_frame();metadata.write('{}\n');job.check(b'')
            assert job.index==1 and job.waited


if __name__=='__main__':
    test_native_and_reference_counts_output_and_post_close_lifetime()
    test_bad_header_tail_and_missing_samples_never_finish_stages()
    test_incomplete_decoded_pcm_rejected_before_count_commit()
    test_old_job_capability_preserves_python_control_with_native_io()
    print('native repair job counts, header/timeline validation, state lifetime and fallback: exact')
