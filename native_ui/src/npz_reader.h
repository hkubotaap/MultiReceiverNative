/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* One uint8 array out of a NumPy .npz without zlib (npz_reader.c). */
#ifndef T98_NPZ_READER_H
#define T98_NPZ_READER_H
#include <stddef.h>
#include <stdint.h>

/* raw DEFLATE (RFC 1951) of exactly out_size bytes: 0, or -1 for damaged or other-sized data */
int npz_inflate(const uint8_t* in, size_t in_size, uint8_t* out, size_t out_size);
/* array "<name>" (member "<name>.npy", dtype '|u1', C order) of the .npz at path (UTF-8):
 * its dimension count (1 or 2) with *data (malloc'ed, the caller frees) and shape (1 for a missing second
 * dimension), or -1 */
int npz_read_u8(const char* path, const char* name, uint8_t** data, int shape[2]);
#endif
