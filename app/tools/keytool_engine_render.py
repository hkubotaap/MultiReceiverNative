# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Render an explicitly selected recording engine, isolated from the native UI.

stdout is JSON-lines carrying little-endian 48 kHz int16 mono PCM as hex.
All model/codec chatter goes to stderr. The native owner kills the entire job
on cancellation, including any neural workers.
"""
import contextlib
import json
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def render(request, emit):
    import numpy as np
    from core.audio.offline_render import load_edu_rows, render_chunks
    from core.audio.voice_playback import VoicePlayback, INITIAL_SPEECH_AGC_GAIN
    from core.audio.vocoders import engine_ids
    path = Path(request['raw'])
    data = path.read_bytes()
    header = {b'T98RAW01': 32, b'T98RAW02': 48, b'T98RAW03': 52}.get(data[:8])
    if header is None or len(data) < header:
        raise ValueError('録音のヘッダーが不正です')
    blocks, size = struct.unpack_from('<II', data, 24)
    if blocks != 4 or size != 9 or (len(data)-header) % 36:
        raise ValueError('録音のフレーム形式が不正です')
    codec = 'ralcwi' if header == 52 and data[49] == 1 else 'ambe2'
    if header == 52 and data[49] not in (0, 1):
        raise ValueError('この録音形式のエンジン選択には対応していません')
    options = dict(request['options'])
    kind, field = ('ralcwi', 'ralcwi_playback_engine') if codec == 'ralcwi' else ('ambe', 'playback_engine')
    if options.get(field, 'auto') not in engine_ids(kind):
        raise ValueError('未知の再生エンジンです: ' + str(options.get(field)))
    frames = [[data[at+i:at+i+9] for i in range(0, 36, 9)] for at in range(header, len(data), 36)]
    rows = load_edu_rows(request.get('edu') or '')
    if rows is None or len(rows) != len(frames):
        rows = [dict(rich=dict(M=3, parityOK=True), sacch=dict(crcOK=True)) for _ in frames]
    rows = [dict(row, codec=codec) for row in rows]
    from core.audio.batch_vocoder import BATCH_ENGINES, prepare
    batch = codec == 'ambe2' and options.get(field) in BATCH_ENGINES
    adapter = None
    if batch:
        options['listen_preserve_audio'] = True
        adapter = prepare(options[field], frames, rows, request['key'], options, request.get('secret'))
    decoder = VoicePlayback(engine=adapter, agc_gain=INITIAL_SPEECH_AGC_GAIN)
    try:
        for _pcm8, pcm48 in render_chunks(frames, rows, request['key'], options,
                secret=request.get('secret'), first_chunk_frames=2, decoder=decoder):
            error = decoder.vocoder_error or (decoder.ralcwi_metadata or {}).get('error')
            engine = getattr(decoder, 'engine', None)
            error = error or getattr(engine, 'error', None)
            if error:
                raise RuntimeError(str(error))
            # Bound message size even if a look-ahead decoder releases a long tail.
            pcm = np.asarray(pcm48, dtype='<i2')
            for at in range(0, len(pcm), 96000):
                emit(dict(pcm=pcm[at:at+96000].tobytes().hex()))
    finally:
        decoder._drop_engine()
        decoder._drop_ralcwi()
    if batch and adapter.position != len(adapter.frames):
        raise RuntimeError('区間復号の音声をすべて再生に渡せませんでした')
    emit(dict(done=True))


def main():
    output = sys.stdout.buffer
    def emit(message):
        output.write((json.dumps(message, ensure_ascii=True) + '\n').encode('ascii'))
        output.flush()
    try:
        with contextlib.redirect_stdout(sys.stderr):
            request = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
            render(request, emit)
    except Exception as exc:
        emit(dict(error=str(exc)))
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
