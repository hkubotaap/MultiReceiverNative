/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The usage monitor's daily call log in C (app/usage_monitor.py: call_log_row, parse_log_stamp, call_from_log_row,
 * read_call_log), with the same results as the Python reference (tests/test_call_log.py compares them). */
#ifndef T98_CALL_LOG_H
#define T98_CALL_LOG_H
#include <stddef.h>
#include <stdint.h>

#include "permit_rules.h"   /* PrChannel */
#include "protocol_core.h"  /* PC_EXPORT */

enum { CL_PENDING = 0, CL_OK = 1, CL_VIOLATION = 2, CL_UNREGISTERED = 3, CL_UNVERIFIED = 4, CL_NO_CSM = 5 };

/* the CallRecord fields the log row writes and reads */
typedef struct {
    char label[128];
    int has_freq; double frequency_hz;
    double started, last_open;
    int has_csm; char csm[96];
    int has_uc; int64_t user_code;
    int encrypted;                      /* -1 None, 0 False, 1 True */
    int has_key; int64_t key; int key_estimated;
    int verdict; char reasons[512];     /* the reasons joined with " / " */
    int data;
    double level_sum, crc_sum; int level_count, crc_count;
    int has_reception; int64_t reception[8];   /* received lost loss_unknown voice fec_bad unknown fec_unknown max_gap_ms */
    int channel_count; PrChannel channels[2];  /* a read row's channel_keys: the label's key and the frequency */
} ClCall;

#define CL_FIELDS 22
/* the 22 fields of call_log_row, NUL-separated into out (returns the length, -1 when too small) */
PC_EXPORT int cl_row(const ClCall *call, double wall_start, const char *alias, char *out, int cap);
/* parse_log_stamp: 1 and the epoch seconds, 0 when the text is not a stamp */
PC_EXPORT int cl_parse_stamp(const char *text, double *epoch);
/* call_from_log_row: 1 with *out filled, 0 when the row is not a call (fields: count strings) */
PC_EXPORT int cl_from_row(const char *const *fields, int count, ClCall *out);

/* read_call_log as an iterator over the rows after the header */
typedef struct ClLog ClLog;
PC_EXPORT ClLog *cl_open(const char *path);          /* NULL when the file cannot be read */
PC_EXPORT int cl_next(ClLog *log, ClCall *out);      /* 1 = a call, 0 = the end (rows that are not calls are skipped) */
PC_EXPORT void cl_close(ClLog *log);
/* for the other C modules of protocol_core (not exported) */
ClLog *cl_open_buffer(const char *text, size_t length);
int cl_next_row(ClLog *log, char **fields);   /* fields: an array of 24 pointers */
int cl_float(const char *text, double *value);
#endif
