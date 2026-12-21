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
#include "detail_index.hpp"
#include <windows.h>
#include <filesystem>
#include <unordered_set>
namespace t98::keytool {
namespace fs=std::filesystem;
std::optional<DetailStamp> detail_stamp(const std::string& path){
    WIN32_FILE_ATTRIBUTE_DATA d{};if(!GetFileAttributesExW(fs::u8path(path).c_str(),GetFileExInfoStandard,&d)||d.dwFileAttributes&FILE_ATTRIBUTE_DIRECTORY)return {};
    const uint64_t ticks=(uint64_t(d.ftLastWriteTime.dwHighDateTime)<<32)|d.ftLastWriteTime.dwLowDateTime;
    return DetailStamp{static_cast<int64_t>((uint64_t(d.nFileSizeHigh)<<32)|d.nFileSizeLow),static_cast<int64_t>((ticks-116444736000000000ULL)*100ULL)};
}
namespace {
struct sqlite3;struct sqlite3_stmt;
std::string identity(const std::string& path){return fs::absolute(fs::u8path(path)).lexically_normal().u8string();}
}
struct DetailIndex::Impl {
    HMODULE module=nullptr;sqlite3* db=nullptr;bool transaction=false;unsigned pending=0;
    int (*open)(const char*,sqlite3**,int,const char*);int (*close)(sqlite3*);
    int (*exec)(sqlite3*,const char*,void*,void*,char**);int (*timeout)(sqlite3*,int);
    int (*prepare)(sqlite3*,const char*,int,sqlite3_stmt**,const char**);int (*finalize)(sqlite3_stmt*);int (*step)(sqlite3_stmt*);
    int (*text)(sqlite3_stmt*,int,const char*,int,void(*)(void*));int (*integer)(sqlite3_stmt*,int,int64_t);
    const unsigned char* (*column)(sqlite3_stmt*,int);int64_t (*number)(sqlite3_stmt*,int);
    bool run(const char* sql){return db&&exec(db,sql,nullptr,nullptr,nullptr)==0;}
    bool begin(){if(transaction)return true;if(!run("BEGIN IMMEDIATE"))return false;transaction=true;return true;}
    void flush(){if(transaction){if(!run("COMMIT"))run("ROLLBACK");transaction=false;pending=0;}}
    void bind(sqlite3_stmt* s,int i,const std::string& v){text(s,i,v.c_str(),static_cast<int>(v.size()),reinterpret_cast<void(*)(void*)>(intptr_t(-1)));}
    ~Impl(){flush();if(db)close(db);if(module)FreeLibrary(module);}
};
DetailIndex::DetailIndex(const std::string& data):impl_(std::make_unique<Impl>()){
    auto& p=*impl_;std::error_code ec;if(!fs::is_directory(fs::u8path(data),ec))return;
    p.module=LoadLibraryExW(L"winsqlite3.dll",nullptr,LOAD_LIBRARY_SEARCH_SYSTEM32);if(!p.module)return;
#define LOAD(member,name) p.member=reinterpret_cast<decltype(p.member)>(GetProcAddress(p.module,name));if(!p.member)return
    LOAD(open,"sqlite3_open_v2");LOAD(close,"sqlite3_close");LOAD(exec,"sqlite3_exec");LOAD(timeout,"sqlite3_busy_timeout");
    LOAD(prepare,"sqlite3_prepare_v2");LOAD(finalize,"sqlite3_finalize");LOAD(step,"sqlite3_step");
    LOAD(text,"sqlite3_bind_text");LOAD(integer,"sqlite3_bind_int64");LOAD(column,"sqlite3_column_text");LOAD(number,"sqlite3_column_int64");
#undef LOAD
    const auto file=(fs::u8path(data)/"recording_details.sqlite3").u8string();
    if(p.open(file.c_str(),&p.db,2|4|0x10000,nullptr)!=0){if(p.db)p.close(p.db);p.db=nullptr;return;}
    p.timeout(p.db,25);
    // WAL permits the detail worker to read while the list worker fills the index.
    p.run("PRAGMA journal_mode=WAL");p.run("PRAGMA synchronous=NORMAL");
    if(!p.run("CREATE TABLE IF NOT EXISTS detail_v1(kind INTEGER NOT NULL,path TEXT NOT NULL,size INTEGER NOT NULL,mtime INTEGER NOT NULL,value TEXT NOT NULL,PRIMARY KEY(kind,path)) WITHOUT ROWID")){
        p.close(p.db);p.db=nullptr;
    }
}
DetailIndex::~DetailIndex()=default;
bool DetailIndex::enabled()const{return impl_->db!=nullptr;}
void DetailIndex::flush(){impl_->flush();}
std::optional<std::string> DetailIndex::get(int kind,const std::string& path,const DetailStamp& stamp){
    auto& p=*impl_;sqlite3_stmt* s=nullptr;std::optional<std::string> out;
    if(p.db&&p.prepare(p.db,"SELECT value FROM detail_v1 WHERE kind=? AND path=? AND size=? AND mtime=?",-1,&s,nullptr)==0){
        p.integer(s,1,kind);p.bind(s,2,identity(path));p.integer(s,3,stamp.size);p.integer(s,4,stamp.mtime);
        if(p.step(s)==100){const auto* v=p.column(s,0);if(v)out=reinterpret_cast<const char*>(v);}
    }
    if(s)p.finalize(s);if(out)++hits;else ++misses;return out;
}
void DetailIndex::put(int kind,const std::string& path,const DetailStamp& stamp,const std::string& value){
    auto& p=*impl_;if(!p.db||!p.begin())return;sqlite3_stmt* s=nullptr;
    if(p.prepare(p.db,"INSERT OR REPLACE INTO detail_v1(kind,path,size,mtime,value) VALUES(?,?,?,?,?)",-1,&s,nullptr)==0){
        p.integer(s,1,kind);p.bind(s,2,identity(path));p.integer(s,3,stamp.size);p.integer(s,4,stamp.mtime);p.bind(s,5,value);
        if(p.step(s)==101){++writes;++p.pending;}
    }
    if(s)p.finalize(s);if(p.pending>=128)p.flush();
}
void DetailIndex::prune(const std::vector<FileEntry>& raw,const std::vector<FileEntry>& edu){
    auto& p=*impl_;if(!p.db)return;
    std::unordered_set<std::string> raws,edus;for(const auto& f:raw)raws.insert(identity(f.path));for(const auto& f:edu)edus.insert(identity(f.path));
    sqlite3_stmt* s=nullptr;std::vector<std::pair<int64_t,std::string>> stale;
    if(p.prepare(p.db,"SELECT kind,path FROM detail_v1",-1,&s,nullptr)==0){while(p.step(s)==100){auto kind=p.number(s,0);const auto* path=p.column(s,1);
        if(path){std::string v=reinterpret_cast<const char*>(path);if(!(kind==0?raws:edus).count(v))stale.emplace_back(kind,std::move(v));}}}
    if(s)p.finalize(s);
    if(stale.empty()||!p.begin())return;
    for(const auto& row:stale){s=nullptr;if(p.prepare(p.db,"DELETE FROM detail_v1 WHERE kind=? AND path=?",-1,&s,nullptr)==0){p.integer(s,1,row.first);p.bind(s,2,row.second);p.step(s);}if(s)p.finalize(s);}
    p.flush();
}
}
