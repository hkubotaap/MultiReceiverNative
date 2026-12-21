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
"""データ受信（π/4-DQPSK・RTCM3）の設定と起動引数（画面なし）。

Qt の DqpskControls（app/dqpsk_controls.py）とネイティブ版の管理サービスが、同じ QSettings キー
（dqpsk/*）・同じ既定値・同じ起動引数・同じ検証を使う。
"""
DEFAULTS = {"enabled": False, "frequencies": "351.200", "scan": False, "directory": "data/dqpsk",
            "save_data": True, "save_iq": True}
FLAGS = ("enabled", "scan", "save_data", "save_iq")


def read(get):
    """``get(name, default)`` (QSettings.value or the controller's preferences) → the six values."""
    values = {}
    for key, default in DEFAULTS.items():
        value = get("dqpsk/" + key, default)
        values[key] = (value if isinstance(value, bool) else str(value).lower() in ("true", "1")) if key in FLAGS \
            else str(value if value is not None else default)
    return values


def backend_args(values):
    """The RF backend arguments for ``values`` (empty when data reception is off). Raises ValueError for
    unusable fixed frequencies (needed unless only the all-channel scan is used)."""
    if not values["enabled"]:
        return []
    from core.rf.dqpsk_options import parse_frequencies
    fixed = values["frequencies"].strip()
    if fixed or not values["scan"]:
        parse_frequencies(values["frequencies"])
    args = ["--dqpsk-rtcm", "--dqpsk-frequencies", fixed, "--dqpsk-dir", values["directory"]]
    if values["scan"]:
        args.append("--dqpsk-scan")
    if not values["save_data"]:
        args.append("--dqpsk-no-save")
    elif not values["save_iq"]:
        args.append("--dqpsk-no-iq")
    return args


def validate_for(values, backend_config_args):
    """The fixed frequencies must lie in the SDR band the start resolves (MainWindow.start_stack)."""
    fixed = values["frequencies"].strip()
    if not values["enabled"] or not fixed:
        return
    import argparse
    from core.rf.backend_config import add_config_arguments, derive_rates, load_config
    from core.rf.dqpsk_options import parse_frequencies, validate_bandwidth
    parser = argparse.ArgumentParser(add_help=False)
    add_config_arguments(parser)
    parsed, _ = parser.parse_known_args(backend_config_args)
    config = load_config(parsed)
    validate_bandwidth(parse_frequencies(fixed), config.sdr.center_freq + config.sdr.freq_offset,
                       derive_rates(config.sdr, config.channelizer).samp_rate_post_resamp1)
