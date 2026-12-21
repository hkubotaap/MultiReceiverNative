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
// The recording list's model (the logic of KeyTool._refresh_files / _prepare_listing / _show_sorted / _start_coloring / _delete_paths without a window): a worker thread lists the
// recordings, applies the date and CRC filters, sorts, publishes the rows at once from the file names and then fills in the columns that need the headers and the edu files.
// The window reads published snapshots; a newer request makes the running one stop.
#pragma once
#include <atomic>
#include <condition_variable>
#include <functional>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <vector>
#include <unordered_map>

#include "list_rows.hpp"

namespace t98 {
namespace keytool {

struct Query {
    std::string date;                  // "yyyyMMdd"; "" = every day
    bool hide_low = false;             // the CRC range condition of the list (hidelowvar)
    int crc_min = 60, crc_max = 100;
    bool keep_unknown = true;          // recordings without an edu file stay in the list
    std::string sort_column = "time";  // time ch freq dur csm uc secret crc loss gap level
    bool descending = true;
    Filters filters;                   // the other conditions (field values, time range, time of day, duration, level)
};

struct Row {
    std::string path;
    std::vector<std::string> cells;    // the eleven columns
    std::string color;                 // "#rrggbb" of the name once known, else ""
};

// Keep the same recording at the same vertical offset when live rows are inserted.
float anchored_recording_scroll(const std::vector<Row>& before, const std::vector<Row>& after, float scroll, float row_height);

struct Snapshot {
    std::uint64_t generation = 0;      // the request these rows answer
    bool busy = false;                 // a request is still being worked on
    std::string stage;                 // what it is doing
    std::size_t done = 0, total = 0;
    std::shared_ptr<const std::vector<Row>> rows;
    std::vector<std::string> dates;    // every day that has recordings, "yyyyMMdd", newest first
    std::string error;                 // the last delete errors, "" when none
    std::size_t deleted = 0;
    std::uint64_t version = 0;         // counts the publications of rows (a live update keeps the generation)
};

struct ValueCount { Value value; std::string label; std::size_t count = 0; };

class RecordingBrowser {
public:
    explicit RecordingBrowser(std::string data_dir);
    ~RecordingBrowser();
    RecordingBrowser(const RecordingBrowser&) = delete;
    RecordingBrowser& operator=(const RecordingBrowser&) = delete;
    const std::string& data_dir() const { return data_dir_; }

    void request(const Query& query, bool refresh = true);     // false: re-filter the inventory; true: rescan files and refresh metadata
    void request_live();                                        // look for new / changed recordings of the shown day and update the rows quietly (no busy state)
    void remove(const std::vector<std::string>& raw_paths);     // delete to the recycle bin, then list again
    void request_info(const std::string& path);                 // the text of the info panel for one recording
    Snapshot snapshot() const;
    std::string info(const std::string& path) const;            // "" until it has been made
    // the values a field takes in the list as shown and how many recordings have each (a value the filter already holds stays even with none): KeyTool._column_values
    void request_values(const std::string& field);
    std::vector<ValueCount> values(const std::string& field) const;
    // the texts the filter chips use (the aliases of the last listing)
    ValueTexts texts() const;

    // the Layout of this data folder
    Layout layout() const { return layout_; }
    // a recycle bin for tests: nothing is moved when null
    std::function<int(const std::vector<std::string>&)> recycler;

private:
    struct Job { enum class Kind { List, Remove, Values, Live } kind = Kind::List; Query query; bool refresh = true; std::vector<std::string> paths; std::uint64_t generation = 0; };
    void worker();
    void info_worker();
    void refresh_info();
    void list(const Job& job);
    void live(const Job& job);
    // the filters, the order and the rows of `files` (the recordings of the day when one is chosen): the tail of a listing; quiet = publish only the finished rows
    void build(std::uint64_t gen, const Query& q, std::vector<std::string> files, bool quiet);
    void publish(std::uint64_t generation, bool busy, const std::string& stage, std::size_t done, std::size_t total, std::shared_ptr<const std::vector<Row>> rows = nullptr);
    bool current(std::uint64_t generation) const { return generation == latest_.load(); }

    std::string data_dir_;
    Layout layout_;
    std::atomic<std::uint64_t> latest_{0};
    mutable std::mutex lock_;
    std::condition_variable wake_;
    std::vector<Job> queue_;
    bool stopping_ = false;
    Snapshot published_;
    std::map<std::string, std::string> info_;
    std::string selected_info_,pending_info_;
    uint64_t info_revision_=0;
    std::map<std::string, std::vector<ValueCount>> values_;
    ValueTexts texts_;
    // worker thread only
    std::unique_ptr<ReceptionLevels> levels_;
    std::unique_ptr<RecordingFields> fields_;
    std::vector<FileEntry> known_raw_;      // every raw recording of the last full listing (kept up to date by the live updates)
    std::vector<FileEntry> known_edu_;
    Query last_query_;
    std::atomic<bool> have_full_{false};
    CsmAlias alias_;
    NumberAlias user_alias_;
    std::vector<std::string> last_files_;
    Filters last_filters_;
    std::unordered_map<std::string,Row> row_cache_; // completed rows, bounded to avoid unbounded history growth
    std::thread thread_;
    std::thread info_thread_;
};

// the info panel's text for one recording (the lines KeyTool shows above the list: CRC summary, user and maker, data-communication note)
std::string info_text(RecordingFields& fields, RowModel& model, const NumberAlias& user_alias, const NumberAlias& makers, const std::string& path);

}  // namespace keytool
}  // namespace t98
