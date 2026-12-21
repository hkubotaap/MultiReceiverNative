/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "settings_logic.h"

#include <ctype.h>
#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static const char DEFAULT_CLIENT[] = "127.0.0.1", DEFAULT_LISTEN[] = "0.0.0.0";

static int put(char *out, int cap, int at, const char *format, ...) {
    va_list args;
    int n;
    if (at < 0) return at;
    va_start(args, format);
    n = vsnprintf(out + at, (size_t)(at < cap ? cap - at : 0), format, args);
    va_end(args);
    return (n < 0 || at + n >= cap) ? -1 : at + n;
}

/* one argument + NUL */
static int arg(char *out, int cap, int at, const char *text) {
    const int n = (int)strlen(text);
    if (at < 0 || at + n + 1 > cap) return -1;
    memcpy(out + at, text, (size_t)n + 1);
    return at + n + 1;
}

static int lower_is(const char *text, const char *word) {
    for (; *text && *word; ++text, ++word)
        if (tolower((unsigned char)*text) != *word) return 0;
    return !*text && !*word;
}

/* get(name, default) followed by the bool rule: a bool as it is, anything else str(value).lower() in ("true", "1") */
static int read_flag(const SlRaw *r) {
    if (r->tag == 0) return 0;   /* None: str(None).lower() = "none" */
    if (r->tag == 1) return r->flag;
    return lower_is(r->text, "true") || lower_is(r->text, "1");
}

/* Python's int(str(value)): spaces around, one sign, digits with single underscores between; otherwise the default */
static int64_t read_int(const SlRaw *r, int64_t fallback) {
    const char *p = r->text;
    int64_t value = 0;
    int negative = 0, digits = 0, last_underscore = 0;
    if (r->tag == 0 || r->tag == 1) return fallback;   /* int("None"), int("True") raise */
    while (isspace((unsigned char)*p)) ++p;
    if (*p == '+' || *p == '-') negative = *p++ == '-';
    for (; isdigit((unsigned char)*p) || *p == '_'; ++p) {
        if (*p == '_') {
            if (!digits || last_underscore) return fallback;
            last_underscore = 1;
            continue;
        }
        last_underscore = 0;
        ++digits;
        if (value > 900000000000000000LL) return fallback;
        value = value * 10 + (*p - '0');
    }
    if (!digits || last_underscore) return fallback;
    while (isspace((unsigned char)*p)) ++p;
    return *p ? fallback : negative ? -value : value;
}

static void read_text(const SlRaw *r, const char *fallback, char *out, size_t size) {
    snprintf(out, size, "%s", r->tag == 0 ? fallback : r->text);   /* str(value if value is not None else default) */
}

void sl_rf_read(const SlRaw *raw, SlRf *out) {
    memset(out, 0, sizeof *out);
    read_text(&raw[0], "local", out->mode, sizeof out->mode);
    out->correct_iq = read_flag(&raw[1]);
    read_text(&raw[2], DEFAULT_CLIENT, out->client_host, sizeof out->client_host);
    read_text(&raw[3], DEFAULT_LISTEN, out->listen_host, sizeof out->listen_host);
    out->port = read_int(&raw[4], 9850);
    out->max_clients = read_int(&raw[5], 4);
    read_text(&raw[6], "cs16", out->iq_format, sizeof out->iq_format);
    read_text(&raw[7], "", out->token, sizeof out->token);
    if (strcmp(out->mode, "local") && strcmp(out->mode, "client") && strcmp(out->mode, "server")) snprintf(out->mode, sizeof out->mode, "local");
    if (strcmp(out->iq_format, "cs16") && strcmp(out->iq_format, "cs8") && strcmp(out->iq_format, "cf32") &&
        strcmp(out->iq_format, "frames"))
        snprintf(out->iq_format, sizeof out->iq_format, "cs16");
}

/* the code point at *p (UTF-8) and its length */
static unsigned code_point(const unsigned char *p, int *length) {
    if (p[0] < 0x80) return *length = 1, p[0];
    if ((p[0] & 0xE0) == 0xC0 && p[1]) return *length = 2, ((p[0] & 0x1Fu) << 6) | (p[1] & 0x3Fu);
    if ((p[0] & 0xF0) == 0xE0 && p[1] && p[2]) return *length = 3, ((p[0] & 0x0Fu) << 12) | ((p[1] & 0x3Fu) << 6) | (p[2] & 0x3Fu);
    return *length = 1, p[0];
}

/* str.isspace() for one code point */
static int is_space_cp(unsigned c) {
    return (c >= 0x09 && c <= 0x0D) || (c >= 0x1C && c <= 0x20) || c == 0x85 || c == 0xA0 || c == 0x1680 ||
           (c >= 0x2000 && c <= 0x200A) || c == 0x2028 || c == 0x2029 || c == 0x202F || c == 0x205F || c == 0x3000;
}

int sl_rf_hint(const char *mode, const char *iq_format, char *out, int cap) {
    if (cap > 0) out[0] = 0;
    if (!strcmp(mode, "server")) {
        if (!strcmp(iq_format, "frames"))
            return put(out, cap, 0, "プロファイルの無線機で受信し、このPCで全chを復調して同期済みフレームだけを配信します。"
                       "通話中のchだけを送るため転送量は通常数KB/sです。スケルチはこのPCで設定します。"
                       "97chの復調に約1.5コア（高速チャネル処理を使うと約0.4コア）のCPUを使います。音声再生はクライアントで行います。");
        return put(out, cap, 0, "プロファイルの無線機でIQを配信します。このPCではch解析・音声再生を行いません。97chでは1クライアントあたり約%.1f Mbpsです。",
                   !strcmp(iq_format, "cs16") ? 25.6 : !strcmp(iq_format, "cs8") ? 12.8 : 51.2);
    }
    if (!strcmp(mode, "client"))
        return put(out, cap, 0, "無線機は開かず、サーバのIQまたは復調済みフレームを受信して、このPCで解析・再生・録音します。"
                   "配信形式・周波数・ch構成はサーバから取得します。");
    return put(out, cap, 0, "このPCの無線機で受信・解析します。");
}

int sl_rf_host_tip(const char *mode, char *out, int cap) {
    if (cap > 0) out[0] = 0;
    return !strcmp(mode, "server")
               ? put(out, cap, 0, "接続を待ち受けるこのPCのアドレスです。0.0.0.0 ですべてのネットワークで待ち受けます。")
               : put(out, cap, 0, "接続先のRFデータ配信サーバのIPアドレスかホスト名です。");
}

/* host_of(values).strip() into buf */
static void stripped_host(const SlRf *values, char *buf, size_t size) {
    const char *host = !strcmp(values->mode, "server") ? values->listen_host : values->client_host;
    const unsigned char *start = (const unsigned char *)host, *last, *p;
    int length;
    while (*start) {
        const unsigned c = code_point(start, &length);
        if (!is_space_cp(c)) break;
        start += length;
    }
    last = start;
    for (p = start; *p; p += length) {
        const unsigned c = code_point(p, &length);
        if (!is_space_cp(c)) last = p + length;
    }
    snprintf(buf, size, "%.*s", (int)(last - start), (const char *)start);
}

int sl_rf_validate(const SlRf *values) {
    char host[256];
    const unsigned char *p;
    int length;
    if (!strcmp(values->mode, "local")) return 0;
    if (strlen(values->token) < 16) return 1;
    stripped_host(values, host, sizeof host);
    if (!host[0]) return 2;
    for (p = (const unsigned char *)host; *p; p += length)
        if (is_space_cp(code_point(p, &length))) return 2;
    return 0;
}

int sl_rf_start_arguments(const SlRf *values, const char *remote_profile, const char *squelch, char *out, int cap) {
    char host[256], number[32];
    int at = 0, count = 0;
    stripped_host(values, host, sizeof host);
#define ARG(text) do { at = arg(out, cap, at, (text)); if (at < 0) return -1; ++count; } while (0)
    if (!strcmp(values->mode, "client")) {
        ARG("--config"); ARG(remote_profile); ARG("--squelch"); ARG(squelch); ARG("--rf-remote"); ARG(host);
        ARG("--rf-port"); snprintf(number, sizeof number, "%lld", (long long)values->port); ARG(number);
    } else if (!strcmp(values->mode, "server")) {
        ARG("--rf-listen"); ARG(host); ARG("--rf-port"); snprintf(number, sizeof number, "%lld", (long long)values->port); ARG(number);
        ARG("--rf-max-clients"); snprintf(number, sizeof number, "%lld", (long long)values->max_clients); ARG(number);
        ARG("--rf-iq-format"); ARG(values->iq_format);
    }
#undef ARG
    return count;
}

/* ------------------------------------------------------------------------------------------------ DQPSK */
void sl_dqpsk_read(const SlRaw *raw, SlDqpsk *out) {
    memset(out, 0, sizeof *out);
    out->enabled = read_flag(&raw[0]);
    read_text(&raw[1], "351.200", out->frequencies, sizeof out->frequencies);
    out->scan = read_flag(&raw[2]);
    read_text(&raw[3], "data/dqpsk", out->directory, sizeof out->directory);
    out->save_data = read_flag(&raw[4]);
    out->save_iq = read_flag(&raw[5]);
}

static int is_ws(int c) { return c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\v' || c == '\f'; }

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

static int float_token(const char *original, double *value) {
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
    return 1;
}

/* dqpsk_options.parse_frequencies: 1..8 distinct values in MHz, finite and positive; 0 when the text is not usable */
static int frequencies_usable(const char *text) {
    char copy[320], *token, *comma;
    double seen[9];
    int count = 0, i;
    snprintf(copy, sizeof copy, "%s", text);
    for (token = copy; token;) {
        char *start = token, *end;
        double value;
        comma = strchr(token, ',');
        if (comma) *comma = 0;
        while (is_ws((unsigned char)*start)) ++start;
        end = start + strlen(start);
        while (end > start && is_ws((unsigned char)end[-1])) *--end = 0;
        if (*start) {
            if (!float_token(start, &value)) return 0;   /* a non-number raises in Python (a different message) */
            value *= 1e6;
            if (!isfinite(value) || value <= 0) return 0;
            for (i = 0; i < count; ++i)
                if (seen[i] == value) break;
            if (i == count) {
                if (count == 8) return 0;
                seen[count++] = value;
            }
        }
        token = comma ? comma + 1 : NULL;
    }
    return count >= 1;
}

int sl_dqpsk_backend_args(const SlDqpsk *values, char *out, int cap) {
    char fixed[320];
    const char *start = values->frequencies, *end;
    int at = 0, count = 0;
    if (!values->enabled) return 0;
    while (is_ws((unsigned char)*start)) ++start;
    end = start + strlen(start);
    while (end > start && is_ws((unsigned char)end[-1])) --end;
    snprintf(fixed, sizeof fixed, "%.*s", (int)(end - start), start);
    if ((fixed[0] || !values->scan) && !frequencies_usable(values->frequencies)) return -1;
#define ARG(text) do { at = arg(out, cap, at, (text)); if (at < 0) return -2; ++count; } while (0)
    ARG("--dqpsk-rtcm"); ARG("--dqpsk-frequencies"); ARG(fixed); ARG("--dqpsk-dir"); ARG(values->directory);
    if (values->scan) ARG("--dqpsk-scan");
    if (!values->save_data) ARG("--dqpsk-no-save");
    else if (!values->save_iq) ARG("--dqpsk-no-iq");
#undef ARG
    return count;
}

/* ------------------------------------------------------------------------------------------- DqpskActivity */
#define ACT_MAX 128
#define HOLD_SEC 0.5
#define MAX_HOLD_SEC 3.0
typedef struct { int used; int64_t frequency, counted; int has_until; double until; } ActEntry;
struct SlActivity { ActEntry entries[ACT_MAX]; };

SlActivity *sl_activity_new(void) { return (SlActivity *)calloc(1, sizeof(SlActivity)); }
void sl_activity_free(SlActivity *a) { free(a); }
void sl_activity_clear(SlActivity *a) { memset(a->entries, 0, sizeof a->entries); }

void sl_activity_update(SlActivity *a, const int64_t *frequencies, const int64_t *bursts, const double *seconds, int count,
                        double now, int *on_air) {
    int i, k;
    for (i = 0; i < count; ++i) {
        ActEntry *e = NULL;
        for (k = 0; k < ACT_MAX; ++k)
            if (a->entries[k].used && a->entries[k].frequency == frequencies[i]) { e = &a->entries[k]; break; }
        if (!e) {
            for (k = 0; k < ACT_MAX; ++k)
                if (!a->entries[k].used) { e = &a->entries[k]; break; }
            if (!e) e = &a->entries[0];
            memset(e, 0, sizeof *e);
            e->used = 1;
            e->frequency = frequencies[i];
            e->counted = bursts[i];
        }
        if (bursts[i] > e->counted) {   /* a restarted count (a new backend) is not a burst */
            const double hold = seconds[i] < HOLD_SEC ? HOLD_SEC : seconds[i];
            e->has_until = 1;
            e->until = now + (hold < MAX_HOLD_SEC ? hold : MAX_HOLD_SEC);
        }
        e->counted = bursts[i];
        on_air[i] = e->has_until && now <= e->until;
    }
}
