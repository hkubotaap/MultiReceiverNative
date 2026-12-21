# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""受信方式: the modulation and voice codec (ボコーダ) each band is received with, kept in the profile.

A profile's optional ``[reception]`` table sets a default for every band, and a ``[reception.<band
key>]`` table one band (built-in keys such as ``351``, ``t99_142``, ``taxi450``, or a user band
``u1``)::

    [reception]
    codec = "auto"          # auto / ambe2 / ralcwi / tokuder
    modulation = "auto"     # auto / 4fsk / pi4qpsk

    [reception.t99_142]
    codec = "tokuder"

Per band (and as a default) there are also on / off switches (TOML booleans)::

    [reception.t99_142]
    fsk = true          # 4値FSK: the STD-T98 / T99 / T102 channels are decoded (default: on)
    dqpsk = false       # π/4 DQPSK: every channel of the band is watched for data bursts (default: off)
    iq_channel = true   # DQPSK sessions keep their 38.4 kHz channel IQ (default: on)
    iq_manual = true    # 受信信号の記録 (wideband IQ, N seconds) may be started on this band (default: on)
    iq_trigger = true   # the trigger recording runs on this band (default: on)

"auto" defers to the next level: the band's own entry, then the profile default, then the band's
definition (core.rf.channel_plan.Band: STD-T99 bands are TOKUDER), then the channel frequency (an
STD-T99 channel is TOKUDER even on a user band). A resolved codec "auto" is the STD-T98 behaviour:
AMBE+2, with RALCWI told apart by its reversed sync polarity.

The codec applies while receiving (the audio service re-reads it with the channel raster). The
modulation is the definition the RF side is to receive with; this receiver demodulates 4値FSK only,
so π/4シフトQPSK is stored and reported but not yet demodulated.
"""
from dataclasses import dataclass, field
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    tomllib = None

SECTION = "reception"
AUTO = "auto"
CODECS = {
    AUTO: "自動（帯域の既定）",
    "ambe2": "AMBE+2",
    "ralcwi": "RALCWI",
    "tokuder": "TOKUDER（STD-T99）",
}
MODULATIONS = {
    AUTO: "自動（帯域の既定）",
    "4fsk": "4値FSK",
    "pi4qpsk": "π/4シフトQPSK",
}
# A band's own modulation value "auto" (タクシー無線) means both systems share the band.
BAND_MODULATION_LABELS = {"4fsk": "4値FSK", "auto": "4値FSK／π/4シフトQPSK（混在）", "pi4qpsk": "π/4シフトQPSK"}
DEMODULATED = ("4fsk",)
NOT_DEMODULATED_NOTE = "π/4シフトQPSKの音声復調は未実装です（4値FSKとして受信します）。"
FIELDS = {"codec": CODECS, "modulation": MODULATIONS}
# The on / off switches and their defaults (per band, the profile's default, then this).
SWITCHES = {"fsk": True, "dqpsk": False, "iq_channel": True, "iq_manual": True, "iq_trigger": True}
SWITCH_LABELS = {"fsk": "4値FSK", "dqpsk": "π/4 DQPSK（全チャンネル監視）", "iq_channel": "チャネルIQを保存（DQPSK）",
                 "iq_manual": "広帯域IQの手動録音", "iq_trigger": "トリガー録音"}


@dataclass(frozen=True)
class Choice:
    codec: str = AUTO
    modulation: str = AUTO
    fsk: bool | None = None          # None: not set here (the next level decides)
    dqpsk: bool | None = None
    iq_channel: bool | None = None
    iq_manual: bool | None = None
    iq_trigger: bool | None = None

    def to_dict(self):
        return {"codec": self.codec, "modulation": self.modulation, **{name: getattr(self, name) for name in SWITCHES}}


@dataclass(frozen=True)
class ReceptionPlan:
    default: Choice = Choice()
    bands: dict = field(default_factory=dict)   # band key -> Choice

    def band_choice(self, band_key) -> Choice:
        return self.bands.get(band_key or "", Choice())


def _choice(values, where) -> Choice:
    if not isinstance(values, dict):
        raise ValueError(f"[{where}] は表にしてください。")
    result = {}
    for name, value in values.items():
        if isinstance(value, dict):
            continue   # a band table under [reception]
        if name in SWITCHES:
            if not isinstance(value, bool):
                raise ValueError(f"[{where}] {name} は true / false にしてください。")
            result[name] = value
            continue
        if name not in FIELDS:
            raise ValueError(f"[{where}] の {name} は使えません（{' / '.join([*FIELDS, *SWITCHES])}）。")
        if value not in FIELDS[name]:
            raise ValueError(f"[{where}] {name} = {value!r} は使えません（{' / '.join(FIELDS[name])}）。")
        result[name] = value
    return Choice(**result)


def parse(table) -> ReceptionPlan:
    """The ``[reception]`` table of a parsed profile (missing = all automatic)."""
    if table is None:
        return ReceptionPlan()
    default = _choice(table, SECTION)
    bands = {str(key): _choice(value, f"{SECTION}.{key}")
             for key, value in table.items() if isinstance(value, dict)}
    return ReceptionPlan(default, bands)


def load(profile_path) -> ReceptionPlan:
    """The profile's reception plan; a missing path or table is all automatic. ValueError if invalid."""
    if not profile_path:
        return ReceptionPlan()
    with open(profile_path, "rb") as handle:
        raw = tomllib.load(handle)
    return parse(raw.get(SECTION))


def load_or_default(profile_path) -> ReceptionPlan:
    try:
        return load(profile_path)
    except (OSError, ValueError):
        return ReceptionPlan()


@dataclass(frozen=True)
class Resolved:
    codec: str          # CODECS key; "auto" = STD-T98 AMBE+2 / RALCWI by polarity
    modulation: str     # BAND_MODULATION_LABELS key
    codec_source: str   # where the codec came from (shown in the UI)
    modulation_source: str
    fsk: bool = True
    dqpsk: bool = False
    iq_channel: bool = True
    iq_manual: bool = True
    iq_trigger: bool = True


def _pick(levels):
    """The first non-auto (value, source) of ``levels``, else ("auto", last source)."""
    for value, source in levels:
        if value and value != AUTO:
            return value, source
    return AUTO, levels[-1][1] if levels else "既定"


def resolve(plan: ReceptionPlan, band=None, frequency_hz=None) -> Resolved:
    """What one channel of ``band`` (a channel_plan.Band or None) at ``frequency_hz`` is received with."""
    from core.rf.channel_plan import is_t99_frequency
    own = plan.band_choice(band.key if band is not None else None)
    codec, codec_source = _pick([
        (own.codec, "プロファイル（帯域別）"), (plan.default.codec, "プロファイル（既定）"),
        (band.voice_codec if band is not None else AUTO, "帯域の定義"),
        ("tokuder" if frequency_hz is not None and is_t99_frequency(frequency_hz) else AUTO, "周波数（STD-T99）"),
        (AUTO, "既定（STD-T98）")])
    modulation, modulation_source = _pick([
        (own.modulation, "プロファイル（帯域別）"), (plan.default.modulation, "プロファイル（既定）"),
        (band.modulation if band is not None else "4fsk", "帯域の定義")])
    if modulation == AUTO:   # a band whose own definition is "both" (タクシー無線)
        modulation_source = "帯域の定義"
    switches = {}
    for name, default in SWITCHES.items():
        own_value, default_value = getattr(own, name), getattr(plan.default, name)
        switches[name] = own_value if own_value is not None else default_value if default_value is not None else default
    return Resolved(codec, modulation, codec_source, modulation_source, **switches)


def channel_codec(options, channel_id) -> str:
    """The codec the audio service uses for a channel: the profile's resolved ``channel_codecs``
    entry, else (older settings) the STD-T99 channels by frequency, else "auto"."""
    from core.rf.channel_plan import is_t99_frequency
    value = (options.get("channel_codecs") or {}).get(str(channel_id))
    if value in CODECS:
        return value
    return "tokuder" if is_t99_frequency((options.get("frequencies") or {}).get(str(channel_id))) else AUTO


def band_of_config(config, band_key=None):
    from core.rf.channel_plan import BANDS_BY_KEY, band_for_raster
    if band_key and band_key in BANDS_BY_KEY:
        return BANDS_BY_KEY[band_key]
    channelizer = config.channelizer
    return band_for_raster(config.sdr.center_freq, channelizer.channel_spacing, channelizer.num_channels)


def channel_codecs(backend_args=()) -> dict:
    """``{slot: codec}`` for the raster ``backend_args`` start (like recordings.channel_frequencies)."""
    import argparse
    from core.rf.backend_config import add_config_arguments, load_config
    parser = argparse.ArgumentParser(add_help=False)
    add_config_arguments(parser)
    args, _ = parser.parse_known_args(list(backend_args))
    config = load_config(args)
    plan = load_or_default(getattr(args, "config", None))
    band = band_of_config(config, getattr(args, "band", None))
    n = config.channelizer.num_channels
    centre = config.sdr.center_freq + config.sdr.freq_offset
    spacing = config.channelizer.channel_spacing
    from core.rf.channel_plan import channel_frequency_offsets
    offsets = channel_frequency_offsets(config.sdr.center_freq, spacing, n)
    return {str(i + 1): resolve(plan, band, round(centre + offset)).codec for i, offset in enumerate(offsets)}


def overview(profile_path, current_band=None) -> dict:
    """The 受信方式 tab: choices, the profile's entries and what each band resolves to."""
    from core.rf.channel_plan import BANDS
    error = None
    try:
        plan = load(profile_path)
    except (OSError, ValueError) as exc:
        plan, error = ReceptionPlan(), str(exc)
    rows = []
    for band in BANDS:
        resolved = resolve(plan, band, band.channels[0].frequency_hz if band.channels else None)
        rows.append(dict(key=band.key, name=band.name, current=band.key == current_band,
                         own=plan.band_choice(band.key).to_dict(),
                         band_codec=band.voice_codec, band_modulation=band.modulation,
                         codec=resolved.codec, codec_label=CODECS.get(resolved.codec, resolved.codec)
                         if resolved.codec != AUTO else "AMBE+2／RALCWI（極性で判別）",
                         codec_source=resolved.codec_source,
                         modulation=resolved.modulation,
                         modulation_label=BAND_MODULATION_LABELS.get(resolved.modulation, resolved.modulation),
                         modulation_source=resolved.modulation_source,
                         note=NOT_DEMODULATED_NOTE if resolved.modulation == "pi4qpsk" else "",
                         **{name: getattr(resolved, name) for name in SWITCHES},
                         own_switches={name: getattr(plan.band_choice(band.key), name) for name in SWITCHES}))
    return dict(editable=bool(profile_path), error=error, default=plan.default.to_dict(),
                codecs=[[key, label] for key, label in CODECS.items()],
                modulations=[[key, label] for key, label in MODULATIONS.items()], bands=rows)


def write(profile_path, band_key, name, value) -> None:
    """Store one choice: ``band_key`` "" for the profile default; value "auto" removes the entry."""
    from app.profile_store import _edit_profile
    from core.rf.channel_plan import BANDS_BY_KEY
    if name in SWITCHES:
        if value not in ("on", "off", AUTO):
            raise ValueError("受信方式の値が不正です。")
    elif name not in FIELDS or value not in FIELDS[name]:
        raise ValueError("受信方式の値が不正です。")
    if band_key and band_key not in BANDS_BY_KEY:
        raise ValueError(f"帯域 {band_key} はありません。")
    if not profile_path or not Path(profile_path).is_file():
        raise ValueError("プロファイルを選んでください。")
    section = f"{SECTION}.{band_key}" if band_key else SECTION
    stored = None if value == AUTO else (value == "on") if name in SWITCHES else value
    _edit_profile(profile_path, [(section, name, stored)])
    load(profile_path)   # the file must still parse
