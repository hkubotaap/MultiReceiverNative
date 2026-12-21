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
// データ整理 (stage 4i-5): the C++ twin of core/audio/data_cleanup.py (inventory by day and kind, the plan of the automatic clean, the move to the recycle bin)
// and the texts of app/data_cleanup_service.py. The inventory scan is native_ui/src/data_inventory.c. Replayed against the Python (tests/test_controller_cleanup.py).
#pragma once
#include <functional>
#include <map>
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include "json.hpp"

namespace t98 {
namespace cleanup {

extern const std::vector<std::string> kKinds;      // recordings wav dqpsk monitor iq
extern const std::vector<std::string> kCapKinds;   // the kinds the size cap counts
std::string kind_label(const std::string& kind);
std::string kind_short(const std::string& kind);
std::string format_bytes(long long n);

struct Layout {
    std::string data_dir, raw, edu, rec, monitor, iq_capture, gain_compare, dqpsk;
    Layout(const std::string& data_dir, const std::string& dqpsk_dir = "");
};

struct FileInfo { std::string path; long long size; double mtime; };
struct Entry {
    std::string path;
    long long bytes = 0, count = 0;
    double newest = 0;
    bool folder = false;
    std::vector<FileInfo> files() const;   // every file of a folder entry (listed when asked); empty for a single file
};
struct Usage { long long count = 0, bytes = 0; };

class Inventory {
public:
    explicit Inventory(const Layout& layout);
    const Layout layout;
    std::vector<std::string> days() const;                                   // newest first
    std::vector<Entry> targets(const std::string& kind, const std::string& day) const;
    Usage usage(const std::string& kind, const std::string& day) const;
private:
    std::map<std::pair<std::string, std::string>, std::vector<Entry>> entries_;
    std::map<std::string, long long> audio_counts_;
};

struct Policy {
    std::map<std::string, long long> keep_days;
    long long cap_bytes = 0;
    std::vector<std::string> cap_kinds = {"recordings", "dqpsk", "iq"};
    bool active() const;
};
using Selection = std::vector<std::pair<std::string, std::string>>;   // (kind, day)

// policy_from(get): `get(name, default)` is the controller's preference lookup
std::pair<bool, Policy> policy_from(const std::function<nlohmann::json(const std::string&, const nlohmann::json&)>& get);
Selection plan_auto(const Inventory& inventory, const Policy& policy, const std::string& today = "");

struct Result {
    std::vector<std::string> moved;
    std::vector<std::pair<std::string, std::string>> errors;
    long long skipped = 0, files = 0, bytes = 0;
    bool automatic = false;
};
// the recycle bin: takes a batch of paths, returns the Windows error code (0 = success); replaceable for tests
using Recycler = std::function<int(const std::vector<std::string>&)>;
Recycler shell_recycler();
Result clean(const Layout& layout, const Selection& selection, const Recycler& recycle, double now = 0);

std::string summary_text(const Result& result);
std::string failure_detail(const Result& result);
std::string plan_preview(const Inventory& inventory, const Policy& policy, const Selection& plan);
std::vector<std::string> plan_lines(const Inventory& inventory, const Selection& selection);
std::string total_text(const Inventory& inventory);

}  // namespace cleanup
}  // namespace t98
