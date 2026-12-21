/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* std_t98_multi_protocol_service.ProtocolEngine in C (see protocol_service.h). Comments name the Python code
 * each part follows; the reasons behind the rules are given there. */
#define _CRT_SECURE_NO_WARNINGS   /* fopen: the log file is opened and closed in place */
#include "protocol_service.h"

#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

int as_soft_block(const unsigned char* hard, const float* soft, unsigned char* out, int* errors);

#define FLAG_SOFT (1 << 3)
#define FLAG_FLYWHEEL (1 << 4)
#define FLAG_LOOKBACK (1 << 5)
#define FLAG_COMBINED (1 << 6)
#define FLAG_INVERTED (1 << 7)
#define FLAG_DUAL (1 << 8)

#define CHANNEL_CLOSE_TIMEOUT 0.5
#define DEBUG_REPORT_INTERVAL_SEC 1.0
#define DEBUG_ACTIVE_WINDOW_SEC 2.0
#define FLYWHEEL_LOG_INTERVAL_SEC 60.0
#define FLYWHEEL_CALL_WINDOW_SEC 2.0
#define SYNC_KEEP_NS 2000000000LL
#define SYNC_KEEP_MAX 8
#define CSM_USER_CHANGE_FRAMES 2
#define RALCWI_CALL_HOLD_SECONDS 1.0
#define RALCWI_HELD_MAX 25
#define VOICE_QUALITY_MAX 4096

enum { AUDIO_IDLE, AUDIO_SYNC, AUDIO_SENT, AUDIO_NO_CLIENT };
static const char* const AUDIO_TEXT[] = {"Idle", "Sync Burst", "Traffic->IPC", "Traffic (no client)"};

/* a received frame, decoded (_decode_frame_fields, decode_rich, decode_sacch_known) */
typedef struct {
    uint32_t sequence;
    long long monotonic_ns;
    int flags, missed;
    int8_t symbols[PC_FRAME_SYMBOLS];   /* as received (after the candidate choice) */
    uint8_t bits[PC_FRAME_BITS];        /* polarity normalized, dewhitened */
    double soft[PC_FRAME_BITS];
    int has_soft;
    PcRich rich;
    PcSacch sacch;
    int known_match;
} Frame;

typedef struct {   /* _sync_entry */
    long long ns;
    int parity_ok, m, crc_ok, errors, reserve_assumed, lookback, combined;
    char csm[16];
} SyncEntry;

typedef struct {
    double at;
    Frame frame;
} Held;

typedef struct {   /* ProtocolDebugStats */
    long long frames_received, rich_decode_failures, sync_bursts, traffic_bursts, voice_sent, voice_send_blocked,
        sacch_crc_ok, sacch_crc_fail, ralcwi_rejected;
    double last_frame_at;
} Debug;

typedef struct {   /* ChannelContext and the service's per-channel extras */
    int id, open, audio;
    int has_csm;
    char csm[16];
    int has_sacch, sacch_known;
    PcSacch sacch;
    double last_update;
    SyncEntry pending[SYNC_KEEP_MAX];
    int pending_count;
    int csm_user, csm_other_user, csm_other_count;   /* -1: None */
    PcKnownSacch known;
    int frame_inverted;
    int has_ok_at;
    double ralcwi_ok_at;
    Held* held;
    int held_count;
    Debug debug;
} Channel;

typedef struct {   /* FlywheelStats */
    long long probes, rich_ok, traffic, sacch_ok, sync_bursts, frames, frames_sacch_ok, foreign;
    int slot_probes[65536], slot_ok[65536];
    double call_at[65536];
    uint8_t has_call[65536];
    double next_log_at;
    char* path;
} Flywheel;

struct PcService {
    PcSendVoice send_voice;
    PcPublish publish;
    void* context;
    Channel** channels;    /* in the order they appeared (dict order) */
    int count, capacity;
    int index[65536];      /* channel id -> position + 1, 0 when not seen */
    PcVoiceGaps* gaps;
    uint32_t voice_burst_index;
    double next_debug_report_at;
    Flywheel flywheel;
    Frame scratch;         /* the frame being handled */
};

/* ---- JSON text as json.dumps(..., separators=(",", ":")) writes it ---------------------------------------- */

typedef struct {
    char* data;
    size_t size, capacity;
    int failed;
} Text;

static void put(Text* t, const char* s, size_t n) {
    if (t->failed) return;
    if (t->size + n + 1 > t->capacity) {
        size_t capacity = t->capacity ? t->capacity : 1024;
        char* grown;
        while (capacity < t->size + n + 1) capacity *= 2;
        if (!(grown = (char*)realloc(t->data, capacity))) {
            t->failed = 1;
            return;
        }
        t->data = grown;
        t->capacity = capacity;
    }
    memcpy(t->data + t->size, s, n);
    t->size += n;
    t->data[t->size] = 0;
}

static void puts_(Text* t, const char* s) { put(t, s, strlen(s)); }

static void putf(Text* t, const char* format, ...) {
    char buffer[256];
    va_list args;
    int n;
    va_start(args, format);
    n = vsnprintf(buffer, sizeof buffer, format, args);
    va_end(args);
    if (n < 0 || n >= (int)sizeof buffer) t->failed = 1;
    else put(t, buffer, (size_t)n);
}

static void put_string(Text* t, const char* s) {   /* ASCII text; escapes as json.dumps does */
    put(t, "\"", 1);
    for (; *s; ++s) {
        const unsigned char c = (unsigned char)*s;
        if (c == '"') puts_(t, "\\\"");
        else if (c == '\\') puts_(t, "\\\\");
        else if (c == '\n') puts_(t, "\\n");
        else if (c == '\r') puts_(t, "\\r");
        else if (c == '\t') puts_(t, "\\t");
        else if (c == '\b') puts_(t, "\\b");
        else if (c == '\f') puts_(t, "\\f");
        else if (c < 0x20 || c >= 0x7f) putf(t, "\\u%04x", c);
        else put(t, s, 1);
    }
    put(t, "\"", 1);
}

static void put_key(Text* t, const char* key, int first) {
    if (!first) put(t, ",", 1);
    put_string(t, key);
    put(t, ":", 1);
}

static void put_bool(Text* t, int value) { puts_(t, value ? "true" : "false"); }

static void put_hex(Text* t, const uint8_t* data, size_t n) {
    static const char digits[] = "0123456789abcdef";
    size_t i;
    put(t, "\"", 1);
    for (i = 0; i < n; ++i) {
        char pair[2] = {digits[data[i] >> 4], digits[data[i] & 15]};
        put(t, pair, 2);
    }
    put(t, "\"", 1);
}

static void put_bits_text(Text* t, const uint8_t* bits, int n) {
    char text[16];
    int i;
    for (i = 0; i < n; ++i) text[i] = (char)('0' + bits[i]);
    text[n] = 0;
    put_string(t, text);
}

/* the decode_sacch(_known) dict */
static void put_sacch(Text* t, const PcSacch* s, int known_match) {
    puts_(t, "{\"F\":");
    putf(t, "%d,\"Wr\":%d,\"MsgType\":%d,\"CallStat\":%d,\"UserCode\":%d,\"MakerCode\":%d,\"CRC_OK\":", s->f, s->wr,
         s->msg_type, s->call_stat, s->user_code, s->maker_code);
    put_bool(t, s->crc_ok);
    puts_(t, ",\"CRC_Recv\":");
    put_bits_text(t, s->crc_recv, 6);
    puts_(t, ",\"CRC_Calc\":");
    put_bits_text(t, s->crc_calc, 6);
    putf(t, ",\"BitErrors\":%d", s->bit_errors);
    if (known_match) puts_(t, ",\"KnownMatch\":true");
    put(t, "}", 1);
}

static int same_sacch(const PcSacch* a, int a_known, const PcSacch* b, int b_known) {
    return a->f == b->f && a->wr == b->wr && a->msg_type == b->msg_type && a->call_stat == b->call_stat &&
           a->user_code == b->user_code && a->maker_code == b->maker_code && a->crc_ok == b->crc_ok &&
           !memcmp(a->crc_recv, b->crc_recv, 6) && !memcmp(a->crc_calc, b->crc_calc, 6) &&
           a->bit_errors == b->bit_errors && a_known == b_known;
}

/* ---- channels ---------------------------------------------------------------------------------------------- */

static Channel* find(PcService* s, int id) {
    const int at = s->index[id & 0xffff];
    return at ? s->channels[at - 1] : NULL;
}

static Channel* add_channel(PcService* s, int id) {
    Channel* c;
    if (s->count == s->capacity) {
        const int capacity = s->capacity ? 2 * s->capacity : 64;
        Channel** grown = (Channel**)realloc(s->channels, (size_t)capacity * sizeof(Channel*));
        if (!grown) return NULL;
        s->channels = grown;
        s->capacity = capacity;
    }
    if (!(c = (Channel*)calloc(1, sizeof(Channel)))) return NULL;
    c->id = id;
    c->audio = AUDIO_IDLE;
    c->csm_user = c->csm_other_user = -1;
    s->channels[s->count++] = c;
    s->index[id & 0xffff] = s->count;
    return c;
}

static void publish_channel_state(PcService* s, const Channel* c) {   /* _publish_channel_state */
    Text t = {0};
    puts_(&t, "{\"event\":\"channel_state\",\"rx_status\":");
    put_string(&t, c->open ? "OPEN" : "CLOSE");
    puts_(&t, ",\"protocol_status\":");
    put_string(&t, AUDIO_TEXT[c->audio]);
    puts_(&t, ",\"csm\":");
    if (c->has_csm) put_string(&t, c->csm);
    else puts_(&t, "null");
    puts_(&t, ",\"sacch\":");
    if (c->has_sacch) put_sacch(&t, &c->sacch, c->sacch_known);
    else puts_(&t, "null");
    put(&t, "}", 1);
    if (!t.failed) s->publish(c->id, t.data, t.size, s->context);
    free(t.data);
}

static int csm_follows_user(Channel* c, int user_code) {   /* csm_follows_user */
    if (!c->has_csm) return 0;
    if (c->csm_user < 0) {
        c->csm_user = user_code;
        c->csm_other_user = -1;
        c->csm_other_count = 0;
        return 0;
    }
    if (user_code == c->csm_user) {
        c->csm_other_user = -1;
        c->csm_other_count = 0;
        return 0;
    }
    if (user_code == c->csm_other_user) ++c->csm_other_count;
    else {
        c->csm_other_user = user_code;
        c->csm_other_count = 1;
    }
    if (c->csm_other_count >= CSM_USER_CHANGE_FRAMES) {
        c->has_csm = 0;
        c->csm_user = c->csm_other_user = -1;
        c->csm_other_count = 0;
        return 1;
    }
    return 0;
}

/* ---- frames ------------------------------------------------------------------------------------------------ */

/* FramePacket.decode, then dual_select.resolve and _decode_frame_fields; 0, or -1 when not taken */
static int read_frame(PcService* s, const uint8_t* p, size_t size, Frame* f) {
    unsigned version, type, count, flags;
    unsigned long long ns;
    const int8_t* symbols;
    int i;
    Channel* channel;
    if (size < 24) return -1;
    version = p[0] | p[1] << 8;
    type = p[2] | p[3] << 8;
    f->sequence = (uint32_t)p[4] | (uint32_t)p[5] << 8 | (uint32_t)p[6] << 16 | (uint32_t)p[7] << 24;
    for (ns = 0, i = 7; i >= 0; --i) ns = ns << 8 | p[8 + i];
    flags = p[18] | p[19] << 8;
    count = p[20] | p[21] << 8;
    f->missed = p[22] | p[23] << 8;
    if (version != 1 || type != 1 || size != 24 + (size_t)count) return -1;
    f->monotonic_ns = (long long)ns;
    symbols = (const int8_t*)(p + 24);
    channel = find(s, p[16] | p[17] << 8);
    if (flags & FLAG_DUAL) {
        const int candidates = (int)count / PC_FRAME_SYMBOLS;
        int best;
        if (candidates < 1) return -1;
        best = pc_resolve(symbols, candidates, (flags & FLAG_INVERTED) != 0, channel ? &channel->known : NULL);
        symbols += PC_FRAME_SYMBOLS * best;
        flags &= ~FLAG_DUAL;
    } else if (count != PC_FRAME_SYMBOLS) return -1;
    memcpy(f->symbols, symbols, PC_FRAME_SYMBOLS);
    f->flags = (int)flags;
    f->has_soft = (flags & FLAG_SOFT) != 0;
    if (f->has_soft) pc_frame_soft(f->symbols, (flags & FLAG_INVERTED) != 0, f->bits, f->soft);
    else {
        int32_t values[PC_FRAME_SYMBOLS];
        for (i = 0; i < PC_FRAME_SYMBOLS; ++i) values[i] = f->symbols[i];
        pc_frame_hard(values, (flags & FLAG_INVERTED) != 0, f->bits);
    }
    pc_rich(f->bits + PC_RICH, &f->rich);
    f->known_match = 0;
    return 0;
}

static void read_sacch(Frame* f, PcKnownSacch* known) {
    pc_sacch_known(f->bits + PC_SACCH, f->has_soft ? f->soft + PC_SACCH : NULL, known, &f->sacch, &f->known_match);
}

static void pack_bits(const uint8_t* bits, int n, uint8_t* out) {
    int i;
    memset(out, 0, (size_t)n / 8);
    for (i = 0; i < n; ++i)
        if (bits[i]) out[i >> 3] |= (uint8_t)(0x80 >> (i & 7));
}

/* _voice_burst's packet; returns its size, 0 when the quality text is too long */
static size_t voice_packet(PcService* s, const Frame* f, const Channel* c, int missed, int has_gap, double gap_ms,
                           const SyncEntry* sync, int sync_count, int recovered, uint8_t* out, size_t capacity) {
    uint8_t payload[36], packed[48];
    const int inverted = (f->flags & FLAG_INVERTED) != 0;
    Text t = {0};
    size_t size = 0;
    int i, rx_ok = 1;
    pc_tch_payloads(f->bits, payload);
    puts_(&t, "{\"crc_ok\":");
    put_bool(&t, f->sacch.crc_ok);
    puts_(&t, ",\"parity_ok\":");
    put_bool(&t, f->rich.parity_ok);
    putf(&t, ",\"mode\":%d,\"csm\":", f->rich.m);
    put_string(&t, c->has_csm ? c->csm : "");
    puts_(&t, ",\"sacch\":");
    put_sacch(&t, &f->sacch, f->known_match);
    putf(&t, ",\"missed\":%d", missed);
    if (has_gap) putf(&t, ",\"rf_gap_ms\":%.1f", gap_ms);
    putf(&t, ",\"rf_ns\":%lld", f->monotonic_ns);
    pack_bits(f->bits, PC_FRAME_BITS, packed);
    puts_(&t, ",\"frame_dw_hex\":");
    put_hex(&t, packed, 48);
    {   /* frame_rx_hex: the symbols as received (soft ones quantized) when all are +-1/+-3 */
        uint8_t rx[PC_FRAME_BITS];
        for (i = 0; i < PC_FRAME_SYMBOLS && rx_ok; ++i) {
            int v = f->symbols[i], dibit;
            if (f->flags & FLAG_SOFT) v = v > 32 ? 3 : v > 0 ? 1 : v > -32 ? -1 : -3;
            dibit = v == 1 ? 0 : v == 3 ? 1 : v == -1 ? 2 : v == -3 ? 3 : -1;
            if (dibit < 0) rx_ok = 0;
            else rx[2 * i] = (uint8_t)(dibit >> 1), rx[2 * i + 1] = (uint8_t)(dibit & 1);
        }
        if (rx_ok) {
            pack_bits(rx, PC_FRAME_BITS, packed);
            puts_(&t, ",\"frame_rx_hex\":");
            put_hex(&t, packed, 48);
        }
    }
    if (f->has_soft && !inverted) {   /* _soft_voice_fec */
        uint8_t blocks[36];
        int errors[4][2];
        for (i = 0; i < 4; ++i) {
            float soft[72];
            int j;
            for (j = 0; j < 72; ++j) soft[j] = (float)f->soft[PC_TCH1 + 72 * i + j];
            if (as_soft_block(payload + 9 * i, soft, blocks + 9 * i, errors[i]) < 0) t.failed = 1;
        }
        puts_(&t, ",\"soft_fec\":{\"blocks\":");
        put_hex(&t, blocks, 36);
        putf(&t, ",\"errors\":[[%d,%d],[%d,%d],[%d,%d],[%d,%d]]}", errors[0][0], errors[0][1], errors[1][0],
             errors[1][1], errors[2][0], errors[2][1], errors[3][0], errors[3][1]);
    }
    if (inverted) puts_(&t, ",\"codec\":\"ralcwi\",\"codec_source\":\"inverted_sync\",\"polarity_inverted\":true");
    if (f->has_soft && inverted) {   /* pack_soft_bits of TCH1 + TCH2 */
        uint8_t soft_bits[288];
        for (i = 0; i < 288; ++i) {
            double v = rint(f->soft[PC_TCH1 + i] * 16.0);
            v = v < -127 ? -127 : v > 127 ? 127 : v;
            soft_bits[i] = (uint8_t)(int8_t)v;
        }
        puts_(&t, ",\"soft_bits\":");
        put_hex(&t, soft_bits, 288);
    }
    if (sync_count) {
        puts_(&t, ",\"sync\":[");
        for (i = 0; i < sync_count; ++i) {
            const SyncEntry* e = sync + i;
            if (i) put(&t, ",", 1);
            puts_(&t, "{\"parityOK\":");
            put_bool(&t, e->parity_ok);
            putf(&t, ",\"M\":%d,\"crcOK\":", e->m);
            put_bool(&t, e->crc_ok);
            if (e->errors < 0) puts_(&t, ",\"errors\":null");
            else putf(&t, ",\"errors\":%d", e->errors);
            if (e->crc_ok) {
                puts_(&t, ",\"csm\":");
                put_string(&t, e->csm);
                if (e->reserve_assumed) puts_(&t, ",\"reserveAssumed\":true");
            }
            if (e->lookback) puts_(&t, ",\"lookback\":true");
            if (e->combined) puts_(&t, ",\"combined\":true");
            /* round((monotonic_ns - ns) / 1e6): half to even, as nearbyint in the default rounding mode */
            putf(&t, ",\"age_ms\":%.0f}", nearbyint((double)(f->monotonic_ns - e->ns) / 1e6));
        }
        put(&t, "]", 1);
    }
    if (recovered) puts_(&t, ",\"recovered\":true");
    put(&t, "}", 1);
    if (!t.failed && t.size <= VOICE_QUALITY_MAX && 21 + t.size + 36 <= capacity) {
        const unsigned call_stat = f->sacch.crc_ok ? (unsigned)f->sacch.call_stat : 0;
        const uint32_t index = s->voice_burst_index;
        uint8_t* o = out;
        o[0] = 1, o[1] = 0, o[2] = 9, o[3] = 0;   /* MESSAGE_VERSION, MSG_TYPE_VOICE_QUALITY */
        for (i = 0; i < 4; ++i) o[4 + i] = (uint8_t)(f->sequence >> (8 * i));
        o[8] = (uint8_t)c->id, o[9] = (uint8_t)(c->id >> 8);
        o[10] = (uint8_t)call_stat;
        o[11] = o[12] = 0;                         /* VOICE_KEY_ID */
        for (i = 0; i < 4; ++i) o[13 + i] = (uint8_t)(index >> (8 * i));
        o[17] = 4, o[18] = 1;                      /* four blocks, VOICE_FORMAT_RAW_3600 */
        o[19] = (uint8_t)t.size, o[20] = (uint8_t)(t.size >> 8);
        memcpy(o + 21, t.data, t.size);
        memcpy(o + 21 + t.size, payload, 36);
        size = 21 + t.size + 36;
    }
    free(t.data);
    return size;
}

/* ProtocolEngine._send */
static int send_voice(PcService* s, const Frame* f, Channel* c, int recovered) {
    uint8_t packet[VOICE_QUALITY_MAX + 64];
    SyncEntry sync[SYNC_KEEP_MAX];
    double gap_ms = 0;
    const int has_gap = pc_gaps_gap_ms(s->gaps, c->id, f->monotonic_ns, &gap_ms);
    const int missed = recovered ? pc_gaps_recovered(s->gaps, c->id, f->monotonic_ns)
                                 : pc_gaps_voice(s->gaps, c->id, f->monotonic_ns);
    int i, sync_count = 0;
    size_t size;
    for (i = 0; i < c->pending_count; ++i) {   /* _take_sync */
        const long long age = f->monotonic_ns - c->pending[i].ns;
        if (age >= 0 && age <= SYNC_KEEP_NS) sync[sync_count++] = c->pending[i];
    }
    c->pending_count = 0;
    size = voice_packet(s, f, c, missed, has_gap, gap_ms, sync, sync_count, recovered, packet, sizeof packet);
    ++s->voice_burst_index;
    return size ? s->send_voice(packet, size, s->context) : 0;
}

/* ---- the flywheel probe (FlywheelStats) --------------------------------------------------------------------- */

static void flywheel_log(Flywheel* w, double now) {
    FILE* stream;
    char stamp[32];
    time_t clock = time(NULL);
    struct tm local;
    int slot, first = 1;
    if (now < w->next_log_at || !w->probes) return;
    w->next_log_at = now + FLYWHEEL_LOG_INTERVAL_SEC;
    if (!w->path || !(stream = fopen(w->path, "a"))) return;
#ifdef _WIN32
    localtime_s(&local, &clock);
#else
    localtime_r(&clock, &local);
#endif
    strftime(stamp, sizeof stamp, "%Y-%m-%d %H:%M:%S", &local);
    fprintf(stream,
            "%s probes=%lld rich_ok=%lld sync_bursts=%lld traffic=%lld traffic_sacch_ok=%lld foreign=%lld | "
            "received traffic=%lld sacch_ok=%lld | by slot (probes/sacch_ok) ",
            stamp, w->probes, w->rich_ok, w->sync_bursts, w->traffic, w->sacch_ok, w->foreign, w->frames,
            w->frames_sacch_ok);
    for (slot = 0; slot < 65536; ++slot)
        if (w->slot_probes[slot]) {
            fprintf(stream, first ? "%d:%d/%d" : " %d:%d/%d", slot, w->slot_probes[slot], w->slot_ok[slot]);
            first = 0;
        }
    fputs("\n", stream);
    fclose(stream);
}

/* FlywheelStats.probe: 1 for a recoverable traffic frame (f decoded with its SACCH) */
static int flywheel_probe(Flywheel* w, Frame* f, int channel, double now, PcKnownSacch* known) {
    if (!w->has_call[channel] || now - w->call_at[channel] > FLYWHEEL_CALL_WINDOW_SEC) return 0;
    ++w->probes;
    ++w->slot_probes[f->missed];
    if (!f->rich.parity_ok) return 0;
    ++w->rich_ok;
    if (f->rich.f == 0) ++w->sync_bursts;
    else {
        ++w->traffic;
        read_sacch(f, known);
        if (f->sacch.crc_ok) {
            ++w->sacch_ok;
            ++w->slot_ok[f->missed];
            return 1;
        }
    }
    return 0;
}

/* ---- the service ------------------------------------------------------------------------------------------- */

PC_EXPORT PcService* pc_service_new(PcSendVoice send_voice_, PcPublish publish, void* context, double now,
                                    const char* flywheel_log_path) {
    PcService* s = (PcService*)calloc(1, sizeof(PcService));
    if (!s) return NULL;
    s->send_voice = send_voice_;
    s->publish = publish;
    s->context = context;
    s->next_debug_report_at = now + DEBUG_REPORT_INTERVAL_SEC;
    if (!(s->gaps = pc_gaps_new())) {
        free(s);
        return NULL;
    }
    if (flywheel_log_path) {
        s->flywheel.path = (char*)malloc(strlen(flywheel_log_path) + 1);
        if (s->flywheel.path) memcpy(s->flywheel.path, flywheel_log_path, strlen(flywheel_log_path) + 1);
    }
    return s;
}

PC_EXPORT void pc_service_free(PcService* s) {
    int i;
    if (!s) return;
    for (i = 0; i < s->count; ++i) {
        free(s->channels[i]->held);
        free(s->channels[i]);
    }
    free(s->channels);
    pc_gaps_free(s->gaps);
    free(s->flywheel.path);
    free(s);
}

/* ralcwi_release: how many frames to send now, put in order into out (the held ones, then f) */
static int ralcwi_release(Channel* c, const Frame* f, double now, Frame** out) {
    int i, kept = 0;
    if (!c->held && !(c->held = (Held*)malloc(RALCWI_HELD_MAX * sizeof(Held)))) return -1;
    for (i = 0; i < c->held_count; ++i)
        if (now - c->held[i].at <= RALCWI_CALL_HOLD_SECONDS) {
            if (kept != i) c->held[kept] = c->held[i];
            ++kept;
        }
    c->held_count = kept;
    if (pc_ralcwi_check_errors(f->bits) == 0) {
        c->has_ok_at = 1;
        c->ralcwi_ok_at = now;
    } else if (!c->has_ok_at || now - c->ralcwi_ok_at > RALCWI_CALL_HOLD_SECONDS) {
        if (c->held_count == RALCWI_HELD_MAX) {   /* del held[:-RALCWI_HELD_MAX] after the append */
            memmove(c->held, c->held + 1, (RALCWI_HELD_MAX - 1) * sizeof(Held));
            --c->held_count;
        }
        c->held[c->held_count].at = now;
        c->held[c->held_count].frame = *f;
        ++c->held_count;
        return 0;
    }
    for (i = 0; i < c->held_count; ++i) out[i] = &c->held[i].frame;
    out[c->held_count] = (Frame*)f;
    return c->held_count + 1;
}

PC_EXPORT int pc_service_frame(PcService* s, const uint8_t* payload, size_t size, double now) {
    Frame* f = &s->scratch;
    Channel* c;
    int channel_id, changed = 0, inverted;
    if (read_frame(s, payload, size, f) < 0) return -1;
    channel_id = payload[16] | payload[17] << 8;
    c = find(s, channel_id);
    if (f->flags & FLAG_FLYWHEEL) {
        /* the probe reads the SACCH against the channel's known words (none for a channel not seen yet) */
        int recovered = flywheel_probe(&s->flywheel, f, channel_id, now, c ? &c->known : NULL);
        flywheel_log(&s->flywheel, now);
        if (recovered && c &&
            !(c->has_sacch && f->sacch.user_code == c->sacch.user_code && f->sacch.maker_code == c->sacch.maker_code)) {
            ++s->flywheel.foreign;   /* flywheel_same_call */
            recovered = 0;
        }
        if (recovered && c) send_voice(s, f, c, 1);
        return 0;
    }
    if (!c) {
        if (!(c = add_channel(s, channel_id))) return -1;
        changed = 1;
    }
    inverted = (f->flags & FLAG_INVERTED) != 0;
    if (c->frame_inverted != inverted) {
        c->has_csm = 0, c->csm_user = -1, c->has_sacch = 0;
        c->pending_count = 0;
        c->has_ok_at = 0;
        c->held_count = 0;
        pc_known_clear(&c->known);
        c->frame_inverted = inverted;
        pc_gaps_non_voice(s->gaps, channel_id);
    }
    if (now - c->last_update > 2) {
        c->has_csm = 0;
        c->csm_user = -1;
        c->has_sacch = 0;
        pc_known_clear(&c->known);
    }
    ++c->debug.frames_received;
    c->debug.last_frame_at = now;
    if (!c->open) {
        c->open = 1;
        changed = 1;
    }
    c->last_update = now;
    pc_gaps_frame(s->gaps, channel_id, f->missed);

    if (f->rich.f != 1) pc_gaps_non_voice(s->gaps, channel_id);
    if (f->rich.f == 0) {
        PcPich pich;
        SyncEntry* e;
        ++c->debug.sync_bursts;
        pc_sync_pich(f->bits, f->has_soft ? f->soft : NULL, &pich);
        if (c->pending_count == SYNC_KEEP_MAX) {   /* _note_sync */
            memmove(c->pending, c->pending + 1, (SYNC_KEEP_MAX - 1) * sizeof(SyncEntry));
            --c->pending_count;
        }
        e = &c->pending[c->pending_count++];
        memset(e, 0, sizeof *e);
        e->ns = f->monotonic_ns;
        e->parity_ok = f->rich.parity_ok;
        e->m = f->rich.m;
        e->crc_ok = pich.crc_ok;
        e->errors = pich.bit_errors;
        if (pich.crc_ok) {
            memcpy(e->csm, pich.csm, sizeof pich.csm);
            e->reserve_assumed = pich.reserve_assumed;
        }
        e->lookback = (f->flags & FLAG_LOOKBACK) != 0;
        e->combined = (f->flags & FLAG_COMBINED) != 0;
        if (f->rich.parity_ok && pich.crc_ok && (!c->has_csm || strcmp(c->csm, pich.csm))) {
            c->has_csm = 1;
            memcpy(c->csm, pich.csm, sizeof pich.csm);
            c->csm_user = -1;
            pc_known_clear(&c->known);
            changed = 1;
        }
        if (c->audio != AUDIO_SYNC) {
            c->audio = AUDIO_SYNC;
            changed = 1;
        }
        if (changed) publish_channel_state(s, c);
        return changed;
    }

    ++c->debug.traffic_bursts;
    read_sacch(f, &c->known);
    {   /* flywheel.received */
        Flywheel* w = &s->flywheel;
        ++w->frames;
        if (f->sacch.crc_ok) {
            ++w->frames_sacch_ok;
            w->call_at[channel_id] = now;
            w->has_call[channel_id] = 1;
        }
    }
    if (f->sacch.crc_ok) {
        const int control = f->rich.parity_ok && f->sacch.msg_type >= 0 && f->sacch.msg_type <= 2;
        ++c->debug.sacch_crc_ok;
        if (control && !(c->has_sacch && same_sacch(&c->sacch, c->sacch_known, &f->sacch, f->known_match))) {
            c->sacch = f->sacch;
            c->sacch_known = f->known_match;
            c->has_sacch = 1;
            changed = 1;
        }
        if (control && csm_follows_user(c, f->sacch.user_code)) changed = 1;
    } else ++c->debug.sacch_crc_fail;

    {
        Frame* batch[RALCWI_HELD_MAX + 1];
        int count = 1, i, audio = c->audio;
        batch[0] = f;
        if (inverted) {
            count = ralcwi_release(c, f, now, batch);
            if (count <= 0) {
                ++c->debug.ralcwi_rejected;
                return 0;
            }
        }
        for (i = 0; i < count; ++i) {
            if (send_voice(s, batch[i], c, 0)) {
                ++c->debug.voice_sent;
                audio = AUDIO_SENT;
            } else {
                ++c->debug.voice_send_blocked;
                audio = AUDIO_NO_CLIENT;
            }
        }
        if (inverted) c->held_count = 0;   /* held.clear() once released */
        if (c->audio != audio) {
            c->audio = audio;
            changed = 1;
        }
    }
    if (changed) publish_channel_state(s, c);
    return changed;
}

static void publish_text(PcService* s, int channel, Text* t) {
    if (!t->failed) s->publish(channel, t->data, t->size, s->context);
    free(t->data);
    memset(t, 0, sizeof *t);
}

PC_EXPORT int pc_service_tick(PcService* s, double now) {
    int i, closed = 0;
    for (i = 0; i < s->count; ++i) {   /* _close_idle_channels */
        Channel* c = s->channels[i];
        if (c->open && now - c->last_update > CHANNEL_CLOSE_TIMEOUT) {
            c->open = 0;
            c->audio = AUDIO_IDLE;
            closed = 1;
            publish_channel_state(s, c);
        }
    }
    if (now >= s->next_debug_report_at) {   /* _maybe_publish_protocol_metrics */
        Debug total = {0};
        int active = 0;
        Text t = {0};
        for (i = 0; i < s->count; ++i) {
            const Debug* d = &s->channels[i]->debug;
            total.frames_received += d->frames_received;
            total.rich_decode_failures += d->rich_decode_failures;
            total.sync_bursts += d->sync_bursts;
            total.traffic_bursts += d->traffic_bursts;
            total.voice_sent += d->voice_sent;
            total.voice_send_blocked += d->voice_send_blocked;
            total.sacch_crc_ok += d->sacch_crc_ok;
            total.sacch_crc_fail += d->sacch_crc_fail;
            if (d->last_frame_at != 0.0 && now - d->last_frame_at <= DEBUG_ACTIVE_WINDOW_SEC) ++active;
        }
        putf(&t, "{\"event\":\"service_metrics\",\"summary\":\"frames=%lld sync=%lld traffic=%lld ipc=%lld/%lld ",
             total.frames_received, total.sync_bursts, total.traffic_bursts, total.voice_sent, total.voice_send_blocked);
        putf(&t, "rich_fail=%lld sacch=%lld/%lld active=%d\"}", total.rich_decode_failures, total.sacch_crc_ok,
             total.sacch_crc_fail, active);
        publish_text(s, 0, &t);
        for (i = 0; i < s->count; ++i) {
            const Channel* c = s->channels[i];
            const Debug* d = &c->debug;
            if (d->frames_received <= 0) continue;
            if (now - d->last_frame_at > DEBUG_ACTIVE_WINDOW_SEC && d->voice_send_blocked <= 0) continue;
            putf(&t, "{\"event\":\"channel_state\",\"protocol_debug\":\"frm=%lld sync=%lld traf=%lld ipc=%lld/%lld ",
                 d->frames_received, d->sync_bursts, d->traffic_bursts, d->voice_sent, d->voice_send_blocked);
            putf(&t, "rich_fail=%lld sacch=%lld/%lld\"}", d->rich_decode_failures, d->sacch_crc_ok, d->sacch_crc_fail);
            publish_text(s, c->id, &t);
        }
        s->next_debug_report_at = now + DEBUG_REPORT_INTERVAL_SEC;
    }
    return closed;
}
