# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Live adapters for the same vocoder catalog used by auxiliary analysis.

Catalog entries and factories belong to codec_comparison / ralcwi_comparison;
the UI never keeps a second list. Each live AMBE stream owns its decoder state.
"""
import importlib
import threading

import numpy as np

DEFAULT_ENGINE = "auto"
_catalog_lock = threading.Lock()
_catalog_cache = None
_catalog_loading = False
_catalog_error = None


def engine_ids(kind="ambe"):
    module = importlib.import_module("core.analysis." + (
        "ralcwi_comparison" if kind == "ralcwi" else "codec_comparison"))
    return {DEFAULT_ENGINE, *module.BY_ID}


def catalog():
    from core.analysis import codec_comparison as ambe, ralcwi_comparison as ralcwi
    ambe_rows = ambe.codec_status()
    for row in ambe_rows:
        entry = ambe.BY_ID[row['id']]
        row['live_supported'] = entry.live_supported
        if not entry.live_supported:
            row.update(available=False, error=entry.live_reason)
    # Provenance hashes are useful in analysis exports, but serializing them in
    # every live UI status packet adds work without helping engine selection.
    ambe_rows = [{key: row[key] for key in ('id', 'label', 'note', 'available', 'error') if key in row}
                 for row in ambe_rows]
    states = {name: (available, error) for name, available, error in ralcwi.decoder_status()}
    ralcwi_rows = [dict(id=entry.id, label=entry.label, note=entry.note,
                        available=states.get(entry.id, (False, "利用不可"))[0],
                        error=states.get(entry.id, (False, "利用不可"))[1])
                   for entry in ralcwi.DECODERS]
    default = dict(id=DEFAULT_ENGINE, label="既定（従来の再生エンジン）", note="", available=True, error=None)
    return dict(ambe=[default, *ambe_rows], ralcwi=[dict(default), *ralcwi_rows])


def _pending_catalog():
    from core.analysis import codec_comparison as ambe, ralcwi_comparison as ralcwi
    default = dict(id=DEFAULT_ENGINE, label="既定（従来の再生エンジン）", available=True, note="", error=None)
    result = {}
    for kind, entries in (("ambe", ambe.CODECS), ("ralcwi", ralcwi.DECODERS)):
        result[kind] = [dict(default), *[dict(id=entry.id, label=entry.label, note=entry.note,
                         available=False, error=getattr(entry, 'live_reason', '') or '利用可否を確認中です')
                         for entry in entries]]
    return result


def catalog_snapshot(*, refresh=False):
    """One background probe per process; model hashing never stalls the UI."""
    global _catalog_cache, _catalog_loading, _catalog_error

    def load():
        global _catalog_cache, _catalog_loading, _catalog_error
        try:
            result, error = catalog(), None
        except Exception as exc:
            result, error = _pending_catalog(), str(exc)
        with _catalog_lock:
            _catalog_cache, _catalog_error, _catalog_loading = result, error, False

    with _catalog_lock:
        if refresh and not _catalog_loading:
            _catalog_cache = None
        if _catalog_cache is None and not _catalog_loading:
            _catalog_loading = True
            threading.Thread(target=load, name='vocoder-catalog', daemon=True).start()
        return _catalog_cache or _pending_catalog(), _catalog_loading, _catalog_error


class LiveVocoder:
    """IndependentAmbe's streaming interface, with common FEC and INFO49 input.

    Unlike offline comparisons, missing frames keep their 20 ms duration. Neural
    backends that have no erasure API produce explicit silence for missing frames.
    """
    def __init__(self, name):
        from core.analysis.codec_comparison import create_decoder
        from vendor.ambe2 import bitio
        self.name = name
        self.bitio = bitio
        self.decoder = create_decoder(name, isolated=True)
        self.error = None
        self.last_meta = None

    def _frame(self, info, quality=(0, 0, False)):
        from core.analysis.codec_comparison import InputFrame
        e0, e1, failure = quality
        return InputFrame(0, 0, info, bytes(self.bitio.bytes_to_bits(info, 49)),
                          e0, e1, bool(failure), False)

    def _decode(self, info, quality=(0, 0, False)):
        try:
            frame = self._frame(info, quality)
            # Workers synthesize clean INFO49 only; never feed corrupted bits
            # as healthy speech merely because their interface omits FEC.
            if hasattr(self.decoder, "worker") and (frame.failure or frame.e0 >= 4
                    or (frame.e0 >= 2 and frame.e0 + frame.e1 >= 6)):
                self.last_meta = dict(action="MUTED", engine=self.name)
                return np.zeros(160, np.int16), "MUTED"
            pcm, action = self.decoder.decode(frame)
            pcm = np.asarray(pcm, np.int16)
            if pcm.shape != (160,):
                raise ValueError("ボコーダの出力は20ms・160サンプルである必要があります")
            self.last_meta = dict(action=action, engine=self.name)
            return pcm, action
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
            self.last_meta = dict(action="UNAVAILABLE", engine=self.name, error=self.error)
            return np.zeros(160, np.int16), "UNAVAILABLE"

    def _quality(self, raw, soft=None):
        from vendor.ambe2.decoder import InputInvalid
        words = self.bitio.dibit36_to_c(bytes(raw))
        if soft is not None:
            try:
                return self.bitio.soft_fec_decode(words, self.bitio.dibit36_to_c(bytes(soft)))
            except InputInvalid:
                pass
        return self.bitio.fec_decode(words)

    def soft_quality_bad(self, raw, soft):
        report = self._quality(raw, soft)
        return bool(report.failure or report.e0 >= 4 or (report.e0 >= 2 and report.e0 + report.e1 >= 6))

    def decode_raw(self, raw, soft=None):
        report = self._quality(raw, soft)
        return self._decode(self.bitio.u_to_info49(report.u), (report.e0, report.e1, report.failure))

    def decode_info(self, payload, raw, soft=None):
        report = self._quality(raw, soft)
        return self._decode(self.bitio.t49_to_info49(bytes(payload)), (report.e0, report.e1, report.failure))

    def decode_clean(self, payload):
        return self._decode(self.bitio.t49_to_info49(bytes(payload)))

    def missing(self, frames20):
        parts = []
        for _ in range(int(frames20)):
            if hasattr(self.decoder, "decode_fn"):
                result = self.decoder.decode_fn(missing=True)
                parts.append(result.pcm)
            elif hasattr(self.decoder, "worker"):
                parts.append(np.zeros(160, np.int16))
            else:
                parts.append(self._decode(bytes(7), (4, 0, True))[0])
        return np.concatenate(parts) if parts else np.zeros(0, np.int16)

    def close(self):
        decoder, self.decoder = self.decoder, None
        if decoder is not None:
            decoder.close()

    def __del__(self):
        if hasattr(self, "decoder"):
            self.close()
