/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 *
 * Based in part on std-t98-tools (https://github.com/tallcat4/std-t98-tools, GPL-3.0, Copyright (C) the std-t98-tools authors).
 * Modified in 2026 for MultiReceiverNative (ported to the native C/C++ version, with changes).
 * Upstream version: 2026-09-14 (commit 4d2ab5e). Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
 */
#include "npz_io.hpp"

#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iterator>

extern "C" {
#include "npz_reader.h"
}
#include "u8fs.hpp"

namespace t98 {
namespace {

std::uint32_t le16(const unsigned char* p) { return static_cast<std::uint32_t>(p[0] | p[1] << 8); }
std::uint32_t le32(const unsigned char* p) { return le16(p) | le16(p + 2) << 16; }

void put16(std::string& s, std::uint32_t v) { s += static_cast<char>(v & 255); s += static_cast<char>(v >> 8 & 255); }
void put32(std::string& s, std::uint32_t v) { put16(s, v & 0xffff); put16(s, v >> 16); }

std::uint32_t crc32(const std::string& data) {
    static std::uint32_t table[256];
    static bool ready = false;
    if (!ready) {
        for (std::uint32_t i = 0; i < 256; ++i) {
            std::uint32_t c = i;
            for (int k = 0; k < 8; ++k) c = c & 1 ? 0xedb88320u ^ (c >> 1) : c >> 1;
            table[i] = c;
        }
        ready = true;
    }
    std::uint32_t c = 0xffffffffu;
    for (unsigned char b : data) c = table[(c ^ b) & 255] ^ (c >> 8);
    return c ^ 0xffffffffu;
}

bool parse_npy(const std::string& npy, NpyArray& out) {
    if (npy.size() < 10 || npy.compare(0, 6, "\x93NUMPY") != 0) return false;
    const unsigned char* p = reinterpret_cast<const unsigned char*>(npy.data());
    std::size_t header_at, header_size;
    if (p[6] == 1) { header_at = 10; header_size = le16(p + 8); }
    else if (npy.size() >= 12) { header_at = 12; header_size = le32(p + 8); }
    else return false;
    if (header_at + header_size > npy.size()) return false;
    const std::string header = npy.substr(header_at, header_size);
    const auto descr = header.find("'descr': '");
    if (descr == std::string::npos) return false;
    const auto descr_end = header.find('\'', descr + 10);
    if (descr_end == std::string::npos) return false;
    out.descr = header.substr(descr + 10, descr_end - descr - 10);
    if (header.find("'fortran_order': False") == std::string::npos) return false;
    const auto shape = header.find("'shape': (");
    if (shape == std::string::npos) return false;
    const char* at = header.c_str() + shape + 10;
    out.shape.clear();
    while (*at && *at != ')') {
        char* after;
        const long long value = std::strtoll(at, &after, 10);
        if (after == at || value < 0) return false;
        out.shape.push_back(value);
        at = after;
        while (*at == ',' || *at == ' ') ++at;
    }
    out.bytes = npy.substr(header_at + header_size);
    return true;
}

std::string make_npy(const NpyArray& array) {
    std::string shape = "(";
    for (std::size_t i = 0; i < array.shape.size(); ++i) shape += (i ? ", " : "") + std::to_string(array.shape[i]);
    if (array.shape.size() == 1) shape += ",";
    shape += ")";
    std::string header = "{'descr': '" + array.descr + "', 'fortran_order': False, 'shape': " + shape + ", }";
    // the header (with its 10 byte prefix and the closing newline) fills a multiple of 64 bytes
    const std::size_t total = (10 + header.size() + 1 + 63) / 64 * 64;
    header.append(total - 10 - header.size() - 1, ' ');
    header += '\n';
    std::string npy = "\x93NUMPY";
    npy += '\x01';
    npy += '\x00';
    put16(npy, static_cast<std::uint32_t>(header.size()));
    return npy + header + array.bytes;
}

}  // namespace

bool read_npz(const std::string& path, std::map<std::string, NpyArray>& arrays) {
    std::ifstream in(P(path), std::ios::binary);
    if (!in) return false;
    const std::string zip((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
    const unsigned char* z = reinterpret_cast<const unsigned char*>(zip.data());
    if (zip.size() < 22) return false;
    std::size_t end = zip.size() - 22;
    for (;; --end) {
        if (le32(z + end) == 0x06054b50u) break;
        if (!end || zip.size() - end > 22 + 65535) return false;
    }
    const std::uint32_t entries = le16(z + end + 10);
    std::size_t at = le32(z + end + 16);
    arrays.clear();
    for (std::uint32_t i = 0; i < entries; ++i) {
        if (at + 46 > zip.size() || le32(z + at) != 0x02014b50u) return false;
        const std::uint32_t method = le16(z + at + 10), packed = le32(z + at + 20), unpacked = le32(z + at + 24);
        const std::uint32_t n = le16(z + at + 28), extra = le16(z + at + 30), comment = le16(z + at + 32), local = le32(z + at + 42);
        if (at + 46 + n > zip.size()) return false;
        std::string name(zip, at + 46, n);
        at += 46 + n + extra + comment;
        if (name.size() < 5 || name.compare(name.size() - 4, 4, ".npy") != 0) continue;
        if (packed == 0xffffffffu || unpacked == 0xffffffffu || local + 30 > zip.size() || le32(z + local) != 0x04034b50u) return false;
        const std::size_t data = local + 30 + le16(z + local + 26) + le16(z + local + 28);
        if (data + packed > zip.size()) return false;
        std::string npy(unpacked, '\0');
        if (method == 0 && packed == unpacked) std::memcpy(npy.data(), z + data, unpacked);
        else if (method == 8) { if (npz_inflate(z + data, packed, reinterpret_cast<unsigned char*>(npy.data()), unpacked) != 0) return false; }
        else return false;
        NpyArray array;
        if (!parse_npy(npy, array)) return false;
        arrays[name.substr(0, name.size() - 4)] = std::move(array);
    }
    return true;
}

bool write_npz(const std::string& path, const std::vector<std::pair<std::string, NpyArray>>& arrays) {
    std::string zip, central;
    for (const auto& [name, array] : arrays) {
        const std::string member = name + ".npy", npy = make_npy(array);
        const std::uint32_t crc = crc32(npy), offset = static_cast<std::uint32_t>(zip.size());
        auto header = [&](std::string& s, bool is_central) {
            put32(s, is_central ? 0x02014b50u : 0x04034b50u);
            if (is_central) put16(s, 20);   // made by
            put16(s, 20);                   // needed
            put16(s, 0); put16(s, 0);       // flags, stored
            put16(s, 0); put16(s, 0x21);    // 1980-01-01 00:00
            put32(s, crc);
            put32(s, static_cast<std::uint32_t>(npy.size()));
            put32(s, static_cast<std::uint32_t>(npy.size()));
            put16(s, static_cast<std::uint32_t>(member.size()));
            put16(s, 0);                    // extra
            if (is_central) { put16(s, 0); put16(s, 0); put16(s, 0); put32(s, 0); put32(s, offset); }
            s += member;
        };
        header(zip, false);
        zip += npy;
        header(central, true);
    }
    const std::uint32_t directory_at = static_cast<std::uint32_t>(zip.size());
    zip += central;
    put32(zip, 0x06054b50u);
    put16(zip, 0); put16(zip, 0);
    put16(zip, static_cast<std::uint32_t>(arrays.size())); put16(zip, static_cast<std::uint32_t>(arrays.size()));
    put32(zip, static_cast<std::uint32_t>(central.size()));
    put32(zip, directory_at);
    put16(zip, 0);
    std::error_code ec;
    const std::filesystem::path target = P(path);
    std::filesystem::create_directories(target.parent_path(), ec);
    const std::filesystem::path temporary = target.parent_path() / (target.filename().string() + ".tmp");
    {
        std::ofstream out(temporary, std::ios::binary | std::ios::trunc);
        if (!out) return false;
        out.write(zip.data(), static_cast<std::streamsize>(zip.size()));
        if (!out) return false;
    }
    std::filesystem::rename(temporary, target, ec);
    if (ec) { std::filesystem::remove(temporary, ec); return false; }
    return true;
}

}  // namespace t98
