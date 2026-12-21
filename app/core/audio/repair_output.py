# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Buffered native writers for private repair stages; no decoder or publication policy."""
from contextlib import contextmanager
import ctypes as ct
import wave
from core.audio.listening_dsp import library


class Output:
    def __init__(self,dll,wav,edu):
        import msvcrt
        self.handle=None;self.dll=dll
        error=ct.c_uint32()
        handle=dll.listening_dsp_repair_output_create(msvcrt.get_osfhandle(wav.fileno()),
            msvcrt.get_osfhandle(edu.fileno()),ct.byref(error))
        if not handle:raise ct.WinError(error.value)
        self.handle=handle;self.failed=False;self.pending=None
        self._row=dll.listening_dsp_repair_output_row
        self.job_native=False;self.job_waited=False;self.job_status=None;self.job_saved=(0,0,0)
    def write(self,kind,data):
        if not self.handle:raise ValueError('write to closed repair stage')
        if self.failed:raise ValueError('repair stage has failed')
        data=bytes(data)
        error=getattr(self.dll,'listening_dsp_repair_output_'+kind)(self.handle,ct.c_char_p(data),len(data))
        if error:self.failed=True;raise ct.WinError(error)
    def queue_pcm(self,data):
        if not self.handle or self.failed:raise ValueError('repair stage is closed or failed')
        if self.pending is not None:self.write('pcm',self.pending)
        self.pending=bytes(data)
    def row(self,text):
        if not self.handle or self.failed:raise ValueError('repair stage is closed or failed')
        pcm=self.pending or b''
        if self.job_native:
            flags=int(self.pending is not None)|(2 if self.job_waited else 0)
            error=self.dll.listening_dsp_repair_job_row(self.handle,ct.c_char_p(pcm),len(pcm),
                                                       ct.c_char_p(text),len(text),flags)
        else:error=self._row(self.handle,ct.c_char_p(pcm),len(pcm),ct.c_char_p(text),len(text))
        if error:self.failed=True;raise ct.WinError(error)
        self.pending=None;self.job_waited=False
    def finish(self):
        if not self.handle:raise ValueError('repair stage is closed')
        if self.failed:raise ValueError('repair stage has failed')
        if self.pending is not None:
            self.write('pcm',self.pending);self.pending=None
        error=self.dll.listening_dsp_repair_output_finish(self.handle)
        self.failed=True
        if error:raise ct.WinError(error)
    def destroy(self):
        if getattr(self,'handle',None):
            if getattr(self,'job_status',None) is not None:
                self.job_saved=tuple(self.job_status);self.job_status=None
            handle,self.handle=self.handle,None
            self.dll.listening_dsp_repair_output_destroy(handle)
    def __del__(self):self.destroy()


class Metadata:
    def __init__(self,output):self.output=output
    def write(self,text):
        if not isinstance(text,str):raise TypeError('write() argument must be str')
        self.output.row(text.encode('utf-8'));return len(text)


class Wave:
    def __init__(self,output):self.output=output
    def setnchannels(self,value):
        if value!=1:raise wave.Error('Repair stage requires mono PCM')
    def setsampwidth(self,value):
        if value!=2:raise wave.Error('Repair stage requires PCM16')
    def setframerate(self,value):
        if value!=8000:raise wave.Error('Repair stage requires 8 kHz')
    def writeframesraw(self,data):self.output.queue_pcm(data)


_NATIVE_QUEUE = Output.queue_pcm
_NATIVE_WAVE_WRITE = Wave.writeframesraw
_NATIVE_ROW = Output.row
_NATIVE_METADATA_WRITE = Metadata.write


def sink_binding(module, metadata, output, job):
    """Bind only canonical, unmodified outputs before entering the row loop."""
    from core.audio import repair_job
    RepairJob = repair_job.RepairJob
    if type(metadata) is not Metadata or type(output) is not Wave or type(job) is not RepairJob:
        return None
    owner = output.output
    if (type(owner) is not Output or metadata.output is not owner or job.output is not owner
            or not owner.handle or owner.failed or owner.pending is not None or not owner.job_native
            or Output.row is not _NATIVE_ROW or Metadata.write is not _NATIVE_METADATA_WRITE
            or Output.queue_pcm is not _NATIVE_QUEUE or Wave.writeframesraw is not _NATIVE_WAVE_WRITE
            or RepairJob.capture is not getattr(repair_job, "_NATIVE_CAPTURE", None)
            or RepairJob.complete_frame is not getattr(repair_job, "_NATIVE_COMPLETE", None)
            or RepairJob.index is not getattr(repair_job, "_NATIVE_INDEX", None)
            or any(name in job.__dict__ for name in ("capture", "complete_frame", "index"))
            or "queue_pcm" in owner.__dict__ or "writeframesraw" in output.__dict__
            or "row" in owner.__dict__ or "write" in metadata.__dict__
            or type(owner.dll) is not ct.CDLL
            or not isinstance(getattr(owner.dll, "_handle", None), int)):
        return None
    return module.bind_repair_sink(owner)


@contextmanager
def repair_outputs(edu_path,wav_path):
    dll=library()
    if dll is None or not hasattr(dll,'listening_dsp_repair_output_row'):
        with edu_path.open('w',encoding='utf-8') as metadata,wave.open(str(wav_path),'wb') as output:
            yield metadata,output
        return
    # Stages are already private files created by repair_key_waiting_wav.
    # Source handles outlive the duplicated native handles; all close before
    # the caller's stamp validation and publication/cleanup.
    with edu_path.open('wb') as edu,wav_path.open('wb') as wav:
        output=Output(dll,wav,edu)
        try:
            yield Metadata(output),Wave(output)
            output.finish()
        finally:output.destroy()
