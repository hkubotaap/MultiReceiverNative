/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* One uint8 array out of a NumPy .npz (a zip of .npy files, stored or deflated), without zlib.
 *
 * The C protocol service reads the RALCWI packet checks (check_matrix, check_parity) from the vendor model
 * app/vendor/ralcwi/ralcwi_v1.npz as ralcwi.model.Model does with numpy.load. The inflater follows RFC 1951
 * (the layout of Mark Adler's puff.c); only what np.savez(_compressed) writes is accepted: a zip whose central
 * directory gives the sizes, and a C-order '|u1' array of one or two dimensions. */
#include "npz_reader.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <windows.h>
#endif

/* ---- inflate ------------------------------------------------------------------------------------------- */

typedef struct {
    const uint8_t* in;
    size_t in_size, in_pos;
    uint32_t bit_buffer;
    int bit_count;
    uint8_t* out;
    size_t out_size, out_pos;
    int error;
} Inflate;

typedef struct {
    short count[16];
    short symbol[288];
} Huffman;

static int bits(Inflate* s, int need) {
    uint32_t value = s->bit_buffer;
    while (s->bit_count < need) {
        if (s->in_pos >= s->in_size) {
            s->error = 1;
            return 0;
        }
        value |= (uint32_t)s->in[s->in_pos++] << s->bit_count;
        s->bit_count += 8;
    }
    s->bit_buffer = value >> need;
    s->bit_count -= need;
    return (int)(value & ((1u << need) - 1));
}

static int stored(Inflate* s) {
    size_t length;
    s->bit_buffer = 0;
    s->bit_count = 0;
    if (s->in_pos + 4 > s->in_size) return -1;
    length = s->in[s->in_pos] | (size_t)s->in[s->in_pos + 1] << 8;
    if ((s->in[s->in_pos + 2] ^ 0xff) != (length & 0xff) || (s->in[s->in_pos + 3] ^ 0xff) != (length >> 8)) return -1;
    s->in_pos += 4;
    if (s->in_pos + length > s->in_size || s->out_pos + length > s->out_size) return -1;
    memcpy(s->out + s->out_pos, s->in + s->in_pos, length);
    s->in_pos += length;
    s->out_pos += length;
    return 0;
}

/* 0, or -1 for an over-subscribed set of lengths */
static int build(Huffman* h, const short* length, int n) {
    short offsets[16];
    int symbol, len, left = 1;
    memset(h->count, 0, sizeof h->count);
    for (symbol = 0; symbol < n; ++symbol) ++h->count[length[symbol]];
    if (h->count[0] == n) return 0;
    for (len = 1; len < 16; ++len) {
        left = (left << 1) - h->count[len];
        if (left < 0) return -1;
    }
    offsets[1] = 0;
    for (len = 1; len < 15; ++len) offsets[len + 1] = (short)(offsets[len] + h->count[len]);
    for (symbol = 0; symbol < n; ++symbol)
        if (length[symbol]) h->symbol[offsets[length[symbol]]++] = (short)symbol;
    return 0;
}

static int decode(Inflate* s, const Huffman* h) {
    int code = 0, first = 0, index = 0, len;
    for (len = 1; len < 16; ++len) {
        int count;
        code |= bits(s, 1);
        if (s->error) return -1;
        count = h->count[len];
        if (code - count < first) return h->symbol[index + (code - first)];
        index += count;
        first = (first + count) << 1;
        code <<= 1;
    }
    return -1;
}

static int codes(Inflate* s, const Huffman* lengths, const Huffman* distances) {
    static const short base[29] = {3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31,
                                   35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258};
    static const short extra[29] = {0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0};
    static const short dist_base[30] = {1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193, 257, 385, 513, 769,
                                        1025, 1537, 2049, 3073, 4097, 6145, 8193, 12289, 16385, 24577};
    static const short dist_extra[30] = {0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7, 8, 8, 9, 9, 10, 10,
                                         11, 11, 12, 12, 13, 13};
    for (;;) {
        int symbol = decode(s, lengths);
        if (symbol < 0) return -1;
        if (symbol < 256) {
            if (s->out_pos >= s->out_size) return -1;
            s->out[s->out_pos++] = (uint8_t)symbol;
        } else if (symbol == 256) {
            return 0;
        } else {
            size_t length, distance;
            symbol -= 257;
            if (symbol >= 29) return -1;
            length = (size_t)(base[symbol] + bits(s, extra[symbol]));
            symbol = decode(s, distances);
            if (symbol < 0 || symbol >= 30) return -1;
            distance = (size_t)(dist_base[symbol] + bits(s, dist_extra[symbol]));
            if (s->error || distance > s->out_pos || s->out_pos + length > s->out_size) return -1;
            for (; length; --length, ++s->out_pos) s->out[s->out_pos] = s->out[s->out_pos - distance];
        }
    }
}

static int fixed(Inflate* s) {
    static Huffman lengths, distances;
    static int ready;
    if (!ready) {
        short length[288];
        int symbol;
        for (symbol = 0; symbol < 144; ++symbol) length[symbol] = 8;
        for (; symbol < 256; ++symbol) length[symbol] = 9;
        for (; symbol < 280; ++symbol) length[symbol] = 7;
        for (; symbol < 288; ++symbol) length[symbol] = 8;
        build(&lengths, length, 288);
        for (symbol = 0; symbol < 30; ++symbol) length[symbol] = 5;
        build(&distances, length, 30);
        ready = 1;
    }
    return codes(s, &lengths, &distances);
}

static int dynamic(Inflate* s) {
    static const short order[19] = {16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15};
    short length[320];
    Huffman lengths, distances;
    const int nlen = bits(s, 5) + 257, ndist = bits(s, 5) + 1, ncode = bits(s, 4) + 4;
    int index;
    if (s->error || nlen > 286 || ndist > 30) return -1;
    for (index = 0; index < ncode; ++index) length[order[index]] = (short)bits(s, 3);
    for (; index < 19; ++index) length[order[index]] = 0;
    if (s->error || build(&lengths, length, 19)) return -1;
    for (index = 0; index < nlen + ndist;) {
        int symbol = decode(s, &lengths), repeat;
        short value = 0;
        if (symbol < 0) return -1;
        if (symbol < 16) {
            length[index++] = (short)symbol;
            continue;
        }
        if (symbol == 16) {
            if (!index) return -1;
            value = length[index - 1];
            repeat = 3 + bits(s, 2);
        } else if (symbol == 17) repeat = 3 + bits(s, 3);
        else repeat = 11 + bits(s, 7);
        if (s->error || index + repeat > nlen + ndist) return -1;
        while (repeat--) length[index++] = value;
    }
    if (!length[256]) return -1;
    if (build(&lengths, length, nlen) || build(&distances, length + nlen, ndist)) return -1;
    return codes(s, &lengths, &distances);
}

int npz_inflate(const uint8_t* in, size_t in_size, uint8_t* out, size_t out_size) {
    Inflate s;
    int last;
    memset(&s, 0, sizeof s);
    s.in = in, s.in_size = in_size, s.out = out, s.out_size = out_size;
    do {
        int type, result;
        last = bits(&s, 1);
        type = bits(&s, 2);
        if (s.error) return -1;
        result = type == 0 ? stored(&s) : type == 1 ? fixed(&s) : type == 2 ? dynamic(&s) : -1;
        if (result || s.error) return -1;
    } while (!last);
    return s.out_pos == out_size ? 0 : -1;
}

/* ---- zip and .npy ------------------------------------------------------------------------------------------ */

static uint32_t le16(const uint8_t* p) { return (uint32_t)p[0] | (uint32_t)p[1] << 8; }
static uint32_t le32(const uint8_t* p) { return le16(p) | le16(p + 2) << 16; }

static FILE* open_utf8(const char* path) {
#ifdef _WIN32
    wchar_t wide[1024];
    FILE* stream = NULL;
    if (!MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, path, -1, wide, 1024)) return NULL;
    return _wfopen_s(&stream, wide, L"rb") ? NULL : stream;
#else
    return fopen(path, "rb");
#endif
}

static uint8_t* read_file(const char* path, size_t* size) {
    FILE* stream = open_utf8(path);
    uint8_t* data = NULL;
    long length = 0;
    if (!stream) return NULL;
    if (fseek(stream, 0, SEEK_END) == 0 && (length = ftell(stream)) > 0 && fseek(stream, 0, SEEK_SET) == 0 &&
        (data = (uint8_t*)malloc((size_t)length)) && fread(data, 1, (size_t)length, stream) != (size_t)length) {
        free(data);
        data = NULL;
    }
    if (data) *size = (size_t)length;
    fclose(stream);
    return data;
}

/* the member's bytes, uncompressed; NULL when missing or unreadable */
static uint8_t* member(const uint8_t* zip, size_t size, const char* name, size_t* member_size) {
    size_t end, at, name_length = strlen(name);
    uint32_t entries, i;
    if (size < 22) return NULL;
    for (end = size - 22;; --end) {   /* the end of central directory record */
        if (le32(zip + end) == 0x06054b50u) break;
        if (!end || size - end > 22 + 65535) return NULL;
    }
    entries = le16(zip + end + 10);
    at = le32(zip + end + 16);
    for (i = 0; i < entries; ++i) {
        uint32_t method, packed, unpacked, n, extra, comment, local;
        if (at + 46 > size || le32(zip + at) != 0x02014b50u) return NULL;
        method = le16(zip + at + 10);
        packed = le32(zip + at + 20);
        unpacked = le32(zip + at + 24);
        n = le16(zip + at + 28);
        extra = le16(zip + at + 30);
        comment = le16(zip + at + 32);
        local = le32(zip + at + 42);
        if (at + 46 + n > size) return NULL;
        if (n == name_length && !memcmp(zip + at + 46, name, n)) {
            size_t data;
            uint8_t* out;
            if (packed == 0xffffffffu || unpacked == 0xffffffffu || local + 30 > size || le32(zip + local) != 0x04034b50u)
                return NULL;
            data = local + 30 + le16(zip + local + 26) + le16(zip + local + 28);
            if (data + packed > size || !(out = (uint8_t*)malloc(unpacked ? unpacked : 1))) return NULL;
            if ((method == 0 && packed == unpacked && (memcpy(out, zip + data, unpacked), 1)) ||
                (method == 8 && npz_inflate(zip + data, packed, out, unpacked) == 0)) {
                *member_size = unpacked;
                return out;
            }
            free(out);
            return NULL;
        }
        at += 46 + n + extra + comment;
    }
    return NULL;
}

int npz_read_u8(const char* path, const char* array, uint8_t** data, int shape[2]) {
    char name[256];
    size_t zip_size = 0, npy_size = 0, header, values;
    uint8_t *zip, *npy;
    const char *text, *open;
    char header_text[512];
    int dims = 0, result = -1;
    *data = NULL;
    shape[0] = shape[1] = 1;
    if (snprintf(name, sizeof name, "%s.npy", array) >= (int)sizeof name) return -1;
    if (!(zip = read_file(path, &zip_size))) return -1;
    npy = member(zip, zip_size, name, &npy_size);
    free(zip);
    if (!npy) return -1;
    if (npy_size < 10 || memcmp(npy, "\x93NUMPY", 6)) goto done;
    if (npy[6] == 1) header = 10 + le16(npy + 8), text = (const char*)npy + 10;
    else if (npy_size >= 12) header = 12 + le32(npy + 8), text = (const char*)npy + 12;
    else goto done;
    if (header > npy_size || header - (size_t)(text - (const char*)npy) >= sizeof header_text) goto done;
    memcpy(header_text, text, header - (size_t)(text - (const char*)npy));
    header_text[header - (size_t)(text - (const char*)npy)] = 0;
    if (!strstr(header_text, "'descr': '|u1'") || !strstr(header_text, "'fortran_order': False") ||
        !(open = strstr(header_text, "'shape': ("))) goto done;
    open += 10;
    while (*open != ')' && dims < 3) {
        char* after;
        long value = strtol(open, &after, 10);
        if (after == open || value < 0) goto done;
        if (dims < 2) shape[dims] = (int)value;
        ++dims;
        open = after;
        while (*open == ',' || *open == ' ') ++open;
    }
    if (dims < 1 || dims > 2) goto done;
    values = (size_t)shape[0] * (size_t)shape[1];
    if (npy_size - header != values || !(*data = (uint8_t*)malloc(values ? values : 1))) goto done;
    memcpy(*data, npy + header, values);
    result = dims;
done:
    free(npy);
    return result;
}
