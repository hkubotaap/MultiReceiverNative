/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "remote_session.hpp"
#include "rf_plan.hpp"

#include <windows.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <map>
#include <set>
#include <sstream>
#include <stdexcept>

#include "bands.hpp"
#include "config_preview.hpp"
#include "device_calibration.hpp"
#include "rf_firdes.hpp"
#include "remote_iq_client.h"
#include "start_args.hpp"
#include "toml.hpp"
#include "u8fs.hpp"

namespace t98 {
namespace rfplan {

using nlohmann::json;
using nlohmann::ordered_json;

namespace {

struct Fail : std::runtime_error { using std::runtime_error::runtime_error; };

constexpr double kPi = 3.14159265358979323846;
constexpr double kStandardPreCutoffHz = 2200.0, kPreTransitionHz = 600.0, kStandardSyncRatio = 0.13, kPostFiltGain = 0.23, kPostSyncGain = 5.0;
constexpr double kLookbackSeconds = 2.5, kRtlSpurStepHz = 56250.0;
constexpr int kMaxBandChannels = 126;

// an environment variable: `present` tells whether it is set at all (it may be set and empty)
std::string env(const char* name, const char* fallback = nullptr, bool* present = nullptr) {
    char buffer[4096];
    SetLastError(0);
    const DWORD n = GetEnvironmentVariableA(name, buffer, sizeof buffer);
    const bool set = n > 0 || GetLastError() != ERROR_ENVVAR_NOT_FOUND;
    if (present) *present = set;
    if (set && n < sizeof buffer) return std::string(buffer, n);
    return fallback ? fallback : "";
}

bool env_flag(const char* name, bool fallback_on) {
    bool present = false;
    const std::string value = env(name, nullptr, &present);
    return present ? value != "0" : fallback_on;
}

double number(const json& v) { return v.is_boolean() ? (v.get<bool>() ? 1.0 : 0.0) : v.get<double>(); }
double round_half_even(double x) { return std::nearbyint(x); }

std::string strip(const std::string& s) {
    const auto a = s.find_first_not_of(" \t\r\n"), b = s.find_last_not_of(" \t\r\n");
    return a == std::string::npos ? std::string() : s.substr(a, b - a + 1);
}

bool all_digits(const std::string& s) { return !s.empty() && std::all_of(s.begin(), s.end(), [](unsigned char c) { return std::isdigit(c) != 0; }); }

// ---- the command line (the argparse of the backend: the options the plan depends on; the others are accepted)
struct Args {
    std::string config;                          // --config / STD_T98_BACKEND_CONFIG
    std::map<std::string, std::string> values;   // --name value
    std::set<std::string> flags;                 // --name
    std::map<std::string, bool> toggles;         // --agc / --no-agc: the last one wins
    bool has(const std::string& name) const { return values.count(name) != 0; }
    const std::string& get(const std::string& name) const { return values.at(name); }
};

double parse_double(const std::string& name, const std::string& text) {
    char* end = nullptr;
    const double value = std::strtod(text.c_str(), &end);
    if (text.empty() || end != text.c_str() + text.size()) throw Fail("argument " + name + ": invalid float value: '" + text + "'");
    return value;
}

long long parse_int(const std::string& name, const std::string& text) {
    char* end = nullptr;
    const long long value = std::strtoll(text.c_str(), &end, 10);
    if (text.empty() || end != text.c_str() + text.size()) throw Fail("argument " + name + ": invalid int value: '" + text + "'");
    return value;
}

Args parse_args(const std::vector<std::string>& argv) {
    static const std::set<std::string> with_value = {
        "--config", "--driver", "--device-args", "--stream-args", "--sample-rate", "--freq", "--gain", "--gain-element", "--lna-gain", "--vga-gain", "--auto-gain-max",
        "--auto-gain-call-ignore", "--auto-gain-call-only", "--bandwidth", "--antenna", "--freq-err-offset", "--freq-correction", "--lo-offset", "--pfb-channels", "--band",
        "--squelch", "--dqpsk-frequencies", "--dqpsk-scan-branches", "--dqpsk-dir", "--rf-stop-file", "--write-plan", "--replay", "--ralcwi-frequencies", "--control-socket",
        "--diversity-config", "--rf-remote", "--rf-port", "--status-socket", "--rf-listen", "--rf-max-clients", "--rf-iq-format"};
    static const std::set<std::string> plain_flags = {"--dqpsk-rtcm", "--dqpsk-scan", "--dqpsk-no-iq", "--dqpsk-no-save", "--weak-demod", "--dual-demod", "--c-chanbank",
                                                      "--c-frontend", "--no-fsk", "--dry-run", "--no-correct-iq", "--as-rf-server"};   // --as-rf-server: the supervisor says these are std_t98_rf_server.py's arguments
    static const std::map<std::string, std::pair<std::string, bool>> toggles = {
        {"--agc", {"agc", true}}, {"--no-agc", {"agc", false}}, {"--auto-gain", {"auto_gain", true}}, {"--manual-gain", {"auto_gain", false}},
        {"--auto-gain-call-hold", {"auto_gain_call_hold", true}}, {"--no-auto-gain-call-hold", {"auto_gain_call_hold", false}},
        {"--amp", {"amp", true}}, {"--no-amp", {"amp", false}}, {"--bias-tee", {"bias_tee", true}}, {"--no-bias-tee", {"bias_tee", false}},
        {"--freq-auto", {"freq_auto", true}}, {"--no-freq-auto", {"freq_auto", false}}};
    Args out;
    out.config = env("STD_T98_BACKEND_CONFIG");
    for (std::size_t i = 0; i < argv.size(); ++i) {
        std::string arg = argv[i], value;
        bool inline_value = false;
        if (arg.compare(0, 2, "--") == 0) {
            const auto eq = arg.find('=');
            if (eq != std::string::npos) { value = arg.substr(eq + 1); arg = arg.substr(0, eq); inline_value = true; }
        }
        if (with_value.count(arg)) {
            if (!inline_value) {
                if (i + 1 >= argv.size()) throw Fail("argument " + arg + ": expected one argument");
                value = argv[++i];
            }
            if (arg == "--config") out.config = value;
            out.values[arg.substr(2)] = value;
        } else if (plain_flags.count(arg) && !inline_value) {
            out.flags.insert(arg.substr(2));
        } else if (const auto t = toggles.find(arg); t != toggles.end() && !inline_value) {
            out.toggles[t->second.first] = t->second.second;
        } else {
            throw Fail("unrecognized arguments: " + argv[i]);
        }
    }
    return out;
}

// parse_call_frequencies: the sorted raster frequencies (Hz) of a comma-separated list
json call_frequencies(const std::string& text) {
    std::set<long long> found;
    std::size_t start = 0;
    while (start <= text.size()) {
        auto end = text.find(',', start);
        if (end == std::string::npos) end = text.size();
        const std::string item = strip(text.substr(start, end - start));
        if (!item.empty()) {
            const long long frequency = static_cast<long long>(round_half_even(parse_double("--auto-gain-call", item)));
            if (frequency <= 0) throw Fail("Invalid channel frequency: '" + item + "'");
            found.insert(frequency);
        }
        start = end + 1;
    }
    return json(std::vector<long long>(found.begin(), found.end()));
}

// ---- the configuration: defaults, the profile, the command line, the band
json load_config(const Args& args, const std::vector<Band>& bands, const PlanEnvironment& environment) {
    json config = default_config();
    if (!args.config.empty()) {
        std::error_code ec;
        if (!std::filesystem::exists(P(args.config), ec)) throw Fail("Config file not found: " + args.config);
        std::ifstream in(P(args.config), std::ios::binary);
        const std::string text((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
        json document;
        std::string error;
        if (!parse_toml(text, document, &error)) throw Fail(error);
        config = config_from_toml(document);
        calibration::apply_saved_offset(config["sdr"], (std::filesystem::path(P(environment.distribution_root)) / "config" / "device_calibration.json").u8string());
    }
    json& sdr = config["sdr"];
    const auto set_text = [&](const char* option, const char* field) { if (args.has(option)) sdr[field] = args.get(option); };
    const auto set_number = [&](const char* option, const char* field) { if (args.has(option)) sdr[field] = parse_double(std::string("--") + option, args.get(option)); };
    set_text("driver", "driver"); set_text("device-args", "device_args"); set_text("stream-args", "stream_args");
    set_number("sample-rate", "sample_rate"); set_number("freq", "center_freq"); set_number("gain", "tuner_gain");
    set_text("gain-element", "gain_element"); set_text("antenna", "antenna"); set_number("bandwidth", "bandwidth");
    set_number("auto-gain-max", "auto_gain_max"); set_number("freq-err-offset", "freq_err_offset"); set_number("freq-correction", "freq_correction"); set_number("lo-offset", "lo_offset");
    if (args.has("lna-gain")) sdr["lna_gain"] = parse_int("--lna-gain", args.get("lna-gain"));
    if (args.has("vga-gain")) sdr["vga_gain"] = parse_int("--vga-gain", args.get("vga-gain"));
    for (const auto& [name, value] : args.toggles) sdr[name] = value;
    if (args.has("auto-gain-call-ignore")) { sdr["auto_gain_call_freqs"] = call_frequencies(args.get("auto-gain-call-ignore")); sdr["auto_gain_call_only"] = false; }
    if (args.has("auto-gain-call-only")) { sdr["auto_gain_call_freqs"] = call_frequencies(args.get("auto-gain-call-only")); sdr["auto_gain_call_only"] = true; }
    if (args.has("squelch")) config["demod"]["squelch_threshold"] = parse_double("--squelch", args.get("squelch"));
    if (args.has("pfb-channels")) config["channelizer"]["pfb_num_channels"] = parse_int("--pfb-channels", args.get("pfb-channels"));
    if (args.has("band")) {
        const Band* band = find_band(bands, args.get("band"));
        if (!band) throw Fail("argument --band: invalid choice: '" + args.get("band") + "'");
        config = apply_band(config, *band);
    }
    // the driver-aware defaults, when nobody chose a rate or a gain
    json& after = config["sdr"];
    if (number(after["sample_rate"]) == 1200000.0 && after["driver"] == "hackrf") after["sample_rate"] = 2000000.0;
    if (number(after["tuner_gain"]) == 30.0 && after["driver"] == "hackrf") after["tuner_gain"] = 80.0;
    return config;
}

std::vector<double> channel_frequency_offsets(const std::vector<Band>& bands, double center_hz, int spacing, int count) {
    std::vector<double> out;
    if (const Band* band = band_for_raster(bands, center_hz, spacing, count)) {
        for (const auto& channel : band->channels) out.push_back(static_cast<double>(channel.frequency_hz) - center_hz);
        return out;
    }
    for (int i = 0; i < count; ++i) out.push_back(static_cast<double>((i - count / 2) * spacing));
    return out;
}

// the chains the backend builds: every channel of the widest band the channelizer holds (a band switch gates the unused ones off)
int channel_chain_capacity(const json& config, const std::vector<Band>& bands) {
    const json& ch = config["channelizer"];
    const int spacing = ch["channel_spacing"].get<int>(), count = ch["num_channels"].get<int>(), pfb = static_cast<int>(number(ch["pfb_num_channels"]));
    const Band* band = band_for_raster(bands, number(config["sdr"]["center_freq"]), spacing, count);
    if (band && band->key == "t99") return band->count();
    if (spacing == kSpacingHz && pfb >= kFullChannelCount) return std::max(count, std::min(kMaxBandChannels, pfb));
    return count;
}

// build_channel_map: the PFB bin of each channel, then the unused bins
std::vector<int> build_channel_map(int pfb, int channels) {
    if (pfb < channels) throw Fail("pfb_num_channels (" + std::to_string(pfb) + ") must be >= num_channels (" + std::to_string(channels) + ")");
    const int negative = channels / 2, positive = channels - negative - 1;
    std::vector<int> map;
    for (int bin = pfb - negative; bin < pfb; ++bin) map.push_back(bin);
    map.push_back(0);
    for (int bin = 1; bin <= positive; ++bin) map.push_back(bin);
    const std::set<int> used(map.begin(), map.end());
    for (int bin = 0; bin < pfb; ++bin) if (!used.count(bin)) map.push_back(bin);
    return map;
}

std::string lower(std::string s) { std::transform(s.begin(), s.end(), s.begin(), [](unsigned char c) { return static_cast<char>(std::tolower(c)); }); return s; }

// "serial=..., index=N" (core.rf.sdr_source._device_selection)
std::pair<std::string, int> device_selection(const std::string& device_args) {
    std::string serial;
    int index = 0;
    std::size_t start = 0;
    while (start <= device_args.size()) {
        auto end = device_args.find(',', start);
        if (end == std::string::npos) end = device_args.size();
        const std::string part = strip(device_args.substr(start, end - start));
        const auto eq = part.find('=');
        const std::string key = lower(strip(part.substr(0, eq))), value = eq == std::string::npos ? "" : strip(part.substr(eq + 1));
        if (key == "serial") serial = value;
        else if ((key == "index" || key == "rtl" || key == "hackrf" || key == "device_id") && all_digits(value)) index = std::stoi(value);
        start = end + 1;
    }
    return {serial, index};
}

// "bufflen=..,asyncBuffs=.." (core.rf.sdr_source._buffer_arguments)
std::pair<long long, long long> buffer_arguments(const std::string& stream_args) {
    long long length = 0, count = 0;
    std::size_t start = 0;
    while (start <= stream_args.size()) {
        auto end = stream_args.find(',', start);
        if (end == std::string::npos) end = stream_args.size();
        const std::string part = stream_args.substr(start, end - start);
        const auto eq = part.find('=');
        const std::string key = lower(strip(part.substr(0, eq))), value = eq == std::string::npos ? "" : strip(part.substr(eq + 1));
        if (key == "bufflen" && all_digits(value)) length = std::stoll(value);
        else if ((key == "asyncbuffs" || key == "async_buffers") && all_digits(value)) count = std::stoll(value);
        start = end + 1;
    }
    return {length, count};
}

ordered_json floats(const std::vector<float>& values) {
    ordered_json out = ordered_json::array();
    for (const float v : values) out.push_back(static_cast<double>(v));
    return out;
}

// Fraction(x).limit_denominator(max_denominator) of a float: x is a binary fraction m / 2^s, and the continued fraction runs on integers
std::pair<long long, long long> fraction_limit(double x, long long max_denominator) {
    int exponent = 0;
    const double mantissa = std::frexp(x, &exponent);   // x = mantissa * 2^exponent, 0.5 <= mantissa < 1
    unsigned long long n = static_cast<unsigned long long>(std::ldexp(mantissa, 53)), d = 1;
    const int shift = 53 - exponent;                    // x = n / 2^shift
    if (shift < 0 || shift > 62) throw Fail("the ratio of the DQPSK resampler is out of range");
    d <<= shift;
    while (n % 2 == 0 && d > 1) { n /= 2; d /= 2; }
    if (d <= static_cast<unsigned long long>(max_denominator)) return {static_cast<long long>(n), static_cast<long long>(d)};
    long long p0 = 0, q0 = 1, p1 = 1, q1 = 0;
    unsigned long long a_n = n, a_d = d;
    while (true) {
        const unsigned long long a = a_n / a_d;
        const long long q2 = q0 + static_cast<long long>(a) * q1;
        if (q2 > max_denominator) break;
        const long long p2 = p0 + static_cast<long long>(a) * p1;
        p0 = p1; q0 = q1; p1 = p2; q1 = q2;
        const unsigned long long rest = a_n - a * a_d;
        a_n = a_d; a_d = rest;
    }
    const long long k = (max_denominator - q0) / q1;
    const long long bp = p0 + k * p1, bq = q0 + k * q1;                 // bound1
    const double error2 = std::fabs(static_cast<double>(p1) / static_cast<double>(q1) - x), error1 = std::fabs(static_cast<double>(bp) / static_cast<double>(bq) - x);
    return error2 <= error1 ? std::make_pair(p1, q1) : std::make_pair(bp, bq);
}

// core.rf.dqpsk_options.parse_frequencies: Hz from "351.200,351.3" (MHz), without repeats, 1 to 8 of them
std::vector<double> parse_dqpsk_frequencies(const std::string& text) {
    std::vector<double> values;
    std::size_t start = 0;
    while (start <= text.size()) {
        auto end = text.find(',', start);
        if (end == std::string::npos) end = text.size();
        const std::string item = strip(text.substr(start, end - start));
        if (!item.empty()) {
            const double hz = parse_double("--dqpsk-frequencies", item) * 1e6;
            if (std::find(values.begin(), values.end(), hz) == values.end()) values.push_back(hz);
        }
        start = end + 1;
    }
    if (values.empty() || values.size() > 8 || std::any_of(values.begin(), values.end(), [](double v) { return !std::isfinite(v) || v <= 0; }))
        throw Fail("対象周波数をMHzで1～8件指定してください（カンマ区切り）。");
    return values;
}

std::string megahertz(double hz) { char b[64]; std::snprintf(b, sizeof b, "%.6f", hz / 1e6); return b; }

void validate_dqpsk_bandwidth(const std::vector<double>& frequencies, double center, double rate) {
    for (const double frequency : frequencies)
        if (std::fabs(frequency - center) + 12000 >= rate / 2)
            throw Fail("対象 " + megahertz(frequency) + " MHz はIQ受信範囲外です（中心 " + megahertz(center) + " MHz、帯域幅 " + megahertz(rate) + " MHz）。SDRの中心周波数または対象周波数を変更してください。");
}

// core.audio.data_paths.resolve_data_dir: a distribution-relative or full path, as os.path.abspath writes it
std::string resolve_data_dir(const std::string& value, const std::string& distribution_root) {
    std::filesystem::path directory = P(value.empty() ? "data" : value);
    if (directory.has_root_name() && !directory.has_root_directory()) throw Fail("Use a full drive path or a distribution-relative path");
    if (!directory.is_absolute()) directory = P(distribution_root) / directory;
    std::string text = U(directory.lexically_normal().make_preferred());
    while (text.size() > 3 && (text.back() == '\\' || text.back() == '/')) text.pop_back();
    return text;
}

// a number as Python's json.dumps writes it: an integer stays one, a float is its repr
std::string python_number(const json& v) {
    if (v.is_number_integer()) return std::to_string(v.get<long long>());
    return python_float_repr(v.get<double>());
}

// core.rf.remote_iq.client_config: the server's metadata checked as the receiver checks it; the error is what Python raises
void check_remote_metadata(const json& metadata, bool with_demod) {
    validate_remote_metadata(metadata, with_demod);
}

void check_remote_squelch(double threshold, double alpha) {
    if (!(std::isfinite(threshold) && -100 <= threshold && threshold <= 0 && std::isfinite(alpha) && 0 < alpha && alpha <= 1)) throw Fail("Invalid remote squelch configuration");
}

// the handshake with the server (remote_iq_client.c)
bool fetch_remote_metadata(const std::string& host, int port, std::string& metadata, std::string& error) {
    RiqClient client;
    char text[512] = "";
    const std::string token = env("STD_T98_RF_TOKEN", "");
    if (riq_connect(&client, host.c_str(), port, token.c_str(), 1, 5000, text, sizeof text)) { error = text; return false; }
    metadata = client.metadata;
    return true;
}

int default_threads() {
    bool present = false;
    const std::string value = env("STD_T98_CHANBANK_THREADS", nullptr, &present);
    if (present && !value.empty()) return std::max(1, std::atoi(value.c_str()));
    const int cpus = static_cast<int>(GetActiveProcessorCount(ALL_PROCESSOR_GROUPS));
    return std::max(1, std::min(4, (cpus ? cpus : 2) / 2));
}

}  // namespace

static PlanResult build_plan_impl(const std::vector<std::string>& argv, const PlanEnvironment& environment, const json* geometry = nullptr) {
    PlanResult result;
    try {
        const Args args = parse_args(argv);
        if (args.has("replay") && args.has("rf-remote")) throw Fail("--replay and --rf-remote are mutually exclusive");
        bool custom_present = false;
        std::string custom = env("STD_T98_CUSTOM_BANDS", nullptr, &custom_present);
        if (!custom_present) custom = environment.custom_bands;
        const std::vector<Band> bands = load_bands(custom);
        json config = load_config(args, bands, environment);
        if(geometry){
            config["channelizer"]=(*geometry)["channelizer"];
            config["sdr"]["center_freq"]=(*geometry)["sdr"]["center_freq"];
            config["sdr"]["freq_offset"]=(*geometry)["sdr"]["freq_offset"];
        }
        // --rf-remote: the stream's own configuration (the server's band and channelizer; our demodulation settings) replaces the local radio's
        const bool remote = args.has("rf-remote");
        json remote_block;
        if (remote) {
            const std::string host = args.get("rf-remote");
            int port = 9850;
            if (args.has("rf-port")) port = static_cast<int>(parse_int("--rf-port", args.get("rf-port")));
            const bool dqpsk_requested = args.flags.count("dqpsk-rtcm") != 0;
            if (dqpsk_requested && (!strip(args.has("dqpsk-frequencies") ? args.get("dqpsk-frequencies") : "351.200").empty() || args.flags.count("dqpsk-scan") == 0)) {
                const preview::Rates local = preview::derive_rates(config, bands);   // checked on our own configuration, before the stream's replaces it
                validate_dqpsk_bandwidth(parse_dqpsk_frequencies(args.has("dqpsk-frequencies") ? args.get("dqpsk-frequencies") : "351.200"),
                                         number(config["sdr"]["center_freq"]) + number(config["sdr"]["freq_offset"]), local.post_resamp1);
            }
            std::string text, why;
            const bool got = environment.remote_metadata ? environment.remote_metadata(host, port, text, why) : fetch_remote_metadata(host, port, text, why);
            if (!got) throw Fail(why);
            const json metadata = json::parse(text);
            check_remote_metadata(metadata, true);
            const std::string expected = env("STD_T98_RF_METADATA", "");
            if (!expected.empty() && json::parse(expected) != metadata)
                throw Fail("Remote RF configuration differs; reconnect to refresh server settings");
            if (metadata["format"] == "frames-v1") {   // the server demodulated: its frames go on to the protocol service
                if (dqpsk_requested) throw Fail("DQPSK decoding requires IQ; the remote server supplies demodulated FSK frames");
                result.kind = PlanResult::Kind::Plan;
                result.plan = ordered_json{{"version", 1}, {"relay", ordered_json{{"host", host}, {"port", port}}}};
                return result;
            }
            const preview::Rates local = preview::derive_rates(config, bands);
            if (local.post_resamp1 != metadata["sample_rate"].get<double>() ||
                number(config["sdr"]["center_freq"]) + number(config["sdr"]["freq_offset"]) != metadata["center_freq"].get<double>() ||
                config["channelizer"] != metadata["channelizer"])
                throw Fail("Remote RF configuration differs; reconnect to refresh server settings");
            check_remote_squelch(number(config["demod"]["squelch_threshold"]), number(config["demod"]["squelch_alpha"]));
            json fresh = default_config();
            json sdr_remote = fresh["sdr"];
            sdr_remote["driver"] = "remote";
            sdr_remote["sample_rate"] = metadata["sample_rate"].get<double>();
            sdr_remote["center_freq"] = metadata["center_freq"].get<double>();
            sdr_remote["freq_err_offset"] = 0;
            sdr_remote["agc"] = false;
            sdr_remote["auto_gain"] = false;
            config["sdr"] = sdr_remote;
            config["channelizer"] = metadata["channelizer"];
            remote_block = ordered_json{{"host", host}, {"port", port}, {"format", metadata["format"]}, {"sample_rate", metadata["sample_rate"].get<double>()}};
        }
        const json& sdr = config["sdr"];
        const json& channelizer = config["channelizer"];
        const std::string driver = sdr["driver"].get<std::string>();
        if (driver != "rtlsdr" && driver != "hackrf" && !remote) throw Fail("SDR driver '" + driver + "' is not supported: this receiver drives rtlsdr and hackrf only.");

        // the receivers rf_backend.exe covers: one local RTL-SDR, the C front end and channel bank, the standard demodulation
        std::vector<std::string> reasons;
        const bool c_bank = args.flags.count("c-chanbank") != 0, c_front = args.flags.count("c-frontend") != 0 && env_flag("STD_T98_C_FRONTEND", true);
        const bool dual = args.flags.count("dual-demod") != 0 && c_bank;
        const bool weak = args.flags.count("weak-demod") != 0 && !dual;
        if (!env_flag("STD_T98_RF_PROGRAM", true)) reasons.push_back("STD_T98_RF_PROGRAM=0");
        if (!environment.program_exists) reasons.push_back("rf_backend.exe is missing");
        const bool replay = args.has("replay");
        // an RF server: its IQ formats need only the front end (the clients demodulate); its frames format demodulates here like the receiver does
        const bool as_server = args.flags.count("as-rf-server") != 0;
        if (replay && (remote || as_server)) throw Fail("--replay cannot be combined with RF network input or server mode");
        if (replay && args.get("replay").empty()) throw Fail("--replay needs an IQ capture path");
        const std::string server_format = args.has("rf-iq-format") ? args.get("rf-iq-format") : "cs16";
        if (as_server) {
            if (server_format != "cs16" && server_format != "cs8" && server_format != "cf32" && server_format != "frames")
                throw Fail("argument --rf-iq-format: invalid choice: '" + server_format + "' (choose from 'cs16', 'cs8', 'cf32', 'frames')");
            const long long clients = args.has("rf-max-clients") ? parse_int("--rf-max-clients", args.get("rf-max-clients")) : 4;
            const long long server_port = args.has("rf-port") ? parse_int("--rf-port", args.get("rf-port")) : 9850;
            if (!(1 <= clients && clients <= 16 && 1 <= server_port && server_port <= 65535)) throw Fail("Invalid RF port or client limit");
        }
        const bool demodulates = !as_server || server_format == "frames";
        if(args.has("diversity-config")&&(replay||remote||as_server))throw Fail("Diversity requires two local SDR inputs");
        if (demodulates && !(c_bank && c_front)) reasons.push_back("not the C front end and channel bank");
        if (args.flags.count("dry-run")) reasons.push_back("--dry-run");
        if (!reasons.empty()) {
            result.kind = PlanResult::Kind::NotUsed;
            for (const auto& why : reasons) result.message += (result.message.empty() ? "" : ", ") + why;
            return result;
        }

        const int num_channels = channelizer["num_channels"].get<int>(), spacing = channelizer["channel_spacing"].get<int>();
        const int chain_count = channel_chain_capacity(config, bands);
        const preview::Rates rates = preview::derive_rates(config, bands);
        const double rf_samp_rate = number(sdr["sample_rate"]), rf_freq = number(sdr["center_freq"]), freq_offset = number(sdr["freq_offset"]);
        const double freq_err_offset = resolved_freq_err_offset(sdr);
        const double lo_offset = preview::resolve_lo_offset(config, bands);
        const int pfb = static_cast<int>(number(channelizer["pfb_num_channels"])), interp2 = channelizer["resamp2_interp"].get<int>();
        const double demod_rate = rates.demod_rate, squelch = number(config["demod"]["squelch_threshold"]), squelch_alpha = number(config["demod"]["squelch_alpha"]);
        // a HackRF's stages: the gains it is opened with, and their total is the gain the backend starts from
        const bool is_hackrf = driver == "hackrf";
        const json hackrf_gains = is_hackrf ? resolved_hackrf_gains(sdr) : json();
        const double tuner_gain = is_hackrf ? number(hackrf_gains["total"]) : number(sdr["tuner_gain"]);
        if (const Band* band = band_for_raster(bands, rf_freq, spacing, num_channels); band && band->key == "t99") throw Fail("the C program does not cover the sparse community-radio raster");
        // DQPSK / RTCM: the fixed target frequencies must fit the received span (checked as the backend does, before anything is built)
        const bool dqpsk = args.flags.count("dqpsk-rtcm") != 0, dqpsk_scan = args.flags.count("dqpsk-scan") != 0;
        const std::string dqpsk_text = args.has("dqpsk-frequencies") ? args.get("dqpsk-frequencies") : "351.200";
        std::vector<double> dqpsk_frequencies;
        if (dqpsk && (!strip(dqpsk_text).empty() || !dqpsk_scan)) {
            dqpsk_frequencies = parse_dqpsk_frequencies(dqpsk_text);
            if (!remote) validate_dqpsk_bandwidth(dqpsk_frequencies, rf_freq + freq_offset, rates.post_resamp1);
        }

        // frontend
        const double cutoff = rates.post_pfb / 2.0;
        std::vector<float> resampler = design_resampler_filter(static_cast<int>(rates.interp), static_cast<int>(rates.decim), 0.0);
        if (resampler.empty()) resampler = {0.f};
        std::vector<int> map = build_channel_map(pfb, num_channels);
        map.resize(static_cast<std::size_t>(std::min<int>(chain_count, static_cast<int>(map.size()))));
        ordered_json frontend = ordered_json::object();
        frontend["nfft"] = pfb;
        frontend["pfb_taps"] = floats(low_pass_2(1.0, rates.post_resamp1, cutoff, cutoff * 0.5, 80.0, Window::BlackmanHarris));
        // a remote stream is already at the channelizer's rate: no resampling, no LO rotation
        frontend["interp"] = remote || replay ? 1 : rates.interp;
        frontend["decim"] = remote || replay ? 1 : rates.decim;
        frontend["resampler_taps"] = remote || replay ? floats(std::vector<float>{0.f}) : floats(resampler);
        frontend["phase_inc"] = lo_offset != 0 && !remote && !replay ? ordered_json(2.0 * kPi * lo_offset / rf_samp_rate) : ordered_json();
        frontend["channel_map"] = map;
        frontend["correct"] = args.flags.count("no-correct-iq") == 0;
        frontend["batch_in"] = std::max<long long>(static_cast<long long>((replay ? rates.post_resamp1 : rf_samp_rate) * 0.05), 64);
        frontend["input_rate"] = remote || replay ? rates.post_resamp1 : rf_samp_rate;

        // bank
        const double sps = demod_rate / 2400.0;
        const std::vector<float> channel_taps = pad_to_multiple(low_pass(static_cast<double>(interp2), demod_rate, weak ? 1800.0 : kStandardPreCutoffHz, kPreTransitionHz, Window::Hamming), interp2);
        std::vector<float> rx = make_rx_taps(demod_rate, 2400.0, 0.2, static_cast<int>(sps) * 20);
        for (float& tap : rx) tap = static_cast<float>(static_cast<double>(tap) * kPostFiltGain);
        const bool no_fsk = args.flags.count("no-fsk") != 0;
        ordered_json enabled = ordered_json::array();
        for (int ch = 0; ch < chain_count; ++ch) enabled.push_back(!no_fsk && ch < num_channels);
        const bool lookback = env("STD_T98_SYNC_LOOKBACK", "1") != "0";
        ordered_json bank = ordered_json::object();
        bank["channels"] = chain_count;
        bank["interp"] = interp2;
        bank["resampler_taps"] = floats(channel_taps);
        bank["squelch_db"] = squelch;
        bank["squelch_alpha"] = squelch_alpha;
        bank["demod_gain"] = static_cast<double>(static_cast<float>(demod_rate / (2 * kPi * 315.0)));
        bank["dc_length"] = 8192;
        bank["rx_taps"] = floats(rx);
        bank["sps"] = sps;
        bank["loop_bw"] = 0.06;
        bank["damping"] = 1.1;
        bank["ted_gain"] = 0.1;
        bank["max_deviation"] = 0.02;
        bank["threads"] = default_threads();
        bank["enabled"] = enabled;
        bank["lookback_samples"] = lookback ? static_cast<long long>(round_half_even(kLookbackSeconds * sps * 2400.0)) : 0;
        bank["fsk"] = !no_fsk;
        if (weak && args.has("ralcwi-frequencies")) {
            std::vector<double> frequencies; std::istringstream values(args.get("ralcwi-frequencies")); std::string value;
            while (std::getline(values, value, ',')) if (!strip(value).empty()) frequencies.push_back(parse_double("--ralcwi-frequencies", strip(value)));
            if (!frequencies.empty()) bank["alternate"] = ordered_json{{"frequencies", frequencies}, {"resampler_taps", floats(pad_to_multiple(low_pass(static_cast<double>(interp2), demod_rate, kStandardPreCutoffHz, kPreTransitionHz, Window::Hamming), interp2))}};
        }

        // correlator
        ordered_json correlator = ordered_json::object();
        correlator["sync_word"] = std::vector<double>{-3.0, 1.0, -3.0, 3.0, -3.0, -3.0, 3.0, 3.0, -1.0, 3.0};
        correlator["threshold_ratio"] = weak ? .10 : kStandardSyncRatio;
        correlator["input_gain"] = kPostSyncGain;
        correlator["flywheel_probe"] = env_flag("STD_T98_FLYWHEEL_PROBE", true);
        correlator["frame_refine"] = env_flag("STD_T98_FRAME_REFINE", true);
        correlator["backfill"] = env_flag("STD_T98_BACKFILL", true);
        correlator["lookback"] = lookback;
        ordered_json ghost = ordered_json::object();
        ghost["spur_step_hz"] = driver.find("rtl") != std::string::npos ? kRtlSpurStepHz : 0.0;
        ghost["spacing_hz"] = static_cast<double>(spacing);
        ghost["center_index"] = static_cast<double>(num_channels / 2);
        ghost["lo_channels"] = lo_offset / spacing;
        ghost["num_channels"] = num_channels;
        correlator["ghost_plan"] = ghost;

        // sdr
        const auto [serial, index] = device_selection(sdr["device_args"].get<std::string>());
        const std::string stream_args = sdr["stream_args"].is_string() ? sdr["stream_args"].get<std::string>() : (driver == "rtlsdr" ? "bufflen=16384" : "");
        const auto [buf_len, buf_num] = buffer_arguments(stream_args);
        ordered_json bandwidth;   // resolved_bandwidth: the setting (0 = leave the device alone), else the sample rate where the driver does not follow it itself
        if (sdr["bandwidth"].is_number()) { if (number(sdr["bandwidth"]) != 0) bandwidth = number(sdr["bandwidth"]); }
        else if (driver != "rtlsdr") bandwidth = rf_samp_rate;
        std::string device = "driver=" + driver;
        if (!sdr["device_args"].get<std::string>().empty()) device += "," + sdr["device_args"].get<std::string>();
        ordered_json sdr_plan = ordered_json::object();
        sdr_plan["driver"] = driver;
        sdr_plan["serial"] = serial;
        sdr_plan["index"] = index;
        sdr_plan["buf_len"] = buf_len;
        sdr_plan["buf_num"] = buf_num;
        sdr_plan["sample_rate"] = rf_samp_rate;
        sdr_plan["bandwidth"] = bandwidth;
        sdr_plan["frequency"] = rf_freq + freq_offset + freq_err_offset + lo_offset;
        sdr_plan["freq_correction"] = sdr["freq_correction"].is_null() ? 0.0 : number(sdr["freq_correction"]);
        sdr_plan["bias_tee"] = sdr["bias_tee"].get<bool>();
        sdr_plan["agc"] = sdr["agc"].get<bool>();
        sdr_plan["tuner_gain"] = tuner_gain;
        if (is_hackrf) sdr_plan["hackrf"] = ordered_json{{"lna", hackrf_gains["lna"].get<int>()}, {"vga", hackrf_gains["vga"].get<int>()}, {"amp", hackrf_gains["amp"].get<bool>()}};
        else sdr_plan["hackrf"] = nullptr;
        sdr_plan["device"] = device;

        // gain control
        const bool configured_auto = sdr["auto_gain"].is_boolean() ? sdr["auto_gain"].get<bool>() : driver == "hackrf";
        const bool hw_agc = sdr["agc"].get<bool>() && driver == "rtlsdr";
        ordered_json counted;   // the channels whose transmissions count as a call (null: all)
        {
            std::set<long long> frequencies;
            for (const auto& f : sdr["auto_gain_call_freqs"]) frequencies.insert(static_cast<long long>(round_half_even(number(f))));
            const bool only = sdr["auto_gain_call_only"].get<bool>();
            if (!frequencies.empty() || only) {
                const double center = rf_freq + freq_offset;
                std::set<long long> listed;
                for (const long long f : frequencies) listed.insert(static_cast<long long>(round_half_even((static_cast<double>(f) - center) / spacing)) + num_channels / 2);
                std::vector<long long> chosen;
                if (only) chosen.assign(listed.begin(), listed.end());
                else for (int i = 0; i < num_channels; ++i) if (!listed.count(i)) chosen.push_back(i);
                counted = chosen;
            }
        }
        const double ceiling = sdr["auto_gain_max"].is_number() ? number(sdr["auto_gain_max"]) : 0.0;
        ordered_json gain = ordered_json::object();
        gain["auto"] = configured_auto && !hw_agc && !replay;
        gain["hw_agc"] = hw_agc;
        gain["has_agc"] = driver == "rtlsdr";
        gain["hackrf"] = is_hackrf;
        gain["current_gain"] = tuner_gain;
        gain["reference_gain"] = tuner_gain;
        gain["base_squelch"] = squelch;
        gain["call_hold"] = sdr["auto_gain_call_hold"].get<bool>();
        gain["ceiling_db"] = std::isfinite(ceiling) && ceiling > 0 ? ordered_json(std::max(0.0, std::min(100.0, ceiling))) : ordered_json();
        gain["minimum_db"] = 0.0;
        gain["maximum_db"] = 100.0;
        gain["counted_channels"] = counted;

        // monitors
        ordered_json offsets = ordered_json::array();
        for (const double offset : channel_frequency_offsets(bands, rf_freq, spacing, num_channels)) offsets.push_back(offset);
        ordered_json monitors = ordered_json::object();
        monitors["spectrum"] = true;
        monitors["unknown_signals"] = !(as_server && server_format != "frames");   // the IQ server watches the spectrum only
        monitors["freq_error"] = !remote && !(as_server && server_format != "frames");   // the frequency error is measured on a local radio only
        monitors["rate"] = rates.post_resamp1;
        monitors["spacing"] = static_cast<double>(spacing);
        monitors["num_channels"] = num_channels;
        monitors["channel_offsets"] = offsets;
        monitors["center_hz"] = rf_freq + freq_offset;
        monitors["applied_hz"] = freq_err_offset;
        monitors["freq_auto"] = sdr["freq_auto"].get<bool>() && !replay;
        monitors["retune_base_hz"] = rf_freq + freq_offset + lo_offset;
        monitors["rf_freq"] = rf_freq;
        monitors["freq_offset"] = freq_offset;
        monitors["lo_offset"] = lo_offset;
        monitors["args"] = argv;

        // dqpsk: what the backend attaches for the fixed target frequencies (and the scan's confirmation branches), as data (core.rf.dqpsk_receiver.plan)
        ordered_json dqpsk_plan;
        if (dqpsk) {
            constexpr double kDqpskRate = 38400.0;
            const double rate = rates.post_resamp1, center = rf_freq + freq_offset;
            const json& center_json = sdr["center_freq"];
            const json& offset_json = sdr["freq_offset"];
            const bool center_is_integer = center_json.is_number_integer() && offset_json.is_number_integer();
            const bool auto_gain = gain["auto"].get<bool>() || configured_auto;   // resolved_auto_gain()
            (void)auto_gain;
            const std::string metadata = std::string("{\"center_hz\":") + (center_is_integer ? std::to_string(static_cast<long long>(center)) : python_float_repr(center)) +
                ",\"input_sample_rate_hz\":" + python_float_repr(rate) + ",\"gain_db\":" + python_number(sdr["tuner_gain"]) + ",\"auto_gain\":" + (configured_auto ? "true" : "false") +
                ",\"ppm\":" + python_number(sdr["freq_correction"].is_null() ? json(0.0) : sdr["freq_correction"]) + ",\"frequency_correction_hz\":" +
                (sdr["freq_err_offset"].is_number_integer() ? python_number(sdr["freq_err_offset"]) : python_float_repr(freq_err_offset)) + ",\"driver\":\"" + driver + "\",\"source\":\"" + std::string(remote ? "remote_iq" : "SDR") + "\"}";
            const int decimation = std::max(1, static_cast<int>(std::floor(rate / 96000.0)));
            const auto ratio = fraction_limit(kDqpskRate * decimation / rate, 100000);
            const ordered_json branch_taps = floats(low_pass(1.0, rate, 9000.0, 3000.0));
            const ordered_json branch_rs = floats(design_resampler_filter(static_cast<int>(ratio.first), static_cast<int>(ratio.second), 0.0));
            ordered_json targets = ordered_json::array();
            for (const double frequency : dqpsk_frequencies) {
                ordered_json target = ordered_json::object();
                target["frequency_hz"] = frequency;
                target["decimation"] = decimation;
                target["taps"] = branch_taps;
                target["interp"] = ratio.first;
                target["decim"] = ratio.second;
                target["rs_taps"] = branch_rs;
                targets.push_back(target);
            }
            const std::string directory_option = args.has("dqpsk-dir") ? args.get("dqpsk-dir") : "data/dqpsk";
            const bool no_save = args.flags.count("dqpsk-no-save") != 0;
            ordered_json block = ordered_json::object();
            block["rate"] = rate;
            block["center_hz"] = center;
            block["directory"] = resolve_data_dir(directory_option, environment.distribution_root);
            block["save_iq"] = args.flags.count("dqpsk-no-iq") == 0 && !no_save;
            block["save_data"] = !no_save;
            block["metadata_json"] = metadata;
            block["targets"] = targets;
            block["spacing"] = static_cast<double>(spacing);
            if (dqpsk_scan) {
                ordered_json scan = ordered_json::object();
                const long long branches = args.has("dqpsk-scan-branches") ? parse_int("--dqpsk-scan-branches", args.get("dqpsk-scan-branches")) : 3;
                if (branches < 1 || branches > 8) throw Fail("argument --dqpsk-scan-branches: invalid choice: " + std::to_string(branches) + " (choose from range(1, 9))");
                scan["branches"] = branches;
                scan["channels"] = num_channels;
                scan["decimation"] = decimation;
                scan["taps"] = branch_taps;
                scan["interp"] = ratio.first;
                scan["decim"] = ratio.second;
                scan["rs_taps"] = branch_rs;
                block["scan"] = scan;
            }
            if (!targets.empty() || dqpsk_scan) dqpsk_plan = block;
        }

        ordered_json plan = ordered_json::object();
        plan["version"] = 1;
        plan["frontend"] = frontend;
        plan["bank"] = bank;
        plan["correlator"] = correlator;
        plan["sdr"] = sdr_plan;
        plan["gain"] = gain;
        plan["monitors"] = monitors;
        if(dual&&demodulates){
            auto weak_bank=bank,weak_correlator=correlator;
            weak_bank["resampler_taps"]=floats(pad_to_multiple(low_pass(static_cast<double>(interp2),demod_rate,1800.0,kPreTransitionHz,Window::Hamming),interp2));
            weak_correlator["threshold_ratio"]=.10;
            plan["dual"]=ordered_json{{"bank",weak_bank},{"correlator",weak_correlator}};
        }
        if (replay) plan["replay"] = ordered_json{{"path", args.get("replay")}, {"rate", rates.post_resamp1}, {"realtime", true}, {"format", "cf32-le"}};
        if (!dqpsk_plan.is_null()) plan["dqpsk"] = dqpsk_plan;
        if (as_server) {   // std_t98_rf_server.py's stream: what the clients are told (stream_metadata) and where they connect
            const std::string wire = server_format == "cf32" ? "cf32-le" : server_format == "cs16" ? "cs16-scaled-le" : server_format == "cs8" ? "cs8-scaled" : "frames-v1";
            const std::string metadata = "{\"format\":\"" + wire + "\",\"sample_rate\":" + python_float_repr(rates.post_resamp1) + ",\"center_freq\":" +
                                         python_float_repr(rf_freq + freq_offset) + ",\"channelizer\":{\"channel_spacing\":" + python_number(channelizer["channel_spacing"]) +
                                         ",\"num_channels\":" + python_number(channelizer["num_channels"]) + ",\"pfb_num_channels\":" + python_number(channelizer["pfb_num_channels"]) +
                                         ",\"resamp2_interp\":" + python_number(channelizer["resamp2_interp"]) + "},\"demod\":{\"squelch_threshold\":" +
                                         python_number(config["demod"]["squelch_threshold"]) + ",\"squelch_alpha\":" + python_number(config["demod"]["squelch_alpha"]) + "}}";
            plan["server"] = ordered_json{{"mode", server_format == "frames" ? "frames" : "iq"}, {"format", wire}, {"listen", args.has("rf-listen") ? args.get("rf-listen") : "0.0.0.0"},
                                          {"port", args.has("rf-port") ? static_cast<int>(parse_int("--rf-port", args.get("rf-port"))) : 9850},
                                          {"max_clients", args.has("rf-max-clients") ? static_cast<int>(parse_int("--rf-max-clients", args.get("rf-max-clients"))) : 4},
                                          {"metadata_json", metadata}};
        }
        if (remote) plan["remote"] = remote_block;   // the program reads this stream instead of opening the radio
        if(args.has("diversity-config")){
            auto profile=P(args.get("diversity-config"));
            if(!std::filesystem::exists(profile))profile=P(environment.distribution_root)/profile;
            std::vector<std::string> partner={"--config",U(profile)};
            for(const char* flag:{"c-frontend","c-chanbank","dual-demod","weak-demod","no-correct-iq"})
                if(args.flags.count(flag))partner.push_back(std::string("--")+flag);
            for(const char* option:{"band","ralcwi-frequencies"})if(args.has(option)){partner.push_back(std::string("--")+option);partner.push_back(args.get(option));}
            auto secondary=build_plan_impl(partner,environment,&config);
            if(secondary.kind!=PlanResult::Kind::Plan)throw Fail("Diversity secondary: "+secondary.message);
            if(secondary.plan["sdr"]["driver"]==sdr_plan["driver"]&&secondary.plan["sdr"]["serial"]==sdr_plan["serial"]&&secondary.plan["sdr"]["index"]==sdr_plan["index"])
                throw Fail("Diversity profiles open the same SDR; choose distinct device serials");
            plan["diversity"]=ordered_json{{"secondary_plan",secondary.plan.dump()}};
        }
        result.kind = PlanResult::Kind::Plan;
        result.plan = std::move(plan);
    } catch (const std::exception& e) {
        result.kind = PlanResult::Kind::Error;
        result.message = e.what();
    }
    return result;
}

PlanResult build_plan(const std::vector<std::string>& argv, const PlanEnvironment& environment){return build_plan_impl(argv,environment);}

}  // namespace rfplan
}  // namespace t98
