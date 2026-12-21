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
"""RF接続の設定・検証・説明文（画面なし）。

Qt の RFConnectionControls（app/rf_connection_controls.py）とネイティブ版の管理サービスが、同じ
QSettings キー・既定値・検証・説明文を使う。起動引数は MainWindow / RemoteRFWindow と同じ。
"""
from core.rf.remote_iq import DEFAULT_PORT, require_token

MODES = (("ローカル受信", "local"), ("IPクライアント", "client"), ("RFデータ配信サーバ", "server"))
IQ_FORMATS = (("IQ 16bit（軽量・標準）", "cs16"), ("IQ 8bit（16bitの半分の転送量）", "cs8"),
              ("IQ 32bit float（従来）", "cf32"), ("復調済みフレーム（サーバで復調・最軽量）", "frames"))
KEYS = {"mode": "rf_mode", "correct_iq": "correct_iq", "client_host": "rf_client_host", "listen_host": "rf_listen_host",
        "port": "rf_port", "max_clients": "rf_max_clients", "iq_format": "rf_iq_format", "token": "rf_token"}
DEFAULTS = {"mode": "local", "correct_iq": True, "client_host": "127.0.0.1", "listen_host": "0.0.0.0",
            "port": DEFAULT_PORT, "max_clients": 4, "iq_format": "cs16", "token": ""}
MODE_TIP = ("ローカル受信：このPCにつないだSDRで受信します。\n"
            "IPクライアント：別のPCのRFデータ配信サーバからデータを受けて復号します。\n"
            "RFデータ配信サーバ：このPCのSDRのデータを、ネットワーク越しに別のPCへ配信します。")
CORRECT_TIP = ("中心周波数付近のDCスパイクを自動で除去します。受信中も切り替えられます。\n"
               "反射によるマルチパスやアンテナの電波不足は、この補正の対象外です。")
FORMAT_TIP = ("16bitは97chの受信範囲を維持して転送量を約半分にします。\nブロックごとのレベル調整でクリッピングを避けますが、量子化誤差が生じます。\n"
              "8bitは16bitのさらに半分です。記録した受信信号10本では、正しく読めたフレーム数が\n"
              "32bitと変わりませんでした（±0.1%）。DQPSK（データ通信）の解析は未検証です。\n"
              "32bitは従来のIQ精度をそのまま送ります。\n"
              "復調済みフレームはこのPCで全chを復調し、同期の取れたフレームだけを送ります。\n"
              "クライアントは復調しないため軽くなりますが、このPCに97ch復調分のCPUが必要です。\n"
              "スケルチはこのPCで設定します。配信停止中に変更できます。")


def read(get):
    """``get(name, default)`` (QSettings.value or the controller's preferences) → the settings."""
    values = {}
    for key, default in DEFAULTS.items():
        value = get(KEYS[key], default)
        if isinstance(default, bool):
            value = value if isinstance(value, bool) else str(value).lower() in ("true", "1")
        elif isinstance(default, int):
            try:
                value = int(str(value))
            except ValueError:
                value = default
        else:
            value = str(value if value is not None else default)
        values[key] = value
    if values["mode"] not in dict((v, k) for k, v in MODES):
        values["mode"] = "local"
    if values["iq_format"] not in dict((v, k) for k, v in IQ_FORMATS):
        values["iq_format"] = "cs16"
    return values


def host_of(values):
    return values["listen_host"] if values["mode"] == "server" else values["client_host"]


def validate(values):
    """RFConnectionControls.settings: a key of 16+ characters and a host without spaces outside local mode."""
    if values["mode"] == "local":
        return
    require_token(values["token"])
    host = host_of(values).strip()
    if not host or any(c.isspace() for c in host):
        raise ValueError("IP / ホスト名を入力してください")


def check_server_args(values, extra_args):
    """An RF server refuses options it does not know and exits at once ("status 2"): say which before starting."""
    if values["mode"] != "server":
        return
    from core.rf.rf_server_args import unsupported
    bad = unsupported(extra_args)
    if bad:
        raise ValueError(f"追加引数 {' '.join(bad)} はRFデータ配信サーバでは使えません。"
                         "設定 → 詳細の「追加引数」から外してから開始してください。")


def hint(mode, iq_format):
    if mode == "server":
        if iq_format == "frames":
            return ("プロファイルの無線機で受信し、このPCで全chを復調して同期済みフレームだけを配信します。"
                    "通話中のchだけを送るため転送量は通常数KB/sです。スケルチはこのPCで設定します。"
                    "97chの復調に約1.5コア（高速チャネル処理を使うと約0.4コア）のCPUを使います。"
                    "音声再生はクライアントで行います。")
        mbps = {"cs16": 25.6, "cs8": 12.8}.get(iq_format, 51.2)
        return f"プロファイルの無線機でIQを配信します。このPCではch解析・音声再生を行いません。97chでは1クライアントあたり約{mbps:.1f} Mbpsです。"
    if mode == "client":
        return ("無線機は開かず、サーバのIQまたは復調済みフレームを受信して、このPCで解析・再生・録音します。"
                "配信形式・周波数・ch構成はサーバから取得します。")
    return "このPCの無線機で受信・解析します。"


def host_tip(mode):
    return ("接続を待ち受けるこのPCのアドレスです。0.0.0.0 ですべてのネットワークで待ち受けます。" if mode == "server"
            else "接続先のRFデータ配信サーバのIPアドレスかホスト名です。")


def start_arguments(values, remote_profile=None, squelch=None):
    """The RF part of the backend arguments (RemoteRFWindow._rf_start_arguments)."""
    host = host_of(values).strip()
    if values["mode"] == "client":
        return ["--config", str(remote_profile), "--squelch", str(squelch), "--rf-remote", host, "--rf-port", str(values["port"])]
    if values["mode"] == "server":
        return ["--rf-listen", host, "--rf-port", str(values["port"]), "--rf-max-clients", str(values["max_clients"]),
                "--rf-iq-format", values["iq_format"]]
    return []
