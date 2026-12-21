/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include <stdarg.h>
#include "watch_logic.h"

#include <ctype.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CALL_END_GAP_SEC 2.0
#define IDENTITY_WAIT_SEC 1.0

static int is_space(int c) { return c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\v' || c == '\f'; }

/* ---------------------------------------------------------------- text helpers */
static int put(char *out, int cap, int at, const char *format, ...) {
    va_list args;
    int n;
    if (at < 0) return at;
    va_start(args, format);
    n = vsnprintf(out + at, (size_t)(at < cap ? cap - at : 0), format, args);
    va_end(args);
    return (n < 0 || at + n >= cap) ? -1 : at + n;
}

/* printf("%.<digits>f", value) with the trailing zeros and the point stripped: "351.000000" -> "351" */
static void trimmed(double value, int digits, char *buf, int size) {
    int n;
    snprintf(buf, (size_t)size, "%.*f", digits, value);
    n = (int)strlen(buf);
    while (n > 0 && buf[n - 1] == '0') buf[--n] = 0;
    if (n > 0 && buf[n - 1] == '.') buf[--n] = 0;
}

static int cmp_int(const void *a, const void *b) { return (*(const int *)a > *(const int *)b) - (*(const int *)a < *(const int *)b); }
static int cmp_i64(const void *a, const void *b) { return (*(const int64_t *)a > *(const int64_t *)b) - (*(const int64_t *)a < *(const int64_t *)b); }

static int unique_i64(int64_t *v, int n) {
    int i, k = 0;
    qsort(v, (size_t)n, sizeof *v, cmp_i64);
    for (i = 0; i < n; ++i)
        if (!k || v[k - 1] != v[i]) v[k++] = v[i];
    return k;
}

/* --------------------------------------------------------------- target lists */
/* Python's float() for the plain decimal forms: [+-]digits[.digits][e[+-]digits] or [+-].digits... */
/* Python's float() accepts single underscores between digits ("1_0" is 10.0): copy without them, 0 when misplaced */
static int drop_underscores(const char *s, char *out, size_t size) {
    size_t n = 0, i;
    for (i = 0; s[i]; ++i) {
        if (s[i] == '_') {
            if (!(i > 0 && isdigit((unsigned char)s[i - 1]) && isdigit((unsigned char)s[i + 1]))) return 0;
            continue;
        }
        if (n + 1 >= size) return 0;
        out[n++] = s[i];
    }
    out[n] = 0;
    return 1;
}

static int parse_float(const char *original, double *value) {
    char plain[320];
    const char *s = plain, *p;
    if (!drop_underscores(original, plain, sizeof plain)) return 0;
    p = s;
    int digits = 0;
    if (*p == '+' || *p == '-') ++p;
    while (isdigit((unsigned char)*p)) ++p, ++digits;
    if (*p == '.') {
        ++p;
        while (isdigit((unsigned char)*p)) ++p, ++digits;
    }
    if (!digits) return 0;
    if (*p == 'e' || *p == 'E') {
        const char *q = p + 1;
        int exp_digits = 0;
        if (*q == '+' || *q == '-') ++q;
        while (isdigit((unsigned char)*q)) ++q, ++exp_digits;
        if (!exp_digits) return 0;
        p = q;
    }
    if (*p) return 0;
    *value = strtod(s, NULL);
    return isfinite(*value);
}

void wl_parse_targets(const char *text, int *slots, int slot_cap, int *slot_count, int64_t *hz, int hz_cap, int *hz_count) {
    const size_t length = strlen(text);
    char *norm = (char *)malloc(length + 1), *rest = (char *)malloc(length + 1), *token;
    size_t i, n = 0, r = 0;
    int ns = 0, nh = 0;
    for (i = 0; i < length;) {   /* "、" and "，" are commas */
        if ((unsigned char)text[i] == 0xE3 && (unsigned char)text[i + 1] == 0x80 && (unsigned char)text[i + 2] == 0x81) norm[n++] = ',', i += 3;
        else if ((unsigned char)text[i] == 0xEF && (unsigned char)text[i + 1] == 0xBC && (unsigned char)text[i + 2] == 0x8C) norm[n++] = ',', i += 3;
        else norm[n++] = text[i++];
    }
    norm[n] = 0;
    for (i = 0; i < n;) {   /* ch\.?\s*0*(\d+), case-insensitive; each match becomes one space in the rest */
        if ((norm[i] == 'c' || norm[i] == 'C') && (norm[i + 1] == 'h' || norm[i + 1] == 'H')) {
            size_t j = i + 2;
            if (norm[j] == '.') ++j;
            while (is_space((unsigned char)norm[j])) ++j;
            if (isdigit((unsigned char)norm[j])) {
                long long slot = 0;
                while (isdigit((unsigned char)norm[j])) {
                    slot = slot * 10 + (norm[j] - '0');
                    if (slot > 2000000000LL) slot = 2000000000LL;   /* far beyond any channel */
                    ++j;
                }
                if (ns < slot_cap) slots[ns++] = (int)slot;
                rest[r++] = ' ';
                i = j;
                continue;
            }
        }
        rest[r++] = norm[i++];
    }
    rest[r] = 0;
    for (i = 0; i < r; ++i)
        if (rest[i] == ' ') rest[i] = ',';
    for (token = rest; token;) {
        char *comma = strchr(token, ','), *start = token, *end;
        double value;
        if (comma) *comma = 0;
        while (is_space((unsigned char)*start)) ++start;
        end = start + strlen(start);
        while (end > start && is_space((unsigned char)end[-1])) *--end = 0;
        if (parse_float(start, &value)) {
            const double scaled = nearbyint(value >= 1e6 ? value : value * 1e6);
            if (scaled > 0 && scaled < 9e18 && nh < hz_cap) hz[nh++] = (int64_t)scaled;
        }
        token = comma ? comma + 1 : NULL;
    }
    qsort(slots, (size_t)ns, sizeof *slots, cmp_int);
    {
        int k = 0;
        for (i = 0; i < (size_t)ns; ++i)
            if (!k || slots[k - 1] != slots[i]) slots[k++] = slots[i];
        ns = k;
    }
    nh = unique_i64(hz, nh);
    *slot_count = ns;
    *hz_count = nh;
    free(norm);
    free(rest);
}

int wl_format_targets(const char *text, char *out, int cap) {
    int slots[256], ns, nh, i, at = 0, first = 1;
    int64_t hz[256];
    char number[48];
    wl_parse_targets(text, slots, 256, &ns, hz, 256, &nh);
    if (cap > 0) out[0] = 0;
    for (i = 0; i < ns; ++i, first = 0) at = put(out, cap, at, "%sCH%02d", first ? "" : ", ", slots[i]);
    for (i = 0; i < nh; ++i, first = 0) {
        trimmed((double)hz[i] / 1e6, 6, number, sizeof number);
        at = put(out, cap, at, "%s%s", first ? "" : ", ", number);
    }
    return at;
}

int wl_parse_user_codes(const char *text, int64_t *codes, int cap) {
    const size_t length = strlen(text);
    char *norm = (char *)malloc(length + 1), *token;
    size_t i, n = 0;
    int count = 0;
    for (i = 0; i < length;) {
        if ((unsigned char)text[i] == 0xE3 && (unsigned char)text[i + 1] == 0x80 && (unsigned char)text[i + 2] == 0x81) norm[n++] = ',', i += 3;
        else if ((unsigned char)text[i] == 0xEF && (unsigned char)text[i + 1] == 0xBC && (unsigned char)text[i + 2] == 0x8C) norm[n++] = ',', i += 3;
        else norm[n++] = text[i] == ' ' ? ',' : text[i], ++i;
    }
    norm[n] = 0;
    for (token = norm; token;) {
        char *comma = strchr(token, ','), *start = token, *end, *c;
        int digits;
        if (comma) *comma = 0;
        while (is_space((unsigned char)*start)) ++start;
        end = start + strlen(start);
        while (end > start && is_space((unsigned char)end[-1])) *--end = 0;
        digits = *start != 0;
        for (c = start; *c; ++c)
            if (!isdigit((unsigned char)*c)) digits = 0;
        if (digits && count < cap) {
            long long v = 0;
            for (c = start; *c; ++c) {
                v = v * 10 + (*c - '0');
                if (v > 9000000000000000000LL) v = 9000000000000000000LL;
            }
            codes[count++] = v;
        }
        token = comma ? comma + 1 : NULL;
    }
    free(norm);
    return unique_i64(codes, count);
}

int wl_summary_text(const int64_t *user_codes, int uc_count, const int *slots, const char *const *labels, int slot_count,
                    const int64_t *hz, int hz_count, char *out, int cap) {
    int at = 0, parts = 0, i;
    char number[48];
    if (cap > 0) out[0] = 0;
    if (uc_count) {
        at = put(out, cap, at, "%sUC ", parts++ ? " / " : "");
        for (i = 0; i < uc_count; ++i) at = put(out, cap, at, "%s%lld", i ? ", " : "", (long long)user_codes[i]);
    }
    if (slot_count) {
        at = put(out, cap, at, "%s", parts++ ? " / " : "");
        for (i = 0; i < slot_count; ++i) {
            if (i) at = put(out, cap, at, ", ");
            if (labels && labels[i] && labels[i][0]) at = put(out, cap, at, "%s", labels[i]);
            else at = put(out, cap, at, "CH%02d", slots[i]);
        }
    }
    if (hz_count) {
        at = put(out, cap, at, "%s", parts++ ? " / " : "");
        for (i = 0; i < hz_count; ++i) {
            trimmed((double)hz[i] / 1e6, 4, number, sizeof number);
            at = put(out, cap, at, "%s%s", i ? ", " : "", number);
        }
        at = put(out, cap, at, " MHz");
    }
    if (!parts) at = put(out, cap, at, "条件なし");
    return at;
}

int wl_warning_text(int on, int uc_count, int slot_count, int hz_count, char *out, int cap) {
    if (cap > 0) out[0] = 0;
    if (on && !(uc_count || slot_count || hz_count)) return put(out, cap, 0, "条件が空です。ユーザコードかチャンネルを選ぶまで記録しません。");
    return 0;
}

int wl_file_tag(int has_uc, int64_t user_code, int64_t frequency_hz, char *out, int cap) {
    int at = put(out, cap, 0, "trig");
    if (has_uc) at = put(out, cap, at, "_uc%lld", (long long)user_code);
    if (frequency_hz) at = put(out, cap, at, "_%.4fMHz", (double)frequency_hz / 1e6);
    return at;
}

/* ------------------------------------------------------------------ band patrol */
void wl_patrol_reset(PatrolState *s, double now) {
    s->arrived = now;
    s->last_active = 0;
    s->has_last_active = 0;
}

int wl_patrol_due(PatrolState *s, double now, int dwell_sec, int hold, int hang_sec, int max_stay_sec, int active) {
    double stay;
    if (active) {
        s->last_active = now;
        s->has_last_active = 1;
    }
    stay = now - s->arrived;
    if (stay < dwell_sec) return 0;
    if (max_stay_sec && stay >= (max_stay_sec > dwell_sec ? max_stay_sec : dwell_sec)) return 1;
    if (hold && s->has_last_active && now - s->last_active < hang_sec) return 0;
    return 1;
}

/* ---------------------------------------------------------------- call notifier */
typedef struct { int present, done; double started, last_open; } WlCall;
typedef struct { int used, channel, kind; char csm[WL_TEXT]; int64_t user_code; double at; } WlRecent;
struct WlNotifier {
    WlCall calls[WL_CHANNELS];
    WlRecent recent[WL_RECENT];
};

WlNotifier *wl_notifier_new(void) { return (WlNotifier *)calloc(1, sizeof(WlNotifier)); }
void wl_notifier_free(WlNotifier *n) { free(n); }
void wl_notifier_clear_calls(WlNotifier *n) { memset(n->calls, 0, sizeof n->calls); }

static int in_i64(const int64_t *list, int count, int64_t value) {
    int i;
    for (i = 0; i < count; ++i)
        if (list[i] == value) return 1;
    return 0;
}

static WlRecent *find_recent(WlNotifier *n, int channel, int kind, const char *csm, int64_t user_code) {
    int i;
    for (i = 0; i < WL_RECENT; ++i) {
        WlRecent *r = &n->recent[i];
        if (r->used && r->channel == channel && r->kind == kind &&
            (kind == 1 ? !strcmp(r->csm, csm) : kind == 2 ? r->user_code == user_code : 1))
            return r;
    }
    return NULL;
}

int wl_notifier_update(WlNotifier *n, const WlView *views, int view_count, const int64_t *freqs, int freq_count,
                       const int64_t *codes, int code_count, const char *const *csms, int csm_count, double now,
                       double cooldown, WlNotice *out, int out_cap) {
    const int have_rules = freq_count || csm_count || code_count;
    int notices = 0, v, i;
    double horizon;
    for (v = 0; v < view_count; ++v) {
        const WlView *view = &views[v];
        WlCall *call;
        int reasons = 0, kind, caller_csm;
        WlRecent *recent;
        if (!view->open || view->channel_id < 0 || view->channel_id >= WL_CHANNELS) continue;
        call = &n->calls[view->channel_id];
        if (!call->present || now - call->last_open > CALL_END_GAP_SEC) {
            call->present = 1;
            call->done = 0;
            call->started = now;
        }
        call->last_open = now;
        if (call->done || !have_rules) continue;
        if (view->has_freq && in_i64(freqs, freq_count, view->freq_hz)) reasons |= 1;
        if (view->has_csm)
            for (i = 0; i < csm_count; ++i)
                if (!strcmp(csms[i], view->csm)) reasons |= 2;
        if (view->has_uc && in_i64(codes, code_count, view->user_code)) reasons |= 4;
        if (!reasons) continue;
        if (reasons == 1 && !view->has_csm && !view->has_uc && now - call->started < IDENTITY_WAIT_SEC) continue;
        call->done = 1;
        caller_csm = view->has_csm;
        kind = caller_csm ? 1 : view->has_uc ? 2 : 0;
        recent = find_recent(n, view->channel_id, kind, view->csm, view->user_code);
        if (cooldown != 0 && recent && now - recent->at < cooldown) continue;
        if (!recent) {
            for (i = 0; i < WL_RECENT; ++i)
                if (!n->recent[i].used) { recent = &n->recent[i]; break; }
            if (!recent) {   /* full: reuse the oldest */
                recent = &n->recent[0];
                for (i = 1; i < WL_RECENT; ++i)
                    if (n->recent[i].at < recent->at) recent = &n->recent[i];
            }
            recent->used = 1;
            recent->channel = view->channel_id;
            recent->kind = kind;
            snprintf(recent->csm, sizeof recent->csm, "%s", kind == 1 ? view->csm : "");
            recent->user_code = kind == 2 ? view->user_code : 0;
        }
        recent->at = now;
        if (notices < out_cap) {
            WlNotice *notice = &out[notices];
            memset(notice, 0, sizeof *notice);
            notice->channel_id = view->channel_id;
            notice->reasons = reasons;
            notice->has_csm = view->has_csm;
            snprintf(notice->csm, sizeof notice->csm, "%s", view->has_csm ? view->csm : "");
            notice->has_uc = view->has_uc;
            notice->user_code = view->user_code;
            notice->encrypted = view->call_stat_secret || view->audio_key_wait;
        }
        ++notices;
    }
    for (i = 0; i < WL_CHANNELS; ++i)
        if (n->calls[i].present && now - n->calls[i].last_open > CALL_END_GAP_SEC) n->calls[i].present = 0;
    horizon = cooldown > CALL_END_GAP_SEC ? cooldown : CALL_END_GAP_SEC;
    for (i = 0; i < WL_RECENT; ++i)
        if (n->recent[i].used && !(now - n->recent[i].at < horizon)) n->recent[i].used = 0;
    return notices < out_cap ? notices : out_cap;
}

/* --------------------------------------------------------------- health watcher */
void wl_health_reset(HealthState *s, double now) {
    memset(s, 0, sizeof *s);
    s->last_active = now;
}

int wl_health_update(HealthState *s, double now, int stall_on, int freq_hz, int quiet_minutes, int backend_stalled,
                     int has_freq_error, int freq_channels, double freq_estimate_hz, int active, int *keys,
                     char (*titles)[96], char (*bodies)[256], int cap) {
    int count = 0, has_residual = has_freq_error && freq_channels >= 2;
    const double residual = freq_estimate_hz;
#define ALERT(key, title, ...) do { if (count < cap) { keys[count] = (key); snprintf(titles[count], 96, "%s", (title)); \
        snprintf(bodies[count], 256, __VA_ARGS__); ++count; } } while (0)
    if (stall_on && backend_stalled && !s->stalled)
        ALERT(1, "RF受信が止まっています", "%s", "SDRからのデータが届いていません。USB接続を確かめ、戻らなければ受信を停止して開始し直してください。");
    else if (stall_on && s->stalled && !backend_stalled)
        ALERT(2, "RF受信が再開しました", "%s", "SDRからのデータが再び届いています。");
    s->stalled = backend_stalled;

    if (freq_hz > 0 && has_residual && fabs(residual) >= freq_hz) {
        if (!s->has_freq_since) {
            s->has_freq_since = 1;
            s->freq_since = now;
        }
        if (!s->freq_alerted && now - s->freq_since >= 120.0) {
            s->freq_alerted = 1;
            ALERT(3, "周波数のずれが大きくなっています",
                  "受信中の局から見て %+.0f Hz ずれています（%d局）。設定パネルの「周波数補正」で補正値を見直すか、自動補正をオンにしてください。",
                  residual, freq_channels);
        }
    } else if (!has_residual || fabs(residual) < freq_hz * 0.7 || freq_hz <= 0) {
        s->has_freq_since = 0;
        s->freq_alerted = 0;
    }

    if (active) {
        s->last_active = now;
        s->quiet_alerted = 0;
    } else if (quiet_minutes > 0 && !s->quiet_alerted && !backend_stalled && now - s->last_active >= quiet_minutes * 60) {
        s->quiet_alerted = 1;
        ALERT(4, "交信が途絶えています", "%d 分間、どの ch でも受信がありません。アンテナ・ケーブル・スケルチの設定を確かめてください。",
              quiet_minutes);
    }
#undef ALERT
    return count;
}
