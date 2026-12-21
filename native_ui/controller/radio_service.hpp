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
// A helper process that speaks one JSON object per line (app/tools/radio_bench_service.py): requests with an id are answered with the same id,
// the rest (events) are queued. Windows only. The process ends with this one (kill-on-close job) or when it is stopped.
#pragma once
#include <condition_variable>
#include <deque>
#include <map>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <thread>
#include <vector>

#include "json.hpp"

namespace t98 {

class RadioService {
public:
    // program + arguments (the script first); environment entries are added to ours. nullptr (reason in *error) when it cannot start.
    static std::unique_ptr<RadioService> start(const std::wstring& program, const std::vector<std::wstring>& args, const std::wstring& working_dir,
                                               const std::vector<std::pair<std::wstring, std::wstring>>& environment, std::string* error);
    ~RadioService();
    // sends `request` with a new id and waits for its answer; nothing on timeout or when the process ended
    std::optional<nlohmann::json> call(nlohmann::json request, int timeout_ms);
    std::vector<nlohmann::json> take_events();
    bool alive() const;
    void stop();   // asks it to quit, then ends it

private:
    RadioService() = default;
    void read_loop();
    void* process_ = nullptr;
    void* job_ = nullptr;
    void* write_ = nullptr;
    void* read_ = nullptr;
    std::thread reader_;
    std::mutex mutex_;
    std::condition_variable answered_;
    std::map<long, nlohmann::json> answers_;
    std::deque<nlohmann::json> events_;
    long next_id_ = 1;
    bool ended_ = false;
};

}  // namespace t98
