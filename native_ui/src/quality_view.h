/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The usage window's 受信品質 tab in C: app/station_quality.py (QualityLog, StationQuality, point metrics) and
 * app/usage_views.py quality_view, from the daily logs to the JSON the controller publishes. One coarse call per view
 * (the per-file parse is cached and read incrementally, as QualityLog does). tests/test_quality_view.py compares it with
 * the Python reference on random logs and on the real ones. */
#ifndef T98_QUALITY_VIEW_H
#define T98_QUALITY_VIEW_H
#include "protocol_core.h"   /* PC_EXPORT */

typedef struct QualityLogC QualityLogC;
PC_EXPORT QualityLogC *qv_new(void);
PC_EXPORT void qv_free(QualityLogC *q);
/* the view as JSON ({"rows": [...], "total": n, "selected": text|null, "chart": {...}}) in a malloc'd string, or NULL.
 * metric: "loss" | "fec" | "valid" | "crc"; terms are lower-case search words; aliases are csm/alias pairs. */
PC_EXPORT char *qv_view(QualityLogC *q, const char *log_dir, double now, int days, int by_channel, const char *metric,
                        const char *const *terms, int term_count, int min_calls, int measured_only, int shared_axis,
                        int shared_level, const char *selected, const char *const *alias_pairs, int alias_count);
PC_EXPORT void qv_free_text(char *text);
#endif
