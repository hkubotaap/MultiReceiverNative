/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 *
 * Based on tokuder-neurodec (https://github.com/tallcat4/tokuder-neurodec, commit fcd92e9, GPL-3.0-or-later,
 * Copyright (C) the tokuder-neurodec authors). Modified in 2026 for MultiReceiverNative:
 *   C reimplementation of the causal model (inference without PyTorch).
 * Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
 */
/* The TOKUDER neural decoder (tokuder48_causal_v1, github.com/tallcat4/tokuder-neurodec, GPL-3.0-or-later) in C,
 * with no PyTorch: 48 voice bits per 20 ms frame -> 8 kHz speech, frame by frame with the state carried between
 * calls (the causal model's convolution histories, the excitation phase, the overlap-add tail).
 *
 * Pushing every frame of a call and then flushing gives what the model's decode() gives for the whole call
 * (tests/test_tokuder_native.py compares them). Samples come out 416 samples (1 frame of look-ahead + the
 * iSTFT overlap) after the frame that fixes them; flush() emits the rest. The excitation's noise is this
 * library's own generator (seeded per stream), not PyTorch's. */
#ifndef T98_TOKUDER_CORE_H
#define T98_TOKUDER_CORE_H
#include <stdint.h>

#ifdef _WIN32
#define TK_EXPORT __declspec(dllexport)
#else
#define TK_EXPORT __attribute__((visibility("default")))
#endif

typedef struct TkModel TkModel;
typedef struct TkStream TkStream;

/* app/tools/export_tokuder_weights.py's .tkw file; NULL when it cannot be read or is not this architecture */
TK_EXPORT TkModel* tk_model_load(const char* path);
TK_EXPORT void tk_model_free(TkModel* model);

TK_EXPORT TkStream* tk_stream_new(const TkModel* model, uint64_t seed);
TK_EXPORT void tk_stream_free(TkStream* stream);
/* tests: draw the excitation noise from noise[0..count) (one value per output sample) instead of the generator */
TK_EXPORT void tk_stream_set_noise(TkStream* stream, const float* noise, int count);
/* frames x 48 bits (0/1) -> the samples now final, floats in [-1, 1]; returns how many, or -1 if cap is too small
 * (cap = 160 * frames + 512 always suffices) */
TK_EXPORT int tk_stream_push(TkStream* stream, const uint8_t* info48, int frames, float* out, int cap);
/* the call ends: the remaining samples (its last frame is its own look-ahead); the stream is reusable after */
TK_EXPORT int tk_stream_flush(TkStream* stream, float* out, int cap);
TK_EXPORT int tk_stream_frames(const TkStream* stream);
#endif
