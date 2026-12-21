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
#include "anatomy_window.hpp"
#include <windows.h>
#include <shellapi.h>
#include <algorithm>
#include <functional>
#include <set>
#include <cstdio>
#include <filesystem>
#include "imgui.h"
#include "gps_analysis.hpp"
#include "gps_recording_search.hpp"
#include "detail_index.hpp"
#include "dqpsk_gps.hpp"
#include "permit_list_filter.hpp"
#include "recording_files.hpp"
#include "tables.hpp"
#include "u8fs.hpp"

namespace t98::keytool {
namespace {
using Json = anatomy::Json;
const ImVec4 accents[] = {{1.f, .68f, .34f, 1}, {.76f, .65f, 1.f, 1}, {.36f, .72f, 1.f, 1}, {.32f, .88f, .69f, 1}, {.36f, .83f, .91f, 1}};
const ImVec4 muted{.61f, .68f, .78f, 1}, good{.39f, .89f, .66f, 1}, bad{1.f, .49f, .49f, 1};
std::string show(const Json& value) { return value.is_null() ? "未記録" : value.is_string() ? value.get<std::string>() : value.is_boolean() ? (value.get<bool>() ? "OK" : "NG") : value.dump(); }
std::string field(const Json& value, const char* key) { return value.contains(key) ? show(value[key]) : "未記録"; }
std::string spaced_hex(const std::string& hex) {
    std::string out; for (std::size_t i = 0; i < hex.size(); i += 2) { if (i) out += ' '; out += hex.substr(i, 2); } return out;
}
std::string find_raw(const std::string& data, const std::string& edu) {
    if (file_name(edu) == "metadata.json") return std::filesystem::path(P(edu)).parent_path().u8string();
    const auto base = recording_base(edu), day = day_folder(base);
    const auto root = std::filesystem::path(P(layout_for(data).raw));
    for (const auto& path : {root / P(day) / P(base + ".t98raw"), root / P(base + ".t98raw")}) {
        std::error_code ec; if (std::filesystem::is_regular_file(path, ec)) return path.u8string();
    }
    return "";
}
std::string capture_name(const std::string& file) {
    return file_name(file) == "metadata.json" ? file_name(std::filesystem::path(P(file)).parent_path().u8string()) + " [DQPSK]" : file_name(file);
}
constexpr int kGpsIndexVersion = 1;   // raise it when the GPS analysis or the index fields change: older cached rows are then read again
std::string capture_date(const std::string& file) {   // "yyyyMMdd" of a recording (a DQPSK session by its folder name), else ""
    const auto name = capture_name(file);
    return name.size() >= 8 && std::all_of(name.begin(), name.begin() + 8, [](unsigned char c) { return c >= '0' && c <= '9'; }) ? name.substr(0, 8) : std::string();
}
std::string day_text(const std::string& day) { return day.size() == 8 ? day.substr(0, 4) + "-" + day.substr(4, 2) + "-" + day.substr(6, 2) : day; }
std::vector<FileEntry> capture_files(const std::string& data, int transport = 0) {
    auto files = transport == 2 ? std::vector<FileEntry>{} : list_files(layout_for(data).edu, ".jsonl");
    if (transport != 1) for (const auto& entry : list_files((std::filesystem::path(P(data)) / "dqpsk").u8string(), ".json"))
        if (file_name(entry.path) == "metadata.json") files.push_back(entry);
    return files;
}
void json_fields(const Json& object) {
    if (!object.is_object() || object.empty()) { ImGui::TextColored(muted, "記録された解釈値はありません"); return; }
    if (ImGui::BeginTable("fields", 2, ImGuiTableFlags_RowBg | ImGuiTableFlags_BordersInnerH | ImGuiTableFlags_SizingStretchProp)) {
        ImGui::TableSetupColumn("項目", ImGuiTableColumnFlags_WidthFixed, 150);
        ImGui::TableSetupColumn("値");
        for (const auto& item : object.items()) {
            if (item.key() == "blocks") continue;
            ImGui::TableNextRow(); ImGui::TableSetColumnIndex(0); ImGui::TextColored(muted, "%s", item.key().c_str());
            ImGui::TableSetColumnIndex(1);
            if (item.value().is_boolean()) ImGui::TextColored(item.value().get<bool>() ? good : bad, "%s", show(item.value()).c_str());
            else { const auto text = show(item.value()); ImGui::TextWrapped("%s", text.c_str()); }
        }
        ImGui::EndTable();
    }
}
std::string text_preview(const std::string& hex, UINT codepage) {
    std::string bytes;
    for (std::size_t i = 0; i + 1 < hex.size(); i += 2) {
        const auto byte = std::stoi(hex.substr(i, 2), nullptr, 16);
        bytes += static_cast<char>(byte);
    }
    if (bytes.empty()) return "";
    std::wstring wide;
    if (codepage == 20127) { for (unsigned char c : bytes) wide += c < 128 ? static_cast<wchar_t>(c) : L'\uFFFD'; }
    else {
        const int n = MultiByteToWideChar(codepage, 0, bytes.data(), static_cast<int>(bytes.size()), nullptr, 0);
        if (!n) return "変換できません";
        wide.resize(static_cast<std::size_t>(n)); MultiByteToWideChar(codepage, 0, bytes.data(), static_cast<int>(bytes.size()), wide.data(), n);
    }
    for (auto& c : wide) if (c < 32 || (c >= 0x7f && c <= 0x9f)) c = L'\u00B7';
    const int n = WideCharToMultiByte(CP_UTF8, 0, wide.data(), static_cast<int>(wide.size()), nullptr, 0, nullptr, nullptr);
    std::string out(static_cast<std::size_t>(n), '\0');
    WideCharToMultiByte(CP_UTF8, 0, wide.data(), static_cast<int>(wide.size()), out.data(), n, nullptr, nullptr);
    return out;
}
}  // namespace

AnatomyWindow::~AnatomyWindow() { search_cancel_ = true; if (search_worker_.joinable()) search_worker_.join(); cancel_ = true; if (worker_.joinable()) worker_.join(); }

void AnatomyWindow::open(const std::string& data_dir, const std::string& raw) {
    if (data_dir_ != data_dir) {
        search_cancel_ = true; if (search_worker_.joinable()) search_worker_.join();
        search_rows_.clear(); search_matches_.clear(); search_done_ = 0; search_total_ = 0; search_dirty_ = true;
        std::lock_guard<std::mutex> guard(search_lock_); search_incoming_.clear(); search_error_.clear();
    }
    data_dir_ = data_dir; open_ = true; focus_requested_ = true; aliases_.clear();
    for (const auto& entry : load_csm_alias(data_dir)) aliases_.insert(entry);
    std::error_code ec;
    const auto dq_path = std::filesystem::is_directory(P(raw), ec) ? std::filesystem::path(P(raw)) / "metadata.json" : std::filesystem::path(P(raw));
    const bool dqpsk = !raw.empty() && file_name(dq_path.u8string()) == "metadata.json" && std::filesystem::is_regular_file(dq_path, ec);
    const auto edu = dqpsk ? dq_path.u8string() : raw.empty() ? std::string() : edu_path(layout_for(data_dir), recording_base(raw));
    if (!raw.empty() && edu.empty()) {
        cancel_ = true; if (worker_.joinable()) worker_.join(); busy_ = false;
        { std::lock_guard<std::mutex> guard(lock_); incoming_.reset(); incoming_summary_ = nullptr; incoming_gps_ = nullptr; }
        summary_busy_ = false; summary_ = nullptr; payload_visible_.clear(); gps_busy_ = false; gps_ = nullptr; gps_visible_.clear();
        doc_ = std::make_shared<anatomy::Document>(); doc_->raw = raw;
        doc_->error = "この録音に対応するeduフレーム記録がありません。「SW・RICH・SACCHも保存」を有効にした録音を選んでください。";
        detail_.clear(); visible_.clear(); return;
    }
    request(edu, raw, true);
}

void AnatomyWindow::request(const std::string& edu, const std::string& raw, bool scan, bool replay_iq) {
    cancel_ = true; if (worker_.joinable()) worker_.join();
    cancel_ = false; busy_ = true; summary_busy_ = false; gps_busy_ = false;
    summary_ = nullptr; payload_visible_.clear(); payload_selected_ = -1;
    gps_ = nullptr; gps_visible_.clear(); gps_selected_ = -1;
    { std::lock_guard<std::mutex> guard(lock_); incoming_.reset(); incoming_files_.clear(); incoming_summary_ = nullptr; incoming_gps_ = nullptr; }
    const auto data = data_dir_;
    worker_ = std::thread([this, data, edu, raw, scan, replay_iq] {
        auto loaded = std::make_shared<anatomy::Document>(); std::vector<std::string> files;
        try {
            if (scan) {
                for (const auto& entry : capture_files(data)) { if (cancel_) { busy_ = false; return; } files.push_back(entry.path); }
                std::sort(files.begin(), files.end(), [](const auto& a, const auto& b) { return capture_name(a) > capture_name(b); });
            }
            const auto chosen = !edu.empty() ? edu : !files.empty() ? files.front() : std::string();
            if (chosen.empty()) loaded->error = "フレーム記録がありません。「音声設定 → 録音 → SW・RICH・SACCHも保存」を有効にして受信してください。";
            else if (file_name(chosen) == "metadata.json") *loaded = anatomy::load_dqpsk(chosen, replay_iq, [this] { return cancel_.load(); });
            else *loaded = anatomy::load(chosen, raw.empty() ? find_raw(data, chosen) : raw, [this] { return cancel_.load(); });
        } catch (const std::exception& e) { loaded->error = e.what(); }
        if (!cancel_ && !loaded->cancelled) {
            std::lock_guard<std::mutex> guard(lock_); incoming_ = loaded; if (scan) incoming_files_ = std::move(files);
        }
        busy_ = false;
    });
}

void AnatomyWindow::start_gps_search() {
    if (search_busy_) return;
    if (search_worker_.joinable()) search_worker_.join();
    search_cancel_ = false; search_busy_ = true; search_done_ = 0; search_total_ = 0;
    search_rows_.clear(); search_dirty_ = true;
    { std::lock_guard<std::mutex> guard(search_lock_); search_incoming_.clear(); search_error_.clear(); }
    const auto data = data_dir_;
    const auto transport = recording_transport_;
    search_worker_ = std::thread([this, data, transport] {
        try {
            auto files = capture_files(data, transport);
            std::sort(files.begin(), files.end(), [](const auto& a, const auto& b) {
                const bool ad = file_name(a.path) == "metadata.json", bd = file_name(b.path) == "metadata.json";
                return ad != bd ? ad : capture_name(a.path) > capture_name(b.path);
            });
            search_total_ = static_cast<int>(files.size());
            for (const auto& file : files) {
                if (search_cancel_) break;
                auto doc = file_name(file.path) == "metadata.json" ? anatomy::load_dqpsk(file.path, false, [this] { return search_cancel_.load(); }) : anatomy::load(file.path, find_raw(data, file.path), [this] { return search_cancel_.load(); });
                auto row = anatomy::gps_recording_index(doc, [this] { return search_cancel_.load(); });
                if (search_cancel_) break;
                if (!row.is_null()) {
                    std::lock_guard<std::mutex> guard(search_lock_); search_incoming_.push_back(std::move(row));
                }
                ++search_done_;
            }
        } catch (const std::exception& e) { std::lock_guard<std::mutex> guard(search_lock_); search_error_ = e.what(); }
        search_busy_ = false;
    });
}

void AnatomyWindow::draw_gps_search(float dpi) {
    if (search_expand_) { ImGui::SetNextItemOpen(true); search_expand_ = false; }
    if (!ImGui::CollapsingHeader("GPS・GNSSの対象録音を探す")) return;
    std::string error;
    { std::lock_guard<std::mutex> guard(search_lock_);
      if (!search_incoming_.empty()) search_dirty_ = true;
      for (auto& row : search_incoming_) search_rows_.push_back(std::move(row));
      search_incoming_.clear(); error = search_error_; }
    ImGui::BeginDisabled(search_busy_);
    if (ImGui::Button("検索")) start_gps_search();
    ImGui::EndDisabled(); ImGui::SameLine();
    if (search_busy_) { if (ImGui::Button("検索を中止")) search_cancel_ = true; ImGui::SameLine(); }
    ImGui::TextColored(muted, "%d / %d 件%s", search_done_.load(), search_total_.load(), search_busy_ ? "  検索中…" : search_cancel_ ? "  中止" : "");
    ImGui::SetNextItemWidth(190 * dpi);
    search_dirty_ |= ImGui::Combo("##recording_mode", &recording_mode_, "データあり\0GPSメッセージあり\0有効な座標あり\0すべて（未検出も表示）\0");
    ImGui::SameLine(); ImGui::SetNextItemWidth(130 * dpi);
    search_dirty_ |= ImGui::Combo("##recording_protocol", &recording_protocol_, "全形式\0RTCM3\0NMEA\0UBX\0");
    ImGui::SameLine(); ImGui::SetNextItemWidth(115 * dpi);
    search_dirty_ |= ImGui::Combo("##recording_transport", &recording_transport_, "全変調\0四値FSK\0DQPSK\0");
    ImGui::SameLine(); ImGui::SetNextItemWidth(-1);
    search_dirty_ |= ImGui::InputTextWithHint("##recording_query", "日時・ch番号・周波数Hz・CSM・別名（空白でAND）", recording_query_, sizeof recording_query_);
    if (!error.empty()) ImGui::TextWrapped("%s", error.c_str());
    const char* protocols[] = {"", "RTCM3", "NMEA", "UBX"};
    if (search_dirty_) {
        search_matches_.clear(); search_errors_ = 0;
        for (std::size_t i = 0; i < search_rows_.size(); ++i) {
            if (!search_rows_[i].value("error", "").empty()) ++search_errors_;
            if (recording_transport_ && (search_rows_[i].value("transport", "") == "DQPSK") != (recording_transport_ == 2)) continue;
            if (anatomy::gps_recording_matches(search_rows_[i], recording_mode_, protocols[recording_protocol_], recording_query_, aliases_)) search_matches_.push_back(static_cast<int>(i));
        }
        search_dirty_ = false;
    }
    const auto& matches = search_matches_;
    ImGui::TextColored(muted, "%zu 件一致 / 読込不可 %d 件 · GPS判定は検査OKのみ · 新規録音は再検索で反映", matches.size(), search_errors_);
    ImGui::TextColored(muted, "「すべて」＋「DQPSK」で横断検索すると、DQPSKだけを検索します。開いた画面でIQ再解析もできます。");
    if (ImGui::BeginTable("gps_recordings", 4, ImGuiTableFlags_ScrollY | ImGuiTableFlags_RowBg | ImGuiTableFlags_Resizable, {0, 155 * dpi})) {
        ImGui::TableSetupColumn("録音（選択して解析）", ImGuiTableColumnFlags_WidthStretch, 4);
        ImGui::TableSetupColumn("形式"); ImGui::TableSetupColumn("GPS / 座標"); ImGui::TableSetupColumn("データframe"); ImGui::TableHeadersRow();
        ImGuiListClipper clipper; clipper.Begin(static_cast<int>(matches.size()));
        while (clipper.Step()) for (int i = clipper.DisplayStart; i < clipper.DisplayEnd; ++i) {
            const auto& row = search_rows_[matches[i]]; const auto edu = row["edu"].get<std::string>();
            ImGui::PushID(edu.c_str()); ImGui::TableNextRow(); ImGui::TableSetColumnIndex(0);
            if (ImGui::Selectable(capture_name(edu).c_str(), doc_ && doc_->edu == edu, ImGuiSelectableFlags_SpanAllColumns)) {
                request(edu, row.value("raw", ""), false); gps_view_ = true; overview_ = false;
            }
            if (ImGui::IsItemHovered()) ImGui::SetTooltip("%s", row.dump(2).c_str());
            ImGui::TableSetColumnIndex(1); ImGui::TextUnformatted(row["protocols"].get_ref<const std::string&>().c_str());
            ImGui::TableSetColumnIndex(2); ImGui::Text("%d / %d%s", row["messages"].get<int>(), row["positions"].get<int>(), row.value("truncated", false) ? "+" : "");
            ImGui::TableSetColumnIndex(3); ImGui::Text("%d", row["data_frames"].get<int>()); ImGui::PopID();
        }
        ImGui::EndTable();
    }
}

void AnatomyWindow::start_summary() {
    if (busy_ || summary_busy_ || gps_busy_ || !doc_ || !summary_.is_null()) return;
    { std::lock_guard<std::mutex> guard(lock_); if (incoming_ || !incoming_summary_.is_null()) return; }
    if (worker_.joinable()) worker_.join();
    cancel_ = false; summary_busy_ = true;
    const auto loaded = doc_;
    worker_ = std::thread([this, loaded] {
        Json summary;
        try { summary = anatomy::summarize(*loaded, [this] { return cancel_.load(); }); }
        catch (const std::exception& e) { summary = {{"error", e.what()}}; }
        if (!cancel_ && !summary.is_null()) { std::lock_guard<std::mutex> guard(lock_); incoming_summary_ = std::move(summary); }
        summary_busy_ = false;
    });
}

void AnatomyWindow::start_gps() {
    if (busy_ || summary_busy_ || gps_busy_ || !doc_ || !gps_.is_null()) return;
    { std::lock_guard<std::mutex> guard(lock_); if (incoming_ || !incoming_gps_.is_null()) return; }
    if (worker_.joinable()) worker_.join();
    cancel_ = false; gps_busy_ = true;
    const auto loaded = doc_;
    worker_ = std::thread([this, loaded] {
        Json gps;
        try { gps = anatomy::analyze_gps(*loaded, [this] { return cancel_.load(); }); }
        catch (const std::exception& e) { gps = {{"error", e.what()}}; }
        if (!cancel_ && !gps.is_null()) { std::lock_guard<std::mutex> guard(lock_); incoming_gps_ = std::move(gps); }
        gps_busy_ = false;
    });
}

void AnatomyWindow::rebuild_visible() {
    visible_.clear(); if (!doc_) return;
    for (std::size_t i = 0; i < doc_->frames.size(); ++i) {
        const auto& frame = doc_->frames[i];
        if ((filter_ == 1 && !frame.problem) || (filter_ == 2 && frame.kind != "CTRL") || (filter_ == 3 && frame.kind != "VOICE" && frame.kind != "VOICE+DATA") || (filter_ == 4 && frame.kind != "DATA" && frame.kind != "VOICE+DATA") || (filter_ == 5 && frame.kind != "UNKNOWN")) continue;
        const auto alias = aliases_.find(frame.csm);
        const std::string haystack = permit_search_text(std::to_string(i) + " " + frame.kind + " " + frame.csm + " " + (alias != aliases_.end() ? alias->second : ""));
        std::istringstream words(permit_search_text(search_)); std::string word; bool matches = true;
        while (words >> word) if (haystack.find(word) == std::string::npos) { matches = false; break; }
        if (matches) visible_.push_back(static_cast<int>(i));
    }
    if (std::find(visible_.begin(), visible_.end(), selected_) == visible_.end()) select(visible_.empty() ? -1 : visible_.front());
}

void AnatomyWindow::select(int index, bool reveal) {
    reveal_ = reveal;
    selected_ = index; detail_.clear(); detail_error_.clear();
    if (!doc_ || index < 0) return;
    if (doc_->codec == "dqpsk") { detail_ = doc_->frames[index].row; return; }
    try { detail_ = anatomy::inspect(*doc_, static_cast<std::size_t>(index)); }
    catch (const std::exception& e) { detail_error_ = e.what(); }
}

void AnatomyWindow::bits_view(const std::string& bits, int offset, float dpi) {
    if (bits.empty()) { ImGui::TextColored(muted, "ビット未保存。解釈値から受信ビットを補完することはありません。"); return; }
    if (font_) ImGui::PushFont(font_);
    const float cell = ImGui::CalcTextSize("0").x + 3 * dpi;
    const int columns = ImGui::GetContentRegionAvail().x > 500 * dpi ? 32 : 16;
    const float left = ImGui::GetCursorScreenPos().x;
    for (std::size_t first = 0; first < bits.size(); first += static_cast<std::size_t>(columns)) {
        char label[24]; std::snprintf(label, sizeof label, "%03d", offset + static_cast<int>(first));
        const auto line = ImGui::GetCursorScreenPos();
        ImGui::TextColored(muted, "%s", label);
        const ImVec2 origin{left + 52 * dpi, line.y};
        for (int k = 0; k < columns && first + k < bits.size(); ++k) {
            const int absolute = offset + static_cast<int>(first) + k;
            int region = 0; for (int n = 0; n < 5; ++n) if (absolute >= anatomy::regions[n].first) region = n;
            const float x = origin.x + k * cell + (k / 8) * 10 * dpi;
            ImGui::SetCursorScreenPos({x, origin.y});
            const char text[] = {bits[first + k], 0};
            ImGui::TextColored(bits[first + k] == '?' ? muted : accents[region], "%s", text);
            if (ImGui::IsItemHovered()) ImGui::SetTooltip("bit %d / byte 0x%02X : b%d\n%s", absolute, absolute / 8, 7 - absolute % 8, anatomy::regions[region].name);
        }
        ImGui::SetCursorScreenPos({left, origin.y + ImGui::GetTextLineHeightWithSpacing()});
    }
    if (font_) ImGui::PopFont();
}

void AnatomyWindow::section_detail(const Json& section, float dpi) {
    const auto name = section["name"].get<std::string>();
    ImGui::PushID(name.c_str());
    ImGui::SeparatorText(name.c_str());
    const int offset = section["offset"].get<int>(), length = section["length"].get<int>();
    ImGui::TextColored(muted, "受信フレーム bit %d–%d  /  %d bit  /  byte 0x%02X:b%d–0x%02X:b%d", offset, offset + length - 1, length, offset / 8, 7 - offset % 8, (offset + length - 1) / 8, 7 - (offset + length - 1) % 8);
    if (section.contains("fields")) {
        ImGui::TextWrapped("%s", section["field_coordinates"].get<std::string>().c_str());
        if (!section.contains("decoded")) ImGui::TextColored(accents[0], "記録された解釈値からの参考図です。受信ビットではありません。");
        if (ImGui::BeginTable("bit_fields", 4, ImGuiTableFlags_RowBg | ImGuiTableFlags_BordersInnerH)) {
            ImGui::TableSetupColumn("項目", ImGuiTableColumnFlags_WidthFixed, 72 * dpi); ImGui::TableSetupColumn("bit位置", ImGuiTableColumnFlags_WidthFixed, 65 * dpi); ImGui::TableSetupColumn("ビット列"); ImGui::TableSetupColumn("値"); ImGui::TableHeadersRow();
            for (const auto& f : section["fields"]) {
                ImGui::TableNextRow(); ImGui::TableSetColumnIndex(0); ImGui::TextUnformatted(f["label"].get<std::string>().c_str());
                ImGui::TableSetColumnIndex(1); ImGui::Text("%d–%d", f["offset"].get<int>(), f["offset"].get<int>() + f["length"].get<int>() - 1);
                ImGui::TableSetColumnIndex(2); if (font_) ImGui::PushFont(font_); ImGui::TextColored(accents[1], "%s", f["bits"].get<std::string>().c_str()); if (font_) ImGui::PopFont();
                ImGui::TableSetColumnIndex(3); ImGui::TextUnformatted(show(f["value"]).c_str());
            }
            ImGui::EndTable();
        }
    }
    if (section.contains("decoded")) {
        const auto& decoded = section["decoded"];
        ImGui::TextColored(muted, "保存ビットからCで再解析（硬判定）");
        json_fields(decoded);
        if (decoded.contains("payload_hex")) {
            for (const auto& encoding : {std::make_pair("ASCII", 20127u), std::make_pair("Shift_JIS", 932u), std::make_pair("UTF-8", static_cast<UINT>(CP_UTF8))})
                ImGui::Text("%s候補: %s", encoding.first, text_preview(decoded["payload_hex"].get<std::string>(), encoding.second).c_str());
            ImGui::TextColored(muted, "CRC不合格の内容は参考値。メーカー固有データの意味は断定しません。");
        }
        if (decoded.contains("blocks")) {
            for (const auto& block : decoded["blocks"]) {
                if (block.contains("error")) { ImGui::TextWrapped("%s", block["error"].get<std::string>().c_str()); continue; }
                ImGui::TextColored(block["failure"].get<bool>() ? bad : good, "ブロック %d  /  FEC C0=%d C1=%d  /  %s", block["block"].get<int>(), block["e0"].get<int>(), block["e1"].get<int>(), block["failure"].get<bool>() ? "失敗・候補は参考" : "失敗判定なし");
                if (font_) ImGui::PushFont(font_);
                ImGui::TextWrapped("INFO49  %s", block["info49"].get<std::string>().c_str());
                if (font_) ImGui::PopFont();
            }
            ImGui::TextWrapped("%s", decoded.value("note", "").c_str());
        }
    }
    if (section.contains("allocation")) ImGui::TextWrapped("%s", section["allocation"].get<std::string>().c_str());
    const char* key = name == "RICH" ? "rich" : name == "SACCH" ? "sacch" : name == "TCH1" ? "pich" : nullptr;
    if (key && detail_.contains("recorded")) {
        if (ImGui::CollapsingHeader("受信時に記録された解釈値", ImGuiTreeNodeFlags_DefaultOpen)) json_fields(detail_["recorded"].value(key, Json::object()));
    }
    if (name == "RICH") ImGui::TextWrapped("F: 0=制御、1=通話。M: 0/4=データ、1=TCH1データ、2=TCH2データ、3=両方音声、5=終話。CRCではなく偶数パリティで確認します。");
    if (name == "SACCH") ImGui::TextWrapped("F: bit0、Wr: bit1–2、種別: bit3–7、通話識別: bit8–9、UC: bit10–18、メーカ: bit19–25（復号後の位置）。通話識別0=平文、1=秘話。制御情報自体は秘話でも平文です。");
    if (name == "TCH1") ImGui::TextWrapped("制御フレームのPICHは80bit情報＋CRC12。先頭36bitは9桁BCDのCSM、続く44bitは予約領域です。CRC不合格や非BCD値を局識別として確定しません。");
    ImGui::PopID();
}

void AnatomyWindow::rebuild_payloads() {
    payload_visible_.clear(); payload_selected_ = -1;
    if (!summary_.is_object() || !summary_.contains("payloads")) return;
    const auto& payloads = summary_["payloads"];
    const int regions[] = {0, 3, 4, -1};
    for (std::size_t i = 0; i < payloads.size(); ++i) {
        const auto& payload = payloads[i];
        if (payload_region_ && payload["region"].get<int>() != regions[payload_region_]) continue;
        const auto hex = payload["payload_hex"].get<std::string>();
        const auto haystack = permit_search_text(hex + " " + spaced_hex(hex) + " " + text_preview(hex, 20127));
        std::istringstream words(permit_search_text(payload_search_)); std::string word; bool matches = true;
        while (words >> word) if (haystack.find(word) == std::string::npos) { matches = false; break; }
        if (matches) payload_visible_.push_back(static_cast<int>(i));
    }
    if (!payload_visible_.empty()) payload_selected_ = payload_visible_.front();
}

void AnatomyWindow::draw_overview(float dpi) {
    ImGui::TextColored(accents[2], "CAPTURE OVERVIEW");
    if (summary_.is_null()) start_summary();
    if (summary_.is_null()) { ImGui::TextColored(muted, "記録全体を集計中です。フレーム解析は引き続き利用できます。"); return; }
    if (summary_.contains("error")) { ImGui::TextWrapped("集計できません: %s", summary_["error"].get<std::string>().c_str()); return; }
    ImGui::Text("全 %zu フレーム  /  データを含む %zu フレーム", summary_["total"].get<std::size_t>(), summary_["data_frames"].get<std::size_t>());
    if (ImGui::BeginTable("kind_counts", 3, ImGuiTableFlags_RowBg | ImGuiTableFlags_BordersInnerH)) {
        for (const auto& kind : summary_["kinds"].items()) {
            ImGui::TableNextColumn(); ImGui::TextColored(muted, "%s", kind.key().c_str());
            ImGui::SameLine(); ImGui::TextColored(accents[3], "%zu", kind.value().get<std::size_t>());
        }
        ImGui::EndTable();
    }
    const auto mismatches = summary_["role_mismatches"].get<std::size_t>();
    if (mismatches) ImGui::TextWrapped("保存RICHの再解析と記録時の分類が異なるフレーム: %zu。全体集計は保存ビットの再解析を優先します。", mismatches);
    if (ImGui::CollapsingHeader("記録された検査結果・ビット保存状況")) {
        if (ImGui::BeginTable("check_counts", 4, ImGuiTableFlags_RowBg | ImGuiTableFlags_BordersInnerH)) {
            ImGui::TableSetupColumn("記録時の検査"); ImGui::TableSetupColumn("OK"); ImGui::TableSetupColumn("NG"); ImGui::TableSetupColumn("未記録・不明"); ImGui::TableHeadersRow();
            for (const auto& check : summary_["recorded_checks"].items()) {
                ImGui::TableNextRow(); ImGui::TableSetColumnIndex(0); ImGui::TextUnformatted(check.key().c_str());
                ImGui::TableSetColumnIndex(1); ImGui::TextColored(good, "%zu", check.value()["passed"].get<std::size_t>());
                ImGui::TableSetColumnIndex(2); ImGui::TextColored(bad, "%zu", check.value()["failed"].get<std::size_t>());
                ImGui::TableSetColumnIndex(3); ImGui::TextColored(muted, "%zu", check.value()["unknown"].get<std::size_t>());
            }
            ImGui::EndTable();
        }
        ImGui::TextColored(muted, "上の検査は受信時の記録値です。未記録には、その領域を使わないフレームも含みます。");
        for (int r = 0; r < 5; ++r) {
            if (r) ImGui::SameLine();
            ImGui::TextColored(accents[r], "%s %zu", anatomy::regions[r].name, summary_["bit_coverage"][anatomy::regions[r].name].get<std::size_t>());
        }
        ImGui::TextColored(muted, "各領域のビットを参照できるフレーム数（対応付け済みrawを含む） / 復調直後の全フレーム保存: %zu", summary_["received_frames"].get<std::size_t>());
    }
    ImGui::SeparatorText("非音声データ / CRC12合格の内容");
    ImGui::TextColored(good, "CRC OK %zu", summary_["data_passed"].get<std::size_t>()); ImGui::SameLine();
    ImGui::TextColored(bad, "NG %zu", summary_["data_failed"].get<std::size_t>()); ImGui::SameLine();
    ImGui::TextColored(muted, "ビット未記録等 %zu", summary_["data_unavailable"].get<std::size_t>());
    ImGui::TextWrapped("件数はTCH半分ごとの検査数です。同じ内容をTCH別にまとめ、同じフレームで両方が合格した場合だけ20byteに連結します。");
    ImGui::SetNextItemWidth(std::max(150.f * dpi, ImGui::GetContentRegionAvail().x - 180 * dpi));
    bool changed = ImGui::InputTextWithHint("##payload_search", "HEX・ASCIIで検索（空白区切りAND）", payload_search_, sizeof payload_search_);
    ImGui::SameLine(); ImGui::SetNextItemWidth(160 * dpi);
    changed = ImGui::Combo("##payload_region", &payload_region_, "すべて\0TCH1\0TCH2\0同時連結 20byte\0") || changed;
    if (changed) rebuild_payloads();
    ImGui::TextColored(muted, "%zu / %zu 種類", payload_visible_.size(), summary_["payloads"].size());
    if (ImGui::BeginTable("payloads", 5, ImGuiTableFlags_ScrollY | ImGuiTableFlags_RowBg | ImGuiTableFlags_Resizable, {0, 155 * dpi})) {
        ImGui::TableSetupColumn("領域", ImGuiTableColumnFlags_WidthFixed, 108 * dpi);
        ImGui::TableSetupColumn("回数", ImGuiTableColumnFlags_WidthFixed, 45 * dpi);
        ImGui::TableSetupColumn("最初", ImGuiTableColumnFlags_WidthFixed, 50 * dpi);
        ImGui::TableSetupColumn("最後", ImGuiTableColumnFlags_WidthFixed, 50 * dpi);
        ImGui::TableSetupColumn("内容 / HEX"); ImGui::TableSetupScrollFreeze(0, 1); ImGui::TableHeadersRow();
        ImGuiListClipper clip; clip.Begin(static_cast<int>(payload_visible_.size()));
        while (clip.Step()) for (int n = clip.DisplayStart; n < clip.DisplayEnd; ++n) {
            const int index = payload_visible_[static_cast<std::size_t>(n)]; const auto& payload = summary_["payloads"][index];
            ImGui::PushID(index); ImGui::TableNextRow(); ImGui::TableSetColumnIndex(0);
            if (ImGui::Selectable(payload["tch"].get<std::string>().c_str(), payload_selected_ == index, ImGuiSelectableFlags_SpanAllColumns)) payload_selected_ = index;
            ImGui::TableSetColumnIndex(1); ImGui::Text("%zu", payload["count"].get<std::size_t>());
            ImGui::TableSetColumnIndex(2); ImGui::Text("#%zu", payload["first"].get<std::size_t>());
            ImGui::TableSetColumnIndex(3); ImGui::Text("#%zu", payload["last"].get<std::size_t>());
            ImGui::TableSetColumnIndex(4); if (font_) ImGui::PushFont(font_); ImGui::TextUnformatted(spaced_hex(payload["payload_hex"].get<std::string>()).c_str()); if (font_) ImGui::PopFont();
            ImGui::PopID();
        }
        ImGui::EndTable();
    }
    if (payload_selected_ < 0) { ImGui::TextColored(muted, "条件に一致するCRC合格データはありません"); return; }
    const auto& selected = summary_["payloads"][payload_selected_]; const auto hex = selected["payload_hex"].get<std::string>();
    ImGui::Text("%s / %zu byte / %zu 回", selected["tch"].get<std::string>().c_str(), hex.size() / 2, selected["count"].get<std::size_t>());
    ImGui::SameLine(); if (ImGui::Button("内容のHEXをコピー")) ImGui::SetClipboardText(hex.c_str());
    for (const auto& encoding : {std::make_pair("ASCII", 20127u), std::make_pair("Shift_JIS", 932u), std::make_pair("UTF-8", static_cast<UINT>(CP_UTF8))})
        ImGui::Text("%s候補: %s", encoding.first, text_preview(hex, encoding.second).c_str());
    ImGui::TextColored(muted, "出現フレームをクリックすると、その位置の解析を開きます");
    int jump = -1;
    if (ImGui::BeginChild("occurrences", {0, 95 * dpi}, true)) {
        const auto& frames = selected["frames"];
        const int columns = std::max(1, static_cast<int>(ImGui::GetContentRegionAvail().x / (82 * dpi)));
        ImGuiListClipper clip; clip.Begin(static_cast<int>((frames.size() + columns - 1) / columns), ImGui::GetFrameHeightWithSpacing());
        while (clip.Step()) for (int row = clip.DisplayStart; row < clip.DisplayEnd; ++row) for (int col = 0; col < columns; ++col) {
            const auto index = static_cast<std::size_t>(row * columns + col); if (index >= frames.size()) break;
            if (col) ImGui::SameLine();
            const int frame = frames[index].get<int>();
            if (ImGui::Button(("#" + std::to_string(frame)).c_str(), {74 * dpi, 0})) jump = frame;
        }
    }
    ImGui::EndChild();
    if (jump >= 0) {
        filter_ = 0; search_[0] = '\0'; rebuild_visible(); select(jump, true);
        region_ = selected["region"].get<int>(); overview_ = false; show_fields_ = true;
    }
}

void AnatomyWindow::rebuild_gps() {
    gps_visible_.clear(); gps_selected_ = -1; gps_reveal_ = false;
    if (!gps_.is_object() || !gps_.contains("messages")) return;
    const char* protocols[] = {"", "RTCM3", "NMEA", "UBX"};
    const char* statuses[] = {"", "ok", "crc_ng", "incomplete"};
    for (std::size_t i = 0; i < gps_["messages"].size(); ++i) {
        const auto& message = gps_["messages"][i];
        if (gps_protocol_ && message["protocol"] != protocols[gps_protocol_]) continue;
        if (gps_status_ && message["status"] != statuses[gps_status_]) continue;
        const auto haystack = permit_search_text(message["protocol"].get<std::string>() + " " + message["type"].get<std::string>() + " " + message["name"].get<std::string>() + " " + message["csm"].get<std::string>() + " " + message["fields"].dump(-1, ' ', false, Json::error_handler_t::replace));
        std::istringstream words(permit_search_text(gps_search_)); std::string word; bool matches = true;
        while (words >> word) if (haystack.find(word) == std::string::npos) { matches = false; break; }
        if (matches) gps_visible_.push_back(static_cast<int>(i));
    }
    if (!gps_visible_.empty()) gps_selected_ = gps_visible_.front();
}

void AnatomyWindow::draw_gps(float dpi) {
    const bool dqpsk = doc_ && doc_->codec == "dqpsk";
    ImGui::TextColored(accents[2], "%s / GPS & GNSS", dqpsk ? "DQPSK" : "4FSK");
    if (dqpsk) {
        ImGui::TextWrapped("取得元: %s / 復調時のCRC不一致候補: %d", doc_->header.value("source", "").c_str(), doc_->header.value("crc_failures", 0));
        ImGui::TextWrapped("開始UTC: %s / 周波数Hz: %s", field(doc_->recording, "start_utc").c_str(), field(doc_->recording, "frequency_hz").c_str());
        if (ImGui::Button("保存IQから再復調・GPS解析")) { request(doc_->edu, doc_->raw, false, true); return; }
        ImGui::SameLine(); if (ImGui::Button("保存イベントに戻す")) { request(doc_->edu, doc_->raw, false); return; }
        ImGui::TextWrapped("DQPSKの時刻はバーストのサンプル位置に対応します。RTCM座標は基準局ARPです。");
    }
    if (gps_.is_null()) start_gps();
    if (gps_.is_null()) { ImGui::TextColored(muted, "GPSメッセージを解析中です。フレーム解析は引き続き利用できます。"); return; }
    if (gps_.contains("error")) { ImGui::TextWrapped("解析できません: %s", gps_["error"].get<std::string>().c_str()); return; }
    ImGui::Text("データ %zu %s / %zu byte / 区間 %zu", gps_["data_frames"].get<std::size_t>(), dqpsk ? "イベント" : "フレーム", gps_["data_bytes"].get<std::size_t>(), gps_["segments"].get<std::size_t>());
    ImGui::TextColored(good, "チェックサムOK %zu", gps_["counts"]["ok"].get<std::size_t>()); ImGui::SameLine();
    ImGui::TextColored(bad, "NG %zu", gps_["counts"]["crc_ng"].get<std::size_t>()); ImGui::SameLine();
    ImGui::TextColored(accents[0], "途切れ %zu", gps_["counts"]["incomplete"].get<std::size_t>());
    if (gps_["truncated"].get<bool>()) ImGui::TextColored(accents[0], "%zu メッセージまで解析しました。以降は未解析です。", gps_["limit"].get<std::size_t>());
    ImGui::SeparatorText("確認できた位置（送信元・形式ごとの最後の有効値）");
    ImGui::TextWrapped("RTCMは基準局アンテナ基準点、NMEA/UBXは受信機の報告位置です。測位状態が確認できない位置やチェックサムNGの値は、この一覧に載せません。");
    int choose_message = -1;
    if (gps_["positions"].empty()) ImGui::TextColored(muted, "有効な位置情報はまだ見つかっていません。下のメッセージ一覧で形式と検査結果を確認できます。");
    else if (ImGui::BeginTable("gps_positions", 6, ImGuiTableFlags_RowBg | ImGuiTableFlags_Resizable | ImGuiTableFlags_BordersInnerH)) {
        ImGui::TableSetupColumn("位置の種類"); ImGui::TableSetupColumn(dqpsk ? "イベント" : "フレーム", ImGuiTableColumnFlags_WidthFixed, 60 * dpi); ImGui::TableSetupColumn("緯度"); ImGui::TableSetupColumn("経度"); ImGui::TableSetupColumn("高さ [m]"); ImGui::TableSetupColumn("高さの基準"); ImGui::TableHeadersRow();
        for (std::size_t i = 0; i < gps_["positions"].size(); ++i) {
            const auto& position = gps_["positions"][i]; ImGui::PushID(static_cast<int>(i)); ImGui::TableNextRow(); ImGui::TableSetColumnIndex(0);
            std::string caption = position["kind"] == "reference_station_ARP" ? "基準局ARP #" + position["station"].dump() : "受信機 / " + position["protocol"].get<std::string>();
            if (ImGui::Selectable(caption.c_str(), gps_selected_ == position["message"].get<int>(), ImGuiSelectableFlags_SpanAllColumns)) choose_message = position["message"].get<int>();
            if (ImGui::IsItemHovered()) ImGui::SetTooltip("CSM %s / frame #%zu", position["csm"].get<std::string>().c_str(), position["frame"].get<std::size_t>());
            ImGui::TableSetColumnIndex(1); ImGui::Text("#%zu", position["frame"].get<std::size_t>());
            ImGui::TableSetColumnIndex(2); ImGui::Text("%.8f", position["lat"].get<double>());
            ImGui::TableSetColumnIndex(3); ImGui::Text("%.8f", position["lon"].get<double>());
            ImGui::TableSetColumnIndex(4); if (position["height_m"].is_number()) ImGui::Text("%.3f", position["height_m"].get<double>()); else ImGui::TextUnformatted("—");
            ImGui::TableSetColumnIndex(5); ImGui::TextUnformatted(position["height_reference"] == "MSL" ? "平均海面" : position["height_reference"] == "ellipsoid" ? "楕円体" : "未記録");
            ImGui::PopID();
        }
        ImGui::EndTable();
    }
    if (choose_message >= 0) {
        gps_protocol_ = gps_status_ = 0; gps_search_[0] = '\0'; rebuild_gps(); gps_selected_ = choose_message; gps_reveal_ = true;
    }
    ImGui::SeparatorText("GPS / GNSSメッセージ");
    ImGui::SetNextItemWidth(std::max(150.f * dpi, ImGui::GetContentRegionAvail().x - 280 * dpi));
    bool changed = ImGui::InputTextWithHint("##gps_search", "種別・局ID・CSM・項目で検索", gps_search_, sizeof gps_search_);
    ImGui::SameLine(); ImGui::SetNextItemWidth(115 * dpi);
    changed = ImGui::Combo("##gps_protocol", &gps_protocol_, "全形式\0RTCM3\0NMEA\0UBX\0") || changed;
    ImGui::SameLine(); ImGui::SetNextItemWidth(115 * dpi);
    changed = ImGui::Combo("##gps_status", &gps_status_, "全結果\0チェックサムOK\0チェックサムNG\0途切れ\0") || changed;
    if (changed) rebuild_gps();
    ImGui::TextColored(muted, "%zu / %zu メッセージ", gps_visible_.size(), gps_["messages"].size());
    if (ImGui::BeginTable("gps_messages", 5, ImGuiTableFlags_RowBg | ImGuiTableFlags_Resizable | ImGuiTableFlags_ScrollY, {0, 145 * dpi})) {
        ImGui::TableSetupColumn("形式", ImGuiTableColumnFlags_WidthFixed, 58 * dpi);
        ImGui::TableSetupColumn("種別", ImGuiTableColumnFlags_WidthFixed, 88 * dpi);
        ImGui::TableSetupColumn("検査", ImGuiTableColumnFlags_WidthFixed, 58 * dpi);
        ImGui::TableSetupColumn(dqpsk ? "イベント" : "フレーム", ImGuiTableColumnFlags_WidthFixed, 94 * dpi);
        ImGui::TableSetupColumn("内容"); ImGui::TableSetupScrollFreeze(0, 1); ImGui::TableHeadersRow();
        ImGuiListClipper clip; clip.Begin(static_cast<int>(gps_visible_.size()));
        if (gps_reveal_) { const auto p = std::find(gps_visible_.begin(), gps_visible_.end(), gps_selected_); if (p != gps_visible_.end()) clip.IncludeItemByIndex(static_cast<int>(p - gps_visible_.begin())); }
        while (clip.Step()) for (int n = clip.DisplayStart; n < clip.DisplayEnd; ++n) {
            const int index = gps_visible_[static_cast<std::size_t>(n)]; const auto& message = gps_["messages"][index];
            ImGui::PushID(index); ImGui::TableNextRow(); ImGui::TableSetColumnIndex(0);
            if (ImGui::Selectable(message["protocol"].get<std::string>().c_str(), gps_selected_ == index, ImGuiSelectableFlags_SpanAllColumns)) gps_selected_ = index;
            if (gps_reveal_ && gps_selected_ == index) { ImGui::SetScrollHereY(.5f); gps_reveal_ = false; }
            ImGui::TableSetColumnIndex(1); ImGui::TextUnformatted(message["type"].get<std::string>().c_str());
            ImGui::TableSetColumnIndex(2); const auto status = message["status"].get<std::string>(); ImGui::TextColored(status == "ok" ? good : status == "crc_ng" ? bad : accents[0], "%s", status == "ok" ? "OK" : status == "crc_ng" ? "NG" : "途切れ");
            ImGui::TableSetColumnIndex(3); ImGui::Text("#%zu–%zu", message["frame"].get<std::size_t>(), message["end_frame"].get<std::size_t>());
            ImGui::TableSetColumnIndex(4); ImGui::TextUnformatted(message["name"].get<std::string>().c_str());
            ImGui::PopID();
        }
        ImGui::EndTable();
    }
    if (gps_selected_ < 0) return;
    const auto& message = gps_["messages"][gps_selected_]; const auto& fields = message["fields"];
    ImGui::Text("%s %s / %zu byte / CSM %s", message["protocol"].get<std::string>().c_str(), message["name"].get<std::string>().c_str(), message["length"].get<std::size_t>(), message["csm"].get<std::string>().c_str());
    if (ImGui::Button(dqpsk ? "元イベントへ" : "開始フレームへ")) {
        filter_ = 0; search_[0] = '\0'; rebuild_visible(); select(message["frame"].get<int>(), true); region_ = -1; gps_view_ = false; overview_ = false;
    }
    if (dqpsk) { ImGui::Text("sample %s / t %s s", field(message, "sample_offset").c_str(), field(message, "time_s").c_str()); ImGui::TextWrapped("取得元: %s", message.value("source", "").c_str()); }
    ImGui::SameLine(); if (ImGui::Button("メッセージHEXをコピー")) ImGui::SetClipboardText(message["raw_hex"].get<std::string>().c_str());
    const bool position = message["status"] == "ok" && fields.value("position_valid", false);
    char coords[96] = {0}; if (position) std::snprintf(coords, sizeof coords, "%.8f, %.8f", fields["lat"].get<double>(), fields["lon"].get<double>());
    ImGui::SameLine(); ImGui::BeginDisabled(!position);
    if (ImGui::Button("座標をコピー")) ImGui::SetClipboardText(coords);
    ImGui::SameLine(); if (ImGui::Button("地図で開く")) {
        const std::string link = "https://www.google.com/maps?q=" + std::string(coords); const std::wstring wide(link.begin(), link.end());
        ShellExecuteW(nullptr, L"open", wide.c_str(), nullptr, nullptr, SW_SHOWNORMAL);
    }
    ImGui::EndDisabled();
    if (!position) ImGui::TextColored(muted, "このメッセージから有効な位置は確定していません。下の項目でfix状態・解析結果を確認できます。");
    if (ImGui::BeginTabBar("gps_details")) {
        if (ImGui::BeginTabItem("解析項目")) { json_fields(fields); ImGui::EndTabItem(); }
        if (ImGui::BeginTabItem("受信HEX")) {
            if (font_) ImGui::PushFont(font_); ImGui::TextWrapped("%s", spaced_hex(message["raw_hex"].get<std::string>()).c_str()); if (font_) ImGui::PopFont();
            ImGui::EndTabItem();
        }
        if (ImGui::BeginTabItem("読み方")) {
            if (dqpsk) ImGui::TextWrapped("保存パケットのCRC24Qを再検証します。保存バーストは同期語・PN9をC実装で解析し、IQ再解析では38.4kHzの保存IQから再復調します。別バースト・別イベントのパケット断片は連結しません。metadataの最終CSMは過去のパケットに割り当てません。");
            else ImGui::TextWrapped("4FSKの非音声TCHを生データとして読み、欠落・音声区間・送信元の切替でストリームを分割します。別チャンネル共通のseq番号の飛びは、欠落とは扱いません。非音声TCHのCRC12符号とは別の形式です。");
            ImGui::Spacing(); ImGui::TextWrapped("RTCM3のCRC24Q、NMEAのXOR、UBXのFletcherチェックサムを確認します。RTCM1005/1006の座標は基準局ARPで、無線機の現在位置ではありません。NMEAのfixなし・推測位置、UBXのfix無効・無効座標は位置一覧から除きます。");
            ImGui::Spacing(); ImGui::TextWrapped("高さは平均海面基準と楕円体基準を分けて表示します。NAV-POSLLHは、同じ連続区間で1秒以内の先行NAV-STATUS/PVTを確認できる場合だけ有効位置に採用します。地図はボタンを押した場合だけ外部ブラウザーで開きます。");
            ImGui::EndTabItem();
        }
        ImGui::EndTabBar();
    }
}

std::optional<std::string> AnatomyWindow::draw(float dpi) {
    if (!open_) return std::nullopt;
    {
        std::lock_guard<std::mutex> guard(lock_);
        if (incoming_) {
            doc_ = std::move(incoming_); if (!incoming_files_.empty()) files_ = std::move(incoming_files_);
            if (doc_->codec == "dqpsk") { gps_view_ = true; overview_ = false; }
            selected_ = 0; region_ = -1; search_[0] = '\0'; filter_ = 0;
            rebuild_visible(); select(visible_.empty() ? -1 : visible_.front());
        }
        if (!incoming_summary_.is_null()) {
            summary_ = std::move(incoming_summary_); incoming_summary_ = nullptr;
            rebuild_payloads();
        }
        if (!incoming_gps_.is_null()) {
            gps_ = std::move(incoming_gps_); incoming_gps_ = nullptr;
            rebuild_gps();
        }
    }
    const auto* viewport = ImGui::GetMainViewport();
    ImGui::SetNextWindowSize({std::min(1180 * dpi, viewport->WorkSize.x - 24 * dpi), std::min(730 * dpi, viewport->WorkSize.y - 24 * dpi)}, ImGuiCond_FirstUseEver);
    ImGui::SetNextWindowPos({viewport->WorkPos.x + viewport->WorkSize.x * .5f, viewport->WorkPos.y + viewport->WorkSize.y * .5f}, ImGuiCond_Appearing, {.5f, .5f});
    ImGui::SetNextWindowSizeConstraints({820 * dpi, 480 * dpi}, {10000, 10000});
    if (focus_requested_) { ImGui::SetNextWindowFocus(); focus_requested_ = false; }
    ImGui::PushStyleColor(ImGuiCol_WindowBg, {0.035f, .055f, .085f, 1});
    ImGui::PushStyleColor(ImGuiCol_ChildBg, {.045f, .07f, .105f, 1});
    ImGui::PushStyleColor(ImGuiCol_Text, {.9f, .94f, 1.f, 1});
    ImGui::PushStyleColor(ImGuiCol_Header, {.12f, .24f, .32f, 1});
    ImGui::PushStyleColor(ImGuiCol_Button, {.10f, .17f, .23f, 1});
    ImGui::PushStyleColor(ImGuiCol_ButtonHovered, {.15f, .28f, .36f, 1});
    ImGui::PushStyleColor(ImGuiCol_FrameBg, {.075f, .12f, .18f, 1});
    ImGui::PushStyleVar(ImGuiStyleVar_FrameRounding, 5 * dpi);
    ImGui::PushStyleVar(ImGuiStyleVar_ChildRounding, 8 * dpi);
    std::optional<std::string> play;
    if (ImGui::Begin("フレーム解剖・パケット解析", &open_)) {
        ImGui::TextColored(accents[2], "FRAME / PACKET INSPECTOR");
        ImGui::SameLine(); ImGui::TextColored(muted, "%s", doc_ && doc_->codec == "dqpsk" ? "pi/4-DQPSK / PN9 / RTCM" : "STD-T98  ·  384 bit / 192 symbol / 80 ms");
        ImGui::SetNextItemWidth(std::max(300.f * dpi, ImGui::GetContentRegionAvail().x - 160 * dpi));
        ImGui::BeginDisabled(busy_);
        const auto caption = doc_ && !doc_->edu.empty() ? capture_name(doc_->edu) : std::string("記録を選択");
        if (ImGui::BeginCombo("##capture", caption.c_str())) {
            ImGui::InputTextWithHint("##file_search", "ファイル名で検索", file_search_, sizeof file_search_);
            for (const auto& file : files_) {
                if (file_search_[0] && capture_name(file).find(file_search_) == std::string::npos) continue;
                ImGui::PushID(file.c_str());
                if (ImGui::Selectable(capture_name(file).c_str(), doc_ && doc_->edu == file)) { request(file, find_raw(data_dir_, file), false); }
                if (ImGui::IsItemHovered()) ImGui::SetTooltip("%s", file.c_str());
                ImGui::PopID();
            }
            ImGui::EndCombo();
        }
        ImGui::SameLine(); if (ImGui::Button("再読込")) request(doc_ ? doc_->edu : "", doc_ ? doc_->raw : "", true);
        ImGui::EndDisabled();
        draw_gps_search(dpi);
        if (ImGui::RadioButton(doc_ && doc_->codec == "dqpsk" ? "イベント詳細" : "フレーム解析", !overview_ && !gps_view_)) { overview_ = false; gps_view_ = false; }
        ImGui::SameLine(); ImGui::BeginDisabled(doc_ && doc_->codec == "dqpsk"); if (ImGui::RadioButton("記録全体・データ一覧", overview_)) { overview_ = true; gps_view_ = false; } ImGui::EndDisabled();
        ImGui::SameLine(); if (ImGui::RadioButton("GPS・GNSS解析", gps_view_)) { gps_view_ = true; overview_ = false; }
        if (summary_busy_) { ImGui::SameLine(); ImGui::TextColored(muted, "全体を集計中…（フレーム選択は利用できます）"); }
        if (gps_busy_) { ImGui::SameLine(); ImGui::TextColored(muted, "GPSデータを解析中…"); }
        if (busy_) ImGui::TextColored(accents[0], "記録を読み込み中…");
        if (doc_ && !doc_->error.empty()) ImGui::TextWrapped("%s", doc_->error.c_str());
        if (doc_) for (const auto& warning : doc_->warnings) ImGui::TextColored(accents[0], "%s", warning.c_str());
        if (doc_ && doc_->codec == "dqpsk" && doc_->frames.empty() && !busy_) draw_gps(dpi);
        if (doc_ && !doc_->frames.empty() && ImGui::BeginTable("workspace", 2, ImGuiTableFlags_Resizable | ImGuiTableFlags_SizingStretchProp)) {
            ImGui::TableSetupColumn("フレーム", ImGuiTableColumnFlags_WidthFixed, 265 * dpi);
            ImGui::TableSetupColumn("解析"); ImGui::TableNextRow(); ImGui::TableSetColumnIndex(0);
            ImGui::BeginChild("frame_list", {0, 0}, true);
            ImGui::SetNextItemWidth(-1);
            bool changed = ImGui::InputTextWithHint("##frame_search", "フレーム番号・CSM・別名・種別", search_, sizeof search_);
            ImGui::SetNextItemWidth(-1);
            changed = ImGui::Combo("##kind", &filter_, "すべて\0検査NG\0制御 CTRL\0音声\0データ\0割当て不明\0") || changed;
            if (changed) rebuild_visible();
            ImGui::TextColored(muted, "%zu / %zu %s", visible_.size(), doc_->frames.size(), doc_->codec == "dqpsk" ? "イベント" : "フレーム");
            if (ImGui::BeginTable("frames", 3, ImGuiTableFlags_ScrollY | ImGuiTableFlags_RowBg, {0, -5 * dpi})) {
                ImGui::TableSetupColumn("#", ImGuiTableColumnFlags_WidthFixed, 62 * dpi);
                ImGui::TableSetupColumn("種別"); ImGui::TableSetupColumn("検査", ImGuiTableColumnFlags_WidthFixed, 45 * dpi);
                ImGui::TableSetupScrollFreeze(0, 1); ImGui::TableHeadersRow();
                ImGuiListClipper clip; clip.Begin(static_cast<int>(visible_.size()));
                if (reveal_) { const auto found = std::find(visible_.begin(), visible_.end(), selected_); if (found != visible_.end()) clip.IncludeItemByIndex(static_cast<int>(found - visible_.begin())); }
                while (clip.Step()) for (int n = clip.DisplayStart; n < clip.DisplayEnd; ++n) {
                    const int index = visible_[static_cast<std::size_t>(n)]; const auto& frame = doc_->frames[static_cast<std::size_t>(index)];
                    ImGui::TableNextRow(); ImGui::TableSetColumnIndex(0); ImGui::PushID(index);
                    if (ImGui::Selectable(std::to_string(index).c_str(), selected_ == index, ImGuiSelectableFlags_SpanAllColumns)) { select(index); overview_ = false; gps_view_ = false; }
                    if (reveal_ && selected_ == index) { ImGui::SetScrollHereY(.4f); reveal_ = false; }
                    ImGui::TableSetColumnIndex(1); ImGui::TextColored(frame.kind == "CTRL" ? accents[0] : frame.kind == "DATA" ? accents[1] : accents[3], "%s", frame.kind.c_str());
                    ImGui::TableSetColumnIndex(2); ImGui::TextColored(frame.problem ? bad : muted, "%s", frame.problem ? "NG" : "—"); ImGui::PopID();
                }
                ImGui::EndTable();
            }
            ImGui::EndChild(); ImGui::TableSetColumnIndex(1);
            ImGui::BeginChild("analysis", {0, 0}, true);
            if (!detail_error_.empty()) ImGui::TextWrapped("%s", detail_error_.c_str());
            if (gps_view_) draw_gps(dpi);
            else if (doc_->codec == "dqpsk" && selected_ >= 0) { ImGui::Text("DQPSK EVENT #%d", selected_); json_fields(detail_); }
            else if (overview_) draw_overview(dpi);
            else if (detail_.is_object() && selected_ >= 0) {
                const auto at = std::find(visible_.begin(), visible_.end(), selected_);
                ImGui::BeginDisabled(at == visible_.begin() || at == visible_.end());
                if (ImGui::Button("< 前")) select(*(at - 1), true); ImGui::EndDisabled(); ImGui::SameLine();
                const auto now = std::find(visible_.begin(), visible_.end(), selected_);
                ImGui::BeginDisabled(now == visible_.end() || now + 1 == visible_.end());
                if (ImGui::Button("次 >")) select(*(now + 1), true); ImGui::EndDisabled(); ImGui::SameLine();
                if (!ImGui::GetIO().WantTextInput && ImGui::IsWindowFocused(ImGuiFocusedFlags_RootAndChildWindows)) {
                    const auto current = std::find(visible_.begin(), visible_.end(), selected_);
                    if (ImGui::IsKeyPressed(ImGuiKey_UpArrow) && current != visible_.begin() && current != visible_.end()) select(*(current - 1), true);
                    if (ImGui::IsKeyPressed(ImGuiKey_DownArrow) && current != visible_.end() && current + 1 != visible_.end()) select(*(current + 1), true);
                }
                const auto& frame = doc_->frames[static_cast<std::size_t>(selected_)];
                ImGui::Text("FRAME #%05d", selected_);
                ImGui::SameLine(); ImGui::BeginDisabled(doc_->raw.empty() || !doc_->aligned);
                if (ImGui::Button("録音を再生")) play = doc_->raw; ImGui::EndDisabled();
                ImGui::TextColored(accents[3], "CSM  %s", frame.csm.empty() ? "不明" : frame.csm.c_str());
                const auto alias = aliases_.find(frame.csm); if (alias != aliases_.end()) { ImGui::SameLine(); ImGui::TextUnformatted(alias->second.c_str()); }
                ImGui::TextColored(muted, "取得元: %s", frame.csm_source.empty() ? "有効な局識別の記録なし" : frame.csm_source.c_str());
                if (frame.csm_frame >= 0 && frame.csm_frame != selected_) ImGui::TextColored(muted, "参照フレーム #%d（選択フレーム自身のCSMビットではありません）", frame.csm_frame);
                ImGui::TextColored(muted, "seq %s  /  missed %s  /  t %s", field(frame.row, "seq").c_str(), field(frame.row, "missed").c_str(), field(frame.row, "t").c_str());
                const auto frequency = doc_->header.contains("freq_hz") ? doc_->header["freq_hz"] : doc_->recording.value("freq_hz", Json());
                if (frequency.is_number()) ImGui::TextColored(muted, "%.5f MHz  /  %s", frequency.get<double>() / 1e6, doc_->codec.c_str());
                if (ImGui::Button("フレーム全体")) region_ = -1;
                const float available = ImGui::GetContentRegionAvail().x;
                const float minimum = std::min(62.f * dpi, available / 5.f - 5 * dpi);
                for (int r = 0; r < 5; ++r) {
                    if (r) ImGui::SameLine(0, 4 * dpi);
                    const auto& region = anatomy::regions[static_cast<std::size_t>(r)];
                    const float width = minimum + std::max(0.f, available - 5 * minimum - 16 * dpi) * region.length / 384.f;
                    const auto c = accents[r];
                    ImGui::PushStyleColor(ImGuiCol_Button, region_ == r ? ImVec4(c.x * .34f, c.y * .34f, c.z * .34f, 1) : ImVec4(.075f, .12f, .18f, 1));
                    ImGui::PushStyleColor(ImGuiCol_Text, c);
                    const auto label = std::string(region.name) + "\n" + std::to_string(region.length) + " bit";
                    if (ImGui::Button(label.c_str(), {width, 52 * dpi})) region_ = r;
                    if (ImGui::IsItemHovered()) ImGui::SetTooltip("%s\nbit %d–%d", region.description, region.first, region.first + region.length - 1);
                    ImGui::PopStyleColor(2);
                }
                ImGui::Spacing(); ImGui::SetNextItemWidth(260 * dpi);
                ImGui::Combo("##stage", &stage_, "デホワイトニング後（解析用）\0復調直後（受信ビット）\0");
                const Json* section = region_ >= 0 ? &detail_["sections"][region_] : nullptr;
                const std::string bits = section ? (*section)[stage_ ? "received_bits" : "bits"].get<std::string>() : detail_[stage_ ? "received_bits" : "whole_bits"].get<std::string>();
                const auto hex = anatomy::hex_from_bits(bits);
                ImGui::SameLine(); ImGui::BeginDisabled(hex.empty());
                if (ImGui::Button("HEXコピー")) ImGui::SetClipboardText(hex.c_str()); ImGui::SameLine();
                if (ImGui::Button("BINコピー")) ImGui::SetClipboardText(bits.c_str()); ImGui::EndDisabled();
                ImGui::TextColored(muted, "取得元: %s", stage_ ? "復調直後の全フレーム記録（未保存なら表示なし）" : section ? (*section)["source"].get<std::string>().c_str() : "各領域の保存ビット。?は未記録");
                if (ImGui::BeginTabBar("details")) {
                    if (ImGui::BeginTabItem("ビットダンプ")) {
                        if (!hex.empty()) { if (font_) ImGui::PushFont(font_); ImGui::TextWrapped("HEX  %s", spaced_hex(hex).c_str()); if (font_) ImGui::PopFont(); }
                        bits_view(bits, region_ >= 0 ? anatomy::regions[region_].first : 0, dpi);
                        ImGui::EndTabItem();
                    }
                    if (ImGui::BeginTabItem("フィールド解析", nullptr, show_fields_ ? ImGuiTabItemFlags_SetSelected : ImGuiTabItemFlags_None)) {
                        show_fields_ = false;
                        if (section) section_detail(*section, dpi); else for (const auto& entry : detail_["sections"]) section_detail(entry, dpi);
                        ImGui::EndTabItem();
                    }
                    if (ImGui::BeginTabItem("記録JSON")) {
                        if (ImGui::Button("JSONをコピー")) ImGui::SetClipboardText(frame.row.dump(2, ' ', false, Json::error_handler_t::replace).c_str());
                        ImGui::TextUnformatted(frame.row.dump(2, ' ', false, Json::error_handler_t::replace).c_str()); ImGui::EndTabItem();
                    }
                    if (ImGui::BeginTabItem("読み方")) {
                        ImGui::TextWrapped("384bitは受信フレーム上の位置です。SACCH・PICH・INFO49の復号後のビット位置とは別です。復調直後のビットとデホワイトニング後のビットを取り違えないよう、取得元を表示しています。");
                        ImGui::Spacing(); ImGui::TextWrapped("局識別は過去の有効なPICH、各フレームの保持情報、録音ヘッダを区別します。未来のフレームから局識別を補いません。CRC不合格・非BCDの値は確定情報ではありません。");
                        ImGui::Spacing(); ImGui::TextWrapped("seqは全チャンネル共通の受信番号で、飛びを欠落数として数えません。missedは同じチャンネルの直前の欠落数です。軟判定の記録値と、この画面での硬判定による再解析は一致しない場合があります。");
                        ImGui::EndTabItem();
                    }
                    ImGui::EndTabBar();
                }
            } else ImGui::TextColored(muted, "条件に一致するフレームがありません");
            ImGui::EndChild(); ImGui::EndTable();
        }
    }
    ImGui::End(); ImGui::PopStyleVar(2); ImGui::PopStyleColor(7);
    if (!open_) { cancel_ = true; search_cancel_ = true; }
    return play;
}
}  // namespace t98::keytool
