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
#include "browser.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <filesystem>
#include <set>

#include "data_cleanup.hpp"
#include "recording_files.hpp"
#include "tables.hpp"
#include "u8fs.hpp"

namespace t98 {
namespace keytool {

namespace {
std::string format(const char* pattern, double v) { char out[64]; std::snprintf(out, sizeof out, pattern, v); return out; }
}  // namespace

std::string info_text(RecordingFields& fields, RowModel& model, const NumberAlias& user_alias, const NumberAlias& makers, const std::string& path) {
    const auto& s = fields.summary(path);
    std::string text;
    // _edu_crc_summary
    if (!s) text = "CRC: デバッグ記録なし";
    else if (s->tot == 0) text = "CRC: フレームなし";
    else {
        text = "SACCH CRC " + format("%.0f", 100.0 * static_cast<double>(s->okc) / static_cast<double>(s->tot)) + "%  (RICH " + format("%.0f", 100.0 * static_cast<double>(s->okp) / static_cast<double>(s->tot)) + "%, " + std::to_string(s->tot) + "f)";
        const auto duration = fields.duration(path);
        const auto [loss, gap] = gap_values(s, duration ? std::optional<long long>(static_cast<long long>(std::nearbyint(*duration / .08))) : std::nullopt);
        text += !loss ? " / 欠落情報不明" : " / 欠落 " + format("%.1f", *loss) + "%・最長 " + std::to_string(*gap) + "ms";
    }
    // _user_maker_text
    std::string utxt = "--", mtxt = "--";
    if (s && s->uc) utxt = user_label(*s->uc, user_alias);
    if (s && s->mk) { const auto it = makers.find(*s->mk); mtxt = it != makers.end() && !it->second.empty() ? std::to_string(*s->mk) + "(" + it->second + ")" : std::to_string(*s->mk); }
    text += "\nユーザコード(UC): " + utxt + "   メーカ: " + mtxt;
    // _data_comm_note
    if (s && s->traffic != 0 && static_cast<double>(s->voice) / static_cast<double>(s->traffic) < 0.2)
        text += "\n⚠ データ通信の可能性大(音声枠 " + std::to_string(s->voice) + "/" + std::to_string(s->traffic) + ")。音声として再生できる見込みは低いです";
    (void)model;
    return text;
}

float anchored_recording_scroll(const std::vector<Row>& before, const std::vector<Row>& after, float scroll, float row_height) {
    if (before.empty() || after.empty() || row_height <= 0) return scroll;
    const auto index = std::min(before.size() - 1, static_cast<std::size_t>(std::max(0.f, scroll) / row_height));
    const auto found = std::find_if(after.begin(), after.end(), [&](const Row& row) { return row.path == before[index].path; });
    if (found == after.end()) return scroll;
    return std::max(0.f, scroll + (static_cast<float>(found - after.begin()) - static_cast<float>(index)) * row_height);
}

RecordingBrowser::RecordingBrowser(std::string data_dir) : data_dir_(std::move(data_dir)), layout_(layout_for(data_dir_)) {
    recycler = [](const std::vector<std::string>& paths) { return cleanup::shell_recycler()(paths); };
    thread_ = std::thread([this] { worker(); });
    info_thread_=std::thread([this]{info_worker();});
}

RecordingBrowser::~RecordingBrowser() {
    { std::lock_guard<std::mutex> g(lock_); stopping_ = true; latest_ = ~0ULL; }
    wake_.notify_all();
    if (thread_.joinable()) thread_.join();
    if(info_thread_.joinable())info_thread_.join();
}

void RecordingBrowser::request(const Query& query, bool refresh) {
    std::lock_guard<std::mutex> g(lock_);
    Job job;
    job.kind = Job::Kind::List;
    job.query = query;
    job.refresh = refresh;
    for(const auto& pending:queue_)if(pending.kind==Job::Kind::List&&pending.refresh)job.refresh=true;
    job.generation = ++latest_;
    queue_.erase(std::remove_if(queue_.begin(), queue_.end(), [](const Job& j) { return j.kind == Job::Kind::List; }), queue_.end());   // a newer listing replaces a waiting one
    queue_.push_back(std::move(job));
    wake_.notify_all();
}

void RecordingBrowser::remove(const std::vector<std::string>& raw_paths) {
    std::lock_guard<std::mutex> g(lock_);
    Job job;
    job.kind = Job::Kind::Remove;
    job.paths = raw_paths;
    job.generation = latest_.load();
    queue_.push_back(std::move(job));
    wake_.notify_all();
}

void RecordingBrowser::request_values(const std::string& field) {
    std::lock_guard<std::mutex> g(lock_);
    Job job;
    job.kind = Job::Kind::Values;
    job.paths = {field};
    queue_.erase(std::remove_if(queue_.begin(), queue_.end(), [&](const Job& j) { return j.kind == Job::Kind::Values && j.paths == job.paths; }), queue_.end());
    queue_.push_back(std::move(job));
    wake_.notify_all();
}

std::vector<ValueCount> RecordingBrowser::values(const std::string& field) const {
    std::lock_guard<std::mutex> g(lock_);
    const auto it = values_.find(field);
    return it == values_.end() ? std::vector<ValueCount>{} : it->second;
}

ValueTexts RecordingBrowser::texts() const { std::lock_guard<std::mutex> g(lock_); return texts_; }

void RecordingBrowser::request_info(const std::string& path) {
    std::lock_guard<std::mutex> g(lock_);
    selected_info_=pending_info_=path;++info_revision_;
    wake_.notify_all();
}

void RecordingBrowser::refresh_info(){
    std::lock_guard<std::mutex> g(lock_);
    if(!selected_info_.empty()){pending_info_=selected_info_;++info_revision_;wake_.notify_all();}
}

void RecordingBrowser::info_worker(){
    while(true){
        std::string path;uint64_t revision;
        {std::unique_lock<std::mutex> g(lock_);wake_.wait(g,[&]{return stopping_||!pending_info_.empty();});if(stopping_)return;
            path=std::move(pending_info_);pending_info_.clear();revision=info_revision_;}
        std::string text;
        try{
            ReceptionLevels levels(data_dir_);
            RecordingFields fields(layout_,load_csm_alias(data_dir_),load_manual_keys_full(data_dir_),"");
            RowModel model(fields,levels,{},{});
            text=info_text(fields,model,load_user_alias(data_dir_),load_maker_codes(data_dir_),path);
            fields.flush_index();
        }catch(const std::exception& e){text="詳細を読み込めません: "+std::string(e.what());}
        {std::lock_guard<std::mutex> g(lock_);if(revision==info_revision_){if(info_.size()>256)info_.clear();info_[path]=std::move(text);}}
    }
}

Snapshot RecordingBrowser::snapshot() const { std::lock_guard<std::mutex> g(lock_); return published_; }

std::string RecordingBrowser::info(const std::string& path) const {
    std::lock_guard<std::mutex> g(lock_);
    const auto it = info_.find(path);
    return it == info_.end() ? std::string() : it->second;
}

void RecordingBrowser::publish(std::uint64_t generation, bool busy, const std::string& stage, std::size_t done, std::size_t total, std::shared_ptr<const std::vector<Row>> rows) {
    std::lock_guard<std::mutex> g(lock_);
    if (generation != latest_.load() && generation != 0) return;
    published_.generation = generation;
    published_.busy = busy;
    published_.stage = stage;
    published_.done = done;
    published_.total = total;
    if (rows) { published_.rows = std::move(rows); ++published_.version; }
}

void RecordingBrowser::request_live() {
    std::lock_guard<std::mutex> g(lock_);
    for (const auto& j : queue_) if (j.kind == Job::Kind::Live) return;
    if (published_.busy || !have_full_) return;
    Job job;
    job.kind = Job::Kind::Live;
    job.generation = latest_.load();
    queue_.push_back(std::move(job));
    wake_.notify_all();
}

void RecordingBrowser::worker() {
    while (true) {
        Job job;
        {
            std::unique_lock<std::mutex> g(lock_);
            wake_.wait(g, [&] { return stopping_ || !queue_.empty(); });
            if (stopping_) return;
            // Short requests before queued listings; selected details have their own worker.
            auto pick = std::find_if(queue_.begin(), queue_.end(), [](const Job& j) { return j.kind != Job::Kind::List; });
            if (pick == queue_.end()) pick = queue_.begin();
            job = std::move(*pick);
            queue_.erase(pick);
        }
        try {
            if (job.kind == Job::Kind::List) list(job);
            else if (job.kind == Job::Kind::Live) live(job);
            else if (job.kind == Job::Kind::Remove) {
                const auto result = delete_recordings(layout_, job.paths, recycler);
                have_full_=false;
                {
                    std::lock_guard<std::mutex> g(lock_);
                    published_.deleted += result.moved.size();
                    published_.error.clear();
                    for (const auto& e : result.errors) published_.error += (published_.error.empty() ? "" : "\n") + file_name(e.first) + ": " + e.second;
                }
            } else if (job.kind == Job::Kind::Values) {
                const std::string& field = job.paths[0];
                if (fields_) {
                    std::vector<std::pair<Value, std::size_t>> counts;
                    const auto value_hash=[](const Value& v)->std::size_t{
                        if(v.kind==Value::Kind::None)return 0;
                        if(v.kind==Value::Kind::Str)return std::hash<std::string>{}(v.s)^0x9e3779b9;
                        return std::hash<double>{}(v.kind==Value::Kind::Float?v.f:v.kind==Value::Kind::Bool?double(v.b):double(v.i));
                    };
                    std::unordered_map<Value,std::size_t,decltype(value_hash)> positions(0,value_hash);
                    for (const auto& p : last_files_) {
                        const Value v = fields_->field(p, field);
                        const auto found=positions.emplace(v,counts.size());
                        if(found.second)counts.emplace_back(v,1);else ++counts[found.first->second].second;
                    }
                    for (const auto& f : last_filters_.fields) if (f.field == field) for (const auto& v : f.values) if (std::none_of(counts.begin(), counts.end(), [&](const auto& e) { return e.first == v; })) counts.emplace_back(v, 0);
                    auto blank = [](const Value& v) { return v.kind == Value::Kind::None || (v.kind == Value::Kind::Str && v.s.empty()); };
                    ValueTexts texts;
                    { std::lock_guard<std::mutex> g(lock_); texts = texts_; }
                    std::stable_sort(counts.begin(), counts.end(), [&](const auto& a, const auto& b) {
                        if (blank(a.first) != blank(b.first)) return !blank(a.first);
                        if (blank(a.first)) return false;
                        const bool na = a.first.kind != Value::Kind::Str, nb = b.first.kind != Value::Kind::Str;
                        if (na && nb) { const double x = a.first.kind == Value::Kind::Float ? a.first.f : a.first.kind == Value::Kind::Bool ? (a.first.b ? 1 : 0) : static_cast<double>(a.first.i), y = b.first.kind == Value::Kind::Float ? b.first.f : b.first.kind == Value::Kind::Bool ? (b.first.b ? 1 : 0) : static_cast<double>(b.first.i); return x < y; }
                        if (na != nb) return na;
                        return field == "csm" ? fval_text(field, a.first, texts) < fval_text(field, b.first, texts) : a.first.s < b.first.s;
                    });
                    std::vector<ValueCount> out;
                    for (const auto& [v, n] : counts) {
                        std::string label = fval_text(field, v, texts);
                        if (field == "csm" && v.kind == Value::Kind::Str) {
                            const auto alias = alias_.find(v.s);
                            if (alias != alias_.end() && !alias->second.empty()) label = alias->second + "  (" + label + ")";
                        }
                        if (field == "freq" && v.kind == Value::Kind::Int && v.i) label += "  " + frequency_label(v.i, *fields_);   // the channel beside the frequency
                        out.push_back({v, label, n});
                    }
                    std::lock_guard<std::mutex> g(lock_);
                    values_[field] = std::move(out);
                }
            }
        } catch (const std::exception& e) {
            std::lock_guard<std::mutex> g(lock_);
            published_.error = e.what();
            published_.busy = false;
        }
    }
}

void RecordingBrowser::list(const Job& job) {
    const std::uint64_t gen = job.generation;
    const Query& q = job.query;
    if(!job.refresh&&have_full_&&fields_){
        std::vector<std::string> files;files.reserve(known_raw_.size());
        for(const auto& entry:known_raw_)files.push_back(entry.path);
        last_query_=q;
        publish(gen,true,"",0,files.size());
        build(gen,q,std::move(files),false);
        return;
    }
    publish(gen, true, "録音フォルダを確認中…", 0, 0);
    auto raw = list_files(layout_.raw, ".t98raw");
    if (!current(gen)) return;
    std::sort(raw.begin(), raw.end(), [](const FileEntry& a, const FileEntry& b) { return file_name(a.path) > file_name(b.path); });   // newest first
    std::vector<std::string> files;
    std::set<std::string, std::greater<std::string>> days;
    for (const auto& f : raw) { files.push_back(f.path); const std::string d = name_date(f.path); if (!d.empty()) days.insert(d); }
    {
        std::lock_guard<std::mutex> g(lock_);
        published_.dates.assign(days.begin(), days.end());
    }
    alias_ = load_csm_alias(data_dir_);
    user_alias_ = load_user_alias(data_dir_);
    if (!levels_) levels_ = std::make_unique<ReceptionLevels>(data_dir_);
    else levels_->refresh();
    if (!fields_) fields_ = std::make_unique<RecordingFields>(layout_, alias_, load_manual_keys_full(data_dir_), "", [this](const std::string& p) { return levels_->level_db(p); });
    else fields_->update_tables(alias_, load_manual_keys_full(data_dir_));
    known_edu_=list_files(layout_.edu,".jsonl");
    fields_->refresh_recordings(raw,known_edu_);
    // Keep the last candidates visible until each refreshed list is ready. Emptying
    // them here collapses the UI content and clamps its scroll position to zero.
    { std::lock_guard<std::mutex> g(lock_); texts_ = {user_alias_, load_maker_codes(data_dir_)}; }
    row_cache_.clear();
    known_raw_ = raw;
    last_query_ = q;
    build(gen, q, std::move(files), false);
    have_full_ = true;
    refresh_info();
}

// the live update: the recordings of the shown day are listed again (one folder) and only what changed is read again; the rows are published quietly
void RecordingBrowser::live(const Job& job) {
    const std::uint64_t gen = job.generation;
    if (!current(gen) || !have_full_ || !fields_ || last_query_.date.size() != 8) return;
    const std::string day = last_query_.date;
    const std::string folder = (std::filesystem::path(P(layout_.raw)) / (day.substr(0, 4) + "-" + day.substr(4, 2) + "-" + day.substr(6, 2))).u8string();
    const std::string folder_name = day.substr(0, 4) + "-" + day.substr(4, 2) + "-" + day.substr(6, 2);
    const auto in_day_folder = [&](const std::string& path) { return std::filesystem::path(P(path)).parent_path().filename() == std::filesystem::path(P(folder_name)); };   // the old flat layout is not looked at here
    const auto now_entries = list_files(folder, ".t98raw");
    std::map<std::string, std::pair<std::int64_t, std::int64_t>> known;
    for (const auto& f : known_raw_) if (name_date(f.path) == day && in_day_folder(f.path)) known[f.path] = {f.size, f.mtime_ns};
    std::vector<std::string> changed;
    for (const auto& f : now_entries) {
        const auto it = known.find(f.path);
        if (it == known.end() || it->second.first != f.size || it->second.second != f.mtime_ns) changed.push_back(f.path);
    }
    const bool removed = known.size() + std::count_if(changed.begin(), changed.end(), [&](const std::string& p) { return known.find(p) == known.end(); }) != now_entries.size();
    const auto edu_folder=(std::filesystem::path(P(layout_.edu))/P(folder_name)).u8string();
    const auto edu_now=list_files(edu_folder,".jsonl");
    std::map<std::string,std::pair<std::int64_t,std::int64_t>> previous_edu,current_edu;
    for(const auto& f:known_edu_)if(name_date(f.path)==day&&in_day_folder(f.path))previous_edu[f.path]={f.size,f.mtime_ns};
    std::set<std::string> changed_edu;
    for(const auto& f:edu_now){
        current_edu[f.path]={f.size,f.mtime_ns};
        const auto old=previous_edu.find(f.path);
        if(old==previous_edu.end()||old->second!=current_edu[f.path])changed_edu.insert(recording_base(f.path));
    }
    for(const auto& entry:previous_edu)if(!current_edu.count(entry.first))changed_edu.insert(recording_base(entry.first));
    if (changed.empty() && !removed && changed_edu.empty()) return;
   // nothing happened: nothing is published
    if (!current(gen)) return;
    known_raw_.erase(std::remove_if(known_raw_.begin(), known_raw_.end(), [&](const FileEntry& f) { return name_date(f.path) == day && in_day_folder(f.path); }), known_raw_.end());
    known_raw_.insert(known_raw_.end(), now_entries.begin(), now_entries.end());
    std::sort(known_raw_.begin(), known_raw_.end(), [](const FileEntry& a, const FileEntry& b) { return file_name(a.path) > file_name(b.path); });
    if(!changed_edu.empty()){
        known_edu_.erase(std::remove_if(known_edu_.begin(),known_edu_.end(),[&](const FileEntry& f){return name_date(f.path)==day&&in_day_folder(f.path);}),known_edu_.end());
        known_edu_.insert(known_edu_.end(),edu_now.begin(),edu_now.end());
        for(const auto& f:known_raw_)if(name_date(f.path)==day&&changed_edu.count(recording_base(f.path))){fields_->forget(f.path);row_cache_.erase(f.path);}
    }
    levels_->refresh();
    fields_->refresh_recordings(known_raw_,known_edu_);
    for (const auto& p : changed) {fields_->forget(p);row_cache_.erase(p);}
    std::vector<std::string> files;
    for (const auto& f : known_raw_) files.push_back(f.path);
    build(gen, last_query_, std::move(files), true);
    refresh_info();
}

void RecordingBrowser::build(std::uint64_t gen, const Query& q, std::vector<std::string> files, bool quiet) {
    RecordingFields& fields = *fields_;
    ReceptionLevels& levels = *levels_;
    RowModel model(fields, levels, alias_, user_alias_);
    const auto progress = [&](bool busy, const std::string& stage, std::size_t done, std::size_t total, std::shared_ptr<const std::vector<Row>> rows = nullptr) { if (!quiet || !busy) publish(gen, busy, stage, done, total, rows); };

    // the filters: the date (by the name, before anything is read), the other conditions, the CRC range
    Filters filters = q.filters;
    if (!q.date.empty()) {
        std::vector<std::string> kept;
        for (auto& p : files) if (name_date(p) == q.date) kept.push_back(std::move(p));
        files = std::move(kept);
    }
    const bool conditions = !filters.fields.empty() || filters.time || filters.tod || filters.duration || filters.level || filters.loss || filters.gap;
    if (conditions || q.hide_low) {
        std::vector<std::string> kept;
        std::size_t i = 0;
        auto last = std::chrono::steady_clock::now();
        for (const auto& p : files) {
            if (!current(gen)) return;
            if (std::chrono::steady_clock::now() - last > std::chrono::milliseconds(150)) { last = std::chrono::steady_clock::now(); progress(true, "絞り込み中…", i, files.size()); }
            ++i;
            if (conditions && !passes_filters(p, filters, fields)) continue;
            if (q.hide_low) {
                const auto pct = model.crc_pct(p);
                if (!pct) { if (!q.keep_unknown) continue; }
                else if (*pct < q.crc_min || *pct > q.crc_max) continue;
            }
            kept.push_back(p);
        }
        files = std::move(kept);
    }
    if (!current(gen)) return;
    progress(true, "並べ替え中…", 0, files.size());
    files = model.sort_files(files, q.sort_column, q.descending);
    if (!current(gen)) return;
    last_files_ = files;
    last_filters_ = filters;
    if (!q.date.empty()) { FieldFilter d; d.field = "date"; d.mode = "inc"; d.values = {Value::text(q.date)}; last_filters_.fields.insert(last_filters_.fields.begin(), d); }

    // the rows from the names at once, then the columns that need the headers and the edu files
    auto rows = std::make_shared<std::vector<Row>>();
    rows->reserve(files.size());
    bool complete=true;
    for(const auto& p:files){
        if(!current(gen))return;
        const auto cached=row_cache_.find(p);
        if(cached!=row_cache_.end())rows->push_back(cached->second);
        else {complete=false;rows->push_back({p,recording_row(p,fields.duration(p),fields),""});}
    }
    if(complete){fields.flush_index();progress(false,"",files.size(),files.size(),rows);return;}
    if(!quiet)progress(true, "詳細を読み込み中…", 0, files.size(), std::make_shared<std::vector<Row>>(*rows));
    auto last = std::chrono::steady_clock::now();
    for (std::size_t i = 0; i < files.size(); ++i) {
        if (!current(gen)) return;
        if(row_cache_.count(files[i]))continue;
        const RowDetails d = model.details(files[i]);
        Row& row = (*rows)[i];
        row.color = d.color;
        row.cells[4] = d.csm; row.cells[5] = d.uc; row.cells[6] = d.secret; row.cells[7] = d.crc; row.cells[8] = d.loss; row.cells[9] = d.gap; row.cells[10] = d.level;
        if (d.ch) row.cells[1] = *d.ch;
        if (d.freq) row.cells[2] = *d.freq;
        if(row_cache_.size()<100000)row_cache_.insert_or_assign(files[i],row);
        const auto now = std::chrono::steady_clock::now();
        if (!quiet && now - last > std::chrono::milliseconds(250)) {   // republish a copy so the window never reads rows being written
            last = now;
            progress(true, "詳細を読み込み中…", i + 1, files.size(), std::make_shared<std::vector<Row>>(*rows));
        }
    }
    fields.flush_index();
    progress(false,"",files.size(),files.size(),rows);
}

}  // namespace keytool
}  // namespace t98
