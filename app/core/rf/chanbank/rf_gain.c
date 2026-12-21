/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* core/rf/auto_gain.py in C for rf_backend.exe: AutoGainController with FastRestore (one gain stage), and
 * CallActivity. Same rules, constants and float operations; tests/test_rf_gain_native.py runs both on random
 * measurement sequences. HackRF's controller (core/rf/hackrf_gain.py) is at the end. */
#include "rf_gain.h"

#include <math.h>
#include <string.h>


#define OVERLOAD_CLIP_FRACTION 0.001
#define OVERLOAD_RMS_DBFS (-18.0)
#define FAST_RESTORE_MAX_DBFS (OVERLOAD_RMS_DBFS - 6.0)
#define QUIET_RMS_DBFS (-36.0)
#define QUIET_WINDOWS 3
#define FAST_RESTORE_CALM_WINDOWS 2
#define RESTORE_FAIL_WINDOWS 3
#define RESTORE_BLOCK_WINDOWS 30
#define CALL_SYNC_RATE 6.0
#define CALL_TAIL_WINDOWS 3
#define HOT_CALL_WINDOWS 2

static const char *const DECISIONS[] = {"clip", "hot", "quiet", "quiet_wait", "restore", "hold", "limit", "amp_on",
                                        "amp_off", "ceiling", "hot_wait", "call_hold"};

const char *ag_decision_name(int decision) { return decision < 0 ? NULL : DECISIONS[decision]; }

/* ---- FastRestore ----------------------------------------------------------------------------------------------- */

static void restore_clear(AgRestore *r) {
    r->has_saved = 0;
    r->calm = 0;
}

static void restore_tick(AgRestore *r) {
    r->block = r->block > 0 ? r->block - 1 : 0;
    r->watch = r->watch > 0 ? r->watch - 1 : 0;
}

static void restore_on_overload(AgRestore *r, double gains) {
    if (r->watch) {
        r->block = RESTORE_BLOCK_WINDOWS;
        r->watch = 0;
    }
    if (!r->has_saved) r->saved = gains, r->has_saved = 1;
    r->calm = 0;
}

/* 1 with *target when the gain is to be restored now */
static int restore_check(AgRestore *r, double gains, double rms_dbfs, double clipped_fraction, double *target) {
    double predicted;
    if (!r->has_saved) return 0;
    if (gains >= r->saved) {
        restore_clear(r);
        return 0;
    }
    predicted = rms_dbfs + r->saved - gains;
    if (r->block || clipped_fraction > 0 || predicted > FAST_RESTORE_MAX_DBFS) {
        r->calm = 0;
        return 0;
    }
    if (++r->calm < FAST_RESTORE_CALM_WINDOWS) return 0;
    *target = r->saved;
    restore_clear(r);
    r->watch = RESTORE_FAIL_WINDOWS;
    return 1;
}

/* ---- AutoGainController ---------------------------------------------------------------------------------------- */

static double clamp(const AgController *c, double gain) {
    return c->minimum_db > (c->maximum_db < gain ? c->maximum_db : gain) ? c->minimum_db
                                                                        : (c->maximum_db < gain ? c->maximum_db : gain);
}

AG_EXPORT void ag_init(AgController *c, double gain_db, double minimum_db, double maximum_db) {
    memset(c, 0, sizeof *c);
    c->minimum_db = minimum_db;
    c->maximum_db = c->range_max_db = maximum_db;
    c->gain_db = clamp(c, gain_db);
    restore_clear(&c->restore);
    c->decision = -1;
}

AG_EXPORT void ag_set_ceiling(AgController *c, int has_ceiling, double ceiling_db) {
    if (!has_ceiling || !isfinite(ceiling_db) || ceiling_db <= 0) c->maximum_db = c->range_max_db;
    else {
        const double below = c->range_max_db < ceiling_db ? c->range_max_db : ceiling_db;
        c->maximum_db = c->minimum_db > below ? c->minimum_db : below;
    }
}

AG_EXPORT void ag_reset(AgController *c, double gain_db) {
    const double below = c->range_max_db < gain_db ? c->range_max_db : gain_db;
    c->gain_db = c->minimum_db > below ? c->minimum_db : below;
    c->quiet_windows = c->hot_windows = 0;
    restore_clear(&c->restore);
}

AG_EXPORT int ag_fast_clip(AgController *c, double *gain) {
    double next;
    c->quiet_windows = c->hot_windows = 0;
    restore_on_overload(&c->restore, c->gain_db);
    next = clamp(c, c->gain_db - 8.0);
    if (next == c->gain_db) {
        c->decision = 6;   /* limit */
        return 0;
    }
    c->gain_db = next;
    c->decision = 0;       /* clip */
    *gain = next;
    return 1;
}

AG_EXPORT int ag_update(AgController *c, double rms_dbfs, double clipped_fraction, int call_active, double *gain) {
    const int hold = c->call_hold && call_active;
    double step, next, restored;
    if (!isfinite(rms_dbfs) || !isfinite(clipped_fraction)) return 0;
    if (clipped_fraction < 0 || clipped_fraction > 1) return 0;
    restore_tick(&c->restore);
    if (c->gain_db > c->maximum_db) {
        c->quiet_windows = c->hot_windows = 0;
        c->gain_db = c->maximum_db;
        c->decision = 9;   /* ceiling */
        *gain = c->gain_db;
        return 1;
    }
    if (clipped_fraction >= OVERLOAD_CLIP_FRACTION) {
        c->quiet_windows = c->hot_windows = 0;
        restore_on_overload(&c->restore, c->gain_db);
        step = -8.0, c->decision = 0;   /* clip */
    } else if (rms_dbfs > OVERLOAD_RMS_DBFS) {
        c->quiet_windows = 0;
        ++c->hot_windows;
        if (hold && c->hot_windows < HOT_CALL_WINDOWS) {
            c->decision = 10;   /* hot_wait */
            return 0;
        }
        c->hot_windows = 0;
        restore_on_overload(&c->restore, c->gain_db);
        step = -4.0, c->decision = 1;   /* hot */
    } else {
        c->hot_windows = 0;
        if (restore_check(&c->restore, c->gain_db, rms_dbfs, clipped_fraction, &restored) &&
            clamp(c, restored) > c->gain_db) {
            c->quiet_windows = 0;
            c->gain_db = clamp(c, restored);
            c->decision = 4;   /* restore */
            *gain = c->gain_db;
            return 1;
        }
        if (rms_dbfs < QUIET_RMS_DBFS) {
            if (++c->quiet_windows < QUIET_WINDOWS) {
                c->decision = 3;   /* quiet_wait */
                return 0;
            }
            if (c->gain_db >= c->maximum_db) {
                c->quiet_windows = 0;
                c->decision = 6;   /* limit */
                return 0;
            }
            if (hold) {
                c->quiet_windows = QUIET_WINDOWS;
                c->decision = 11;   /* call_hold */
                return 0;
            }
            c->quiet_windows = 0;
            step = 2.0, c->decision = 2;   /* quiet */
        } else {
            c->quiet_windows = 0;
            c->decision = 5;   /* hold */
            return 0;
        }
    }
    next = clamp(c, c->gain_db + step);
    if (next == c->gain_db) {
        c->decision = 6;   /* limit */
        return 0;
    }
    c->gain_db = next;
    *gain = next;
    return 1;
}

/* ---- CallActivity ---------------------------------------------------------------------------------------------- */

AG_EXPORT int ca_update(CallActivity *a, const long long *counts, int n, double now, const unsigned char *counted) {
    int busy = 0, i;
    if (a->has_last && a->count == n && now > a->last_at) {
        const double elapsed = now - a->last_at;
        for (i = 0; i < n && !busy; ++i)
            if ((!counted || counted[i]) && (double)(counts[i] - a->last[i]) / elapsed >= CALL_SYNC_RATE) busy = 1;
    }
    if (n > CA_MAX_CHANNELS) n = CA_MAX_CHANNELS;
    memcpy(a->last, counts, (size_t)n * sizeof(long long));
    a->count = n;
    a->last_at = now;
    a->has_last = 1;
    a->tail = busy ? CALL_TAIL_WINDOWS : (a->tail > 0 ? a->tail - 1 : 0);
    return a->tail > 0;
}

/* ---- HackRF: stage gains and their controller ---------------------------------------------------------------------- */

AG_EXPORT double hg_total_db(HgGains gains) { return (double)(gains.lna + gains.vga + (gains.amp ? 11 : 0)); }

AG_EXPORT HgGains hg_from_total(double total_db, int amp) {
    HgGains best = {0, 0, amp};
    int lna, found = 0, best_gap = 0;
    double analog_db = total_db - (amp ? 11 : 0);
    int analog;
    if (analog_db > 102) analog_db = 102;
    if (analog_db < 0) analog_db = 0;
    analog = (int)floor(analog_db / 2.0) * 2;   /* int(max(0, min(102, total - amp)) // 2) * 2 */
    for (lna = 0; lna <= 40; lna += 8) {
        const int vga = analog - lna, gap = lna > vga ? lna - vga : vga - lna;
        if (vga < 0 || vga > 62) continue;
        if (!found || gap < best_gap || (gap == best_gap && lna > best.lna)) {   /* min by (|lna - vga|, -lna): LNA on ties */
            best.lna = lna, best.vga = vga, best_gap = gap, found = 1;
        }
    }
    return best;
}

static int hg_equal(HgGains a, HgGains b) { return a.lna == b.lna && a.vga == b.vga && (a.amp != 0) == (b.amp != 0); }

static void hg_restore_clear(HgRestore *r) {
    r->has_saved = 0;
    r->calm = 0;
}

AG_EXPORT void hg_init(HgController *c, HgGains gains) {
    memset(c, 0, sizeof *c);
    c->decision = -1;
    hg_restore_clear(&c->restore);
    hg_reset(c, gains, 0);
}

AG_EXPORT void hg_reset(HgController *c, HgGains gains, int reset_cooldown) {
    c->gains = gains;
    c->quiet_windows = 0;
    if (reset_cooldown) {
        c->amp_cooldown = 0;
        hg_restore_clear(&c->restore);
    }
}

AG_EXPORT int hg_update(HgController *c, double rms_dbfs, double clipped_fraction, HgGains *out) {
    const HgGains gains = c->gains;
    HgGains next, restored = gains;
    int overloaded, have_restored = 0;
    if (!isfinite(rms_dbfs) || !isfinite(clipped_fraction) || clipped_fraction < 0 || clipped_fraction > 1) return 0;
    c->amp_cooldown = c->amp_cooldown > 0 ? c->amp_cooldown - 1 : 0;
    c->restore.block = c->restore.block > 0 ? c->restore.block - 1 : 0;   /* FastRestore.tick */
    c->restore.watch = c->restore.watch > 0 ? c->restore.watch - 1 : 0;
    overloaded = clipped_fraction >= OVERLOAD_CLIP_FRACTION;
    if (!overloaded && rms_dbfs <= OVERLOAD_RMS_DBFS && c->restore.has_saved) {   /* FastRestore.check */
        HgRestore *r = &c->restore;
        if (hg_total_db(gains) >= hg_total_db(r->saved)) hg_restore_clear(r);   /* the slow climb already got back */
        else {
            const double predicted = rms_dbfs + hg_total_db(r->saved) - hg_total_db(gains);
            if (r->block || clipped_fraction > 0 || predicted > FAST_RESTORE_MAX_DBFS) r->calm = 0;
            else if (++r->calm >= FAST_RESTORE_CALM_WINDOWS) {
                const HgGains saved = r->saved;
                hg_restore_clear(r);
                r->watch = RESTORE_FAIL_WINDOWS;
                restored.lna = saved.lna, restored.vga = saved.vga, restored.amp = saved.amp && c->amp_cooldown == 0;
                have_restored = !hg_equal(restored, gains);   /* nothing to change: let the normal rules use this window */
            }
        }
    }
    if (overloaded || rms_dbfs > OVERLOAD_RMS_DBFS) {
        c->quiet_windows = 0;
        if (c->restore.watch) c->restore.block = RESTORE_BLOCK_WINDOWS, c->restore.watch = 0;   /* FastRestore.on_overload */
        if (!c->restore.has_saved) c->restore.saved = gains, c->restore.has_saved = 1;
        c->restore.calm = 0;
        if (gains.amp) {
            next.lna = gains.lna, next.vga = gains.vga, next.amp = 0;
            c->amp_cooldown = 15;
            c->decision = 8;   /* amp_off */
        } else {
            next = hg_from_total(hg_total_db(gains) - (overloaded ? 8 : 4), 0);
            c->decision = overloaded ? 0 : 1;   /* clip / hot */
        }
    } else if (have_restored) {
        c->quiet_windows = 0;
        next = restored;
        c->decision = 4;   /* restore */
    } else if (rms_dbfs < QUIET_RMS_DBFS) {
        if (++c->quiet_windows < QUIET_WINDOWS) {
            c->decision = 3;   /* quiet_wait */
            return 0;
        }
        c->quiet_windows = 0;
        if (gains.lna + gains.vga < 102) {
            next = hg_from_total(hg_total_db(gains) + 2, gains.amp);
            c->decision = 2;   /* quiet */
        } else if (!gains.amp && c->amp_cooldown == 0) {
            next = gains;
            next.amp = 1;
            c->decision = 7;   /* amp_on */
        } else {
            c->decision = 6;   /* limit */
            return 0;
        }
    } else {
        c->quiet_windows = 0;
        c->decision = 5;   /* hold */
        return 0;
    }
    if (hg_equal(next, gains)) {
        c->decision = 6;   /* limit */
        return 0;
    }
    c->gains = next;
    *out = next;
    return 1;
}
