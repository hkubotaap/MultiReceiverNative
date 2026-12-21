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
"""音声設定「無線機の接続」タブの文言・選択肢・保存値（画面なし）。

Qt の AudioControls（app/audio_controls.py）とネイティブ版の管理サービスが、同じ文言・入出力の一覧・
audio_settings.json のキーを使う。入力メーターと試験音は core/audio/radio_bench.py。
"""
from core.audio.radio_bench import DEFAULT_OUTPUT_DB, MAX_OUTPUT_DB
from core.audio.radio_reference import DEFAULT_INPUT_KEY, PROCESSED, RAW, RESPEAKER_KEY
from core.rf.channel_plan import channel_labels

NOTE = ("RALCWIの符号表は、2つの向きで集めた組から作ります。\n"
        "  ① 符号 → 音：受信した符号と、それを無線機が鳴らした音の組（この符号はこう鳴る）\n"
        "  ② 音 → 符号：PCから無線機に聞かせた音と、無線機が送った符号の組（この音はこの符号になる）\n"
        "無線機（DJ-DP10）のスピーカー端子とマイク端子を、絶縁トランスを通してPCにつないでください。\n"
        "測っている間は、無線機の音量つまみとPCの音量を動かさないでください（組の音の大きさがずれます）。")
RECEIVE_TITLE = "① 符号 → 音：無線機が鳴らした音を録る（スピーカー端子 → PC）"
RECEIVE_NOTE = ("入力を選んでおけば自動で動きます。無線機のチャンネルでRALCWIを受信している間\n"
                "（HackRFから送った符号をRTL-SDRで受けているときなど）、無線機が鳴らした音を録音\n"
                "（.t98raw＝受信した符号）と同じ名前の _radio.wav に保存します。_radio.json に時刻の対応が\n"
                "入るので、符号と音を組にできます。録っている音はスピーカーでも聞けます。")
DEVICE_TIP = ("無線機のスピーカー端子をつないだPCの入力（ライン入力・USBオーディオなど）。\n"
              "「使わない」以外を選ぶと入力を開き、受信中にも反映します。\n"
              "保存は自動録音がオンで、RALCWIの通話が録音されたときだけです。\n"
              "「ReSpeaker（自動検出）」は、名前にReSpeakerを含む入力を探して使います。")
INPUT_REFRESH_TIP = "ReSpeakerやケーブルをつないだ後に押すと、入力の一覧を読み直します。"
CHANNELS = (("マイク1の生音（研究用・既定）", RAW), ("ReSpeakerの処理済みの音（聞きやすさ優先）", PROCESSED))
CHANNEL_TIP = ("6チャンネルのファームウェアのReSpeaker USB Mic Arrayで使う音を選びます。\n"
               "処理済みの音は雑音抑圧と自動音量がかかり、通話の途中でも音量が変わります。\n"
               "保存した音を研究の正解データに使うときは生音にしてください。\n"
               "1チャンネルのファームウェアや、ReSpeaker以外の入力では使いません。")
FREQUENCY_TIP = ("無線機を合わせているチャンネル。このチャンネルのRALCWIの通話だけを録ります。\n"
                 "「すべて」は、受信したRALCWIの通話のうち最初の1つに使います。")
METER_TIP = ("選んだ入力を開いて、ピーク・平均・音割れ（クリップ）の割合を表示します（この窓を閉じると止まります）。\n"
             "無線機に音を鳴らさせながら見て、ピークは −6 dBFS 前後まで・音割れ 0 % になるよう\n"
             "無線機の音量つまみかPCの入力音量を合わせます。決めたら、あとは動かさないでください。")
SEND_TITLE = "② 音 → 符号：無線機に音を聞かせる（PC → マイク端子）"
SEND_WARNING = ("ここから鳴らした音を無線機が符号にして送信し、それを受信アプリで受けます。\n"
                "無線機がVOXのときは音を鳴らすだけで送信します（実際に電波が出ます）。\n"
                "鳴らす前に、無線機のチャンネル（既定 3R ch15）と送信出力を確かめてください。")
OUTPUT_TIP = ("無線機のマイク端子をつないだPCの出力（USBオーディオなど）。\n"
              "PCの既定のスピーカーは選べません。受信アプリの音声もそこで鳴るため、\n"
              "無線機のマイクに入るとVOXで勝手に送信してしまうからです。")
OUTPUT_REFRESH_TIP = "ケーブルやUSBオーディオをつないだ後に押すと、出力の一覧を読み直します。"
LEVEL_TIP = ("無線機に聞かせる音のピークの大きさ。小さい音から上げて、\n"
             f"VOXが確実に反応する大きさにします。上限は {MAX_OUTPUT_DB:.0f} dBFS です。")
LEVEL_RANGE = (-60.0, MAX_OUTPUT_DB)
TEST_SECONDS_RANGE = (1, 30)
TEST_TIP = ("母音「あ」（140 Hz）を鳴らします。もう一度押すとすぐ止めます。\n"
            "つなぎ方の確認用です。VOXが反応して、受信アプリに自分の無線機の\n"
            "RALCWIの通話が出れば、②の測定ができる状態です。")
TEST_CONFIRM = "無線機がVOXなら、試験音で実際に送信します。\n無線機のチャンネル・送信出力を確認しましたか？"


def level_text(reading):
    text = f"ピーク {reading['peak_db']:.1f} dBFS  平均 {reading['rms_db']:.1f} dBFS"
    if reading["clip_percent"] > 0:
        text += f"  クリップ {reading['clip_percent']:.2f} %"
    return text


def stored_input(values):
    """The chosen radio input key ("" = not connected); older settings had a separate on/off flag."""
    if values.get("radio_input") is True:
        return values.get("radio_input_device", RESPEAKER_KEY) or DEFAULT_INPUT_KEY
    return ""


def input_choices(values, sd=None):
    """([(label, key)], selected key) for つないだPCの入力."""
    choices = [("使わない（無線機をつないでいない）", ""), ("ReSpeaker（自動検出）", RESPEAKER_KEY),
               ("既定の入力", DEFAULT_INPUT_KEY)]
    try:
        if sd is None:
            import sounddevice as sd
        from core.audio.radio_reference import input_devices
        choices += input_devices(sd)
    except Exception:
        pass
    wanted = stored_input(values)
    if wanted and wanted not in {key for _label, key in choices}:
        choices.append((f"{wanted.split('|')[0]}（見つかりません）", wanted))
    return choices, wanted


def output_choices(values, sd=None):
    """([(label, key)], selected key) for つないだPCの出力."""
    choices = [("（選んでいません）", "")]
    try:
        if sd is None:
            import sounddevice as sd
        from core.audio.radio_bench import output_devices
        choices += output_devices(sd)
    except Exception:
        pass
    wanted = values.get("radio_output_device", "") or ""
    if wanted and wanted not in {key for _label, key in choices}:
        choices.append((f"{wanted.split('|')[0]}（見つかりません）", wanted))
    return choices, wanted


def frequency_choices(values):
    """([(label, Hz)], selected Hz) for 無線機のチャンネル (0 = every RALCWI call)."""
    choices = [("受信したRALCWIの通話すべて", 0)]
    frequencies = values.get("frequencies") or {}
    labels = channel_labels(frequencies)
    for ch, freq in sorted(((int(c), int(f)) for c, f in frequencies.items()), key=lambda item: item[0]):
        choices.append((f"{labels[ch]}  {freq / 1e6:.5f} MHz", freq))
    wanted = values.get("radio_input_frequency", 0) or 0
    if wanted and wanted not in {freq for _label, freq in choices}:
        choices.append((f"{wanted / 1e6:.5f} MHz（現在の受信範囲外）", wanted))
    return choices, wanted


def output_level(values):
    level = values.get("radio_output_level_db", DEFAULT_OUTPUT_DB)
    return float(level) if isinstance(level, (int, float)) and not isinstance(level, bool) else DEFAULT_OUTPUT_DB


def input_values(device, channel, frequency):
    """The audio_settings.json keys of the ① row."""
    return dict(radio_input=bool(device), radio_input_device=device or "", radio_input_channel=channel or RAW,
                radio_input_frequency=int(frequency or 0))
