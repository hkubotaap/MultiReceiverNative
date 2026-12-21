/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// VoiceFixer (https://github.com/haoheliu/voicefixer) on onnxruntime: the analysis network and the vocoder exported by app/tools/export_voicefixer_onnx.py,
// with the STFT, the mel filter bank, the 30 s segments, the energy limit and the frame alignment of voicefixer.base.VoiceFixer.restore_inmem in C++.
// The GPU (DirectML) is used when the DirectML build of onnxruntime is next to the models; otherwise the CPU.
#pragma once
#include <functional>
#include <memory>
#include <string>
#include <vector>

namespace t98 {
namespace voicefixer {

class VoiceFixerEngine {
public:
    // dir: vocoders/voicefixer (voicefixer_analysis.onnx, voicefixer_vocoder.onnx, dml/onnxruntime.dll + DirectML.dll)
    // cpu_runtime: an onnxruntime.dll for the CPU when the DirectML build is missing or fails ("" = none)
    // prefer_gpu = false: the CPU even when DirectML is there. Throws std::runtime_error when the models cannot be loaded.
    VoiceFixerEngine(const std::wstring& dir, const std::wstring& cpu_runtime, bool prefer_gpu = true);
    ~VoiceFixerEngine();
    VoiceFixerEngine(const VoiceFixerEngine&) = delete;
    VoiceFixerEngine& operator=(const VoiceFixerEngine&) = delete;

    const std::string& backend() const;   // "DirectML（GPU）" or "CPU"
    // mono 44.1 kHz float audio in -1..1 -> the restored audio, the same length. progress(0..1) returns false to stop (then the result is empty).
    std::vector<float> restore(const std::vector<float>& wav, const std::function<bool(double)>& progress = nullptr);

    // seconds spent in the three networks by the last restore() (stft, analysis, vocoder)
    double last_seconds[3] = {0, 0, 0};
    static constexpr int kSampleRate = 44100;

private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

}  // namespace voicefixer
}  // namespace t98
