# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Build-time catalog metadata; runtime availability checks live in C++.

No availability snapshot is exported: moved/missing/corrupt files are probed on every refresh.
"""
import ctypes
import json
from pathlib import Path
import sys

APP = Path(__file__).resolve().parents[1]
OUTPUT = APP.parent / "native_ui/controller/vocoder_data.inc"


def table():
    from core.analysis import codec_comparison as ambe, ralcwi_comparison as ralcwi
    from core.analysis import neural_vocoder as neural, ncd_stream, ncd_lut, ncd_lut_v3, koeori_c
    from core.analysis import neural_vocoder_v2, neurodec
    from core.audio import neural_ralcwi
    from vendor.ambe2 import fast, HIGH_BAND_GAIN
    from vendor.ambe2_baseline import fast as baseline
    entries = dict(ambe=[dict(id=x.id, label=x.label, note=x.note, live_supported=x.live_supported,
                              live_reason=x.live_reason) for x in ambe.CODECS],
                   ralcwi=[dict(id=x.id, label=x.label, note=x.note) for x in ralcwi.DECODERS])
    return dict(entries=entries, neural_selection=neural.SELECTION,
                neural_v2_selection=neural_vocoder_v2.SELECTION,neural_v2_sources=neural_vocoder_v2.SOURCES,
                neurodec_model=neurodec.MODEL.relative_to(neurodec.ROOT).as_posix(),
                neurodec_config=neurodec.MODEL.with_suffix('.json').relative_to(neurodec.ROOT).as_posix(),
                neurodec_sources=neurodec.SOURCE_FILES,
                stream_selection=ncd_stream.SELECTION, stream_sources=ncd_stream.CPU_SOURCES,
                lut_selection=ncd_lut.SELECTION, lut_sources=ncd_lut.SOURCES,
                lut_runtime_sources=ncd_lut.RUNTIME_SOURCES, lut_runtime=ncd_lut.RUNTIME_DIR,
                lut_research=ncd_lut.RESEARCH_DIR,
                lut_library=ncd_lut.NATIVE_LIBRARY, lut_hash=ncd_lut.NATIVE_LIBRARY_SHA256,
                lut_v3_library=ncd_lut_v3.NATIVE_LIBRARY, lut_v3_hash=ncd_lut_v3.NATIVE_LIBRARY_SHA256,
                koeori_folder=koeori_c.FOLDER, koeori_hashes=koeori_c.HASHES,
                ralcwi_checkpoint=neural_ralcwi.CHECKPOINT,
                ralcwi_variants={k: v[0] for k, v in neural_ralcwi.VARIANTS.items()},
                state_size=ctypes.sizeof(fast.State), baseline_state_size=ctypes.sizeof(baseline.State),
                shelf_gain=HIGH_BAND_GAIN, phase_profile=fast.PHASE_PROFILE_ID)


def render():
    data = json.dumps(table(), ensure_ascii=False, separators=(",", ":")).encode("utf8")
    return ",\n".join(", ".join(str(b) for b in data[i:i + 24]) for i in range(0, len(data), 24)) + "\n"


if __name__ == "__main__":
    sys.path.insert(0, str(APP))
    OUTPUT.write_text(render(), encoding="utf8", newline="\n")
    print(OUTPUT)
