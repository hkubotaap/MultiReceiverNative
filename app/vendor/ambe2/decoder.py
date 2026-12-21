# Copyright (C) 2026 AMBE+2 PC reference codec contributors
# SPDX-License-Identifier: GPL-3.0-only
# See LICENSE and NOTICE.md at the project root.

"""AMBE+2 3600x2450 decoder, profile HR-PUBLIC-ALLFRAMES-v1 (spec §12.7/12.8).

PC reference: IEEE754 double for signal values, exact integers for bits/LCG/PN/tau.
Every accepted 20 ms event yields 160 samples and commits the whole work state at
once; INPUT_INVALID / NUMERIC_INVALID raise and leave the caller's state untouched.

Section numbers refer to AMBE2_DECODER_SPEC.md v0.13.
"""
import math
from dataclasses import dataclass, field, fields, replace

import numpy as np

from . import _tables as T
from .bitio import (InputInvalid, code72_to_c, dibit36_to_c, fec_decode, info49_to_u,
                    soft_fec_decode, t49_to_info49, u_to_b)

PROFILE_ID = "HR-PUBLIC-ALLFRAMES-v1"
# Optional enhancement (spec §10): frames given with a soft-decision codeword use
# FEC-SOFT-ML-CODEWORD-v1 instead of FEC-HARD-P23-v1; everything else is unchanged.
SOFT_PROFILE_ID = "HR-PUBLIC-ALLFRAMES-SOFT-v1"
# Optional rendering variant, OFF by default and not part of the spec: a high-band
# shelf on the enhanced amplitudes, measured from mbelib-neo (HIGH_BAND_SHELF.md).
SHELF_PROFILE_ID = "HR-HIGHBAND-SHELF-v1"
HIGH_BAND_GAIN = 1.33352143          # +2.5 dB, mbelib-neo MBE_HIGH_BAND_GAIN_AMBE2450
SHELF_MAX_GAIN = 4.0
RULE_IDS = ("E4ZERO-v1", "M500-CENTER-v1", "REPEAT-CACHED-MODEL-v1", "MUTE-BYPASS-HOLD-v1",
            "MISSING-ERASURE-HOLD-R-v1", "COMFORT-J48-SEED1-v1", "TONE-PROTECTED-ID1-v1",
            "TONE-NOMINAL16-LOG-v1", "TONE-HALF-DUAL-v1", "TONE-PHASE32000-HOLD-v1",
            "FEC-HARD-P23-v1", "PCM16-TIES-AWAY-SAT-v1")

N = 160
MAXL = 56
FORMATS = ("DIBIT36", "CODE72", "INFO49", "T49")


class NumericInvalid(ArithmeticError):
    """NUMERIC_INVALID (spec §12.7.2): non-finite value or integer overflow."""


# ---------------------------------------------------------------- constants
def _ws(n):
    """Synthesis window wS (spec §9.1, Annex I as a piecewise formula)."""
    a = np.abs(np.asarray(n, dtype=float))
    return np.where(a <= 55, 1.0, np.where(a <= 105, (105 - a) / 50, 0.0))


_PITCH_FMICRO = []
for _s in T.PITCH_F_STR:
    _whole, _frac = _s.split(".")
    if _whole != "0" or len(_frac) != 6:
        raise AssertionError(f"pitch table entry {_s!r} is not 0.dddddd")
    _PITCH_FMICRO.append(int(_frac))
PITCH_F = [float(s) for s in T.PITCH_F_STR]          # cycles/sample (spec §6.1, U-003)
PITCH_L = list(T.PITCH_L)
_WR = np.array(T.WR)
_WS_SUPPORT = _ws(np.arange(-104, 105))               # n = -104..104
GAMMA_W = float(_WR.sum() * math.sqrt((_WS_SUPPORT ** 2).sum() / (_WR ** 2).sum()))
_ALPHA8 = np.array([1.0] + [2.0] * 7)
_PRBA_BASIS = np.cos(np.pi * np.outer(np.arange(8), np.arange(1, 9) - 0.5) / 8)
_N = np.arange(N)
_WS_N = _ws(_N)
_WS_NMN = _ws(_N - N)
_OLA_DEN = _WS_N ** 2 + _WS_NMN ** 2
_UV_LCG = (171, 11213, 53125)
COMFORT_MULT, COMFORT_ADD, MASK48 = 0x5DEECE66D, 0xB, (1 << 48) - 1
TAU_MAX = (1 << 64) - 1

ACCEPTED_ACTIONS = ("VOICE", "SILENCE", "REPEAT", "MUTED", "TONE", "ZERO_TONE")


_IDCT_CACHE = {}


def _idct(coefs, length):
    """c[j] = sum_k alpha(k) C[k] cos(pi (k-1)(j-1/2)/length), j=1..length (spec §7.2/7.3)."""
    key = (len(coefs), length)
    cached = _IDCT_CACHE.get(key)
    if cached is None:
        k = np.arange(len(coefs))
        j = np.arange(1, length + 1)
        cached = _IDCT_CACHE[key] = (np.where(k == 0, 1.0, 2.0), np.cos(np.pi * np.outer(k, j - 0.5) / length))
    alpha, basis = cached
    return (alpha * coefs) @ basis


def _harm(values, L):
    """Harmonic array index 0..56 (index 0 unused), zero beyond L."""
    out = np.zeros(MAXL + 1)
    out[1:L + 1] = values
    return out


# ---------------------------------------------------------------- state
@dataclass
class DecoderState:
    """Spec §10.1 + §12.7.2. lastVoice (prediction) and prevSynth (synthesis) are separate."""
    # lastVoice: valid VOICE only
    last_gamma: float = 0.0
    last_L: int = 15
    last_lambda: np.ndarray = field(default_factory=lambda: _harm(np.ones(15), 15))
    # prevSynth model
    prev_f: float = 0.02985 / 2      # omega = 0.02985*pi rad/sample
    prev_L: int = 30
    prev_K: int = 10                 # legacy, held unchanged (spec §12.7.2)
    prev_v: np.ndarray = field(default_factory=lambda: np.zeros(MAXL + 1))
    prev_vbar: np.ndarray = field(default_factory=lambda: np.zeros(MAXL + 1))
    prev_M: np.ndarray = field(default_factory=lambda: _harm(np.ones(30), 30))
    prev_E: np.ndarray = field(default_factory=lambda: np.zeros(MAXL + 1))
    # speech synthesis memory
    phi: np.ndarray = field(default_factory=lambda: np.zeros(MAXL + 1))
    psi: np.ndarray = field(default_factory=lambda: np.zeros(MAXL + 1))
    uw_prev: np.ndarray = field(default_factory=lambda: np.zeros(256))   # index n mod 256
    noise_seed: int = 3147           # u(160k - 105): value just before this frame's window
    # smoothing / quality
    SE: float = 75000.0
    tau: int = 20480
    R: float = 0.0
    invalid_run: int = 0
    # special paths
    comfort_q: int = 1 ^ 0x5DEECE66D
    tone_p1: int = 0
    tone_p2: int = 0
    frame_index: int = 0
    sample_position: int = 0
    profile: str = PROFILE_ID

    @property
    def prev_omega(self):
        return 2 * math.pi * self.prev_f

    def clone(self):
        """Independent work copy (all arrays copied) for atomic commit."""
        return replace(self, **{f.name: getattr(self, f.name).copy() for f in fields(self)
                                if isinstance(getattr(self, f.name), np.ndarray)})


@dataclass
class Model:
    """MBE model of one frame (spec §5)."""
    f: float
    L: int
    v: np.ndarray        # raw decoded V/UV, harmonic-indexed
    vbar: np.ndarray     # after voicing smoothing
    M: np.ndarray        # unenhanced magnitudes
    E: np.ndarray        # final synthesis magnitudes

    @property
    def omega(self):
        return 2 * math.pi * self.f


@dataclass
class FrameResult:
    pcm: np.ndarray          # int16[160]
    pcm_float: np.ndarray    # float64[160] before rounding
    meta: dict


# ---------------------------------------------------------------- parameters
def classify(u):
    """Marker-first stateless classification (spec §3.1) of trusted u words."""
    if (u[0] >> 6) == 63:
        return "TONE_MARKER"
    b0 = u_to_b(u)[0]
    if b0 <= 119:
        return "VOICE"
    if b0 <= 123:
        return "ERASURE"
    if b0 <= 125:
        return "SILENCE"
    return "INVALID_TONE_MARKER"


def unpack_tone(u):
    """Spec §11.2 tone syntax."""
    u0, u1, u2, u3 = u
    ids = ((u1 >> 4) & 255, ((u1 & 15) << 4) | ((u2 >> 7) & 15),
           ((u2 & 127) << 1) | ((u3 >> 13) & 1), (u3 >> 5) & 255)
    return {"AD": ((u0 & 63) << 1) | ((u3 >> 4) & 1), "ids": ids, "padding": u3 & 15}


def tone_kind(tone_id):
    if 5 <= tone_id <= 122 or 128 <= tone_id <= 163:
        return "TONE"
    if tone_id == 255:
        return "ZERO_TONE"
    return "INVALID_TONE_ID"


def voicing_m500(b0, b1, L):
    """M500-CENTER-v1 (spec §6.4): j_l = (16 l Fmicro) div 1e6, v_l = VUV[b1][j_l]."""
    fm = _PITCH_FMICRO[b0]
    row = T.VUV[b1]
    return np.array([row[(16 * l * fm) // 1000000] for l in range(1, L + 1)], dtype=float)


def spectral_T(b, L):
    """PRBA + HOC -> residual T[1..L] (spec §7.2/7.3, PRBA S28 Eq27, HOC C3..6)."""
    G = np.zeros(8)
    G[1:4] = T.PRBA24[b[3]]
    G[4:8] = T.PRBA58[b[4]]
    R = (_ALPHA8 * G) @ _PRBA_BASIS
    J = T.BLOCKS[L - 9]
    out = []
    for blk in range(4):
        Ji = J[blk]
        C = np.zeros(Ji)
        C[0] = (R[2 * blk] + R[2 * blk + 1]) / 2
        C[1] = (R[2 * blk] - R[2 * blk + 1]) / (2 * math.sqrt(2))
        H = T.HOC[blk][b[5 + blk]]
        for k in range(3, min(Ji, 6) + 1):
            C[k - 1] = H[k - 3]
        out.append(_idct(C, Ji))
    return np.concatenate(out), R


def reconstruct(b, wire_type, state):
    """VOICE/SILENCE b -> (f, L, raw v, gamma, Lambda, M) (spec §6, §7)."""
    if wire_type == "VOICE":
        f, L = PITCH_F[b[0]], PITCH_L[b[0]]
        v = voicing_m500(b[0], b[1], L)
    else:
        f, L = 1 / 32, 14
        v = np.zeros(L)
    omega = 2 * math.pi * f
    gamma = T.GAIN[b[2]] + 0.5 * state.last_gamma
    Tres, _ = spectral_T(b, L)
    # prediction from lastVoice (spec §7.3)
    lastL = state.last_L
    lam = state.last_lambda.copy()
    lam[0] = lam[1]
    ext = np.concatenate([lam[:lastL + 1], np.full(MAXL + 2, lam[lastL])])
    x = (lastL / L) * np.arange(1, L + 1)
    q = np.floor(x).astype(int)
    d = x - q
    P = (1 - d) * ext[q] + d * ext[q + 1]
    Gamma = gamma - 0.5 * math.log2(L) - Tres.sum() / L
    Lam = Tres + 0.65 * P - 0.65 * P.sum() / L + Gamma
    M = np.exp(0.693 * Lam)
    M = np.where(v == 1, M, (0.2046 / math.sqrt(omega)) * M)
    return f, L, v, gamma, Lam, M


def high_band_shelf(omega, L, gain):
    """HR-HIGHBAND-SHELF-v1 factor per harmonic (HIGH_BAND_SHELF.md, not in the spec).

    1 up to 2500 Hz, ramped to `gain` at 3000 Hz, flat to 3600 Hz, back to 1 at
    3800 Hz. gain=1 leaves every harmonic unchanged.
    """
    hz = (omega / (2 * math.pi)) * 8000 * np.arange(1, L + 1)
    t = np.clip(np.minimum((hz - 2500.0) / 500.0, (3800.0 - hz) / 200.0), 0.0, 1.0)
    return 1.0 + (gain - 1.0) * t


def enhance(M, omega, L, SEprev, shelf=1.0):
    """Spectral enhancement (spec §8): -> (E, SE, RM0).

    `shelf` > 1 applies the optional high-band shelf after the §8 energy
    renormalisation; RM0 stays the pre-enhancement value either way.
    """
    l = np.arange(1, L + 1)
    M2 = M * M
    RM0 = M2.sum()
    RM1 = (M2 * np.cos(omega * l)).sum()
    W = np.sqrt(M) * (0.96 * (RM0 ** 2 + RM1 ** 2 - 2 * RM0 * RM1 * np.cos(omega * l))
                      / (omega * RM0 * (RM0 ** 2 - RM1 ** 2))) ** 0.25
    Ep = np.where(8 * l <= L, M, M * np.minimum(1.2, np.maximum(0.5, W)))
    E = math.sqrt(RM0 / (Ep * Ep).sum()) * Ep
    if shelf != 1.0:
        E = E * high_band_shelf(omega, L, shelf)
    SE = max(10000.0, 0.95 * SEprev + 0.05 * RM0)
    return E, SE, RM0


def smooth_e4zero(E, v, R, Tq, SE, tau_prev):
    """E4ZERO-v1 voicing + magnitude smoothing (spec §12.6 steps 6/7)."""
    if R <= 0.005 and Tq <= 4:
        VM = math.inf
    elif R <= 0.0125:
        VM = 45.255 * SE ** 0.375 / math.exp(277.26 * R)
    else:
        VM = 1.414 * SE ** 0.375
    vbar = np.where((v == 1) | (E > VM), 1.0, 0.0)
    tau = 20480 if R <= 0.005 else tau_prev + 6000 - 300 * Tq
    if tau > TAU_MAX or tau < 0:
        raise NumericInvalid("tau out of uint64 range")
    AM = E.sum()
    scale = tau / AM if AM > tau else 1.0
    return vbar, E * scale, tau, VM, AM, scale


# ---------------------------------------------------------------- synthesis
def _lcg_cycle():
    """The whole period of the noise LCG (Eq117) as a table: CYCLE[k+1] follows
    CYCLE[k], extended by 209 entries so a frame window is one slice."""
    mult, add, mod = _UV_LCG
    seq = np.empty(mod + 210, dtype=np.int64)
    u = 3147
    for k in range(len(seq)):
        seq[k] = u
        u = (mult * u + add) % mod
    if len(set(seq[:mod].tolist())) != mod or seq[mod] != 3147:
        raise AssertionError("noise LCG is not a full-period generator")
    where = np.empty(mod, dtype=np.int64)
    where[seq[:mod]] = np.arange(mod)
    return seq.astype(float), where


_LCG_SEQ, _LCG_POS = _lcg_cycle()


def _noise_window(seed):
    """u(n), n = -104..104, of the frame whose preceding LCG value is `seed`."""
    k = _LCG_POS[seed]
    return _LCG_SEQ[k + 1:k + 210].copy()


def synthesize(st, model):
    """Shared MBE synthesis (spec §9) from prevSynth in `st` to `model`; advances the
    speech memory in `st` (phase, noise, uW) but not the stored model."""
    f, L, omega = model.f, model.L, model.omega
    fprev, Lprev, wprev = st.prev_f, st.prev_L, st.prev_omega
    vbar, E = _harm(model.vbar[1:L + 1], L), _harm(model.E[1:L + 1], L)

    noise = _noise_window(st.noise_seed)
    next_seed = int(noise[159])
    # unvoiced: U(m) of the windowed noise, band-limited per UV harmonic (S29 Eq119/120/125)
    x = np.zeros(256)
    n = np.arange(-104, 105)
    x[n % 256] = noise * _WS_SUPPORT
    U = np.fft.fft(x)
    P = np.abs(U) ** 2
    Up = np.zeros(256, dtype=complex)
    for l in range(1, L + 1):
        if vbar[l]:
            continue
        ca = math.ceil(256 * (l - 0.5) * f)      # >= 1, so -m never wraps onto m
        cb = math.ceil(256 * (l + 0.5) * f)
        norm = math.sqrt(P[ca:cb].sum() / (cb - ca))
        g = GAMMA_W * E[l] / norm
        Up[ca:cb] = g * U[ca:cb]
        Up[256 - cb + 1:256 - ca + 1] = g * U[256 - cb + 1:256 - ca + 1]   # m -> -m
    uw = np.fft.ifft(Up)
    uw_imag = float(np.abs(uw.imag).max())
    uw = uw.real
    uw_prev_n = np.where(_N <= 127, st.uw_prev[_N % 256], 0.0)
    nm = _N - N
    uw_cur_n = np.where(nm >= -128, uw[nm % 256], 0.0)
    s_uv = (_WS_N * uw_prev_n + _WS_NMN * uw_cur_n) / _OLA_DEN

    # phase (spec §9.2)
    lall = np.arange(MAXL + 1)
    psi = st.psi + (wprev + omega) * lall * N / 2
    psi[0] = 0.0
    luv = int(L - vbar[1:L + 1].sum())
    rho = 2 * math.pi * noise[lall + 104] / 53125 - math.pi
    lmax = max(Lprev, L)
    phi = psi.copy()
    sel = (lall > L // 4) & (lall <= lmax)
    phi[sel] = psi[sel] + (luv / L) * rho[sel]
    phi[0] = 0.0

    # voiced (spec §9.3)
    # Each branch is evaluated for all its harmonics at once (same per-element
    # arithmetic as the per-harmonic formulas), then summed in harmonic order.
    s_v = np.zeros(N)
    pvbar, Eprev, phiprev = st.prev_vbar, st.prev_E, st.phi
    small_dw = abs(omega - wprev) < 0.1 * omega
    ls = np.arange(1, lmax + 1)
    pv = (pvbar[1:lmax + 1] != 0) & (ls <= Lprev)
    cv = vbar[1:lmax + 1] != 0
    interp = pv & cv & (ls < 8) & small_dw
    rows = {}
    k = np.flatnonzero(interp)
    if len(k):
        li = ls[k]
        l = li.astype(float)
        A = Eprev[li][:, None] + (_N / N)[None, :] * (E[li] - Eprev[li])[:, None]
        dphi = phi[li] - phiprev[li] - (wprev + omega) * l * N / 2
        dw = (dphi - 2 * math.pi * np.floor((dphi + math.pi) / (2 * math.pi))) / N
        theta = (phiprev[li][:, None] + (wprev * l + dw)[:, None] * _N[None, :]
                 + (l * (omega - wprev))[:, None] * (_N ** 2)[None, :] / (2 * N))
        for row, idx in zip(A * np.cos(theta), k):
            rows[(idx, 0)] = row
    k = np.flatnonzero(pv & ~interp)
    if len(k):
        l = ls[k]
        old = (_WS_N[None, :] * Eprev[l][:, None]) * np.cos((wprev * _N)[None, :] * l[:, None].astype(float)
                                                             + phiprev[l][:, None])
        for row, idx in zip(old, k):
            rows[(idx, 1)] = row
    k = np.flatnonzero(cv & ~interp)
    if len(k):
        l = ls[k]
        new = (_WS_NMN[None, :] * E[l][:, None]) * np.cos((omega * nm)[None, :] * l[:, None].astype(float)
                                                          + phi[l][:, None])
        for row, idx in zip(new, k):
            rows[(idx, 2)] = row
    for key in sorted(rows):
        s_v += rows[key]
    s = 2 * s_v + s_uv

    st.phi, st.psi, st.uw_prev, st.noise_seed = phi, psi, uw, next_seed
    return s, {"Luv": luv, "uw_imag_max": uw_imag}


def store_model(st, model):
    st.prev_f, st.prev_L = model.f, model.L
    st.prev_v = _harm(model.v[1:model.L + 1], model.L)
    st.prev_vbar = _harm(model.vbar[1:model.L + 1], model.L)
    st.prev_M = _harm(model.M[1:model.L + 1], model.L)
    st.prev_E = _harm(model.E[1:model.L + 1], model.L)


def cached_model(st):
    return Model(st.prev_f, st.prev_L, st.prev_v.copy(), st.prev_vbar.copy(),
                 st.prev_M.copy(), st.prev_E.copy())


def comfort_noise(st):
    """COMFORT-J48-SEED1-v1 (spec §12.7.5): 160 samples in [-5, 5)."""
    q = st.comfort_q
    out = np.empty(N)
    for i in range(N):
        q = (q * COMFORT_MULT + COMFORT_ADD) & MASK48
        out[i] = 10 * (q >> 24) / (1 << 24) - 5
    st.comfort_q = q
    return out


def tone_amplitude(ad):
    """TONE-NOMINAL16-LOG-v1: A(AD) = 32768 * 10^(.03555 (AD - 127))."""
    return 32768 * 10 ** (0.03555 * (ad - 127))


def render_tone(st, tone_id, ad):
    """TONE-HALF-DUAL-v1 / TONE-PHASE32000-HOLD-v1 (spec §12.7.6)."""
    A = tone_amplitude(ad)
    out = np.empty(N)
    if tone_id in T.DUAL_TONES:
        f1, f2 = T.DUAL_TONES[tone_id]
        s1, s2 = 4 * f1, 4 * f2
        p1, p2 = st.tone_p1, st.tone_p2
        for i in range(N):
            out[i] = (A / 2) * (math.sin(2 * math.pi * p1 / 32000) + math.sin(2 * math.pi * p2 / 32000))
            p1, p2 = (p1 + s1) % 32000, (p2 + s2) % 32000
        st.tone_p1, st.tone_p2 = p1, p2
    else:
        step, p1 = 125 * tone_id, st.tone_p1
        for i in range(N):
            out[i] = A * math.sin(2 * math.pi * p1 / 32000)
            p1 = (p1 + step) % 32000
        st.tone_p1 = p1
    return out


def to_pcm16(x):
    """PCM16-TIES-AWAY-SAT-v1 (spec §9.4): nearest, .5 away from zero, saturate."""
    r = np.sign(x) * np.floor(np.abs(x) + 0.5)
    return np.clip(r, -32768, 32767).astype("<i2")


def shelf_gain(value):
    """Normalise a `shelf` argument: False/None -> 1.0 (spec path), True -> the
    measured default, or an explicit linear gain in 1.0..SHELF_MAX_GAIN."""
    if value is None or value is False:
        return 1.0
    if value is True:
        return HIGH_BAND_GAIN
    if isinstance(value, (int, float)) and not isinstance(value, bool) \
            and 1.0 <= value <= SHELF_MAX_GAIN and math.isfinite(value):
        return float(value)
    raise InputInvalid(f"shelf must be True/False or a gain in 1.0..{SHELF_MAX_GAIN}")


# ---------------------------------------------------------------- decoder
class Decoder:
    """One stream. Calls must be chronological; instances share no mutable state.

    `shelf` selects the optional HR-HIGHBAND-SHELF-v1 rendering variant; the
    default False is the spec profile and reproduces the previous output bit for
    bit. See HIGH_BAND_SHELF.md for the measurement it comes from.
    """

    def __init__(self, shelf=False):
        self._shelf = shelf_gain(shelf)
        self.state = DecoderState()

    @property
    def shelf(self):
        """Fixed rendering gain; construct a new stream to select another gain."""
        return self._shelf

    def reset(self):
        self.state = DecoderState()

    # -- input normalisation ------------------------------------------------
    @staticmethod
    def _import(data, fmt, quality, declared_clean, soft_codeword=None):
        if fmt not in FORMATS:
            raise InputInvalid(f"unknown format {fmt!r}")
        if fmt in ("DIBIT36", "CODE72"):
            if quality is not None or declared_clean:
                raise InputInvalid("72-bit input carries its own FEC quality")
            to_c = dibit36_to_c if fmt == "DIBIT36" else code72_to_c
            c = to_c(data)
            if soft_codeword is not None:
                fec = soft_fec_decode(c, to_c(soft_codeword))
                return list(fec.u), fec.e0, fec.e1, fec.failure, "SOFT_REPORT", fec
            fec = fec_decode(c)
            return list(fec.u), fec.e0, fec.e1, fec.failure, "HARD_REPORT", fec
        if soft_codeword is not None:
            raise InputInvalid("a soft codeword needs 72-bit input")
        info = t49_to_info49(data) if fmt == "T49" else data
        u = info49_to_u(info)
        if declared_clean and quality is not None:
            raise InputInvalid("quality and declared_clean are exclusive")
        if declared_clean:
            return u, 0, 0, False, "DECLARED_CLEAN", None
        if quality is None:
            raise InputInvalid("49-bit input needs upstream quality or declared_clean")
        e0, e1 = quality[0], quality[1]
        failure = quality[2] if len(quality) > 2 else (e0 == 4)
        if not (isinstance(e0, int) and isinstance(e1, int) and 0 <= e0 <= 4 and 0 <= e1 <= 3):
            raise InputInvalid("quality must be e0 0..4, e1 0..3")
        if bool(failure) != (e0 == 4):
            raise InputInvalid("failure flag must equal (e0 == 4)")
        return u, e0, e1, bool(failure), "HARD_REPORT", None

    # -- main entry ------------------------------------------------------------
    def decode(self, data=None, fmt="DIBIT36", quality=None, declared_clean=False, missing=False,
               soft_codeword=None):
        """Decode one 20 ms event. `missing=True` is MISSING_20MS (no data).
        `soft_codeword`: optional 9-byte soft-decision codeword of the 72-bit `data`
        (same format); quality is then its distance to the hard bits (§10 optional)."""
        if missing and (data is not None or soft_codeword is not None):
            raise InputInvalid("MISSING_20MS carries no bits")
        work = self.state.clone()
        meta = {"profile": PROFILE_ID, "frame_index": work.frame_index}
        if self.shelf != 1.0:
            meta.update(render_profile=SHELF_PROFILE_ID, shelf=self.shelf)
        fields = None
        if missing:
            wire, invalid, Tq, Rnew = "MISSING", True, None, work.R
            meta.update(quality="NOT_OBSERVED", e0=None, e1=None, T=None)
        else:
            u, e0, e1, failure, origin, fec = self._import(data, fmt, quality, declared_clean, soft_codeword)
            Tq = e0 + e1
            Rnew = 0.95 * work.R + 0.001064 * Tq
            meta.update(quality=origin, e0=e0, e1=e1, T=Tq, u=tuple(u))
            if soft_codeword is not None:
                meta.update(profile=SOFT_PROFILE_ID, soft_d0=fec.d0, soft_d1=fec.d1)
            if failure or e0 >= 4 or (e0 >= 2 and Tq >= 6):
                wire, invalid = "UNTRUSTED_FEC", True
            else:
                wire = classify(u)
                if wire == "TONE_MARKER":
                    tone = unpack_tone(u)
                    tone_id = tone["ids"][0]                  # TONE-PROTECTED-ID1-v1
                    meta.update(tone_AD=tone["AD"], tone_ids=tone["ids"],
                                tone_copy_mismatch=len(set(tone["ids"])) > 1)
                    if tone["padding"]:
                        wire = "INVALID_TONE_SYNTAX"
                    else:
                        wire = tone_kind(tone_id)
                    fields = (tone_id, tone["AD"])
                elif wire in ("VOICE", "SILENCE"):
                    fields = u_to_b(u)
                    meta["b"] = tuple(fields)
                invalid = wire not in ("VOICE", "SILENCE", "TONE", "ZERO_TONE")
        run = min(work.invalid_run + 1, 4) if invalid else 0

        if Rnew > 0.096 or run == 4:
            action = "MUTED"
            meta["mute_reason"] = "R" if Rnew > 0.096 else "INVALID_RUN"
            pcm = comfort_noise(work)
        elif invalid:
            action = "REPEAT"
            pcm, info = synthesize(work, cached_model(work))
            meta.update(info)
        elif wire in ("VOICE", "SILENCE"):
            action = wire
            pcm = self._normal(work, fields, wire, Rnew, Tq, meta, self.shelf)
        else:
            action = wire
            pcm = render_tone(work, *fields) if wire == "TONE" else np.zeros(N)

        if not np.all(np.isfinite(pcm)):
            raise NumericInvalid("non-finite PCM")
        pcm16 = to_pcm16(pcm)
        work.R = Rnew
        work.invalid_run = run
        work.frame_index += 1
        work.sample_position += N
        self.state = work                                   # atomic commit
        meta.update(wire_type=wire, action=action, R=Rnew, invalid_run=run)
        return FrameResult(pcm16, pcm, meta)

    @staticmethod
    def _normal(work, b, wire, R, Tq, meta, shelf=1.0):
        f, L, v, gamma, lam, M = reconstruct(b, wire, work)
        omega = 2 * math.pi * f
        E, SE, RM0 = enhance(M, omega, L, work.SE, shelf)
        vbar, E, tau, VM, AM, scale = smooth_e4zero(E, v, R, Tq, SE, work.tau)
        for name, arr in (("Lambda", lam), ("M", M), ("E", E)):
            if not np.all(np.isfinite(arr)):
                raise NumericInvalid(f"non-finite {name}")
        if not all(math.isfinite(x) for x in (gamma, SE, RM0, AM)):
            raise NumericInvalid("non-finite scalar")
        model = Model(f, L, _harm(v, L), _harm(vbar, L), _harm(M, L), _harm(E, L))
        pcm, info = synthesize(work, model)
        store_model(work, model)
        work.SE, work.tau = SE, tau
        if wire == "VOICE":
            work.last_gamma, work.last_L = gamma, L
            work.last_lambda = _harm(lam, L)
        meta.update(info, f=f, L=L, gamma=gamma, SE=SE, tau=tau,
                    VM=("inf" if VM == math.inf else VM), AM=AM, aM=scale,
                    v=tuple(int(x) for x in v), vbar=tuple(int(x) for x in vbar))
        return pcm
