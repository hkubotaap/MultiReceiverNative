/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "recording_source.hpp"
#include "recording_metadata_reader.hpp"
#include <windows.h>
#include <bcrypt.h>
#include <json.hpp>
#include <algorithm>
#include <array>
#include <charconv>
#include <chrono>
#include <cstring>
#include <fstream>
#include <iomanip>
#include <sstream>
#include <stdexcept>

namespace t98 {
namespace {
using Json=nlohmann::json;
using Path=std::filesystem::path;
struct Handle {
    HANDLE value=nullptr;
    Handle()=default;
    explicit Handle(HANDLE h):value(h){}
    ~Handle(){reset();}
    Handle(const Handle&)=delete;
    Handle& operator=(const Handle&)=delete;
    void reset(HANDLE h=nullptr){if(value&&value!=INVALID_HANDLE_VALUE)CloseHandle(value);value=h;}
};
struct Temporary {
    Path path;
    Temporary(){
        wchar_t directory[32768],name[32768];
        if(!GetTempPathW(32768,directory)||!GetTempFileNameW(directory,L"t98",0,name))throw std::runtime_error("Cannot create recording metadata file");
        path=name;
    }
    ~Temporary(){std::error_code ec;std::filesystem::remove(path,ec);}
};
std::uint32_t read32(const unsigned char* p){return p[0]|std::uint32_t(p[1])<<8|std::uint32_t(p[2])<<16|std::uint32_t(p[3])<<24;}
void write32(std::ostream& out,std::uint32_t n){char bytes[4];for(unsigned i=0;i<4;++i)bytes[i]=char(n>>(8*i));out.write(bytes,4);}
std::wstring quote(const std::wstring& value){
    std::wstring out=L"\"";unsigned slashes=0;
    for(wchar_t ch:value){
        if(ch==L'\\'){++slashes;continue;}
        out.append(ch==L'"'?slashes*2+1:slashes,L'\\');slashes=0;out+=ch;
    }
    out.append(slashes*2,L'\\');return out+L'"';
}
std::string sha256(const Path& path){
    struct Hash {
        BCRYPT_ALG_HANDLE algorithm=nullptr;BCRYPT_HASH_HANDLE hash=nullptr;
        ~Hash(){if(hash)BCryptDestroyHash(hash);if(algorithm)BCryptCloseAlgorithmProvider(algorithm,0);}
    } h;
    if(BCryptOpenAlgorithmProvider(&h.algorithm,BCRYPT_SHA256_ALGORITHM,nullptr,0)<0
       ||BCryptCreateHash(h.algorithm,&h.hash,nullptr,0,nullptr,0,0)<0)throw std::runtime_error("Cannot initialize artifact hash");
    std::ifstream file(path,std::ios::binary);if(!file)throw std::runtime_error("Missing native recording artifact");
    std::array<unsigned char,65536> buffer{};
    while(file){file.read(reinterpret_cast<char*>(buffer.data()),buffer.size());const auto count=file.gcount();
        if(count&&BCryptHashData(h.hash,buffer.data(),static_cast<ULONG>(count),0)<0)throw std::runtime_error("Cannot hash recording artifact");}
    if(!file.eof())throw std::runtime_error("Cannot read recording artifact");
    std::array<unsigned char,32> digest{};
    if(BCryptFinishHash(h.hash,digest.data(),32,0)<0)throw std::runtime_error("Cannot finish artifact hash");
    std::ostringstream text;for(auto b:digest)text<<std::hex<<std::setfill('0')<<std::setw(2)<<unsigned(b);return text.str();
}
Path asset(const Path& root,const Json& manifest,const char* key){
    Path relative=std::filesystem::u8path(manifest.at(key).get<std::string>());
    if(relative.is_absolute())throw std::runtime_error("Native recording asset must be relative");
    for(const auto& part:relative)if(part==L"..")throw std::runtime_error("Native recording asset escapes distribution");
    return root/relative;
}
class Child {
    Handle reader,process,thread,error,input;
    Temporary log;
    const std::atomic<bool>& cancel;
    std::chrono::steady_clock::time_point progress=std::chrono::steady_clock::now();
public:
    Child(const Path& exe,const std::vector<std::wstring>& args,const std::atomic<bool>& cancelled):cancel(cancelled){
        SECURITY_ATTRIBUTES security{sizeof(security),nullptr,TRUE};HANDLE read=nullptr,write=nullptr;
        if(!CreatePipe(&read,&write,&security,0))throw std::runtime_error("Cannot create recording pipe");
        reader.reset(read);Handle writer(write);SetHandleInformation(read,HANDLE_FLAG_INHERIT,0);
        error.reset(CreateFileW(log.path.c_str(),GENERIC_READ|GENERIC_WRITE,FILE_SHARE_READ,&security,CREATE_ALWAYS,FILE_ATTRIBUTE_TEMPORARY,nullptr));
        input.reset(CreateFileW(L"NUL",GENERIC_READ,FILE_SHARE_READ|FILE_SHARE_WRITE,&security,OPEN_EXISTING,0,nullptr));
        if(error.value==INVALID_HANDLE_VALUE||input.value==INVALID_HANDLE_VALUE)throw std::runtime_error("Cannot open recording process streams");
        STARTUPINFOEXW startup{};startup.StartupInfo.cb=sizeof(startup);
        startup.StartupInfo.dwFlags=STARTF_USESTDHANDLES;startup.StartupInfo.hStdInput=input.value;
        startup.StartupInfo.hStdOutput=writer.value;startup.StartupInfo.hStdError=error.value;
        SIZE_T size=0;InitializeProcThreadAttributeList(nullptr,1,0,&size);
        std::vector<unsigned char> attributes(size);startup.lpAttributeList=reinterpret_cast<LPPROC_THREAD_ATTRIBUTE_LIST>(attributes.data());
        if(!InitializeProcThreadAttributeList(startup.lpAttributeList,1,0,&size))throw std::runtime_error("Cannot initialize recording process handles");
        HANDLE handles[]={input.value,writer.value,error.value};
        bool configured=UpdateProcThreadAttribute(startup.lpAttributeList,0,PROC_THREAD_ATTRIBUTE_HANDLE_LIST,handles,sizeof(handles),nullptr,nullptr)!=FALSE;
        std::wstring command=quote(exe.wstring());for(const auto& arg:args)command+=L" "+quote(arg);
        PROCESS_INFORMATION information{};
        bool created=configured&&CreateProcessW(exe.c_str(),command.data(),nullptr,nullptr,TRUE,CREATE_NO_WINDOW|EXTENDED_STARTUPINFO_PRESENT,
            nullptr,exe.parent_path().c_str(),&startup.StartupInfo,&information);
        DeleteProcThreadAttributeList(startup.lpAttributeList);
        if(!created)throw std::runtime_error("Cannot start C recording renderer");
        process.reset(information.hProcess);thread.reset(information.hThread);
    }
    ~Child(){if(process.value&&WaitForSingleObject(process.value,0)==WAIT_TIMEOUT){TerminateProcess(process.value,1);WaitForSingleObject(process.value,5000);}}
    bool read(void* output,std::size_t size,bool eof_allowed=false){
        auto* bytes=static_cast<unsigned char*>(output);std::size_t done=0;
        while(done<size){
            if(cancel)throw std::runtime_error("Cancelled");
            DWORD available=0;
            if(!PeekNamedPipe(reader.value,nullptr,0,nullptr,&available,nullptr)){
                if(GetLastError()==ERROR_BROKEN_PIPE&&done==0&&eof_allowed)return false;
                throw std::runtime_error("C recording renderer ended early"+error_text());
            }
            if(available){DWORD got=0;DWORD wanted=static_cast<DWORD>(std::min<std::size_t>(available,size-done));
                if(!ReadFile(reader.value,bytes+done,wanted,&got,nullptr)||!got)throw std::runtime_error("Cannot read C recording response");
                done+=got;progress=std::chrono::steady_clock::now();
            }else{if(std::chrono::steady_clock::now()-progress>std::chrono::seconds(15))throw std::runtime_error("C recording renderer timed out");Sleep(2);}
        }
        return true;
    }
    std::string error_text(){
        SetFilePointer(error.value,0,nullptr,FILE_BEGIN);char text[1025]{};DWORD count=0;ReadFile(error.value,text,1024,&count,nullptr);
        return count?std::string(": ")+std::string(text,count):std::string();
    }
    void finish(){
        if(WaitForSingleObject(process.value,5000)!=WAIT_OBJECT_0)throw std::runtime_error("C recording renderer did not exit");
        DWORD status=1;GetExitCodeProcess(process.value,&status);if(status)throw std::runtime_error("C recording renderer failed"+error_text());
    }
};
} // namespace

std::uint32_t recording_key(const std::string& text){
    auto dash=text.find('-');unsigned series=0,code=0;
    auto parse=[](const char* first,const char* last,unsigned maximum){unsigned value=0;auto r=std::from_chars(first,last,value);
        if(first==last||r.ec!=std::errc()||r.ptr!=last||value>maximum)throw std::runtime_error("Key must be 0..32767 or series-code");return value;};
    if(dash!=std::string::npos){series=parse(text.data(),text.data()+dash,15);code=parse(text.data()+dash+1,text.data()+text.size(),32767);}
    else code=parse(text.data(),text.data()+text.size(),32767);
    return code?(series<<15)|code:0;
}

std::vector<Path> recording_files(const Path& data){
    std::vector<Path> files;std::error_code error;
    auto folder=data/L"raw";
    if(!std::filesystem::is_directory(folder,error))return files;
    for(std::filesystem::recursive_directory_iterator it(folder,std::filesystem::directory_options::skip_permission_denied,error),end;it!=end;it.increment(error)){
        if(error){error.clear();continue;}
        if(it->is_regular_file(error)&&it->path().extension()==L".t98raw")files.push_back(it->path());
    }
    std::sort(files.begin(),files.end(),std::greater<Path>());return files;
}

std::vector<std::int16_t> recording_pcm(const Path& distribution,const Path& data,const Path& raw,const RecordingOptions& options,const std::atomic<bool>& cancelled){
    std::ifstream manifest_file(distribution/L"vocoders/ambe_ai/koeori_native.json");Json manifest;manifest_file>>manifest;
    if(manifest.at("version")!=1)throw std::runtime_error("Unsupported native recording manifest");
    for(auto it=manifest.at("sha256").begin();it!=manifest.at("sha256").end();++it){
        if(cancelled)throw std::runtime_error("Cancelled");
        Json path={{"file",it.key()}};
        if(sha256(asset(distribution,path,"file"))!=it.value().get<std::string>())throw std::runtime_error("Native recording artifact hash mismatch");
    }
    Temporary snapshot;
    auto relative=raw.lexically_relative(data/L"raw");
    if(relative.empty())throw std::runtime_error("Recording is outside the raw library");
    for(const auto& part:relative)if(part==L"..")throw std::runtime_error("Recording is outside the raw library");
    auto edu=data/L"edu"/relative;edu.replace_extension(L".jsonl");
    write_recording_metadata(raw,edu,asset(distribution,manifest,"map"),snapshot.path,cancelled);
    unsigned flags=(options.soft?1:0)|(options.fill?2:0)|(options.recovered?4:0)|8|16;
    Child child(asset(distribution,manifest,"renderer"),{
        asset(distribution,manifest,"model").wstring(),raw.wstring(),snapshot.path.wstring(),
        asset(distribution,manifest,"fec").wstring(),asset(distribution,manifest,"privacy").wstring(),
        std::to_wstring(options.key),std::to_wstring(flags)},cancelled);
    std::string hello;char ch=0;
    while(hello.size()<1024){child.read(&ch,1);if(ch=='\n')break;hello+=ch;}
    if(ch!='\n'||!Json::parse(hello).value("ready",false))throw std::runtime_error("Invalid C recording handshake");
    std::vector<std::int16_t> pcm;
    while(true){
        std::array<unsigned char,4> size{};if(!child.read(size.data(),4,true))break;
        const auto n=read32(size.data());if(!n||n>16000)throw std::runtime_error("Invalid C recording block size");
        std::vector<unsigned char> block(n*14);child.read(block.data(),block.size());
        const auto before=pcm.size();pcm.resize(before+n*6);
        std::memcpy(pcm.data()+before,block.data()+n*2,n*12);
    }
    child.finish();if(pcm.empty())throw std::runtime_error("No playable speech in this recording");return pcm;
}

void recording_wav(const Path& path,const std::vector<std::int16_t>& pcm){
    if(pcm.size()>(UINT32_MAX-36)/2)throw std::runtime_error("WAV is too large");
    Handle file(CreateFileW(path.c_str(),GENERIC_WRITE,0,nullptr,CREATE_NEW,FILE_ATTRIBUTE_NORMAL,nullptr));
    if(file.value==INVALID_HANDLE_VALUE)throw std::runtime_error("Output WAV already exists or cannot be created");
    std::ostringstream out(std::ios::out|std::ios::binary);out.write("RIFF",4);write32(out,std::uint32_t(36+pcm.size()*2));
    out.write("WAVEfmt ",8);write32(out,16);out.write("\1\0\1\0",4);write32(out,48000);write32(out,96000);
    out.write("\2\0\20\0data",8);write32(out,std::uint32_t(pcm.size()*2));
    auto write=[&](const void* data,std::size_t count){
        auto* bytes=static_cast<const unsigned char*>(data);
        while(count){DWORD written=0;const auto size=static_cast<DWORD>(std::min<std::size_t>(count,1048576));
            if(!WriteFile(file.value,bytes,size,&written,nullptr)||!written)throw std::runtime_error("Cannot write output WAV");
            bytes+=written;count-=written;}
    };
    try{const auto header=out.str();write(header.data(),header.size());write(pcm.data(),pcm.size()*2);
        if(!FlushFileBuffers(file.value))throw std::runtime_error("Cannot finish output WAV");
    }catch(...){file.reset();DeleteFileW(path.c_str());throw;}
}
} // namespace t98
