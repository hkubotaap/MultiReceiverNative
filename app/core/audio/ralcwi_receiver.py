# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Call lifecycle for the receiver's integrated RALCWI decoder."""
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from core.audio.voice_playback import VoicePlayback
from core.protocol.voice_codec import trusted_voice_control

# Difference between the repeatable DJ-DP10 tail packets for keys 00001 and
# 00002. The trial renders in the 00001 reference domain.
TRIAL_XOR_00002_TO_00001 = bytes.fromhex(
    "10160446d2e20410a40e8000634c601020892a644c203883280b540be296123c79ed2000"
)


@dataclass
class _Call:
    decoder: VoicePlayback
    station: str
    last_seen: float
    options: dict
    converter: object = None


class LiveRalcwi:
    def __init__(self):
        self.calls = {}

    def feed(self, packet, now, options):
        q = packet.quality or {}
        station = str(q.get('csm') or '')
        call = self.calls.get(packet.channel_id)
        changed = (call is not None and trusted_voice_control(q) and call.decoder.secret is not None
                   and call.decoder.secret != (packet.call_stat == 1))
        if (call is None or now-call.last_seen > 2 or changed
                or station and call.station and station != call.station):
            call = self.calls[packet.channel_id] = _Call(VoicePlayback(), station, now, dict(options))
        call.last_seen = now
        call.station = station or call.station
        call.options = dict(options)
        pcm, _ = call.decoder.decode(packet, options=options)
        return pcm, call.decoder.last_reason

    def diagnostics(self, channel):
        decoder = self.calls[channel].decoder
        return dict(actions=decoder.recording_actions, reason=decoder.last_reason,
                    decoder=decoder.ralcwi_metadata)

    def upsample(self, channel, pcm, options):
        call = self.calls[channel]
        if call.converter is None:
            call.converter = VoicePlayback()
        return call.converter.upsample(pcm, 6, options.get('hq_resampler', True))

    def idle(self, now):
        for channel, call in tuple(self.calls.items()):
            if now-call.last_seen > .25:
                pcm = call.decoder.finish_ralcwi(call.options)
                if len(pcm):
                    yield channel, pcm
            if now-call.last_seen > 2:
                del self.calls[channel]

    def forget(self, channel=None):
        if channel is None:
            self.calls.clear()
        else:
            self.calls.pop(channel, None)


SUBFRAME = 160   # 20 ms at 8 kHz


def _chunk_actions(decoder, samples):
    """Per-20 ms actions of one decoded chunk. Research-decoded audio carries the decoder's own
    actions (RESEARCH_VOICE / CONCEALED); lost slots it prepends count as CONCEALED; output of a
    privacy/data/identity boundary, where no decoder is attached, is FORCED_MUTE silence."""
    count = samples // SUBFRAME
    if decoder is None:
        return ['FORCED_MUTE'] * count
    own = list(decoder.last_actions)[-count:] if count else []
    return ['CONCEALED'] * (count - len(own)) + own


def frame_quality(actions, samples):
    """記録確認's per-80 ms (ok, voice x4) from the per-20 ms actions, padded to whole frames:
    ok unless a subframe was concealed; voice False marks the muted boundary subframes, which like
    AMBE+2 data frames are silent but not errors ("repeat" must not fill them with earlier speech)."""
    frames = -(-samples // (4 * SUBFRAME))
    padded = list(actions)[:frames * 4] + ['CONCEALED'] * max(0, frames * 4 - len(actions))
    return [(all(a != 'CONCEALED' for a in padded[i:i + 4]), [a != 'FORCED_MUTE' for a in padded[i:i + 4]])
            for i in range(0, frames * 4, 4)]


def render_recording(path, cancelled=lambda: False, options=None, *, trial_key=None):
    """Read the raw codec identity and privacy metadata; use the live decoder.

    Only application behavior is verified. Hardware/audio-quality evaluation
    remains on hold. Original RAW/EDU files are never modified.
    """
    from core.analysis.ralcwi_recording import privacy_control, read_frames
    from core.analysis.recording_quality import load_rows, summarize_rows
    from core.audio.ralcwi_synth import paired_edu
    from core.audio.independent_ralcwi import LABEL
    from ipc.message_schema import VoiceBurstPacket, VOICE_FORMAT_RAW_3600
    from concurrent.futures import CancelledError
    if cancelled():
        return None, None
    frames = read_frames(path)
    with Path(path).open('rb') as stream:
        header = stream.read(52)
    edu = paired_edu(path)
    try:
        rows, malformed = load_rows(edu, cancelled) if edu else ([], 0)
    except CancelledError:
        return None, None
    if cancelled():
        return None, None
    summary = summarize_rows(rows, malformed)
    traffic = [r for r in rows if r.get('type') == 'frame' and r.get('F') == 1]
    aligned = (bool(edu) and not malformed and len(traffic) == len(frames)
               and all(r.get('codec') in (None, 'ralcwi') for r in traffic))
    if trial_key is None:
        if header[48] == 2 or summary.get('rsec') is True:
            raise ValueError('RALCWI秘話録音は試聴キー00001または00002を指定してください。')
    elif type(trial_key) is not int or trial_key not in (1, 2):
        raise ValueError('RALCWIの試験試聴は00001と00002に対応しています。')
    elif not aligned or summary.get('rsec') is not True:
        raise ValueError('試験試聴にはDJ-DP10の秘話副制御を確認できるRAWとEDUが必要です。')
    mask = TRIAL_XOR_00002_TO_00001 if trial_key == 2 else None
    if mask:
        from core.protocol.frame_layout import pack_soft_bits, unpack_soft_bits
        signs = 1 - 2 * np.unpackbits(np.frombuffer(mask, np.uint8)).astype(np.float32)
    decoder = VoicePlayback()
    settings = {**(options or {}), 'ralcwi_decode': True, 'speaker_agc': False, 'fill_lost_frames': True}
    out = []
    # A privacy/data boundary inside a call replaces the decoder; report every segment, not the last one.
    segments = []
    actions = []   # per 20 ms of the output: how the research decoder produced it (for 記録確認's CRC modes)
    for i, blocks in enumerate(frames):
        if cancelled():
            return None, None
        row = traffic[i] if aligned else {}
        sacch, rich = row.get('sacch') or {}, row.get('rich') or {}
        flag = sacch.get('callStat')
        if type(flag) is not int or flag not in (0, 1):
            flag = 0
        q = dict(codec='ralcwi', crc_ok=sacch.get('crcOK', True), parity_ok=rich.get('parityOK', True),
                 mode=rich.get('M', 3), missed=row.get('missed', 0),
                 **({'soft_bits': row['soft_bits']} if isinstance(row.get('soft_bits'), str) else {}),
                 sacch={'MsgType': sacch.get('msgType', 1), 'CallStat': flag,
                        'MakerCode': sacch.get('makerCode'), 'UserCode': sacch.get('userCode')})
        if not aligned and header[48] != 1:
            q['crc_ok'] = False  # Missing call identity is not evidence of plaintext.
        payload = b''.join(blocks)
        if trial_key is not None:
            if privacy_control(row) is True:
                # Explicit offline preview of this recognized format.
                q['sacch']['MakerCode'] = None
            if mask and q['mode'] == 3:
                payload = bytes(a ^ b for a, b in zip(payload, mask))
                soft = unpack_soft_bits(q.pop('soft_bits', None), len(mask) * 8)
                if soft is not None:
                    q['soft_bits'] = pack_soft_bits(soft * signs)
        packet = VoiceBurstPacket(i, 0, flag, 0, i, VOICE_FORMAT_RAW_3600, payload, q)
        pcm, _ = decoder.decode(packet, options=settings)
        out.append(pcm)
        actions.extend(_chunk_actions(decoder.ralcwi, len(pcm)))
        if decoder.ralcwi is not None and (not segments or segments[-1] is not decoder.ralcwi):
            segments.append(decoder.ralcwi)
    last = decoder.ralcwi
    tail = decoder.finish_ralcwi(settings)
    out.append(tail)
    actions.extend(_chunk_actions(last, len(tail)))
    decoder._drop_ralcwi()
    for segment in segments:   # a worker-backed decoder keeps its counts after closing its session
        if hasattr(segment, 'close'):
            segment.close()
    pcm = np.concatenate(out) if out else np.zeros(0, np.int16)
    totals = {}
    for segment in segments:
        for key, value in segment.metadata.items():
            if key in ('packets', 'valid', 'concealed', 'lost', 'voiced_subframes', 'check_failed',
                       'corrected', 'corrected_bits', 'silenced'):
                totals[key] = totals.get(key, 0) + value
    report = {'packets': len(frames), 'valid': 0, 'concealed': 0, 'voiced_subframes': 0,
              **decoder.ralcwi_metadata, 'label': LABEL, **(segments[-1].metadata if segments else {}),
              **totals, 'segments': len(segments), 'sample_rate': 8000, 'edu': aligned,
              'subframe_actions': actions}
    if trial_key is not None:
        report.update(trial_key=trial_key, reference_key=1)
    # Only a call with no decoded segment is an error: a call that merely ends on a
    # data/privacy/identity boundary still has the audio decoded before it.
    if not segments and frames:
        report['error'] = decoder.last_reason
    elif segments:
        report.pop('error', None)
    return pcm, report
