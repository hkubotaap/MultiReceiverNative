/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* Helpers of the recording index codec (index_codec_py.c) shared with index_maps_py.c. */
#ifndef T98_INDEX_CODEC_H
#define T98_INDEX_CODEC_H
#include "settings_store_py.h"

int t98ix_truthy(const SjValue* v);                                    /* Python bool() of a loaded value */
int t98ix_number(const SjValue* v, double* out);                       /* plain int (int64) or float */
int t98ix_prefix_before(const char* base, size_t length, const char* stale);   /* base[:8] < stale */
int t98ix_ends_with(const char* text, size_t length, const char* suffix);
/* One element of a list being written (first: no comma yet); T98PY_* result. */
int t98ix_put_item(SjBuffer* out, PyObject* value, int* first);
/* "base":{"r":...,"e":...,"a":...} from the Python map values (any may be NULL); T98PY_* result. */
int t98ix_put_record(SjBuffer* out, PyObject* base, PyObject* header, PyObject* edu, PyObject* analysis,
                     PyObject* fields, int* first);
/* raw_index_py.c: 1 / 0 whether base is in a raw_index_new index, -1 when the object is no such index. */
int t98ix_raw_index_has(PyObject* capsule, const char* text, size_t length);
#endif
