/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// ゲインの動き words (see gain_texts.hpp). Python truthiness and number formats are kept, so the texts
// are those the Python controller produced.
#include "gain_texts.hpp"
#include <cmath>
#include <cstdio>

namespace t98::gain {
const char* const NOTE =
    "入力レベルは、帯域全体（チャネライザに入る前）の電力です。自動ゲインはこれだけを見て、過入力を避けるように"
    "ゲインを決めます（声の品質は見ていません）。下げるのは即座、上げるのは静かな状態が3秒続いたときだけで、"
    "強い局で下げた分は、その局が去ると2秒ほどで元に戻します。スケルチの閾値はゲインの変化分だけ一緒に動きます。";
const char* const WAITING = "受信を開始すると表示します。";

namespace {
const nlohmann::json& get(const nlohmann::json& state, const char* key) {
    static const nlohmann::json none;
    const auto found = state.find(key);
    return found == state.end() ? none : *found;
}
bool truthy(const nlohmann::json& v) {   // Python bool(value)
    if (v.is_null()) return false;
    if (v.is_boolean()) return v.get<bool>();
    if (v.is_number()) return v.get<double>() != 0;
    if (v.is_string()) return !v.get_ref<const std::string&>().empty();
    return !v.empty();
}
bool numeric(const nlohmann::json& v) { return v.is_number() || v.is_boolean(); }   // isinstance(v, (int, float))
double number(const nlohmann::json& v) { return v.is_boolean() ? (v.get<bool>() ? 1 : 0) : v.get<double>(); }
double number_or_zero(const nlohmann::json& v) { return truthy(v) ? number(v) : 0; }   // (value or 0)
std::string fixed(double value, int digits) {
    char text[64];
    std::snprintf(text, sizeof(text), "%.*f", digits, value);
    return text;
}
}  // namespace

std::string format_g(double value, bool sign) {
    char text[64];
    std::snprintf(text, sizeof(text), sign ? "%+g" : "%g", value);
    return text;
}

Limits limits_from(const nlohmann::json& j) {
    Limits l;
    if (!j.is_object()) return l;
    l.overload_dbfs = j.value("overload", l.overload_dbfs);
    l.quiet_dbfs = j.value("quiet", l.quiet_dbfs);
    l.restore_dbfs = j.value("restore", l.restore_dbfs);
    l.clip_fraction = j.value("clip_fraction", l.clip_fraction);
    l.quiet_windows = j.value("quiet_windows", l.quiet_windows);
    l.hot_call_windows = j.value("hot_call_windows", l.hot_call_windows);
    return l;
}

std::string mode_text(const nlohmann::json& state) {
    if (truthy(get(state, "hw_agc"))) return "RTL-SDRのAGC（チューナが自分でゲインを決める）";
    if (truthy(get(state, "auto"))) return "ソフトウェア自動ゲイン";
    return "手動（" + format_g(number(get(state, "gain_db"))) + " dB 固定）";
}

std::string gain_text(const nlohmann::json& state) {
    std::string text = format_g(number(get(state, "gain_db"))) + " dB";
    if (truthy(get(state, "hackrf"))) text += "（HackRF: LNA・VGA・AMP の合計）";
    const auto& squelch = get(state, "squelch_db");
    if (numeric(squelch)) text += "　実効スケルチ " + fixed(number(squelch), 0) + " dB";
    return text;
}

namespace {
std::string decision_core(const nlohmann::json& state, const Limits& l) {
    const double rms = number(get(state, "rms_dbfs")), clip = number(get(state, "clip"));
    const auto& decision_value = get(state, "decision");
    const std::string decision = decision_value.is_string() ? decision_value.get<std::string>() : std::string();
    std::string level = "入力 " + fixed(rms, 1) + " dBFS";
    if (clip != 0) level += "・振り切れ " + fixed(clip * 100, 2) + "%";
    const std::string overload = fixed(l.overload_dbfs, 0), quiet = fixed(l.quiet_dbfs, 0);
    if (truthy(get(state, "hw_agc")) || !truthy(get(state, "auto"))) {
        const char* zone = clip >= l.clip_fraction || rms > l.overload_dbfs ? "過入力の目安を超えています"
                         : rms < l.quiet_dbfs ? "静かな範囲です" : "適正な範囲です";
        return level + "：" + zone + "（自動ゲインは使っていません）";
    }
    const std::string step = format_g(number_or_zero(get(state, "step_db")), true);
    const auto& restore = get(state, "restore_to");
    if (decision == "clip") return level + "：振り切れが " + fixed(l.clip_fraction * 100, 1) + "% 以上 → すぐ " + step + " dB";
    if (decision == "hot") return level + "：" + overload + " dBFS より強い → " + step + " dB";
    if (decision == "restore") return level + "：強い局が去った → 強い局が来る前のゲインへ戻した（" + step + " dB）";
    if (decision == "quiet")
        return level + "：" + quiet + " dBFS 未満が " + std::to_string(l.quiet_windows) + " 秒続いた → " + step + " dB";
    if (decision == "quiet_wait") {
        const long long left = l.quiet_windows - static_cast<long long>(std::trunc(number_or_zero(get(state, "quiet"))));
        return level + "：静か（" + quiet + " dBFS 未満）。あと " + std::to_string(left) + " 秒続けば +2 dB";
    }
    if (decision == "limit") {
        const auto& ceiling = get(state, "ceiling_db");
        if (!ceiling.is_null() && number(get(state, "gain_db")) >= number(ceiling))
            return level + "：静かだが、設定した上限 " + format_g(number(ceiling)) + " dB に達している → そのまま";
        return level + "：変えたいがゲインの上限・下限に達している";
    }
    if (decision == "ceiling")
        return level + "：設定した上限 " + format_g(number_or_zero(get(state, "ceiling_db"))) + " dB まで下げた（" + step + " dB）";
    if (decision == "hot_wait")
        return level + "：" + overload + " dBFS より強いが通話中・振り切れなし → " + std::to_string(l.hot_call_windows) +
               " 秒続いたら下げる";
    if (decision == "call_hold") return level + "：静かだが通話中 → 通話が途切れてから +2 dB";
    if (decision == "amp_on") return level + "：LNA・VGA が上限で静か → AMP をオン";
    if (decision == "amp_off") return level + "：過入力 → AMP をオフ（15 秒は戻さない）";
    std::string text = level + "：適正な範囲（" + quiet + "〜" + overload + " dBFS）→ そのまま";
    if (!restore.is_null())
        text += "。強い局の前の " + format_g(number(restore)) + " dB へ戻す準備中（戻したときの予測レベルが " +
                fixed(l.restore_dbfs, 0) + " dBFS 以下で 2 秒続けば戻す）";
    return text;
}
}  // namespace

std::string decision_text(const nlohmann::json& state, const Limits& limits) {
    std::string text = decision_core(state, limits);
    if (truthy(get(state, "auto")) && !truthy(get(state, "hw_agc")) && truthy(get(state, "call_hold")))
        text += std::string("。通話中は上げない：") + (truthy(get(state, "call")) ? "通話あり" : "通話なし");
    return text;
}
}  // namespace t98::gain
