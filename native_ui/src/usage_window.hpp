/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#pragma once
#include "controller_client.hpp"
#include <optional>
#include <string>
#include <vector>

namespace t98 {
// 利用監視 (app/usage_monitor_window.py). The controller collects and logs while receiving whether or not this
// window is open; while it is open, status["usage"] also carries the call rows for its filter.
// One editable 許可設定 row; ``registered`` is empty for a row added here (dated when saved).
struct RuleRow {
    char csm[64] = {}, uc[128] = {}, key[128] = {}, ch[256] = {}, note[256] = {};
    int secret = 0;                            // 0 任意, 1 ON, 2 OFF
    std::optional<std::string> registered;
    bool selected = false;
};
// One row of まとめて許可に追加 (BulkRuleDialog).
struct BulkRow {
    std::string action;                        // "add", "skip" or the index of an existing rule to merge into
    char uc[128] = {}, key[128] = {}, ch[256] = {}, note[256] = {};
    int secret = 0;                            // 0 任意, 1 ON, 2 OFF
};
struct UsageWindowState {
    bool open = false;
    std::string filter = "all";               // all, alerts or one verdict (the header counts select it)
    std::string tab = "calls";                // the visible tab: only its data is sent
    int range = 60;                           // 混雑度: minutes shown
    std::string sort = "average";             // 混雑度: average, now or channel
    bool active_only = true;                  // 混雑度: channels with traffic only
    nlohmann::json sent;                      // the last usage_view request
    std::vector<RuleRow> rules;               // 許可設定: the table being edited
    long long rules_version = -1;             // version of the list the table was loaded from
    bool rules_dirty = false, rules_conflict = false, rules_scroll_end = false;
    bool rules_saving = false;                // a save was sent; edits stay until its result arrives
    long long rules_saves = 0;                // the controller's answered-save count when it was sent
    char rules_search[128] = {};
    // 受信品質
    int q_days = 7, q_min_calls = 0;
    std::string q_group = "csm", q_metric = "loss", q_selected;   // q_selected: CSM or ch label ("" = automatic)
    char q_search[128] = {};
    bool q_measured_only = false, q_shared_axis = true, q_shared_level = true;
    // 通話の頭
    int sync_days = 7;
    // レポート出力
    bool report_open = false, report_html = true;
    std::string report_preset = "直近7日";
    char report_first[16] = {}, report_last[16] = {};
    nlohmann::json report_sent;
    int select_tab = -1;                       // --usage-tab, for captures
    long long selected = 0;                    // row id of the last clicked call (録音を再生)
    std::vector<long long> selection;          // selected call row ids (Ctrl / Shift + click)
    long long anchor = 0;                      // Shift+click range start
    // 交信一覧からの許可 (CallListDialog): the PERMIT panel below the log
    int permit_row = -1;                       // selected rule of the first selected call's CSM
    std::string rule_dialog;                   // "add" / "edit" while the rule editor is open
    int rule_index = -1;
    char rule_cells[6][256] = {};              // CSM, UC, 秘話番号, ch, (unused), 備考
    int rule_secret = 0;
    std::string rule_error, rule_title;
    long long rule_wait = -1, merge_wait = -1; // the controller's answer counts when a request was sent
    bool bulk_open = false, bulk_loaded = false;
    std::vector<BulkRow> bulk_rows;
    bool bulk_fields[4] = {true, true, true, true};
    std::string bulk_error;
    long long bulk_wait = -1;
    int cooldown = -1;                         // shown value while typing
};
void draw_usage_window(ControllerClient& client, const nlohmann::json& status, float dpi, UsageWindowState& state);
}
