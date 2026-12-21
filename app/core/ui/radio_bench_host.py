# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
#
# Based in part on std-t98-tools (https://github.com/tallcat4/std-t98-tools, GPL-3.0, Copyright (C) the std-t98-tools authors).
# Modified in 2026 for MultiReceiverNative (ported to the native C/C++ version, with changes).
# Upstream version: 2026-09-14 (commit 4d2ab5e). Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
"""音声設定「無線機の接続」(ラジオベンチ) の状態と操作（画面なし）。

core/ui/controller.py の _radio_* と同じ動作を、1つのクラスにまとめたもの。C++ のコントローラーは
app/tools/radio_bench_service.py（この窓を開いている間だけ動く補助プロセス）を通してこれを使う。
音声設定の値（audio_settings.json の内容と、受信中のチャンネルの周波数 ``frequencies``）は、呼び出しごとに ``values`` で受け取る。
"""
import threading
import time

from core.ui import radio_bench_options as rbo


class _NoDevices:
    """Stands in for sounddevice when PortAudio is missing: no inputs or outputs."""
    @staticmethod
    def query_devices():
        return []


class RadioBench:
    def __init__(self, sound_devices=None):
        self.sound_devices = sound_devices
        self.bench = None          # dict(inputs, outputs, loading) while the tab is shown
        self.meter = self.sound = None
        self.text = dict(meter='—', output='—')
        self._lists = None
        self._next = 0.
        self._lock = threading.Lock()
        self.values = {}

    def _sd(self):
        if self.sound_devices is None:
            import sounddevice
            self.sound_devices = sounddevice
        return self.sound_devices

    # --- the tab -------------------------------------------------------------------------------
    def view(self, is_open, values):
        if not isinstance(is_open, bool):
            raise ValueError('Invalid radio bench request')
        self.values = values
        if is_open:
            if self.bench is None:
                self.devices(values)
        else:
            self.close('止めました')
            self.bench = None

    def devices(self, values):
        """List the PC's inputs and outputs on a worker (PortAudio takes about 0.5 s); tick() publishes them."""
        self.values = values
        if self.bench is None:
            self.bench = dict(inputs=[], outputs=[], loading=True)
        else:
            self.bench['loading'] = True

        def work():
            try:
                sd = self._sd()
            except Exception:   # no PortAudio: the lists hold the fixed entries only
                sd = None
            sd = sd or _NoDevices
            lists = (rbo.input_choices(values, sd)[0], rbo.output_choices(values, sd)[0])
            with self._lock:
                self._lists = lists
        threading.Thread(target=work, name='radio-devices', daemon=True).start()

    def status(self, values=None):
        if values is not None:
            self.values = values
        values = self.values
        if self.bench is None:
            return dict(open=False)
        if self.bench.get('loading') and not self.bench['inputs']:
            return dict(open=False, loading=True)
        frequencies, frequency = rbo.frequency_choices(values)
        inputs = [list(item) for item in self.bench['inputs']]
        outputs = [list(item) for item in self.bench['outputs']]
        selected_input = rbo.stored_input(values)
        if selected_input and selected_input not in {key for _l, key in inputs}:
            inputs.append([f"{selected_input.split('|')[0]}（見つかりません）", selected_input])
        selected_output = values.get('radio_output_device', '') or ''
        if selected_output and selected_output not in {key for _l, key in outputs}:
            outputs.append([f"{selected_output.split('|')[0]}（見つかりません）", selected_output])
        texts = {name.lower(): getattr(rbo, name) for name in (
            'NOTE', 'RECEIVE_TITLE', 'RECEIVE_NOTE', 'DEVICE_TIP', 'INPUT_REFRESH_TIP', 'CHANNEL_TIP', 'FREQUENCY_TIP',
            'METER_TIP', 'SEND_TITLE', 'SEND_WARNING', 'OUTPUT_TIP', 'OUTPUT_REFRESH_TIP', 'LEVEL_TIP', 'TEST_TIP',
            'TEST_CONFIRM')}
        return dict(open=True, texts=texts, inputs=inputs, input=selected_input,
                    channels=[list(item) for item in rbo.CHANNELS], channel=values.get('radio_input_channel') or rbo.RAW,
                    frequencies=[list(item) for item in frequencies], frequency=frequency,
                    outputs=outputs, output=selected_output, level=rbo.output_level(values), level_range=rbo.LEVEL_RANGE,
                    seconds_range=rbo.TEST_SECONDS_RANGE, meter=self.meter is not None,
                    meter_text=self.text['meter'], playing=self.sound is not None,
                    output_text=self.text['output'])

    # --- settings ------------------------------------------------------------------------------
    def setting(self, request, values):
        """Validate one setting; returns the audio_settings.json keys to store."""
        self.values = values
        field, value = request.get('field'), request.get('value')
        if field in ('input', 'channel', 'frequency'):
            device = rbo.stored_input(values)
            channel = values.get('radio_input_channel') or rbo.RAW
            frequency = values.get('radio_input_frequency', 0) or 0
            if field == 'input':
                if not isinstance(value, str) or len(value) > 512:
                    raise ValueError('Invalid radio input')
                device = value
            elif field == 'channel':
                if value not in dict((key, label) for label, key in rbo.CHANNELS):
                    raise ValueError('Invalid radio input channel')
                channel = value
            else:
                if isinstance(value, bool) or not isinstance(value, int) or value not in {f for _l, f in rbo.frequency_choices(values)[0]}:
                    raise ValueError('Invalid radio channel')
                frequency = value
            return rbo.input_values(device, channel, frequency)
        if field == 'output':
            if not isinstance(value, str) or len(value) > 512:
                raise ValueError('Invalid radio output')
            return dict(radio_output_device=value)
        if field == 'level':
            low, high = rbo.LEVEL_RANGE
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
                raise ValueError('Invalid radio output level')
            return dict(radio_output_level_db=float(value))
        raise ValueError('Invalid radio setting')

    def set_meter(self, on, values):
        self.values = values
        if not isinstance(on, bool):
            raise ValueError('Invalid radio meter request')
        if self.meter is not None:
            self.meter.close()
            self.meter = None
        if not on:
            self.text['meter'] = '—'
            return
        device = rbo.stored_input(values)
        if not device:
            self.text['meter'] = '入力を選んでください'
            return
        from core.audio.radio_bench import InputMeter
        try:
            self.meter = InputMeter(device, values.get('radio_input_channel') or rbo.RAW, self._sd())
            self.text['meter'] = '測定中…'
        except Exception as exc:
            self.text['meter'] = f'開けません: {exc}'

    def test(self, request, values):
        self.values = values
        if request.get('stop'):
            self.close('止めました', meter=False)
            return
        seconds = request.get('seconds')
        low, high = rbo.TEST_SECONDS_RANGE
        if isinstance(seconds, bool) or not isinstance(seconds, int) or not low <= seconds <= high:
            raise ValueError('Invalid test sound length')
        if self.sound is not None:
            raise ValueError('試験音を再生中です。')
        key = values.get('radio_output_device', '') or ''
        if not key:
            self.text['output'] = '出力を選んでください'
            return
        from core.audio.radio_bench import ProbeSound
        try:
            self.sound = ProbeSound(key, seconds, rbo.output_level(values), self._sd())
        except Exception as exc:
            self.sound = None
            self.text['output'] = '鳴らせません'
            raise ValueError(str(exc)) from None
        self.text['output'] = '再生中…'

    def close(self, message, meter=True):
        """Stop the test sound (and the meter): the tab was hidden or 止める was pressed."""
        if self.sound is not None:
            self.sound.stop()
            self.sound = None
            self.text['output'] = message
        if meter and self.meter is not None:
            self.meter.close()
            self.meter = None
            self.text['meter'] = '—'

    def tick(self, now=None):
        """The device lists from the worker; every 0.2 s the meter and the test sound. True when the status changed."""
        now = time.monotonic() if now is None else now
        with self._lock:
            lists, self._lists = self._lists, None
        changed = False
        if lists is not None and self.bench is not None:
            self.bench = dict(inputs=lists[0], outputs=lists[1], loading=False)
            changed = True
        if (self.meter is None and self.sound is None) or now < self._next:
            return changed
        self._next = now + .2
        before = dict(self.text)
        if self.meter is not None:
            reading = self.meter.meter.read()
            if reading:
                self.text['meter'] = rbo.level_text(reading)
        sound = self.sound
        if sound is not None:
            reading = sound.meter.read()
            if sound.finished.is_set():
                self.close(f'終わりました（{sound.seconds_played:.1f} 秒）', meter=False)
            elif reading:
                self.text['output'] = f'再生中 {sound.seconds_played:.0f} 秒  {rbo.level_text(reading)}'
        return changed or self.text != before or sound is not None and self.sound is None
