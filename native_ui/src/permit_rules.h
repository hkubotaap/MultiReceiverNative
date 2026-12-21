/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The permit rules of the usage monitor in C (app/usage_monitor.py: channel_key, PermitRule.parse / cells, evaluate,
 * load_rules / save_rules), with the same results as the Python reference (tests/test_permit_rules.py compares them).
 * ASCII for letters, digits and the tokens' case; Japanese text passes through unchanged. */
#ifndef T98_PERMIT_RULES_H
#define T98_PERMIT_RULES_H
#include <stdint.h>

#include "protocol_core.h"   /* PC_EXPORT */

#define PR_KEYS 64
#define PR_CHANNELS 64
#define PR_TEXT 512

/* a channel token: a frequency in Hz or a name ("3R15", "7") */
typedef struct { int is_hz; int64_t hz; char text[48]; } PrChannel;

typedef struct {
    char csm[PR_TEXT];
    int has_uc; uint8_t uc[64];          /* bitmap 0..511 */
    int key_count; int32_t keys[PR_KEYS];            /* sorted; 0 = any */
    int channel_count; PrChannel channels[PR_CHANNELS];   /* sorted, unique; 0 = any */
    int secret;                           /* -1 any, 0 OFF, 1 ON */
    char note[PR_TEXT], registered[16];
} PrRule;

/* channel_key(text): 0 = None, else 1 and *out */
PC_EXPORT int pr_channel_key(const char *text, PrChannel *out);
/* PermitRule.parse: 0 ok, else the ValueError text in error */
PC_EXPORT int pr_parse(const char *csm, const char *uc, const char *key, const char *ch, const char *secret, const char *note,
                       const char *registered, PrRule *out, char *error, int cap);
/* the six cells of PermitRule.cells(), NUL-separated into out (returns the length) */
PC_EXPORT int pr_cells(const PrRule *rule, char *out, int cap);
PC_EXPORT int pr_equal(const PrRule *a, const PrRule *b);   /* equality without the registered date */

/* the call facts evaluate() reads */
typedef struct {
    int has_csm, ended, data;
    int has_uc; int64_t user_code;
    int encrypted;                        /* -1 unknown (None), 0 false, 1 true */
    int has_key; int64_t key; int key_estimated;
    int channel_count; PrChannel channels[PR_CHANNELS];   /* the call's channel_keys */
} PrCall;
enum { PR_PENDING = 0, PR_OK = 1, PR_VIOLATION = 2, PR_UNREGISTERED = 3, PR_UNVERIFIED = 4, PR_NO_CSM = 5 };
/* returns the verdict; reasons NUL-separated in reasons (count in *reason_count); the chosen rule's note in note */
PC_EXPORT int pr_evaluate(const PrCall *call, const PrRule *rules, int rule_count, char *reasons, int reasons_cap,
                          int *reason_count, char *note, int note_cap);

/* load_rules(path): rules (up to cap) and the error lines (NUL-separated); returns the rule count, -1 on a read error */
PC_EXPORT int pr_load(const char *path, PrRule *rules, int cap, char *errors, int errors_cap, int *error_count);
/* save_rules(path, rules): 0 ok, -1 failed */
PC_EXPORT int pr_save(const char *path, const PrRule *rules, int count);
#endif
