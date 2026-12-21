# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import numpy as np
import pytest

from core.audio import listening_enhance as le
from core.audio.voice_playback import SpeechAgc
from core.ui import audio_options

RATE = 48000


def speech(seconds=2.0, noise=0):
    t = np.arange(int(RATE*seconds))/RATE
    voice = (np.sin(2*np.pi*200*t) + .5*np.sin(2*np.pi*1500*t))*3000*(np.sin(2*np.pi*3*t) > 0)
    rng = np.random.default_rng(1)
    return (voice + rng.normal(0, noise, len(t))).astype('<i2')


def run(enhancer, samples, chunk=3840):
    return np.frombuffer(b''.join(enhancer.process(samples[i:i+chunk].tobytes())
                                  for i in range(0, len(samples), chunk)), '<i2').astype(float)


def rms(x):
    x = np.asarray(x, dtype=np.float64)
    return float(np.sqrt(np.mean(x*x)))


def tone(hz, seconds=1.0, level=8000):
    t = np.arange(int(RATE*seconds))/RATE
    return (np.sin(2*np.pi*hz*t)*level).astype('<i2')


def test_defaults_return_the_input_unchanged():
    x = speech(noise=300)
    enhancer = le.ListenEnhancer(RATE)
    enhancer.configure({})
    assert not enhancer.active
    assert enhancer.process(x.tobytes()) == x.tobytes()


@pytest.mark.parametrize('values', [{'listen_noise_percent': 70}, {'listen_low_cut_hz': 410},
                                    {'listen_high_cut_hz': 2000}, {'listen_clarity_db': 6},
                                    {'listen_compression': 60}, {'listen_gain_db': 8}])
def test_every_stage_keeps_the_length_whatever_the_chunking(values):
    x = speech(noise=300)
    enhancer = le.ListenEnhancer(RATE)
    enhancer.configure(values)
    for chunk in (3840, 1000, 481, 7):
        enhancer.reset()
        assert len(run(enhancer, x[:9600], chunk)) == 9600


def test_cuts_remove_what_they_name_and_keep_the_rest():
    low, high = le.ListenEnhancer(RATE), le.ListenEnhancer(RATE)
    low.configure({'listen_low_cut_hz': 800})
    high.configure({'listen_high_cut_hz': 1500})
    assert rms(run(low, tone(100))[RATE//2:]) < .05*rms(tone(100))
    assert rms(run(low, tone(2000))[RATE//2:]) > .9*rms(tone(2000))
    assert rms(run(high, tone(3900))[RATE//2:]) < .1*rms(tone(3900))
    assert rms(run(high, tone(300))[RATE//2:]) > .9*rms(tone(300))


def test_clarity_lifts_the_presence_band_only():
    enhancer = le.ListenEnhancer(RATE)
    enhancer.configure({'listen_clarity_db': 6})
    assert rms(run(enhancer, tone(2500, level=3000))[RATE//2:]) == pytest.approx(2*rms(tone(2500, level=3000)), rel=.12)
    enhancer = le.ListenEnhancer(RATE)
    enhancer.configure({'listen_clarity_db': 6})
    assert rms(run(enhancer, tone(300, level=3000))[RATE//2:]) == pytest.approx(rms(tone(300, level=3000)), rel=.1)


def test_fixed_gain_scales_and_never_clips():
    enhancer = le.ListenEnhancer(RATE)
    enhancer.configure({'listen_gain_db': 6})
    assert rms(run(enhancer, tone(500, level=2000))) == pytest.approx(2*rms(tone(500, level=2000)), rel=.02)
    loud = run(enhancer, tone(500, level=30000))
    assert np.abs(loud).max() <= 32767


def test_compression_narrows_the_gap_between_quiet_and_loud():
    x = np.concatenate((tone(500, level=500), tone(500, level=10000)))
    enhancer = le.ListenEnhancer(RATE)
    enhancer.configure({'listen_compression': 100})
    y = run(enhancer, x)
    before = rms(x[RATE:])/rms(x[:RATE])
    after = rms(y[int(RATE*1.5):])/rms(y[RATE//2:RATE])
    assert after < before*.6


def test_noise_reduction_lowers_steady_noise_and_keeps_speech():
    noise = speech(3.0, noise=500)
    quiet = np.random.default_rng(2).normal(0, 500, RATE*3).astype('<i2')
    enhancer = le.ListenEnhancer(RATE)
    enhancer.configure({'listen_noise_percent': 80})
    assert rms(run(enhancer, quiet)[-RATE:]) < .5*rms(quiet[-RATE:])
    enhancer = le.ListenEnhancer(RATE)
    enhancer.configure({'listen_noise_percent': 80})
    out = run(enhancer, noise)
    on = np.sin(2*np.pi*3*np.arange(len(noise))/RATE) > 0
    assert rms(out[on][RATE:]) > .6*rms(noise[on][RATE:].astype(float))


def test_settings_are_clamped_and_unusable_values_fall_back():
    assert le.clean_value('listen_low_cut_hz', 99999) == 800
    assert le.clean_value('listen_gain_db', -99) == -12
    assert le.clean_value('listen_gain_db', True) == 0
    assert le.clean_value('agc_target_db', float('nan')) == -18
    assert le.clean_speed('warp') == 'normal'
    assert le.listen_options({'listen_clarity_db': 5.6, 'agc_speed': 'fast', 'other': 1}) == {
        'listen_clarity_db': 6, 'agc_speed': 'fast'}


def test_untouched_agc_keeps_the_built_in_values_exactly():
    assert le.agc_params({}) is None
    assert le.agc_params({'speaker_agc': True, 'volume': 1.0}) is None
    quiet = (np.sin(2*np.pi*300*np.arange(8000)/8000)*400).astype(np.int16)
    assert np.array_equal(SpeechAgc().process(quiet), SpeechAgc().process(quiet, params=None))


def test_agc_parameters_change_the_level_boost_and_floor():
    quiet = (np.sin(2*np.pi*300*np.arange(16000)/8000)*1500).astype(np.int16)
    base = SpeechAgc().process(quiet)
    loud = SpeechAgc().process(quiet, params=le.agc_params({'agc_target_db': -10}))
    capped = SpeechAgc().process(quiet, params=le.agc_params({'agc_max_boost_db': 3}))
    ignored = SpeechAgc().process(quiet, params=le.agc_params({'agc_floor_db': -20}))
    assert rms(loud[-4000:]) > 1.5*rms(base[-4000:])
    assert rms(capped[-4000:]) < 1.5*rms(quiet)         # +3 dB at most
    assert rms(capped[-4000:]) < .5*rms(base[-4000:])
    assert rms(ignored[-4000:]) < rms(quiet)*1.3      # below the floor: not treated as voice, gain stays
    assert le.agc_params({'agc_speed': 'slow'})['release'] > le.agc_params({'agc_speed': 'fast'})['release']


def test_the_window_schema_covers_every_listening_value():
    names = {field.name for field in audio_options.FIELDS if field.tab == 'listen'}
    assert names == set(le.LISTEN_RANGES)
    for field in audio_options.FIELDS:
        if field.name in le.LISTEN_RANGES:
            low, high, default = le.LISTEN_RANGES[field.name]
            assert (field.minimum, field.maximum) == (low, high)
            assert audio_options.field_value({}, field.name) == default
            assert audio_options.parse_field(field.name, high) == high
            with pytest.raises(ValueError):
                audio_options.parse_field(field.name, high + 1)
