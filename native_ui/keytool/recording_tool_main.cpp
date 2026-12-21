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
// recording_tool_native.exe: the recording tool (記録確認ツール) as an ImGui window, the C++ twin of app/key_tool.py. Step 2 of KEY_TOOL_PLAN.md: the recording list
// (date, columns, sort, CRC range, selection, delete, info). Playback, keys and the analysis windows come in the next steps.
//   --data-dir <folder>   the data folder (default: STD_T98_DATA_DIR, else <distribution>\data)
//   --app-root <folder>   the app folder (default: ..\..\app beside this program)
//   --capture <bmp>       draw --frames frames, save the last one and exit (a screenshot for the tests)
#include <windows.h>
#include <d3d11.h>
#include <dxgi.h>
#include <shellapi.h>
#include <wrl/client.h>

#include <algorithm>
#include <cstring>
#include <array>
#include <atomic>
#include <mutex>
#include <thread>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <future>
#include <map>
#include <memory>
#include <set>
#include <string>
#include <vector>

#include "audio_settings.hpp"
#include "anatomy_window.hpp"
#include "browser.hpp"
#include "call_csm.hpp"
#include "edu_summary.hpp"
#include "evidence.hpp"
#include "quality_timeline.hpp"
#include "stats.hpp"
#include "usage_rules.hpp"
#include "resample.hpp"
#include "voicefixer.hpp"
#include "key_cache.hpp"
#include "instance_server.hpp"
#include "key_job.hpp"
#include "player.hpp"
#include "playback_engines.hpp"
#include "vocoder_probe.hpp"
#include "permit_list_filter.hpp"
#include "service_settings.hpp"
extern "C" {
#include "key_store.h"
}
#include "tables.hpp"
#include "wave_out.hpp"
#include "imgui.h"
#include "imgui_internal.h"   // TableSetColumnWidth
#include "imgui_impl_dx11.h"
#include "imgui_impl_win32.h"
#include "u8fs.hpp"

extern IMGUI_IMPL_API LRESULT ImGui_ImplWin32_WndProcHandler(HWND, UINT, WPARAM, LPARAM);

using Microsoft::WRL::ComPtr;
using namespace t98;
using namespace t98::keytool;
namespace fs = std::filesystem;

namespace {

UINT g_width = 0, g_height = 0;
bool g_resident = false;          // closing the window hides it; the receiver shows it again
bool g_hide_requested = false;    // the window was closed while resident: the main loop stops the sound
bool g_hidden = false;

LRESULT WINAPI window_proc(HWND hwnd, UINT message, WPARAM w, LPARAM l) {
    if (ImGui_ImplWin32_WndProcHandler(hwnd, message, w, l)) return 1;
    switch (message) {
        case WM_CLOSE: if (g_resident) { ShowWindow(hwnd, SW_HIDE); g_hidden = true; g_hide_requested = true; return 0; } break;
        case WM_SIZE: if (w != SIZE_MINIMIZED) { g_width = LOWORD(l); g_height = HIWORD(l); } return 0;
        case WM_SYSCOMMAND: if ((w & 0xfff0) == SC_KEYMENU) return 0; break;
        case WM_DESTROY: PostQuitMessage(0); return 0;
    }
    return DefWindowProcW(hwnd, message, w, l);
}

std::wstring wide(const std::string& s) {
    if (s.empty()) return {};
    const int n = MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), nullptr, 0);
    std::wstring out(static_cast<std::size_t>(n), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), out.data(), n);
    return out;
}

void check(HRESULT hr, const char* what) { if (FAILED(hr)) throw std::runtime_error(std::string(what) + " failed"); }

struct Graphics {
    ComPtr<ID3D11Device> device;
    ComPtr<ID3D11DeviceContext> context;
    ComPtr<IDXGISwapChain> swap;
    ComPtr<ID3D11RenderTargetView> target;
    explicit Graphics(HWND hwnd) {
        DXGI_SWAP_CHAIN_DESC d{};
        d.BufferCount = 2; d.BufferDesc.Format = DXGI_FORMAT_R8G8B8A8_UNORM; d.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT; d.OutputWindow = hwnd; d.SampleDesc.Count = 1; d.Windowed = TRUE; d.SwapEffect = DXGI_SWAP_EFFECT_DISCARD;
        const D3D_FEATURE_LEVEL levels[] = {D3D_FEATURE_LEVEL_11_0, D3D_FEATURE_LEVEL_10_0};
        D3D_FEATURE_LEVEL actual;
        HRESULT hr = D3D11CreateDeviceAndSwapChain(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr, 0, levels, 2, D3D11_SDK_VERSION, &d, &swap, &device, &actual, &context);
        if (FAILED(hr)) hr = D3D11CreateDeviceAndSwapChain(nullptr, D3D_DRIVER_TYPE_WARP, nullptr, 0, levels, 2, D3D11_SDK_VERSION, &d, &swap, &device, &actual, &context);
        check(hr, "Create Direct3D 11 device");
        make_target();
    }
    void make_target() { ComPtr<ID3D11Texture2D> buffer; check(swap->GetBuffer(0, IID_PPV_ARGS(&buffer)), "Get backbuffer"); check(device->CreateRenderTargetView(buffer.Get(), nullptr, &target), "Create backbuffer target"); }
    void resize(UINT width, UINT height) { context->OMSetRenderTargets(0, nullptr, nullptr); target.Reset(); check(swap->ResizeBuffers(0, width, height, DXGI_FORMAT_UNKNOWN, 0), "Resize backbuffer"); make_target(); }
    void capture(const fs::path& path) {
        ComPtr<ID3D11Texture2D> buffer, staging;
        check(swap->GetBuffer(0, IID_PPV_ARGS(&buffer)), "Capture backbuffer");
        D3D11_TEXTURE2D_DESC d{};
        buffer->GetDesc(&d);
        d.Usage = D3D11_USAGE_STAGING; d.BindFlags = 0; d.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
        check(device->CreateTexture2D(&d, nullptr, &staging), "Create capture texture");
        context->CopyResource(staging.Get(), buffer.Get());
        D3D11_MAPPED_SUBRESOURCE data{};
        check(context->Map(staging.Get(), 0, D3D11_MAP_READ, 0, &data), "Read capture pixels");
        std::vector<unsigned char> pixels(static_cast<std::size_t>(d.Width) * d.Height * 4);
        for (UINT y = 0; y < d.Height; ++y) for (UINT x = 0; x < d.Width; ++x) {
            const auto* s = static_cast<const unsigned char*>(data.pData) + y * data.RowPitch + x * 4;
            auto* o = pixels.data() + (static_cast<std::size_t>(y) * d.Width + x) * 4;
            o[0] = s[2]; o[1] = s[1]; o[2] = s[0]; o[3] = 255;
        }
        context->Unmap(staging.Get(), 0);
        BITMAPFILEHEADER file{}; file.bfType = 0x4d42; file.bfOffBits = sizeof(file) + sizeof(BITMAPINFOHEADER); file.bfSize = file.bfOffBits + static_cast<DWORD>(pixels.size());
        BITMAPINFOHEADER info{}; info.biSize = sizeof(info); info.biWidth = static_cast<LONG>(d.Width); info.biHeight = -static_cast<LONG>(d.Height); info.biPlanes = 1; info.biBitCount = 32; info.biCompression = BI_RGB;
        std::ofstream out(path, std::ios::binary);
        out.write(reinterpret_cast<char*>(&file), sizeof(file)); out.write(reinterpret_cast<char*>(&info), sizeof(info)); out.write(reinterpret_cast<char*>(pixels.data()), static_cast<std::streamsize>(pixels.size()));
    }
};

ImU32 hex_color(const std::string& text, ImU32 fallback) {
    if (text.size() != 7 || text[0] != '#') return fallback;
    const unsigned v = static_cast<unsigned>(std::strtoul(text.c_str() + 1, nullptr, 16));
    return IM_COL32((v >> 16) & 255, (v >> 8) & 255, v & 255, 255);
}

std::string today() { const std::time_t t = std::time(nullptr); std::tm tm{}; localtime_s(&tm, &t); char out[16]; std::strftime(out, sizeof out, "%Y%m%d", &tm); return out; }
std::string day_text(const std::string& d) { return d.size() == 8 ? d.substr(0, 4) + "-" + d.substr(4, 2) + "-" + d.substr(6, 2) : d; }

// the column headings, in the order of recording_row, and the sort key each one stands for
struct Column { const char* title; const char* key; float width; };
constexpr Column kColumns[] = {{"日時", "time", 110}, {"ch", "ch", 90}, {"周波数", "freq", 80}, {"長さ", "dur", 56}, {"局", "csm", 170}, {"UC", "uc", 80}, {"秘話", "secret", 90},
                                {"CRC", "crc", 50}, {"欠落", "loss", 56}, {"最長欠落", "gap", 70}, {"受信レベル", "level", 80}};

// the fields of the filter window, in the order KeyTool lists them (the date has its own box in the toolbar)
constexpr const char* kFilterFields[] = {"freq", "csm", "user", "maker", "secret", "secret_type", "group", "alias", "key", "codec"};

// the alias editors (key_tool.py: CsmAliasEditor, UserAliasEditor, MakerAliasEditor): a list, the key and the alias, add / update and delete
struct AliasEditor {
    enum class Kind { Csm, User, Maker } kind = Kind::Csm;
    bool open = false;
    std::vector<std::pair<std::string, std::string>> rows;   // key text, alias, in the order the Python lists them
    char key[40] = "", alias[160] = "";
    std::string status;
    bool error = false;

    const char* title() const { return kind == Kind::Csm ? "CSM別名の登録・編集・削除" : kind == Kind::User ? "ユーザコード(UC)別名の登録・編集・削除" : "メーカ名の登録・編集・削除"; }
    const char* key_label() const { return kind == Kind::Csm ? "CSM" : kind == Kind::User ? "ユーザコード(UC)" : "メーカ番号"; }
    const char* key_hint() const { return kind == Kind::Csm ? "9桁 (先頭 2=登録局 / 1=免許局)" : kind == Kind::User ? "0-511 (0=一斉)" : "0-127"; }
    void load(const std::string& data_dir) {
        rows.clear();
        if (kind == Kind::Csm) { for (const auto& [k, v] : load_csm_alias(data_dir)) rows.emplace_back(k, v); }
        else for (const auto& [k, v] : kind == Kind::User ? load_user_alias(data_dir) : load_maker_codes(data_dir)) rows.emplace_back(std::to_string(k), v);
    }
    void save(const std::string& data_dir) {
        if (kind == Kind::Csm) { CsmAlias m; for (const auto& [k, v] : rows) m[k] = v; save_csm_alias(data_dir, m); return; }
        NumberAlias m;
        for (const auto& [k, v] : rows) m[std::stoll(k)] = v;
        if (kind == Kind::User) save_user_alias(data_dir, m); else save_maker_codes(data_dir, m);
    }
    // the dictionary key of the typed text; empty when it is not accepted
    std::optional<std::string> parse_key(const std::string& text) const {
        if (kind == Kind::Csm) return text.empty() ? std::nullopt : std::optional<std::string>(text);
        if (text.empty() || text.size() > 6) return std::nullopt;
        std::size_t i = text[0] == '+' || text[0] == '-' ? 1 : 0;
        if (i >= text.size()) return std::nullopt;
        for (std::size_t k = i; k < text.size(); ++k) if (text[k] < '0' || text[k] > '9') return std::nullopt;
        const long long v = std::stoll(text);
        return v >= 0 && v <= (kind == Kind::User ? 511 : 127) ? std::optional<std::string>(std::to_string(v)) : std::nullopt;
    }
    void sort_rows() {
        if (kind == Kind::Csm) std::sort(rows.begin(), rows.end());
        else std::sort(rows.begin(), rows.end(), [](const auto& a, const auto& b) { return std::stoll(a.first) < std::stoll(b.first); });
    }
};

std::string stripped(const char* text) {
    std::string s = text;
    const auto a = s.find_first_not_of(" \t\r\n"), b = s.find_last_not_of(" \t\r\n");
    return a == std::string::npos ? std::string() : s.substr(a, b - a + 1);
}

// the key a recording is played with (KeyTool._resolve_recording_key, then the recording key cache of _on_file): a recording the header says is plain is played plain; else the manual
// binding (CSM, user code, frequency); with none, or a standard key on an enhanced-secret maker (34), the key that was verified for this very unchanged recording
struct ResolvedKey { long long key = 0; std::string note; bool unknown_secret = false; };
ResolvedKey resolve_key(const std::string& data_dir, const std::string& path) {
    ResolvedKey out;
    const HeaderInfo header = read_header_info(path);
    {   // a RALCWI recording has no AMBE+2 key: the neural vocoder plays it (a secret RALCWI call is reported as unsupported)
        std::ifstream in(P(path), std::ios::binary);
        char head[52] = {0};
        in.read(head, 52);
        if (in.gcount() >= 50 && std::string(head, 8) == "T98RAW03" && head[49] == 1) { out.note = "RALCWI（ニューラルボコーダー）"; return out; }
    }
    if (header.ok && header.secret && !*header.secret) { out.note = "平文"; return out; }
    const ManualKeys keys = load_manual_keys_full(data_dir);
    const std::string edu = edu_path(layout_for(data_dir), recording_base(path));
    const auto summary = edu.empty() ? std::nullopt : parse_summary(edu);
    long long known = 0;
    if (header.ok && header.csm && !header.csm->empty()) { const auto it = keys.by_csm.find(*header.csm); if (it != keys.by_csm.end()) known = it->second; }
    if (!known && summary && summary->uc) { const auto it = keys.by_user.find(*summary->uc); if (it != keys.by_user.end()) known = it->second; }
    if (!known && header.ok && header.freq_hz) { const auto it = keys.by_freq.find(*header.freq_hz); if (it != keys.by_freq.end()) known = it->second; }
    if (known) out.note = "登録された鍵";
    int series = 0, code = 0;
    if (known) t98_key_split(known, &series, &code);
    const bool check_enhanced = summary && summary->mk && *summary->mk == 34 && series == 0;
    if ((!known || check_enhanced) && header.ok) {
        const RecordingKeyCache cache((fs::path(P(data_dir)) / "recording_keys.json").u8string());
        const RawRecording raw = read_raw(path);
        const auto rows = edu.empty() ? std::nullopt : load_edu_rows(edu);
        const bool aligned = summary && !summary->malformed && rows && rows->size() == raw.frames.size() && !raw.frames.empty();
        const long long cached = cache.lookup(path, header.freq_hz, aligned && summary->uc ? summary->uc : std::nullopt, file_stamp(path), RecordingKeyCache::context_for(edu, known), edu);
        if (cached) { known = cached; out.note = "検証済みの鍵（この録音）"; }
    }
    out.key = known;
    if (!known) { out.unknown_secret = true; out.note = "鍵が未確定です（この録音の鍵はまだ分かっていません）"; }
    return out;
}

std::string key_text_of(long long key) { char out[16]; return key > 0 && t98_key_format(key, out) ? std::string(out) : std::string("0"); }

std::string clock_text(std::size_t samples) {
    const double seconds = static_cast<double>(samples) / 48000.0;
    char out[32];
    std::snprintf(out, sizeof out, "%d:%04.1f", static_cast<int>(seconds / 60), std::fmod(seconds, 60.0));
    return out;
}

struct App {
    explicit App(const std::string& data_dir, const std::string& app_root) : browser(data_dir), data_dir(data_dir), key_job(data_dir, app_root) {
        audio::ServiceSettings settings((fs::path(P(data_dir)) / "audio_settings.json").u8string(), data_dir, app_root);
        settings.poll(1.0);
        repo_root = fs::path(P(app_root)).parent_path().u8string();
        app_root_dir = app_root;
        options = settings.values();
        options["ambe_high_band_shelf"] = options.value("ambe_high_band_shelf", true);
        options["ai_denoise"] = false;
        options["listen_preserve_audio"] = true;   // the listening tool plays the chosen key or plain without the receiver's muting
        options["speaker_agc"] = false;            // the tool's own listening volume follows the whole recording
        engine_scan = std::async(std::launch::async,[app_root]{return native_vocoder_catalog(app_root,true);});
    }
    std::string data_dir;
    nlohmann::ordered_json options;
    PlaybackEngines playback_engines;
    nlohmann::ordered_json engine_catalog = nlohmann::ordered_json::object();
    std::future<nlohmann::ordered_json> engine_scan;
    std::string engine_error;
    struct MenuItem { std::string field, label; Value value; };
    std::string menu_for;                     // the recording the right-click menu's filter entries are of
    std::vector<MenuItem> menu_items;
    // 利用許可リスト (permit_rules.csv): the same file as the receiver's 利用監視
    struct Permit {
        bool open = false;
        std::vector<PrRule> rules;
        std::vector<std::string> errors;
        std::map<std::string, std::string> aliases;
        RadioStats stats;
        char cell[6][160] = {"", "", "", "", "", ""};   // csm, uc, key, ch, (secret: see secret), note
        int secret = 0;                                  // 0 任意, 1 ON, 2 OFF
        int selected = -1;
        char search[256] = "";
        int search_field = 0, secret_filter = 0, alias_filter = 0;
        std::string status;
        bool error = false;
    } permit;
    std::array<std::string, 6> permit_preset;   // csm, uc, key, ch, secret, alias of the right-clicked recording
    bool permit_preset_ready = false;
    bool chain = false;                 // 連続再生: when a recording ends the next one in time starts
    int chain_direction = 0;            // 0 newer (time order), 1 older
    std::string chain_from;             // the recording whose end has been handled
    std::string hold_path;              // a recording whose auto play was held (no key settled): 連続再生 treats it as ended and goes on
    bool chain_waiting = false;        // at the newest recording: the next one that arrives starts
    // AI音声強調 (VoiceFixer): the sound being played is restored in the background (GPU when DirectML is there), then played
    std::thread enhance_thread;
    std::atomic<bool> enhance_running{false};
    std::mutex enhance_lock;
    std::string enhance_status;
    std::unique_ptr<t98::voicefixer::VoiceFixerEngine> enhance_engine;     // loaded on the first use, kept
    std::vector<std::int16_t> enhance_result;                             // 48 kHz, handed to the player by the window thread
    std::string enhance_result_for, enhance_result_note;
    bool enhance_ready = false;
    std::string enhanced_path;                                            // the recording whose enhanced sound is being played
    bool ai_auto = false;                     // 自動でAI強調: a recording is enhanced as soon as it is decoded, and the enhanced sound is what plays (config ai_enhance_auto)
    std::string auto_enhance_path;            // decoded next: enhance it
    bool auto_autoplay = true;                // the play the user asked for, started once the enhancement is done (or has failed)
    bool enhance_failed = false;
    std::map<std::string, std::vector<std::int16_t>> enhance_cache;   // the last enhanced sounds, by recording and key
    std::vector<std::string> enhance_cache_order;
    bool enhance_preload_started = false;
    bool enhance_started_demo = false;
    bool autofit_columns = true;   // the column widths follow the first listing
    int header_menu_column = 0;
    std::string app_root_dir;
    std::thread stats_thread;                 // the statistics dashboard (统計（全録音）): counted in the background, then opened in the browser
    std::atomic<bool> stats_running{false};
    std::atomic<int> stats_done{0}, stats_total{0};
    std::mutex stats_lock;
    std::string stats_message;
    ~App() { if (stats_thread.joinable()) stats_thread.join(); if (enhance_thread.joinable()) enhance_thread.join(); }
    std::string repo_root;   // the folder with python/ and vocoders/
    Player player;
    ID3D11Device* device = nullptr;
    ID3D11DeviceContext* context = nullptr;
    ComPtr<ID3D11Texture2D> spectrogram_texture;
    ComPtr<ID3D11ShaderResourceView> spectrogram_view;
    int uploaded_columns = -1;
    std::uint64_t uploaded_generation = 0;
    std::string playing_path, key_for_path, key_note, pending_path;
    std::vector<VerifiedCandidate> candidates;   // the candidates of the last key search
    std::string force_secret_path;               // a candidate was chosen for it: played as a secret call whatever its header says
    std::string candidates_for;                  // the recording they belong to: they go when another one is played
    bool bindings_open = false;
    int binding_kind = 0, binding_selected = -1;
    char binding_value[40] = "", binding_key[24] = "";
    std::string binding_status;
    bool binding_error = false;
    bool pending_autoplay = false;
    KeyJob key_job;
    char key_text[24] = "0";
    float volume = 1.0f;
    Timeline timeline;                      // the recorded timeline of the playing recording (lost bursts, FEC failures)
    std::string csm_for;                    // the recording the marks below are of
    std::vector<CsmSegment> csm_segments_;  // the stations of the playing recording (two calls can share one recording)
    std::vector<int> csm_suspects;          // frames after a transmission end where a station may have changed
    int csm_frames = 0;
    std::string csm_text;                   // the lines under the spectrogram
    std::map<std::string, std::string> csm_aliases;
    nlohmann::ordered_json tuning = nlohmann::ordered_json::object();   // key_tool_config.json listen_tuning: only what was ever changed
    bool tuning_open = false;
    bool normalize = true, follow = false;   // key_tool_config.json: norm, volume_follow
    bool speakers_loaded = false;
    std::vector<std::pair<std::string, std::string>> speakers;   // (label, saved key "name|MME"); the first is the system default
    int speaker = 0;
    AliasEditor aliases;
    AnatomyWindow anatomy;
    bool filter_open = false;
    std::string pending_open, scroll_to;    // a recording the receiver asked to show: select, scroll to and play it once the list has it
    std::shared_ptr<const std::vector<Row>> viewport_rows;
    std::uint64_t viewport_generation = 0;
    float viewport_scroll = 0, viewport_row_height = 0;
    std::optional<float> viewport_restore;
    int viewport_restore_frames = 0;
    std::uint64_t open_generation = 0;
    std::map<std::string, std::uint64_t> values_asked;   // the listing a field's value list was asked for
    int dur_op = 0;
    float dur_seconds = 5;
    char level_lo[16] = "", level_hi[16] = "", time_from[32] = "", time_to[32] = "", tod_from[8] = "", tod_to[8] = "";
    bool level_unknown = false;
    std::string filter_error;
    RecordingBrowser browser;
    Query query;
    std::uint64_t asked = 0;
    std::set<std::string> selected;
    std::string anchor;
    std::string info_for;
    bool first_listing = true, confirm_delete = false, want_refresh = false;
    std::vector<std::string> dates;

    char template_name[96] = "";
    std::string template_status;
    bool settings_dirty = false;   // the list conditions changed: key_tool_config.json is written soon
    void ask(bool refresh = false) { browser.request(query,refresh); ++asked; settings_dirty = true; }
};

// ---- what is kept between runs: the list conditions (key_tool_config.json, the Python's keys) and the filter templates (filter_templates.json)
using Json = nlohmann::ordered_json;

Json time_pair_json(const std::optional<std::pair<std::string, std::string>>& pair) {
    if (!pair) return Json();
    return Json::array({pair->first.empty() ? Json() : Json(pair->first), pair->second.empty() ? Json() : Json(pair->second)});
}

// the conditions of the list as one object: filters, dur, time_range, time_of_day, level, and the CRC range as [on, low, high, unknown]
Json conditions_json(const App& app, bool with_date) {
    const Query& q = app.query;
    Json out = serialize_filters(q.filters);
    if (with_date && !q.date.empty()) out["filters"]["date"] = {{"mode", "inc"}, {"values", Json::array({q.date})}};
    out["time_range"] = time_pair_json(q.filters.time);
    out["time_of_day"] = q.filters.tod ? Json::array({q.filters.tod->first, q.filters.tod->second}) : Json();
    out["level"] = q.filters.level ? Json::array({q.filters.level->lo ? Json(*q.filters.level->lo) : Json(), q.filters.level->hi ? Json(*q.filters.level->hi) : Json(), q.filters.level->unknown}) : Json();
    out["crc"] = Json::array({q.hide_low, q.crc_min, q.crc_max, q.keep_unknown});
    return out;
}

// the other way; `with_date`: the saved date is used (a template does not carry one for the toolbar's day)
void apply_conditions(App& app, const Json& saved, bool with_date) {
    Query& q = app.query;
    Filters filters = deserialize_filters(saved);
    const auto date = std::find_if(filters.fields.begin(), filters.fields.end(), [](const FieldFilter& f) { return f.field == "date"; });
    if (date != filters.fields.end()) {
        if (with_date && date->mode == "inc" && date->values.size() == 1 && date->values[0].kind == Value::Kind::Str) q.date = date->values[0].s;
        filters.fields.erase(date);
    }
    const auto key_pair = [&](const char* name) -> std::optional<std::pair<std::string, std::string>> {
        const auto it = saved.find(name);
        if (it == saved.end() || !it->is_array() || it->size() != 2) return std::nullopt;
        const auto text = [](const Json& j) { return j.is_string() ? j.get<std::string>() : std::string(); };
        return std::make_pair(text((*it)[0]), text((*it)[1]));
    };
    if (const auto range = key_pair("time_range"); range && (!range->first.empty() || !range->second.empty())) filters.time = range;
    if (const auto tod = key_pair("time_of_day"); tod && parse_time_of_day(tod->first) && parse_time_of_day(tod->second)) filters.tod = tod;
    if (const auto it = saved.find("level"); it != saved.end()) filters.level = parse_level_filter(*it);
    q.filters = filters;
    if (const auto it = saved.find("crc"); it != saved.end() && it->is_array() && it->size() == 4) {
        const Json& c = *it;
        if (c[0].is_boolean() && c[1].is_number() && c[2].is_number() && c[3].is_boolean()) { q.hide_low = c[0].get<bool>(); q.crc_min = std::clamp(c[1].get<int>(), 0, 100); q.crc_max = std::clamp(c[2].get<int>(), 0, 100); q.keep_unknown = c[3].get<bool>(); }
    }
}

std::string templates_path(const App& app) { return (fs::path(P(app.data_dir)) / "filter_templates.json").u8string(); }

Json read_templates(const App& app) {
    try {
        std::ifstream in(P(templates_path(app)), std::ios::binary);
        const auto text = std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
        auto data = Json::parse(text);
        if (data.is_object()) return data;
    } catch (const std::exception&) {}
    return Json::object();
}

void write_templates(const App& app, const Json& templates) {
    std::ofstream out(P(templates_path(app)), std::ios::binary | std::ios::trunc);
    out << templates.dump(2, ' ', false);
}

FieldFilter* find_field(Filters& filters, const std::string& field) {
    for (auto& f : filters.fields) if (f.field == field) return &f;
    return nullptr;
}
void erase_field(Filters& filters, const std::string& field) {
    filters.fields.erase(std::remove_if(filters.fields.begin(), filters.fields.end(), [&](const FieldFilter& f) { return f.field == field; }), filters.fields.end());
}
void show_only(Filters& filters, const std::string& field, const Value& value) { erase_field(filters, field); filters.fields.push_back({field, "inc", {value}}); }
// KeyTool._add_filter: the same field and mode accumulates (OR); the other mode starts again with this value
void add_value(Filters& filters, const std::string& field, const std::string& mode, const Value& value) {
    FieldFilter* current = find_field(filters, field);
    if (current && current->mode == mode) { if (std::find(current->values.begin(), current->values.end(), value) == current->values.end()) current->values.push_back(value); }
    else { erase_field(filters, field); filters.fields.push_back({field, mode, {value}}); }
}

// KeyTool.open_recording: only that day, the other conditions that could hide the recording are dropped; the recording is then selected and played
void open_recording(App& app, const std::string& path) {
    const std::string date = name_date(path);
    app.query.filters = Filters{};
    app.query.hide_low = false;
    app.query.date = date;
    app.pending_open = path;
    app.ask();
    app.open_generation = app.asked;
}

// the right-click menu of a column heading (key_tool.py: _header_menu): that column's values with their counts, or its presets
const char* column_field(const std::string& key) { return key == "ch" || key == "freq" ? "freq" : key == "csm" ? "csm" : key == "uc" ? "user" : key == "secret" ? "secret" : ""; }

void draw_gap_range(App& app, const std::string& key, float dpi) {
    ImGui::PushID(key.c_str());
    auto& range = key == "loss" ? app.query.filters.loss : app.query.filters.gap;
    struct Inputs { char lo[32] = "", hi[32] = ""; bool unknown = false; std::string applied; };
    static std::map<std::string, Inputs> inputs;
    auto& input = inputs[key];
    const std::string applied = range ? Json::array({range->lo ? Json(*range->lo) : Json(), range->hi ? Json(*range->hi) : Json(), range->unknown}).dump() : "null";
    if (input.applied != applied) {
        input.lo[0] = input.hi[0] = '\0';
        if (range && range->lo) std::snprintf(input.lo, sizeof input.lo, "%g", *range->lo);
        if (range && range->hi) std::snprintf(input.hi, sizeof input.hi, "%g", *range->hi);
        input.unknown = range && range->unknown;
        input.applied = applied;
    }
    ImGui::TextUnformatted(key == "loss" ? "欠落（%・空欄は制限なし）" : "最長欠落（ms・空欄は制限なし）");
    ImGui::SetNextItemWidth(70 * dpi); ImGui::InputText("以上", input.lo, sizeof input.lo);
    ImGui::SameLine();
    ImGui::SetNextItemWidth(70 * dpi); ImGui::InputText("以下", input.hi, sizeof input.hi);
    ImGui::Checkbox("不明も表示", &input.unknown);
    if (ImGui::Button("適用")) {
        const auto parsed = parse_level_filter(Json::array({input.lo[0] ? Json(input.lo) : Json(), input.hi[0] ? Json(input.hi) : Json(), input.unknown}));
        if (parsed && (!parsed->lo || *parsed->lo >= 0) && (!parsed->hi || *parsed->hi >= 0)
            && (key != "loss" || ((!parsed->lo || *parsed->lo <= 100) && (!parsed->hi || *parsed->hi <= 100)))) {
            range = parsed; app.filter_error.clear(); app.ask();
        } else app.filter_error = key == "loss" ? "欠落は0〜100%の範囲で指定してください" : "最長欠落は0以上で、下限≦上限にしてください";
    }
    ImGui::SameLine();
    if (ImGui::Button("解除")) { range.reset(); app.ask(); }
    if (!app.filter_error.empty()) ImGui::TextWrapped("%s", app.filter_error.c_str());
    ImGui::PopID();
}

void draw_header_menu(App& app, const Snapshot& snap, int column, float dpi) {
    (void)dpi;
    const std::string key = kColumns[column].key;
    Filters& filters = app.query.filters;
    ImGui::TextDisabled("「%s」で絞り込み  (表示中 %zu 件)", kColumns[column].title, snap.rows ? snap.rows->size() : std::size_t(0));
    ImGui::Separator();
    bool filtered = false;
    if (key == "time") {
        for (const auto& d : snap.dates) if (ImGui::MenuItem(day_text(d).c_str(), nullptr, d == app.query.date)) { app.query.date = d; app.ask(); }
        ImGui::Separator();
        if (ImGui::MenuItem("日時の範囲を指定…")) app.filter_open = true;
        filtered = !app.query.date.empty() || filters.time;
    } else if (key == "dur") {
        for (const auto& [op, sec] : {std::pair<const char*, int>{">=", 1}, {">=", 2}, {">=", 5}, {">=", 10}, {">=", 30}, {"<=", 1}, {"<=", 2}}) {
            const bool on = filters.duration && filters.duration->first == op && filters.duration->second == sec;
            if (ImGui::MenuItem((std::to_string(sec) + " 秒" + (std::string(op) == ">=" ? "以上" : "以下")).c_str(), nullptr, on)) { filters.duration = std::make_pair(std::string(op), static_cast<double>(sec)); app.ask(); }
        }
        filtered = filters.duration.has_value();
    } else if (key == "crc") {
        for (const int pct : {30, 40, 50, 60, 70, 80, 90})
            if (ImGui::MenuItem(("CRC " + std::to_string(pct) + "% 未満を隠す").c_str(), nullptr, app.query.hide_low && app.query.crc_min == pct)) { app.query.hide_low = true; app.query.crc_min = pct; app.ask(); }
        filtered = app.query.hide_low;
    } else if (key == "loss" || key == "gap") {
        auto& range = key == "loss" ? filters.loss : filters.gap;
        const std::vector<double> limits = key == "loss" ? std::vector<double>{0, 1, 5, 10, 20, 50} : std::vector<double>{0, 80, 160, 320, 500, 1000};
        for (bool above : {false, true}) for (double limit : limits) {
            char text[64]; std::snprintf(text, sizeof text, "%g %s %s", limit, key == "loss" ? "%" : "ms", above ? "以上" : "以下");
            const bool on = range && (above ? range->lo == limit && !range->hi : range->hi == limit && !range->lo);
            if (ImGui::MenuItem(text, nullptr, on)) { Level value; if (above) value.lo = limit; else value.hi = limit; range = value; app.ask(); }
        }
        if (ImGui::BeginMenu("範囲を指定…")) { draw_gap_range(app, key, dpi); ImGui::EndMenu(); }
        filtered = range.has_value();
        ImGui::Separator();
        if (ImGui::MenuItem("小さい順に並べ替え")) { app.query.sort_column = key; app.query.descending = false; app.ask(); }
        ImGui::TextDisabled("欠落の記録がない場合は「不明」");
    } else if (key == "level") {
        for (const auto& [lo, hi] : {std::pair<double, double>{3, -1e9}, {5, -1e9}, {10, -1e9}, {20, -1e9}, {30, -1e9}, {-1e9, 3}, {-1e9, 10}}) {
            char text[40];
            if (hi < -1e8) std::snprintf(text, sizeof text, "%+g dB 以上", lo); else std::snprintf(text, sizeof text, "%+g dB 以下", hi);
            const bool on = filters.level && ((hi < -1e8 && filters.level->lo && *filters.level->lo == lo && !filters.level->hi) || (lo < -1e8 && filters.level->hi && *filters.level->hi == hi && !filters.level->lo));
            if (ImGui::MenuItem(text, nullptr, on)) {
                Level level;
                if (hi < -1e8) level.lo = lo; else level.hi = hi;
                filters.level = level;
                app.ask();
            }
        }
        if (ImGui::MenuItem("範囲を指定…")) app.filter_open = true;
        ImGui::Separator();
        if (ImGui::MenuItem("弱い順に並べ替え")) { app.query.sort_column = "level"; app.query.descending = false; app.ask(); }
        filtered = filters.level.has_value();
    } else if (column_field(key)[0]) {
        const std::string field = column_field(key);
        if (!snap.busy && app.values_asked[field] != snap.version) { app.values_asked[field] = snap.version; app.browser.request_values(field); }
        const FieldFilter* current = find_field(filters, field);
        const auto values = app.browser.values(field);
        static std::map<std::string, std::array<char, 256>> searches;
        auto& search = searches[field];
        ImGui::InputText("候補を検索", search.data(), search.size());
        int shown = 0;
        for (const auto& v : values) {
            ++shown;
            if (search[0] && v.label.find(search.data()) == std::string::npos) continue;
            const bool chosen = current && std::find(current->values.begin(), current->values.end(), v.value) != current->values.end();
            const std::string mark = chosen ? (current->mode == "inc" ? "✓ " : "✕ ") : "   ";
            if (ImGui::BeginMenu((mark + v.label + "  (" + std::to_string(v.count) + ")###v" + v.value.to_json().dump()).c_str())) {
                if (ImGui::MenuItem("これだけ表示")) { show_only(filters, field, v.value); app.ask(); }
                if (ImGui::MenuItem("含む に追加")) { add_value(filters, field, "inc", v.value); app.ask(); }
                if (ImGui::MenuItem("含まない に追加")) { add_value(filters, field, "exc", v.value); app.ask(); }
                ImGui::EndMenu();
            }
        }
        filtered = current != nullptr || (key == "secret" && (find_field(filters, "secret_type") || find_field(filters, "codec")));
    }
    ImGui::Separator();
    if (ImGui::MenuItem("この項目の絞り込みを解除", nullptr, false, filtered)) {
        if (key == "time") { app.query.date.clear(); filters.time.reset(); }
        else if (key == "dur") filters.duration.reset();
        else if (key == "crc") app.query.hide_low = false;
        else if (key == "level") filters.level.reset();
        else if (key == "loss") filters.loss.reset();
        else if (key == "gap") filters.gap.reset();
        else if (column_field(key)[0]) { erase_field(filters, column_field(key)); if (key == "secret") { erase_field(filters, "secret_type"); erase_field(filters, "codec"); } }
        app.ask();
    }
    if (ImGui::MenuItem("詳細フィルタ…")) app.filter_open = true;
    if (ImGui::MenuItem("絞り込みをすべて解除")) { filters = Filters{}; app.query.hide_low = false; app.ask(); }
}

void draw_filter_window(App& app, const Snapshot& snap, float dpi) {
    if (!app.filter_open) return;
    ImGui::SetNextWindowSize({520 * dpi, 560 * dpi}, ImGuiCond_FirstUseEver);
    if (!ImGui::Begin("絞り込み", &app.filter_open)) { ImGui::End(); return; }
    Filters& filters = app.query.filters;
    for (const char* field : kFilterFields) {
        if (!ImGui::CollapsingHeader(field_label(field).c_str())) continue;
        if (!snap.busy && app.values_asked[field] != snap.version) { app.values_asked[field] = snap.version; app.browser.request_values(field); }
        const auto values = app.browser.values(field);
        const auto* active = find_field(filters, field);
        const std::optional<FieldFilter> selection = active ? std::optional<FieldFilter>(*active) : std::nullopt;
        const FieldFilter* current = selection ? &*selection : nullptr;
        ImGui::PushID(field);
        static std::map<std::string, std::array<char, 256>> searches;
        auto& search = searches[field];
        ImGui::InputText("候補を検索", search.data(), search.size());
        ImGui::BeginChild("候補一覧", {0, 240 * dpi}, true, ImGuiWindowFlags_HorizontalScrollbar);
        int shown = 0;
        for (const auto& v : values) {
            ++shown;
            if (search[0] && v.label.find(search.data()) == std::string::npos) continue;
            const bool chosen = current && std::find(current->values.begin(), current->values.end(), v.value) != current->values.end();
            ImGui::PushID(v.value.to_json().dump().c_str());
            ImGui::TextUnformatted(chosen ? (current->mode == "inc" ? "✓" : "✕") : "  ");
            ImGui::SameLine();
            ImGui::Text("%s  (%zu)", v.label.c_str(), v.count);
            ImGui::SameLine(ImGui::GetContentRegionAvail().x - 150 * dpi + ImGui::GetCursorPosX());
            if (ImGui::SmallButton("これだけ")) { show_only(filters, field, v.value); app.ask(); }
            ImGui::SameLine();
            if (ImGui::SmallButton("含む")) { add_value(filters, field, "inc", v.value); app.ask(); }
            ImGui::SameLine();
            if (ImGui::SmallButton("除く")) { add_value(filters, field, "exc", v.value); app.ask(); }
            ImGui::PopID();
        }
        ImGui::EndChild();
        if (current && ImGui::SmallButton("この項目の絞り込みを解除")) { erase_field(filters, field); app.ask(); }
        ImGui::PopID();
    }
    ImGui::Separator();
    ImGui::TextUnformatted("録音の長さ");
    static const char* ops[] = {">=", "<=", "=="};
    ImGui::SetNextItemWidth(60 * dpi); ImGui::Combo("##durop", &app.dur_op, "以上\0以下\0ちょうど\0");
    ImGui::SameLine(); ImGui::SetNextItemWidth(90 * dpi); ImGui::InputFloat("秒##dur", &app.dur_seconds, 0, 0, "%g");
    ImGui::SameLine();
    if (ImGui::Button("適用##dur")) { filters.duration = std::make_pair(std::string(ops[app.dur_op]), static_cast<double>(app.dur_seconds)); app.ask(); }
    ImGui::SameLine();
    if (ImGui::Button("解除##dur")) { filters.duration.reset(); app.ask(); }
    ImGui::TextUnformatted("受信レベル（雑音より何 dB 高いか）");
    ImGui::SetNextItemWidth(60 * dpi); ImGui::InputText("##lo", app.level_lo, sizeof app.level_lo);
    ImGui::SameLine(); ImGui::TextUnformatted("〜"); ImGui::SameLine(); ImGui::SetNextItemWidth(60 * dpi); ImGui::InputText("dB##hi", app.level_hi, sizeof app.level_hi);
    ImGui::SameLine(); ImGui::Checkbox("不明も表示", &app.level_unknown);
    ImGui::SameLine();
    if (ImGui::Button("適用##level")) {
        nlohmann::ordered_json saved = nlohmann::ordered_json::array({*app.level_lo ? nlohmann::ordered_json(std::atof(app.level_lo)) : nlohmann::ordered_json(nullptr), *app.level_hi ? nlohmann::ordered_json(std::atof(app.level_hi)) : nlohmann::ordered_json(nullptr), app.level_unknown});
        const auto level = parse_level_filter(saved);
        if (level) { filters.level = level; app.filter_error.clear(); app.ask(); } else app.filter_error = "受信レベルの範囲が正しくありません";
    }
    ImGui::SameLine();
    if (ImGui::Button("解除##level")) { filters.level.reset(); app.ask(); }
    draw_gap_range(app, "loss", dpi);
    draw_gap_range(app, "gap", dpi);
    ImGui::TextUnformatted("日時の範囲（例 2026-12-01 03:00〜2026-12-02）");
    ImGui::SetNextItemWidth(150 * dpi); ImGui::InputText("##from", app.time_from, sizeof app.time_from);
    ImGui::SameLine(); ImGui::TextUnformatted("〜"); ImGui::SameLine(); ImGui::SetNextItemWidth(150 * dpi); ImGui::InputText("##to", app.time_to, sizeof app.time_to);
    ImGui::SameLine();
    if (ImGui::Button("適用##time")) {
        const auto lo = *app.time_from ? parse_dt_key(app.time_from, false) : std::optional<std::string>(""), hi = *app.time_to ? parse_dt_key(app.time_to, true) : std::optional<std::string>("");
        if (lo && hi && (!lo->empty() || !hi->empty())) { filters.time = std::make_pair(*lo, *hi); app.filter_error.clear(); app.ask(); } else app.filter_error = "日時が正しくありません";
    }
    ImGui::SameLine();
    if (ImGui::Button("解除##time")) { filters.time.reset(); app.ask(); }
    ImGui::TextUnformatted("時間帯（毎日の何時〜何時。22:00〜06:00 は日付をまたぐ）");
    ImGui::SetNextItemWidth(70 * dpi); ImGui::InputText("##todfrom", app.tod_from, sizeof app.tod_from);
    ImGui::SameLine(); ImGui::TextUnformatted("〜"); ImGui::SameLine(); ImGui::SetNextItemWidth(70 * dpi); ImGui::InputText("##todto", app.tod_to, sizeof app.tod_to);
    ImGui::SameLine();
    if (ImGui::Button("適用##tod")) {
        if (parse_time_of_day(app.tod_from) && parse_time_of_day(app.tod_to)) { filters.tod = std::make_pair(std::string(app.tod_from), std::string(app.tod_to)); app.filter_error.clear(); app.ask(); } else app.filter_error = "時刻は HH:MM で入れてください";
    }
    ImGui::SameLine();
    if (ImGui::Button("解除##tod")) { filters.tod.reset(); app.ask(); }
    if (!app.filter_error.empty()) ImGui::TextColored({1, .4f, .4f, 1}, "%s", app.filter_error.c_str());
    ImGui::Separator();
    if (ImGui::Button("絞り込みをすべて解除")) { filters = Filters{}; app.query.hide_low = false; app.ask(); }
    ImGui::SeparatorText("テンプレート");
    {   // filter_templates.json (shared with the Python tool): a name, 読込 / 保存 / 削除
        const Json templates = read_templates(app);
        ImGui::SetNextItemWidth(220 * dpi);
        if (ImGui::BeginCombo("##tplname", app.template_name[0] ? app.template_name : "（名前）")) {
            for (const auto& [name, unused] : templates.items()) if (ImGui::Selectable(name.c_str())) std::snprintf(app.template_name, sizeof app.template_name, "%s", name.c_str());
            ImGui::EndCombo();
        }
        ImGui::SameLine(); ImGui::SetNextItemWidth(160 * dpi);
        ImGui::InputText("##tplname_edit", app.template_name, sizeof app.template_name);
        const std::string name = stripped(app.template_name);
        ImGui::SameLine();
        if (ImGui::Button("読込")) {
            const auto it = templates.find(name);
            if (it == templates.end() || !it->is_object()) { app.template_status = "そのテンプレートはありません"; }
            else {
                const std::string date = app.query.date;
                apply_conditions(app, *it, false);   // a template never moves the toolbar's day
                app.query.date = date;
                app.template_status = "読み込みました: " + name;
                app.ask();
            }
        }
        ImGui::SameLine();
        if (ImGui::Button("保存")) {
            if (name.empty()) app.template_status = "テンプレート名を入力してください";
            else { Json all = templates; all[name] = conditions_json(app, false); write_templates(app, all); app.template_status = "保存しました: " + name; }
        }
        ImGui::SameLine();
        if (ImGui::Button("削除")) {
            if (templates.contains(name)) { Json all = templates; all.erase(name); write_templates(app, all); app.template_status = "削除しました: " + name; }
            else app.template_status = "そのテンプレートはありません";
        }
        if (!app.template_status.empty()) ImGui::TextDisabled("%s", app.template_status.c_str());
    }
    ImGui::End();
}

void load_speakers(App& app);

void start_playback(App& app, const std::string& path, bool autoplay) {
    if (!app.speakers_loaded) load_speakers(app);   // the tool's own settings (volume modes, tuning) come from key_tool_config.json
    long long key = 0;
    std::int32_t parsed = 0;
    const std::string text = stripped(app.key_text);
    if (app.key_for_path == path && !text.empty() && t98_key_parse(text.data(), text.size(), 0, &parsed) == 0) key = parsed;   // the user typed a key for this recording
    else {
        const ResolvedKey resolved = resolve_key(app.data_dir, path);
        key = resolved.key;
        app.key_note = resolved.note;
        std::snprintf(app.key_text, sizeof app.key_text, "%s", key_text_of(key).c_str());
        app.key_for_path = path;
        if (resolved.unknown_secret) {   // a secret recording with no registered or verified key: search for it first (KeyTool._autoplay_loaded -> _search)
            app.player.stop();
            app.playing_path = path;
            app.pending_path = path;
            app.pending_autoplay = autoplay;
            app.key_job.start(path);
            app.key_note = "鍵を探索中…";
            return;
        }
    }
    app.pending_path.clear();
    app.hold_path.clear();
    app.key_job.cancel();
    Player::Source source;
    source.raw = path;
    source.edu = edu_path(layout_for(app.data_dir), recording_base(path));
    source.key = key;
    {   // "inherit" follows the latest receiver choice at the next render.
        audio::ServiceSettings settings((fs::path(P(app.data_dir))/"audio_settings.json").u8string(),app.data_dir,app.app_root_dir);
        settings.poll(1.0);
        for(const char* field:{"playback_engine","ralcwi_playback_engine"})
            app.options[field]=settings.values().value(field,nlohmann::ordered_json("auto"));
    }
    source.options = app.playback_engines.apply(app.options);
    if (key != 0) {   // a key was chosen: with an unknown secret flag (or when a candidate was picked) the call is played as a secret call, as the Python tool plays "with this key"
        const HeaderInfo header = read_header_info(path);
        if (app.force_secret_path == path || !header.ok || !header.secret) source.secret_override = true;
    }
    // the AGC values of the receiver are not used here: only the tool's own (listen_tuning)
    for (const char* name : {"agc_target_db", "agc_max_boost_db", "agc_floor_db", "agc_speed"}) {
        source.options.erase(name);
        if (app.tuning.contains(name)) source.options[name] = app.tuning[name];
    }
    source.tuning = app.tuning;
    source.repo_root = app.repo_root;
    source.normalize = app.normalize;
    source.follow = app.follow;
    app.playing_path = path;
    if (app.candidates_for != path) { app.candidates.clear(); app.candidates_for.clear(); }   // the candidates are of another recording
    app.csm_for = path;
    app.timeline = Timeline{};
    {   // the lost bursts and FEC failures on the recorded time axis (AMBE+2 recordings; RALCWI has its own packet check, not ported)
        const RawRecording raw_file = read_raw(path);
        if (raw_file.error.empty() && raw_file.codec == "ambe2") {
            std::vector<nlohmann::ordered_json> rows;
            long long malformed = 0;
            if (const auto loaded = load_edu_rows(source.edu)) rows = *loaded;
            if (const auto summary = parse_summary(source.edu)) malformed = summary->malformed;
            RecordingEvidence evidence(raw_file.frames, rows, malformed);
            app.timeline = analyze_timeline(evidence, malformed);
        }
    }
    app.csm_segments_.clear(); app.csm_suspects.clear(); app.csm_text.clear(); app.csm_frames = 0;
    if (const auto rows = load_edu_rows(source.edu)) {   // the edu notes the CSM of every sync burst: where the station changed
        app.csm_frames = static_cast<int>(rows->size());
        app.csm_segments_ = csm_segments(*rows);
        app.csm_suspects = suspected_switches(*rows, app.csm_segments_);
        app.csm_aliases.clear();
        for (const auto& [k, v] : load_csm_alias(app.data_dir)) app.csm_aliases[k] = v;
        app.csm_text = describe_csm(app.csm_segments_, app.csm_aliases);
        const std::string suspect = describe_suspected(app.csm_suspects);
        if (!suspect.empty()) app.csm_text += (app.csm_text.empty() ? "" : "\n") + suspect;
    }
    app.player.set_volume(app.volume);
    if (app.ai_auto) {   // decode first, enhance, then play: the original sound is not played first
        app.auto_enhance_path = path;
        app.auto_autoplay = autoplay;
        app.player.load(source, false);
    } else {
        app.auto_enhance_path.clear();
        app.player.load(source, autoplay);
    }
}

void ensure_spectrogram_texture(App& app) {
    if (app.spectrogram_view || !app.device) return;
    D3D11_TEXTURE2D_DESC d{};
    d.Width = kSpectrogramWidth; d.Height = kSpectrogramHeight; d.MipLevels = 1; d.ArraySize = 1; d.Format = DXGI_FORMAT_R8G8B8A8_UNORM; d.SampleDesc.Count = 1; d.Usage = D3D11_USAGE_DEFAULT; d.BindFlags = D3D11_BIND_SHADER_RESOURCE;
    std::vector<std::uint32_t> black(static_cast<std::size_t>(kSpectrogramWidth) * kSpectrogramHeight, 0xff000000u);
    D3D11_SUBRESOURCE_DATA init{black.data(), kSpectrogramWidth * 4, 0};
    check(app.device->CreateTexture2D(&d, &init, &app.spectrogram_texture), "Create the spectrogram texture");
    check(app.device->CreateShaderResourceView(app.spectrogram_texture.Get(), nullptr, &app.spectrogram_view), "Create the spectrogram view");
}

// the key search of the recording being opened: its progress, then its outcome
void poll_key_search(App& app) {
    if (app.pending_path.empty()) return;
    const KeyJob::State s = app.key_job.state();
    if (s.path != app.pending_path) return;
    if (s.running) { app.key_note = s.message; return; }
    if (!s.finished) return;
    const std::string path = app.pending_path;
    app.pending_path.clear();
    if (s.key) {
        std::snprintf(app.key_text, sizeof app.key_text, "%s", key_text_of(*s.key).c_str());
        app.key_for_path = path;
        const bool autoplay = app.pending_autoplay;
        start_playback(app, path, autoplay);
        app.candidates = s.candidates; app.candidates_for = path;
    app.key_note = std::string(*s.key ? "探索で確認した鍵" : "平文") + (s.remembered ? "（記録しました）" : "") + " — " + s.message;
    } else if (const auto full = std::find_if(s.candidates.begin(), s.candidates.end(), [](const VerifiedCandidate& c) { return c.match >= 0.9999; }); full != s.candidates.end()) {
        // a candidate that matches every checked frame: it is the key as far as the data can tell, so it is used (the speech check could not confirm it, so it is not remembered)
        std::snprintf(app.key_text, sizeof app.key_text, "%s", key_text_of(full->key).c_str());
        app.key_for_path = path;
        app.force_secret_path = path;
        const bool autoplay = app.pending_autoplay;
        start_playback(app, path, autoplay);
        app.candidates = s.candidates; app.candidates_for = path;
        app.key_note = "一致100%の鍵 " + key_text_of(full->key) + " で再生（声らしさでの確認は不十分なため、記録はしていません）";
    } else {
        app.candidates = s.candidates; app.candidates_for = path;
        app.key_note = s.message.empty() ? "鍵を確定できませんでした" : s.message;
        app.hold_path = path;   // nothing plays: the chain must not wait for an end that never comes
    }
}

// the key bindings of manual_keys.csv (KeyBindingEditor): CSM, user code or frequency to a key
void draw_binding_editor(App& app, float dpi) {
    if (!app.bindings_open) return;
    ImGui::SetNextWindowSize({500 * dpi, 460 * dpi}, ImGuiCond_FirstUseEver);
    if (!ImGui::Begin("秘話キーの紐づけ", &app.bindings_open)) { ImGui::End(); return; }
    static const char* kinds[] = {"csm", "user", "freq"};
    static const char* kind_labels = "CSM\0ユーザコード(UC)\0周波数(Hz)\0";
    const auto rows = load_key_bindings(app.data_dir);
    ImGui::TextUnformatted("登録済みの紐づけ(選ぶと下欄で編集)");
    if (ImGui::BeginChild("##bindings", {0, -(150 * dpi)}, ImGuiChildFlags_Borders)) {
        for (std::size_t i = 0; i < rows.size(); ++i) {
            const auto& b = rows[i];
            char key[16] = "";
            t98_key_format(b.key, key);
            const std::string label = b.kind == "csm" ? "CSM " + b.csm : b.kind == "user" ? "ユーザコード(UC) " + std::to_string(b.number) : [&] { char f[40]; std::snprintf(f, sizeof f, "周波数 %.5fMHz", static_cast<double>(b.number) / 1e6); return std::string(f); }();
            if (ImGui::Selectable((label + "  →  鍵 " + key + "##" + std::to_string(i)).c_str(), app.binding_selected == static_cast<int>(i))) {
                app.binding_selected = static_cast<int>(i);
                app.binding_kind = b.kind == "csm" ? 0 : b.kind == "user" ? 1 : 2;
                std::snprintf(app.binding_value, sizeof app.binding_value, "%s", b.kind == "csm" ? b.csm.c_str() : std::to_string(b.number).c_str());
                std::snprintf(app.binding_key, sizeof app.binding_key, "%s", key);
            }
        }
    }
    ImGui::EndChild();
    ImGui::SetNextItemWidth(150 * dpi); ImGui::Combo("種別", &app.binding_kind, kind_labels);
    ImGui::SetNextItemWidth(150 * dpi); ImGui::InputText("値", app.binding_value, sizeof app.binding_value);
    ImGui::SameLine(); ImGui::TextDisabled("CSM=9桁 / UC=0-511 / 周波数=Hz");
    ImGui::SetNextItemWidth(100 * dpi); ImGui::InputText("鍵", app.binding_key, sizeof app.binding_key);
    ImGui::SameLine(); ImGui::TextDisabled("1〜32767 / 強化: 10-12345");
    const std::string kind = kinds[std::clamp(app.binding_kind, 0, 2)];
    // _parse_value: the text of the value in the form set_key_binding keeps ("" = not accepted)
    auto value_text = [&]() -> std::string {
        const std::string text = stripped(app.binding_value);
        if (text.empty()) return "";
        const bool digits = std::all_of(text.begin(), text.end(), [](unsigned char c) { return c >= '0' && c <= '9'; });
        if (kind == "csm") return digits && text.size() == 9 ? text : "";
        if (!digits || text.size() > 12) return "";
        const long long v = std::stoll(text);
        if (kind == "user") return v <= 511 ? std::to_string(v) : "";
        return v > 0 ? std::to_string(v) : "";
    };
    auto note = [&](const std::string& text, bool error) { app.binding_status = text; app.binding_error = error; };
    if (ImGui::Button("追加 / 更新")) {
        const std::string value = value_text();
        std::int32_t key = 0;
        const std::string key_input = stripped(app.binding_key);
        if (value.empty()) note("値が不正です(CSM=9桁 / ユーザコード(UC)=0-511 / 周波数=Hz)", true);
        else if (t98_key_parse(key_input.data(), key_input.size(), 0, &key) != 0 || key <= 0) note("鍵は1〜32767、強化秘話は系列-コードで入力してください", true);
        else { set_key_binding(app.data_dir, kind, value, key); note("保存: " + value + " → 鍵 " + key_text_of(key), false); app.want_refresh = true; }
    }
    ImGui::SameLine();
    if (ImGui::Button("削除")) {
        const std::string value = value_text();
        if (value.empty()) note("削除する値を入力してください", true);
        else { set_key_binding(app.data_dir, kind, value, 0); note("削除: " + value, false); app.want_refresh = true; }
    }
    if (!app.binding_status.empty()) ImGui::TextColored(app.binding_error ? ImVec4(1, .4f, .35f, 1) : ImVec4(.4f, .75f, 1, 1), "%s", app.binding_status.c_str());
    ImGui::End();
}

// key_tool.py's library_speaker (data/key_tool_config.json): the output of the playback, "name|api"; empty = the system default
std::string config_path_of(const App& app) { return (std::filesystem::path(P(app.data_dir)) / "key_tool_config.json").u8string(); }

nlohmann::ordered_json read_config(const App& app) {
    try {
        std::ifstream in(P(config_path_of(app)), std::ios::binary);
        const auto text = std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
        auto data = nlohmann::ordered_json::parse(text);
        if (data.is_object()) return data;
    } catch (const std::exception&) {}
    return nlohmann::ordered_json::object();
}

void load_speakers(App& app) {
    if (app.speakers_loaded) return;
    app.speakers_loaded = true;
    app.speakers = {{"システムの既定の出力", ""}};
    for (const auto& name : audio::WaveOut::output_names()) app.speakers.push_back({name + " (MME)", name + "|MME"});
    const auto config = read_config(app);
    const std::string saved = config.contains("library_speaker") && config["library_speaker"].is_string() ? config["library_speaker"].get<std::string>() : "";
    if (config.contains("norm") && config["norm"].is_boolean()) app.normalize = config["norm"].get<bool>();
    if (config.contains("volume_follow") && config["volume_follow"].is_boolean()) app.follow = config["volume_follow"].get<bool>();
    if (config.contains("ai_enhance_auto") && config["ai_enhance_auto"].is_boolean()) app.ai_auto = config["ai_enhance_auto"].get<bool>();
    if (config.contains("listen_tuning") && config["listen_tuning"].is_object()) app.tuning = config["listen_tuning"];
    app.speaker = 0;
    if (saved.empty()) return;
    for (std::size_t i = 1; i < app.speakers.size(); ++i) {
        if (audio::WaveOut::find_device(saved) == audio::WaveOut::find_device(app.speakers[i].second)) { app.speaker = static_cast<int>(i); break; }
    }
    if (!app.speaker) app.speakers.push_back({saved.substr(0, saved.find('|')) + "（見つかりません）", saved}), app.speaker = static_cast<int>(app.speakers.size()) - 1;
    app.player.set_device(audio::WaveOut::find_device(saved));
}

void write_config(const App& app, const nlohmann::ordered_json& config) {
    std::ofstream out(P(config_path_of(app)), std::ios::binary | std::ios::trunc);
    out << config.dump(2, ' ', false);
}

// the list conditions, the sort and the volume go to key_tool_config.json as the Python's own keys; the date is not restored (the list starts at today's recordings)
void save_settings(App& app) {
    app.settings_dirty = false;
    auto config = read_config(app);
    const Json c = conditions_json(app, true);
    config["filters"] = c["filters"]; config["dur"] = c["dur"]; config["time_range"] = c["time_range"]; config["time_of_day"] = c["time_of_day"]; config["level"] = c["level"];
    config["loss"] = c.value("loss", Json()); config["gap"] = c.value("gap", Json());
    config["hide_low"] = app.query.hide_low; config["hide_low_pct"] = app.query.crc_min; config["hide_low_max"] = app.query.crc_max; config["hide_low_unknown"] = app.query.keep_unknown;
    config["sort"] = Json::array({app.query.sort_column, app.query.descending});
    config["vol"] = static_cast<int>(std::lround(app.volume * 100));
    write_config(app, config);
}

void restore_settings(App& app) {
    const auto config = read_config(app);
    app.playback_engines.restore(config);
    Json saved = config;
    saved["crc"] = Json::array({config.value("hide_low", false), config.value("hide_low_pct", 60), config.value("hide_low_max", 100), config.value("hide_low_unknown", true)});
    try { apply_conditions(app, saved, false); } catch (const std::exception&) {}
    if (const auto it = config.find("sort"); it != config.end() && it->is_array() && it->size() == 2 && (*it)[0].is_string() && (*it)[1].is_boolean()) {
        static const std::set<std::string> keys = {"time", "ch", "freq", "dur", "csm", "uc", "secret", "crc", "loss", "gap", "level"};
        if (keys.count((*it)[0].get<std::string>())) { app.query.sort_column = (*it)[0].get<std::string>(); app.query.descending = (*it)[1].get<bool>(); }
    }
    if (const auto it = config.find("vol"); it != config.end() && it->is_number()) app.volume = std::clamp(it->get<float>() / 100.f, 0.f, 2.f);
}

void pick_speaker(App& app, int index) {
    app.speaker = index;
    const std::string& key = app.speakers[static_cast<std::size_t>(index)].second;
    app.player.set_device(audio::WaveOut::find_device(key));
    auto config = read_config(app);
    config["library_speaker"] = key;   // saved when picked, as key_tool.py does, so the other tool and the next start use it
    write_config(app, config);
}

std::string permit_file(const App& app) { return (fs::path(P(app.data_dir)) / "permit_rules.csv").u8string(); }

void permit_reload(App& app, int select = -1) {
    auto& p = app.permit;
    p.errors.clear();
    p.rules = load_rules(permit_file(app), &p.errors);
    p.aliases = load_csm_alias(app.data_dir);
    const std::string log_dir = (fs::path(P(app.data_dir)) / "monitor").u8string();
    p.stats = RadioStats::load((fs::path(P(log_dir)) / "radio_stats.json").u8string(), log_dir, false);   // read only: the receiver owns the file
    p.selected = select >= 0 && select < static_cast<int>(p.rules.size()) ? select : -1;
}

void permit_fill(App& app, const RuleCells& cells) {
    auto& p = app.permit;
    for (int i = 0; i < 6; ++i) { if (i == 4) continue; std::snprintf(p.cell[i], sizeof p.cell[i], "%s", cells[static_cast<std::size_t>(i)].c_str()); }
    p.secret = cells[4] == "ON" ? 1 : cells[4] == "OFF" ? 2 : 0;
}

RuleCells permit_form(const App& app) {
    const auto& p = app.permit;
    return {p.cell[0], p.cell[1], p.cell[2], p.cell[3], p.secret == 1 ? "ON" : p.secret == 2 ? "OFF" : "", p.cell[5]};
}

std::string last_call_text(const std::optional<double>& last) {
    if (!last || *last == 0.0) return "—";
    const std::time_t t = static_cast<std::time_t>(*last);
    std::tm local{};
    localtime_s(&local, &t);
    char out[32];
    std::strftime(out, sizeof out, "%Y-%m-%d %H:%M", &local);
    return out;
}

void permit_write(App& app, const std::optional<PrRule>& old_rule, const std::optional<PrRule>& new_rule) {
    const RuleResult result = change_rule_file(permit_file(app), old_rule, new_rule);
    auto& p = app.permit;
    p.error = !result.ok;
    p.status = result.message + (result.ok ? "。受信中の利用監視にも反映されます。" : "");
    if (result.ok) {
        const std::string csm = (new_rule ? *new_rule : *old_rule).csm;
        permit_reload(app);
        if (new_rule) for (std::size_t i = 0; i < p.rules.size(); ++i) if (same_rule(p.rules[i], *new_rule)) p.selected = static_cast<int>(i);
    }
}

// 利用許可リスト（貸出無線機）の登録・編集・削除 (PermitRuleEditor)
void draw_permit_editor(App& app, float dpi) {
    auto& p = app.permit;
    if (!p.open) return;
    ImGui::SetNextWindowSize({1040 * dpi, 660 * dpi}, ImGuiCond_FirstUseEver);
    if (!ImGui::Begin("利用許可リスト（貸出無線機）の登録・編集・削除", &p.open)) { ImGui::End(); return; }
    ImGui::TextUnformatted("許可する組み合わせ（同じCSMの行のどれか1行に合えば適合。空欄は照合しません）");
    static const char* titles[] = {"CSM", "別名", "UC", "秘話番号", "ch", "秘話", "備考", "通話回数", "最終通話", "登録日"};
    ImGui::SetNextItemWidth(300 * dpi);
    ImGui::InputTextWithHint("検索##permit", "CSM・別名・UC・ch・備考など（空白区切りでAND）", p.search, sizeof p.search);
    ImGui::SameLine();
    ImGui::SetNextItemWidth(120 * dpi);
    ImGui::Combo("検索対象", &p.search_field, "すべて\0CSM\0別名\0UC\0秘話番号\0ch\0備考\0");
    ImGui::SetNextItemWidth(120 * dpi);
    ImGui::Combo("秘話で絞り込み", &p.secret_filter, "すべて\0ON\0OFF\0任意\0");
    ImGui::SameLine(); ImGui::SetNextItemWidth(120 * dpi);
    ImGui::Combo("別名で絞り込み", &p.alias_filter, "すべて\0別名あり\0別名なし\0");
    ImGui::SameLine();
    if (ImGui::Button("検索・絞り込みを解除")) { p.search[0] = '\0'; p.search_field = p.secret_filter = p.alias_filter = 0; }
    struct PermitDisplay { std::size_t index; std::array<std::string, 10> cells; };
    std::vector<PermitDisplay> shown;
    const int search_columns[] = {-1, 0, 1, 2, 3, 4, 6};
    bool selection_visible = false;
    for (std::size_t i = 0; i < p.rules.size(); ++i) {
        const auto cells = rule_cells(p.rules[i]);
        const auto alias = p.aliases.find(cells[0]);
        const auto [count, last] = p.stats.get(cells[0]);
        std::array<std::string, 10> display = {cells[0], alias == p.aliases.end() ? "" : alias->second, cells[1], cells[2], cells[3], cells[4].empty() ? "任意" : cells[4], cells[5], std::to_string(count), last_call_text(last), p.rules[i].registered[0] ? p.rules[i].registered : "不明"};
        if (!permit_list_matches(display, p.search, search_columns[p.search_field], p.secret_filter, p.alias_filter)) continue;
        selection_visible = selection_visible || p.selected == static_cast<int>(i);
        shown.push_back({i, std::move(display)});
    }
    if (!selection_visible) p.selected = -1;
    ImGui::Text("表示 %zu / 全 %zu 件", shown.size(), p.rules.size());
    if (ImGui::BeginTable("##permit", 10, ImGuiTableFlags_ScrollY | ImGuiTableFlags_Resizable | ImGuiTableFlags_RowBg | ImGuiTableFlags_BordersInnerV | ImGuiTableFlags_NoSavedSettings, {0, 200 * dpi})) {
        for (const char* t : titles) ImGui::TableSetupColumn(t);
        ImGui::TableSetupScrollFreeze(0, 1);
        ImGui::TableHeadersRow();
        for (const auto& display : shown) {
            const std::size_t i = display.index;
            const RuleCells cells = rule_cells(p.rules[i]);
            ImGui::TableNextRow();
            ImGui::TableSetColumnIndex(0);
            if (ImGui::Selectable((cells[0] + "##r" + std::to_string(i)).c_str(), p.selected == static_cast<int>(i), ImGuiSelectableFlags_SpanAllColumns)) { p.selected = static_cast<int>(i); permit_fill(app, cells); }
            for (int c = 1; c < 10; ++c) { ImGui::TableSetColumnIndex(c); ImGui::TextUnformatted(display.cells[c].c_str()); }
        }
        ImGui::EndTable();
    }
    const struct { const char* label; int cell; const char* hint; } fields[] = {{"CSM", 0, "9桁"}, {"UC", 1, "0-511、複数は 12,13"}, {"秘話番号", 2, "1-32767、秘話の交信だけ照合"}, {"ch", 3, "3R15 / 351.29375、複数は 3R15,3R16"}, {"備考", 5, "貸出先など"}};
    for (const auto& f : fields) {
        ImGui::SetNextItemWidth(260 * dpi);
        ImGui::InputText((std::string(f.label) + "##pf" + std::to_string(f.cell)).c_str(), p.cell[f.cell], sizeof p.cell[f.cell]);
        ImGui::SameLine(); ImGui::TextDisabled("%s", f.hint);
    }
    ImGui::SetNextItemWidth(120 * dpi);
    const char* choices[] = {"任意", "ON", "OFF"};
    ImGui::Combo("秘話", &p.secret, choices, 3);
    ImGui::SameLine(); ImGui::TextDisabled("ON＝秘話必須 / OFF＝平文必須");
    const auto form_rule = [&]() -> std::optional<PrRule> {
        std::string error;
        auto rule = parse_rule(permit_form(app), "", error);
        if (!rule) { p.status = error; p.error = true; }
        return rule;
    };
    if (ImGui::Button("新しい行として追加")) {
        if (const auto rule = form_rule()) {
            bool same = false;
            for (const auto& r : p.rules) same = same || same_rule(r, *rule);
            if (same) { p.status = "同じ内容の行がすでにあります"; p.error = true; } else permit_write(app, std::nullopt, rule);
        }
    }
    ImGui::SameLine();
    if (ImGui::Button("選択行を更新")) {
        if (p.selected < 0) { p.status = "更新する行を一覧で選んでください"; p.error = true; }
        else if (const auto rule = form_rule()) permit_write(app, p.rules[static_cast<std::size_t>(p.selected)], rule);
    }
    ImGui::SameLine();
    if (ImGui::Button("選択行を削除")) {
        if (p.selected < 0) { p.status = "削除する行を一覧で選んでください"; p.error = true; }
        else permit_write(app, p.rules[static_cast<std::size_t>(p.selected)], std::nullopt);
    }
    ImGui::SameLine();
    if (ImGui::Button("一覧を更新")) permit_reload(app, p.selected);
    if (!p.errors.empty()) { std::string joined; for (const auto& e : p.errors) joined += (joined.empty() ? "" : " / ") + e; ImGui::TextColored({1, .45f, .4f, 1}, "読み込めなかった行（保存すると消えます）: %s", joined.c_str()); }
    if (p.status.empty()) ImGui::TextDisabled("%s", permit_file(app).c_str());
    else if (p.error) ImGui::TextColored({1, .45f, .4f, 1}, "%s", p.status.c_str());
    else ImGui::TextColored({.35f, .7f, 1, 1}, "%s", p.status.c_str());
    ImGui::End();
}

void open_permit_editor(App& app, const std::array<std::string, 6>* preset) {
    permit_reload(app);
    auto& p = app.permit;
    p.open = true; p.status.clear(); p.error = false;
    if (preset) {
        permit_fill(app, {(*preset)[0], (*preset)[1], (*preset)[2], (*preset)[3], (*preset)[4], ""});
        p.status = "選択中の録音の内容を入れました。確認して「新しい行として追加」を押してください。";
    }
}

// the volume and tone settings of the tool as a player source (what start_playback gives it)
Player::Source listening_settings(const App& app) {
    Player::Source source;
    source.normalize = app.normalize;
    source.follow = app.follow;
    source.tuning = app.tuning;
    return source;
}

void write_wav16(const std::string& path, const std::vector<std::int16_t>& pcm, int rate) {
    std::ofstream out(P(path), std::ios::binary | std::ios::trunc);
    const std::uint32_t data_bytes = static_cast<std::uint32_t>(pcm.size() * 2), riff = 36 + data_bytes, fmt = 16, byte_rate = static_cast<std::uint32_t>(rate) * 2, sample_rate = static_cast<std::uint32_t>(rate);
    const std::uint16_t tag = 1, channels = 1, align = 2, bits = 16;
    out.write("RIFF", 4); out.write(reinterpret_cast<const char*>(&riff), 4); out.write("WAVEfmt ", 8); out.write(reinterpret_cast<const char*>(&fmt), 4);
    out.write(reinterpret_cast<const char*>(&tag), 2); out.write(reinterpret_cast<const char*>(&channels), 2); out.write(reinterpret_cast<const char*>(&sample_rate), 4);
    out.write(reinterpret_cast<const char*>(&byte_rate), 4); out.write(reinterpret_cast<const char*>(&align), 2); out.write(reinterpret_cast<const char*>(&bits), 2);
    out.write("data", 4); out.write(reinterpret_cast<const char*>(&data_bytes), 4);
    out.write(reinterpret_cast<const char*>(pcm.data()), static_cast<std::streamsize>(data_bytes));
}

std::vector<std::int16_t> to_pcm16(const std::vector<float>& wav) {
    std::vector<std::int16_t> out(wav.size());
    for (std::size_t i = 0; i < wav.size(); ++i) out[i] = static_cast<std::int16_t>(std::clamp(std::lround(wav[i] * 32767.0f), -32768L, 32767L));
    return out;
}

// AI音声強調: the audio of the playing recording (before the listening volume) goes through VoiceFixer; the result is saved as <name>_enh_<plain|key..>.wav (44.1 kHz, as the Python tool does) and played
void start_enhance(App& app) {
    if (app.enhance_running.load() || app.playing_path.empty()) return;
    std::vector<std::int16_t> raw = app.player.raw_audio();
    if (raw.empty()) { std::lock_guard<std::mutex> g(app.enhance_lock); app.enhance_status = "先に録音を再生してください（復号が終わってから強調できます）"; return; }
    if (app.enhance_thread.joinable()) app.enhance_thread.join();
    const std::string path = app.playing_path;
    const std::string key = stripped(app.key_text);
    const auto engines=app.playback_engines.apply(app.options);
    const std::string cache_key = path + "|" + (key.empty() ? "0" : key) + "|" + std::to_string(raw.size()) + "|" +
        engines.value("playback_engine",std::string("auto")) + "|" + engines.value("ralcwi_playback_engine",std::string("auto"));
    if (const auto hit = app.enhance_cache.find(cache_key); hit != app.enhance_cache.end()) {   // enhanced before: no second run
        std::lock_guard<std::mutex> g(app.enhance_lock);
        app.enhance_result = hit->second; app.enhance_result_for = path; app.enhance_result_note = "AI音声強調（前回の結果）"; app.enhance_ready = true; app.enhance_status = "AI音声強調: 前回の結果を使います";
        return;
    }
    app.enhance_running = true;
    { std::lock_guard<std::mutex> g(app.enhance_lock); app.enhance_status = "AI音声強調 準備中…"; }
    app.enhance_thread = std::thread([&app, raw = std::move(raw), path, key, cache_key] {
        std::string status;
        try {
            const auto say = [&](const std::string& text) { std::lock_guard<std::mutex> g(app.enhance_lock); app.enhance_status = text; };
            if (!app.enhance_engine) {
                say("VoiceFixer を読み込み中…（初回は数秒）");
                const std::wstring dir = wide((fs::path(P(app.repo_root)) / "vocoders" / "voicefixer").u8string());
                const std::wstring cpu = wide((fs::path(P(app.repo_root)) / "python" / "Lib" / "site-packages" / "onnxruntime" / "capi" / "onnxruntime.dll").u8string());
                app.enhance_engine = std::make_unique<t98::voicefixer::VoiceFixerEngine>(dir, cpu);
            }
            say(std::string("AI音声強調 実行中…（") + app.enhance_engine->backend() + "）");
            std::vector<float> wav(raw.size());
            for (std::size_t i = 0; i < raw.size(); ++i) wav[i] = static_cast<float>(raw[i]) / 32768.0f;
            const std::vector<float> in44 = t98::voicefixer::resample(wav, 48000, t98::voicefixer::VoiceFixerEngine::kSampleRate);
            const std::vector<float> restored = app.enhance_engine->restore(in44);
            if (restored.empty()) throw std::runtime_error("強調の結果が空です");
            const std::vector<std::int16_t> pcm44 = to_pcm16(restored);
            const std::string base = recording_base(path), day = day_folder(base);
            const fs::path folder = fs::path(P(app.data_dir)) / "rec" / (day.empty() ? "" : day);
            std::error_code ec;
            fs::create_directories(folder, ec);
            const std::string label = key.empty() || key == "0" ? "plain" : "key" + key;
            write_wav16((folder / (base + "_enh_" + label + ".wav")).u8string(), pcm44, t98::voicefixer::VoiceFixerEngine::kSampleRate);
            const std::vector<float> out48 = t98::voicefixer::resample(restored, t98::voicefixer::VoiceFixerEngine::kSampleRate, 48000);
            {
                std::lock_guard<std::mutex> g(app.enhance_lock);
                app.enhance_result = to_pcm16(out48);
                app.enhance_cache[cache_key] = app.enhance_result;
                app.enhance_cache_order.push_back(cache_key);
                while (app.enhance_cache_order.size() > 6) { app.enhance_cache.erase(app.enhance_cache_order.front()); app.enhance_cache_order.erase(app.enhance_cache_order.begin()); }
                app.enhance_result_for = path;
                app.enhance_result_note = std::string("AI音声強調（") + app.enhance_engine->backend() + "）";
                app.enhance_ready = true;
                app.enhance_status = "強調完了: " + base + "_enh_" + label + ".wav";
            }
        } catch (const std::exception& e) { std::lock_guard<std::mutex> g(app.enhance_lock); app.enhance_status = std::string("AI強調エラー: ") + e.what(); app.enhance_failed = true; }
        app.enhance_running = false;
    });
}

void start_stats(App& app) {
    if (app.stats_running.exchange(true)) return;
    if (app.stats_thread.joinable()) app.stats_thread.join();
    { std::lock_guard<std::mutex> g(app.stats_lock); app.stats_message = "統計を集計中…（初回は録音の数によって数分かかります。2回目からは新しい録音だけを読みます）"; }
    app.stats_thread = std::thread([&app] {
        std::string message;
        try {
            const auto stats = compute_stats(app.data_dir, "", [&app](int done, int total) { app.stats_done = done; app.stats_total = total; std::lock_guard<std::mutex> g(app.stats_lock); app.stats_message = "統計を集計中… " + std::to_string(done) + "/" + std::to_string(total) + " 件"; });
            const fs::path tool_dir = fs::path(P(app.app_root_dir));
            const fs::path chart = tool_dir / "chart.umd.min.js";
            std::error_code ec;
            const bool local = fs::exists(chart, ec) && fs::file_size(chart, ec) > 100000;
            const std::string src = local ? "file:///" + chart.generic_u8string() : "https://cdn.jsdelivr.net/npm/chart.js@4.4.3/dist/chart.umd.min.js";
            const std::string out = (fs::path(P(app.data_dir)) / "stats_dashboard.html").u8string();
            std::string error;
            if (render_dashboard(stats, (tool_dir / "stats_dashboard.tpl.html").u8string(), src, out, &error)) {
                CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
                ShellExecuteW(nullptr, L"open", wide(out).c_str(), nullptr, nullptr, SW_SHOWNORMAL);
                message = "統計を表示: " + std::to_string(stats["meta"]["n_sessions"].get<long long>()) + "交信 / edu " + std::to_string(stats["meta"]["n_edu"].get<long long>()) + "件 → ブラウザで開きました（日時範囲で絞り込めます）。";
            } else message = "統計エラー: " + error;
        } catch (const std::exception& e) { message = std::string("統計エラー: ") + e.what(); }
        { std::lock_guard<std::mutex> g(app.stats_lock); app.stats_message = message; }
        app.stats_running = false;
    });
}

bool draw_playback_engines(App& app,float dpi) {
    if(app.engine_scan.valid()&&app.engine_scan.wait_for(std::chrono::seconds(0))==std::future_status::ready){
        try{app.engine_catalog=app.engine_scan.get();app.engine_error.clear();}catch(const std::exception& e){app.engine_error=e.what();}
    }
    ImGui::TextUnformatted("再生エンジン（記録確認ツール専用）");ImGui::SameLine();
    ImGui::BeginDisabled(app.engine_scan.valid());
    if(ImGui::SmallButton("一覧を再確認"))app.engine_scan=std::async(std::launch::async,[root=app.app_root_dir]{return native_vocoder_catalog(root,true);});
    ImGui::EndDisabled();
    if(app.engine_scan.valid()){ImGui::SameLine();ImGui::TextDisabled("確認中…");}
    bool reload=false;
    ImGui::BeginDisabled(app.enhance_running.load());
    for(int kind=0;kind<2;++kind){
        const char* name=kind?"ralcwi":"ambe";auto& selected=kind?app.playback_engines.ralcwi:app.playback_engines.ambe;
        auto rows=app.engine_catalog.value(name,nlohmann::ordered_json::array());
        if(rows.empty())rows.push_back({{"id","auto"},{"label","既定（従来の再生エンジン）"},{"available",true}});
        auto label=selected=="inherit"?std::string("受信設定に従う"):selected;
        for(const auto& row:rows)if(row.value("id",std::string())==selected)label=row.value("label",selected);
        ImGui::PushID(name);ImGui::TextUnformatted(kind?"RALCWI":"AMBE+2");ImGui::SameLine(80*dpi);
        ImGui::SetNextItemWidth(std::min(460*dpi,ImGui::GetContentRegionAvail().x));
        std::string picked=selected;
        if(ImGui::BeginCombo("##engine",label.c_str())){
            if(ImGui::Selectable("受信設定に従う",selected=="inherit"))picked="inherit";
            for(const auto& row:rows){const auto id=row.value("id",std::string()),text=row.value("label",id);const bool available=row.value("available",false);
                ImGui::BeginDisabled(!available);if(ImGui::Selectable((text+"##"+id).c_str(),selected==id))picked=id;ImGui::EndDisabled();
                if(ImGui::IsItemHovered(ImGuiHoveredFlags_AllowWhenDisabled)){
                    const auto err=row.find("error");std::string tip=!available&&err!=row.end()&&err->is_string()?err->get<std::string>():row.value("note",std::string());
                    if(id!="auto")tip+=(tip.empty()?"":"\n")+std::string("このエンジンは専用の復号ワーカーで再生します。");
                    if(!tip.empty())ImGui::SetTooltip("%s",tip.c_str());
                }
            }ImGui::EndCombo();
        }
        if(picked!=selected){selected=picked;auto config=read_config(app);app.playback_engines.save(config);write_config(app,config);
            if(!app.playing_path.empty()){
                std::ifstream file(P(app.playing_path),std::ios::binary);char head[50]={};file.read(head,sizeof head);
                const bool ralcwi=file.gcount()>=50&&std::string(head,8)=="T98RAW03"&&head[49]==1;
                if(ralcwi==(kind==1)){const bool play=app.player.state().playing||(!app.auto_enhance_path.empty()&&app.auto_autoplay);
                    app.enhanced_path.clear();app.chain_from.clear();start_playback(app,app.playing_path,play);reload=true;}
            }
        }
        ImGui::PopID();
    }ImGui::EndDisabled();
    if(app.enhance_running.load())ImGui::TextDisabled("AI強調が終わるとエンジンを変更できます。");
    if(!app.engine_error.empty())ImGui::TextColored({1,.4f,.35f,1},"%s",app.engine_error.c_str());
    return reload;
}

void draw_player(App& app, float dpi) {
    poll_key_search(app);
    ensure_spectrogram_texture(app);
    const Player::State state = app.player.state();
    const bool current = !app.playing_path.empty();
    if (state.generation != app.uploaded_generation || state.spectrogram_columns != app.uploaded_columns) {   // the spectrogram grew: upload it
        int columns = 0;
        const auto pixels = app.player.spectrogram_pixels(columns);
        if (app.spectrogram_texture) app.context->UpdateSubresource(app.spectrogram_texture.Get(), 0, nullptr, pixels.data(), kSpectrogramWidth * 4, 0);
        app.uploaded_columns = state.spectrogram_columns;
        app.uploaded_generation = state.generation;
    }
    {   // the enhanced sound is ready: it replaces the playing sound (the listening volume and tone are applied to it)
        std::vector<std::int16_t> ready;
        std::string for_path, note;
        { std::lock_guard<std::mutex> g(app.enhance_lock); if (app.enhance_ready) { app.enhance_ready = false; ready = std::move(app.enhance_result); for_path = app.enhance_result_for; note = app.enhance_result_note; } }
        if (!ready.empty() && for_path == app.playing_path) { app.player.load_pcm(std::move(ready), listening_settings(app), note, true); app.enhanced_path = for_path; app.key_note = note; }
    }
    ImGui::BeginDisabled(!current);
    if (ImGui::Button(state.playing ? "|| 一時停止" : "▶ 再生")) { if (state.playing) app.player.pause(); else app.player.play(); }
    ImGui::SameLine();
    if (ImGui::Button("■ 停止")) app.player.stop();
    ImGui::EndDisabled();
    ImGui::SameLine();
    {   // AI強調: a switch. ON = a recording is enhanced as soon as it is decoded and the enhanced sound plays; OFF = the sound as decoded
        ImGui::AlignTextToFramePadding();
        ImGui::TextUnformatted("AI強調");
        ImGui::SameLine();
        const float height = ImGui::GetFrameHeight() * 0.8f, width = height * 1.9f;
        const ImVec2 at = ImGui::GetCursorScreenPos();
        const ImVec2 origin = {at.x, at.y + (ImGui::GetFrameHeight() - height) * 0.5f};
        const bool clicked = ImGui::InvisibleButton("##aiswitch", {width, ImGui::GetFrameHeight()});
        auto* list = ImGui::GetWindowDrawList();
        const bool on = app.ai_auto;
        list->AddRectFilled(origin, {origin.x + width, origin.y + height}, on ? IM_COL32(48, 168, 92, 255) : IM_COL32(95, 100, 110, 255), height * 0.5f);
        const float knob = height * 0.5f - 2 * dpi;
        list->AddCircleFilled({on ? origin.x + width - height * 0.5f : origin.x + height * 0.5f, origin.y + height * 0.5f}, knob, IM_COL32(245, 245, 245, 255));
        ImGui::SameLine();
        ImGui::TextUnformatted(on ? "ON" : "OFF");
        if (ImGui::IsMouseHoveringRect(origin, {origin.x + width, origin.y + height})) ImGui::SetTooltip("ON: 録音を再生するとき、復号が終わったら自動でAI強調して、強調した音を再生します");
        if (clicked) {
            app.ai_auto = !app.ai_auto;
            auto config = read_config(app);
            config["ai_enhance_auto"] = app.ai_auto;
            write_config(app, config);
            if (!app.playing_path.empty()) {
                if (app.ai_auto && !state.decoding && state.decoded > 0 && !app.enhance_running.load()) start_enhance(app);   // now, for the sound that is open
                else if (!app.ai_auto && app.enhanced_path == app.playing_path) { app.enhanced_path.clear(); start_playback(app, app.playing_path, true); }   // back to the sound as decoded
            }
        }
    }
    if (app.ai_auto && !app.auto_enhance_path.empty() && app.auto_enhance_path == app.playing_path && !state.decoding && state.loaded && !app.enhance_running.load()) {
        app.auto_enhance_path.clear();
        if (state.decoded > 0 && state.error.empty()) start_enhance(app);
        else if (app.auto_autoplay) app.player.play();   // nothing to enhance: play what there is
    }
    if (app.ai_auto && !app.enhance_engine && !app.enhance_running.load() && !app.enhance_preload_started && app.speakers_loaded) {   // the models take a few seconds to load: do it before the first recording
        app.enhance_preload_started = true;
        if (app.enhance_thread.joinable()) app.enhance_thread.join();
        app.enhance_running = true;
        app.enhance_thread = std::thread([&app] {
            try {
                const std::wstring dir = wide((fs::path(P(app.repo_root)) / "vocoders" / "voicefixer").u8string());
                const std::wstring cpu = wide((fs::path(P(app.repo_root)) / "python" / "Lib" / "site-packages" / "onnxruntime" / "capi" / "onnxruntime.dll").u8string());
                app.enhance_engine = std::make_unique<t98::voicefixer::VoiceFixerEngine>(dir, cpu);
            } catch (const std::exception&) {}   // the first enhancement reports it
            app.enhance_running = false;
        });
    }
    if (app.enhance_failed) { app.enhance_failed = false; if (app.auto_autoplay && !app.playing_path.empty()) app.player.play(); }   // the enhancement failed: the original sound plays
    ImGui::SameLine(); ImGui::TextUnformatted("鍵");
    ImGui::SameLine(); ImGui::SetNextItemWidth(110 * dpi);
    ImGui::InputText("##key", app.key_text, sizeof app.key_text);
    ImGui::SameLine();
    if (ImGui::Button("この鍵で再生") && !app.playing_path.empty()) { app.key_for_path = app.playing_path; start_playback(app, app.playing_path, true); }
    ImGui::SameLine();
    if (ImGui::Button("鍵を探索") && !app.playing_path.empty()) {   // search again whatever is known (KeyTool._search with the playing recording)
        app.player.stop();
        app.pending_path = app.playing_path; app.pending_autoplay = true; app.key_for_path = app.playing_path;
        app.key_job.start(app.playing_path); app.key_note = "鍵を探索中…"; app.candidates.clear();
    }
    ImGui::SameLine();
    if (ImGui::Button("鍵の紐づけ…")) app.bindings_open = !app.bindings_open;
    ImGui::SameLine();
    if (ImGui::Button("音量・聞き取り調整…")) app.tuning_open = !app.tuning_open;
    ImGui::SameLine(); ImGui::SetNextItemWidth(130 * dpi);
    float percent = app.volume * 100.f;
    if (ImGui::SliderFloat("音量", &percent, 0.f, 200.f, "%.0f%%")) { app.volume = percent / 100.f; app.player.set_volume(app.volume); app.settings_dirty = true; }
    if (!app.speakers_loaded) load_speakers(app);
    ImGui::SameLine();
    {   // the listening volume: automatic (the whole recording's level) or following the level of the recording; saved as key_tool.py does
        bool changed = ImGui::Checkbox("音量自動", &app.normalize);
        if (app.normalize) { ImGui::SameLine(); changed = ImGui::Checkbox("緩やかに追従", &app.follow) || changed; }
        if (changed) {
            auto config = read_config(app);
            config["norm"] = app.normalize;
            config["volume_follow"] = app.follow;
            write_config(app, config);
            if (!app.playing_path.empty()) start_playback(app, app.playing_path, true);   // the volume is part of the render
        }
    }
    ImGui::SameLine(); ImGui::SetNextItemWidth(220 * dpi);
    if (ImGui::BeginCombo("##speaker", app.speakers[static_cast<std::size_t>(app.speaker)].first.c_str())) {
        for (std::size_t i = 0; i < app.speakers.size(); ++i) {
            if (ImGui::Selectable((app.speakers[i].first + "##sp" + std::to_string(i)).c_str(), static_cast<int>(i) == app.speaker)) pick_speaker(app, static_cast<int>(i));
        }
        ImGui::EndCombo();
    }
    if (current) { ImGui::SameLine(); ImGui::TextDisabled("%s / %s%s", clock_text(state.position).c_str(), clock_text(std::max(state.expected, state.decoded)).c_str(), state.decoding ? "  復号中…" : ""); }
    if (!state.error.empty()) ImGui::TextColored({1, .4f, .35f, 1}, "%s", state.error.c_str());
    if(state.decoding&&!state.decoded&&!state.note.empty())ImGui::TextDisabled("%s",state.note.c_str());
    if(draw_playback_engines(app,dpi))return;
    {   // 連続再生: from the selected recording on, in time order (names begin with the time), the next one starts when one ends; at the newest it waits for the next to arrive
        ImGui::Checkbox("連続再生（終わったら次の録音へ）", &app.chain);
        if (app.chain) {
            ImGui::SameLine(); ImGui::SetNextItemWidth(150 * dpi);
            const char* directions[] = {"新しい方へ（時間順）", "古い方へ"};
            ImGui::Combo("##chaindir", &app.chain_direction, directions, 2);
            if (app.chain_waiting) { ImGui::SameLine(); ImGui::TextDisabled("最新まで再生しました。次の録音を待っています…"); }
        }
        if (app.chain && current) {
            const bool held = app.hold_path == app.playing_path && app.pending_path.empty();   // the auto play was held: skip to the next
            const bool ended = held || (state.finished && !state.decoding) || (!state.error.empty() && !state.playing && !state.decoding);
            if (ended && app.chain_from != app.playing_path) app.chain_waiting = true;   // handled below, now and each time the list changes
            if (!ended) { app.chain_waiting = false; app.chain_from.clear(); }   // played again: its end counts again
            if (app.chain_waiting) {
                const Snapshot list = app.browser.snapshot();
                const std::string here = file_name(app.playing_path);
                const Row* best = nullptr;
                if (list.rows) for (const auto& row : *list.rows) {
                    const std::string name = file_name(row.path);
                    if (app.chain_direction == 0 ? name > here : name < here)
                        if (!best || (app.chain_direction == 0 ? name < file_name(best->path) : name > file_name(best->path))) best = &row;
                }
                if (best) {
                    const std::string next = best->path;
                    app.chain_from = app.playing_path;
                    app.chain_waiting = false;
                    app.selected = {next}; app.anchor = next; app.scroll_to = next;
                    app.key_for_path.clear();
                    start_playback(app, next, true);
                }
            }
        } else if (!app.chain) app.chain_waiting = false;
    }
    { std::string text; { std::lock_guard<std::mutex> g(app.enhance_lock); text = app.enhance_status; } if (!text.empty()) ImGui::TextDisabled("%s", text.c_str()); }
    if (current && !app.key_note.empty()) ImGui::TextDisabled("鍵: %s", app.key_note.c_str());
    if (!app.candidates.empty()) {   // the candidates of the last search: a double click plays with that key
        ImGui::TextDisabled("鍵の候補（ダブルクリックで試聴。一致率は正解確率ではありません）:");
        int shown = 0;
        for (const auto& c : app.candidates) {
            if (++shown > 5) break;
            char line[128];
            std::snprintf(line, sizeof line, "%s   一致 %.0f%%   声らしさ %s%s", key_text_of(c.key).c_str(), c.match * 100.0, c.speech ? std::to_string(static_cast<int>(*c.speech * 100)).append("%").c_str() : "判定なし", c.speech && *c.speech >= 0.45 && c.pairs >= 10 ? "  ✓" : "");
            ImGui::PushID(shown);
            if (ImGui::Selectable(line, false, ImGuiSelectableFlags_AllowDoubleClick) && ImGui::IsMouseDoubleClicked(0) && !app.playing_path.empty()) {   // a Selectable answers a double click only with this flag
                std::snprintf(app.key_text, sizeof app.key_text, "%s", key_text_of(c.key).c_str());
                app.key_for_path = app.playing_path;
                app.force_secret_path = app.playing_path;   // the candidate settles it: a secret call with this key
                start_playback(app, app.playing_path, true);
                app.key_note = "選んだ候補の鍵 " + key_text_of(c.key) + "（一致 " + std::to_string(static_cast<int>(c.match * 100)) + "%）で再生";   // not "key unknown" while it plays with a key
            }
            ImGui::PopID();
        }
    }
    // the spectrogram with the play position; a click seeks
    const float width = ImGui::GetContentRegionAvail().x, height = 96 * dpi;
    const ImVec2 origin = ImGui::GetCursorScreenPos();
    ImGui::InvisibleButton("##spectrogram", {width, height});
    auto* draw = ImGui::GetWindowDrawList();
    draw->AddRectFilled(origin, {origin.x + width, origin.y + height}, IM_COL32(0, 0, 0, 255));
    if (app.spectrogram_view) draw->AddImage(ImTextureRef(app.spectrogram_view.Get()), origin, {origin.x + width, origin.y + height});
    const std::size_t total = std::max(state.expected, state.decoded);
    if (current && total) {
        const float x = origin.x + width * static_cast<float>(state.position) / static_cast<float>(total);
        draw->AddLine({x, origin.y}, {x, origin.y + height}, IM_COL32(255, 160, 40, 255), 2.f * dpi);
        if (ImGui::IsItemClicked(0)) app.player.seek(static_cast<double>(ImGui::GetMousePos().x - origin.x) / width);
    }
    if (current && app.csm_for == app.playing_path) {   // a station change: a yellow line and the CSM; a grey "?" where one may have happened unread
        for (const int frame : app.csm_suspects) {
            const float x = origin.x + width * static_cast<float>(frame) / static_cast<float>(std::max(1, app.csm_frames));
            draw->AddLine({x, origin.y}, {x, origin.y + height}, IM_COL32(176, 184, 196, 255), 1.f);
            draw->AddText({x + 4 * dpi, origin.y + 2 * dpi}, IM_COL32(176, 184, 196, 255), "?");
        }
        if (distinct_stations(app.csm_segments_).size() > 1) {
            const float whole = static_cast<float>(std::max(1, app.csm_segments_.back().end));
            for (std::size_t i = 0; i < app.csm_segments_.size(); ++i) {
                const auto& s = app.csm_segments_[i];
                const float x = origin.x + width * static_cast<float>(s.start) / whole;
                if (i) draw->AddLine({x, origin.y}, {x, origin.y + height}, IM_COL32(255, 209, 102, 255), 1.f);
                const auto alias = app.csm_aliases.find(s.csm);
                const std::string label = s.csm + (alias != app.csm_aliases.end() && !alias->second.empty() ? "  " + alias->second : "");
                draw->AddText({x + 4 * dpi, origin.y + 2 * dpi}, IM_COL32(0, 0, 0, 255), label.c_str());
                draw->AddText({x + 3 * dpi, origin.y + 1 * dpi}, IM_COL32(255, 209, 102, 255), label.c_str());
            }
        }
        if (!app.csm_text.empty()) ImGui::TextDisabled("%s", app.csm_text.c_str());
    }
    if (current && app.csm_for == app.playing_path && !app.timeline.runs.empty()) {   // the recorded time axis, the same horizontal axis as the spectrogram
        const auto color = [](SlotState s) {
            switch (s) {
                case SlotState::Received: return IM_COL32(0x3b, 0x82, 0xa0, 255);
                case SlotState::Missing: return IM_COL32(0xc2, 0x3b, 0x32, 255);
                case SlotState::FecBad: return IM_COL32(0xd5, 0x8a, 0x18, 255);
                case SlotState::Suppressed: return IM_COL32(0x9b, 0x60, 0xb1, 255);
                case SlotState::NonVoice: return IM_COL32(0xcb, 0xd5, 0xdf, 255);
                case SlotState::Unknown: return IM_COL32(0x6b, 0x72, 0x80, 255);
            }
            return IM_COL32(0, 0, 0, 255);
        };
        const double slots = static_cast<double>(std::max<long long>(1, app.timeline.duration_ms / 20));
        const ImVec2 strip = ImGui::GetCursorScreenPos();
        const float strip_height = 12 * dpi;
        ImGui::InvisibleButton("##gapstrip", {width, strip_height});
        for (const auto& run : app.timeline.runs) {
            const float x0 = strip.x + width * static_cast<float>(run.start / slots), x1 = std::max(x0 + 1.f, strip.x + width * static_cast<float>(run.end / slots));
            draw->AddRectFilled({x0, strip.y}, {x1, strip.y + strip_height}, color(run.state));
            if (run.state == SlotState::Missing || run.state == SlotState::FecBad || run.state == SlotState::Suppressed)   // shade the spectrogram where the sound is not the speech
                draw->AddRectFilled({x0, origin.y}, {x1, origin.y + height}, (color(run.state) & 0x00ffffffu) | (70u << 24));
        }
        if (ImGui::IsItemHovered()) {
            const double at = (ImGui::GetMousePos().x - strip.x) / width * slots;
            for (const auto& run : app.timeline.runs)
                if (at >= run.start && at < run.end) { ImGui::SetTooltip("%.2f〜%.2f秒: %s", run.start * 0.02, run.end * 0.02, slot_state_label(run.state)); break; }
        }
        std::string text = "欠落を含む記録上の時間軸（上と同じ横軸）";
        if (app.timeline.loss_pct) { char t[96]; std::snprintf(t, sizeof t, " / 内部欠落 %.1f%%・最長 %lldms / 欠落 %lld×80ms", *app.timeline.loss_pct, *app.timeline.max_gap_ms, *app.timeline.lost); text += t; }
        ImGui::TextDisabled("%s", text.c_str());
    }
}

struct TuningField { const char* name; const char* label; int low, high, step; const char* suffix; const char* special; int def; bool signed_value; };
const TuningField kTuning[] = {
    {"agc_target_db", "揃える音量", -40, -6, 1, " dB", "", -18, false},
    {"agc_max_boost_db", "最大の持ち上げ", 0, 30, 1, " dB", "", 21, true},
    {"agc_floor_db", "声と判定する下限", -70, -20, 1, " dB", "", -40, false},
    {"listen_gain_db", "固定ゲイン", -12, 24, 1, " dB", "", 0, true},
    {"listen_noise_percent", "ノイズ除去", 0, 100, 1, " %", "オフ", 0, false},
    {"listen_low_cut_hz", "低音カット", 0, 800, 10, " Hz", "オフ", 0, false},
    {"listen_high_cut_hz", "高音カット", 1500, 4000, 100, " Hz", "", 4000, false},
    {"listen_clarity_db", "声の明瞭さ", 0, 12, 1, " dB", "オフ", 0, true},
    {"listen_compression", "強弱の圧縮", 0, 100, 1, "", "オフ", 0, false},
};

int tuning_value(const App& app, const TuningField& f) {   // clean_value: clamped, the default when unusable
    const auto it = app.tuning.find(f.name);
    if (it == app.tuning.end() || !it->is_number()) return f.def;
    return std::min(f.high, std::max(f.low, static_cast<int>(std::lround(it->get<double>()))));
}

// 音量・聞き取り調整 (listen_tuning_window.py): the tool's own values, saved when a slider is released; they apply to the sound re-rendered
void draw_tuning_window(App& app, float dpi) {
    if (!app.tuning_open) return;
    ImGui::SetNextWindowSize({480 * dpi, 440 * dpi}, ImGuiCond_FirstUseEver);
    if (!ImGui::Begin("音量・聞き取り調整（記録確認ツール専用）", &app.tuning_open)) { ImGui::End(); return; }
    bool changed = false;
    const auto section = [&](const char* title, const char* note, std::initializer_list<const char*> names) {
        if (title[0]) ImGui::SeparatorText(title);
        for (const char* name : names) {
            for (const TuningField& f : kTuning) {
                if (std::string(f.name) != name) continue;
                int value = tuning_value(app, f);
                char text[48];
                if (value == f.low && f.special[0]) std::snprintf(text, sizeof text, "%s", f.special);
                else if (std::string(f.name) == "listen_high_cut_hz" && value == f.high) std::snprintf(text, sizeof text, "オフ");
                else std::snprintf(text, sizeof text, "%s%d%s", f.signed_value && value > 0 ? "+" : "", value, f.suffix);
                ImGui::SetNextItemWidth(240 * dpi);
                const bool moved = ImGui::SliderInt((std::string(f.label) + "##" + f.name).c_str(), &value, f.low, f.high, text);
                if (moved) app.tuning[f.name] = (value - f.low) % f.step ? f.low + (value - f.low) / f.step * f.step : value;
                if (ImGui::IsItemDeactivatedAfterEdit()) changed = true;
            }
        }
        if (note[0]) ImGui::TextDisabled("%s", note);
    };
    section("音量の自動調整（AGC）", "「受信と同じ処理」の試聴にだけ効きます。", {"agc_target_db", "agc_max_boost_db"});
    {   // the speed of the AGC (slow / normal / fast)
        std::string speed = app.tuning.value("agc_speed", std::string("normal"));
        ImGui::Text("合わせる速さ");
        for (const auto& [id, label] : {std::pair<const char*, const char*>{"slow", "遅"}, {"normal", "標準"}, {"fast", "速"}}) {
            ImGui::SameLine();
            if (ImGui::RadioButton(label, speed == id)) { app.tuning["agc_speed"] = id; changed = true; }
        }
    }
    section("", "", {"agc_floor_db"});
    section("全体の音量", "", {"listen_gain_db"});
    section("聞き取りやすくする", "どの試聴処理にも効きます。保存される録音は変わりません。", {"listen_noise_percent", "listen_low_cut_hz", "listen_high_cut_hz", "listen_clarity_db", "listen_compression"});
    if (ImGui::Button("初期値に戻す")) {
        for (const char* name : {"listen_noise_percent", "listen_low_cut_hz", "listen_high_cut_hz", "listen_clarity_db", "listen_compression"}) app.tuning.erase(name);
        changed = true;
    }
    ImGui::TextDisabled("受信中のスピーカー再生とは別の値です。変更は離したときに保存し、再生中の音にも掛け直します。");
    ImGui::End();
    if (changed) {
        auto config = read_config(app);
        config["listen_tuning"] = app.tuning;
        write_config(app, config);
        if (!app.playing_path.empty()) start_playback(app, app.playing_path, true);
    }
}

void draw_alias_editor(App& app, float dpi) {
    AliasEditor& e = app.aliases;
    if (!e.open) return;
    ImGui::SetNextWindowSize({480 * dpi, 440 * dpi}, ImGuiCond_FirstUseEver);
    if (!ImGui::Begin(e.title(), &e.open)) { ImGui::End(); return; }
    ImGui::Text("登録済みの%s別名(選ぶと下欄で編集)", e.key_label());
    if (ImGui::BeginChild("##aliases", {0, -(120 * dpi)}, ImGuiChildFlags_Borders)) {
        for (std::size_t i = 0; i < e.rows.size(); ++i) {
            const std::string text = e.rows[i].first + "  →  " + e.rows[i].second;
            if (ImGui::Selectable((text + "##" + std::to_string(i)).c_str(), e.rows[i].first == stripped(e.key))) {
                std::snprintf(e.key, sizeof e.key, "%s", e.rows[i].first.c_str());
                std::snprintf(e.alias, sizeof e.alias, "%s", e.rows[i].second.c_str());
            }
        }
    }
    ImGui::EndChild();
    ImGui::SetNextItemWidth(140 * dpi); ImGui::InputText(e.key_label(), e.key, sizeof e.key);
    ImGui::SameLine(); ImGui::TextDisabled("%s", e.key_hint());
    ImGui::SetNextItemWidth(300 * dpi); ImGui::InputText("別名", e.alias, sizeof e.alias);
    auto done = [&](const std::string& text, bool error) { e.status = text; e.error = error; };
    if (ImGui::Button("追加 / 更新")) {
        const std::string text = stripped(e.key), alias = stripped(e.alias);
        if (text.empty()) done(std::string(e.key_label()) + " を入力してください", true);
        else if (const auto k = e.parse_key(text); !k) done(std::string(e.key_label()) + " が不正です (" + e.key_hint() + ")", true);
        else if (alias.empty()) done("別名を入力してください", true);
        else {
            const auto at = std::find_if(e.rows.begin(), e.rows.end(), [&](const auto& r) { return r.first == *k; });
            if (at != e.rows.end()) at->second = alias; else e.rows.emplace_back(*k, alias);
            e.sort_rows();
            e.save(app.browser.data_dir());
            std::string note;
            if (e.kind == AliasEditor::Kind::Csm && !(k->size() == 9 && ((*k)[0] == '1' || (*k)[0] == '2') && std::all_of(k->begin(), k->end(), [](unsigned char c) { return c >= '0' && c <= '9'; }))) note = "  (※9桁BCD形式ではありません)";
            done("保存: " + *k + " → " + alias + note, false);
            app.want_refresh = true;
        }
    }
    ImGui::SameLine();
    if (ImGui::Button("削除")) {
        const auto k = e.parse_key(stripped(e.key));
        const auto at = k ? std::find_if(e.rows.begin(), e.rows.end(), [&](const auto& r) { return r.first == *k; }) : e.rows.end();
        if (at != e.rows.end()) { const std::string gone = at->first; e.rows.erase(at); e.save(app.browser.data_dir()); e.alias[0] = 0; done("削除: " + gone, false); app.want_refresh = true; }
        else done(std::string("その") + e.key_label() + "は未登録です", true);
    }
    if (!e.status.empty()) ImGui::TextColored(e.error ? ImVec4(1, .4f, .35f, 1) : ImVec4(.4f, .75f, 1, 1), "%s", e.status.c_str());
    ImGui::End();
}

void draw(App& app, float dpi) {
    const ImGuiViewport* viewport = ImGui::GetMainViewport();
    ImGui::SetNextWindowPos(viewport->Pos);
    ImGui::SetNextWindowSize(viewport->Size);
    ImGui::Begin("##tool", nullptr, ImGuiWindowFlags_NoDecoration | ImGuiWindowFlags_NoMove | ImGuiWindowFlags_NoSavedSettings | ImGuiWindowFlags_NoBringToFrontOnFocus);
    const Snapshot snap = app.browser.snapshot();
    const auto& rows = snap.rows;

    if (!app.pending_open.empty() && snap.generation >= app.open_generation && !snap.busy && snap.rows) {
        const auto found = std::find_if(snap.rows->begin(), snap.rows->end(), [&](const Row& r) { return _stricmp(r.path.c_str(), app.pending_open.c_str()) == 0; });
        if (found != snap.rows->end()) {
            app.selected = {found->path};
            app.anchor = found->path;
            app.scroll_to = found->path;
            app.key_for_path.clear();
            start_playback(app, found->path, true);
        } else app.key_note = "指定の録音が一覧にありません: " + file_name(app.pending_open);
        app.pending_open.clear();
        app.first_listing = false;
    }
    // the first listing is today's; when today has none, the newest day that has recordings
    if (app.first_listing && snap.generation >= 1 && !snap.busy && snap.rows) {
        app.first_listing = false;
        if (snap.rows->empty() && !snap.dates.empty() && app.query.date == today()) { app.query.date = snap.dates.front(); app.ask(); }
    }

    // the toolbar
    ImGui::AlignTextToFramePadding();
    ImGui::TextUnformatted("日付");
    ImGui::SameLine();
    ImGui::SetNextItemWidth(130 * dpi);
    const std::string current = app.query.date.empty() ? std::string("すべて") : day_text(app.query.date);
    if (ImGui::BeginCombo("##date", current.c_str())) {
        if (ImGui::Selectable("すべて", app.query.date.empty())) { app.query.date.clear(); app.ask(); }
        for (const auto& d : snap.dates) if (ImGui::Selectable(day_text(d).c_str(), d == app.query.date)) { app.query.date = d; app.ask(); }
        ImGui::EndCombo();
    }
    ImGui::SameLine();
    if (ImGui::Checkbox("CRCで絞る", &app.query.hide_low)) app.ask();
    if (app.query.hide_low) {
        ImGui::SameLine(); ImGui::SetNextItemWidth(60 * dpi);
        if (ImGui::InputInt("##qmin", &app.query.crc_min, 0, 0)) { app.query.crc_min = std::clamp(app.query.crc_min, 0, 100); app.ask(); }
        ImGui::SameLine(); ImGui::TextUnformatted("〜"); ImGui::SameLine(); ImGui::SetNextItemWidth(60 * dpi);
        if (ImGui::InputInt("##qmax", &app.query.crc_max, 0, 0)) { app.query.crc_max = std::clamp(app.query.crc_max, 0, 100); app.ask(); }
        ImGui::SameLine();
        if (ImGui::Checkbox("不明も表示", &app.query.keep_unknown)) app.ask();
    }
    ImGui::SameLine();
    if (ImGui::Button("絞り込み…")) app.filter_open = !app.filter_open;
    ImGui::SameLine();
    ImGui::SameLine();
    if (ImGui::Button("更新")) app.ask(true);
    ImGui::SameLine();
    ImGui::BeginDisabled(app.stats_running.load());
    if (ImGui::Button("統計（全録音）")) start_stats(app);
    ImGui::EndDisabled();
    ImGui::SameLine();
    if (ImGui::Button("利用許可リスト…")) open_permit_editor(app, nullptr);
    ImGui::SameLine();
    if (ImGui::Button("フレーム解析…")) app.anatomy.open(app.data_dir, app.selected.size() == 1 ? *app.selected.begin() : "");
    ImGui::SameLine();
    { std::string message; { std::lock_guard<std::mutex> g(app.stats_lock); message = app.stats_message; } if (!message.empty()) { ImGui::TextDisabled("%s", message.c_str()); ImGui::SameLine(); } }
    char count[96];
    std::snprintf(count, sizeof count, "%zu 件", rows ? rows->size() : 0u);
    ImGui::TextUnformatted(count);
    if (snap.busy) {
        ImGui::SameLine();
        ImGui::TextDisabled("%s %zu/%zu", snap.stage.c_str(), snap.done, snap.total);
    }
    if (!snap.error.empty()) ImGui::TextColored({1, .4f, .4f, 1}, "%s", snap.error.c_str());

    // the conditions in force, each removable
    {
        const auto conditions = filter_conditions(app.query.filters, app.browser.texts(), app.query.hide_low, app.query.crc_min, app.query.crc_max, app.query.keep_unknown);
        if (!conditions.empty()) {
            ImGui::TextDisabled("絞込:");
            for (const auto& [key, text] : conditions) {
                ImGui::SameLine();
                ImGui::PushID(key.c_str());
                if (ImGui::SmallButton((text + " ×").c_str())) {
                    if (key.rfind("field:", 0) == 0) erase_field(app.query.filters, key.substr(6));
                    else if (key == "time") app.query.filters.time.reset();
                    else if (key == "tod") app.query.filters.tod.reset();
                    else if (key == "dur") app.query.filters.duration.reset();
                    else if (key == "level") app.query.filters.level.reset();
                    else if (key == "loss") app.query.filters.loss.reset();
                    else if (key == "gap") app.query.filters.gap.reset();
                    else if (key == "crc") app.query.hide_low = false;
                    app.ask();
                }
                ImGui::PopID();
            }
        }
    }

    // the table
    const float panel = 330 * dpi;   // includes the two recording-only engine selectors
    const float height = std::max(80.f * dpi, ImGui::GetContentRegionAvail().y - panel);
    const ImGuiTableFlags flags = ImGuiTableFlags_ScrollY | ImGuiTableFlags_ScrollX | ImGuiTableFlags_Resizable | ImGuiTableFlags_Reorderable | ImGuiTableFlags_Hideable | ImGuiTableFlags_Sortable | ImGuiTableFlags_RowBg |
                                  ImGuiTableFlags_BordersInnerV | ImGuiTableFlags_SizingFixedFit | ImGuiTableFlags_NoSavedSettings;   // (own header menu, below)
    if (rows && app.viewport_rows != rows) {
        if (app.viewport_rows && app.viewport_generation == snap.generation && app.scroll_to.empty())
            app.viewport_restore = anchored_recording_scroll(*app.viewport_rows, *rows, app.viewport_scroll, app.viewport_row_height);
        else app.viewport_restore.reset();
        app.viewport_rows = rows;
        app.viewport_generation = snap.generation;
        app.viewport_restore_frames = 0;
    }
    if (!app.scroll_to.empty()) app.viewport_restore.reset();
    if (app.viewport_restore) ImGui::SetNextWindowScroll({-1, *app.viewport_restore});
    if (ImGui::BeginTable("recordings", 11, flags, {0, height})) {
        if (app.viewport_restore && (std::abs(ImGui::GetScrollY() - *app.viewport_restore) < 1.f || ++app.viewport_restore_frames >= 2)) app.viewport_restore.reset();
        ImGui::TableSetupScrollFreeze(0, 1);
        for (int i = 0; i < 11; ++i) {
            ImGuiTableColumnFlags f = ImGuiTableColumnFlags_PreferSortDescending * 0;
            if (i == 0) f |= ImGuiTableColumnFlags_DefaultSort | ImGuiTableColumnFlags_PreferSortDescending;
            if (i == 3 || i == 7) f |= ImGuiTableColumnFlags_PreferSortDescending;   // DEFAULT_DESCENDING: time, dur, crc
            ImGui::TableSetupColumn(kColumns[i].title, f, kColumns[i].width * dpi);
        }
        ImGui::TableHeadersRow();
        if (app.autofit_columns && snap.rows && !snap.busy && !snap.rows->empty()) {   // the widths of the texts the first listing holds (not the guesses of kColumns)
            app.autofit_columns = false;
            const std::size_t sample = std::min<std::size_t>(snap.rows->size(), 800);
            for (int c = 0; c < 11; ++c) {
                float width = ImGui::CalcTextSize(kColumns[c].title).x + 24 * dpi;   // the title and its sort arrow
                for (std::size_t r = 0; r < sample; ++r) width = std::max(width, ImGui::CalcTextSize((*snap.rows)[r].cells[static_cast<std::size_t>(c)].c_str()).x);
                ImGui::TableSetColumnWidth(c, width + 18 * dpi);
            }
        }
        {   // a right click on a heading opens that column's filter menu
            const ImVec2 lo = ImGui::GetItemRectMin(), hi = ImGui::GetItemRectMax();
            const ImVec2 mouse = ImGui::GetMousePos();
            if (ImGui::IsMouseReleased(ImGuiMouseButton_Right) && ImGui::IsWindowHovered() && mouse.y >= lo.y && mouse.y <= hi.y && ImGui::TableGetHoveredColumn() >= 0) {
                app.header_menu_column = ImGui::TableGetHoveredColumn();
                ImGui::OpenPopup("##headermenu");
            }
            if (ImGui::BeginPopup("##headermenu")) { draw_header_menu(app, snap, app.header_menu_column, dpi); ImGui::EndPopup(); }
        }
        if (ImGuiTableSortSpecs* specs = ImGui::TableGetSortSpecs(); specs && specs->SpecsDirty && specs->SpecsCount > 0) {
            const char* key = kColumns[specs->Specs[0].ColumnIndex].key;
            const bool desc = specs->Specs[0].SortDirection == ImGuiSortDirection_Descending;
            if (app.query.sort_column != key || app.query.descending != desc) { app.query.sort_column = key; app.query.descending = desc; app.ask(); }
            specs->SpecsDirty = false;
        }
        if (rows) {
            ImGuiListClipper clipper;
            clipper.Begin(static_cast<int>(rows->size()));
            if (!app.scroll_to.empty())
                for (std::size_t k = 0; k < rows->size(); ++k) if ((*rows)[k].path == app.scroll_to) { clipper.IncludeItemByIndex(static_cast<int>(k)); break; }
            while (clipper.Step()) for (int i = clipper.DisplayStart; i < clipper.DisplayEnd; ++i) {
                const Row& row = (*rows)[static_cast<std::size_t>(i)];
                ImGui::TableNextRow();
                ImGui::PushID(row.path.c_str());
                const bool is_selected = app.selected.count(row.path) > 0;
                if (!app.scroll_to.empty() && row.path == app.scroll_to) { ImGui::SetScrollHereY(0.5f); app.scroll_to.clear(); }
                ImGui::TableSetColumnIndex(0);
                if (ImGui::Selectable("##row", is_selected, ImGuiSelectableFlags_SpanAllColumns | ImGuiSelectableFlags_AllowOverlap)) {
                    const auto& io = ImGui::GetIO();
                    if (io.KeyShift && !app.anchor.empty()) {   // the range from the anchor
                        int from = -1;
                        for (std::size_t k = 0; k < rows->size(); ++k) if ((*rows)[k].path == app.anchor) { from = static_cast<int>(k); break; }
                        if (from >= 0) { if (!io.KeyCtrl) app.selected.clear(); for (int k = std::min(from, i); k <= std::max(from, i); ++k) app.selected.insert((*rows)[static_cast<std::size_t>(k)].path); }
                    } else if (io.KeyCtrl) {
                        if (is_selected) app.selected.erase(row.path); else app.selected.insert(row.path);
                        app.anchor = row.path;
                    } else { app.selected = {row.path}; app.anchor = row.path; }
                }
                if (ImGui::IsItemHovered() && ImGui::IsMouseDoubleClicked(0)) { app.selected = {row.path}; app.anchor = row.path; app.key_for_path.clear(); start_playback(app, row.path, true); }
                if (ImGui::BeginPopupContextItem("##menu")) {
                    if (!is_selected) { app.selected = {row.path}; app.anchor = row.path; }
                    if (app.menu_for != row.path) {   // the values of this recording: what "含む / 含まない に追加" adds
                        app.menu_for = row.path;
                        app.menu_items.clear();
                        RecordingFields fields(layout_for(app.data_dir), load_csm_alias(app.data_dir), load_manual_keys_full(app.data_dir), "");
                        const ValueTexts texts{load_user_alias(app.data_dir), load_maker_codes(app.data_dir)};
                        const auto alias = load_csm_alias(app.data_dir);
                        {   // what the permit editor starts with: CSM, UC, the secret key (a secret call only), ch and the secret flag of this recording
                            const HeaderInfo header = fields.header(row.path);
                            const Value csm = fields.field(row.path, "csm"), uc = fields.field(row.path, "user");
                            std::string key, ch;
                            if (header.secret && *header.secret) {
                                const ManualKeys keys = load_manual_keys_full(app.data_dir);
                                int found = 0;
                                if (const auto it = keys.by_csm.find(csm.s); it != keys.by_csm.end()) found = it->second;
                                if (!found && uc.kind == Value::Kind::Int) if (const auto it = keys.by_user.find(uc.i); it != keys.by_user.end()) found = it->second;
                                if (!found && header.freq_hz) if (const auto it = keys.by_freq.find(*header.freq_hz); it != keys.by_freq.end()) found = it->second;
                                if (found) key = key_text_of(found);
                            }
                            if (header.freq_hz && *header.freq_hz) {
                                std::string label = frequency_label(*header.freq_hz, fields);
                                if (fields.plan_channel(*header.freq_hz)) { for (const char* drop : {" CH", "CH"}) { const auto at = label.find(drop); if (at != std::string::npos) label.erase(at, std::strlen(drop)); } ch = label; }
                                else { char mhz[32]; std::snprintf(mhz, sizeof mhz, "%.5f", static_cast<double>(*header.freq_hz) / 1e6); ch = mhz; }
                            }
                            const auto alias_it = alias.find(csm.s);
                            app.permit_preset = {csm.kind == Value::Kind::Str ? csm.s : "", uc.kind == Value::Kind::Int ? std::to_string(uc.i) : "", key, ch,
                                                 header.secret ? (*header.secret ? "ON" : "OFF") : "", alias_it == alias.end() ? "" : alias_it->second};
                            app.permit_preset_ready = !app.permit_preset[0].empty();
                        }
                        for (const char* field : {"freq", "csm", "user", "maker", "secret"}) {
                            const Value value = fields.field(row.path, field);
                            const bool none = value.kind == Value::Kind::None || (value.kind == Value::Kind::Str && value.s.empty());
                            if (none && std::string(field) != "secret") continue;
                            std::string text = fval_text(field, value, texts);
                            if (std::string(field) == "csm") { const auto it = alias.find(value.s); if (it != alias.end() && !it->second.empty()) text += " (" + it->second + ")"; }
                            if (std::string(field) == "freq" && value.kind == Value::Kind::Int && value.i) text += "  " + frequency_label(value.i, fields);
                            app.menu_items.push_back({field, field_label(field) + ": " + text, value});
                        }
                    }
                    for (const auto& item : app.menu_items) {   // each field of this recording: add it as included / excluded
                        if (ImGui::BeginMenu((item.label + "##f" + item.field).c_str())) {
                            if (ImGui::MenuItem("これだけ表示")) { show_only(app.query.filters, item.field, item.value); app.ask(); }
                            if (ImGui::MenuItem("含む に追加")) { add_value(app.query.filters, item.field, "inc", item.value); app.ask(); }
                            if (ImGui::MenuItem("含まない に追加")) { add_value(app.query.filters, item.field, "exc", item.value); app.ask(); }
                            ImGui::EndMenu();
                        }
                    }
                    {   // the alias of this recording's station / user code / maker: opens the editor with the key (and its alias) filled in
                        const struct { const char* field; AliasEditor::Kind kind; const char* label; } kinds[] = {{"csm", AliasEditor::Kind::Csm, "CSM別名を設定…"}, {"user", AliasEditor::Kind::User, "UC別名を設定…"}, {"maker", AliasEditor::Kind::Maker, "メーカ名を設定…"}};
                        bool first = true;
                        for (const auto& k : kinds) {
                            const auto item = std::find_if(app.menu_items.begin(), app.menu_items.end(), [&](const App::MenuItem& m) { return m.field == k.field; });
                            if (item == app.menu_items.end()) continue;
                            if (first) { ImGui::Separator(); first = false; }
                            if (ImGui::MenuItem(k.label)) {
                                app.aliases.kind = k.kind; app.aliases.open = true; app.aliases.load(app.browser.data_dir()); app.aliases.status.clear();
                                const std::string key = item->value.kind == Value::Kind::Int ? std::to_string(item->value.i) : item->value.s;
                                std::snprintf(app.aliases.key, sizeof app.aliases.key, "%s", key.c_str());
                                app.aliases.alias[0] = 0;
                                for (const auto& row_alias : app.aliases.rows) if (row_alias.first == key) std::snprintf(app.aliases.alias, sizeof app.aliases.alias, "%s", row_alias.second.c_str());
                                ImGui::SetWindowFocus(app.aliases.title());
                            }
                        }
                    }
                    if (app.permit_preset_ready) {
                        ImGui::Separator();
                    if (ImGui::MenuItem("この局を利用許可リストに登録…")) { const auto preset = app.permit_preset; open_permit_editor(app, &preset); }
                    if (ImGui::MenuItem("フレーム解剖・パケット解析…")) app.anatomy.open(app.data_dir, row.path);
                    }
                    ImGui::Separator();
                    if (ImGui::MenuItem("詳細フィルタ…")) app.filter_open = true;
                    if (ImGui::MenuItem("絞り込み解除 (全表示)")) { app.query.filters = Filters{}; app.query.hide_low = false; app.ask(); }
                    ImGui::Separator();
                    if (ImGui::MenuItem("削除（ごみ箱へ）")) app.confirm_delete = true;
                    if (ImGui::MenuItem("フォルダを開く")) ShellExecuteW(nullptr, L"open", wide(fs::path(P(row.path)).parent_path().u8string()).c_str(), nullptr, nullptr, SW_SHOWNORMAL);
                    ImGui::EndPopup();
                }
                const ImU32 color = hex_color(row.color, ImGui::GetColorU32(ImGuiCol_Text));
                for (int c = 0; c < 11; ++c) {
                    if (!ImGui::TableSetColumnIndex(c)) continue;
                    ImGui::PushStyleColor(ImGuiCol_Text, c == 0 || c == 7 ? color : ImGui::GetColorU32(ImGuiCol_Text));
                    ImGui::SameLine(0, 0);
                    ImGui::TextUnformatted(row.cells[static_cast<std::size_t>(c)].c_str());
                    ImGui::PopStyleColor();
                }
                ImGui::PopID();
            }
            if (clipper.ItemsHeight > 0) app.viewport_row_height = clipper.ItemsHeight;
        }
        app.viewport_scroll = ImGui::GetScrollY();
        ImGui::EndTable();
    }

    ImGui::Separator();
    draw_player(app, dpi);
    // the info panel of the selected recording
    ImGui::Separator();
    if (app.selected.size() == 1) {
        const std::string path = *app.selected.begin();
        if (app.info_for != path) { app.info_for = path; app.browser.request_info(path); }
        ImGui::TextUnformatted(file_name(path).c_str());
        const std::string text = app.browser.info(path);
        ImGui::TextUnformatted(text.empty() ? "…" : text.c_str());
    } else if (app.selected.size() > 1) {
        ImGui::Text("%zu 件を選択中", app.selected.size());
    } else {
        ImGui::TextDisabled("録音を選ぶと、ここに内容が出ます（Ctrl／Shift で複数選択）");
    }
    if (ImGui::IsWindowFocused(ImGuiFocusedFlags_RootAndChildWindows) && ImGui::IsKeyPressed(ImGuiKey_Delete) && !app.selected.empty() && !ImGui::IsAnyItemActive()) app.confirm_delete = true;

    if (ImGui::IsWindowFocused(ImGuiFocusedFlags_RootAndChildWindows) && !ImGui::GetIO().WantTextInput && app.selected.size() == 1) {
        if (ImGui::IsKeyPressed(ImGuiKey_Enter) || ImGui::IsKeyPressed(ImGuiKey_KeypadEnter)) { app.key_for_path.clear(); start_playback(app, *app.selected.begin(), true); }
    }
    if (ImGui::IsWindowFocused(ImGuiFocusedFlags_RootAndChildWindows) && !ImGui::GetIO().WantTextInput && ImGui::IsKeyPressed(ImGuiKey_Space) && !app.playing_path.empty()) { if (app.player.state().playing) app.player.pause(); else app.player.play(); }
    if (app.confirm_delete) { ImGui::OpenPopup("削除の確認"); app.confirm_delete = false; }
    if (ImGui::BeginPopupModal("削除の確認", nullptr, ImGuiWindowFlags_AlwaysAutoResize)) {
        ImGui::Text("%zu 件の録音と、付随する解析・WAVをごみ箱へ移します。", app.selected.size());
        if (ImGui::Button("削除する")) {
            app.browser.remove(std::vector<std::string>(app.selected.begin(), app.selected.end()));
            app.selected.clear(); app.anchor.clear(); app.info_for.clear();
            app.want_refresh = true;
            ImGui::CloseCurrentPopup();
        }
        ImGui::SameLine();
        if (ImGui::Button("やめる")) ImGui::CloseCurrentPopup();
        ImGui::EndPopup();
    }
    if (app.want_refresh) { app.want_refresh = false; app.ask(true); }
    ImGui::End();
    draw_filter_window(app, snap, dpi);
    draw_alias_editor(app, dpi);
    draw_tuning_window(app, dpi);
    draw_permit_editor(app, dpi);
    draw_binding_editor(app, dpi);
    if (const auto recording = app.anatomy.draw(dpi)) { app.selected = {*recording}; app.anchor = *recording; start_playback(app, *recording, true); }
}

}  // namespace

int WINAPI wWinMain(HINSTANCE, HINSTANCE, PWSTR, int) {
    int argc = 0;
    wchar_t** argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    std::string data_dir, app_root;
    fs::path capture;
    int frames = 0;
    float scale = 0;
    bool demo_filter = false, demo_alias = false, demo_play = false, demo_tuning = false, demo_permit = false, demo_chain = false, demo_enhance = false, demo_auto = false, demo_anatomy = false, demo_anatomy_fields = false, demo_anatomy_overview = false, demo_anatomy_gps = false;
    std::string play_file, open_target;
    bool background = false, resident = false;
    unsigned long parent_pid = 0;
    for (int i = 1; i < argc; ++i) {
        const std::wstring arg = argv[i];
        auto value = [&]() { return i + 1 < argc ? std::wstring(argv[++i]) : std::wstring(); };
        auto narrow = [](const std::wstring& w) { return fs::path(w).u8string(); };
        if (arg == L"--data-dir") data_dir = narrow(value());
        else if (arg == L"--app-root") app_root = narrow(value());
        else if (arg == L"--capture") capture = value();
        else if (arg == L"--frames") frames = _wtoi(value().c_str());
        else if (arg == L"--demo-filter") demo_filter = true;   // opens the filter window with a few conditions (for screenshots)
        else if (arg == L"--demo-alias") demo_alias = true;
        else if (arg == L"--demo-tuning") demo_tuning = true;
        else if (arg == L"--demo-permit") demo_permit = true;
        else if (arg == L"--demo-anatomy" || arg == L"--frame-anatomy") demo_anatomy = true;
        else if (arg == L"--demo-anatomy-fields") { demo_anatomy = true; demo_anatomy_fields = true; }
        else if (arg == L"--demo-anatomy-overview") { demo_anatomy = true; demo_anatomy_overview = true; }
        else if (arg == L"--demo-anatomy-gps") { demo_anatomy = true; demo_anatomy_gps = true; }
        else if (arg == L"--demo-chain") demo_chain = true;
        else if (arg == L"--demo-enhance") demo_enhance = true;
        else if (arg == L"--demo-auto") demo_auto = true;
        else if (arg == L"--background") background = true;   // started with the receiver, hidden until asked
        else if (arg == L"--resident") resident = true;       // closing the window hides it
        else if (arg == L"--parent-pid") parent_pid = static_cast<unsigned long>(_wtol(value().c_str()));
        else if (arg == L"--open") open_target = narrow(value());
        else if (arg == L"--play-file") play_file = narrow(value());   // loads this recording (does not play), for screenshots
        else if (arg == L"--demo-play") demo_play = true;   // loads (does not play) a recording, for screenshots
        else if (arg == L"--scale") scale = static_cast<float>(_wtof(value().c_str()));
    }
    LocalFree(argv);
    try {
        if (app_root.empty()) {
            wchar_t module[MAX_PATH] = {0};
            GetModuleFileNameW(nullptr, module, MAX_PATH);
            app_root = (fs::path(module).parent_path().parent_path().parent_path() / "app").u8string();
        }
        if (data_dir.empty()) { char* env = nullptr; std::size_t size = 0; _dupenv_s(&env, &size, "STD_T98_DATA_DIR"); data_dir = resolve_data_dir(env ? env : "", app_root); std::free(env); }

        ImGui_ImplWin32_EnableDpiAwareness();
        const float dpi = scale > 0 ? scale : ImGui_ImplWin32_GetDpiScaleForMonitor(MonitorFromPoint({0, 0}, MONITOR_DEFAULTTOPRIMARY));
        WNDCLASSEXW wc{sizeof(wc), CS_CLASSDC, window_proc, 0, 0, GetModuleHandleW(nullptr), nullptr, LoadCursor(nullptr, IDC_ARROW), nullptr, nullptr, L"T98RecordingTool", nullptr};
        if (!RegisterClassExW(&wc)) throw std::runtime_error("Cannot register the window class");
        RECT rect{0, 0, static_cast<LONG>(1180 * dpi), static_cast<LONG>(720 * dpi)};
        AdjustWindowRectEx(&rect, WS_OVERLAPPEDWINDOW, FALSE, 0);
        HWND hwnd = CreateWindowExW(0, wc.lpszClassName, L"記録確認ツール", WS_OVERLAPPEDWINDOW, CW_USEDEFAULT, CW_USEDEFAULT, rect.right - rect.left, rect.bottom - rect.top, nullptr, nullptr, wc.hInstance, nullptr);
        if (!hwnd) throw std::runtime_error("Cannot create the window");
        Graphics graphics(hwnd);
        g_width = g_height = 0;
        IMGUI_CHECKVERSION();
        ImGui::CreateContext();
        ImGuiIO& io = ImGui::GetIO();
        io.IniFilename = nullptr; io.LogFilename = nullptr; io.ConfigFlags |= ImGuiConfigFlags_NavEnableKeyboard;
        ImGui::StyleColorsDark();
        ImGuiStyle& style = ImGui::GetStyle();
        style.FontSizeBase = 15; style.FontScaleDpi = dpi; style.ScaleAllSizes(dpi); style.WindowBorderSize = 0;
        style.Colors[ImGuiCol_WindowBg] = {11 / 255.f, 10 / 255.f, 13 / 255.f, 1};
        style.Colors[ImGuiCol_ChildBg] = {7 / 255.f, 6 / 255.f, 10 / 255.f, 1};
        style.Colors[ImGuiCol_Text] = {.92f, .85f, .75f, 1};
        style.Colors[ImGuiCol_Header] = {.29f, .20f, .11f, 1};
        style.Colors[ImGuiCol_HeaderHovered] = {.22f, .16f, .10f, 1};
        style.Colors[ImGuiCol_HeaderActive] = {.36f, .25f, .13f, 1};
        style.Colors[ImGuiCol_CheckMark] = {1, .60f, .12f, 1};
        style.Colors[ImGuiCol_FrameBg] = {.16f, .13f, .10f, 1};
        style.Colors[ImGuiCol_FrameBgHovered] = {.24f, .18f, .11f, 1};
        style.Colors[ImGuiCol_FrameBgActive] = {.30f, .22f, .12f, 1};
        style.Colors[ImGuiCol_Button] = {.22f, .16f, .09f, 1};
        if (!io.Fonts->AddFontFromFileTTF("C:\\Windows\\Fonts\\meiryo.ttc", 15) && !io.Fonts->AddFontFromFileTTF("C:\\Windows\\Fonts\\msgothic.ttc", 15)) throw std::runtime_error("No Japanese font was found");
        ImFont* anatomy_font = io.Fonts->AddFontFromFileTTF("C:\\Windows\\Fonts\\consola.ttf", 14);
        if (!ImGui_ImplWin32_Init(hwnd) || !ImGui_ImplDX11_Init(graphics.device.Get(), graphics.context.Get())) throw std::runtime_error("Cannot initialize the UI backend");
        g_resident = resident || background;
        if (background) g_hidden = true;
        else { ShowWindow(hwnd, SW_SHOWDEFAULT); UpdateWindow(hwnd); }

        bool app_refresh_needed = false;
        App app(data_dir, app_root);
        app.anatomy.set_font(anatomy_font);
        if (demo_anatomy) app.anatomy.open(data_dir, play_file);
        if (demo_anatomy_fields) app.anatomy.show_fields();
        if (demo_anatomy_overview) app.anatomy.show_overview();
        if (demo_anatomy_gps) { app.anatomy.show_gps(); app.anatomy.show_gps_search(); }
        restore_settings(app);
        app.device = graphics.device.Get();
        app.context = graphics.context.Get();
        app.query.date = today();
        if (demo_chain) app.chain = true;
        if (demo_auto) { load_speakers(app); app.ai_auto = true; }
        if (demo_permit) { const std::array<std::string, 6> preset = {"200100003", "12", "", "3R25", "OFF", ""}; open_permit_editor(app, &preset); }
        if (demo_tuning) { load_speakers(app); app.tuning_open = true; }
        if (demo_alias) { app.aliases.kind = AliasEditor::Kind::Csm; app.aliases.open = true; app.aliases.load(data_dir); }
        if (demo_filter) { app.filter_open = true; app.query.hide_low = true; app.query.crc_min = 90; app.query.filters.duration = std::make_pair(std::string(">="), 2.0); show_only(app.query.filters, "secret", Value::boolean(false)); }
        app.ask();
        std::unique_ptr<InstanceServer> instance;
        try { if (capture.empty()) instance = std::make_unique<InstanceServer>(data_dir); } catch (const std::exception&) {}   // another tool of this data folder keeps the request port busy: run without it
        auto bring_to_front = [&] {
            if (g_hidden) { ShowWindow(hwnd, SW_SHOW); g_hidden = false; app_refresh_needed = true; }
            if (IsIconic(hwnd)) ShowWindow(hwnd, SW_RESTORE);
            SetForegroundWindow(hwnd);
        };
        if (!open_target.empty()) { open_recording(app, open_target); bring_to_front(); }
        auto parent_alive = [&] {
            if (!parent_pid) return true;
            HANDLE h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, parent_pid);
            if (!h) return false;
            DWORD code = 0;
            const bool alive = GetExitCodeProcess(h, &code) && code == STILL_ACTIVE;
            CloseHandle(h);
            return alive;
        };
        auto last_parent_check = std::chrono::steady_clock::now();
        bool done = false;
        int drawn = 0;
        auto last_settings_save = std::chrono::steady_clock::now();
        auto last_live = std::chrono::steady_clock::now();
        while (!done) {
            MSG message;
            bool input = false;
            while (PeekMessageW(&message, nullptr, 0, 0, PM_REMOVE)) { TranslateMessage(&message); DispatchMessageW(&message); input = true; if (message.message == WM_QUIT) done = true; }
            if (done) break;
            if (instance) for (const auto& request : instance->take()) {
                if (request->target) { bring_to_front(); open_recording(app, *request->target); }
                else bring_to_front();
                request->done();
            }
            if (app.settings_dirty && std::chrono::steady_clock::now() - last_settings_save > std::chrono::seconds(1)) { last_settings_save = std::chrono::steady_clock::now(); save_settings(app); }   // the conditions survive a restart (and a kill of this resident tool)
            if (!g_hidden && std::chrono::steady_clock::now() - last_live > std::chrono::milliseconds(1500)) { last_live = std::chrono::steady_clock::now(); app.browser.request_live(); }   // new recordings of the shown day appear without a full listing
            if (app_refresh_needed) { app_refresh_needed = false; app.ask(true); }   // recordings made while it was hidden
            if (g_hide_requested) { g_hide_requested = false; app.player.stop(); }
            if (std::chrono::steady_clock::now() - last_parent_check > std::chrono::seconds(2)) { last_parent_check = std::chrono::steady_clock::now(); if (!parent_alive()) break; }   // the receiver is gone: so is this resident tool
            if (g_hidden) { MsgWaitForMultipleObjectsEx(0, nullptr, 100, QS_ALLINPUT, MWMO_INPUTAVAILABLE); continue; }
            if (IsIconic(hwnd)) { MsgWaitForMultipleObjectsEx(0, nullptr, 100, QS_ALLINPUT, MWMO_INPUTAVAILABLE); continue; }
            if (g_width && g_height) { graphics.resize(g_width, g_height); g_width = g_height = 0; }
            ImGui_ImplDX11_NewFrame();
            ImGui_ImplWin32_NewFrame();
            ImGui::NewFrame();
            if (!play_file.empty() && app.playing_path.empty()) { app.selected = {play_file}; start_playback(app, play_file, demo_chain || demo_auto); }
            if (demo_enhance && !app.playing_path.empty() && !app.enhance_running.load() && !app.enhance_started_demo && !app.player.state().decoding) { app.enhance_started_demo = true; start_enhance(app); }
            if (demo_play && app.playing_path.empty()) {
                const Snapshot s = app.browser.snapshot();
                if (s.rows && s.rows->size() > 8 && !s.busy) { app.selected = {(*s.rows)[6].path}; start_playback(app, (*s.rows)[6].path, false); }
            }
            draw(app, dpi);
            ImGui::Render();
            ID3D11RenderTargetView* targets[] = {graphics.target.Get()};
            graphics.context->OMSetRenderTargets(1, targets, nullptr);
            const float clear[] = {.043f, .039f, .051f, 1};
            graphics.context->ClearRenderTargetView(graphics.target.Get(), clear);
            ImGui_ImplDX11_RenderDrawData(ImGui::GetDrawData());
            const HRESULT hr = graphics.swap->Present(1, 0);
            if (hr == DXGI_STATUS_OCCLUDED) MsgWaitForMultipleObjectsEx(0, nullptr, 100, QS_ALLINPUT, MWMO_INPUTAVAILABLE);
            ++drawn;
            if (!capture.empty() && drawn >= frames) { Sleep(50); graphics.capture(capture); done = true; }
            if (!input && !app.browser.snapshot().busy) MsgWaitForMultipleObjectsEx(0, nullptr, 40, QS_ALLINPUT, MWMO_INPUTAVAILABLE);
        }
        ImGui_ImplDX11_Shutdown();
        ImGui_ImplWin32_Shutdown();
        ImGui::DestroyContext();
        DestroyWindow(hwnd);
        UnregisterClassW(wc.lpszClassName, wc.hInstance);
    } catch (const std::exception& e) {
        MessageBoxW(nullptr, wide(e.what()).c_str(), L"記録確認ツール", MB_ICONERROR);
        return 1;
    }
    return 0;
}
