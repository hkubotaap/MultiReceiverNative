# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Closed-repair execution policy; native coordinator and preserved reference."""
import shutil
import os
import wave
from types import SimpleNamespace
from core.audio import metadata_json


def reference_wave_frames(path):
    with wave.open(str(path), "rb") as original:
        if (original.getnchannels(), original.getsampwidth(), original.getframerate()) != (1, 2, 8000):
            raise ValueError("Unexpected recording WAV format")
        return original.getnframes()


def reference_publish(wav_path, edu_path, wav_stage, edu_stage, backup, temporary):
    shutil.copyfile(wav_path, backup)
    os.replace(wav_stage, wav_path)
    try:
        os.replace(edu_stage, edu_path)
    except Exception:
        try:
            os.replace(backup, wav_path)
        except OSError as rollback:
            temporary.discard(backup)
            raise RuntimeError(f"Original WAV retained at {backup}; rollback failed") from rollback
        raise
    return True


def bindings():
    from core.audio import repair_sources, repair_stages, repair_input, repair_output, repair_job, repair_loop, repair_publish
    from core.audio.voice_playback import VoicePlayback, INITIAL_SPEECH_AGC_GAIN
    return SimpleNamespace(SourceSnapshot=repair_sources.SourceSnapshot, StageFiles=repair_stages.StageFiles,
        wave_frames=repair_sources.wave_frames, reference_wave_frames=reference_wave_frames,
        VoicePlayback=VoicePlayback, gain=INITIAL_SPEECH_AGC_GAIN,
        raw_source=repair_input.raw_source, text_source=repair_input.text_source,
        repair_outputs=repair_output.repair_outputs, RepairJob=repair_job.RepairJob,
        run_loop=repair_loop.run, publish=repair_publish.publish_repair,
        reference_publish=reference_publish)


def native_decoder():
    """The repair's decoder constructor: LivePlayback (the C core while it takes the frames; at the first one it
    does not, the call continues on VoicePlayback with its whole state: the same files as VoicePlayback), or None
    without the native core. The native repair loop decodes each frame through its C frame API."""
    from core.audio import native_playback
    if not native_playback.available():
        return None
    return lambda agc_gain: native_playback.LivePlayback(agc_gain)


def run(paths, key, options, packet, *, native=True):
    library = metadata_json.library() if native and type(options) is dict else None
    api = bindings()
    if native:
        from core.audio.voice_playback import VoicePlayback
        factory = native_decoder() if api.VoicePlayback is VoicePlayback else None   # keep an injected decoder
        if factory is not None:
            api.VoicePlayback = factory
    if library is not None and hasattr(library, "repair_execute"):
        # Execution is never replayed after entering the coordinator.
        return library.repair_execute(paths, key, options, packet, api)
    return reference(paths, key, options, packet, api)


def reference(paths, key, options, _packet, api):
    raw_path, edu_path, wav_path = paths
    SourceSnapshot, StageFiles, wave_frames = api.SourceSnapshot, api.StageFiles, api.wave_frames
    VoicePlayback, INITIAL_SPEECH_AGC_GAIN = api.VoicePlayback, api.gain
    raw_source, text_source, repair_outputs = api.raw_source, api.text_source, api.repair_outputs
    RepairJob, run_repair_loop, publish_repair = api.RepairJob, api.run_loop, api.publish
    with SourceSnapshot(paths) as sources, StageFiles() as temporary:
        samples=wave_frames(wav_path)
        if samples is None:
            with wave.open(str(wav_path), "rb") as original:
                if (original.getnchannels(), original.getsampwidth(), original.getframerate()) != (1, 2, 8000):
                    raise ValueError("Unexpected recording WAV format")
                samples = original.getnframes()
        stage = temporary.stage

        decoder = VoicePlayback(agc_gain=INITIAL_SPEECH_AGC_GAIN)
        decoder.secret = True
        settings = {**options, "listen_preserve_audio": False}
        wav_stage, edu_stage = stage(wav_path), stage(edu_path)
        with raw_source(raw_path) as raw, text_source(edu_path) as source, \
                repair_outputs(edu_stage,wav_stage) as (metadata,output):
            header = raw.read(52)
            job=RepairJob(output,header,samples)
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(8000)
            run_repair_loop(source, raw, metadata, output, job, decoder, key, settings, _packet)
        if not job.waited:
            return False
        sources.check()
        backup = stage(wav_path)
        if publish_repair(wav_path,edu_path,wav_stage,edu_stage,backup,temporary):
            return True
        shutil.copyfile(wav_path, backup)
        os.replace(wav_stage, wav_path)
        try:
            os.replace(edu_stage, edu_path)
        except Exception:
            try:
                os.replace(backup, wav_path)
            except OSError as rollback:
                temporary.discard(backup)
                raise RuntimeError(f"Original WAV retained at {backup}; rollback failed") from rollback
            raise
        return True
