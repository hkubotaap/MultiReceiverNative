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
#include "frame_anatomy.hpp"
#include <algorithm>
#include <cctype>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <map>
#include <stdexcept>
#include "offline_render.hpp"
#include "u8fs.hpp"
extern "C" {
#include "protocol_core.h"
#include "ambe2.h"
}

namespace t98::keytool::anatomy {
namespace {
std::string text(const Json& j, const char* key) {
    const auto it = j.find(key); return it != j.end() && it->is_string() ? it->get<std::string>() : "";
}
int number(const Json& j, const char* key, int fallback = -1) {
    const auto it = j.find(key);
    if (it == j.end() || !it->is_number_integer()) return fallback;
    const auto v = it->get<long long>(); return v >= -1 && v <= 1000000000 ? static_cast<int>(v) : fallback;
}
bool flag(const Json& j, const char* key) {
    const auto it = j.find(key); return it != j.end() && (it->is_boolean() ? it->get<bool>() : it->is_number() && it->get<double>() != 0);
}
bool binary(const std::string& bits, int length) {
    return bits.size() == static_cast<std::size_t>(length) && bits.find_first_not_of("01") == std::string::npos;
}
using Role = FrameRole;
Role read_frame_role(const Document& doc, std::size_t index) {
    const auto& row = doc.frames[index].row;
    Role role{number(row, "F"), number(row["rich"], "M"), flag(row["rich"], "parityOK"), false};
    const auto bits = section_bits(doc, index, 1);
    if (!bits.empty()) {
        uint8_t input[16]; for (int i = 0; i < 16; ++i) input[i] = static_cast<uint8_t>(bits[static_cast<std::size_t>(i)] == '1');
        PcRich decoded{}; pc_rich(input, &decoded);
        role = {decoded.f, decoded.m, decoded.parity_ok != 0, true};
    }
    return role;
}
std::string role_name(const Role& role) {
    if (!role.valid) return "UNKNOWN";
    if (role.f == 0) return "CTRL";
    if (role.f != 1) return "UNKNOWN";
    switch (role.m) {
        case 0: case 4: return "DATA";
        case 1: case 2: return "VOICE+DATA";
        case 3: return "VOICE";
        case 5: return "IDLE";
        default: return "UNKNOWN";
    }
}
bool data_region(const Role& role, int region) {
    return role.valid && role.f == 1 && (role.m == 0 || role.m == 4 || (role.m == 1 && region == 3) || (role.m == 2 && region == 4));
}
template<std::size_t N> std::string bit_text(const uint8_t (&bits)[N]) {
    std::string out; for (auto bit : bits) out += bit ? '1' : '0'; return out;
}
std::vector<uint8_t> bit_bytes(const std::string& bits) {
    std::vector<uint8_t> out; for (auto b : bits) out.push_back(static_cast<uint8_t>(b == '1')); return out;
}
Json decode_tch(const std::string& bits, bool pich) {
    auto input = bit_bytes(bits); PcPich decoded{};
    if (pc_pich(input.data(), nullptr, 0, &decoded) != 0) return {{"error", "TCHの復号に失敗しました"}};
    // The PICH and non-voice TCH share the same 80-bit channel code.
    std::string message;
    for (char c : std::string(decoded.csm)) {
        const int value = c <= '9' ? c - '0' : c - 'A' + 10;
        for (int b = 3; b >= 0; --b) message += ((value >> b) & 1) ? '1' : '0';
    }
    message += bit_text(decoded.reserve);
    Json out = {{"type", pich ? "PICH" : "DATA"}, {"crcOK", decoded.crc_ok != 0}, {"bitErrors", decoded.bit_errors},
                {"message_bits", message}, {"payload_hex", hex_from_bits(message)}, {"crcRecv", bit_text(decoded.crc_recv)}, {"crcCalc", bit_text(decoded.crc_calc)}};
    if (pich) { out["csm"] = decoded.csm; out["decimal_csm"] = valid_csm(decoded.csm); out["reserve"] = bit_text(decoded.reserve); }
    return out;
}
Json decode_voice(const std::string& bits) {
    Json blocks = Json::array();
    for (int n = 0; n < 2; ++n) {
        uint8_t data[9] = {0};
        for (int b = 0; b < 72; ++b) if (bits[static_cast<std::size_t>(n * 72 + b)] == '1') data[b / 8] |= static_cast<uint8_t>(1 << (7 - b % 8));
        uint32_t u[4] = {0}; int e0 = 0, e1 = 0, failure = 0;
        if (ambe2_fec(data, 9, AMBE2_DIBIT36, u, &e0, &e1, &failure) != 0) { blocks.push_back({{"error", "AMBE FECを解析できません"}}); continue; }
        std::string info; const int widths[] = {12, 12, 11, 14};
        for (int word = 0; word < 4; ++word) for (int b = widths[word] - 1; b >= 0; --b) info += ((u[word] >> b) & 1) ? '1' : '0';
        blocks.push_back({{"block", n + 1}, {"e0", e0}, {"e1", e1}, {"failure", failure != 0}, {"u", {u[0], u[1], u[2], u[3]}}, {"info49", info}});
    }
    return {{"type", "AMBE+2"}, {"blocks", blocks}, {"note", "INFO49はFEC後・秘話解除前。訂正距離はBERや音質ではありません。"}};
}
}  // namespace

FrameRole frame_role(const Document& doc, std::size_t frame) { return read_frame_role(doc, frame); }

bool valid_csm(const std::string& csm) { return csm.size() == 9 && csm.find_first_not_of("0123456789") == std::string::npos; }

Json normalize(Json row) {
    for (const char* section : {"rich", "sacch", "pich"}) {
        auto& data = row[section]; if (!data.is_object()) data = Json::object();
        const std::pair<const char*, const char*> names[] = {{"parityOK", "Parity_OK"}, {"crcOK", "CRC_OK"}, {"msgType", "MsgType"}, {"callStat", "CallStat"}, {"userCode", "UserCode"}, {"makerCode", "MakerCode"}, {"csm", "CSM"}, {"bitErrors", "BitErrors"}, {"crcRecv", "CRC_Recv"}, {"crcCalc", "CRC_Calc"}, {"reserve", "Reserve"}};
        for (const auto& name : names) if (!data.contains(name.first) && data.contains(name.second)) {
            Json value = data[name.second]; data[name.first] = std::move(value);
        }
    }
    if (!row.contains("F") && row["rich"].contains("F")) row["F"] = row["rich"]["F"];
    return row;
}

std::string bits_from_hex(const std::string& value) {
    std::string out;
    for (unsigned char c : value) {
        int v = c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1;
        if (v < 0) return "";
        for (int b = 3; b >= 0; --b) out += ((v >> b) & 1) ? '1' : '0';
    }
    return out;
}

std::string hex_from_bits(const std::string& bits) {
    if (bits.empty() || bits.find_first_not_of("01") != std::string::npos) return "";
    std::string padded((4 - bits.size() % 4) % 4, '0'); padded += bits;
    std::string out;
    for (std::size_t i = 0; i < padded.size(); i += 4) {
        int n = 0; for (int b = 0; b < 4; ++b) n = n * 2 + (padded[i + b] == '1');
        out += "0123456789ABCDEF"[n];
    }
    return out;
}

Document load(const std::string& edu, const std::string& raw, const std::function<bool()>& cancelled) {
    Document doc; doc.edu = edu; doc.raw = raw;
    auto stopped = [&] { return cancelled && cancelled(); };
    try {
        std::error_code ec;
        const auto bytes = std::filesystem::file_size(P(edu), ec);
        if (!ec && bytes > 128 * 1024 * 1024) throw std::runtime_error("解析対象が128MBを超えています。短い記録を選択してください。");
        std::ifstream in(P(edu), std::ios::binary);
        if (!in) throw std::runtime_error("フレーム記録を開けません: " + edu);
        std::string line; bool first = true;
        while (std::getline(in, line)) {
            if (stopped()) { doc.cancelled = true; return doc; }
            if (first && line.compare(0, 3, "\xEF\xBB\xBF") == 0) line.erase(0, 3);
            first = false;
            if (line.find_first_not_of(" \t\r\n") == std::string::npos) continue;
            auto row = Json::parse(line, nullptr, false);
            if (row.is_discarded() || !row.is_object()) { ++doc.malformed; continue; }
            if (text(row, "type") == "header") { doc.header = std::move(row); continue; }
            if (text(row, "type") != "frame" && !text(row, "type").empty()) continue;
            Frame frame; frame.row = normalize(std::move(row)); doc.frames.push_back(std::move(frame));
        }
        if (in.bad()) throw std::runtime_error("フレーム記録の読込中にエラーが発生しました");
        if (doc.malformed) doc.warnings.push_back("不正なJSON行 " + std::to_string(doc.malformed) + " 件。rawとのフレーム対応付けは行いません。");
        if (!raw.empty()) {
            const auto raw_bytes = std::filesystem::file_size(P(raw), ec);
            if (!ec && raw_bytes <= 128 * 1024 * 1024) {
                const auto record = read_raw(raw);
                doc.codec = record.codec;
                if (record.error.empty() && record.blocks_per_frame == 4) {
                    doc.recording = {{"freq_hz", record.frequency}, {"csm", record.csm}, {"codec", record.codec}, {"secret", record.secret ? Json(*record.secret) : Json()}};
                    doc.raw_frames = record.frames;
                    // A partial tail must not masquerade as a complete recording.
                    std::ifstream header(P(raw), std::ios::binary); char magic[8] = {0}; header.read(magic, 8);
                    const std::string version(magic, 8); const int size = version == "T98RAW01" ? 32 : version == "T98RAW02" ? 48 : 52;
                    doc.recording["version"] = version;
                    std::int64_t start_ms = 0; header.seekg(16); header.read(reinterpret_cast<char*>(&start_ms), sizeof start_ms);
                    if (header) doc.recording["start_ms"] = start_ms;
                    doc.aligned = !doc.malformed && raw_bytes >= static_cast<std::uintmax_t>(size) && (raw_bytes - size) % 36 == 0 && record.frames.size() == doc.frames.size();
                    if (doc.aligned) for (std::size_t i = 0; i < doc.frames.size(); ++i) doc.frames[i].raw_index = static_cast<int>(i);
                    else doc.warnings.push_back("rawとフレーム記録の件数・完全性が一致しません。rawのビットは対応付けません。");
                } else doc.warnings.push_back("rawの形式が対応外です: " + record.error);
            } else doc.warnings.push_back("rawを読み込めません（128MBを超える記録を含む）。");
        }
        if (stopped()) { doc.cancelled = true; return doc; }
        std::string previous, source; int origin = -1;
        std::string metadata = text(doc.header, "csm"); if (metadata.empty()) metadata = text(doc.header, "CSM");
        std::string metadata_source = "DEBUGヘッダ（録音共通情報）";
        if (!valid_csm(metadata)) { metadata = text(doc.recording, "csm"); metadata_source = "rawヘッダ（録音共通情報）"; }
        for (std::size_t i = 0; i < doc.frames.size(); ++i) {
            if (stopped()) { doc.cancelled = true; return doc; }
            auto& frame = doc.frames[i]; const auto& row = frame.row;
            const auto& rich = row["rich"]; const auto& pich = row["pich"];
            const int f = number(row, "F"), mode = number(rich, "M");
            if (f == 0 && flag(pich, "crcOK") && flag(rich, "parityOK") && valid_csm(text(pich, "csm"))) {
                previous = text(pich, "csm"); source = "PICH（CRC12・RICHパリティOK）"; origin = static_cast<int>(i);
            }
            // Compact receiver logs store preceding sync observations on each traffic row.
            if (row.contains("sync") && row["sync"].is_array()) for (const auto& sync : row["sync"]) {
                if (!sync.is_object()) continue;
                const auto errors = sync.find("errors");
                const bool errors_ok = errors == sync.end() || errors->is_null() || (errors->is_number_integer() && number(sync, "errors", -1) >= 0 && number(sync, "errors", -1) <= 3);
                if (flag(sync, "crcOK") && (!sync.contains("parityOK") || flag(sync, "parityOK")) && valid_csm(text(sync, "csm")) && errors_ok) {
                    previous = text(sync, "csm"); source = "記録された先行同期バースト（CRC OK）"; origin = static_cast<int>(i);
                }
            }
            std::string current = text(row, "csm"); if (current.empty()) current = text(row, "CSM");
            if (f == 0 && origin == static_cast<int>(i)) { frame.csm = previous; frame.csm_source = source; frame.csm_frame = origin; }
            else if (valid_csm(current)) { frame.csm = current; frame.csm_source = "このフレームの保持値"; }
            else if (!previous.empty()) { frame.csm = previous; frame.csm_source = source; frame.csm_frame = origin; }
            else if (valid_csm(metadata)) { frame.csm = metadata; frame.csm_source = metadata_source; }
            frame.kind = f == 0 ? "CTRL" : f != 1 || !flag(rich, "parityOK") ? "UNKNOWN" : mode == 5 ? "IDLE" : mode == 0 || mode == 4 ? "DATA" : mode == 1 || mode == 2 ? "VOICE+DATA" : mode == 3 ? "VOICE" : "UNKNOWN";
            for (const auto& section : {std::make_pair("rich", "parityOK"), std::make_pair("sacch", "crcOK"), std::make_pair("pich", "crcOK")})
                if (row[section.first].contains(section.second) && !flag(row[section.first], section.second)) frame.problem = true;
        }
        if (doc.frames.empty()) doc.warnings.push_back("フレームがありません。「SW・RICH・SACCHも保存」を有効にして受信した記録を選んでください。");
    } catch (const std::exception& e) { doc.error = e.what(); }
    return doc;
}

std::string section_bits(const Document& doc, std::size_t index, int region, std::string* source) {
    if (source) *source = "未記録";
    if (index >= doc.frames.size() || region < 0 || region >= 5) return "";
    const auto& r = regions[static_cast<std::size_t>(region)]; const auto& row = doc.frames[index].row;
    const auto saved = text(row, r.key);
    if (binary(saved, r.length)) { if (source) *source = "DEBUGフレームの記録"; return saved; }
    auto whole = bits_from_hex(text(row, "frame_dw_hex"));
    if (whole.size() == 384) { if (source) *source = "全フレーム記録（デホワイトニング後）"; return whole.substr(r.first, r.length); }
    if (region == 0) { whole = bits_from_hex(text(row, "frame_rx_hex")); if (whole.size() == 384) { if (source) *source = "復調直後の記録（SWはホワイトニング対象外）"; return whole.substr(0, 20); } }
    const int raw = doc.frames[index].raw_index;
    if (region >= 3 && doc.aligned && raw >= 0 && static_cast<std::size_t>(raw) < doc.raw_frames.size()) {
        std::string out;
        for (unsigned char byte : doc.raw_frames[static_cast<std::size_t>(raw)]) for (int b = 7; b >= 0; --b) out += ((byte >> b) & 1) ? '1' : '0';
        if (out.size() == 288) { if (source) *source = "対応するraw録音（フレーム数一致）"; return out.substr(static_cast<std::size_t>((region - 3) * 144), 144); }
    }
    return "";
}

Json inspect(const Document& doc, std::size_t index) {
    if (index >= doc.frames.size()) throw std::out_of_range("フレーム番号が範囲外です");
    const auto& frame = doc.frames[index]; const auto& row = frame.row;
    Json result = {{"index", index}, {"kind", frame.kind}, {"csm", frame.csm}, {"csm_source", frame.csm_source}, {"csm_frame", frame.csm_frame}, {"recorded", row}, {"sections", Json::array()}};
    if (doc.codec == "dqpsk") { result["transport"] = "DQPSK"; return result; }
    const auto rx = bits_from_hex(text(row, "frame_rx_hex"));
    const auto role = frame_role(doc, index);
    result["allocation_source"] = role.from_bits ? "保存RICHビットの再解析" : "受信時のRICH解釈値";
    result["verified_kind"] = role_name(role);
    std::string whole;
    for (int i = 0; i < 5; ++i) {
        std::string source; const auto bits = section_bits(doc, index, i, &source); const auto& region = regions[static_cast<std::size_t>(i)];
        whole += bits.empty() ? std::string(static_cast<std::size_t>(region.length), '?') : bits;
        Json section = {{"name", region.name}, {"offset", region.first}, {"length", region.length}, {"bits", bits}, {"hex", hex_from_bits(bits)}, {"source", source}, {"received_bits", rx.size() == 384 ? rx.substr(region.first, region.length) : ""}};
        if (!bits.empty()) {
            auto input = bit_bytes(bits);
            if (i == 1) { PcRich r{}; pc_rich(input.data(), &r); section["decoded"] = {{"F", r.f}, {"M", r.m}, {"D", r.d}, {"Res1", r.res1}, {"Res2", r.res2}, {"parity", r.parity}, {"parityOK", r.parity_ok != 0}}; }
            else if (i == 2) { PcSacch s{}; if (pc_sacch(input.data(), nullptr, &s) == 0) section["decoded"] = {{"F", s.f}, {"Wr", s.wr}, {"msgType", s.msg_type}, {"callStat", s.call_stat}, {"userCode", s.user_code}, {"makerCode", s.maker_code}, {"crcOK", s.crc_ok != 0}, {"bitErrors", s.bit_errors}, {"crcRecv", bit_text(s.crc_recv)}, {"crcCalc", bit_text(s.crc_calc)}}; }
            else if (i >= 3) {
                const int f = role.f, mode = role.m;
                if (!role.valid) section["allocation"] = "RICH未確認・割当て不明";
                else if (f == 0) section["decoded"] = decode_tch(bits, i == 3);
                else if (f == 1 && (mode == 0 || mode == 4 || (mode == 1 && i == 3) || (mode == 2 && i == 4))) section["decoded"] = decode_tch(bits, false);
                else if (f == 1 && (mode == 3 || (mode == 1 && i == 4) || (mode == 2 && i == 3))) {
                    const auto codec = text(row, "codec");
                    const auto format = codec.empty() ? doc.codec : codec;
                    if (format == "ralcwi") section["allocation"] = "RALCWI音声（AMBE FECは適用しません）";
                    else if (format != "ambe2") section["allocation"] = "対応外の音声形式（AMBE FECは適用しません）";
                    else section["decoded"] = decode_voice(bits);
                } else section["allocation"] = mode == 5 ? "IDLE / 終話" : "割当て不明";
            }
        }
        if (i == 1 || i == 2) {
            struct Field { const char* label; const char* key; int first, length; };
            const std::vector<Field> layout = i == 1 ? std::vector<Field>{{"F", "F", 0, 2}, {"予約1", "Res1", 2, 2}, {"予約2", "Res2", 4, 2}, {"M", "M", 6, 6}, {"D", "D", 12, 2}, {"パリティ", "parity", 14, 2}}
                : std::vector<Field>{{"F", "F", 0, 1}, {"Wr", "Wr", 1, 2}, {"種別", "msgType", 3, 5}, {"通話識別", "callStat", 8, 2}, {"UC", "userCode", 10, 9}, {"メーカ", "makerCode", 19, 7}};
            const auto values = section.contains("decoded") ? section["decoded"] : row[i == 1 ? "rich" : "sacch"];
            section["fields"] = Json::array();
            section["field_coordinates"] = i == 1 ? "受信RICH内の相対bit位置（フレームbit20から）" : "SACCH復号後の情報bit位置（受信フレームの位置とは別）";
            for (const auto& field : layout) {
                const auto found = values.find(field.key); Json value = found != values.end() ? *found : Json();
                std::string field_bits(static_cast<std::size_t>(field.length), '?');
                if (i == 1 && !bits.empty()) field_bits = bits.substr(field.first, field.length);
                else if (i == 2 && value.is_number_integer() && value.get<long long>() >= 0 && value.get<long long>() < (1LL << field.length)) {
                    for (int k = 0; k < field.length; ++k) field_bits[static_cast<std::size_t>(k)] = ((value.get<long long>() >> (field.length - 1 - k)) & 1) ? '1' : '0';
                }
                section["fields"].push_back({{"label", field.label}, {"offset", field.first}, {"length", field.length}, {"bits", field_bits}, {"value", value}});
            }
        }
        result["sections"].push_back(std::move(section));
    }
    result["whole_bits"] = whole;
    result["received_bits"] = rx.size() == 384 ? rx : "";
    return result;
}

Json summarize(const Document& doc, const std::function<bool()>& cancelled) {
    const auto stopped = [&] { return cancelled && cancelled(); };
    if (stopped()) return nullptr;
    if (!doc.error.empty()) return {{"error", doc.error}};
    Json kinds = {{"CTRL", 0}, {"VOICE", 0}, {"VOICE+DATA", 0}, {"DATA", 0}, {"IDLE", 0}, {"UNKNOWN", 0}};
    Json checks = Json::object(), coverage = Json::object();
    for (const char* name : {"RICH", "SACCH", "PICH"}) checks[name] = {{"passed", 0}, {"failed", 0}, {"unknown", 0}};
    for (const auto& region : regions) coverage[region.name] = 0;
    struct Group { int region; std::string payload; std::vector<std::size_t> frames; };
    std::vector<Group> groups;
    std::map<std::pair<int, std::string>, std::size_t> grouped;
    struct Data { std::string payload; bool passed; };
    std::map<std::string, Data> cache;
    std::size_t data_frames = 0, checked = 0, passed = 0, unavailable = 0, rx_frames = 0, role_mismatches = 0;
    for (std::size_t index = 0; index < doc.frames.size(); ++index) {
        if (stopped()) return nullptr;
        const auto& frame = doc.frames[index]; const auto& row = frame.row;
        const auto role = frame_role(doc, index);
        const auto name = role_name(role); kinds[name] = kinds[name].get<std::size_t>() + 1;
        if (role.from_bits && name != frame.kind) ++role_mismatches;
        if (bits_from_hex(text(row, "frame_rx_hex")).size() == 384) ++rx_frames;
        const std::pair<const char*, const char*> recorded_checks[] = {{"rich", "parityOK"}, {"sacch", "crcOK"}, {"pich", "crcOK"}};
        const char* names[] = {"RICH", "SACCH", "PICH"};
        for (int c = 0; c < 3; ++c) {
            const auto& section = row[recorded_checks[c].first]; const auto flag_value = section.find(recorded_checks[c].second);
            const char* verdict = flag_value != section.end() && flag_value->is_boolean() ? (flag_value->get<bool>() ? "passed" : "failed") : "unknown";
            checks[names[c]][verdict] = checks[names[c]][verdict].get<std::size_t>() + 1;
        }
        bool contains_data = false;
        std::string paired[2];
        for (int r = 0; r < 5; ++r) {
            const auto bits = section_bits(doc, index, r);
            if (!bits.empty()) coverage[regions[r].name] = coverage[regions[r].name].get<std::size_t>() + 1;
            if (r < 3 || !data_region(role, r)) continue;
            contains_data = true;
            if (bits.empty()) { ++unavailable; continue; }
            auto cached = cache.find(bits);
            if (cached == cache.end()) {
                if (cache.size() >= 1024) cache.clear();
                const auto decoded = decode_tch(bits, false);
                if (!decoded.contains("crcOK")) { ++unavailable; continue; }
                cached = cache.emplace(bits, Data{decoded.value("payload_hex", ""), decoded["crcOK"].get<bool>()}).first;
            }
            ++checked;
            if (!cached->second.passed) continue;
            ++passed;
            paired[r - 3] = cached->second.payload;
            const auto key = std::make_pair(r, cached->second.payload);
            auto group = grouped.find(key);
            if (group == grouped.end()) {
                group = grouped.emplace(key, groups.size()).first;
                groups.push_back({r, cached->second.payload, {}});
            }
            groups[group->second].frames.push_back(index);
        }
        // Combine only two CRC-passing halves from this same frame. Never join
        // independent "most frequent" halves that may never have occurred together.
        if (!paired[0].empty() && !paired[1].empty()) {
            const auto key = std::make_pair(-1, paired[0] + paired[1]);
            auto group = grouped.find(key);
            if (group == grouped.end()) {
                group = grouped.emplace(key, groups.size()).first;
                groups.push_back({-1, key.second, {}});
            }
            groups[group->second].frames.push_back(index);
        }
        data_frames += contains_data;
    }
    if (stopped()) return nullptr;
    std::stable_sort(groups.begin(), groups.end(), [](const auto& a, const auto& b) {
        return a.frames.size() != b.frames.size() ? a.frames.size() > b.frames.size() : a.region < b.region;
    });
    Json payloads = Json::array();
    for (const auto& group : groups) {
        if (stopped()) return nullptr;
        payloads.push_back({{"region", group.region}, {"tch", group.region < 0 ? "TCH1+TCH2" : regions[group.region].name}, {"payload_hex", group.payload}, {"count", group.frames.size()}, {"frames", group.frames}, {"first", group.frames.front()}, {"last", group.frames.back()}});
    }
    return {{"total", doc.frames.size()}, {"kinds", kinds}, {"recorded_checks", checks}, {"bit_coverage", coverage}, {"received_frames", rx_frames},
            {"role_mismatches", role_mismatches}, {"data_frames", data_frames}, {"data_checked", checked}, {"data_passed", passed},
            {"data_failed", checked - passed}, {"data_unavailable", unavailable}, {"payloads", payloads}};
}
}  // namespace t98::keytool::anatomy
