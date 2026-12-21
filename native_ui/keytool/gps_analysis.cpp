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
#include "gps_analysis.hpp"
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <limits>
#include <map>
#include <optional>
#include <stdexcept>

namespace t98::keytool::anatomy {
namespace {
using Bytes = std::vector<uint8_t>;
constexpr double pi = 3.14159265358979323846;
struct Bits {
    const Bytes& data; std::size_t pos = 0;
    uint64_t u(int count) {
        if (count < 0 || count > 63 || pos + count > data.size() * 8) throw std::runtime_error("メッセージ内のフィールドが途中で終わっています");
        uint64_t value = 0;
        for (int i = 0; i < count; ++i, ++pos) value = (value << 1) | ((data[pos / 8] >> (7 - pos % 8)) & 1);
        return value;
    }
    int64_t s(int count) { const auto value = u(count); return value & (1ULL << (count - 1)) ? -static_cast<int64_t>((1ULL << count) - value) : static_cast<int64_t>(value); }
};
uint32_t crc24q(const Bytes& data, std::size_t first, std::size_t end) {
    uint32_t crc = 0;
    for (std::size_t i = first; i < end; ++i) {
        crc ^= static_cast<uint32_t>(data[i]) << 16;
        for (int bit = 0; bit < 8; ++bit) { crc <<= 1; if (crc & 0x1000000) crc ^= 0x1864CFB; }
    }
    return crc & 0xffffff;
}
std::string hex(const Bytes& bytes, std::size_t first, std::size_t end) {
    std::string out; out.reserve((end - first) * 2);
    for (std::size_t i = first; i < end; ++i) { out += "0123456789ABCDEF"[bytes[i] >> 4]; out += "0123456789ABCDEF"[bytes[i] & 15]; }
    return out;
}
std::optional<double> numeric(const std::string& text) {
    if (text.empty() || text.find_first_not_of("0123456789.+-") != std::string::npos) return std::nullopt;
    char* end = nullptr; const double value = std::strtod(text.c_str(), &end);
    return end == text.c_str() + text.size() && std::isfinite(value) ? std::optional<double>(value) : std::nullopt;
}
std::optional<int> integer(const std::string& text) {
    if (text.empty() || text.find_first_not_of("0123456789") != std::string::npos) return std::nullopt;
    const auto value = numeric(text); return value && *value <= 1000000 ? std::optional<int>(static_cast<int>(*value)) : std::nullopt;
}
bool coordinates(double lat, double lon) { return std::isfinite(lat) && std::isfinite(lon) && std::abs(lat) <= 90 && std::abs(lon) <= 180; }
std::optional<double> nmea_coord(const std::string& value, const std::string& direction, bool latitude) {
    const auto number = numeric(value);
    if (!number || *number < 0 || (latitude ? direction != "N" && direction != "S" : direction != "E" && direction != "W")) return std::nullopt;
    const double degrees = std::floor(*number / 100), minutes = *number - degrees * 100;
    const double result = degrees + minutes / 60;
    if (minutes >= 60 || result > (latitude ? 90 : 180)) return std::nullopt;
    return direction == "S" || direction == "W" ? -result : result;
}
std::vector<std::string> comma_fields(const std::string& text) {
    std::vector<std::string> out; std::size_t first = 0;
    for (std::size_t i = 0; i <= text.size(); ++i) if (i == text.size() || text[i] == ',') { out.push_back(text.substr(first, i - first)); first = i + 1; }
    return out;
}
Json decode_nmea(const std::string& sentence) {
    const auto fields = comma_fields(sentence); const auto type = fields.front();
    Json out = {{"sentence", type}, {"position_kind", "receiver"}, {"position_valid", false}};
    if (type.size() != 5) return out;
    const auto suffix = type.substr(2);
    if (suffix == "GGA" && fields.size() >= 11) {
        const auto lat = nmea_coord(fields[2], fields[3], true), lon = nmea_coord(fields[4], fields[5], false);
        const auto fix = integer(fields[6]);
        out["utc_time"] = fields[1]; out["fix_quality"] = fix ? Json(*fix) : Json();
        out["satellites"] = integer(fields[7]) ? Json(*integer(fields[7])) : Json();
        out["hdop"] = numeric(fields[8]) ? Json(*numeric(fields[8])) : Json();
        if (lat && lon) { out["lat"] = *lat; out["lon"] = *lon; }
        out["fix_valid"] = fix && *fix >= 1 && *fix <= 5;
        out["position_valid"] = lat && lon && out["fix_valid"].get<bool>();
        if (fields[10] == "M") {
            const auto altitude = numeric(fields[9]); if (altitude) { out["height_m"] = *altitude; out["height_reference"] = "MSL"; }
            if (altitude && fields.size() > 12 && fields[12] == "M") { const auto geoid = numeric(fields[11]); if (geoid) { out["geoid_separation_m"] = *geoid; out["ellipsoid_height_m"] = *altitude + *geoid; } }
        }
    } else if (suffix == "RMC" && fields.size() >= 10) {
        const auto lat = nmea_coord(fields[3], fields[4], true), lon = nmea_coord(fields[5], fields[6], false);
        const std::string mode = fields.size() >= 13 ? fields[12] : "";
        const bool mode_valid = mode.empty() || mode == "A" || mode == "D" || mode == "F" || mode == "R" || mode == "P";
        out["utc_time"] = fields[1]; out["utc_date_ddmmyy"] = fields[9]; out["navigation_status"] = fields[2]; out["mode"] = mode;
        out["fix_valid"] = fields[2] == "A" && mode_valid;
        if (lat && lon) { out["lat"] = *lat; out["lon"] = *lon; }
        out["position_valid"] = lat && lon && out["fix_valid"].get<bool>();
        const auto speed = numeric(fields[7]), course = numeric(fields[8]);
        if (speed && *speed >= 0) out["speed_m_s"] = *speed * 0.514444444444;
        if (course && *course >= 0 && *course <= 360) out["course_deg"] = *course;
    }
    return out;
}
std::string rtcm_name(int type) {
    if (type == 1005 || type == 1006) return "基準局ARP座標";
    if (type >= 1001 && type <= 1004) return "GPS観測量";
    if (type >= 1009 && type <= 1012) return "GLONASS観測量";
    if (type == 1033) return "基準局の受信機・アンテナ情報";
    if (type / 10 >= 107 && type / 10 <= 113 && type % 10 >= 1 && type % 10 <= 7) return "MSM観測量";
    return "RTCM3";
}
bool ecef(Json& out, double x, double y, double z) {
    const double a = 6378137, f = 1 / 298.257223563, e2 = f * (2 - f), p = std::hypot(x, y);
    if (std::hypot(p, z) < 1) return false;
    double lat = 0, height = 0;
    if (p < 1e-8) { lat = std::copysign(pi / 2, z); height = std::abs(z) - a * (1 - f); }
    else {
        lat = std::atan2(z, p * (1 - e2));
        for (int i = 0; i < 10; ++i) {
            const double n = a / std::sqrt(1 - e2 * std::sin(lat) * std::sin(lat));
            height = p / std::cos(lat) - n;
            if (std::abs(n + height) < 1e-8) return false;
            lat = std::atan2(z, p * (1 - e2 * n / (n + height)));
        }
        const double n = a / std::sqrt(1 - e2 * std::sin(lat) * std::sin(lat)); height = p / std::cos(lat) - n;
    }
    const double latitude = lat * 180 / pi, longitude = std::atan2(y, x) * 180 / pi;
    if (!coordinates(latitude, longitude) || !std::isfinite(height)) return false;
    out["lat"] = latitude; out["lon"] = longitude; out["height_m"] = height; out["height_reference"] = "ellipsoid";
    return true;
}
Json decode_rtcm(const Bytes& body) {
    Json out = {{"position_valid", false}, {"field_layout_ok", false}};
    try {
        Bits bits{body}; const int type = static_cast<int>(bits.u(12)); out["type"] = type;
        if (type == 1005 || type == 1006) {
            if (body.size() != static_cast<std::size_t>(type == 1005 ? 19 : 21)) throw std::runtime_error("RTCM基準局座標の長さが一致しません");
            out["station"] = bits.u(12); out["itrf_year"] = bits.u(6);
            const bool gps = bits.u(1) != 0, glonass = bits.u(1) != 0, galileo = bits.u(1) != 0;
            out["gps"] = gps; out["glonass"] = glonass; out["galileo"] = galileo; out["reference_station"] = bits.u(1) != 0;
            const double x = bits.s(38) * 1e-4; bits.u(2);
            const double y = bits.s(38) * 1e-4; bits.u(2);
            const double z = bits.s(38) * 1e-4;
            out["ecef_x_m"] = x; out["ecef_y_m"] = y; out["ecef_z_m"] = z;
            if (type == 1006) out["antenna_height_m"] = bits.u(16) * 1e-4;
            out["position_kind"] = "reference_station_ARP";
            out["position_valid"] = ecef(out, x, y, z);
        } else if (type >= 1001 && type <= 1004) {
            out["station"] = bits.u(12); out["epoch_s"] = bits.u(30) * .001; out["time_system"] = "GPST";
            out["multiple_message"] = bits.u(1) != 0; out["satellites"] = bits.u(5);
        } else if (type / 10 >= 107 && type / 10 <= 113 && type % 10 >= 1 && type % 10 <= 7) {
            out["station"] = bits.u(12); out["epoch"] = bits.u(30); out["multiple_message"] = bits.u(1) != 0;
            bits.u(3 + 7 + 2 + 2 + 1 + 3);
            int satellites = 0, signals = 0;
            for (int i = 0; i < 64; ++i) satellites += bits.u(1) != 0;
            for (int i = 0; i < 32; ++i) signals += bits.u(1) != 0;
            static const char* systems[] = {"GPS", "GLONASS", "Galileo", "SBAS", "QZSS", "BeiDou", "NavIC"};
            out["system"] = systems[type / 10 - 107]; out["msm"] = type % 10; out["satellites"] = satellites; out["signals"] = signals;
        }
        out["field_layout_ok"] = true;
    } catch (const std::exception& e) { out["parse_error"] = e.what(); }
    return out;
}
uint32_t le32(const Bytes& data, std::size_t at) {
    if (at + 4 > data.size()) throw std::runtime_error("UBXのフィールドが短すぎます");
    return static_cast<uint32_t>(data[at]) | static_cast<uint32_t>(data[at + 1]) << 8 | static_cast<uint32_t>(data[at + 2]) << 16 | static_cast<uint32_t>(data[at + 3]) << 24;
}
double signed32(const Bytes& data, std::size_t at) {
    const auto value = le32(data, at); return value & 0x80000000u ? -static_cast<double>(0x100000000ULL - value) : static_cast<double>(value);
}
struct Fix { uint32_t tow; bool valid; std::size_t frame; };
Json decode_ubx(int cls, int id, const Bytes& body, std::optional<Fix>& fix, std::size_t frame) {
    Json out = {{"class", cls}, {"id", id}, {"position_kind", "receiver"}, {"position_valid", false}};
    if (cls != 1) return out;
    if ((id == 7 && body.size() != 84 && body.size() != 92) || (id == 2 && body.size() != 28) || (id == 3 && body.size() != 16)) {
        if (id == 7 || id == 2 || id == 3) { out["parse_error"] = "UBXの対応メッセージ長と一致しません"; fix.reset(); }
        return out;
    }
    if (id == 7 || id == 2 || id == 3) {
        const auto tow = le32(body, 0); out["iTOW_ms"] = tow;
        if (id == 7 || id == 3) {
            const int type = body[id == 7 ? 20 : 4], flags = body[id == 7 ? 21 : 5];
            const bool valid = (flags & 1) && (type == 2 || type == 3 || type == 4) && (id != 7 || !(body[78] & 1));
            out["fix_type"] = type; out["gnssFixOK"] = (flags & 1) != 0; out["fix_valid"] = valid;
            fix = Fix{tow, valid, frame};
            if (id == 3) return out;
        } else {
            out["fix_valid"] = nullptr;
            if (fix && tow < 604800000 && fix->tow < 604800000 && (static_cast<uint64_t>(tow) + 604800000 - fix->tow) % 604800000 <= 1000) {
                out["fix_valid"] = fix->valid; out["fix_source_frame"] = fix->frame;
            } else out["fix_note"] = "同時刻付近の先行NAV-STATUS/PVTがなく、fix状態は未確認です";
        }
        const double lon = signed32(body, id == 7 ? 24 : 4) * 1e-7, lat = signed32(body, id == 7 ? 28 : 8) * 1e-7;
        out["lat"] = lat; out["lon"] = lon;
        out["height_m"] = signed32(body, id == 7 ? 32 : 12) * .001; out["height_reference"] = "ellipsoid";
        out["height_msl_m"] = signed32(body, id == 7 ? 36 : 16) * .001;
        out["h_accuracy_m"] = le32(body, id == 7 ? 40 : 20) * .001;
        out["v_accuracy_m"] = le32(body, id == 7 ? 44 : 24) * .001;
        out["position_valid"] = coordinates(lat, lon) && out["fix_valid"].is_boolean() && out["fix_valid"].get<bool>();
        if (id == 7) {
            out["invalidLlh"] = (body[78] & 1) != 0;
            out["satellites"] = body[23]; out["utc_valid"] = (body[11] & 3) == 3;
            char utc[48]; std::snprintf(utc, sizeof utc, "%04d-%02d-%02d %02d:%02d:%02d", body[4] | body[5] << 8, body[6], body[7], body[8], body[9], body[10]); out["utc"] = utc;
            out["carrier_solution"] = (body[21] >> 6) & 3;
        }
    }
    return out;
}
std::string ubx_name(int cls, int id) {
    if (cls == 1) { if (id == 7) return "NAV-PVT"; if (id == 2) return "NAV-POSLLH"; if (id == 3) return "NAV-STATUS"; if (id == 0x35) return "NAV-SAT"; }
    char out[24]; std::snprintf(out, sizeof out, "%02X-%02X", cls, id); return out;
}
struct Span { std::size_t offset, frame; double time; };
struct Segment { Bytes data; std::vector<Span> spans; };
struct Scanner {
    const Document& doc;
    const std::function<bool()>& cancelled;
    std::size_t limit;
    Json messages = Json::array();
    bool truncated = false, aborted = false;
    void add(const Segment& segment, std::size_t at, std::size_t end, const char* protocol, std::string type, std::string name, const char* status, Json fields) {
        if (messages.size() >= limit) { truncated = true; return; }
        const auto owner = [&](std::size_t offset) -> const Span& {
            auto p = std::upper_bound(segment.spans.begin(), segment.spans.end(), offset, [](std::size_t value, const Span& span) { return value < span.offset; });
            return *(p - 1);
        };
        const auto& first = owner(at); const auto& last = owner(end - 1);
        messages.push_back({{"protocol", protocol}, {"type", type}, {"name", name}, {"status", status}, {"frame", first.frame}, {"end_frame", last.frame}, {"time_s", first.time}, {"length", end - at}, {"csm", doc.frames[first.frame].csm}, {"raw_hex", hex(segment.data, at, end)}, {"fields", std::move(fields)}});
        if (doc.codec == "dqpsk") {
            const auto& row = doc.frames[first.frame].row;
            messages.back()["sample_offset"] = row.value("sample_offset", Json());
            messages.back()["time_s"] = row.value("time_s", Json());
            messages.back()["source"] = row.value("source", "");
        }
    }
    void scan(const Segment& segment) {
        const auto& data = segment.data; std::optional<Fix> ubx_fix;
        for (std::size_t i = 0; i < data.size() && !truncated;) {
            if (cancelled && cancelled()) { aborted = true; return; }
            if (data[i] == 0xd3 && i + 3 <= data.size() && !(data[i + 1] & 0xfc)) {
                const std::size_t size = ((data[i + 1] & 3) << 8) | data[i + 2], end = i + size + 6;
                const int type = i + 5 <= data.size() ? data[i + 3] << 4 | data[i + 4] >> 4 : 0;
                if (size >= 2 && end <= data.size()) {
                    const auto crc = static_cast<uint32_t>(data[end - 3]) << 16 | static_cast<uint32_t>(data[end - 2]) << 8 | data[end - 1];
                    if (crc24q(data, i, end - 3) == crc) {
                        const Bytes body(data.begin() + i + 3, data.begin() + end - 3);
                        add(segment, i, end, "RTCM3", std::to_string(type), rtcm_name(type), "ok", decode_rtcm(body)); i = end; continue;
                    }
                    if ((type == 1005 && size == 19) || (type == 1006 && size == 21)) add(segment, i, end, "RTCM3", std::to_string(type), rtcm_name(type), "crc_ng", Json::object());
                } else if (size >= 8 && end > data.size() && i + 5 <= data.size() && ((type >= 1001 && type <= 1300) || type >= 4001))
                    add(segment, i, data.size(), "RTCM3", std::to_string(type), rtcm_name(type), "incomplete", {{"declared_length", size + 6}});
            } else if (data[i] == '$' && i + 7 <= data.size() && data[i + 6] == ',') {
                bool header = true; for (std::size_t k = i + 1; k < i + 6; ++k) header = header && data[k] >= 'A' && data[k] <= 'Z';
                if (header) {
                    std::size_t star = i + 7;
                    while (star < data.size() && star - i < 256 && data[star] >= 32 && data[star] <= 126 && data[star] != '*') ++star;
                    const std::string type(data.begin() + i + 1, data.begin() + i + 6);
                    const auto nibble = [](uint8_t c) { return c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1; };
                    if (star + 2 < data.size() && data[star] == '*' && nibble(data[star + 1]) >= 0 && nibble(data[star + 2]) >= 0) {
                        uint8_t check = 0; for (std::size_t k = i + 1; k < star; ++k) check ^= data[k];
                        const bool ok = check == nibble(data[star + 1]) * 16 + nibble(data[star + 2]);
                        const std::string sentence(data.begin() + i + 1, data.begin() + star);
                        add(segment, i, star + 3, "NMEA", type, type, ok ? "ok" : "crc_ng", ok ? decode_nmea(sentence) : Json::object());
                        i = star + 3; continue;
                    }
                    if ((star == data.size() || (star < data.size() && data[star] == '*' && star + 2 >= data.size())) && star - i < 256)
                        add(segment, i, data.size(), "NMEA", type, type, "incomplete", Json::object());
                }
            } else if (data[i] == 0xb5 && i + 6 <= data.size() && data[i + 1] == 0x62) {
                const int cls = data[i + 2], id = data[i + 3]; const std::size_t size = data[i + 4] | data[i + 5] << 8, end = i + size + 8;
                char type[8]; std::snprintf(type, sizeof type, "%02X%02X", cls, id);
                if (end <= data.size()) {
                    uint8_t a = 0, b = 0; for (std::size_t k = i + 2; k < end - 2; ++k) { a = static_cast<uint8_t>(a + data[k]); b = static_cast<uint8_t>(b + a); }
                    const bool ok = a == data[end - 2] && b == data[end - 1]; Json fields = Json::object();
                    if (ok) {
                        auto p = std::upper_bound(segment.spans.begin(), segment.spans.end(), i, [](std::size_t value, const Span& span) { return value < span.offset; });
                        fields = decode_ubx(cls, id, Bytes(data.begin() + i + 6, data.begin() + end - 2), ubx_fix, (p - 1)->frame);
                    } else ubx_fix.reset();
                    add(segment, i, end, "UBX", type, ubx_name(cls, id), ok ? "ok" : "crc_ng", std::move(fields));
                    if (ok) { i = end; continue; }
                } else if (cls == 1 && (id == 2 || id == 3 || id == 7)) add(segment, i, data.size(), "UBX", type, ubx_name(cls, id), "incomplete", {{"declared_length", size + 8}});
            }
            ++i;
        }
    }
};
}  // namespace

Json analyze_gps(const Document& doc, const std::function<bool()>& cancelled, std::size_t limit) {
    const auto stopped = [&] { return cancelled && cancelled(); };
    if (stopped()) return nullptr;
    if (doc.cancelled) return nullptr;
    if (!doc.error.empty()) return {{"error", doc.error}};
    if (doc.malformed && doc.codec != "dqpsk") return {{"error", "不正なJSON行があり、連続ストリームの対応を確認できません。修復した記録で解析してください。"}};
    limit = std::max<std::size_t>(1, std::min<std::size_t>(20000, limit));
    Scanner scanner{doc, cancelled, limit}; Segment segment;
    std::size_t data_frames = 0, data_bytes = 0, parts = 0, gaps = 0; double lost = 0;
    std::string previous_csm; std::optional<int> previous_user;
    auto close = [&] { if (!segment.data.empty()) { scanner.scan(segment); ++parts; segment = {}; } };
    for (std::size_t index = 0; index < doc.frames.size(); ++index) {
        if (stopped() || scanner.aborted) return nullptr;
        if (scanner.truncated) break;
        const auto& frame = doc.frames[index]; const auto& row = frame.row;
        if (doc.codec == "dqpsk") {
            const auto text = row.value("dqpsk_hex", ""); Bytes bytes;
            for (std::size_t i = 0; i + 1 < text.size(); i += 2) bytes.push_back(static_cast<uint8_t>(std::stoul(text.substr(i, 2), nullptr, 16)));
            if (!bytes.empty()) {
                Segment packet; packet.data = std::move(bytes); packet.spans.push_back({0, index, 0});
                data_bytes += packet.data.size(); ++data_frames; ++parts; scanner.scan(packet);
            }
            continue;
        }
        const auto role = frame_role(doc, index);
        int missed = 0;
        if (row.contains("missed") && row["missed"].is_number_integer()) missed = static_cast<int>(std::clamp<int64_t>(row["missed"].get<int64_t>(), 0, 1000000));
        lost += missed;
        std::optional<int> user;
        const auto& sacch = row["sacch"];
        if (role.valid && sacch.value("crcOK", Json()).is_boolean() && sacch["crcOK"].get<bool>() && sacch.contains("userCode") && sacch["userCode"].is_number_integer()) {
            const auto code = sacch["userCode"].get<int64_t>(); if (code >= 0 && code <= 511) user = static_cast<int>(code);
        }
        const bool csm_change = !previous_csm.empty() && !frame.csm.empty() && previous_csm != frame.csm;
        const bool sender_change = csm_change || (previous_user && user && previous_user != user);
        if (missed || sender_change) { close(); ++gaps; }
        if (csm_change) previous_user.reset();
        if (!frame.csm.empty()) previous_csm = frame.csm;
        if (user) previous_user = user;
        const auto codec = row.value("codec", Json());
        const bool supported = codec.is_null() ? doc.codec == "ambe2" || doc.codec == "ralcwi" : codec.is_string() && (codec == "ambe2" || codec == "ralcwi");
        Bytes bytes;
        bool complete = role.valid && role.f == 1 && (role.m == 0 || role.m == 1 || role.m == 2 || role.m == 4) && supported;
        if (complete) for (int region = 3; region <= 4; ++region) {
            if ((role.m == 1 && region == 4) || (role.m == 2 && region == 3)) continue;
            const auto bits = section_bits(doc, index, region);
            if (bits.size() != 144) { complete = false; break; }
            for (std::size_t i = 0; i < bits.size(); i += 8) { uint8_t byte = 0; for (int b = 0; b < 8; ++b) byte = static_cast<uint8_t>((byte << 1) | (bits[i + b] == '1')); bytes.push_back(byte); }
        }
        if (!complete) { close(); continue; }
        segment.spans.push_back({segment.data.size(), index, (index + lost) * .08});
        segment.data.insert(segment.data.end(), bytes.begin(), bytes.end()); ++data_frames; data_bytes += bytes.size();
    }
    close(); if (stopped() || scanner.aborted) return nullptr;
    Json counts = {{"ok", 0}, {"crc_ng", 0}, {"incomplete", 0}}, positions = Json::array();
    std::map<std::string, std::size_t> latest;
    for (std::size_t i = 0; i < scanner.messages.size(); ++i) {
        const auto& message = scanner.messages[i]; const auto status = message["status"].get<std::string>(); counts[status] = counts[status].get<std::size_t>() + 1;
        const auto& fields = message["fields"];
        if (status != "ok" || !fields.value("position_valid", false)) continue;
        const auto kind = fields.value("position_kind", "receiver");
        const auto key = message["csm"].get<std::string>() + ":" + message["protocol"].get<std::string>() + ":" + kind + ":" + fields.value("station", Json()).dump();
        latest[key] = i;
    }
    for (const auto& entry : latest) {
        const auto& message = scanner.messages[entry.second]; const auto& fields = message["fields"];
        positions.push_back({{"message", entry.second}, {"frame", message["frame"]}, {"protocol", message["protocol"]}, {"csm", message["csm"]}, {"kind", fields.value("position_kind", "receiver")}, {"station", fields.value("station", Json())}, {"lat", fields["lat"]}, {"lon", fields["lon"]}, {"height_m", fields.value("height_m", Json())}, {"height_reference", fields.value("height_reference", "")}});
    }
    return {{"transport", doc.codec == "dqpsk" ? "pi/4-DQPSK PN9 RTCM" : "4FSK uncoded TCH"}, {"data_frames", data_frames}, {"data_bytes", data_bytes}, {"segments", parts}, {"boundaries", gaps}, {"truncated", scanner.truncated}, {"limit", limit}, {"counts", counts}, {"messages", scanner.messages}, {"positions", positions}};
}
}  // namespace t98::keytool::anatomy
