/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "replay.hpp"
#include <algorithm>
#include <cmath>
#include <cstring>
#include <fstream>
#include <set>
#include <stdexcept>

namespace t98 {
namespace {
template<class T> T read(const std::vector<uint8_t>& bytes, size_t& at) {
    if (at > bytes.size() || sizeof(T) > bytes.size() - at) throw std::runtime_error("Truncated replay");
    T value; std::memcpy(&value, bytes.data() + at, sizeof(T)); at += sizeof(T); return value;
}
std::string text(const std::vector<uint8_t>& bytes, size_t& at, size_t size) {
    if (at > bytes.size() || size > bytes.size() - at) throw std::runtime_error("Truncated replay label");
    const char* p = reinterpret_cast<const char*>(bytes.data() + at);
    const char* end = static_cast<const char*>(std::memchr(p, 0, size));
    if (!end) throw std::runtime_error("Unterminated replay label");
    std::string result(p, end);
    for(size_t i=0;i<result.size();) {
        unsigned c=static_cast<unsigned char>(result[i++]), value=0, trailing=0, minimum=0;
        if(c<0x80)continue;
        if(c>=0xc2&&c<=0xdf){value=c&31;trailing=1;minimum=0x80;}
        else if(c>=0xe0&&c<=0xef){value=c&15;trailing=2;minimum=0x800;}
        else if(c>=0xf0&&c<=0xf4){value=c&7;trailing=3;minimum=0x10000;}
        else throw std::runtime_error("Invalid UTF-8 replay label");
        if(i+trailing>result.size())throw std::runtime_error("Invalid UTF-8 replay label");
        while(trailing--){unsigned b=static_cast<unsigned char>(result[i++]);if((b&0xc0)!=0x80)throw std::runtime_error("Invalid UTF-8 replay label");value=(value<<6)|(b&63);}
        if(value<minimum||value>0x10ffff||(value>=0xd800&&value<=0xdfff))throw std::runtime_error("Invalid UTF-8 replay label");
    }
    at += size; return result;
}
}

Replay::Replay(const std::filesystem::path& path) {
    const auto size = std::filesystem::file_size(path);
    if (size < 40 || size > 256ull * 1024 * 1024) throw std::runtime_error("Replay size outside bounds");
    bytes_.resize(static_cast<size_t>(size));
    std::ifstream input(path, std::ios::binary);
    if (!input.read(reinterpret_cast<char*>(bytes_.data()), static_cast<std::streamsize>(size)))
        throw std::runtime_error("Cannot read replay");
    parse();
}
Replay::Replay(std::vector<uint8_t> bytes):bytes_(std::move(bytes)) { parse(); }
void Replay::parse() {
    const auto size=bytes_.size();
    if(size<40||size>256ull*1024*1024)throw std::runtime_error("Replay size outside bounds");
    if (std::memcmp(bytes_.data(), "T98UI001", 8)) throw std::runtime_error("Replay magic mismatch");
    size_t at = 8;
    const auto version = read<uint16_t>(bytes_, at), count = read<uint16_t>(bytes_, at);
    version_=version;
    bins_ = read<uint32_t>(bytes_, at);
    const auto frames = read<uint32_t>(bytes_, at), reserved = read<uint32_t>(bytes_, at);
    center_ = read<double>(bytes_, at); rate_ = read<double>(bytes_, at);
    if (version < 1 || version > 3 || reserved || count < 1 || count > 512 || bins_ < 16 || bins_ > 65536 || !frames
        || !std::isfinite(center_) || center_ <= 0 || !std::isfinite(rate_) || rate_ <= 0)
        throw std::runtime_error("Replay header invalid");
    // Version 3 widens the group label to 32 bytes; versions 2 and 3 carry the 1033-byte details.
    const size_t group_bytes = version >= 3 ? 32 : 8;
    const uint64_t stride = 8ull + count * (28ull+(version>=2?1033ull:0ull)) + bins_ * 4ull;
    if (40ull + count * (12ull + group_bytes) + frames * stride != size) throw std::runtime_error("Replay length mismatch");
    std::set<uint16_t> slots;
    for (unsigned i = 0; i < count; ++i) {
        Channel c; c.slot = read<uint16_t>(bytes_, at); c.number = read<uint16_t>(bytes_, at);
        c.group = text(bytes_, at, group_bytes); c.frequency = read<double>(bytes_, at);
        if (!c.slot || !c.number || !std::isfinite(c.frequency) || c.frequency <= 0 || !slots.insert(c.slot).second)
            throw std::runtime_error("Replay channel invalid");
        channels_.push_back(std::move(c));
    }
    double previous = -1;
    for (uint32_t i = 0; i < frames; ++i) {
        offsets_.push_back(at);
        auto value = frame(i); // Validate the complete file before display/allocation on GPU.
        if (!std::isfinite(value.seconds) || value.seconds < 0 || value.seconds <= previous)
            throw std::runtime_error("Replay times invalid");
        previous = value.seconds;
        at += static_cast<size_t>(stride);
    }
}

double Replay::time(size_t index) const {
    size_t at = offsets_.at(index); return read<double>(bytes_, at);
}

Frame Replay::frame(size_t index) const {
    size_t at = offsets_.at(index);
    Frame result; result.seconds = read<double>(bytes_, at); result.cells.reserve(channels_.size());
    for (size_t i = 0; i < channels_.size(); ++i) {
        auto rx = read<uint8_t>(bytes_, at), playing = read<uint8_t>(bytes_, at);
        Cell c; c.receiving = rx != 0; c.playing = playing != 0;
        c.mode = read<uint8_t>(bytes_, at); c.flags = read<uint8_t>(bytes_, at);
        c.crc = read<float>(bytes_, at); c.user = read<uint16_t>(bytes_, at); c.maker = read<uint16_t>(bytes_, at);
        c.csm = text(bytes_, at, 16);
        if (rx > 1 || playing > 1 || c.mode > (version_==1?Muted:Excluded) || c.flags > 1 || !std::isfinite(c.crc)
            || !(c.crc == -1 || (c.crc >= 0 && c.crc <= 100))) throw std::runtime_error("Replay cell invalid");
        if(version_>=2) {
            const auto present=read<uint8_t>(bytes_,at);c.has_details=present!=0;c.age=read<double>(bytes_,at);
            c.protocol=text(bytes_,at,256);c.audio=text(bytes_,at,256);c.secret=text(bytes_,at,256);c.sacch=text(bytes_,at,256);
            if(present>1||!std::isfinite(c.age)||c.age<0||(!present&&(c.age!=0||!c.protocol.empty()||!c.audio.empty()||!c.secret.empty()||!c.sacch.empty())))
                throw std::runtime_error("Replay details invalid");
        }
        result.cells.push_back(std::move(c));
    }
    result.spectrum.reserve(bins_);
    for (uint32_t i = 0; i < bins_; ++i) {
        float value = read<float>(bytes_, at);
        if (!std::isfinite(value)) throw std::runtime_error("Replay spectrum invalid");
        result.spectrum.push_back(value);
    }
    return result;
}

uint32_t accent(const Cell& cell) {
    // RGBA, byte order matching ImGui/DXGI R8G8B8A8.
    if (!cell.receiving) return 0xff36526b;
    if (cell.crc < 0) return 0xff1f9aff;
    return cell.crc >= 80 ? 0xff88ff39 : cell.crc >= 50 ? 0xff4de1ff : 0xff5533ff;
}

CardAppearance card_appearance(const Cell& c) {
    const bool sound=!(c.receiving&&(c.mode==Unknown||c.mode==Dqpsk))&&(c.playing||(c.receiving&&c.mode==Voice));
    const char* badge=sound?"SOUND ONLY":!c.receiving?"CLOSE":c.mode==Data?"DATA ONLY":c.mode==Control?"CONTROL ONLY":"OPEN";
    unsigned layout=!c.receiving?(sound?8:0):sound?2:c.mode==Data?3:c.mode==Control?4:1;
    return {badge,layout,accent(c),c.receiving,c.receiving};
}

void CardTracker::reset(){active.clear();previous.clear();recent.clear();slots.clear();}
bool CardTracker::ended(int index) const {
    return recent.count(index)&&std::find(active.begin(),active.end(),index)==active.end();
}
int CardTracker::recent_count() const {int n=0;for(const auto& item:recent)n+=ended(item.first)?1:0;return n;}
void CardTracker::update(const std::vector<Cell>& cells,double now) {
    if(previous.size()!=cells.size())reset();
    std::vector<int> next;
    for(size_t i=0;i<cells.size();++i)if(cells[i].receiving)next.push_back(static_cast<int>(i));
    // MainWindow._refresh_from_state: a channel that stops receiving stays for recent_seconds.
    for(int i:active)if(std::find(next.begin(),next.end(),i)==next.end())recent[i]={now+recent_seconds,previous[i]};
    for(int i:next)recent.erase(i);
    for(auto it=recent.begin();it!=recent.end();)it=it->second.first<=now?recent.erase(it):std::next(it);
    active=next;previous=cells;
    std::set<int> visible(active.begin(),active.end());for(const auto& item:recent)visible.insert(item.first);
    place(visible);
}
void CardTracker::place(const std::set<int>& visible) {
    for(auto it=slots.begin();it!=slots.end();)it=visible.count(it->first)?std::next(it):slots.erase(it);
    std::set<int> taken;for(const auto& item:slots)taken.insert(item.second);
    int free=0;for(int i:visible)if(!slots.count(i)){while(taken.count(free))++free;slots[i]=free;taken.insert(free);}
}

CardGrid card_grid(int width) {
    const int per=std::max(1,(width-101+4)/203);
    return {per,std::max(0,(width-(per*203-4+101))/2)};
}
} // namespace t98
