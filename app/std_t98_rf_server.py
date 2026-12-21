#!/usr/bin/env python3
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
"""RF-only capture/resampling server; decoding and audio run on IP clients."""
import faulthandler
import os
import signal
import sys
import threading
import time
from core.rf.gr_compat import blocks, filter, gr

from core.rf.backend_config import load_config, derive_rates
from core.rf.remote_iq import IQServer, stream_metadata, TOKEN_ENV, FRAME_FORMAT
from core.rf.rf_server_args import build_parser, parse_frequencies
from core.rf.remote_iq_blocks import IQNetworkSink
from core.rf.sdr_source import open_source
from core.rf.correct_iq import CorrectIQ
from core.rf.auto_gain import AutoGainController
from core.rf.hackrf_gain import HackRFAutoGainController
from core.pipeline.runtime_status import StatusPublisher
from ipc.message_schema import STATUS_SOURCE_RF
from std_t98_30ch_multi_rf_backend import test3, _InputLevelMeter, _run_control_loop, _make_spectrum_tap


class RFServerGraph(test3):
    """Use the backend's existing live gain/capture controls on an RF-only graph."""
    def __init__(self, config, server, replay=None, correct_iq=True):
        gr.top_block.__init__(self, "STD-T98 RF IQ server", catch_exceptions=True)
        self.config = config
        self.replay = replay
        self.remote_iq = None
        self.num_channels = config.channelizer.num_channels
        self.flowgraph_started = threading.Event()
        self._gain_stop = threading.Event()
        self._gain_lock = threading.RLock()
        self._correct_iq = CorrectIQ(correct_iq)
        self.simple_squelch = []
        self._base_squelch = config.demod.squelch_threshold
        self._reference_gain = self._current_gain = config.sdr.tuner_gain
        self._auto_gain = config.sdr.resolved_auto_gain() and not replay
        self._gain_controller = AutoGainController(self._current_gain)
        rates = derive_rates(config.sdr, config.channelizer)
        self.lo_offset = 0.0
        self.lo_rotator = None
        if replay:
            self.file_source = blocks.file_source(gr.sizeof_gr_complex, str(replay), False)
            self.throttle = blocks.throttle(gr.sizeof_gr_complex, rates.samp_rate_post_resamp1, True, 0)
            self.connect(self.file_source, self.throttle)
            source = self.throttle
        else:
            from core.rf.backend_config import resolve_lo_offset
            self.lo_offset = resolve_lo_offset(config.sdr, config.channelizer)
            self._source = open_source(config.sdr, self.lo_offset)
            if self._source.is_hackrf:
                self._reference_gain = self._current_gain = self._source.hackrf_gains.total_db
                self._gain_controller = HackRFAutoGainController(self._source.hackrf_gains)
            if config.sdr.agc and self._source.has_agc:
                self._auto_gain = False
            self._level_meter = _InputLevelMeter()
            self.resampler = filter.rational_resampler_ccc(
                interpolation=rates.resamp1_interp, decimation=rates.resamp1_decim, taps=[], fractional_bw=0)
            self.connect(self._source.source, self._level_meter)
            from core.rf.lo_offset import connect_shifted
            self.lo_rotator = connect_shifted(self, self._source.source, self.resampler, self.lo_offset,
                                              config.sdr.sample_rate)
            source = self.resampler
        self.set_auto_gain_options(config.sdr.auto_gain_call_hold, config.sdr.auto_gain_max)
        self.set_call_channels(config.sdr.auto_gain_call_freqs, config.sdr.auto_gain_call_only)
        self.network_sink = IQNetworkSink(server)
        self.connect(source, self._correct_iq, self.network_sink)
        self.spectrum_tap = _make_spectrum_tap(config, rates.samp_rate_post_resamp1, self.num_channels)
        self.connect(self._correct_iq, self.spectrum_tap)


def frame_server_graph(config, server, replay=None, correct_iq=True, weak_demod=False, c_chanbank=False,
                       ralcwi_frequencies=(), c_frontend=False):
    """Demodulate every channel here and send only sync-word frames to clients.

    ``weak_demod`` / ``c_chanbank`` are the receiver's 弱い局向けの復調 and 高速チャネル処理
    (97ch: GNU Radio chains ~1.3 cores, the C bank ~0.35 on a 2026-10-11 capture);
    ``ralcwi_frequencies`` keep standard demodulation with ``weak_demod``, as the backend's option."""
    options = {"weak_demod": True} if weak_demod else {}
    if ralcwi_frequencies:
        options["ralcwi_frequencies"] = tuple(ralcwi_frequencies)
    if c_chanbank:
        from core.rf.channel_bank import available
        if available():
            options["c_chanbank"] = True
            if c_frontend and os.environ.get("STD_T98_C_FRONTEND", "1") != "0":
                options["c_frontend"] = True
        else:
            print("C channel bank unavailable (chanbank.dll missing); using the GNU Radio chains", flush=True)
    tb = test3(config=config, replay=replay, correct_iq=correct_iq, **options)
    # The correlator already speaks FramePacket; swap its local IPC endpoint
    # for the authenticated network broadcast.
    tb.sync_word_corr.transport.close()
    tb.sync_word_corr.transport = server
    return tb


# A wedged RTL-SDR (seen 2026-10-13 after several quick restarts: the server opened it and then
# sat at 0 % CPU, clients only saw "timed out") must not leave the server silently waiting.
SDR_START_TIMEOUT_SEC = 30   # opening the SDR and the first samples (UHD firmware loads can take ~10 s)
SDR_STALL_SEC = 10           # samples stopped while serving
SDR_EXIT_STATUS = 3
SDR_STOPPED_MESSAGE = ("SDRからデータが届きません（{what}）。RFデータ配信サーバを終了します。"
                       "SDRを使う他のプログラムが無いか確認し、USBを抜き差ししてから開始し直してください。")


def watch_sdr_input(progress, stop, start_timeout=SDR_START_TIMEOUT_SEC, stall=SDR_STALL_SEC,
                    poll=.5, on_started=None, on_stopped=None):
    """Return when ``stop`` is set; call ``on_stopped(what)`` if ``progress()`` (samples taken from
    the SDR, None before the graph exists) does not start within ``start_timeout`` or then stalls
    for ``stall`` seconds."""
    last, changed, started = None, time.monotonic(), False
    while not stop.wait(poll):
        value, now = progress(), time.monotonic()
        if value is not None and value != last:
            if last is not None and not started:
                started = True
                if on_started is not None:
                    on_started()
            last, changed = value, now
            continue
        limit = stall if started else start_timeout
        if now - changed >= limit:
            on_stopped(f"{limit:.0f}秒間受信なし" if started else f"開始から{limit:.0f}秒たっても受信が始まらない")
            return


def _stop_for_sdr(what):
    print(SDR_STOPPED_MESSAGE.format(what=what), file=sys.stderr, flush=True)
    os._exit(SDR_EXIT_STATUS)   # the graph may be wedged inside the SDR driver; stop() could hang too


def main(argv=None):
    parser = build_parser(__doc__)
    args = parser.parse_args(argv)
    if not 1 <= args.rf_max_clients <= 16 or not 1 <= args.rf_port <= 65535:
        parser.error("Invalid RF port or client limit")
    try:
        ralcwi_frequencies = parse_frequencies(args.ralcwi_frequencies)
    except ValueError as exc:
        parser.error(f"--ralcwi-frequencies: {exc}")
    config = load_config(args)
    wire_format = {"cs16": "cs16-scaled-le", "cs8": "cs8-scaled", "cf32": "cf32-le",
                   "frames": FRAME_FORMAT}[args.rf_iq_format]
    server = IQServer(args.rf_listen, args.rf_port, stream_metadata(config, wire_format), os.environ.get(TOKEN_ENV, ""), args.rf_max_clients)
    publisher = None
    tb = None
    reporting = None
    stop = threading.Event()
    if not args.replay:
        print(f"SDRを開いています（{SDR_START_TIMEOUT_SEC}秒以内に受信が始まらなければ中断します）", flush=True)
        # Opening the SDR can hang inside the driver while holding the GIL, where no Python
        # thread runs: a C-level timer ends the process then (with the stacks on stderr).
        faulthandler.dump_traceback_later(SDR_START_TIMEOUT_SEC * 2, exit=True)
        holder = {}

        def started():
            faulthandler.cancel_dump_traceback_later()
            print("SDRからの受信を開始しました", flush=True)

        def progress():
            graph = holder.get("tb")
            tap = getattr(graph, "spectrum_tap", None)
            return None if tap is None else tap.processed

        threading.Thread(target=watch_sdr_input, args=(progress, stop),
                         kwargs={"on_started": started, "on_stopped": _stop_for_sdr},
                         name="SDR input watchdog", daemon=True).start()
    try:
        if wire_format == FRAME_FORMAT:
            tb = frame_server_graph(config, server, args.replay, not args.no_correct_iq,
                                    weak_demod=args.weak_demod, c_chanbank=args.c_chanbank, c_frontend=args.c_frontend,
                                    ralcwi_frequencies=ralcwi_frequencies)
        else:
            tb = RFServerGraph(config, server, args.replay, not args.no_correct_iq)
        if not args.replay:
            holder["tb"] = tb
        publisher = StatusPublisher(args.status_socket, STATUS_SOURCE_RF)
        def report():
            while not stop.wait(.5):
                publisher.publish(payload_dict={"rf_network": {
                    "mode": "server", "endpoint": f"{args.rf_listen}:{server.port}",
                    "metadata": server.metadata, **server.snapshot()}})
        def shutdown(*unused):
            stop.set()
            tb._gain_stop.set()
            tb.stop()
        signal.signal(signal.SIGINT, shutdown)
        signal.signal(signal.SIGTERM, shutdown)
        if args.control_socket:
            threading.Thread(target=_run_control_loop, args=(tb, args.control_socket), daemon=True).start()
        tb.start()
        tb.flowgraph_started.set()
        print(f"RF IQ server listening on {args.rf_listen}:{server.port}", flush=True)
        if not args.replay:
            threading.Thread(target=tb.run_auto_gain, daemon=True).start()
            threading.Thread(target=tb.run_fast_clip, name='RF fast clip', daemon=True).start()
        reporting = threading.Thread(target=report, daemon=True)
        reporting.start()
        tb.wait()
    finally:
        stop.set()
        if tb is not None:
            tb._gain_stop.set()
            tb.stop()
            tb.wait()
            if args.replay:
                tb.file_source.close()
        if reporting is not None:
            reporting.join(1)
        if publisher is not None:
            publisher.close()
        server.close()


if __name__ == "__main__":
    main()
