# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""PyTorch reference for the C++ RALCWI call tests (torch stays out of the pytest process).

  python ralcwi_call_reference.py <decoder.pt> <steps.json> <out.json>

steps.json: {"live": {"fec": bool, "soft": bool, "gate": bool}?,
             "steps": [{"payload_hex": hex | null, "missed": n, "soft": [288 floats]?} | {"finish": true}]}
Without "live": ralcwi_ai.WaveDecoder alone (the neural worker's call flow). With "live": core.audio.neural_ralcwi.NeuralRalcwi.feed's
order (the receiver's 1-2 bit correction, the decoder, the silence gate) around the same in-process decoder.
out.json: the same shape as audio_ralcwi_call prints.
"""
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "vocoders" / "ralcwi_ai"))
sys.path.insert(0, str(ROOT / "app"))
from ralcwi_ai.wave_decoder import WaveDecoder  # noqa: E402

STAT_KEYS = ("packets", "valid", "lost", "check_failed", "clipped_samples")


def letters(actions):
    return "".join("V" if a == "RESEARCH_VOICE" else "C" for a in actions)


def main(checkpoint, steps_path, out_path):
    request = json.loads(Path(steps_path).read_text())
    decoder = WaveDecoder(checkpoint)
    live = request.get("live")
    corrector = gate = None
    corrected = corrected_bits = received = 0
    if live is not None:
        from core.audio import ralcwi_codec
        from core.audio.independent_ralcwi import _table
        from core.audio.ralcwi_silence_gate import SilenceGate
        if live.get("fec", True):
            corrector = _table({})
            corrector.corrector()
        if live.get("gate", True):
            gate = SilenceGate(ralcwi_codec.require().load_model())
    out, last_actions = [], []
    for step in request["steps"]:
        if step.get("finish"):
            pcm = np.zeros(0, np.int16) if live is not None else decoder.finish()
            last_actions = [] if live is not None else decoder.last_actions
        else:
            payload = None if step["payload_hex"] is None else bytes.fromhex(step["payload_hex"])
            missed = step.get("missed", 0)
            if live is None:
                pcm = decoder.feed(payload, missed)
                last_actions = decoder.last_actions
            else:
                gap = min(missed, 25) if received else 0
                if corrector is not None and payload is not None:
                    soft = np.asarray(step["soft"], np.float32) if live.get("soft") and "soft" in step else None
                    payload, bits = corrector.correct_soft(payload, soft) if soft is not None else corrector.correct(payload)
                    corrected += bits > 0
                    corrected_bits += bits
                pcm = decoder.feed(payload, gap)
                received += 1
                last_actions = list(decoder.last_actions)
                last_valid = "CONCEALED" not in last_actions[-4:]
                if gate is not None:
                    pcm = gate.apply(pcm, payload if last_valid else None)
        entry = dict(pcm=np.asarray(pcm, np.int16).tolist(), actions=letters(last_actions),
                     stats={k: decoder.stats[k] for k in STAT_KEYS})
        if live is not None:
            entry["corrected"] = [corrected, corrected_bits]
        out.append(entry)
    Path(out_path).write_text(json.dumps(dict(ok=True, out=out)))


if __name__ == "__main__":
    main(*sys.argv[1:4])
