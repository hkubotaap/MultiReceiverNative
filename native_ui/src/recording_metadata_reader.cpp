/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "recording_metadata_reader.hpp"
#include <json.hpp>
#include <algorithm>
#include <array>
#include <charconv>
#include <cstring>
#include <exception>
#include <fstream>
#include <stdexcept>
#include <vector>

namespace t98 {
namespace {
using Json=nlohmann::json;
using Path=std::filesystem::path;
std::uint32_t read32(const unsigned char* p){return p[0]|std::uint32_t(p[1])<<8|std::uint32_t(p[2])<<16|std::uint32_t(p[3])<<24;}
void store32(unsigned char* p,std::uint32_t n){for(unsigned i=0;i<4;++i)p[i]=static_cast<unsigned char>(n>>(8*i));}
unsigned raw_count(const Path& path){
    std::ifstream file(path,std::ios::binary);std::array<unsigned char,52> h{};
    file.read(reinterpret_cast<char*>(h.data()),32);
    if(file.gcount()!=32||std::memcmp(h.data(),"T98RAW0",7)||h[7]<'1'||h[7]>'3'
        ||read32(h.data()+24)!=4||read32(h.data()+28)!=9)throw std::runtime_error("Unsupported recording header");
    const unsigned header=h[7]=='1'?32:h[7]=='2'?48:52;
    if(header>32){file.read(reinterpret_cast<char*>(h.data()+32),header-32);if(unsigned(file.gcount())!=header-32)throw std::runtime_error("Truncated recording header");}
    if(header==52&&h[49])throw std::runtime_error("This recording is not AMBE+2");
    auto size=std::filesystem::file_size(path);
    if(size<=header||(size-header)%36||(size-header)/36>10000000)throw std::runtime_error("Invalid recording size");
    return unsigned((size-header)/36);
}
unsigned number(const Json& object,const char* key,unsigned default_value,unsigned maximum){
    if(!object.contains(key)||(std::strcmp(key,"missed")==0&&object.at(key).is_null()))return default_value;
    const auto& value=object.at(key);
    if(!value.is_number_integer()||value.is_boolean())throw std::runtime_error("Invalid recorded frame number");
    auto n=value.get<std::int64_t>();if(n<0||n>maximum)throw std::runtime_error("Recorded frame number out of range");return unsigned(n);
}
std::vector<unsigned char> soft_codeword(const Json& row){
    if(!row.contains("soft_fec")||!row["soft_fec"].is_object())return {};
    try{
        const auto& s=row.at("soft_fec");const auto& e=s.at("errors");
        if(!e.is_array()||e.size()!=4)return {};
        for(const auto& pair:e){if(!pair.is_array()||pair.size()!=2)return {};for(const auto& n:pair)if(!n.is_number_integer())return {};}
        const auto& text=s.at("blocks").get_ref<const std::string&>();std::string compact;compact.reserve(72);
        for(char ch:text)if(ch!=' '&&ch!='\n'&&ch!='\r'&&ch!='\t')compact+=ch;
        if(compact.size()!=72)return {};
        std::vector<unsigned char> result(36);
        for(unsigned i=0;i<36;++i){unsigned value=0;auto parsed=std::from_chars(compact.data()+i*2,compact.data()+i*2+2,value,16);
            if(parsed.ec!=std::errc()||parsed.ptr!=compact.data()+i*2+2)return {};result[i]=static_cast<unsigned char>(value);}
        return result;
    }catch(const Json::exception&){return {};}
}
} // namespace

MetadataSummary write_recording_metadata(const Path& raw,const Path& edu,const Path& map,
    const Path& output,const std::atomic<bool>& cancel){
    MetadataSummary summary;summary.count=raw_count(raw);
    using Record=std::array<unsigned char,44>;
    std::vector<Record> records;
    records.reserve(std::min(summary.count,4096u));
    std::ifstream input(edu);std::string line;
    std::uint64_t seen=0,filled=0;
    std::exception_ptr invalid;
    const Json empty=Json::object();
    while(std::getline(input,line)){
        if(cancel)throw std::runtime_error("Cancelled");
        if(line.size()>=3&&line.compare(0,3,"\xef\xbb\xbf")==0)line.erase(0,3);
        auto row=Json::parse(line,nullptr,false);
        if(!row.is_object()||!row.contains("type")||row["type"]!="frame"||!row.contains("F")||row["F"]!=1)continue;
        ++seen;
        // Retain the compact wire record only, never the JSON object tree.
        if(row.contains("soft_fec")&&!row["soft_fec"].is_null()&&!row["soft_fec"].empty())summary.available|=1;
        if(row.value("recovered",false))summary.available|=2;
        const auto& sacch=row.contains("sacch")?row["sacch"]:empty;
        if((row.contains("missed")&&!row["missed"].is_null()&&row["missed"]!=0)
            ||(sacch.is_object()&&!sacch.value("crcOK",true)))summary.available|=4;
        if(seen>summary.count)continue;
        Record record{};
        try{
            const auto& rich=row.contains("rich")&&!row["rich"].is_null()?row["rich"]:empty;
            const auto missed=number(row,"missed",0,10000),mode=number(rich,"M",3,7);
            auto soft=soft_codeword(row);
            const unsigned flags=(rich.value("parityOK",true)?1:0)|(soft.empty()?0:2)|(row.value("recovered",false)?4:0);
            store32(record.data(),missed);record[4]=static_cast<unsigned char>(flags);record[5]=static_cast<unsigned char>(mode);
            if(!soft.empty())std::copy(soft.begin(),soft.end(),record.begin()+8);
            filled+=std::min(missed,12u)+((flags&4)?1:0);
        }catch(...){if(!invalid)invalid=std::current_exception();}
        records.push_back(record);
    }
    if(input.bad())throw std::runtime_error("Cannot read recording metadata");
    const bool aligned=seen==summary.count;
    if(aligned&&invalid)std::rethrow_exception(invalid);
    summary.upper_bound=summary.count+(aligned?filled+1:0);
    std::ifstream mapping(map,std::ios::binary);std::array<char,144> table{};
    mapping.read(table.data(),144);if(mapping.gcount()!=144||mapping.peek()!=EOF)throw std::runtime_error("Invalid native protocol map");
    std::ofstream out(output,std::ios::binary|std::ios::trunc);
    unsigned char header[12]={'T','9','8','M','E','T','A','1'};store32(header+8,summary.count);
    out.write(reinterpret_cast<const char*>(header),12);out.write(table.data(),144);
    Record fallback{};fallback[4]=1;fallback[5]=3;
    for(unsigned i=0;i<summary.count;++i){
        if(cancel)throw std::runtime_error("Cancelled");
        const auto& record=aligned?records[i]:fallback;
        out.write(reinterpret_cast<const char*>(record.data()),record.size());
    }
    if(!out)throw std::runtime_error("Cannot write recording metadata");
    return summary;
}
} // namespace t98
