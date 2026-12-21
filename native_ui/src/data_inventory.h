/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The data cleanup inventory scan in C (core/audio/data_cleanup.py Inventory.__init__ and _walk/_entry/_day_entries):
 * one pass over the data folders' trees with FindFirstFileEx, returning the deletion units with their sums.
 * Windows only. tests/test_data_inventory.py compares the resulting Inventory with the Python reference. */
#ifndef T98_DATA_INVENTORY_H
#define T98_DATA_INVENTORY_H
#include <stdint.h>

#include "protocol_core.h"   /* PC_EXPORT */

enum { DI_RAW = 0, DI_EDU = 1, DI_REC = 2, DI_DQPSK = 3, DI_MONITOR = 4, DI_IQ = 5 };

typedef struct {
    int root;                 /* DI_* */
    char day[12];             /* yyyy-mm-dd */
    char path[1040];
    int64_t bytes, count;     /* the sum of every file below; count of the files that count */
    double newest;            /* the latest modification time (0 for none) */
    int64_t file_count;       /* files below a folder (0 for a single file) */
    int is_folder;
} DiRecord;

/* the records in the order the Python inventory builds its entries; NULL on failure; release with di_free */
PC_EXPORT DiRecord *di_scan(const char *raw, const char *edu, const char *rec, const char *dqpsk, const char *monitor,
                            const char *iq_capture, const char *gain_compare, int *count);
PC_EXPORT void di_free(DiRecord *records);
#endif
