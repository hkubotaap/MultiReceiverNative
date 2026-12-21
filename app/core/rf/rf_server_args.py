# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""RFデータ配信サーバ（std_t98_rf_server.py）の引数（GNU Radio なし）。

サーバ本体と、起動前に追加引数を確かめる受信画面（Qt 版・ネイティブ版の管理サービス）が同じ定義を使う。
"""
import argparse

from core.rf.backend_config import add_config_arguments
from core.rf.remote_iq import DEFAULT_PORT

IQ_FORMATS = ("cs16", "cs8", "cf32", "frames")


def parse_frequencies(text):
    """--ralcwi-frequencies: comma-separated Hz → tuple of floats (ValueError for a bad entry)."""
    values = tuple(float(value) for value in str(text).split(",") if value.strip())
    if any(not value > 0 or value != value or value == float("inf") for value in values):
        raise ValueError("周波数は正の Hz で指定してください")
    return values


def build_parser(description=None):
    parser = argparse.ArgumentParser(description=description)
    add_config_arguments(parser)
    parser.add_argument("--rf-listen", default="0.0.0.0")
    parser.add_argument("--rf-port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--rf-max-clients", type=int, default=4)
    parser.add_argument("--rf-iq-format", choices=IQ_FORMATS, default="cs16",
                        help="IQ transfer precision: compact scaled 16-bit (default), 8-bit (half the "
                             "traffic, no decoded-frame loss on test captures) or float32; "
                             "frames demodulates every channel here and sends only sync-word frames")
    parser.add_argument("--status-socket")
    parser.add_argument("--control-socket")
    parser.add_argument("--replay", help="Broadcast an existing post-resampler .cf32 file at real-time speed")
    parser.add_argument('--no-correct-iq', action='store_true')
    # Demodulation options; they matter only with --rf-iq-format frames (IQ is demodulated by the clients).
    parser.add_argument("--weak-demod", action="store_true", help="frames: demodulate for weak stations")
    parser.add_argument("--c-chanbank", action="store_true", help="frames: per-channel chains in the C bank")
    parser.add_argument("--c-frontend", action="store_true",
                        help="frames: rotator, resampler, DC correction and channelizer in C (needs --c-chanbank)")
    parser.add_argument("--ralcwi-frequencies", default="",
                        help="frames: comma-separated Hz that keep standard demodulation with --weak-demod "
                             "(as the receiver backend's option)")
    return parser


def unsupported(extra_args):
    """The options in ``extra_args`` (追加引数) the RF server does not accept; [] when all are fine."""
    try:
        _known, unknown = build_parser().parse_known_args(list(extra_args))
    except SystemExit:   # a known option with a bad value (argparse already printed why)
        return list(extra_args)
    return [token for token in unknown if token.startswith("-")] or list(unknown)
