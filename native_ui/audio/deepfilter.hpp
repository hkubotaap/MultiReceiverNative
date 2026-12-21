/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// core/audio/deepfilter.DeepFilter in C++: the AI noise suppression of the speaker output (DeepFilterNet3, 48 kHz, one 10 ms hop per network run, in onnxruntime's C API).
// One continuous mono 48 kHz int16 stream: process returns as many samples as it is given, 30 ms + one hop late; flush pushes the delayed tail out.
// Quiet input is levelled up to a speech level first (the model treats it as noise) and the same gain is undone on the output. Replayed against the Python (tests/test_deepfilter_native.py).
#pragma once
#include <deque>
#include <memory>
#include <string>
#include <vector>

namespace t98 {
namespace audio {

// the model and the runtime: shared by streams (a session runs from several threads)
class DeepFilterModel {
public:
    // Throws std::runtime_error. runtime_dll: full path of onnxruntime.dll
    DeepFilterModel(const std::wstring& runtime_dll, const std::wstring& model_path);
    ~DeepFilterModel();
    DeepFilterModel(const DeepFilterModel&) = delete;
    DeepFilterModel& operator=(const DeepFilterModel&) = delete;
    // one hop (480 samples, +-1 scale) in; the enhanced hop out; states (45304 floats) updated in place
    void run(const float* frame, std::vector<float>& states, float atten_lim_db, float* out) const;
private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

class DeepFilter {
public:
    static constexpr int kHop = 480, kStateSize = 45304, kDelay = 1440;
    explicit DeepFilter(std::shared_ptr<DeepFilterModel> model, float atten_lim_db = 100.f);
    std::string process(const std::string& pcm);   // int16 mono bytes in, the same number out
    std::string flush();                           // the delayed tail (about 40 ms)
private:
    struct Leveller {
        bool has_level = false;
        double level = 0, gain = 1.0;
        std::vector<float> gains(const std::vector<float>& x);
    };
    void run(const std::vector<float>& x, const std::vector<float>& gains);
    std::string take(std::size_t n);
    std::shared_ptr<DeepFilterModel> model_;
    float atten_;
    std::vector<float> state_;
    std::vector<float> pending_;          // input not yet a full hop (levelled)
    std::deque<float> gains_;             // gain of each input sample still inside the model
    std::deque<float> out_;               // one hop of slack: output length == input length
    Leveller leveller_;
};

}  // namespace audio
}  // namespace t98
