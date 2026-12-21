/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* What protocol_core needs from outside, loaded without Python (protocol_core.h):
 * the RALCWI packet checks from the vendor model (ralcwi.model.Model's check_matrix % 2 and check_parity) and
 * the hard-decision AMBE FEC of the vendor decoder DLL (ambe_adapter.fec_demod_with_errors' c0_errors, which
 * comes from ambe2_fec of _ambe2phaseshelf.dll, else _ambe2cshelf.dll, as ambe_adapter._fec_library loads it). */
#include <stdlib.h>
#include <string.h>

#include "npz_reader.h"
#include "protocol_core.h"

#ifdef _WIN32
#include <windows.h>
#else
#include <dlfcn.h>
#endif

PC_EXPORT int pc_load_ralcwi_checks(const char* npz_path) {
    uint8_t *matrix = NULL, *parity = NULL;
    int matrix_shape[2], parity_shape[2], rows = -1, i;
    if (npz_read_u8(npz_path, "check_matrix", &matrix, matrix_shape) == 2 && matrix_shape[1] == 288 &&
        npz_read_u8(npz_path, "check_parity", &parity, parity_shape) == 1 && parity_shape[0] == matrix_shape[0]) {
        for (i = 0; i < matrix_shape[0] * 288; ++i) matrix[i] &= 1;
        for (i = 0; i < matrix_shape[0]; ++i) parity[i] &= 1;
        if (pc_set_ralcwi_checks(matrix, parity, matrix_shape[0]) == 0) rows = matrix_shape[0];
    }
    free(matrix);
    free(parity);
    return rows;
}

/* ambe2_fec(data, size, format, u[4], &e0, &e1, &failure); format 0 = DIBIT36 (fast.FORMAT_CODES) */
typedef int (*Ambe2Fec)(const uint8_t*, int, int, uint32_t*, int*, int*, int*);

static int fec_c0(const uint8_t* block, void* context) {
    uint32_t u[4];
    int e0 = 0, e1 = 0, failure = 0;
    ((Ambe2Fec)context)(block, 9, 0, u, &e0, &e1, &failure);
    return e0;
}

PC_EXPORT int pc_load_ambe_fec(const char* dll_path) {
    void* function = NULL;
#ifdef _WIN32
    wchar_t wide[1024];
    HMODULE module;
    if (!MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, dll_path, -1, wide, 1024)) return -1;
    if (!(module = LoadLibraryExW(wide, NULL, LOAD_WITH_ALTERED_SEARCH_PATH))) return -1;
    function = (void*)GetProcAddress(module, "ambe2_fec");
#else
    void* module = dlopen(dll_path, RTLD_NOW);
    if (!module) return -1;
    function = dlsym(module, "ambe2_fec");
#endif
    if (!function) return -1;
    pc_set_fec(fec_c0, function);   /* the module stays loaded */
    return 0;
}
