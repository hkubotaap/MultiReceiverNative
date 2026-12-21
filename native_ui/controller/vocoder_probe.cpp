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
#include "vocoder_probe.hpp"
#include <windows.h>
#include <bcrypt.h>
#include <filesystem>
#include <fstream>
#include <map>
#include <memory>
#include <stdexcept>
#include "u8fs.hpp"
#pragma comment(lib, "bcrypt.lib")

namespace t98 {
namespace {
using Json = nlohmann::ordered_json;
namespace fs = std::filesystem;
const unsigned char data[] = {
#include "vocoder_data.inc"
};
std::string env(const char* name, const std::string& fallback = "") {
    const auto key = P(name).wstring();
    const auto size = GetEnvironmentVariableW(key.c_str(), nullptr, 0);
    if (!size) return fallback;
    std::wstring value(size, 0); const auto n = GetEnvironmentVariableW(key.c_str(), value.data(), size);
    if (!n || n >= size) return fallback; value.resize(n); return U(fs::path(value));
}
Json read(const fs::path& path) {
    std::error_code ec;
    if (fs::file_size(path, ec) > 2 * 1024 * 1024 || ec) throw std::runtime_error("設定ファイルを読めません: " + U(path));
    std::ifstream in(path, std::ios::binary); Json result; in >> result;
    if (!result.is_object()) throw std::runtime_error("設定はJSONオブジェクトで指定してください: " + U(path));
    return result;
}
void require(const fs::path& path) {
    std::error_code ec; if (!fs::is_regular_file(path, ec)) throw std::runtime_error("ファイルがありません: " + U(path));
}
struct Hashes {
    std::map<fs::path, std::string> cache;
    std::string get(const fs::path& path) {
        const auto found = cache.find(path); if (found != cache.end()) return found->second;
        require(path); std::ifstream in(path, std::ios::binary);
        BCRYPT_ALG_HANDLE alg = nullptr; BCRYPT_HASH_HANDLE hash = nullptr;
        if (BCryptOpenAlgorithmProvider(&alg, BCRYPT_SHA256_ALGORITHM, nullptr, 0) < 0) throw std::runtime_error("SHA256を初期化できません。");
        struct Cleanup { BCRYPT_ALG_HANDLE& alg; BCRYPT_HASH_HANDLE& hash; ~Cleanup() { if (hash) BCryptDestroyHash(hash); BCryptCloseAlgorithmProvider(alg, 0); } } cleanup{alg, hash};
        if (BCryptCreateHash(alg, &hash, nullptr, 0, nullptr, 0, 0) < 0) throw std::runtime_error("SHA256を作成できません。");
        unsigned char buffer[65536], digest[32];
        while (in.read(reinterpret_cast<char*>(buffer), sizeof buffer) || in.gcount())
            if (BCryptHashData(hash, buffer, static_cast<ULONG>(in.gcount()), 0) < 0) throw std::runtime_error("SHA256の更新に失敗しました。");
        if (!in.eof() || BCryptFinishHash(hash, digest, sizeof digest, 0) < 0) throw std::runtime_error("ハッシュを読めません: " + U(path));
        std::string out; for (const auto b : digest) { out += "0123456789abcdef"[b >> 4]; out += "0123456789abcdef"[b & 15]; }
        cache[path] = out; return out;
    }
    void check(const fs::path& path, const Json& expected) {
        const auto actual = get(path);
        if (!expected.is_null() && expected != "" && actual != expected.get<std::string>()) throw std::runtime_error("ハッシュが検証済み構成と一致しません: " + U(path));
    }
};
fs::path root_for(const fs::path& distribution, const char* name, const char* variable, const char* legacy) {
    const auto chosen = env(variable);
    if (!chosen.empty()) return fs::absolute(P(chosen)).lexically_normal();
    const auto bundled = distribution / "vocoders" / name;
    return fs::absolute(fs::is_directory(bundled) ? bundled : distribution.parent_path() / legacy).lexically_normal();
}
struct Library {
    HMODULE handle;
    explicit Library(const fs::path& path) : handle(LoadLibraryExW(path.c_str(), nullptr, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS)) {
        if (!handle) throw std::runtime_error("DLLを読み込めません（依存DLLも確認してください）: " + U(path));
    }
    ~Library() { FreeLibrary(handle); }
    FARPROC symbol(const char* name) const { auto p = GetProcAddress(handle, name); if (!p) throw std::runtime_error(std::string("DLLの公開関数がありません: ") + name); return p; }
};
void probe_independent(const fs::path& app, const std::string& id, const Json& config) {
    if (id == "independent-python") return;
    const bool baseline = id == "independent-baseline", phase = id.find("independent-phase") == 0;
    Library dll(app / "vendor" / (baseline ? "ambe2_baseline" : "ambe2") / (baseline ? "_ambe2c.dll" : phase ? "_ambe2phaseshelf.dll" : "_ambe2cshelf.dll"));
    for (const char* name : {"ambe2_create", "ambe2_destroy", "ambe2_reset", "ambe2_decode", "ambe2_decode_missing", "ambe2_decode_soft", "ambe2_spec_sha256", "ambe2_get_state", "ambe2_set_state"}) dll.symbol(name);
    const auto size = reinterpret_cast<int(*)()>(dll.symbol("ambe2_state_size"))();
    if (size != config[baseline ? "baseline_state_size" : "state_size"].get<int>()) throw std::runtime_error("ambe2_state layout mismatch between c/ambe2.h and fast.py");
    if (!baseline) {
        dll.symbol("ambe2_create_shelf");
        if (reinterpret_cast<double(*)()>(dll.symbol("ambe2_high_band_gain"))() != config["shelf_gain"].get<double>()) throw std::runtime_error("high-band shelf gain differs between DLL and decoder.py");
        if (phase) {
            const auto profile = reinterpret_cast<const char*(*)()>(dll.symbol("ambe2_synthesis_profile"))();
            if (!profile || profile != config["phase_profile"].get<std::string>()) throw std::runtime_error("regenerated-phase synthesis profile mismatch");
        }
    }
}
void sources(const fs::path& root, const Json& files) { for (const auto& file : files) require(root / P(file.get<std::string>())); }
void neural_runtime(const fs::path& distribution) {
    if (!env("DCR_NEURAL_PYTHON").empty() || fs::is_regular_file(distribution / "python/python.exe")) return;
    wchar_t path[32768]; if (SearchPathW(nullptr, L"py.exe", nullptr, 32768, path, nullptr)) return;
    throw std::runtime_error("CUDA版PyTorchのPythonが見つかりません（DCR_NEURAL_PYTHONで指定できます）。");
}
void probe_ambe(const fs::path& app, const fs::path& distribution, const std::string& id, const Json& config, Hashes& hashes) {
    if (id.find("independent-") == 0) { probe_independent(app, id, config); return; }
    if (id == "mbelib" || id == "mbelib-neo" || id == "opendmr" || id == "ambe2-c") {
        Library dll(app / "vendor/codec_compare" / (id + ".dll"));
        for (const char* name : {"cc_create", "cc_free", "cc_info"}) dll.symbol(name); return;
    }
    const auto root = root_for(distribution, "ambe_ai", "AMBE_AI_ROOT", "ambe_ai");
    if (id == "neural-gpu-v2") {
        const auto selection=read(root/P(env("AMBE_AI_V2_SELECTION",config["neural_v2_selection"])));
        if(selection.value("architecture","")!="neural-vocoder-v2")throw std::runtime_error("ニューラルボコーダv2の構成ではありません。");
        for(const std::string name:{"base","envelope","voice","vocoder"})hashes.check(root/P(selection.at(name).get<std::string>()),selection.value(name+"_sha256",Json()));
        sources(root,config["neural_v2_sources"]);neural_runtime(distribution);return;
    }
    if (id == "ambe2-neurodec") {
        const auto folder=app/"vendor/codec_compare/sources/ambe2-neurodec";
        hashes.get(folder/P(config["neurodec_model"].get<std::string>()));
        const auto settings=read(folder/P(config["neurodec_config"].get<std::string>()));
        (void)settings.at("model").at("frontend").at("lookahead");
        require(folder/"ambe2_neurodec/_lib/blip25.dll");sources(folder/"ambe2_neurodec",config["neurodec_sources"]);
        neural_runtime(distribution);return;
    }
    if (id == "neural-gpu") {
        const auto selection = read(root / P(env("AMBE_AI_SELECTION", config["neural_selection"])));
        if (selection.value("architecture", "") != "tuned") throw std::runtime_error("選択済みモデルがCUDA Graph版（tuned）の構成ではありません。");
        for (const std::string name : {"base", "envelope", "voice"}) hashes.check(root / P(selection.at(name).get<std::string>()), selection.value(name + "_sha256", Json()));
        neural_runtime(distribution); return;
    }
    if (id == "koeori-c") {
        for (const auto& item : config["koeori_hashes"].items()) hashes.check(root / P(config["koeori_folder"].get<std::string>()) / P(item.key()), item.value());
        return;
    }
    if (id == "ncd-stream") {
        const auto path = root / P(env("AMBE_AI_NCD_SELECTION", config["stream_selection"]));
        const auto selection = read(path); const auto& candidate = selection.at("selected");
        if (candidate.at("kind") != "info49_receiver_codebooks_v1") throw std::runtime_error("NCD-Streamには学習済みコードブックの選択済み構成が必要です。");
        const auto baseline = read(path.parent_path() / "protocol.json").at("baseline");
        for (const std::string name : {"base", "voice"}) hashes.check(root / P(baseline.at(name).get<std::string>()), baseline.value(name + "_sha256", Json()));
        hashes.check(root / P(candidate.at("checkpoint").get<std::string>()), candidate.at("checkpoint_sha256"));
        sources(root / "research/table_free_decoder", config["stream_sources"]);
        (void)candidate.at("label"); (void)candidate.at("voicing_scale");
        const auto policy = env("DCR_NCD_DEVICE", "auto");
        if (policy != "auto" && policy != "cpu" && policy != "cuda") throw std::runtime_error("DCR_NCD_DEVICEはauto・cpu・cudaのいずれかで指定してください。");
        // Availability does not run Torch/CUDA: the selected worker checks those at startup.
        return;
    }
    if (id == "ncd-lut" || id == "ncd-lut-v3") {
        const bool v3 = id == "ncd-lut-v3";
        const auto path = root / P(env("AMBE_AI_NCD_LUT_SELECTION", config["lut_selection"]));
        const auto frozen = read(path);
        auto constraints = frozen;
        if (!frozen.contains("receiver_neural_inference")) {
            constraints = read(path.parent_path() / "protocol.json");
            if (constraints.value("receiver_gpu", Json()) != false || constraints.value("future_frames", Json()) != 0) throw std::runtime_error("NCD-LUTにはCPU・未来フレーム不使用の固定済み構成が必要です。");
        }
        if (constraints.value("receiver_neural_inference", Json()) != false) throw std::runtime_error("NCD-LUTには受信時ニューラル推論なしの固定済み構成が必要です。");
        const auto& selected = frozen.at("selected");
        hashes.check(root / P(selected.at("checkpoint").get<std::string>()), selected.at("checkpoint_sha256"));
        sources(root / P(config["lut_research"].get<std::string>()), config["lut_sources"]);
        const auto original = root / P(config[v3 ? "lut_v3_library" : "lut_library"].get<std::string>());
        const auto library = root / P(env(v3 ? "NCD_LUT_V3_NATIVE_LIBRARY" : "NCD_LUT_NATIVE_LIBRARY", U(original)));
        require(library);
        if (fs::weakly_canonical(library) == fs::weakly_canonical(original)) hashes.check(library, config[v3 ? "lut_v3_hash" : "lut_hash"]);
        sources(root / P(config[v3 ? "lut_research" : "lut_runtime"].get<std::string>()), config["lut_runtime_sources"]);
        return;
    }
    throw std::runtime_error("利用可否の確認に未対応の音声エンジンです: " + id);
}
void probe_ralcwi(const fs::path& distribution, const std::string& id, const Json& config, Hashes& hashes) {
    if (id == "codebook_slots" || id == "codebook_radio") return;
    if (env("DCR_RALCWI_AI", "1") == "0") throw std::runtime_error(id == "neural_v6" ? "DCR_RALCWI_AI=0 で無効" : "DCR_RALCWI_AI=0");
    const auto root = root_for(distribution, "ralcwi_ai", "RALCWI_AI_ROOT", "RALCWI_AI");
    const auto relative = id == "neural_v6" ? env("RALCWI_AI_CHECKPOINT", config["ralcwi_checkpoint"]) : config["ralcwi_variants"].at(id.substr(7)).get<std::string>();
    auto checkpoint = root / P(relative);
    if (id != "neural_v6" && !fs::is_regular_file(checkpoint)) checkpoint = distribution / "vocoders/ralcwi_ai" / P(relative);
    require(root / "ralcwi_ai/stdio.py");
    hashes.get(checkpoint);  // Same readability/hash probe as the reference status; not a pinned hash.
    if (!env("DCR_NEURAL_PYTHON").empty() || fs::is_regular_file(distribution / "python/python.exe")) return;
    try { const auto runtime = read(root / "runtime.json").value("python_executable", ""); if (!runtime.empty() && fs::is_regular_file(P(runtime))) return; } catch (...) {}
    neural_runtime(distribution);
}
}

nlohmann::ordered_json native_vocoder_catalog(const std::string& app_root, bool recording) {
    const auto config = Json::parse(data, data + sizeof data);
    const auto app = fs::absolute(P(app_root)).lexically_normal(), distribution = app.parent_path();
    const auto cookie = AddDllDirectory((distribution / "python/Library/bin").c_str());
    struct Directories { DLL_DIRECTORY_COOKIE cookie; ~Directories() { if (cookie) RemoveDllDirectory(cookie); } } directories{cookie};
    const Json automatic = {{"id", "auto"}, {"label", "既定（従来の再生エンジン）"}, {"note", ""}, {"available", true}, {"error", nullptr}};
    const auto feature_file=app/"runtime_features.json";
    if(fs::is_regular_file(feature_file)&&read(feature_file).value("default_ambe_only",false)){
        Json absent=automatic;absent["label"]="同梱なし（RALCWI）";absent["available"]=false;absent["error"]="この配布版にはRALCWIボコーダーを同梱していません。";
        return {{"ambe",Json::array({automatic})},{"ralcwi",Json::array({absent})}};
    }
    Json out = {{"ambe", Json::array({automatic})}, {"ralcwi", Json::array({automatic})}}; Hashes hashes;
    for (const std::string kind : {"ambe", "ralcwi"}) for (const auto& entry : config["entries"][kind]) {
        Json row = {{"id", entry["id"]}, {"label", entry["label"]}, {"note", entry["note"]}, {"available", true}, {"error", nullptr}};
        try {
            if (kind == "ambe") {
                const std::string id=entry["id"];
                const bool batch=recording&&(id=="neural-gpu-v2"||id=="ambe2-neurodec");
                if (!entry.value("live_supported", true) && !batch) throw std::runtime_error(entry["live_reason"].get<std::string>());
                probe_ambe(app, distribution, entry["id"], config, hashes);
                if(batch)row["note"]=entry["note"].get<std::string>()+" 録音をまとめて復号してから再生します。";
            } else probe_ralcwi(distribution, entry["id"], config, hashes);
        } catch (const std::exception& e) { row["available"] = false; row["error"] = e.what(); }
        out[kind].push_back(std::move(row));
    }
    return out;
}
}
