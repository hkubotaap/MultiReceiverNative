# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Offline-only AMBE engines behind the recording player's normal voice chain.

First collect the exact INFO49 requests after FEC/key/recovery decisions. Decode
continuous segments in batches, then replay those PCM blocks through the same
loss filling, listening processing and upsampler. Missing/nonvoice time is kept.
"""
from types import SimpleNamespace
import numpy as np
from core.audio.vocoders import LiveVocoder

BATCH_ENGINES = frozenset(('neural-gpu-v2', 'ambe2-neurodec'))


class BatchVocoder(LiveVocoder):
    def __init__(self, name):
        from vendor.ambe2 import bitio
        self.name, self.bitio = name, bitio
        self.decoder = SimpleNamespace(worker=True)
        self.error = self.last_meta = None
        self.frames, self.cuts, self.pcm = [], set(), None
        self.position = 0

    def _decode(self, info, quality=(0, 0, False)):
        frame = self._frame(info, quality)
        bad = frame.failure or frame.e0 >= 4 or frame.e0 >= 2 and frame.e0+frame.e1 >= 6
        if self.pcm is None:
            self.frames.append(frame)
            return np.zeros(160, np.int16), 'MUTED' if bad else 'VOICE'
        if self.position >= len(self.frames) or frame != self.frames[self.position]:
            raise RuntimeError('区間復号と再生のフレーム対応が一致しません')
        result = self.pcm[self.position]
        self.position += 1
        return result

    def missing(self, frames20):
        if self.pcm is None and frames20:
            self.cuts.add(len(self.frames))
        return np.zeros(int(frames20)*160, np.int16)

    def synthesize(self):
        from core.analysis.codec_comparison import create_decoder
        self.pcm = [(np.zeros(160, np.int16), 'MUTED') for _ in self.frames]
        decoder = None
        try:
            # A helper owns this shared worker exclusively; no live stream uses it.
            decoder = create_decoder(self.name)
            groups = [[]]
            for index, frame in enumerate(self.frames):
                if index in self.cuts and groups[-1]:
                    groups.append([])
                bad = frame.failure or frame.e0 >= 4 or frame.e0 >= 2 and frame.e0+frame.e1 >= 6
                if not bad:
                    groups[-1].append(index)
            for number, group in enumerate(groups):
                if not group:
                    continue
                if number:
                    decoder.worker.reset()
                # v2 is causal and retains state across requests; its protocol
                # caps requests at 4096 frames. Neurodec needs each segment whole.
                limit = 4096 if self.name == 'neural-gpu-v2' else len(group)
                for start in range(0, len(group), limit):
                    indices = group[start:start+limit]
                    results = decoder.decode_many([self.frames[i] for i in indices])
                    if len(results) != len(indices):
                        raise ValueError('区間復号の出力フレーム数が一致しません')
                    for index, (pcm, action) in zip(indices, results):
                        pcm = np.asarray(pcm)
                        if pcm.dtype != np.int16 or pcm.shape != (160,) or action in ('ERROR', 'UNAVAILABLE'):
                            raise ValueError('区間復号エンジンが不正な音声を返しました')
                        self.pcm[index] = pcm.copy(), action
        finally:
            if decoder is not None:
                decoder.close()
                decoder.module.close_shared()

    def close(self):
        # Both VoicePlayback passes borrow the adapter; no worker remains here.
        pass


def prepare(name, frames, rows, key, options, secret):
    from core.audio.offline_render import render_chunks
    from core.audio.voice_playback import VoicePlayback, INITIAL_SPEECH_AGC_GAIN
    adapter = BatchVocoder(name)
    playback = VoicePlayback(engine=adapter, agc_gain=INITIAL_SPEECH_AGC_GAIN)
    try:
        for _ in render_chunks(frames, rows, key, options, secret=secret, decoder=playback):
            pass
    finally:
        playback.close()
    adapter.synthesize()
    return adapter
