/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#define _CRT_SECURE_NO_WARNINGS
#include "permit_rules.h"

#include <ctype.h>
#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <windows.h>
#endif

#include "key_store.h"
#include "settings_text.h"

/* ------------------------------------------------------------------------------------------ text helpers */
static int put(char *out, int cap, int at, const char *format, ...) {
    va_list args;
    int n;
    if (at < 0) return at;
    va_start(args, format);
    n = vsnprintf(out + at, (size_t)(at < cap ? cap - at : 0), format, args);
    va_end(args);
    return (n < 0 || at + n >= cap) ? -1 : at + n;
}

/* str.strip() of text[0..length) copied into out (NUL-terminated) */
static size_t stripped(const char *text, size_t length, char *out, size_t cap) {
    size_t first, last, n;
    t98_strip(text, length, &first, &last);
    n = last - first;
    if (n >= cap) n = cap - 1;
    memcpy(out, text + first, n);
    out[n] = 0;
    return n;
}

static void upper_ascii(char *s) {
    for (; *s; ++s)
        if (*s >= 'a' && *s <= 'z') *s = (char)(*s - 32);
}

static int starts(const char *s, const char *prefix) { return !strncmp(s, prefix, strlen(prefix)); }

/* the next token of text split on the separators (",", "/", "、", "，", and white space when with_space), each stripped;
 * returns the position after it, or NULL at the end. Empty tokens are skipped by the caller. */
static int is_separator(const char *p, size_t length, int with_space, size_t *width) {
    if (*p == ',' || *p == '/') return *width = 1, 1;
    if (starts(p, "\xE3\x80\x81") || starts(p, "\xEF\xBC\x8C")) return *width = 3, 1;
    if (with_space) {
        const size_t w = t98_space_at(p, length, 0);
        if (w) return *width = w, 1;
    }
    return 0;
}

typedef struct { char text[PR_TEXT]; } Token;

/* up to max tokens, skipping empty ones and "*", "-", "任意" (_split) */
static int split_tokens(const char *text, int with_space, Token *tokens, int max) {
    const size_t length = strlen(text);
    size_t i = 0, start = 0;
    int count = 0;
    for (;;) {
        size_t width = 0;
        const int end = i >= length;
        if (end || is_separator(text + i, length - i, with_space, &width)) {
            char piece[PR_TEXT];
            stripped(text + start, i - start, piece, sizeof piece);
            if (piece[0] && strcmp(piece, "*") && strcmp(piece, "-") && strcmp(piece, "任意") && count < max)
                snprintf(tokens[count++].text, sizeof tokens[0].text, "%s", piece);
            if (end) break;
            i += width;
            start = i;
        } else {
            ++i;
        }
    }
    return count;
}

/* Python's float() for plain decimal text (with single underscores between digits) */
static int parse_number(const char *original, double *value) {
    char plain[160];
    const char *p;
    size_t n = 0, i;
    int digits = 0;
    for (i = 0; original[i]; ++i) {
        if (original[i] == '_') {
            if (!(i > 0 && isdigit((unsigned char)original[i - 1]) && isdigit((unsigned char)original[i + 1]))) return 0;
            continue;
        }
        if (n + 1 >= sizeof plain) return 0;
        plain[n++] = original[i];
    }
    plain[n] = 0;
    p = plain;
    if (*p == '+' || *p == '-') ++p;
    while (isdigit((unsigned char)*p)) ++p, ++digits;
    if (*p == '.') {
        ++p;
        while (isdigit((unsigned char)*p)) ++p, ++digits;
    }
    if (!digits) return 0;
    if (*p == 'e' || *p == 'E') {
        const char *q = p + 1;
        int e = 0;
        if (*q == '+' || *q == '-') ++q;
        while (isdigit((unsigned char)*q)) ++q, ++e;
        if (!e) return 0;
        p = q;
    }
    if (*p) return 0;
    *value = strtod(plain, NULL);
    return isfinite(*value);
}

/* --------------------------------------------------------------------------------------------- channel_key */
int pr_channel_key(const char *original, PrChannel *out) {
    char text[PR_TEXT], clean[PR_TEXT];
    size_t n = 0, i, length;
    memset(out, 0, sizeof *out);
    stripped(original, strlen(original), text, sizeof text);
    upper_ascii(text);
    length = strlen(text);
    for (i = 0, n = 0; i < length;) {   /* replace("　", "") */
        if (starts(text + i, "\xE3\x80\x80")) i += 3;
        else clean[n++] = text[i++];
    }
    clean[n] = 0;
    if (!clean[0]) return 0;
    if (strchr(clean, '.')) {
        char number[PR_TEXT];
        double value;
        size_t k = 0;
        for (i = 0; clean[i];) {   /* replace("MHZ", "") */
            if (starts(clean + i, "MHZ")) i += 3;
            else number[k++] = clean[i++];
        }
        number[k] = 0;
        {
            char trimmed[PR_TEXT];
            stripped(number, strlen(number), trimmed, sizeof trimmed);
            if (!parse_number(trimmed, &value)) return 0;
        }
        value = nearbyint(value * 1e6);
        if (fabs(value) > 9e18) return 0;
        out->is_hz = 1;
        out->hz = (int64_t)value;
        return 1;
    }
    {   /* re.sub(r"\s+|（.*?）|\(.*?\)", "", text) */
        char cleaned[PR_TEXT];
        size_t m = 0, len = strlen(clean);
        for (i = 0; i < len;) {
            const size_t w = t98_space_at(clean, len, i);
            if (w) { i += w; continue; }
            if (starts(clean + i, "\xEF\xBC\x88")) {   /* （ ... ） */
                const char *close = strstr(clean + i + 3, "\xEF\xBC\x89");
                const char *newline = strchr(clean + i + 3, '\n');
                if (close && (!newline || newline > close)) { i = (size_t)(close - clean) + 3; continue; }
            }
            if (clean[i] == '(') {
                const char *close = strchr(clean + i + 1, ')');
                const char *newline = strchr(clean + i + 1, '\n');
                if (close && (!newline || newline > close)) { i = (size_t)(close - clean) + 1; continue; }
            }
            cleaned[m++] = clean[i++];
        }
        cleaned[m] = 0;
        len = m;
        {   /* (.*?)CH?0*(\d+) and then (.*?)0*(\d+), both full matches */
            size_t p, split = len;
            const char *digits = NULL;
            int matched = 0;
            for (p = 0; p < len && !matched; ++p) {
                const char *s;
                if (cleaned[p] != 'C') continue;
                s = cleaned + p + 1;
                if (*s == 'H') ++s;
                if (isdigit((unsigned char)*s)) {
                    const char *t = s;
                    while (isdigit((unsigned char)*t)) ++t;
                    if (!*t) { matched = 1; split = p; digits = s; }
                }
            }
            if (!matched) {
                size_t q = len;
                while (q > 0 && isdigit((unsigned char)cleaned[q - 1])) --q;
                if (q < len) { matched = 1; split = q; digits = cleaned + q; }
            }
            if (!matched) {
                out->is_hz = 0;
                snprintf(out->text, sizeof out->text, "%s", cleaned);
                return 1;
            }
            {
                char number[PR_TEXT];
                snprintf(number, sizeof number, "%s", digits);   /* the digits start where the prefix ends: copy first */
                digits = number;
                while (digits[0] == '0' && digits[1]) ++digits;   /* int(): no leading zeros */
                cleaned[split] = 0;
                if (!strcmp(cleaned, "CH")) cleaned[0] = 0;
                snprintf(out->text, sizeof out->text, "%s%s", cleaned, digits);
            }
            return 1;
        }
    }
}

/* ------------------------------------------------------------------------------------------------- parse */
static int cmp_channel(const void *a, const void *b) {
    const PrChannel *x = (const PrChannel *)a, *y = (const PrChannel *)b;
    if (x->is_hz != y->is_hz) return x->is_hz - y->is_hz;
    if (x->is_hz) return (x->hz > y->hz) - (x->hz < y->hz);
    return strcmp(x->text, y->text);
}
static int cmp_key(const void *a, const void *b) { return (*(const int32_t *)a > *(const int32_t *)b) - (*(const int32_t *)a < *(const int32_t *)b); }

static int fail(char *error, int cap, const char *format, const char *a) {
    if (cap > 0) snprintf(error, (size_t)cap, format, a ? a : "");
    return 1;
}

int pr_parse(const char *csm_in, const char *uc, const char *key, const char *ch, const char *secret, const char *note_in,
             const char *registered_in, PrRule *out, char *error, int cap) {
    static Token tokens[256];
    char secret_text[64], registered[64];
    int count, i, k;
    memset(out, 0, sizeof *out);
    out->secret = -1;
    stripped(csm_in, strlen(csm_in), out->csm, sizeof out->csm);
    if (!out->csm[0]) return fail(error, cap, "CSMが空です", NULL);

    count = split_tokens(ch, 0, tokens, 256);   /* channels: "," "/" "、" "，" only, so "3R CH15" keeps its space */
    for (i = 0; i < count; ++i) {
        PrChannel channel;
        if (pr_channel_key(tokens[i].text, &channel)) {
            int dup = 0;
            for (k = 0; k < out->channel_count; ++k)
                if (!cmp_channel(&out->channels[k], &channel)) dup = 1;
            if (!dup && out->channel_count < PR_CHANNELS) out->channels[out->channel_count++] = channel;
        }
    }
    qsort(out->channels, (size_t)out->channel_count, sizeof out->channels[0], cmp_channel);

    stripped(secret, strlen(secret), secret_text, sizeof secret_text);
    upper_ascii(secret_text);
    if (!secret_text[0] || !strcmp(secret_text, "*") || !strcmp(secret_text, "-") || !strcmp(secret_text, "任意")) out->secret = -1;
    else if (!strcmp(secret_text, "ON") || !strcmp(secret_text, "1") || !strcmp(secret_text, "秘話")) out->secret = 1;
    else if (!strcmp(secret_text, "OFF") || !strcmp(secret_text, "0") || !strcmp(secret_text, "平文")) out->secret = 0;
    else return fail(error, cap, "秘話「%s」は ON / OFF / 空欄 で指定してください", secret);

    stripped(registered_in, strlen(registered_in), registered, sizeof registered);
    if (registered[0]) {
        int ok = strlen(registered) == 10;
        for (i = 0; ok && i < 10; ++i)
            ok = (i == 4 || i == 7) ? registered[i] == '-' : isdigit((unsigned char)registered[i]) != 0;
        if (!ok) return fail(error, cap, "登録日「%s」は YYYY-MM-DD で指定してください", registered);
    }
    snprintf(out->registered, sizeof out->registered, "%s", registered);

    count = split_tokens(key, 1, tokens, 256);
    for (i = 0; i < count; ++i) {
        int32_t value = 0;
        const int code = t98_key_parse(tokens[i].text, strlen(tokens[i].text), 0, &value);
        int dup = 0;
        if (code == T98_KEY_INVALID) return fail(error, cap, "%s", T98_KEY_INVALID_TEXT);
        if (code == T98_KEY_RANGE) return fail(error, cap, "%s", T98_KEY_RANGE_TEXT);
        if (code != T98_KEY_OK) return fail(error, cap, "%s", T98_KEY_SYNTAX_TEXT);
        for (k = 0; k < out->key_count; ++k)
            if (out->keys[k] == value) dup = 1;
        if (!dup && out->key_count < PR_KEYS) out->keys[out->key_count++] = value;
    }
    qsort(out->keys, (size_t)out->key_count, sizeof out->keys[0], cmp_key);

    count = split_tokens(uc, 1, tokens, 256);
    for (i = 0; i < count; ++i) {
        const char *t = tokens[i].text, *c;
        long long value = 0;
        int digits = *t != 0;
        for (c = t; *c; ++c)
            if (!isdigit((unsigned char)*c)) digits = 0;
        if (digits)
            for (c = t; *c && value <= 100000; ++c) value = value * 10 + (*c - '0');
        if (!digits || value > 511) {
            char message[PR_TEXT + 64];
            snprintf(message, sizeof message, "UC「%s」は0〜511の数字で指定してください", t);
            if (cap > 0) snprintf(error, (size_t)cap, "%s", message);
            return 1;
        }
        out->uc[value >> 3] |= (uint8_t)(1u << (value & 7));
        out->has_uc = 1;
    }
    stripped(note_in ? note_in : "", strlen(note_in ? note_in : ""), out->note, sizeof out->note);
    return 0;
}

/* ------------------------------------------------------------------------------------------------- cells */
static int cmp_text(const void *a, const void *b) { return strcmp((const char *)a, (const char *)b); }

int pr_cells(const PrRule *rule, char *out, int cap) {
    int at = 0, i, n;
    char list[512][8];
    char text[64];
    at = put(out, cap, at, "%s", rule->csm);
    if (at >= 0 && at < cap) out[at++] = 0; else return -1;
    /* user codes sorted as strings */
    for (i = 0, n = 0; i < 512; ++i)
        if (rule->uc[i >> 3] & (1u << (i & 7))) snprintf(list[n++], 8, "%d", i);
    qsort(list, (size_t)n, 8, cmp_text);
    for (i = 0; i < n; ++i) at = put(out, cap, at, "%s%s", i ? "," : "", list[i]);
    if (at < 0 || at >= cap) return -1;
    out[at++] = 0;
    for (i = 0; i < rule->key_count; ++i) {
        t98_key_format(rule->keys[i], text);
        at = put(out, cap, at, "%s%s", i ? "," : "", text);
    }
    if (at < 0 || at >= cap) return -1;
    out[at++] = 0;
    {   /* channels: text forms sorted as strings */
        char forms[PR_CHANNELS][48];
        for (i = 0; i < rule->channel_count; ++i) {
            if (rule->channels[i].is_hz) snprintf(forms[i], 48, "%.5f", (double)rule->channels[i].hz / 1e6);
            else snprintf(forms[i], 48, "%s", rule->channels[i].text);
        }
        qsort(forms, (size_t)rule->channel_count, 48, cmp_text);
        for (i = 0; i < rule->channel_count; ++i) at = put(out, cap, at, "%s%s", i ? "," : "", forms[i]);
    }
    if (at < 0 || at >= cap) return -1;
    out[at++] = 0;
    at = put(out, cap, at, "%s", rule->secret < 0 ? "" : rule->secret ? "ON" : "OFF");
    if (at < 0 || at >= cap) return -1;
    out[at++] = 0;
    at = put(out, cap, at, "%s", rule->note);
    if (at < 0 || at >= cap) return -1;
    out[at++] = 0;
    return at;
}

int pr_equal(const PrRule *a, const PrRule *b) {
    int i;
    if (strcmp(a->csm, b->csm) || a->has_uc != b->has_uc || memcmp(a->uc, b->uc, sizeof a->uc) || a->key_count != b->key_count ||
        a->channel_count != b->channel_count || a->secret != b->secret || strcmp(a->note, b->note))
        return 0;
    for (i = 0; i < a->key_count; ++i)
        if (a->keys[i] != b->keys[i]) return 0;
    for (i = 0; i < a->channel_count; ++i)
        if (cmp_channel(&a->channels[i], &b->channels[i])) return 0;
    return 1;
}

/* ---------------------------------------------------------------------------------------------- evaluate */
typedef struct { const char *name; int unknown; } Reason;

int pr_evaluate(const PrCall *call, const PrRule *rules, int rule_count, char *reasons, int reasons_cap, int *reason_count,
                char *note, int note_cap) {
    int best_wrong = 1 << 30, best_unknown = 1 << 30, best = -1, r, at = 0;
    char wrong_names[3][48], unknown_names[3][64];
    int wrong_n = 0, unknown_n = 0, best_wn = 0, best_un = 0;
    char best_w[3][48], best_u[3][64];
    *reason_count = 0;
    if (note_cap > 0) note[0] = 0;
    if (reasons_cap > 0) reasons[0] = 0;
    if (!call->has_csm) return call->ended ? PR_NO_CSM : PR_PENDING;
    if (rule_count <= 0) {
        at = put(reasons, reasons_cap, 0, "許可リストにないCSM");
        if (at >= 0 && at < reasons_cap) reasons[at] = 0;
        *reason_count = 1;
        return PR_UNREGISTERED;
    }
    for (r = 0; r < rule_count; ++r) {
        const PrRule *rule = &rules[r];
        int i;
        wrong_n = unknown_n = 0;
        if (!call->data) {
            if (rule->has_uc) {   /* UC */
                if (!call->has_uc) snprintf(unknown_names[unknown_n++], 64, "UC");
                else if (!(call->user_code >= 0 && call->user_code < 512 && (rule->uc[call->user_code >> 3] & (1u << (call->user_code & 7)))))
                    snprintf(wrong_names[wrong_n++], 48, "UC");
            }
            if (rule->secret >= 0) {   /* 秘話ON/OFF */
                if (call->encrypted < 0) snprintf(unknown_names[unknown_n++], 64, "秘話ON/OFF");
                else if (call->encrypted != rule->secret) snprintf(wrong_names[wrong_n++], 48, "秘話ON/OFF");
            }
        }
        if (call->encrypted == 1 && rule->key_count) {   /* 秘話番号 */
            if (!call->has_key) snprintf(unknown_names[unknown_n++], 64, "秘話番号");
            else {
                int found = 0;
                for (i = 0; i < rule->key_count; ++i)
                    if (rule->keys[i] == call->key) found = 1;
                if (!found) {
                    if (call->key_estimated) snprintf(unknown_names[unknown_n++], 64, "秘話番号(推定鍵と不一致)");
                    else snprintf(wrong_names[wrong_n++], 48, "秘話番号");
                }
            }
        }
        if (rule->channel_count) {   /* ch is judged first in Python's list, so it comes first */
            int meet = 0, a, b;
            for (a = 0; a < rule->channel_count; ++a)
                for (b = 0; b < call->channel_count; ++b)
                    if (!cmp_channel(&rule->channels[a], &call->channels[b])) meet = 1;
            if (!meet) {   /* insert at the front: Python builds wrong = ["ch"] first */
                int j;
                for (j = wrong_n; j > 0; --j) memcpy(wrong_names[j], wrong_names[j - 1], 48);
                snprintf(wrong_names[0], 48, "ch");
                ++wrong_n;
            }
        }
        if (best < 0 || wrong_n < best_wrong || (wrong_n == best_wrong && unknown_n < best_unknown)) {
            best = r;
            best_wrong = wrong_n;
            best_unknown = unknown_n;
            best_wn = wrong_n;
            best_un = unknown_n;
            memcpy(best_w, wrong_names, sizeof best_w);
            memcpy(best_u, unknown_names, sizeof best_u);
        }
    }
    snprintf(note, (size_t)note_cap, "%s", rules[best].note);
    if (best_wn) {
        int i;
        for (i = 0; i < best_wn; ++i) {
            at = put(reasons, reasons_cap, at, "%s不一致", best_w[i]);
            if (at < 0 || at >= reasons_cap) return PR_VIOLATION;
            reasons[at++] = 0;
        }
        *reason_count = best_wn;
        return PR_VIOLATION;
    }
    if (best_un) {
        int i;
        for (i = 0; i < best_un; ++i) {
            at = put(reasons, reasons_cap, at, "%s未確定", best_u[i]);
            if (at < 0 || at >= reasons_cap) return call->ended ? PR_UNVERIFIED : PR_PENDING;
            reasons[at++] = 0;
        }
        *reason_count = best_un;
        return call->ended ? PR_UNVERIFIED : PR_PENDING;
    }
    return PR_OK;
}

/* ---------------------------------------------------------------------------------------------- CSV I/O */
#ifdef _WIN32
static FILE *open_path(const char *path, const char *mode) {
    wchar_t wide[1024], wmode[8];
    MultiByteToWideChar(CP_UTF8, 0, path, -1, wide, 1024);
    MultiByteToWideChar(CP_UTF8, 0, mode, -1, wmode, 8);
    return _wfopen(wide, wmode);
}
#else
static FILE *open_path(const char *path, const char *mode) { return fopen(path, mode); }
#endif

/* the records of csv text: each a list of fields (NUL-separated), up to 8 fields of PR_TEXT */
#define CSV_FIELDS 8
typedef struct { int count; char field[CSV_FIELDS][PR_TEXT]; } CsvRow;

/* parses one record starting at *pos; returns 0 at the end */
static int csv_record(const char *text, size_t length, size_t *pos, CsvRow *row) {
    size_t i = *pos;
    int in_quotes = 0, started = 0;
    char *field;
    size_t n = 0;
    if (i >= length) return 0;
    memset(row, 0, sizeof *row);
    row->count = 1;
    field = row->field[0];
    for (; i < length; ++i) {
        const char c = text[i];
        started = 1;
        if (in_quotes) {
            if (c == '"') {
                if (i + 1 < length && text[i + 1] == '"') { if (n + 1 < PR_TEXT) field[n++] = '"'; ++i; }
                else in_quotes = 0;
            } else if (n + 1 < PR_TEXT) field[n++] = c;
        } else if (c == '"' && n == 0) {
            in_quotes = 1;
        } else if (c == ',') {
            field[n] = 0;
            if (row->count < CSV_FIELDS) { field = row->field[row->count++]; n = 0; }
            else n = 0, field = row->field[CSV_FIELDS - 1];   /* extra columns overwrite the last: ignored by the lookup */
        } else if (c == '\r' || c == '\n') {
            if (c == '\r' && i + 1 < length && text[i + 1] == '\n') ++i;
            ++i;
            break;
        } else if (n + 1 < PR_TEXT) {
            field[n++] = c;
        }
    }
    field[n] = 0;
    (void)started;
    *pos = i;
    return 1;
}

static int is_blank_or_comment(const char *line, size_t length) {
    size_t first, last;
    t98_strip(line, length, &first, &last);
    if (first >= last) return 1;   /* blank */
    {   /* lstrip().startswith("#") */
        size_t at = 0, w;
        while ((w = t98_space_at(line, length, at)) != 0) at += w;
        return at < length && line[at] == '#';
    }
}

int pr_load(const char *path, PrRule *rules, int cap, char *errors, int errors_cap, int *error_count) {
    FILE *f = open_path(path, "rb");
    char *raw, *text;
    long size;
    size_t length = 0, i = 0, pos = 0;
    int count = 0, errs = 0, errs_at = 0, number = 1;
    static CsvRow header, row;
    int columns[7];
    static const char *names[7] = {"csm", "uc", "key", "ch", "secret", "note", "registered"};
    *error_count = 0;
    if (!f) return 0;   /* a missing file is no rules */
    fseek(f, 0, SEEK_END);
    size = ftell(f);
    fseek(f, 0, SEEK_SET);
    raw = (char *)malloc((size_t)size + 1);
    text = (char *)malloc((size_t)size + 1);
    if (!raw || !text || fread(raw, 1, (size_t)size, f) != (size_t)size) { fclose(f); free(raw); free(text); return -1; }
    fclose(f);
    raw[size] = 0;
    i = (size >= 3 && !memcmp(raw, "\xEF\xBB\xBF", 3)) ? 3 : 0;
    while (i < (size_t)size) {   /* keep the lines that are not blank or comments */
        size_t end = i;
        while (end < (size_t)size && raw[end] != '\n' && raw[end] != '\r') ++end;
        if (end < (size_t)size) end += (raw[end] == '\r' && end + 1 < (size_t)size && raw[end + 1] == '\n') ? 2 : 1;
        if (!is_blank_or_comment(raw + i, end - i)) {
            memcpy(text + length, raw + i, end - i);
            length += end - i;
        }
        i = end;
    }
    text[length] = 0;
    free(raw);
    if (!csv_record(text, length, &pos, &header)) { free(text); return 0; }
    {
        int k, c;
        for (k = 0; k < 7; ++k) {
            columns[k] = -1;
            for (c = 0; c < header.count; ++c)
                if (!strcmp(header.field[c], names[k])) columns[k] = c;   /* the last of equal names wins */
        }
    }
    while (csv_record(text, length, &pos, &row)) {
        char cell[7][PR_TEXT];
        char message[PR_TEXT + 64];
        PrRule rule;
        int k;
        ++number;
        if (row.count == 1 && !row.field[0][0] && pos >= length) break;   /* an empty trailing record */
        for (k = 0; k < 7; ++k) snprintf(cell[k], PR_TEXT, "%s", columns[k] >= 0 && columns[k] < row.count ? row.field[columns[k]] : "");
        if (pr_parse(cell[0], cell[1], cell[2], cell[3], cell[4], cell[5], cell[6], &rule, message, (int)sizeof message) == 0) {
            if (count < cap) rules[count] = rule;
            ++count;
        } else {
            char line[PR_TEXT + 96];
            const int n = snprintf(line, sizeof line, "%d行目: %s", number, message);
            if (errs_at + n + 1 <= errors_cap) { memcpy(errors + errs_at, line, (size_t)n + 1); errs_at += n + 1; ++errs; }
        }
    }
    free(text);
    *error_count = errs;
    return count < cap ? count : cap;
}

static void csv_field(FILE *f, const char *text) {
    if (strpbrk(text, ",\"\r\n")) {
        const char *c;
        fputc('"', f);
        for (c = text; *c; ++c) {
            if (*c == '"') fputc('"', f);
            fputc(*c, f);
        }
        fputc('"', f);
    } else {
        fputs(text, f);
    }
}

int pr_save(const char *path, const PrRule *rules, int count) {
    char tmp[1100], parent[1100];
    FILE *f;
    int i, k;
    char cells[PR_TEXT * 7];
    const char *dot, *slash;
    snprintf(parent, sizeof parent, "%s", path);
    slash = strrchr(parent, '/') > strrchr(parent, '\\') ? strrchr(parent, '/') : strrchr(parent, '\\');
    if (slash) {
        parent[slash - parent] = 0;
#ifdef _WIN32
        {
            wchar_t wide[1100];
            wchar_t *p;
            MultiByteToWideChar(CP_UTF8, 0, parent, -1, wide, 1100);
            for (p = wide + 1; *p; ++p)
                if (*p == L'\\' || *p == L'/') { wchar_t keep = *p; *p = 0; CreateDirectoryW(wide, NULL); *p = keep; }
            CreateDirectoryW(wide, NULL);
        }
#endif
    }
    snprintf(tmp, sizeof tmp, "%s", path);   /* path.with_suffix(".tmp") */
    dot = strrchr(tmp, '.');
    if (dot && (!strchr(dot, '/') && !strchr(dot, '\\'))) snprintf(tmp + (dot - tmp), sizeof tmp - (size_t)(dot - tmp), ".tmp");
    else strncat(tmp, ".tmp", sizeof tmp - strlen(tmp) - 1);
    f = open_path(tmp, "wb");
    if (!f) return -1;
    fputs("\xEF\xBB\xBF", f);
    fputs("# 施設の無線機の利用許可 (CSMごとに複数行可)。空欄は任意、複数値は 12,13 のように区切る。\n", f);
    fputs("# ch は 3R15 のようなch名か MHz (351.29375)、secret は ON / OFF。\n", f);
    fputs("csm,uc,key,ch,secret,note,registered\r\n", f);
    for (i = 0; i < count; ++i) {
        const char *cell = cells;
        if (pr_cells(&rules[i], cells, sizeof cells) < 0) { fclose(f); return -1; }
        for (k = 0; k < 6; ++k) {
            if (k) fputc(',', f);
            csv_field(f, cell);
            cell += strlen(cell) + 1;
        }
        fputc(',', f);
        csv_field(f, rules[i].registered);
        fputs("\r\n", f);
    }
    if (fclose(f)) return -1;
#ifdef _WIN32
    {
        wchar_t from[1100], to[1100];
        MultiByteToWideChar(CP_UTF8, 0, tmp, -1, from, 1100);
        MultiByteToWideChar(CP_UTF8, 0, path, -1, to, 1100);
        if (!MoveFileExW(from, to, MOVEFILE_REPLACE_EXISTING)) return -1;
    }
#else
    if (rename(tmp, path)) return -1;
#endif
    return 0;
}
