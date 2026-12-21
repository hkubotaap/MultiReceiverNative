# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
#
# Based on tokuder-neurodec (https://github.com/tallcat4/tokuder-neurodec, commit fcd92e9, GPL-3.0-or-later,
# Copyright (C) the tokuder-neurodec authors). Modified in 2026 for MultiReceiverNative:
#   conversion of the trained weights to a raw float32 file.
# Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
"""Export tokuder48_causal_v1.pt to the raw float32 file native_ui/src/tokuder_core.c loads (.tkw).

Run with a Python that has PyTorch (the bundled one does):
    python app/tools/export_tokuder_weights.py D:/ai/tokuder-neurodec/models/tokuder48_causal_v1.pt vocoders/tokuder/tokuder48_causal_v1.tkw

File: b"TKW1", uint32 tensor count, then per tensor uint32 element count + float32 values (PyTorch layout,
row-major). The tensors are in the order tokuder_core.c reads them (ORDER below); frontend.out is not used by
the decoder and is skipped. Sizes are checked against the architecture the C code implements.
"""
import struct
import sys
from pathlib import Path

BLOCK = ("scale", "temporal.weight", "temporal.bias", "norm.weight", "norm.bias",
         "expand.weight", "expand.bias", "project.weight", "project.bias")


def order():
    names = ["frontend.burst", "frontend.read.0.weight", "frontend.read.0.bias",
             "frontend.read.2.weight", "frontend.read.2.bias"]
    names += [f"frontend.blocks.{i}.{part}" for i in range(6) for part in BLOCK]
    names += ["frontend.norm.weight", "frontend.norm.bias", "frontend.aux.weight", "frontend.aux.bias",
              "frontend.f0.weight", "frontend.f0.bias", "bridge.weight", "bridge.bias",
              "generator.upsampler.weight", "generator.upsampler.bias", "generator.input.weight",
              "generator.input.bias", "generator.exc_proj.weight", "generator.exc_proj.bias",
              "generator.input_norm.weight", "generator.input_norm.bias"]
    names += [f"generator.blocks.{i}.{part}" for i in range(6) for part in BLOCK]
    names += ["generator.output_norm.weight", "generator.output_norm.bias", "generator.spectrum.weight",
              "generator.spectrum.bias"]
    return names


def main(source, target):
    import torch
    state = torch.load(source, map_location="cpu", weights_only=True)
    names = order()
    unused = set(state) - set(names)
    if unused != {"frontend.out.weight", "frontend.out.bias"}:
        raise SystemExit(f"unexpected tensors: {sorted(unused)}")
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    with open(target, "wb") as out:
        out.write(b"TKW1" + struct.pack("<I", len(names)))
        for name in names:
            values = state[name].detach().float().contiguous().numpy().reshape(-1)
            out.write(struct.pack("<I", values.size) + values.tobytes())
    print(f"{len(names)} tensors -> {target} ({Path(target).stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(sys.argv[1], sys.argv[2])
