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
#pragma once
#include <cstdint>
#include <memory>
#include <optional>
#include <string>
#include <vector>
#include "recording_files.hpp"
namespace t98::keytool {
struct DetailStamp {
    int64_t size=0,mtime=0;
    bool operator==(const DetailStamp& b)const{return size==b.size&&mtime==b.mtime;}
};
std::optional<DetailStamp> detail_stamp(const std::string& path);
// Derived data only. SQLite/DLL/read/write failures fall back to source files.
class DetailIndex {
public:
    explicit DetailIndex(const std::string& data);
    ~DetailIndex();
    std::optional<std::string> get(int kind,const std::string& path,const DetailStamp& stamp);
    void put(int kind,const std::string& path,const DetailStamp& stamp,const std::string& value);
    void prune(const std::vector<FileEntry>& raw,const std::vector<FileEntry>& edu);
    void flush();
    bool enabled()const;
    uint64_t hits=0,misses=0,writes=0;
private:
    struct Impl;std::unique_ptr<Impl> impl_;
};
}
