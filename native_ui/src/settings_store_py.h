/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#ifndef T98_SETTINGS_STORE_PY_H
#define T98_SETTINGS_STORE_PY_H
/* Shared pieces of the _settings_store bridge (settings_store_py.c) for its other source files. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include "settings_json.h"

enum { T98PY_CONVERTED = 0, T98PY_REFERENCE = 1, T98PY_FAILED = 2 };

/* A JSON value as the Python objects json.loads makes. */
PyObject* t98py_to_python(const SjValue* value);
/* What json.dumps writes for built-in types; T98PY_REFERENCE for anything else (FAILED: exception set). */
int t98py_from_python(PyObject* value, SjValue* out);
/* str path as a wide string (PyMem_Free), with Python's errors for a bad path. */
wchar_t* t98py_wide_path(PyObject* path);
PyObject* t98py_not_implemented(void);
#endif
