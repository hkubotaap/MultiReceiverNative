#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#
# SPDX-License-Identifier: GPL-3.0
#
# GNU Radio Python Flow Graph
# GNU Radio version: 3.10.12.0

import math
import sys
import signal
from core.rf import gr_compat
from core.rf.gr_compat import analog, blocks, digital, filter, gr, pfb, window
import std_t98_multi_sync as sync_word_corr  # embedded python block
import threading
from core.pipeline.stall_probe import timed
import os
import tempfile
from pathlib import Path
import time
import numpy as np

from firdes import make_rx_taps
from core.rf.auto_gain import (AutoGainController, CallActivity, FAST_CLIP_FRACTION, FAST_CLIP_SETTLE_SECONDS,
                               FAST_CLIP_TICK_SECONDS)
from core.rf.hackrf_gain import HackRFGains, HackRFAutoGainController
from core.rf.correct_iq import CorrectIQ
from core.rf import fftw_wisdom
from core.rf.channel_plan import channel_frequency_offsets, band_for_raster
from core.rf.backend_config import (BackendConfig, build_channel_map, channel_chain_capacity, derive_rates,
                                    resolve_lo_offset)
from core.rf.sdr_source import open_source
from core.rf.frontend import available as c_frontend_available
from core.rf.runtime_budget import limit_rf_cpu
from core.rf.selected_channel_dsp import SelectedChannelDsp, frequency_indices

SYNC_BATCH_SYMBOLS = 240  # sync-word correlator call size (100 ms at 2400 baud)
# Wideband chain call size. GNU Radio's default 4096-item buffers cut the
# 800 kS/s stream into ~5 ms pieces, so the channelizer ran ~200 times/s and
# woke all ~600 per-channel threads each time (live 97ch: ~6.6 cores, half of
# it kernel time). 50 ms pieces cut realtime replay CPU 38.9 s -> 25.8 s per
# 20 s with identical frames/CRC/AMBE errors.
WIDEBAND_BATCH_SECONDS = 0.05


GAIN_LOG_MAX_BYTES = 2 * 1024 * 1024


def _gain_log_path():
    """%TEMP%/std-t98-gain.log, or STD_T98_GAIN_LOG (tests point it away from the real log)."""
    import tempfile
    return os.environ.get("STD_T98_GAIN_LOG") or os.path.join(tempfile.gettempdir(), "std-t98-gain.log")


def _log_gain_event(decision, before_db, after_db, clipped, rms_dbfs, call_active):
    """One line per auto-gain step in %TEMP%/std-t98-gain.log, to line up gain steps with lost call heads."""
    path = _gain_log_path()
    try:
        if os.path.getsize(path) > GAIN_LOG_MAX_BYTES:
            os.replace(path, path + ".old")
    except OSError:
        pass
    now = time.time()
    stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)) + f".{int(now * 1000) % 1000:03d}"
    rms = "" if rms_dbfs is None else f" rms={rms_dbfs:.1f}dBFS"
    call = "" if call_active is None else f" call={int(bool(call_active))}"
    try:
        with open(path, "a", encoding="utf-8") as log:
            log.write(f"{stamp} {decision} {before_db:g}->{after_db:g}dB clip={clipped * 100:.2f}%{rms}{call}\n")
    except OSError:
        pass


class _InputLevelMeter(gr.sync_block):
    """Low-cost, decimated wideband level meter for software gain control."""

    def __init__(self):
        gr.sync_block.__init__(self, name="input_level_meter", in_sig=[np.complex64], out_sig=[])
        self._lock = threading.Lock()
        self._power = 0.0
        self._clipped = 0
        self._count = 0
        self._fast_clipped = 0   # since the last fast_snapshot() (run_fast_clip)
        self._fast_count = 0

        # chanbank.dll's lm_measure (level_meter.c), else NumPy. With the C front end the meter is
        # no flowgraph block: the front end hands it each chunk it takes (core/rf/frontend_block.py).
        self._lib = None
        try:
            from core.rf.native import load_library
            lib = load_library()
            self._lib = lib if hasattr(lib, "lm_measure") else None
        except (ImportError, OSError):
            pass
        self._sums = np.zeros(1, dtype=np.float64)
        self._counts = np.zeros(2, dtype=np.int64)

    @timed("level_meter")
    def work(self, input_items, output_items):
        samples = input_items[0]
        self.measure(samples)
        return len(samples)

    def measure(self, samples):
        """Take samples[::16] of this chunk (complex64) into both windows."""
        if self._lib is not None and samples.dtype == np.complex64 and samples.flags.c_contiguous:
            self._sums[0] = 0.0
            self._counts[:] = 0
            if not self._lib.lm_measure(samples.ctypes.data, len(samples), 16, 0.98,
                                        self._sums.ctypes.data, self._counts.ctypes.data):
                return
            power, clipped, measured = float(self._sums[0]), int(self._counts[0]), int(self._counts[1])
        else:
            values = samples[::16]
            measured = len(values)
            if not measured:
                return
            power = float(np.sum(np.abs(values) ** 2, dtype=np.float64))
            clipped = int(np.count_nonzero((np.abs(values.real) >= 0.98) | (np.abs(values.imag) >= 0.98)))
        with self._lock:
            self._power += power
            self._clipped += clipped
            self._count += measured
            self._fast_clipped += clipped
            self._fast_count += measured

    def fast_snapshot(self):
        """Clipped fraction since the last call, or None without samples."""
        with self._lock:
            clipped, count = self._fast_clipped, self._fast_count
            self._fast_clipped = self._fast_count = 0
        return clipped / count if count else None

    def reset(self):
        """Forget what was measured at the old gain (both windows)."""
        with self._lock:
            self._power = 0.0
            self._clipped = self._count = self._fast_clipped = self._fast_count = 0

    def snapshot(self):
        with self._lock:
            power, clipped, count = self._power, self._clipped, self._count
            self._power = 0.0
            self._clipped = 0
            self._count = 0
        if not count:
            return None
        return 10 * math.log10(max(power / count, 1e-12)), clipped / count


def _make_freq_error_monitor(config, sample_rate, channel_count, correlator, retune=None, quiet=False):
    """Receiver frequency-error estimate for the GUI's calibration field.

    With a ``retune`` callback it can also correct automatically
    (profile ``freq_auto`` / --freq-auto, switchable live).
    """
    from core.pipeline.runtime_status import StatusPublisher
    from core.rf.freq_error import make_monitor
    from ipc.message_schema import STATUS_SOURCE_RF
    from ipc.transport.uds_seqpacket import resolve_status_socket_path
    publisher = (_quiet_publisher() if quiet
                 else StatusPublisher(resolve_status_socket_path(channel_count=channel_count), STATUS_SOURCE_RF))
    band = band_for_raster(config.sdr.center_freq, config.channelizer.channel_spacing, config.channelizer.num_channels)
    return make_monitor(sample_rate, config.channelizer.channel_spacing, channel_count, correlator,
                        publisher, config.sdr.resolved_freq_err_offset(), retune=retune,
                        auto=bool(config.sdr.freq_auto),
                        offsets=channel_frequency_offsets(
                            config.sdr.center_freq, config.channelizer.channel_spacing, channel_count)
                        if band and band.key == "t99" else None)


# Pre-discriminator low-pass, folded into each channel's resampler (no extra block), and
# the sync match that goes with it. The channelizer alone passes the whole 6.25 kHz
# raster into the FM discriminator; the signal needs about +-2 kHz. A narrower filter
# reads more weak frames but makes noise look more like a sync word (hence the stricter
# match) and tolerates less carrier offset. The matched filter stays the standard one in
# both modes: the root-raised-cosine once used for weak stations left a symbol error
# floor on strong signals. Simulated symbol error rate (AWGN, 40k symbols) and valid
# frames / false syncs on a 20 s live capture (3 weak calls / 88 idle channels):
#   none, 0.20            Es/N0 8 dB 28.7 %  12 dB 5.6 %  +500 Hz 5.6 %   34 / 4
#   2200 Hz, 0.13                    22.8 %        5.2 %          5.3 %   45 / 1
#   1800 Hz, 0.10                    19.5 %        4.9 %          6.8 %   49 / 1
#   1600 Hz + RRC, 0.08              19.2 %        9.0 %         14.3 %   42 / 3  (former weak mode)
PRE_TRANSITION_HZ = 600.0
STANDARD_PRE_CUTOFF_HZ = 2200.0
STANDARD_SYNC_RATIO = 0.13
# 弱い局向けの復調 (--weak-demod): narrower still, for stations near the noise floor.
WEAK_PRE_CUTOFF_HZ = 1800.0
WEAK_SYNC_RATIO = 0.10


def pre_filter_taps(interp, demod_rate, cutoff_hz):
    """Resampler taps (gain = interp) that also low-pass the channel at cutoff_hz."""
    return filter.firdes.low_pass(float(interp), demod_rate, cutoff_hz, PRE_TRANSITION_HZ, window.WIN_HAMMING)


def _quiet_publisher():
    """Status publisher of a 2台受信 second receiver: the GUI shows the first one's state only."""
    from core.rf.dual_demod import _NullPublisher
    return _NullPublisher()


def _closed_sink_path():
    """A throwaway file for constructing the idle IQ capture sink (closed right away)."""
    import tempfile
    return os.path.join(tempfile.gettempdir(), f"std-t98-iq-idle-{os.getpid()}.cf32")


def _capture_publisher(tb):
    """publish(state) -> {"iq_capture": state} on the status socket (GUI shows progress)."""
    if getattr(tb, "_capture_status", None) is None:
        from core.pipeline.runtime_status import StatusPublisher
        from ipc.message_schema import STATUS_SOURCE_RF
        from ipc.transport.uds_seqpacket import resolve_status_socket_path
        tb._capture_status = StatusPublisher(resolve_status_socket_path(channel_count=tb.num_channels),
                                             STATUS_SOURCE_RF)
    return lambda state: tb._capture_status.publish(payload_dict={"iq_capture": state})


def _make_spectrum_tap(config, sample_rate, channel_count):
    """GUI spectrum of the channelizer input (same centre as the streamed IQ)."""
    from core.pipeline.runtime_status import StatusPublisher
    from core.rf.spectrum import make_tap
    from ipc.message_schema import STATUS_SOURCE_RF
    from ipc.transport.uds_seqpacket import resolve_status_socket_path
    publisher = StatusPublisher(resolve_status_socket_path(channel_count=channel_count), STATUS_SOURCE_RF)
    return make_tap(config.sdr.center_freq + config.sdr.freq_offset, sample_rate, publisher)


class test3(gr.top_block):

    def __init__(self, config: BackendConfig | None = None, replay=None, remote_iq=None, correct_iq=True,
                 weak_demod=False, c_chanbank=False, ralcwi_frequencies=(), dual_demod=False,
                 frame_transport=None, quiet=False, c_frontend=False):
        """``frame_transport`` / ``quiet``: 2台受信 (core/rf/diversity.py) second receiver --
        frames go to that transport instead of the frame socket, and nothing is published
        to the GUI (no spectrum, unknown-signal marks, gain or frequency-error status)."""
        gr.top_block.__init__(self, "Test 3", catch_exceptions=True)
        self.quiet = bool(quiet)
        self.flowgraph_started = threading.Event()
        self._gain_stop = threading.Event()
        self._gain_lock = threading.RLock()
        if gr_compat.NATIVE and not (c_chanbank and c_frontend and c_frontend_available()):
            raise RuntimeError("Without GNU Radio (STD_T98_NO_GR=1, or none installed) the receiver needs the C "
                               "channel bank and front end: --c-chanbank --c-frontend and a chanbank.dll that has them")
        self._correct_iq = None if gr_compat.NATIVE else CorrectIQ(correct_iq)   # the front end replaces it

        self.config = config = config or BackendConfig()
        self.ralcwi_frequencies = tuple(ralcwi_frequencies)
        if any(not np.isfinite(value) or value <= 0 for value in self.ralcwi_frequencies):
            raise ValueError("RALCWI frequencies must be positive Hz values")
        # Chains for every channel a live band switch can reach; the ones the
        # current band does not use are gated off (switch_band).
        self.chain_count = chain_count = channel_chain_capacity(config)
        self.rf_cpu_limit = limit_rf_cpu(chain_count)
        if self.rf_cpu_limit is not None:
            print(f"RF CPU budget: {self.rf_cpu_limit} logical processors", flush=True)
        sdr_cfg = config.sdr
        rates = derive_rates(sdr_cfg, config.channelizer)

        ##################################################
        # 1. SDR / RF Parameters
        ##################################################
        self.rf_samp_rate = rf_samp_rate = sdr_cfg.sample_rate
        self.rf_freq = rf_freq = sdr_cfg.center_freq
        self.freq_offset = freq_offset = sdr_cfg.freq_offset
        self.freq_err_offset = freq_err_offset = sdr_cfg.resolved_freq_err_offset()
        # 局部発振器の位置: the SDR is tuned this far above the band centre (guard bins)
        # and a rotator in front of the first resampler shifts the band back.
        self.lo_offset = 0.0
        self.lo_rotator = None

        self.sdr_tuner_gain = sdr_tuner_gain = sdr_cfg.tuner_gain
        self.sdr_agc_enabled = sdr_agc_enabled = sdr_cfg.agc
        self.sdr_biastee_enabled = sdr_biastee_enabled = sdr_cfg.bias_tee
        self.sdr_freq_corr = sdr_freq_corr = sdr_cfg.freq_correction

        ##################################################
        # 2. Resampling & Channelization Rates (derived from sample rate)
        ##################################################
        # Stage 1: Initial resampling to the channelizer input rate
        self.resamp1_interp = resamp1_interp = rates.resamp1_interp
        self.resamp1_decim = resamp1_decim = rates.resamp1_decim
        self.samp_rate_post_resamp1 = samp_rate_post_resamp1 = rates.samp_rate_post_resamp1

        # Stage 2: PFB Channelizer
        self.pfb_num_channels = pfb_num_channels = rates.pfb_num_channels
        self.num_channels = num_channels = config.channelizer.num_channels
        self.samp_rate_post_pfb = samp_rate_post_pfb = rates.samp_rate_post_pfb

        # Stage 3: Second Resampling (per channel)
        self.resamp2_interp = resamp2_interp = rates.resamp2_interp
        self.resamp2_decim = resamp2_decim = rates.resamp2_decim
        self.demod_samp_rate = demod_samp_rate = rates.demod_samp_rate

        ##################################################
        # 3. Demodulation Parameters
        ##################################################
        self.fsk_dev = fsk_dev = 315
        self.fm_demod_gain = fm_demod_gain = demod_samp_rate / (2 * math.pi * fsk_dev)
        
        self.squelch_threshold = squelch_threshold = config.demod.squelch_threshold
        self._base_squelch = squelch_threshold
        self._reference_gain = float(sdr_cfg.tuner_gain)
        self._current_gain = self._reference_gain
        self._auto_gain = bool(sdr_cfg.resolved_auto_gain()) and not replay
        self._hw_agc = False   # the device's own AGC is running (not ours)
        self._gain_controller = AutoGainController(self._current_gain)
        self.squelch_alpha = squelch_alpha = config.demod.squelch_alpha

        ##################################################
        # 4. FSK & Timing Sync Parameters
        ##################################################
        self.baud_rate = baud_rate = 2400
        self.sps = sps = demod_samp_rate / baud_rate 
        
        self.excess_bw = excess_bw = 0.2
        self.filter_ntaps_per_sym = filter_ntaps_per_sym = 20
        self.filter_ntaps = filter_ntaps = int(sps) * filter_ntaps_per_sym 

        self.sym_sync_loop_bw = sym_sync_loop_bw = 0.06
        self.sym_sync_damping = sym_sync_damping = 1.1
        self.sym_sync_ted_gain = sym_sync_ted_gain = 0.1
        self.sym_sync_max_dev = sym_sync_max_dev = 0.02
        self.sym_sync_osps = sym_sync_osps = 1
        self.sym_sync_interp = sym_sync_interp = 128

        ##################################################
        # 5. Gains and Miscellaneous
        ##################################################
        self.post_filt_gain = post_filt_gain = 0.23
        self.post_sync_gain = post_sync_gain = 5

        ##################################################
        # 6. PFB Taps Generation
        ##################################################
        pfb_cutoff = samp_rate_post_pfb / 2.0
        pfb_trans_bw = pfb_cutoff * 0.5 
        
        self.pfb_taps = filter.firdes.low_pass_2(
            1.0,
            samp_rate_post_resamp1,
            pfb_cutoff,
            pfb_trans_bw,
            80.0,
            window.WIN_BLACKMAN_HARRIS
        )

        ##################################################
        # 7. Sync Word Correlator Setup
        ##################################################
        self.sync_error_threshold_ratio = sync_error_threshold_ratio = STANDARD_SYNC_RATIO
        # 弱い局向けの復調 (--weak-demod): a narrower pre-discriminator low-pass and a
        # stricter sync match than the standard ones (see STANDARD_PRE_CUTOFF_HZ above).
        self.weak_demod = bool(weak_demod)
        # 両方式で復調 (--dual-demod, C channel bank only): the chains below are the
        # standard ones and a second bank demodulates weak-style (core/rf/dual_demod.py).
        self.dual_demod = bool(dual_demod) and bool(c_chanbank)
        if dual_demod and not c_chanbank:
            print("Dual demodulation needs the C channel bank; not enabled", flush=True)
        if self.dual_demod:
            self.weak_demod = False
        if self.weak_demod:
            sync_error_threshold_ratio = self.sync_error_threshold_ratio = WEAK_SYNC_RATIO
        self.sync_packet_len = sync_packet_len = 192

        ##################################################
        # Blocks
        ##################################################
        self.replay = replay
        self.remote_iq = remote_iq
        self.dqpsk_branches = []   # set by main() once DQPSK branches are attached
        self.dqpsk_scanner = None  # core.rf.dqpsk_scan controller (--dqpsk-scan)
        if remote_iq:
            from core.rf.remote_iq_blocks import IQNetworkSource
            from core.pipeline.runtime_status import StatusPublisher
            from ipc.message_schema import STATUS_SOURCE_RF
            from ipc.transport.uds_seqpacket import resolve_status_socket_path
            publisher = StatusPublisher(resolve_status_socket_path(channel_count=num_channels), STATUS_SOURCE_RF)
            self._remote_source = IQNetworkSource(remote_iq, publisher, getattr(remote_iq, 'endpoint', ''))
        elif replay:
            # A recording from std_t98_record_iq.py is already past stage 1, so
            # it joins the flowgraph at the channelizer. This lets the whole
            # four-process stack be exercised on a machine with no SDR at all,
            # deterministically and as often as needed.
            self.file_source = blocks.file_source(
                gr.sizeof_gr_complex, str(replay), False)
            self.replay_throttle = blocks.throttle(
                gr.sizeof_gr_complex, samp_rate_post_resamp1, True, 0)
        else:
            self.lo_offset = resolve_lo_offset(sdr_cfg, config.channelizer)
            self._source = open_source(sdr_cfg, self.lo_offset)
            if self.lo_offset:
                print(f"LO offset: {self.lo_offset / 1e3:+.2f} kHz from the band centre (guard bins)", flush=True)
            if self._source.is_hackrf:
                self._reference_gain = self._current_gain = self._source.hackrf_gains.total_db
                self._gain_controller = HackRFAutoGainController(self._source.hackrf_gains)
            self._hw_agc = bool(sdr_cfg.agc) and self._source.has_agc
            if self._hw_agc:
                self._auto_gain = False  # Hardware owns the gain in this mode.
            self._level_meter = _InputLevelMeter()
            self.soapy_source_0 = self._source.source

            # Names kept for anything that reached into the flowgraph before
            # the device handling lives in core.rf.sdr_source (the names are from when this was a SoapySDR source).
            self.set_soapy_source_0_gain_mode = self._source.set_gain_mode
            self.set_soapy_source_0_gain = self._source.set_gain
            self.set_soapy_source_0_bias = self._source.set_bias
            self.soapy_rtlsdr_source_0 = self.soapy_source_0
            self.set_auto_gain_options(sdr_cfg.auto_gain_call_hold, sdr_cfg.auto_gain_max)
            self.set_call_channels(sdr_cfg.auto_gain_call_freqs, sdr_cfg.auto_gain_call_only)

        self.rational_resampler_1 = filter.rational_resampler_ccc(
                interpolation=resamp1_interp,
                decimation=resamp1_decim,
                taps=[],
                fractional_bw=0)
        
        ##################################################
        # PFB Channelizer & Mapping
        ##################################################
        # GNU Radio rewrites its FFTW wisdom file for each of the ~256 FFT plans the
        # channelizer makes (about 4 s here); see core/rf/fftw_wisdom.py.
        # C フロントエンド (--c-frontend): core/rf/frontend.py does the rotator, the resampler, the DC
        # correction and this channelizer in C, feeding the C channel bank directly.
        self.c_frontend = bool(c_frontend) and bool(c_chanbank) and c_frontend_available()
        if c_frontend and not self.c_frontend:
            print("C front end unavailable (needs --c-chanbank and a chanbank.dll with fe_create); "
                  "using the GNU Radio blocks", flush=True)
        if self.c_frontend:
            self.pfb_channelizer_ccf_0 = None
        else:
            with fftw_wisdom.fast_plans():
                self.pfb_channelizer_ccf_0 = pfb.channelizer_ccf(
                    pfb_num_channels,
                    self.pfb_taps,
                    1.0
                )
        
        # Ports 0..neg-1 -> top FFT bins (negative freqs, CH below centre),
        # port neg -> bin 0 (centre channel), then low positive bins, then the
        # unused bins (attached to null sinks below). Derived from the channel
        # counts so it tracks pfb_num_channels / num_channels automatically.
        self.channel_map = rates.channel_map
        if self.pfb_channelizer_ccf_0 is not None:
            self.pfb_channelizer_ccf_0.set_channel_map(self.channel_map)
        
        ##################################################
        # Per-Channel Blocks
        ##################################################
        self.channel_gate = [None] * chain_count
        self.simple_squelch = [None] * chain_count
        self.rational_resampler_2 = [None] * chain_count
        self.analog_quadrature_demod = [None] * chain_count
        self.dc_blocker = [None] * chain_count
        self.fft_filter = [None] * chain_count
        self.symbol_sync = [None] * chain_count
        self.channel_bank = None

        standard_resamp2_taps = pre_filter_taps(resamp2_interp, demod_samp_rate, STANDARD_PRE_CUTOFF_HZ)
        resamp2_taps = (pre_filter_taps(resamp2_interp, demod_samp_rate, WEAK_PRE_CUTOFF_HZ)
                        if self.weak_demod else standard_resamp2_taps)
        rx_taps = make_rx_taps(demod_samp_rate, baud_rate, excess_bw, filter_ntaps)
        # Fold the fixed gain into the filter instead of scheduling another
        # block/thread for every channel.
        rx_taps = [tap * post_filt_gain for tap in rx_taps]
        self._ralcwi_resampler_taps = None
        self._ralcwi_rx_taps = None
        selected = set(frequency_indices(self.ralcwi_frequencies, rf_freq+freq_offset,
                                        num_channels, config.channelizer.channel_spacing)) if self.weak_demod else set()
        if self.weak_demod and self.ralcwi_frequencies:
            standard = filter.rational_resampler_ccc(interpolation=resamp2_interp,
                decimation=resamp2_decim, taps=standard_resamp2_taps, fractional_bw=0)
            self._ralcwi_resampler_taps = standard.taps()
            self._ralcwi_rx_taps = rx_taps
        self._weak_resampler_taps, self._weak_rx_taps = resamp2_taps, rx_taps
        # 高速チャネル処理 (--c-chanbank): core/rf/chanbank runs all of the chain below
        # for every channel in one block (same stages, ported from GNU Radio).
        self.c_chanbank = bool(c_chanbank)
        if self.c_chanbank:
            self.simple_squelch = self.rational_resampler_2 = self.analog_quadrature_demod = []
            self.dc_blocker = self.fft_filter = self.symbol_sync = self.channel_gate = []
        for ch in range(0 if self.c_chanbank else chain_count):
            # A disabled copy consumes its input and outputs nothing, so the
            # chain behind it sleeps (97 gates: +0.02 core; 87 idle chains: none measurable).
            self.channel_gate[ch] = blocks.copy(gr.sizeof_gr_complex)
            self.channel_gate[ch].set_enabled(ch < num_channels)
            self.simple_squelch[ch] = analog.simple_squelch_cc((squelch_threshold), squelch_alpha)
            
            self.rational_resampler_2[ch] = filter.rational_resampler_ccc(
                interpolation=resamp2_interp,
                decimation=resamp2_decim,
                taps=self._ralcwi_resampler_taps if ch in selected else resamp2_taps,
                fractional_bw=0)

            self.analog_quadrature_demod[ch] = analog.quadrature_demod_cf(fm_demod_gain)
            # SDR# removes residual carrier offset before timing/quantization.
            # A small FM DC bias otherwise moves all four symbol levels and
            # corrupts control and voice bits together. Keep enough averaging
            # history to preserve data symbols rather than following each one.
            self.dc_blocker[ch] = filter.dc_blocker_ff(8192, True)

            self.fft_filter[ch] = filter.fft_filter_fff(1, self._ralcwi_rx_taps if ch in selected else rx_taps, 1)
            self.fft_filter[ch].declare_sample_delay(0)
            
            self.symbol_sync[ch] = digital.symbol_sync_ff(
                digital.TED_GARDNER,
                sps,
                sym_sync_loop_bw,
                sym_sync_damping,
                sym_sync_ted_gain,
                sym_sync_max_dev,
                sym_sync_osps,
                digital.constellation_bpsk().base(),
                digital.IR_MMSE_8TAP,
                sym_sync_interp,[])
                
        # 240 symbols = 100 ms per call: the Python block's per-call cost with
        # 97 inputs dominated its CPU at ~140 calls/s. Frames arrive up to 0.1 s
        # later, well inside the audio service's jitter buffer. The block takes
        # each channel's symbols independently, so channels whose timing loops
        # run at slightly different rates can never stall the flowgraph.
        self.sync_word_corr = sync_word_corr.sync_word_correlator(
            num_channels=chain_count,
            sync_word=None,
            error_threshold_ratio=sync_error_threshold_ratio,
            packet_len=sync_packet_len, input_gain=post_sync_gain,
            batch_symbols=SYNC_BATCH_SYMBOLS, transport=frame_transport,
            status_publisher=_quiet_publisher() if self.quiet else None)
        if self.c_chanbank:
            from core.rf.channel_bank import ChannelBankSink, ChannelDsp
            reference = filter.rational_resampler_ccc(interpolation=resamp2_interp, decimation=resamp2_decim,
                                                      taps=resamp2_taps, fractional_bw=0)
            dsp = ChannelDsp(chain_count, resamp2_interp, reference.taps(), squelch_threshold, squelch_alpha,
                             fm_demod_gain, 8192, rx_taps, sps, sym_sync_loop_bw, sym_sync_damping,
                             sym_sync_ted_gain, sym_sync_max_dev)
            if self.weak_demod and self.ralcwi_frequencies:
                def standard_dsp(count):
                    return ChannelDsp(count, resamp2_interp, self._ralcwi_resampler_taps,
                        squelch_threshold, squelch_alpha, fm_demod_gain, 8192, self._ralcwi_rx_taps,
                        sps, sym_sync_loop_bw, sym_sync_damping, sym_sync_ted_gain, sym_sync_max_dev, threads=1)
                dsp = SelectedChannelDsp(dsp, standard_dsp, self.ralcwi_frequencies,
                    rf_freq+freq_offset, num_channels, config.channelizer.channel_spacing)
            for ch in range(num_channels, chain_count):
                dsp.set_enabled(ch, False)
            if self.dual_demod:
                from core.rf.dual_demod import DualChannelBankSink, make_weak_correlator
                weak_reference = filter.rational_resampler_ccc(
                    interpolation=resamp2_interp, decimation=resamp2_decim, fractional_bw=0,
                    taps=pre_filter_taps(resamp2_interp, demod_samp_rate, WEAK_PRE_CUTOFF_HZ))
                weak_dsp = ChannelDsp(chain_count, resamp2_interp, weak_reference.taps(), squelch_threshold,
                                      squelch_alpha, fm_demod_gain, 8192, rx_taps, sps, sym_sync_loop_bw,
                                      sym_sync_damping, sym_sync_ted_gain, sym_sync_max_dev)
                for ch in range(num_channels, chain_count):
                    weak_dsp.set_enabled(ch, False)
                self.weak_sync_word_corr = make_weak_correlator(
                    chain_count, error_threshold_ratio=WEAK_SYNC_RATIO, packet_len=sync_packet_len,
                    input_gain=post_sync_gain, batch_symbols=SYNC_BATCH_SYMBOLS)
                self.channel_bank = DualChannelBankSink(dsp, weak_dsp, self.sync_word_corr,
                                                        self.weak_sync_word_corr, samp_rate_post_pfb)
            else:
                self.channel_bank = ChannelBankSink(dsp, self.sync_word_corr)
            self.sync_word_corr.ghost_plan = self._ghost_plan(num_channels)
            if not self.dual_demod and os.environ.get("STD_T98_RF_NATIVE_CORRELATOR", "1") != "0":
                # The correlator in C (core/rf/chanbank/rf_correlator.c; STD_T98_RF_NATIVE_CORRELATOR=0 keeps the Python
                # one), the Python one only holding the state
                # the monitors read; the replays and the shadow check showed the same frames.
                try:
                    from core.rf.native_correlator import NativeCorrelator
                    self.channel_bank.correlator = NativeCorrelator(self.sync_word_corr, dsp, live=True)
                    note = "C correlator: on"
                except Exception as exc:
                    note = f"C correlator not started, the Python one runs: {exc!r}"
                print(note, flush=True)
                # The captured backend log is locked while it runs: this line is readable at once.
                try:
                    with open(os.path.join(tempfile.gettempdir(), "std-t98-rf-native.log"), "a",
                              encoding="utf-8") as log:
                        log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {note}\n")
                except OSError:
                    pass
            elif not self.dual_demod and os.environ.get("STD_T98_RF_SHADOW") == "1":
                # The C correlator beside this one on the same batches (core/rf/native_correlator.py).
                try:
                    from core.rf.native_correlator import CorrelatorShadow
                    self.channel_bank.correlator = CorrelatorShadow(self.sync_word_corr, dsp)
                    print("C correlator shadow check: on", flush=True)
                except Exception as exc:
                    print(f"C correlator shadow check not started: {exc!r}", flush=True)
            print(f"C channel bank: {chain_count} chains on {dsp.threads} threads"
                  + (" x 2 (standard + weak, best frame kept)" if self.dual_demod else ""), flush=True)
            if self.c_frontend:
                from core.rf.frontend_block import FrontEndBlock
                from core.rf.lo_offset import phase_increment
                # A recording or a remote receiver already delivers the channelizer's rate.
                already_resampled = bool(self.replay or self.remote_iq)
                resampler_taps = None if already_resampled else np.real(
                    np.array(self.rational_resampler_1.taps(), dtype=np.complex128))
                self.frontend_block = FrontEndBlock(
                    pfb_num_channels, self.pfb_taps,
                    1 if already_resampled else resamp1_interp, 1 if already_resampled else resamp1_decim,
                    resampler_taps,
                    phase_increment(self.lo_offset, rf_samp_rate) if self.lo_offset and not already_resampled else None,
                    self.channel_map[:chain_count],
                    samp_rate_post_resamp1 if already_resampled else rf_samp_rate,
                    correct=correct_iq, batch_seconds=WIDEBAND_BATCH_SECONDS,
                    # With GNU Radio the front end reads the radio's ring itself (no reader block);
                    # the native runtime pumps sources through work() and keeps the reader block.
                    radio=None if already_resampled or gr_compat.NATIVE else self._source.source)
                self.frontend_block.bank = self.channel_bank
                self._correct_iq = self.frontend_block
                stages = ("DC correction" if already_resampled
                          else f"rotator, resampler {resamp1_interp}/{resamp1_decim}, DC correction")
                print(f"C front end: {stages} and the {pfb_num_channels}-bin channelizer in C", flush=True)

        ##################################################
        # Connections
        ##################################################
        if self.remote_iq:
            self.connect(self._remote_source, self._correct_iq)
        elif self.replay:
            self.connect((self.file_source, 0), (self.replay_throttle, 0))
            self.connect(self.replay_throttle, self._correct_iq)
        else:
            # No throttle here: the SDR's sample clock already paces the
            # flowgraph, and GNU Radio's throttle is explicitly not meant to
            # share a graph with a hardware source.
            # The former rotator_cc(0.0) here was a 2 MS/s no-op block.
            if self.c_frontend:
                if self.frontend_block.radio is None:
                    self.connect((self.soapy_source_0, 0), (self._correct_iq, 0))
            else:
                from core.rf.lo_offset import connect_shifted
                self.lo_rotator = connect_shifted(self, self.soapy_source_0, self.rational_resampler_1,
                                                  self.lo_offset, rf_samp_rate)
            if self.c_frontend:
                # The front end takes every radio sample once: it measures them (one GNU Radio
                # block and ~240 Python calls a second fewer).
                self.frontend_block.level_meter = self._level_meter
            else:
                self.connect((self.soapy_source_0, 0), (self._level_meter, 0))
            if not self.c_frontend:
                self.connect(self.rational_resampler_1, self._correct_iq)

        # 受信信号の記録 (解析用): a file sink on the channelizer input, closed (dropping
        # everything) until start_iq_capture opens it. Recorded before the IQ
        # correction, which is exactly where --replay joins, so a capture replays as it ran.
        self.iq_capture = None
        self._iq_capture_timer = None
        if not self.replay and not self.quiet:
            self.iq_capture = blocks.file_sink(gr.sizeof_gr_complex, _closed_sink_path(), False)
            self.iq_capture.close()
            try:
                os.remove(_closed_sink_path())   # only a placeholder; do not leave one per start in %TEMP%
            except OSError:
                pass
            if self.c_frontend and not self.remote_iq:
                self.connect((self._correct_iq, 1), (self.iq_capture, 0))      # the stream before the correction
            else:
                self.connect(self._remote_source if self.remote_iq else self.rational_resampler_1, self.iq_capture)
        self.iq_capture_rate = samp_rate_post_resamp1

        if self.c_frontend:
            if self.iq_capture is None or self.remote_iq:
                # Every output port of a block must be connected: nobody records this stream here.
                self._pre_correction_sink = blocks.null_sink(gr.sizeof_gr_complex)
                self.connect((self._correct_iq, 1), (self._pre_correction_sink, 0))
            # The spectrum and the frequency-error monitor are called by the front end itself
            # (_read_corrected); the DQPSK branches, when attached, still read port 0 as blocks.
            self._corrected_sink = blocks.null_sink(gr.sizeof_gr_complex)
            self.connect((self._correct_iq, 0), (self._corrected_sink, 0))
        else:
            self.connect(self._correct_iq, self.pfb_channelizer_ccf_0)
        self.spectrum_tap = None
        self.unknown_signals = None
        if not self.quiet:
            self.spectrum_tap = _make_spectrum_tap(config, samp_rate_post_resamp1, num_channels)
            self.spectrum_tap.squelch_db = self.squelch_threshold   # until the first _apply_squelch
            self._read_corrected(self.spectrum_tap)
        from core.pipeline.runtime_status import StatusPublisher
        from core.rf.unknown_signals import attach_unknown_signals
        from ipc.message_schema import STATUS_SOURCE_RF
        from ipc.transport.uds_seqpacket import resolve_status_socket_path
        if not self.quiet:
            self.unknown_signals = attach_unknown_signals(
                self, StatusPublisher(resolve_status_socket_path(channel_count=num_channels), STATUS_SOURCE_RF),
                self._dqpsk_known_channels)
        # A remote IQ client's error belongs to the server's radio and profile.
        self.freq_error_monitor = None
        if not self.remote_iq:
            retune = None if self.replay else self.retune_freq_error
            self.freq_error_monitor = _make_freq_error_monitor(config, samp_rate_post_resamp1, num_channels,
                                                               self.sync_word_corr, retune, quiet=self.quiet)
            self._read_corrected(self.freq_error_monitor)

        for ch in range(0 if self.c_frontend else chain_count):
            if self.channel_bank is not None:
                self.connect((self.pfb_channelizer_ccf_0, ch), (self.channel_bank, ch))
                continue
            self.connect((self.pfb_channelizer_ccf_0, ch), (self.channel_gate[ch], 0))
            self.connect((self.channel_gate[ch], 0), (self.simple_squelch[ch], 0))
            self.connect((self.simple_squelch[ch], 0), (self.rational_resampler_2[ch], 0))
            self.connect((self.rational_resampler_2[ch], 0), (self.analog_quadrature_demod[ch], 0))
            self.connect((self.analog_quadrature_demod[ch], 0), (self.dc_blocker[ch], 0))
            self.connect((self.dc_blocker[ch], 0), (self.fft_filter[ch], 0))
            self.connect((self.fft_filter[ch], 0), (self.symbol_sync[ch], 0))
            self.connect((self.symbol_sync[ch], 0), (self.sync_word_corr, ch))

        self.null_sinks = []
        for ch in range(pfb_num_channels if self.c_frontend else chain_count, pfb_num_channels):
            ns = blocks.null_sink(gr.sizeof_gr_complex)
            self.null_sinks.append(ns)
            self.connect((self.pfb_channelizer_ccf_0, ch), (ns, 0))

        self._batch_wideband(rf_samp_rate, samp_rate_post_resamp1)

    def pipeline_plan(self):
        """What the RF program (native_ui/src/rf_backend_main.c) needs to run this receiver's C pipeline: the
        front end's, the channel bank's and the correlator's construction arguments (filter taps included)
        and their current settings, as built here from the configuration. JSON-ready."""
        block, sink = getattr(self, "frontend_block", None), self.channel_bank
        if block is None or sink is None or type(sink).__name__ != "ChannelBankSink" or not hasattr(sink.dsp, "plan"):
            raise ValueError("the pipeline plan needs the C front end and the plain C channel bank")
        corr = self.sync_word_corr
        plan = corr.ghost_plan or {}
        return {
            "version": 1,
            "frontend": dict(block.frontend.plan, batch_in=int(block.batch_in), input_rate=block.input_rate),
            "bank": dict(sink.dsp.plan, enabled=list(sink.dsp.enabled), lookback_samples=int(sink.dsp.lookback_samples),
                         fsk=not getattr(self, "fsk_off", False)),
            "correlator": {
                "sync_word": [float(v) for v in corr.sync_word], "threshold_ratio": float(corr.threshold_ratio),
                "input_gain": float(corr.input_gain), "flywheel_probe": bool(corr.flywheel_probe),
                "frame_refine": bool(corr.frame_refine), "backfill": bool(corr.backfill),
                "lookback": corr.lookback_source is not None,
                "ghost_plan": None if not corr.ghost_plan else {
                    "spur_step_hz": float(plan.get("spur_step_hz") or 0.0), "spacing_hz": float(plan.get("spacing_hz") or 0.0),
                    "center_index": float(plan.get("center_index", corr.channel_count // 2)),
                    "lo_channels": float(plan.get("lo_channels", 0.0)),
                    "num_channels": int(plan.get("num_channels", corr.channel_count))},
            },
            "sdr": self._sdr_plan(),
            "gain": self._gain_plan(),
            "monitors": self._monitor_plan(),
            **({"dqpsk": self.dqpsk_plan} if getattr(self, "dqpsk_plan", None) else {}),
        }

    def _channel_offsets(self):
        return channel_frequency_offsets(self.rf_freq, self.config.channelizer.channel_spacing, self.num_channels)

    def _monitor_plan(self):
        """The spectrum, unknown-signal and frequency-error monitors on the corrected stream."""
        monitor = getattr(self, "freq_error_monitor", None)
        return {"spectrum": getattr(self, "spectrum_tap", None) is not None,
                "unknown_signals": getattr(self, "unknown_signals", None) is not None,
                "freq_error": monitor is not None,
                "rate": float(self.samp_rate_post_resamp1), "spacing": float(self.config.channelizer.channel_spacing),
                "num_channels": int(self.num_channels),
                "channel_offsets": self._channel_offsets(),
                "center_hz": float(self.spectrum_tap.center_hz) if getattr(self, "spectrum_tap", None) is not None
                else float(self.rf_freq + self.freq_offset),
                "applied_hz": float(monitor.corrector.applied_hz) if monitor is not None else float(self.freq_err_offset),
                "freq_auto": bool(monitor.auto) if monitor is not None else False,
                "retune_base_hz": float(self.rf_freq + self.freq_offset + self.lo_offset),
                # for a band switch (switch_band) and the IQ capture's metadata (start_iq_capture)
                "rf_freq": float(self.rf_freq), "freq_offset": float(self.freq_offset), "lo_offset": float(self.lo_offset),
                "args": [str(arg) for arg in sys.argv[1:]]}

    def _gain_plan(self):
        """The gain control's state (run_auto_gain / run_fast_clip / _apply_squelch), resolved."""
        controller = getattr(self, "_gain_controller", None)
        software = isinstance(controller, AutoGainController)
        counted = self._counted_call_channels() if hasattr(self, "_call_channels") else None
        source = getattr(self, "_source", None)
        return {"auto": bool(getattr(self, "_auto_gain", False)), "hw_agc": bool(getattr(self, "_hw_agc", False)),
                "has_agc": bool(getattr(source, "has_agc", False)), "hackrf": bool(getattr(source, "is_hackrf", False)),
                "current_gain": float(self._current_gain), "reference_gain": float(self._reference_gain),
                "base_squelch": float(self._base_squelch),
                "call_hold": bool(software and controller.call_hold),
                "ceiling_db": controller.ceiling_db if software else None,
                "minimum_db": controller.minimum_db if software else 0.0,
                "maximum_db": controller._range_max_db if software else 100.0,
                "counted_channels": None if counted is None else sorted(counted)}

    def _sdr_plan(self):
        """How core.rf.sdr_source.open_source opens and sets up this receiver's radio, resolved."""
        from core.rf.sdr_source import _buffer_arguments, _device_selection
        cfg = self.config.sdr
        serial, index = _device_selection(cfg.device_args)
        buf_len, buf_num = _buffer_arguments(cfg.resolved_stream_args())
        hackrf = cfg.resolved_hackrf_gains() if cfg.driver == "hackrf" else None
        return {"driver": cfg.driver, "serial": serial, "index": int(index), "buf_len": int(buf_len),
                "buf_num": int(buf_num), "sample_rate": float(cfg.sample_rate),
                "bandwidth": float(cfg.resolved_bandwidth()) if cfg.resolved_bandwidth() else None,
                "frequency": float(cfg.tuned_freq() + self.lo_offset), "freq_correction": float(cfg.freq_correction or 0.0),
                "bias_tee": bool(cfg.bias_tee), "agc": bool(cfg.agc), "tuner_gain": float(self._current_gain),
                "hackrf": None if hackrf is None else {"lna": int(hackrf.lna), "vga": int(hackrf.vga), "amp": bool(hackrf.amp)},
                "device": cfg.device_string()}

    def _read_corrected(self, block):
        """``block`` reads the corrected channelizer-rate stream: the C front end calls its work()
        with each batch it produces (no GNU Radio block, thread and Python gateway call of its own);
        otherwise it is a flowgraph block behind the correction."""
        if self.c_frontend:
            self.frontend_block.taps.append(block)
        else:
            self.connect(self._correct_iq, block)

    def _batch_wideband(self, input_rate, channelizer_rate):
        """Run the wideband chain and channelizer on WIDEBAND_BATCH_SECONDS pieces.

        Uses output multiples: when input runs short the scheduler halves the
        call size down to 1, ignoring set_min_noutput_items (live, calls of
        8-256 samples were observed with it set).
        """
        if self.c_frontend:
            # The C front end takes WIDEBAND_BATCH_SECONDS of input a call (core/rf/frontend_block.py);
            # the source and the feeders only need room for a couple of those.
            batch = self.frontend_block.batch_in
            if self.remote_iq:
                self._remote_source.set_min_output_buffer(2 * batch)
            elif self.replay:
                self.file_source.set_min_output_buffer(2 * batch)
                self.replay_throttle.set_min_output_buffer(2 * batch)
            else:
                self.soapy_source_0.set_min_output_buffer(2 * batch + 4096)
            return
        per_channel = max(1, int(round(channelizer_rate / self.pfb_num_channels * WIDEBAND_BATCH_SECONDS)))
        wideband = per_channel * self.pfb_num_channels
        if self.remote_iq:
            feeders = [self._remote_source]
        elif self.replay:
            feeders = [self.file_source, self.replay_throttle]
        else:
            # Room for one resampler call's input plus what arrives meanwhile.
            room = 2 * int(math.ceil(wideband * input_rate / channelizer_rate)) + 4096
            self.soapy_source_0.set_min_output_buffer(room)
            if self.lo_rotator is not None:
                self.lo_rotator.set_min_output_buffer(room)
            # A multiple of the interpolation keeps whole resampler phases.
            wideband = math.lcm(wideband, self.resamp1_interp)
            self.rational_resampler_1.set_output_multiple(wideband)
            feeders = [self.rational_resampler_1]
        iq = self._correct_iq
        for block in feeders + [iq.correction, iq.dc_estimate, iq.scale, iq.output]:
            block.set_min_output_buffer(2 * wideband)
        for block in (self.pfb_channelizer_ccf_0.s2ss, self.pfb_channelizer_ccf_0.pfb):
            block.set_output_multiple(per_channel)
            block.set_min_output_buffer(2 * per_channel)

    def set_squelch_threshold(self, threshold_db):
        """Re-tune every channel's squelch on a running flowgraph.

        analog.simple_squelch_cc supports changing its threshold live (the
        same mechanism GRC range widgets use), so this needs no restart.
        """
        self._base_squelch = float(threshold_db)
        self._apply_squelch()

    def _apply_squelch(self):
        # The user's threshold is clamped to -100..0 dB, but the gain offset is
        # not: after a strong signal cuts the gain by 24 dB the channel noise
        # drops 24 dB too, and holding the threshold at -100 then squelched weak
        # stations for the whole recovery. -100 is not a special "always open"
        # value to simple_squelch, just a level, so lower is fine.
        base = max(-100.0, min(0.0, self._base_squelch))
        threshold_db = min(0.0, base + self._current_gain - self._reference_gain)
        self.squelch_threshold = threshold_db
        for squelch in self.simple_squelch:
            squelch.set_threshold(threshold_db)
        if getattr(self, "channel_bank", None) is not None:
            self.channel_bank.set_squelch_threshold(threshold_db)
        if getattr(self, "spectrum_tap", None) is not None:
            self.spectrum_tap.squelch_db = threshold_db

    def _set_chain_enabled(self, ch, enabled):
        if self.channel_bank is not None:
            self.channel_bank.set_channel_enabled(ch, enabled)
        else:
            self.channel_gate[ch].set_enabled(enabled)

    def start_iq_capture(self, path, seconds, publish=None):
        """Write ``seconds`` of channelizer input to ``path`` (+ ``path``.json with what a replay needs)."""
        if self.iq_capture is None:
            raise RuntimeError("IQ capture is not available while replaying")
        import json
        from pathlib import Path
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        if self._iq_capture_timer is not None:
            self._iq_capture_timer.cancel()
            self.iq_capture.close()
        meta = {"sample_rate": float(self.iq_capture_rate), "seconds": float(seconds),
                "started": time.strftime("%Y-%m-%d %H:%M:%S"),
                # The band now (a live band switch leaves --band in args at the start value).
                "center_hz": float(self.rf_freq), "num_channels": int(self.num_channels),
                "freq_err_offset_hz": float(self.freq_err_offset),
                # Shifted back before this recording point: the file is centred on center_hz.
                "lo_offset_hz": float(getattr(self, "lo_offset", 0.0)),
                "args": [arg for arg in sys.argv[1:]],
                "replay": "python std_t98_30ch_multi_rf_backend.py <args> --replay " + path.name}
        Path(str(path) + ".json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        self.iq_capture.open(str(path))
        self.iq_capture.set_unbuffered(False)
        if publish:
            publish({"state": "recording", "path": str(path), "seconds": float(seconds)})

        def finish():
            self.iq_capture.close()
            self._iq_capture_timer = None
            # file_sink closes the file in its next work() call: wait for the size to settle.
            size, settled = -1, 0
            for _ in range(40):
                time.sleep(0.05)
                now = path.stat().st_size if path.exists() else 0
                settled = settled + 1 if now == size else 0
                size = now
                if settled >= 3:
                    break
            if publish:
                size = path.stat().st_size if path.exists() else 0
                publish({"state": "done", "path": str(path), "seconds": size / 8 / self.iq_capture_rate,
                         "bytes": size})
        self._iq_capture_timer = threading.Timer(float(seconds), finish)
        self._iq_capture_timer.daemon = True
        self._iq_capture_timer.start()

    def set_gain_control(self, auto, gain_db, hardware_agc=True):
        """Switch between fixed gain, the device's AGC and our own controller.

        ``hardware_agc`` only matters in auto: with it the tuner decides (and
        we just follow its gain), without it core.rf.auto_gain does.
        """
        if self.replay or self.remote_iq:
            return
        if not math.isfinite(gain_db):
            return
        with self._gain_lock:
            if self._source.is_hackrf:
                gains = HackRFGains.from_total(gain_db)
                self.set_hackrf_gain_control(auto, gains.lna, gains.vga, gains.amp)
                return
            use_hardware = bool(auto) and bool(hardware_agc) and self._source.has_agc
            self._source.set_gain_mode(0, use_hardware)
            self._hw_agc = use_hardware
            self._auto_gain = bool(auto) and not use_hardware
            if not auto:
                self._set_gain(max(0.0, min(100.0, float(gain_db))))
            elif self._auto_gain:
                # Our controller takes over from wherever the gain is now.
                self._follow_hardware_gain()
            self._gain_controller.reset(self._current_gain)

    def set_auto_gain_options(self, call_hold, max_gain_db):
        """通話中は上げない / 上限ゲイン (core.rf.auto_gain); HackRF's stage controller has neither."""
        with self._gain_lock:
            controller = self._gain_controller
            if isinstance(controller, AutoGainController):
                controller.call_hold = bool(call_hold)
                controller.set_ceiling(max_gain_db)

    def set_call_channels(self, frequencies, only):
        """Which channels count as "a call" for 通話中は上げない: the GUI leaves out 除外 and
        聞かない, or counts only ソロ (raster Hz, so a band switch keeps the meaning)."""
        self._call_channels = (frozenset(int(round(f)) for f in frequencies), bool(only))

    def _counted_call_channels(self):
        """Channel indexes whose transmissions count as a call now, or None for all."""
        frequencies, only = getattr(self, "_call_channels", (frozenset(), False))
        if not frequencies and not only:
            return None
        spacing = self.config.channelizer.channel_spacing
        center = getattr(self, "rf_freq", self.config.sdr.center_freq) + getattr(
            self, "freq_offset", self.config.sdr.freq_offset)
        band = band_for_raster(self.rf_freq, spacing, self.num_channels)
        if band and band.key == "t99":
            offsets = self._channel_offsets()
            listed = {i for i, offset in enumerate(offsets) if any(abs(frequency - center - offset) < spacing / 2 for frequency in frequencies)}
        else:
            listed = {int(round((frequency - center) / spacing)) + self.num_channels // 2 for frequency in frequencies}
        return listed if only else set(range(self.num_channels)) - listed

    def set_hackrf_gain_control(self, auto, lna_gain, vga_gain, amp):
        if self.replay or self.remote_iq:
            return
        gains = HackRFGains(lna_gain, vga_gain, amp)
        if not self._source.is_hackrf:
            raise ValueError("HackRF controls received for a different SDR")
        with self._gain_lock:
            self._auto_gain = bool(auto)
            if not auto:
                self._set_hackrf_gains(gains)
            self._gain_controller.reset(self._source.hackrf_gains, reset_cooldown=True)

    def _set_hackrf_gains(self, gains):
        try:
            self._source.set_hackrf_gains(0, gains)
        except (RuntimeError, ValueError) as exc:
            print(f"Could not set HackRF gains: {exc}", file=sys.stderr, flush=True)
        finally:
            # A failed multi-stage write can still have changed one stage.
            actual = self._source.read_hackrf_gains()
            self._source.hackrf_gains = actual
            self._current_gain = actual.total_db
            self._gain_controller.reset(actual)
            self._apply_squelch()

    def _set_gain(self, gain_db):
        try:
            self._source.set_gain(0, gain_db)
        except Exception as exc:
            print(f"Could not set SDR gain to {gain_db:g} dB: {exc}", file=sys.stderr)
            self._gain_controller.reset(self._current_gain)
            return
        # The tuner rounds to its own steps and stops at its maximum (RTL-SDR about 49.6 dB) while the
        # GUI and the auto-gain range allow 0-100 dB. The squelch offset must follow the gain the device
        # really has: with the requested 100 dB it rose by 50 dB too many and closed every channel
        # (shown as スケルチ 0 dB). In the device's AGC mode nothing is written; _follow_hardware_gain reads it.
        actual = None
        if not (self._hw_agc and getattr(self._source, "has_agc", False)):
            read_gain = getattr(self._source, "read_gain", None)
            actual = read_gain() if read_gain is not None else None
        self._current_gain = gain_db if actual is None else float(actual)
        if actual is not None and abs(self._current_gain - gain_db) >= .05 and hasattr(self._gain_controller, "gain_db"):
            # keep the auto-gain controller on the device's value, so it does not climb past the top
            self._gain_controller.gain_db = self._gain_controller._clamp(self._current_gain)
        self._apply_squelch()

    def _gain_total_db(self):
        if self._source.is_hackrf:
            return float(self._source.hackrf_gains.total_db)
        return float(self._current_gain)

    def _hardware_agc(self):
        return bool(self._hw_agc)

    def _follow_hardware_gain(self):
        """Take the gain the device actually has (the AGC moves it, we do not).

        Without this the squelch offset in _apply_squelch and the gain the GUI
        draws would both keep the value we last asked for, which the driver
        ignores while its AGC is on.
        """
        actual = self._source.read_gain()
        if actual is None or abs(actual - self._current_gain) < 0.05:
            return
        self._current_gain = actual
        self._apply_squelch()

    def _squelch_in_use(self):
        """The channels' squelch threshold now; None where nothing demodulates (an IQ server)."""
        if getattr(self, "sync_word_corr", None) is None:
            return None
        return float(self.squelch_threshold)

    def run_auto_gain(self):
        from core.pipeline.runtime_status import StatusPublisher
        from ipc.message_schema import STATUS_SOURCE_RF
        from ipc.transport.uds_seqpacket import resolve_status_socket_path
        publisher = (_quiet_publisher() if getattr(self, "quiet", False)
                     else StatusPublisher(resolve_status_socket_path(channel_count=self.num_channels), STATUS_SOURCE_RF))
        sequence = 0
        calls = CallActivity()
        try:
            while not self._gain_stop.wait(1.0):
                measurement = self._level_meter.snapshot()
                counts = getattr(getattr(self, "sync_word_corr", None), "sync_detect_count", None)
                call_active = counts is not None and calls.update(counts, time.monotonic(),
                                                                  self._counted_call_channels())
                with self._gain_lock:
                    decision = None
                    # A fast clip cut since the last window is reported as this window's step.
                    fast_from, self._fast_cut_from = getattr(self, "_fast_cut_from", None), None
                    before = self._gain_total_db() if fast_from is None else fast_from
                    controller = self._gain_controller
                    software = isinstance(controller, AutoGainController)
                    if self._hw_agc:
                        self._follow_hardware_gain()
                    if self._auto_gain and measurement is not None:
                        controller.decision = None
                        gain = (controller.update(*measurement, call_active=call_active) if software
                                else controller.update(*measurement))
                        decision = self._gain_controller.decision
                        if gain is not None:
                            step_from = self._gain_total_db()
                            if self._source.is_hackrf:
                                self._set_hackrf_gains(gain)
                            else:
                                self._set_gain(gain)
                            _log_gain_event(decision, step_from, self._gain_total_db(), measurement[1],
                                            measurement[0], call_active)
                    if fast_from is not None and decision not in ("clip", "hot", "ceiling"):
                        decision = "clip"
                    if measurement is not None:
                        # ゲインの動き (GUI): this window's level, what auto gain made of it, and why.
                        sequence += 1
                        publisher.publish(payload_dict={"gain_state": {
                            "seq": sequence, "rms_dbfs": round(measurement[0], 2), "clip": measurement[1],
                            "gain_db": self._gain_total_db(), "step_db": round(self._gain_total_db() - before, 2),
                            "auto": bool(self._auto_gain), "hw_agc": self._hardware_agc(),
                            "hackrf": bool(self._source.is_hackrf), "decision": decision,
                            "quiet": self._gain_controller.quiet_windows if self._auto_gain else 0,
                            "restore_to": self._gain_controller.restore_target_db if self._auto_gain else None,
                            "squelch_db": self._squelch_in_use(), "call": bool(call_active),
                            "call_hold": bool(software and controller.call_hold),
                            "ceiling_db": controller.ceiling_db if software else None}})
                    if self._source.is_hackrf:
                        state = self._source.hackrf_gains.to_dict()
                        state["auto"] = self._auto_gain
                        publisher.publish(payload_dict={"hackrf_gain": state})
        finally:
            publisher.close()

    def run_fast_clip(self):
        """Cut the gain within ~0.1 s of clipping instead of at the next 1 s window.

        A nearby transmitter at high gain clips the ADC and every frame of its
        call head is lost until the gain comes down. run_auto_gain keeps every
        other decision; this thread only does its clip step sooner.
        """
        settle_until = 0.0
        while not self._gain_stop.wait(FAST_CLIP_TICK_SECONDS):
            clipped = self._level_meter.fast_snapshot()
            now = time.monotonic()
            if clipped is None or clipped < FAST_CLIP_FRACTION or now < settle_until:
                continue
            with self._gain_lock:
                controller = self._gain_controller
                if not (self._auto_gain and isinstance(controller, AutoGainController)
                        and not self._source.is_hackrf and not self._hw_agc):
                    continue
                before = self._gain_total_db()
                gain = controller.fast_clip()
                if gain is None:
                    continue
                self._set_gain(gain)
                if getattr(self, "_fast_cut_from", None) is None:
                    self._fast_cut_from = before
                # The 1 s window restarts at the new gain, so it does not cut again for the same clipping.
                self._level_meter.reset()
                settle_until = time.monotonic() + FAST_CLIP_SETTLE_SECONDS
            _log_gain_event("clip_fast", before, self._gain_total_db(), clipped, None, None)

    def _dqpsk_known_channels(self, recent_seconds=15.0):
        """Channel indexes carrying confirmed DQPSK data now: not "unknown" signals."""
        known = set()
        scanner = self.dqpsk_scanner
        if scanner is not None:
            scheduler = scanner.scheduler
            for channel, state in zip(list(scheduler.branches), list(scheduler._state)):
                if channel is not None and state is not None and state["confirmed_at"] is not None:
                    known.add(channel)
        now = time.monotonic()
        spacing = self.config.channelizer.channel_spacing
        center = self.rf_freq + self.freq_offset
        for _, _, sink in self.dqpsk_branches:
            record = getattr(sink, "record", None)
            if record is None or record.confirmed_at is None or now - record.confirmed_at > recent_seconds:
                continue
            offsets = self._channel_offsets()
            for index, offset in enumerate(offsets):
                if abs(record.frequency_hz - center - offset) < spacing / 2:
                    known.add(index)
        return known

    def set_correct_iq(self, enabled):
        self._correct_iq.set_enabled(enabled)

    def retune_freq_error(self, offset_hz):
        """Apply a new freq_err_offset by retuning the running SDR.

        Called from the frequency-error monitor; interrupts reception briefly.
        """
        with self._gain_lock:
            if self.freq_error_monitor._band_request is not None:
                # Decided on the band being left; switch_band rescales instead.
                raise RuntimeError("band switch in progress")
            self._source.source.set_frequency(0, self.rf_freq + self.freq_offset + float(offset_hz) + self.lo_offset)
            self.freq_err_offset = float(offset_hz)

    def _ghost_plan(self, num_channels):
        """The raster the correlator's 他chへの混入 check needs (spur offsets: RTL-SDR only)."""
        from core.rf.sync_word_correlator import RTL_SPUR_STEP_HZ
        driver = (self.config.sdr.driver or "").lower()
        return {"spacing_hz": float(self.config.channelizer.channel_spacing),
                "center_index": int(num_channels) // 2, "num_channels": int(num_channels),
                "spur_step_hz": RTL_SPUR_STEP_HZ if "rtl" in driver else None,
                # Mirror images fold about the LO, which lo_offset moves off the centre channel.
                "lo_channels": float(getattr(self, "lo_offset", 0.0)) / float(self.config.channelizer.channel_spacing)}

    def switch_band(self, center_hz, num_channels):
        """Move to another raster of this geometry without rebuilding the flowgraph.

        Rebuilding costs 5-8 s (the 128-bin PFB constructor alone 2-3.6 s);
        this retunes, remaps the PFB bins and gates the chains instead. The
        calibration stays in ppm like apply_band, from the value applied now
        (which the automatic correction may have moved).
        """
        if self.replay or self.remote_iq:
            raise ValueError("band switch needs a local SDR")
        num_channels = int(num_channels)
        if not 1 <= num_channels <= self.chain_count:
            raise ValueError(f"band needs {num_channels} channels; {self.chain_count} chains were built")
        for ch in range(num_channels, self.chain_count):
            self._set_chain_enabled(ch, False)
        with self._gain_lock:
            old_tuned = self.rf_freq + self.freq_offset
            new_tuned = float(center_hz) + self.freq_offset
            offset = self.freq_err_offset * new_tuned / old_tuned
            self._source.source.set_frequency(0, new_tuned + offset + self.lo_offset)
            self.rf_freq, self.freq_err_offset, self.num_channels = float(center_hz), offset, num_channels
            if self.freq_error_monitor is not None:
                self.freq_error_monitor.switch_band(num_channels, offset)
        self.channel_map = build_channel_map(self.pfb_num_channels, num_channels)
        if self.c_frontend:
            self._correct_iq.set_channel_map(self.channel_map)
        else:
            self.pfb_channelizer_ccf_0.set_channel_map(self.channel_map)
        if self.spectrum_tap is not None:
            self.spectrum_tap.center_hz = new_tuned
        from core.rf.dqpsk_receiver import retune as retune_dqpsk
        retune_dqpsk(self.dqpsk_branches, new_tuned)
        if self.dqpsk_scanner is not None:
            self.dqpsk_scanner.retune(new_tuned, num_channels)
        self.sync_word_corr.request_reset()
        partner = getattr(self, "diversity_partner", None)
        if partner is not None:      # 2台受信: the second receiver follows to the same band
            self.diversity.reset()
            partner.switch_band(center_hz, num_channels)
        if getattr(self, "weak_demod", False) and getattr(self, "ralcwi_frequencies", ()):
            if self.channel_bank is not None:
                self.channel_bank.dsp.remap(new_tuned, num_channels)
            else:
                selected = set(frequency_indices(self.ralcwi_frequencies, new_tuned, num_channels,
                                                self.config.channelizer.channel_spacing))
                for ch in range(self.chain_count):
                    self.rational_resampler_2[ch].set_taps(self._ralcwi_resampler_taps if ch in selected else self._weak_resampler_taps)
                    self.fft_filter[ch].set_taps(self._ralcwi_rx_taps if ch in selected else self._weak_rx_taps)
        if self.channel_bank is not None:
            self.sync_word_corr.ghost_plan = self._ghost_plan(num_channels)
        for ch in range(num_channels):
            self._set_chain_enabled(ch, not getattr(self, "fsk_off", False))   # 4値FSK off (--no-fsk): stays off
        print(f"Band switched: {center_hz / 1e6:.5f} MHz, {num_channels} ch, "
              f"freq_err_offset {offset:+.0f} Hz", flush=True)

    def set_eye_channels(self, channels, include_idle=False):
        """アイパターン of these channel indices (needs the C channel bank; else ignored)."""
        bank = getattr(self, "channel_bank", None)
        if bank is not None and hasattr(bank, "set_eye_channels"):
            bank.set_eye_channels(channels, include_idle)

    def set_freq_auto(self, enabled):
        if self.freq_error_monitor is not None and not self.replay:
            self.freq_error_monitor.auto = bool(enabled)


def _run_control_loop(tb, socket_path):
    """Background thread: apply live squelch changes from the GUI.

    Connects as a client because the supervisor (server) binds the control
    socket before spawning this process. Exits quietly on disconnect -- the
    supervisor closes the socket right before SIGINT-ing this process anyway.
    """
    from ipc.message_schema import (ControlSquelchPacket, ControlGainPacket, ControlCorrectIQPacket, ControlHackRFGainPacket,
                                    ControlFreqAutoPacket, ControlBandPacket, ControlIqCapturePacket,
                                    ControlAutoGainPacket, MSG_TYPE_CONTROL_AUTO_GAIN,
                                    ControlCallChannelsPacket, MSG_TYPE_CONTROL_CALL_CHANNELS,
                                    ControlEyeChannelsPacket, MSG_TYPE_CONTROL_EYE_CHANNELS,
                                    MSG_TYPE_CONTROL_SQUELCH, MSG_TYPE_CONTROL_GAIN,
                                    MSG_TYPE_CONTROL_CORRECT_IQ, MSG_TYPE_CONTROL_HACKRF_GAIN, MSG_TYPE_CONTROL_FREQ_AUTO,
                                    MSG_TYPE_CONTROL_BAND, MSG_TYPE_CONTROL_IQ_CAPTURE)
    from ipc.transport.uds_seqpacket import UdsSeqpacketClient

    try:
        client = UdsSeqpacketClient(socket_path, connect_timeout=10.0)
    except (OSError, TimeoutError):
        return

    while True:
        try:
            payload = client.recv()
        except OSError:
            return
        if not payload:
            return
        if not tb.flowgraph_started.wait(timeout=30.0):
            return
        if len(payload) < 4:
            continue
        kind = int.from_bytes(payload[2:4], "little")
        try:
            if kind == MSG_TYPE_CONTROL_SQUELCH:
                tb.set_squelch_threshold(ControlSquelchPacket.decode(payload).threshold_db)
            elif kind == MSG_TYPE_CONTROL_GAIN:
                packet = ControlGainPacket.decode(payload)
                tb.set_gain_control(packet.auto, packet.gain_db, packet.hardware_agc)
            elif kind == MSG_TYPE_CONTROL_CALL_CHANNELS:
                packet = ControlCallChannelsPacket.decode(payload)
                tb.set_call_channels(packet.frequencies, packet.only)
            elif kind == MSG_TYPE_CONTROL_EYE_CHANNELS:
                packet = ControlEyeChannelsPacket.decode(payload)
                tb.set_eye_channels(packet.channels, packet.include_idle)
            elif kind == MSG_TYPE_CONTROL_AUTO_GAIN:
                packet = ControlAutoGainPacket.decode(payload)
                tb.set_auto_gain_options(packet.call_hold, packet.max_gain_db)
            elif kind == MSG_TYPE_CONTROL_CORRECT_IQ:
                tb.set_correct_iq(ControlCorrectIQPacket.decode(payload).enabled)
            elif kind == MSG_TYPE_CONTROL_FREQ_AUTO:
                tb.set_freq_auto(ControlFreqAutoPacket.decode(payload).enabled)
            elif kind == MSG_TYPE_CONTROL_BAND:
                packet = ControlBandPacket.decode(payload)
                tb.switch_band(packet.center_hz, packet.num_channels)
            elif kind == MSG_TYPE_CONTROL_HACKRF_GAIN:
                packet = ControlHackRFGainPacket.decode(payload)
                tb.set_hackrf_gain_control(packet.auto, packet.lna_gain, packet.vga_gain, packet.amp)
            elif kind == MSG_TYPE_CONTROL_IQ_CAPTURE:
                packet = ControlIqCapturePacket.decode(payload)
                tb.start_iq_capture(packet.path, packet.seconds, publish=_capture_publisher(tb))
        except (ValueError, OSError, RuntimeError) as exc:
            print(f"Control command failed: {exc}", file=sys.stderr)


def _parse_args(argv=None):
    import argparse

    from core.rf.backend_config import add_config_arguments

    parser = argparse.ArgumentParser(
        description="STD-T98 30ch multi-channel RF backend (RTL-SDR / HackRF)."
    )
    add_config_arguments(parser)
    from core.rf.dqpsk_receiver import add_arguments
    add_arguments(parser)
    parser.add_argument(
        "--write-plan", metavar="PATH",
        help="Build the receiver, write the pipeline plan rf_backend.exe runs from (exit 0), or exit 3 when "
        "the program does not cover this receiver, and stop (used by the supervisor).",
    )
    parser.add_argument(
        "--replay",
        help="Replay a recording from tools/std_t98_record_iq.py instead of "
        "opening the SDR, so the stack can be exercised without hardware.",
    )
    parser.add_argument(
        "--weak-demod", action="store_true",
        help="Weak-station demodulation: a narrower pre-discriminator low-pass (1800 Hz instead of "
        "2200 Hz) and a stricter sync match (more frames from weak stations).",
    )
    parser.add_argument(
        "--dual-demod", action="store_true",
        help="Demodulate every channel both the standard and the weak-station way and keep "
        "each frame's better candidate (needs --c-chanbank; overrides --weak-demod).",
    )
    parser.add_argument(
        "--c-chanbank", action="store_true",
        help="Run every channel's demodulator chain in the compiled channel bank "
        "(core/rf/chanbank) instead of ~7 GNU Radio blocks per channel.",
    )
    parser.add_argument(
        "--c-frontend", action="store_true",
        help="Run the rotator, resampler, DC correction and channelizer in the compiled front end "
        "(core/rf/chanbank/frontend.c) instead of ~10 GNU Radio blocks (needs --c-chanbank; "
        "STD_T98_C_FRONTEND=0 turns it off).",
    )
    parser.add_argument("--no-fsk", action="store_true",
                        help="Do not decode 4値FSK on this band (the band's switch in the profile): the channel chains stay off "
                             "(the DQPSK branches and the IQ capture still run).")
    parser.add_argument("--ralcwi-frequencies", default="",
        help="Comma-separated Hz frequencies that use standard demodulation even with --weak-demod. "
             "Explicit experimental override; it does not enable RALCWI speech decoding.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the resolved config and derived rates, then exit without "
        "opening the SDR or starting the flowgraph.",
    )
    parser.add_argument(
        "--control-socket",
        help="UDS SOCK_SEQPACKET path to receive live control messages on "
        "(currently: squelch threshold changes). Set by the GUI/launcher's "
        "StackSupervisor; not needed when running this script by hand.",
    )
    parser.add_argument(
        "--diversity-config", metavar="PROFILE",
        help="2台受信: open a second SDR with this profile (its own driver/serial, gain and calibration) "
        "on the same band, and keep each frame slot's better reading of the two (needs --c-chanbank). "
        "Put its antenna at least 0.43 m (half a wavelength at 351 MHz) from the first one.",
    )
    parser.add_argument('--no-correct-iq', action='store_true', help='Disable automatic IQ DC offset correction')
    parser.add_argument('--rf-remote', help='IP or hostname of an RF IQ server')
    parser.add_argument('--rf-port', type=int, default=9850)
    return parser.parse_args(argv)


def _print_dry_run(config):
    rates = derive_rates(config.sdr, config.channelizer)
    print("[sdr]")
    for field_name in config.sdr.__dataclass_fields__:
        print(f"  {field_name} = {getattr(config.sdr, field_name)!r}")
    # Resolved view of the two settings that decide whether the device opens
    # at all, so a failing driver can be diagnosed without starting the SDR.
    print("[sdr.resolved]")
    print(f"  device_string = {config.sdr.device_string()!r}")
    print(f"  freq_err_offset = {config.sdr.resolved_freq_err_offset():+.1f} Hz")
    print(f"  tuned_freq = {config.sdr.tuned_freq():.0f} Hz")
    lo = resolve_lo_offset(config.sdr, config.channelizer)
    print(f"  lo_offset  = {lo:+.0f} Hz" + (f" (SDR tuned to {config.sdr.tuned_freq() + lo:.0f} Hz)" if lo else ""))
    print(f"  stream_args = {config.sdr.resolved_stream_args()!r}")
    print(f"  auto_gain = {config.sdr.resolved_auto_gain()!r}")
    print(f"  auto_gain_max = {config.sdr.auto_gain_max!r}, auto_gain_call_hold = {config.sdr.auto_gain_call_hold!r}")
    print(f"  antenna = {config.sdr.antenna or '(driver default)'}")
    bandwidth = config.sdr.resolved_bandwidth()
    print(f"  bandwidth = {bandwidth if bandwidth else '(device default)'}")
    print("[demod]")
    for field_name in config.demod.__dataclass_fields__:
        print(f"  {field_name} = {getattr(config.demod, field_name)!r}")
    print("[channelizer]")
    for field_name in config.channelizer.__dataclass_fields__:
        print(f"  {field_name} = {getattr(config.channelizer, field_name)!r}")
    print("[derived]")
    print(f"  resamp1 = {rates.resamp1_interp}/{rates.resamp1_decim}")
    print(f"  samp_rate_post_resamp1 = {rates.samp_rate_post_resamp1}")
    print(f"  samp_rate_post_pfb (bin width) = {rates.samp_rate_post_pfb}")
    print(f"  demod_samp_rate = {rates.demod_samp_rate}")
    print(f"  bin_width_error = {rates.bin_width_error_hz:+.4f} Hz")
    print(f"  channel_map = {rates.channel_map}")


def _relay_remote_frames(remote_iq):
    """Frame-mode client: the server already demodulated; feed frames to the protocol service."""
    import os
    import time
    from core.pipeline.runtime_status import StatusPublisher
    from ipc.message_schema import STATUS_SOURCE_RF, FramePacket
    from ipc.transport.uds_seqpacket import UdsSeqpacketServer, resolve_frame_socket_path, resolve_status_socket_path

    channel_count = remote_iq.metadata["channelizer"]["num_channels"]
    transport = UdsSeqpacketServer(resolve_frame_socket_path(channel_count=channel_count))
    publisher = StatusPublisher(resolve_status_socket_path(channel_count=channel_count), STATUS_SOURCE_RF)
    print(f"Receiving demodulated frames from {remote_iq.endpoint}", flush=True)

    def stop(sig=None, frame=None):
        remote_iq.close()
        transport.close()
        publisher.close()
        sys.exit(0)

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    report_at = 0
    try:
        while True:
            now = time.monotonic()
            if now >= report_at:
                publisher.publish(payload_dict={"rf_network": {
                    "mode": "client", "endpoint": remote_iq.endpoint, "bytes": remote_iq.bytes_received,
                    "metadata": remote_iq.metadata, "clients": 1}})
                report_at = now + 1
            try:
                payload = remote_iq.receive_frame()
            except (OSError, ValueError, ConnectionError) as exc:
                if remote_iq.closed.is_set():
                    return
                raise RuntimeError(f'Remote frame connection ended: {exc}') from exc
            FramePacket.decode(payload)  # Reject malformed frames before the decoder sees them.
            transport.send(payload)
    finally:
        remote_iq.close()
        transport.close()
        publisher.close()


RF_PROGRAM_ENV = "STD_T98_RF_PROGRAM"
PLAN_NOT_USED = 3     # --write-plan: rf_backend.exe does not cover this receiver


def _program_eligible(tb, args, partner, dqpsk_branches, remote_iq):
    """A receiver rf_backend.exe covers (the default; STD_T98_RF_PROGRAM=0 keeps the Python backend): one local
    RTL-SDR (or the test device), the C front end and channel bank with the C correlator, no 両方式 / 2台受信 /
    DQPSK branches / replay / remote IQ."""
    if os.environ.get(RF_PROGRAM_ENV, "1") == "0" or os.name != "nt":
        return False
    program = Path(__file__).resolve().parent / "core" / "rf" / "chanbank" / "rf_backend.exe"
    reasons = [why for why, bad in (
        ("rf_backend.exe is missing", not program.is_file()),
        ("a replay", bool(args.replay)),
        ("2台受信", partner is not None), ("DQPSK branches", bool(dqpsk_branches)),
        ("両方式", bool(getattr(tb, "dual_demod", False))), ("--weak-demod", bool(args.weak_demod)),
        ("not the C front end and channel bank", getattr(tb, "frontend_block", None) is None),
    ) if bad]
    if reasons:
        print(f"RF program not used ({', '.join(reasons)}): the Python backend runs", flush=True)
        return False
    return True


def _run_program(tb, args):
    """Hand the receiver to rf_backend.exe: write the pipeline plan built here, free the radio and the frame
    port, run the program in this process's kill-on-close job (it ends with this process) and exit with its
    code. The supervisor keeps watching this process; the program publishes the status it watches."""
    import json as json_module
    import subprocess
    from core.pipeline import child_job
    from ipc.transport.uds_seqpacket import resolve_status_socket_path
    plan = tb.pipeline_plan()
    plan_path = Path(tempfile.gettempdir()) / f"std-t98-rf-plan-{os.getpid()}.json"
    plan_path.write_text(json_module.dumps(plan), encoding="utf-8")
    tb.sync_word_corr.transport.close()          # the frame endpoint is the program's now
    if getattr(tb, "_source", None) is not None:
        tb._source.device.close()                # and the radio
    program = Path(__file__).resolve().parent / "core" / "rf" / "chanbank" / "rf_backend.exe"
    command = [str(program), "--plan", str(plan_path), "--radio",
               "--status-socket", resolve_status_socket_path(channel_count=tb.num_channels)]
    if args.control_socket:
        command += ["--control-socket", args.control_socket]
    library = Path(sys.prefix) / "Library" / "bin"   # FFTW, librtlsdr
    environment = dict(os.environ, PATH=f"{library}{os.pathsep}{os.environ.get('PATH', '')}")
    print(f"RF program: {program.name} with {plan_path.name}", flush=True)
    # No console window (the program is a console executable; the supervisor starts its services with
    # CREATE_NO_WINDOW too), its output into this backend's log.
    outputs = {}
    for name, stream in (("stdout", sys.stdout), ("stderr", sys.stderr)):
        try:
            outputs[name] = stream.fileno()
        except (AttributeError, OSError, ValueError):
            outputs[name] = subprocess.DEVNULL
    process = subprocess.Popen(command, env=environment, **outputs,
                               creationflags=getattr(subprocess, "HIGH_PRIORITY_CLASS", 0)
                               | getattr(subprocess, "CREATE_NO_WINDOW", 0))
    child_job.assign(process)
    try:   # the audio health log and the 処理状況 monitor measure the "backend" role by this file's pid
        from core.audio.health_log import PID_FILE
        pids = json_module.loads(PID_FILE.read_text(encoding="utf-8"))
        if isinstance(pids, dict) and pids.get("backend") == os.getpid():
            pids["backend"] = process.pid
            PID_FILE.write_text(json_module.dumps(pids), encoding="utf-8")
    except (OSError, ValueError, ImportError):
        pass

    def stop(sig=None, frame=None):
        process.terminate()
    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    code = process.wait()
    try:
        plan_path.unlink()
    except OSError:
        pass
    if code:
        raise RuntimeError(f"rf_backend.exe exited with {code}")
    return None


def main(top_block_cls=test3, options=None):
    from core.rf.backend_config import load_config
    from json import dumps as json_dumps

    args = _parse_args()
    config = load_config(args)
    if args.dry_run:
        _print_dry_run(config)
        return
    if args.dqpsk_rtcm and (args.dqpsk_frequencies.strip() or not args.dqpsk_scan):
        from core.rf.dqpsk_options import parse_frequencies, validate_bandwidth
        validate_bandwidth(parse_frequencies(args.dqpsk_frequencies),
                           config.sdr.center_freq + config.sdr.freq_offset,
                           derive_rates(config.sdr, config.channelizer).samp_rate_post_resamp1)

    remote_iq = None
    if args.rf_remote:
        if args.replay:
            raise ValueError('--replay and --rf-remote are mutually exclusive')
        from core.rf.remote_iq import IQClient, client_config, stream_metadata, TOKEN_ENV, FRAME_FORMAT
        remote_iq = IQClient(args.rf_remote, args.rf_port, os.environ.get(TOKEN_ENV, ''), defer_stream=True)
        remote_iq.endpoint = f'{args.rf_remote}:{args.rf_port}'
        if remote_iq.metadata['format'] == FRAME_FORMAT:
            if args.dqpsk_rtcm:
                remote_iq.close()
                raise ValueError('DQPSK decoding requires IQ; the remote server supplies demodulated FSK frames')
            _relay_remote_frames(remote_iq)
            return
        expected = stream_metadata(config)
        actual = remote_iq.metadata
        if any(expected[key] != actual[key] for key in ('sample_rate', 'center_freq', 'channelizer')):
            remote_iq.close()
            raise ValueError('Remote RF configuration differs; reconnect to refresh server settings')
        config = client_config(actual, demod=config.demod)
    try:
        options = {'weak_demod': True} if args.weak_demod else {}   # absent for top blocks that predate it
        if args.dual_demod:
            options['dual_demod'] = True
        if args.ralcwi_frequencies:
            options['ralcwi_frequencies'] = tuple(float(value) for value in args.ralcwi_frequencies.split(','))
        if args.c_chanbank:
            from core.rf.channel_bank import available
            if available():
                options['c_chanbank'] = True
                if args.c_frontend and os.environ.get("STD_T98_C_FRONTEND", "1") != "0":
                    options['c_frontend'] = True
            else:
                print("C channel bank unavailable (chanbank.dll missing); using the GNU Radio chains", flush=True)
        tb = top_block_cls(config=config, replay=args.replay, remote_iq=remote_iq, correct_iq=not args.no_correct_iq, **options) if remote_iq else top_block_cls(config=config, replay=args.replay, correct_iq=not args.no_correct_iq, **options)
    except Exception:
        if remote_iq is not None:
            remote_iq.close()
        raise
    partner = None
    if args.diversity_config:
        if args.replay or remote_iq is not None:
            raise ValueError("--diversity-config needs a local SDR (not --replay or --rf-remote)")
        if not options.get('c_chanbank'):
            raise ValueError("--diversity-config needs the C channel bank (--c-chanbank)")
        from core.rf.diversity import secondary_config, start_pair
        try:
            second = secondary_config(args.diversity_config, config, getattr(args, "band", None))
            partner = top_block_cls(config=second, correct_iq=not args.no_correct_iq, quiet=True,
                                    frame_transport=_quiet_publisher(), **options)
            start_pair(tb, partner)
            print(f"2台受信: second SDR {second.sdr.device_string()} ({args.diversity_config})", flush=True)
        except Exception as exc:
            # A second SDR unplugged or in use must not stop reception on the first one.
            print(f"2台受信: second SDR not used, receiving with the first only: {exc}", file=sys.stderr, flush=True)
            partner = None
    if args.no_fsk:
        tb.fsk_off = True
        for ch in range(tb.num_channels):
            tb._set_chain_enabled(ch, False)
    from core.rf.dqpsk_receiver import attach as attach_dqpsk, close as close_dqpsk, plan as plan_dqpsk
    try:
        if args.write_plan and args.dqpsk_rtcm:
            # Only the plan is wanted: rf_backend.exe builds the DQPSK branches itself (rf_dqpsk.c), so nothing is
            # attached here (no session folders, no threads).
            tb.dqpsk_plan = plan_dqpsk(tb, args)
            dqpsk_branches = []
        else:
            dqpsk_branches = attach_dqpsk(tb, args)
        tb.dqpsk_branches = dqpsk_branches
    except Exception:
        if remote_iq is not None:
            remote_iq.close()
        raise

    if args.replay:
        print(f"replaying {args.replay} instead of opening the SDR")

    if args.write_plan:
        # Only the plan: the supervisor starts rf_backend.exe itself (core/pipeline/stack_supervisor.py), so no
        # Python process stays resident while the receiver runs.
        if not _program_eligible(tb, args, partner, dqpsk_branches, remote_iq):
            sys.stdout.flush()
            os._exit(PLAN_NOT_USED)
        Path(args.write_plan).write_text(json_dumps(tb.pipeline_plan()), encoding="utf-8")
        tb.sync_word_corr.transport.close()      # the frame endpoint and the radio are the program's
        if getattr(tb, "_source", None) is not None:
            tb._source.device.close()
        sys.stdout.flush()
        os._exit(0)
    if _program_eligible(tb, args, partner, dqpsk_branches, remote_iq):
        return _run_program(tb, args)

    if args.control_socket:
        control_thread = threading.Thread(
            target=_run_control_loop, args=(tb, args.control_socket), daemon=True
        )
        control_thread.start()

    def sig_handler(sig=None, frame=None):
        tb._gain_stop.set()
        if remote_iq is not None:
            tb._remote_source.close()
        if partner is not None:
            partner._gain_stop.set()
            partner.stop()
            partner.wait()
        tb.stop()
        tb.wait()
        close_dqpsk(dqpsk_branches)
        sys.exit(0)

    signal.signal(signal.SIGINT, sig_handler)
    signal.signal(signal.SIGTERM, sig_handler)

    tb.start()
    tb.flowgraph_started.set()
    if partner is not None:
        partner.start()
        partner.flowgraph_started.set()
        threading.Thread(target=partner.run_auto_gain, name='RF auto gain (2nd SDR)', daemon=True).start()
        threading.Thread(target=partner.run_fast_clip, name='RF fast clip (2nd SDR)', daemon=True).start()
    from core.pipeline import stall_probe
    from ipc.message_schema import STATUS_SOURCE_RF
    from ipc.transport.uds_seqpacket import resolve_status_socket_path
    stall_probe.start_status(STATUS_SOURCE_RF, resolve_status_socket_path(channel_count=config.channelizer.num_channels))
    if args.rf_stop_file:
        def watch_stop_file():
            from pathlib import Path
            while not tb._gain_stop.wait(.1):
                if Path(args.rf_stop_file).exists():
                    tb._gain_stop.set()
                    if remote_iq is not None:
                        tb._remote_source.close()
                    if partner is not None:
                        partner._gain_stop.set()
                        partner.stop()
                    tb.stop()
                    return
        threading.Thread(target=watch_stop_file, name='RF stop watcher', daemon=True).start()
    if not args.replay and remote_iq is None:
        threading.Thread(target=tb.run_auto_gain, daemon=True).start()
        threading.Thread(target=tb.run_fast_clip, name='RF fast clip', daemon=True).start()
    tb.wait()
    if partner is not None:
        partner._gain_stop.set()
        partner.stop()
        partner.wait()
    close_dqpsk(dqpsk_branches)
    tb._gain_stop.set()
    if remote_iq is not None:
        tb._remote_source.close()
        if tb._remote_source.failure:
            raise RuntimeError(f'Remote IQ connection ended: {tb._remote_source.failure}')
    failure = getattr(getattr(getattr(tb, '_source', None), 'source', None), 'failure', None)
    if failure:     # the radio stopped streaming (unplugged, USB error): exit with the reason so it gets restarted
        raise RuntimeError(f'SDR stopped: {failure}')

if __name__ == '__main__':
    main()
