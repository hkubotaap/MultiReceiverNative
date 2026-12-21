/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* Python's float repr and json.dumps floats in C (py_float.c). */
#ifndef T98_PY_FLOAT_H
#define T98_PY_FLOAT_H

#ifdef _WIN32
#define PF_EXPORT __declspec(dllexport)
#else
#define PF_EXPORT __attribute__((visibility("default")))
#endif

/* repr(x) into out (at least 32 bytes); returns its length */
PF_EXPORT int pf_repr(double x, char *out, int size);
/* json.dumps(x) */
PF_EXPORT int pf_json(double x, char *out, int size);
/* round(x, digits) */
PF_EXPORT double pf_round(double x, int digits);
#endif
