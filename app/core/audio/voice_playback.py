# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Live voice reproduction using the SDR# decoder's quality/AGC rules."""
from collections import deque
import math

import numpy as np

from core.audio import independent_ambe
from core.audio.plc import PitchConcealer
from core.audio.ambe_adapter import fec_demod_blocks, fec_demod_with_errors
from core.crypto.pn_sequence import generate_pn_sequence_196
from core.crypto.secret_voice import descramble_burst
from core.protocol.voice_gaps import MAX_FILLED_FRAMES
from core.audio.reception_quality import ReceptionQuality
from core.protocol.voice_codec import AMBE2, RALCWI, RALCWI_STATUS, voice_codec, trusted_voice_control
from core.audio import independent_ralcwi
from core.audio.listening_enhance import agc_params


# Starting gain for a channel's first call: the median speech gain measured on
# real STD-T98 calls (about +10 dB). Later calls continue the channel's gain.
INITIAL_SPEECH_AGC_GAIN = 3.2

# 8 -> 48 kHz interpolation filter ("hq_resampler"): Kaiser-windowed sinc,
# 32 taps per phase, cutoff 4 kHz. Flat to ~3.4 kHz, the 8k-f images from
# ~4.5 kHz up are ~70 dB down (linear interpolation leaves them 9-19 dB down
# for 2-3 kHz speech). Delay 2 ms.
UPSAMPLE_TAPS_PER_PHASE = 32

# Speech AGC: a voice block with this many Golay errors (e0+e1, below the FEC-bad rule) does
# not move the gain, nor do concealed / repeated / muted blocks (SpeechAgc.process hold).
AGC_HOLD_ERRORS = 5
# Reception-quality muting ("playback_quality_min_percent"). The share of good 20 ms blocks in
# the last 0.5 s (reception_quality.SHORT_WINDOW_BLOCKS) below the minimum attenuates the voice:
# -6 dB just below it, down to -20 dB at 30 points below, silence beyond that. It returns to full
# level only at the minimum + 10 points, and every level change is a 30 ms ramp. (It used to be
# silence at once, judged over 2 s: late to start, late to end, and a hard cut.)
QUALITY_HYSTERESIS_POINTS = 10
QUALITY_MUTE_BELOW_POINTS = 30
QUALITY_ATTENUATION_DB = (-6.0, -20.0)
QUALITY_RAMP_SAMPLES = 240


def _interpolation_filter(factor, taps_per_phase=UPSAMPLE_TAPS_PER_PHASE, cutoff_hz=4000.0, rate_hz=48000.0, beta=7.0):
    n = factor * taps_per_phase
    t = np.arange(n) - (n - 1) / 2
    h = 2 * cutoff_hz / rate_hz * np.sinc(2 * cutoff_hz / rate_hz * t) * np.kaiser(n, beta)
    h *= factor / h.sum()
    # phases[p][k] = h[p + factor*k]: output sample n*factor+p = sum_k phases[p][k] * x[n-k]
    return np.stack([h[p::factor] for p in range(factor)])


_INTERPOLATION_FILTERS = {}


def _soft_fec(quality, block_count):
    """(blocks, [(c0, total)]) from a voice packet's "soft_fec", or None."""
    soft = quality.get("soft_fec")
    try:
        payload = bytes.fromhex(soft["blocks"])
        errors = [(int(c0), int(total)) for c0, total in soft["errors"]]
    except (TypeError, KeyError, ValueError):
        return None
    if len(payload) != 9 * block_count or len(errors) != block_count:
        return None
    return [payload[i:i+9] for i in range(0, len(payload), 9)], errors


class SpeechAgc:
    """SDR# SpeechAgc: 50ms envelope, 20ms attack, 800ms release."""
    def __init__(self, gain=1.0, native=True):
        self.gain = float(gain)
        self._native_enabled = native
        self.new_segment()

    def new_segment(self):
        self.env = 0.0
        self.fast_left = 4000

    def process(self, pcm, hold=None, params=None):
        """``params`` (listening_enhance.agc_params): target / max_gain / floor / release; None = the built-in values.
        ``hold``: per 20 ms block (160 samples), True = keep the gain and envelope as they
        are. Concealed or error-heavy blocks are not speech the AGC should follow: following
        them raised error noise by up to +21 dB and then left real speech mis-levelled."""
        if self._native_enabled and len(pcm):
            from core.audio.listening_dsp import speech_process
            native = speech_process(self, pcm, hold, params)
            if native is not None:
                return native
        out = np.empty(len(pcm), dtype=np.int16)
        params = params or {}
        target, max_gain, floor = params.get('target', .12), params.get('max_gain', 11.2), params.get('floor', .01)
        env_a, attack, release, fast = [1-math.exp(-1/(s*8000)) for s in (.05, .02, params.get('release', .8), .1)]
        for i, sample in enumerate(pcm):
            x = float(sample) / 32768
            if not (hold and i // 160 < len(hold) and hold[i // 160]):
                self.env += env_a * (x*x - self.env)
                rms = math.sqrt(self.env)
                if rms > floor:
                    want = min(max_gain, max(.25, target / rms))
                    a = attack if want < self.gain else (fast if self.fast_left > 0 else release)
                    self.gain += a * (want - self.gain)
                self.fast_left = max(0, self.fast_left - 1)
            y = x * self.gain
            if abs(y) > .85:
                y = math.copysign(.85 + .15 * math.tanh((abs(y)-.85)/.15), y)
            out[i] = min(32767, max(-32768, int(y * 32768)))
        return out


class VoicePlayback:
    def __init__(self, engine=None, fec=None, agc_gain=1.0):
        # The shared factory selects independent regenerated-phase synthesis
        # for live playback, secret replay, recordings and offline listening.
        # ``engine`` may be injected for tests; otherwise it is created on first use.
        self.engine = engine
        self._engine_injected = engine is not None
        self.fec = fec or fec_demod_with_errors
        self.crc_window = deque(maxlen=25)
        self.secret = None
        self.data_run = 0
        self.in_data = False
        self.last_good = None
        self.conceal_run = 0
        # "pitch_plc": pitch-period concealment; always fed, used only when on.
        self.plc = PitchConcealer()
        # A new call continues the channel's speech gain (SDR# keeps one AGC per
        # channel); restarting at 1x left every call's first ~0.5 s ~4 dB quiet.
        self.agc = SpeechAgc(agc_gain)
        self.previous_sample = 0
        self.key = None
        self.pn = None
        self.last_reason = "Playing"
        self.voice_quality = deque(maxlen=80)
        self.key_mismatch = False
        self.analysis_key = None
        # The codec keeps repeat/mute state across frames, so lost bursts are fed to
        # it as missing frames before the next burst; their PCM waits here for
        # conceal_missing(). None engine (decoder unavailable) plays silence.
        self.ambe2_lost_pcm = None
        self.ambe2_prefed = 0
        self._engine_unavailable = False
        self._engine_choice = "auto"
        self.vocoder_error = None
        self._ralcwi_choice = "auto"
        self.recording_actions = []
        self.reception = ReceptionQuality()
        self.quality_low = False      # below the playback quality minimum (with hysteresis)
        self.quality_target = 1.0     # speaker gain the reception quality asks for
        self.quality_gain = 1.0       # gain at the end of the last output (ramped toward the target)
        self.codec = AMBE2
        self.ralcwi = None
        self.ralcwi_metadata = {}
        self._ralcwi_secondary_secret = False
        self._ralcwi_seen = 0

    @property
    def ambe2(self):
        return self.engine

    def _engine(self, options=None):
        shelf = bool((options or {}).get("ambe_high_band_shelf", True))
        choice = (options or {}).get("playback_engine", "auto")
        if not self._engine_injected and choice != self._engine_choice:
            self._drop_engine()
            self._engine_choice = choice
            self._engine_unavailable = False
            self.vocoder_error = None
            self.last_good = None
            self.plc.reset()
            self.ambe2_prefed = 0
            self.fir_history = None
        if self.engine is None and not self._engine_unavailable:
            try:
                if choice != "auto":
                    from core.audio.vocoders import LiveVocoder
                    self.engine = LiveVocoder(choice)
                elif independent_ambe.available():
                    self.engine = independent_ambe.IndependentAmbe(shelf=shelf)
                else:
                    raise ImportError("Decoder unavailable")
            except Exception as exc:
                self._engine_unavailable = True
                self.vocoder_error = str(exc)
                self.last_reason = "Decoder unavailable: " + str(exc)
        if self.engine is not None and hasattr(self.engine, "set_shelf"):
            self.engine.set_shelf(shelf)
        return self.engine

    def _drop_engine(self):
        engine, self.engine = getattr(self, "engine", None), None
        if engine is not None and hasattr(engine, "close"):
            engine.close()

    def close(self):
        self._drop_engine()
        if hasattr(self, 'ralcwi'):
            self._drop_ralcwi()

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass  # Interpreter shutdown or a worker that has already exited.

    def decode(self, packet, key=0, options=None, payloads_2450=None):
        options = options or {}
        self.recording_actions = []
        codec = voice_codec(packet.quality)
        if codec != self.codec:
            if not self._engine_injected:
                self._drop_engine()
                self._engine_unavailable = False
            self.previous_sample = 0
            self.fir_history = None
            self.last_good = None
            self.conceal_run = 0
            self.plc.reset()
            self.ambe2_lost_pcm = None
            self.ambe2_prefed = 0
            self.voice_quality.clear()
            self.key_mismatch = False
            self.agc.new_segment()
            self._drop_ralcwi()
            self.secret = None
            self.codec = codec
            self._ralcwi_secondary_secret = False
            self._ralcwi_seen = 0
        if codec == RALCWI:
            return self._decode_ralcwi(packet, options), []
        if codec != AMBE2:
            self.last_reason = RALCWI_STATUS
            self.recording_actions = ["UNAVAILABLE"] * 4
            return np.zeros(640, dtype=np.int16), []
        engine = self._engine(options)
        self.ambe2_lost_pcm = None
        from core.audio.receive_control import prepare_packet
        quality, listening, crc, parity, mask = prepare_packet(self, packet, key, options)
        self.crc_window.append(bool(crc))
        raw_blocks = [packet.payload[i:i+9] for i in range(0, len(packet.payload), 9)] if packet.payload_format == 1 else []
        try:
            reports = (fec_demod_blocks(raw_blocks) if self.fec is fec_demod_with_errors   # one C call
                       else [self.fec(block) for block in raw_blocks])
        except ImportError:
            reports = []  # unavailable codec/FEC: retain timing without claiming healthy input
        soft_fec = _soft_fec(quality, len(raw_blocks)) if (raw_blocks and options.get("soft_voice_fec", True)
                                                           and engine is not None) else None
        soft_blocks = soft_fec[0] if soft_fec else None
        bad_blocks = [report.bad for report in reports] if reports else [None] * len(raw_blocks)
        if soft_blocks and hasattr(engine, "soft_quality_bad"):
            for index, (raw, soft) in enumerate(zip(raw_blocks, soft_blocks)):
                bad = engine.soft_quality_bad(raw, soft)
                if bad is not None:
                    bad_blocks[index] = bad
        self.reception.observe(quality, bad_blocks or [None] * (len(packet.payload) // 7))
        self._update_quality_target(options, listening)
        from core.audio.listening_dsp import packet_gate, pending_loss
        gate = packet_gate(self, listening, key, options.get("noise_suppression", True), mask)
        if gate is not None:
            squelch, mute, reset_audio, skip_decode, self.last_reason = gate
        else:
            # Fully muted only once the fade to silence has finished; until then it is decoded and faded.
            low = self.quality_target == 0.0 and self.quality_gain == 0.0
            squelch = not listening and options.get("noise_suppression", True)
            # Until a healthy SACCH identifies plain/secret, decoding raw AMBE can
            # play encrypted data as noise. Legacy packets still identify the call
            # immediately because their quality defaults to trusted above.
            unknown_call = self.secret is None
            locked = unknown_call or (self.secret is True and not key) or self.key_mismatch
            # Key waiting is mandatory, including when noise suppression is off.
            key_wait = unknown_call or (self.secret is True and not key)
            mute = low or self.in_data or key_wait or (squelch and self.key_mismatch)
            self.last_reason = "Data" if self.in_data or not any(mask) else "Reception muted" if low or self.quality_target == 0.0 else "Key mismatch" if squelch and self.key_mismatch else "Call state pending" if unknown_call else "Key required" if key_wait else "Reception attenuated" if self.quality_low else "Playing"
            reset_audio = low or self.in_data or locked
            skip_decode = (mute and not self.key_mismatch) or not any(mask)
        if reset_audio:
            self.last_good = None
            self.conceal_run = 0
            self.plc.reset()
        # Low-reception/data/key-wait audio has no speaker output in the plugin.
        # Keep time in recordings without spending native decoder/AGC work on it.
        # A rejected key still needs healthy decoded samples so it can recover.
        if skip_decode:
            self.recording_actions = ["FORCED_MUTE" if voice else "NONVOICE" for voice in mask]
            if engine is not None:
                # Muted: the codec skips this time and the lost bursts play as silence.
                lost = pending_loss(quality.get("missed", 0), self.ambe2_prefed, MAX_FILLED_FRAMES)
                self.ambe2_lost_pcm = np.zeros(lost * 640, dtype=np.int16) if lost else None
            self.ambe2_prefed = 0
            size = 9 if packet.payload_format == 1 else 7
            return np.zeros((len(packet.payload)//size)*160,dtype=np.int16), payloads_2450 or []
        if engine is not None:
            # Lost bursts before this one, unless conceal_missing() already fed them.
            lost = pending_loss(quality.get("missed", 0), self.ambe2_prefed, MAX_FILLED_FRAMES)
            if lost > 0:
                self.ambe2_lost_pcm = engine.missing(4 * lost)
            self.ambe2_prefed = 0
        # "soft_voice_fec": the protocol service's soft-decision C0/C1 codewords.
        # The codec takes its parameters from them and rates the frame by their
        # distance to the received bits (HR-PUBLIC-ALLFRAMES-SOFT-v1).
        # Secret calls descramble the received (hard) 2450 parameters; the codec then
        # decodes those with the frame's channel quality.
        packed = ([report.payload for report in reports] if reports else [bytes(7)] * len(raw_blocks)) if raw_blocks else payloads_2450
        if packed is None:
            packed = [packet.payload[i:i+7] for i in range(0, len(packet.payload), 7)]
        if self.secret is True and key:
            if self.key != key:
                self.key, self.pn = key, generate_pn_sequence_196(key)
            decoded_payloads = descramble_burst(packed, self.pn)
        else:
            decoded_payloads = packed
        descrambled = self.secret is True and key
        output, hold = [], []
        errors = ([total for _, total in soft_fec[1]] if soft_fec
                  else [report.total_errors for report in reports] if reports else [])
        for i, payload in enumerate(decoded_payloads):
            if not mask[i % 4]:
                self.recording_actions.append("NONVOICE")
                output.append(np.zeros(160, dtype=np.int16))
                hold.append(True)
                continue
            action = None
            if engine is None:
                pcm = np.zeros(160, dtype=np.int16)      # no decoder: silence, timing kept
            else:
                soft_block = soft_blocks[i] if soft_blocks else None
                if raw_blocks and not descrambled:
                    pcm, action = engine.decode_raw(raw_blocks[i], soft_block)
                elif raw_blocks:
                    pcm, action = engine.decode_info(payload, raw_blocks[i], soft_block)
                else:
                    pcm, action = engine.decode_clean(payload)
            pcm = np.asarray(pcm, dtype=np.int16)
            if len(pcm) != 160:
                raise ValueError("AMBE decoder must return 160 samples.")
            self.recording_actions.append("FORCED_MUTE" if mute else "UNAVAILABLE" if engine is None else action)
            if crc and parity:
                from core.audio.listening_dsp import voice_statistics
                statistics = voice_statistics(pcm)
                if statistics is None:
                    values = pcm.astype(np.float64)
                    rms = math.sqrt(float(np.mean(values*values)))
                    zcr = np.count_nonzero(np.diff(np.signbit(values)))/160
                    statistics = (rms, zcr)
                self.voice_quality.append(statistics)
            from core.audio.listening_dsp import block_policy
            policy = block_policy(self, action, mute, squelch,
                options.get("crc_concealment", True), options.get("pitch_plc", True),
                i < len(errors) and errors[i] >= AGC_HOLD_ERRORS)
            if policy is not None:
                operation, held, self.conceal_run = policy
                hold.append(held)
                if operation == 0:
                    pcm = np.zeros(160, dtype=np.int16)
                    self.plc.reset()
                elif operation == 1:
                    self.plc.push(pcm)
                elif operation in (2, 3):
                    pcm = self.plc.push(pcm).astype(np.int16)
                    if operation == 2:
                        self.last_good = pcm.copy()
                elif operation == 4:
                    pcm = self.plc.conceal(160).astype(np.int16)
                elif operation == 5:
                    from core.audio.listening_dsp import decay_blocks
                    faded = decay_blocks(self.last_good, self.conceal_run - 1, 1, True)
                    if faded is not None:
                        pcm = faded[0]
                    else:
                        pcm = self.last_good.astype(np.float64) * (.8 ** self.conceal_run)
                        pcm[:32] *= np.arange(32)/32
                        pcm[-32:] *= np.arange(31,-1,-1)/32
                        pcm = pcm.astype(np.int16)
                else:
                    pcm = np.zeros(160, dtype=np.int16)
            else:
                # The codec reports REPEAT/MUTED for frames it concealed itself.
                bad = action in ("REPEAT", "MUTED", "ERASURE", "UNAVAILABLE", "ERROR", "UNSUPPORTED")
                hold.append(bool(mute or bad or (i < len(errors) and errors[i] >= AGC_HOLD_ERRORS)))
                pitch_plc = options.get("pitch_plc", True) and options.get("crc_concealment", True)
                if mute or action in ("UNAVAILABLE", "ERROR", "UNSUPPORTED"):
                    pcm = np.zeros(160, dtype=np.int16)
                    self.plc.reset()
                elif not squelch:
                    self.plc.push(pcm)
                elif not bad:
                    pcm = self.plc.push(pcm).astype(np.int16)  # cross-fades out of a gap
                    self.last_good = pcm.copy()
                    self.conceal_run = 0
                else:
                    self.conceal_run += 1
                    if options.get("crc_concealment", True) and self.conceal_run <= 3:
                        pcm = self.plc.push(pcm).astype(np.int16)  # keep the codec's repeat/comfort waveform
                    elif pitch_plc:
                        pcm = self.plc.conceal(160).astype(np.int16)
                    elif options.get("crc_concealment", True) and self.last_good is not None and self.conceal_run <= 6:
                        from core.audio.listening_dsp import decay_blocks
                        faded = decay_blocks(self.last_good, self.conceal_run - 1, 1, True)
                        if faded is not None:
                            pcm = faded[0]
                        else:
                            pcm = self.last_good.astype(np.float64) * (.8 ** self.conceal_run)
                            pcm[:32] *= np.arange(32)/32
                            pcm[-32:] *= np.arange(31,-1,-1)/32
                            pcm = pcm.astype(np.int16)
                    else:
                        pcm = np.zeros(160, dtype=np.int16)
            output.append(pcm)
        # SACCH plaintext is authoritative. Only reject a candidate key based on
        # a sufficient healthy voice window, using the plugin's RMS/ZCR thresholds.
        from core.audio.listening_dsp import key_quality
        if not key_quality(self, listening):
            if self.secret is False:
                self.key_mismatch = False
            elif not listening and len(self.voice_quality) >= 30:
                maximum = max(rms for rms,_ in self.voice_quality)
                active = [zcr for rms,zcr in self.voice_quality if rms > maximum*.20]
                if len(active) >= 30:
                    self.key_mismatch = sum(zcr < .18 for zcr in active)/len(active) < .15
        pcm = np.concatenate(output) if output else np.zeros(0, dtype=np.int16)
        if options.get("speaker_agc", True):
            pcm = self.agc.process(pcm, hold=hold, params=agc_params(options))
        self.vocoder_error = self.vocoder_error or getattr(engine, "error", None)
        if self.vocoder_error:
            self.last_reason = "Decoder unavailable: " + self.vocoder_error
        return self._apply_quality_gain(pcm), packed

    def _update_quality_target(self, options, listening):
        """Speaker gain from the reception quality of the last 0.5 s (see QUALITY_*)."""
        minimum = options.get("playback_quality_min_percent", options.get("crc_min_percent", 0)) or 0
        percent = self.reception.short_percent
        if not listening and minimum > 0:
            from core.audio.listening_dsp import quality_target
            if quality_target(self, minimum, percent, self.reception.counts["received"], listening,
                              QUALITY_HYSTERESIS_POINTS, QUALITY_MUTE_BELOW_POINTS, *QUALITY_ATTENUATION_DB):
                return
        if listening or minimum <= 0 or self.reception.counts["received"] < 5 or percent is None:
            self.quality_low = False
        elif self.quality_low:
            self.quality_low = percent < minimum + QUALITY_HYSTERESIS_POINTS
        else:
            self.quality_low = percent < minimum
        if not self.quality_low:
            self.quality_target = 1.0
            return
        depth = max(0.0, (minimum - percent) / QUALITY_MUTE_BELOW_POINTS)
        if depth >= 1.0:
            self.quality_target = 0.0
        else:
            top, bottom = QUALITY_ATTENUATION_DB
            self.quality_target = 10 ** ((top + (bottom - top) * depth) / 20)

    def _apply_quality_gain(self, pcm):
        """Scale by the reception-quality gain, ramping from the last level over 30 ms."""
        start, target = self.quality_gain, self.quality_target
        if start == 1.0 and target == 1.0 or not len(pcm):
            return pcm
        from core.audio.listening_dsp import quality_gain
        native = quality_gain(self, pcm, QUALITY_RAMP_SAMPLES)
        if native is not None:
            return native
        ramp = min(len(pcm), QUALITY_RAMP_SAMPLES)
        gain = np.full(len(pcm), target)
        gain[:ramp] = start + (target - start) * (np.arange(1, ramp + 1) / QUALITY_RAMP_SAMPLES)
        self.quality_gain = float(gain[-1]) if ramp < QUALITY_RAMP_SAMPLES else target
        return np.clip(np.round(np.asarray(pcm, np.float64) * gain), -32768, 32767).astype(np.int16)

    def _decode_ralcwi(self, packet, options):
        """Native receiver dispatch; no AMBE FEC, key search or descrambling."""
        choice = options.get('ralcwi_playback_engine', 'auto')
        if choice != self._ralcwi_choice:
            self._drop_ralcwi()
            self._ralcwi_choice = choice
        # Auxiliary comparisons explicitly select ralcwi_ai / ralcwi_lut; a
        # saved live preference must never make every comparison row identical.
        if choice != 'auto' and 'ralcwi_ai' not in options:
            from core.analysis.ralcwi_comparison import decoder_options
            options = {**options, **decoder_options(choice)}
        q = packet.quality or {}
        first = self._ralcwi_seen == 0
        self._ralcwi_seen += 1
        missed = q.get('missed', 0)
        valid_missed = type(missed) is int and missed >= 0
        gap = min(missed, independent_ralcwi.MAX_GAP_PACKETS) if valid_missed and not first else 0
        if not options.get('fill_lost_frames', True):
            gap = 0
        self.crc_window.append(bool(q.get('crc_ok', True)))
        self.reception.observe(q, [None]*4)  # Empirical table checks are not AMBE FEC.
        if trusted_voice_control(q):
            self.secret = packet.call_stat == 1
        from core.analysis.ralcwi_recording import privacy_control
        sacch = q.get('sacch') or {}
        hint = privacy_control({'type': 'frame', 'F': 1, 'codec': RALCWI,
                                'rich': {'parityOK': q.get('parity_ok'), 'M': q.get('mode')},
                                'sacch': {'crcOK': q.get('crc_ok'), 'msgType': sacch.get('MsgType'),
                                          'callStat': sacch.get('CallStat'), 'userCode': sacch.get('UserCode'),
                                          'makerCode': sacch.get('MakerCode')}})
        # A known secondary secret signature suppresses audio conservatively;
        # it does not change SACCH identity, generic CallStat or recording headers.
        self._ralcwi_secondary_secret |= hint is True
        reason = None
        if not independent_ralcwi.enabled(options):
            reason = 'RALCWI（再生OFF）'
        elif self.secret or self._ralcwi_secondary_secret:
            reason = 'RALCWI（秘話未対応）'
        elif self.secret is None:
            reason = 'RALCWI（通話識別待ち）'
        elif q.get('parity_ok', True) and q.get('mode', 3) != 3:
            reason = 'Data' if q.get('mode') == 0 else 'RALCWI（音声・データ混在は未対応）'
        if reason:
            self._drop_ralcwi()  # Discard pending plaintext/PLC at a privacy/data boundary.
            self.ralcwi_metadata = dict(codec=RALCWI, compatible_speech_decoder=False,
                                        hardware_evaluation='on_hold', reason=reason)
            self.last_reason = reason
            self.recording_actions = ['FORCED_MUTE']*4
            return np.zeros((1+gap)*640, np.int16)
        try:
            if not valid_missed:
                raise ValueError('RALCWIの欠落情報が不正です')
            if packet.payload_format != 1 or len(packet.payload) != 36:
                raise ValueError('RALCWIの受信ペイロード形式が不正です')
            starting = self.ralcwi is None
            if starting:
                self.ralcwi = self._new_ralcwi(options)
            soft = None
            if options.get('ralcwi_soft_fec') and q.get('soft_bits'):
                from core.protocol.frame_layout import unpack_soft_bits
                soft = unpack_soft_bits(q['soft_bits'], 8*len(packet.payload))
            pcm = self.ralcwi.feed(packet.payload, gap, soft=soft)
            if starting and gap:
                pcm = np.concatenate((np.zeros(gap*640, np.int16), pcm))
            self.ralcwi_metadata = self.ralcwi.metadata
            self.recording_actions = self.ralcwi.packet_actions
            self.last_reason = self.ralcwi.metadata.get('label') or independent_ralcwi.LABEL
            if not len(pcm):
                self.last_reason += '・先読み中'
            if options.get('speaker_agc', True):
                pcm = self.agc.process(pcm, params=agc_params(options))
            return pcm
        except (ImportError, OSError, ValueError, KeyError) as exc:
            self._drop_ralcwi()
            self.last_reason = 'RALCWI（デコーダー利用不可）: '+str(exc)
            self.recording_actions = ['UNAVAILABLE']*4
            self.ralcwi_metadata = dict(codec=RALCWI, error=str(exc), compatible_speech_decoder=False,
                                        hardware_evaluation='on_hold')
            return np.zeros((1+gap)*640, np.int16)

    @staticmethod
    def _new_ralcwi(options):
        """The RALCWI decoder for one call. ``ralcwi_ai`` (set by the 記録確認ツール's library playback)
        selects the RALCWI AI neural decoder. Live audio and recorded WAVs use it too when the audio
        setting ralcwi_ai_live allows and its worker is already running; otherwise the test synthesis."""
        from core.audio import neural_ralcwi
        if options.get('ralcwi_ai'):
            return neural_ralcwi.NeuralRalcwi(options)
        # An explicit False (RALCWIデコーダ比較's 符号表 row, library playback without RALCWI AI) always
        # means the codebook's test synthesis, never the live RALCWI AI choice below.
        if 'ralcwi_ai' not in options and neural_ralcwi.live_enabled(options) and neural_ralcwi.live_worker_ready():
            return neural_ralcwi.NeuralRalcwi(options)
        return independent_ralcwi.IndependentRalcwi(options)

    def _drop_ralcwi(self):
        """Forget the call's decoder; a worker-backed one also releases its session."""
        old, self.ralcwi = self.ralcwi, None
        if old is not None and hasattr(old, 'close'):
            old.close()

    def finish_ralcwi(self, options=None):
        if self.ralcwi is None:
            return np.zeros(0, np.int16)
        pcm = self.ralcwi.finish()
        self.recording_actions = self.ralcwi.last_actions
        self.ralcwi_metadata = self.ralcwi.metadata
        return self.agc.process(pcm, params=agc_params(options)) if (options or {}).get('speaker_agc', True) else pcm

    def conceal_missing(self, frames, options=None):
        """8 kHz PCM standing in for ``frames`` lost bursts (4 x 20 ms each).

        Same concealment as a CRC-bad block: the last good speech fades over at
        most six blocks, then silence. Keeps the call's timing on the speaker.
        """
        options = options or {}
        if self.codec == RALCWI:
            # RALCWI.feed consumes the packet's missing-burst count itself.
            # Never initialize an AMBE decoder for RALCWI concealment.
            return np.zeros(0, np.int16)
        output = []
        engine = self._engine(options)
        if engine is not None and frames > 0:
            # The codec conceals lost frames itself (repeat, then comfort noise).
            # Live: decode() already fed them. Offline render calls this first.
            if self.ambe2_lost_pcm is not None:
                pcm = self.ambe2_lost_pcm[:int(frames) * 640]
                self.ambe2_lost_pcm = None
            else:
                pcm = engine.missing(4 * int(frames))
                self.ambe2_prefed = int(frames)
            self.conceal_run += int(frames) * 4
            output.append(pcm)
            frames = 0
        if options.get("pitch_plc", True) and options.get("crc_concealment", True) and frames > 0:
            self.conceal_run += int(frames) * 4
            output.append(self.plc.conceal(int(frames) * 640).astype(np.int16))
            frames = 0
        from core.audio.listening_dsp import decay_blocks
        faded = decay_blocks(self.last_good, self.conceal_run, max(0, int(frames)) * 4,
                             options.get("crc_concealment", True))
        if faded is not None:
            if len(faded[0]):
                output.append(faded[0])
            self.conceal_run = faded[1]
        else:
            for _ in range(max(0, int(frames)) * 4):
                if options.get("crc_concealment", True) and self.last_good is not None and self.conceal_run < 6:
                    self.conceal_run += 1
                    pcm = self.last_good.astype(np.float64) * (.8 ** self.conceal_run)
                    pcm[:32] *= np.arange(32)/32
                    pcm[-32:] *= np.arange(31,-1,-1)/32
                    output.append(pcm.astype(np.int16))
                else:
                    output.append(np.zeros(160, dtype=np.int16))
        pcm = np.concatenate(output) if output else np.zeros(0, dtype=np.int16)
        if options.get("speaker_agc", True) and np.any(pcm):
            pcm = self.agc.process(pcm, hold=[True] * (len(pcm) // 160), params=agc_params(options))   # all concealment
        pcm = self._apply_quality_gain(pcm)
        return pcm

    def upsample(self, pcm, factor=6, hq=False):
        """Continuous linear interpolation instead of zero-order hold, or with
        ``hq`` the polyphase FIR interpolator (history kept across calls)."""
        if not len(pcm):
            return b""
        history = getattr(self, "fir_history", None)
        if hq:
            phases = _INTERPOLATION_FILTERS.get(factor)
            if phases is None:
                phases = _INTERPOLATION_FILTERS[factor] = _interpolation_filter(factor)
            taps = phases.shape[1]
            if history is None or len(history) != taps - 1:
                history = np.full(taps - 1, float(self.previous_sample))
            from core.audio.listening_dsp import interpolate
            native = interpolate(pcm, factor, phases, history, self.previous_sample)
            if native is not None:
                result, self.fir_history, self.previous_sample = native
                return result
            samples = np.concatenate((history, np.asarray(pcm, dtype=np.float64)))
            self.fir_history = samples[-(taps - 1):]
            self.previous_sample = int(pcm[-1])
            out = np.empty((len(pcm), factor))
            for p in range(factor):
                out[:, p] = np.convolve(samples, phases[p], "valid")
            return np.clip(np.rint(out.ravel()), -32768, 32767).astype("<i2").tobytes()
        from core.audio.listening_dsp import interpolate
        native = interpolate(pcm, factor, None, None, self.previous_sample)
        if native is not None:
            result, self.fir_history, self.previous_sample = native
            return result
        self.fir_history = None
        samples = np.concatenate(([self.previous_sample], pcm)).astype(np.float64)
        self.previous_sample = int(pcm[-1])
        positions = np.arange(len(pcm)*factor, dtype=np.float64)/factor
        return np.interp(positions, np.arange(len(samples)), samples).astype("<i2").tobytes()
