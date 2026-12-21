/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// A windowed-sinc sample rate converter for mono float audio (8 kHz -> 44.1 kHz for VoiceFixer, and its 44.1 kHz result -> 48 kHz for the speaker).
#pragma once
#include <vector>

namespace t98 {
namespace voicefixer {

// out_len = round(in.size() * out_rate / in_rate); lowpass at the lower of the two Nyquist frequencies; `half_width` input samples either side
std::vector<float> resample(const std::vector<float>& in, double in_rate, double out_rate, int half_width = 24);

}  // namespace voicefixer
}  // namespace t98
