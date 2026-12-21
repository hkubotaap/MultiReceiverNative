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
#include "dqpsk_gps.hpp"
#include <algorithm>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <map>
#include <memory>
#include <set>
#include "u8fs.hpp"
extern "C" {
#include "dqpsk_core.h"
}

namespace t98::keytool::anatomy {
namespace {
constexpr std::size_t max_bytes = 128 * 1024 * 1024, max_rows = 200000;
std::string hex(const uint8_t* data, std::size_t count) {
    std::string out; out.reserve(count * 2);
    for (std::size_t i = 0; i < count; ++i) { out += "0123456789ABCDEF"[data[i] >> 4]; out += "0123456789ABCDEF"[data[i] & 15]; }
    return out;
}
bool hex_ok(const std::string& s) { return !(s.size() % 2) && s.find_first_not_of("0123456789abcdefABCDEF") == std::string::npos; }
std::string identity(const Json& event) {
    std::set<std::string> csms;
    if (event.contains("identities") && event["identities"].is_array()) for (const auto& id : event["identities"]) {
        if (id.value("validated", false) && id.value("viterbi_errors", -1) == 0 && id.value("crc6_ok", false)) {
            const auto value = id.value("csm", Json());
            if (value.is_string() && valid_csm(value.get<std::string>())) csms.insert(value.get<std::string>());
        }
    }
    return csms.size() == 1 ? *csms.begin() : "";
}
void append(Document& doc, Json row, const std::string& payload, const std::string& csm, const std::string& source, double rate) {
    if (doc.frames.size() >= max_rows) throw std::runtime_error("DQPSKイベントが20万件を超えています。対象セッションを分割してください。");
    if (!hex_ok(payload)) throw std::runtime_error("DQPSKパケットのHEXが不正です。");
    row["dqpsk_hex"] = payload; row["source"] = source;
    const auto offset = row.value("sample_offset", Json());
    if (!offset.is_null() && (!offset.is_number_integer() || offset.get<int64_t>() < 0)) throw std::runtime_error("sample_offsetが不正です。");
    row["time_s"] = offset.is_number_integer() ? Json(offset.get<double>() / rate) : Json();
    Frame frame; frame.row = std::move(row); frame.csm = csm; frame.kind = payload.empty() ? "UNKNOWN" : "DATA";
    frame.csm_source = csm.empty() ? "" : "同じバーストのCRC6・BCD検査OK / Viterbi誤り0のPICH";
    doc.frames.push_back(std::move(frame));
}
void decode_burst(Document& doc, const Json& event, double rate) {
    const auto text = event.value("raw_bits_hex", "");
    const auto count = event.value("valid_bits", 0);
    if (!hex_ok(text) || count < 0 || static_cast<std::size_t>(count) > text.size() * 4 || text.size() > 2000000) throw std::runtime_error("保存バーストのビット数が不正です。");
    const auto bits_text = bits_from_hex(text);
    std::vector<uint8_t> bits(static_cast<std::size_t>(count));
    for (int i = 0; i < count; ++i) bits[i] = static_cast<uint8_t>(bits_text[i] == '1');
    std::vector<DqIdentity> ids(512); std::vector<uint8_t> packets(bits.size() / 8 + 16);
    std::vector<int> sizes(bits.size() / 48 + 4); int identities = 0, packet_count = 0, failures = 0;
    if (dqc_decode_bits(bits.data(), count, ids.data(), static_cast<int>(ids.size()), &identities,
                        packets.data(), static_cast<int>(packets.size()), sizes.data(), static_cast<int>(sizes.size()), &packet_count, &failures) < 0)
        throw std::runtime_error("DQPSKバーストを解析できません。");
    std::set<std::string> csms;
    for (int i = 0; i < identities; ++i) if (ids[i].validated) csms.insert(ids[i].csm);
    const auto csm = csms.size() == 1 ? *csms.begin() : "";
    std::size_t at = 0;
    for (int i = 0; i < packet_count; ++i) {
        append(doc, {{"event", "packet"}, {"sample_offset", event.value("sample_offset", Json())}}, hex(packets.data() + at, sizes[i]), csm, "保存バーストをCで再解析", rate);
        at += static_cast<std::size_t>(sizes[i]);
    }
    if (!packet_count) append(doc, event, "", csm, "保存バーストをCで再解析（有効パケットなし）", rate);
    doc.header["crc_failures"] = doc.header.value("crc_failures", 0) + failures;
}
struct Replay {
    Document& doc; double rate;
    static void burst(void* context, const DqBurst* b) noexcept {
        auto& self = *static_cast<Replay*>(context);
        try {
            std::set<std::string> csms; for (int i = 0; i < b->identity_count; ++i) if (b->identities[i].validated) csms.insert(b->identities[i].csm);
            const auto csm = csms.size() == 1 ? *csms.begin() : "";
            std::size_t at = 0;
            for (int i = 0; i < b->packet_count; ++i) {
                append(self.doc, {{"event", "packet"}, {"sample_offset", b->sample_offset}}, hex(b->packets + at, b->packet_sizes[i]), csm, "channel.cf32をCで再復調", self.rate);
                at += static_cast<std::size_t>(b->packet_sizes[i]);
            }
            if (!b->packet_count) append(self.doc, {{"event", "burst"}, {"sample_offset", b->sample_offset}, {"cfo_hz", b->cfo_hz}, {"concentration", b->concentration}}, "", csm, "channel.cf32をCで再復調（有効パケットなし）", self.rate);
            self.doc.header["crc_failures"] = self.doc.header.value("crc_failures", 0) + b->crc_failures;
        } catch (const std::exception& e) { self.doc.error = e.what(); }
    }
};
}

Document load_dqpsk(const std::string& metadata, bool replay_iq, const std::function<bool()>& cancelled) {
    Document doc; doc.codec = "dqpsk";
    const auto stopped = [&] { if (cancelled && cancelled()) doc.cancelled = true; return doc.cancelled; };
    try {
        auto path = std::filesystem::path(P(metadata));
        if (std::filesystem::is_directory(path)) path /= "metadata.json";
        const auto root = path.parent_path(); doc.edu = path.u8string(); doc.raw = root.u8string();
        if (stopped()) return doc;
        if (std::filesystem::file_size(path) > 1024 * 1024) throw std::runtime_error("メタデータが大きすぎます。");
        std::ifstream in(path); Json meta; in >> meta;
        if (!meta.is_object()) throw std::runtime_error("DQPSKメタデータが不正です。");
        const auto rate = meta.value("sample_rate_hz", 38400.0);
        if (!std::isfinite(rate) || rate <= 0) throw std::runtime_error("サンプリングレートが不正です。");
        doc.recording = meta; doc.recording["freq_hz"] = meta.value("frequency_hz", Json());
        doc.header = {{"transport", "DQPSK"}, {"source", replay_iq ? "IQ再復調" : "保存イベント"}, {"crc_failures", 0}};
        if (replay_iq) {
            if (rate != 38400 || meta.value("format", "") != "complex64_le_I+jQ") throw std::runtime_error("IQ再解析は38.4kHz・complex64_le_I+jQ形式に対応しています。");
            const auto iq_path = root / "channel.cf32";
            const auto bytes = std::filesystem::file_size(iq_path);
            if (bytes % 8) throw std::runtime_error("IQファイルの末尾が不完全です。");
            std::ifstream iq(iq_path, std::ios::binary); if (!iq) throw std::runtime_error("IQファイルを開けません。");
            Replay context{doc, rate};
            std::unique_ptr<DqReceiver, decltype(&dqr_free)> receiver(dqr_new(&Replay::burst, nullptr, &context), &dqr_free);
            if (!receiver) throw std::runtime_error("DQPSK復調器を作成できません。");
            std::vector<float> block(8192);
            while (iq.read(reinterpret_cast<char*>(block.data()), block.size() * sizeof(float)) || iq.gcount()) {
                if (stopped()) return doc;
                const auto count = static_cast<int>(iq.gcount() / sizeof(float));
                for (int i = 0; i < count; ++i) if (!std::isfinite(block[i])) throw std::runtime_error("IQデータに非有限値があります。");
                if (dqr_feed(receiver.get(), block.data(), count / 2) < 0) throw std::runtime_error("IQ復調に失敗しました。");
                if (!doc.error.empty()) return doc;
            }
            if (!iq.eof()) throw std::runtime_error("IQファイルの読み込みに失敗しました。");
            dqr_close(receiver.get());
        } else {
            std::vector<Json> events; std::map<int64_t, std::string> csms; std::set<int64_t> packet_offsets;
            const auto log_path = root / "analysis.jsonl";
            if (std::filesystem::exists(log_path)) {
                if (std::filesystem::file_size(log_path) > max_bytes) throw std::runtime_error("イベント記録が128MBを超えています。");
                std::ifstream log(log_path, std::ios::binary); std::string line;
                while (std::getline(log, line)) {
                    if (stopped()) return doc;
                    if (line.empty()) continue;
                    auto event = Json::parse(line, nullptr, false);
                    if (!event.is_object()) { ++doc.malformed; continue; }
                    const auto type = event.value("event", ""); if (type != "packet" && type != "burst") continue;
                    const auto offset = event.value("sample_offset", Json());
                    if (!offset.is_number_integer() || offset.get<int64_t>() < 0) { ++doc.malformed; continue; }
                    if (type == "packet") packet_offsets.insert(offset.get<int64_t>());
                    else csms[offset.get<int64_t>()] = identity(event);
                    events.push_back(std::move(event));
                    if (events.size() > max_rows) throw std::runtime_error("DQPSKイベントが20万件を超えています。");
                }
            }
            for (const auto& event : events) {
                if (stopped()) return doc;
                const auto offset = event["sample_offset"].get<int64_t>();
                if (event["event"] == "packet") append(doc, event, event.value("packet_hex", ""), csms[offset], "analysis.jsonlのパケット（チェックサムを再検証）", rate);
                else if (!packet_offsets.count(offset)) decode_burst(doc, event, rate);
            }
            const auto stream_path = root / "validated.rtcm3";
            const bool has_packets = std::any_of(doc.frames.begin(), doc.frames.end(), [](const Frame& frame) { return frame.kind == "DATA"; });
            if (!has_packets && std::filesystem::exists(stream_path) && std::filesystem::file_size(stream_path)) {
                if (std::filesystem::file_size(stream_path) > max_bytes) throw std::runtime_error("RTCMファイルが128MBを超えています。");
                std::ifstream stream(stream_path, std::ios::binary); const std::vector<uint8_t> bytes((std::istreambuf_iterator<char>(stream)), {});
                append(doc, {{"event", "stream"}, {"sample_offset", nullptr}}, hex(bytes.data(), bytes.size()), "", "validated.rtcm3（時刻対応は未記録）", rate);
            }
            if (doc.malformed) doc.warnings.push_back("不正・未完了のイベント行を除外しました。パケット間は連結しません。");
        }
    } catch (const std::exception& e) { doc.error = e.what(); }
    return doc;
}
}
