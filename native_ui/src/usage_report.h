/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The usage report in C (app/usage_report.py): the period's calls from the daily logs, one StationReport per CSM, the
 * summary line and the CSV / HTML files. tests/test_usage_report.py compares it with the Python reference. */
#ifndef T98_USAGE_REPORT_H
#define T98_USAGE_REPORT_H
#include "protocol_core.h"   /* PC_EXPORT */

typedef struct UsageReport UsageReport;
/* rules: csm/note pairs (the permit rules); aliases: csm/alias pairs. NULL on failure. */
PC_EXPORT UsageReport *ur_build(const char *log_dir, double since, double until, const char *const *rule_pairs, int rule_count,
                                const char *const *alias_pairs, int alias_count);
PC_EXPORT void ur_free(UsageReport *r);
PC_EXPORT char *ur_summary(const UsageReport *r);   /* malloc'd; release with ur_free_text */
PC_EXPORT void ur_free_text(char *text);
PC_EXPORT int ur_write_csv(const UsageReport *r, const char *path);                 /* 0 ok */
PC_EXPORT int ur_write_html(const UsageReport *r, const char *path, double now);    /* 0 ok */
#endif
