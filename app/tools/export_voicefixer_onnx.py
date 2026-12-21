# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Export VoiceFixer's two networks to ONNX and check them against PyTorch.

  stft     : samples (1, N)  ->  the mel spectrogram (1, 1, T, 128), torchlibrosa's float32 convolution STFT and the mel bank
  denoise  : mel (1, 1, T, 128)  ->  unet_in (1, 2, T, 128) (log mel and the denoised log mel), x_log (1, 1, T, 128); the GRU denoiser, any T
  unet     : unet_in (1, 2, Tp, 128) with Tp a multiple of 64 (zero-padded in the log domain, as VoiceFixer does)  ->  residual (1, 1, Tp, 128)
             The restored mel is 10 ** min(5, residual[:T] + x_log). The UNet is separate because DirectML builds a network again for every
             new input length: with Tp a multiple of 64 only a few lengths occur, each built once.
  vocoder  : mel (1, 1, T, 128), magnitude  ->  wav (1, 1, samples)       (the TFGAN generator with its normalisation)

The STFT (2048 / hop 441), the mel filter bank, the trimming and the clipping stay outside (C++ does them).

Run with the bundled Python:  python app/tools/export_voicefixer_onnx.py [output_dir]
"""
import sys
from pathlib import Path

import numpy as np
import torch
from torch import nn

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2] / "vocoders" / "voicefixer"


def to_log(x):
    return torch.log10(torch.clamp(x, min=1e-8))


class Denoise(nn.Module):
    def __init__(self, model):
        super().__init__()
        self.generator = model._model.generator

    def forward(self, mel):
        x_log = to_log(self.generator.denoiser(mel) * mel)
        return torch.cat([to_log(mel), x_log], dim=1), x_log


class Unet(nn.Module):
    """UNetResComplex_100Mb.forward after its own padding (the input is already a multiple of 64 steps long)."""

    def __init__(self, model):
        super().__init__()
        self.unet = model._model.generator.unet

    def forward(self, x):
        u = self.unet
        x = x[..., 0:x.shape[-1] - 1]
        x1_pool, x1 = u.encoder_block1(x)
        x2_pool, x2 = u.encoder_block2(x1_pool)
        x3_pool, x3 = u.encoder_block3(x2_pool)
        x4_pool, x4 = u.encoder_block4(x3_pool)
        x5_pool, x5 = u.encoder_block5(x4_pool)
        x6_pool, x6 = u.encoder_block6(x5_pool)
        center = u.conv_block7(x6_pool)
        x7 = u.decoder_block1(center, x6)
        x8 = u.decoder_block2(x7, x5)
        x9 = u.decoder_block3(x8, x4)
        x10 = u.decoder_block4(x9, x3)
        x11 = u.decoder_block5(x10, x2)
        x12 = u.decoder_block6(x11, x1)
        x = u.after_conv2(u.after_conv_block1(x12))
        return torch.nn.functional.pad(x, pad=(0, 1))


class Analysis(nn.Module):
    """the three pieces together as the torch reference of the pipeline: Generator.forward + from_log with the padding of UNetResComplex_100Mb"""

    def __init__(self, model):
        super().__init__()
        self.denoise, self.unet = Denoise(model), Unet(model)

    def forward(self, mel):
        x, x_log = self.denoise(mel)
        steps = x.shape[2]
        x = torch.cat([x, torch.zeros(x.shape[0], x.shape[1], (-steps) % 64, x.shape[3])], dim=2)
        out = self.unet(x)[:, :, :steps, :]
        return 10 ** torch.clamp(out + x_log, max=5.0)


class PolyphaseConvTranspose(nn.Module):
    """ConvTranspose1d as one Conv1d with `stride` phases per output channel and an interleave: the same numbers, and DirectML runs it (it refuses these transposed convolutions)."""

    def __init__(self, ct):
        super().__init__()
        s, k = ct.stride[0], ct.kernel_size[0]
        taps = -(-k // s)
        w = ct.weight.detach()                                      # (cin, cout, k)
        cin, cout = w.shape[0], w.shape[1]
        conv_w = torch.zeros(cout * s, cin, taps, dtype=w.dtype)
        for r in range(s):
            for t in range(taps):
                index = r + (taps - 1 - t) * s
                if index < k:
                    conv_w[torch.arange(cout) * s + r, :, t] = w[:, :, index].T
        self.conv = nn.Conv1d(cin, cout * s, taps, bias=ct.bias is not None)
        self.conv.weight.data = conv_w
        if ct.bias is not None:
            self.conv.bias.data = ct.bias.detach().repeat_interleave(s)
        self.s, self.k, self.taps, self.cout = s, k, taps, cout
        self.pad_begin, self.pad_end, self.extra = ct.padding[0], ct.padding[0], ct.output_padding[0]

    def forward(self, x):
        length = torch._shape_as_tensor(x)[2]
        x = torch.nn.functional.pad(x, (self.taps - 1, self.taps - 1))
        y = self.conv(x)                                            # (1, cout * s, L + taps - 1)
        y = y.reshape(1, self.cout, self.s, -1).permute(0, 1, 3, 2).reshape(1, self.cout, -1)
        out_len = (length - 1) * self.s + self.k - self.pad_begin - self.pad_end + self.extra
        return y[:, :, self.pad_begin:self.pad_begin + out_len]


def polyphase(module):
    for name, child in module.named_children():
        if isinstance(child, nn.ConvTranspose1d):
            setattr(module, name, PolyphaseConvTranspose(child))
        else:
            polyphase(child)


class Stft(nn.Module):
    """the front end of VoiceFixer._pre: samples (1, N) -> the mel spectrogram (1, 1, T, 128) through torchlibrosa's convolution STFT in float32
    (a double precision FFT differs in the tiny values of the empty bands, which the network sees through to_log)"""

    def __init__(self, model):
        super().__init__()
        self.helper, self.mel = model._model.f_helper, model._model.mel

    def forward(self, wav):
        sp, _, _ = self.helper.wav_to_spectrogram_phase(wav[None, ...])
        return self.mel(sp.permute(0, 1, 3, 2)).permute(0, 1, 3, 2)


class Vocoder(nn.Module):
    def __init__(self, model):
        super().__init__()
        self.vocoder = model._model.vocoder

    def forward(self, mel):
        return self.vocoder(mel)


def main():
    from voicefixer.base import VoiceFixer
    import onnxruntime as ort
    OUT.mkdir(parents=True, exist_ok=True)
    vf = VoiceFixer()
    vf._model.eval()
    stft = Stft(vf).eval()
    wav = torch.tensor(np.random.default_rng(3).standard_normal((1, 44100 * 2)).astype("float32") * 0.1)
    with torch.no_grad():
        want_mel = stft(wav)
    torch.onnx.export(stft, (wav,), str(OUT / "voicefixer_stft.onnx"), input_names=["wav"], output_names=["mel"], opset_version=17,
                      dynamic_axes={"wav": {1: "samples"}, "mel": {2: "steps"}}, dynamo=False)
    session = ort.InferenceSession(str(OUT / "voicefixer_stft.onnx"), providers=["CPUExecutionProvider"])
    for samples in (88200, 44100 * 3 + 123, 20000):
        test = torch.tensor(np.random.default_rng(samples).standard_normal((1, samples)).astype("float32") * 0.1)
        with torch.no_grad():
            want_mel = stft(test).numpy()
        got_mel = session.run(None, {"wav": test.numpy()})[0]
        print("stft", samples, want_mel.shape, got_mel.shape, "max abs diff", float(np.abs(want_mel - got_mel).max()) if want_mel.shape == got_mel.shape else "shape differs", "scale", float(np.abs(want_mel).max()))
    original = Vocoder(vf).eval()
    mel0 = torch.tensor(10 ** np.random.default_rng(5).uniform(-3, 1.5, size=(1, 1, 120, 128)).astype('float32'))
    with torch.no_grad():
        want0 = original(mel0).clone()
    polyphase(vf._model.vocoder)
    vocoder = Vocoder(vf).eval()
    with torch.no_grad():
        print('polyphase vs ConvTranspose (torch):', float((vocoder(mel0) - want0).abs().max()), want0.shape, vocoder(mel0).shape)
    rng = np.random.default_rng(1)
    # the vocoder
    mel = torch.tensor(10 ** rng.uniform(-3, 1.5, size=(1, 1, 301, 128)).astype("float32"))
    path = OUT / "voicefixer_vocoder.onnx"
    torch.onnx.export(vocoder, (mel,), str(path), input_names=["mel"], output_names=["out"], opset_version=17,
                      dynamic_axes={"mel": {2: "steps"}, "out": {2: "samples"}}, dynamo=False)
    session = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    for steps in (301, 77, 640):
        mel = torch.tensor(10 ** rng.uniform(-3, 1.5, size=(1, 1, steps, 128)).astype("float32"))
        with torch.no_grad():
            want = vocoder(mel).numpy()
        got = session.run(None, {"mel": mel.numpy()})[0]
        print("vocoder", steps, want.shape, got.shape, "max abs diff", float(np.abs(want - got).max()) if want.shape == got.shape else "shape differs", "scale", float(np.abs(want).max()))
    # the analysis in two pieces
    denoise, unet, reference = Denoise(vf).eval(), Unet(vf).eval(), Analysis(vf).eval()
    mel = torch.tensor(10 ** rng.uniform(-3, 1.5, size=(1, 1, 301, 128)).astype("float32"))
    torch.onnx.export(denoise, (mel,), str(OUT / "voicefixer_denoise.onnx"), input_names=["mel"], output_names=["unet_in", "x_log"], opset_version=17,
                      dynamic_axes={"mel": {2: "steps"}, "unet_in": {2: "steps"}, "x_log": {2: "steps"}}, dynamo=False)
    padded = torch.zeros(1, 2, 320, 128)
    torch.onnx.export(unet, (padded,), str(OUT / "voicefixer_unet.onnx"), input_names=["unet_in"], output_names=["residual"], opset_version=17,
                      dynamic_axes={"unet_in": {2: "steps"}, "residual": {2: "steps"}}, dynamo=False)
    sessions = [ort.InferenceSession(str(OUT / f"voicefixer_{n}.onnx"), providers=["CPUExecutionProvider"]) for n in ("denoise", "unet")]
    for steps in (301, 77, 640):
        mel = torch.tensor(10 ** rng.uniform(-3, 1.5, size=(1, 1, steps, 128)).astype("float32"))
        with torch.no_grad():
            want = reference(mel).numpy()
        x, x_log = sessions[0].run(None, {"mel": mel.numpy()})
        x = np.concatenate([x, np.zeros((1, 2, (-steps) % 64, 128), np.float32)], axis=2)
        residual = sessions[1].run(None, {"unet_in": x})[0][:, :, :steps, :]
        got = 10 ** np.minimum(residual + x_log, 5.0)
        print("analysis", steps, want.shape, got.shape, "max abs diff", float(np.abs(want - got).max()) if want.shape == got.shape else "shape differs", "scale", float(np.abs(want).max()))


if __name__ == "__main__":
    main()
