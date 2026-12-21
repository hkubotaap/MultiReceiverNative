/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <bcrypt.h>
#include "web_audio.hpp"
#include "web_page.hpp"
#include "list_rows.hpp"
#include <algorithm>
#include <array>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <sstream>
#include <stdexcept>

namespace t98::web {
namespace fs = std::filesystem;
using nlohmann::json;
namespace {
double now() { return GetTickCount64()/1000.0; }
std::string random_key() {
    unsigned char bytes[24];
    if (BCryptGenRandom(nullptr,bytes,sizeof bytes,BCRYPT_USE_SYSTEM_PREFERRED_RNG)) throw std::runtime_error("cannot generate session key");
    std::string out; const char* digits="0123456789abcdef";
    for(auto b:bytes){out+=digits[b>>4];out+=digits[b&15];} return out;
}
bool equal(const std::string& a,const std::string& b) {
    unsigned difference=static_cast<unsigned>(a.size()^b.size());
    for(std::size_t i=0;i<std::max(a.size(),b.size());++i) difference|=(i<a.size()?a[i]:0)^(i<b.size()?b[i]:0);
    return difference==0;
}
bool send_all(SOCKET s,const char* data,std::size_t size) {
    while(size){int n=send(s,data,static_cast<int>(std::min<std::size_t>(size,65536)),0);if(n<=0)return false;data+=n;size-=n;}return true;
}
bool send_all(SOCKET s,const std::string& value){return send_all(s,value.data(),value.size());}
void reply(SOCKET s,int code,const std::string& body,const std::string& type="text/plain; charset=utf-8",const std::string& extra="") {
    const auto header="HTTP/1.1 "+std::to_string(code)+" Response\r\nConnection: close\r\nCache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\nReferrer-Policy: no-referrer\r\nContent-Type: "+type+"\r\nContent-Length: "+std::to_string(body.size())+"\r\n"+extra+"\r\n";
    if(send_all(s,header))send_all(s,body);
}
std::string lower(std::string s){for(auto& c:s)c=static_cast<char>(tolower(static_cast<unsigned char>(c)));return s;}
std::string trim(const std::string& s){auto a=s.find_first_not_of(" \t\r\n");return a==s.npos?"":s.substr(a,s.find_last_not_of(" \t\r\n")-a+1);}
bool inside(const fs::path& root,const fs::path& path){auto r=path.lexically_relative(root);return !r.empty()&&!r.is_absolute()&&*r.begin()!=L"..";}
struct SocketGuard{SOCKET s;~SocketGuard(){shutdown(s,SD_BOTH);closesocket(s);}};
SOCKET bind_socket(const std::string& host,int port,int type,int* actual) {
    SOCKET s=socket(AF_INET,type,0);if(s==INVALID_SOCKET)throw std::runtime_error("cannot create web socket");
    int exclusive=1;setsockopt(s,SOL_SOCKET,SO_EXCLUSIVEADDRUSE,reinterpret_cast<char*>(&exclusive),sizeof exclusive);
    sockaddr_in a{};a.sin_family=AF_INET;a.sin_port=htons(static_cast<u_short>(port));
    if(inet_pton(AF_INET,host.c_str(),&a.sin_addr)!=1||bind(s,reinterpret_cast<sockaddr*>(&a),sizeof a)) {closesocket(s);throw std::runtime_error("cannot bind web audio endpoint (address or port in use)");}
    int n=sizeof a;getsockname(s,reinterpret_cast<sockaddr*>(&a),&n);*actual=ntohs(a.sin_port);return s;
}
}

AudioServer::AudioServer(const std::string& host,int port,const std::string& password,const std::string& recordings)
    :password_(password),root_(recordings),pcm_key_(random_key()) {
    if(password.size()<16||password.size()>256)throw std::runtime_error("Web access key must contain 16 to 256 bytes");
    if(port<0||port>65535)throw std::runtime_error("Invalid web port");
    WSADATA wsa;if(WSAStartup(MAKEWORD(2,2),&wsa))throw std::runtime_error("winsock");
    try {
        fs::create_directories(fs::u8path(root_));root_=fs::weakly_canonical(fs::u8path(root_)).u8string();
        directory_change_=reinterpret_cast<std::uintptr_t>(FindFirstChangeNotificationW(fs::u8path(root_).c_str(),TRUE,FILE_NOTIFY_CHANGE_FILE_NAME|FILE_NOTIFY_CHANGE_DIR_NAME|FILE_NOTIFY_CHANGE_SIZE|FILE_NOTIFY_CHANGE_LAST_WRITE));
        listener_=bind_socket(host,port,SOCK_STREAM,&port_);
        if(listen(static_cast<SOCKET>(listener_),16))throw std::runtime_error("cannot listen on web socket");
        pcm_=bind_socket("127.0.0.1",0,SOCK_DGRAM,&pcm_port_);
        DWORD timeout=300;setsockopt(static_cast<SOCKET>(pcm_),SOL_SOCKET,SO_RCVTIMEO,reinterpret_cast<char*>(&timeout),sizeof timeout);
        accept_thread_=std::thread([this]{accept_loop();});
        pcm_thread_=std::thread([this]{pcm_loop();});
    } catch(...) {
        stopping_=true;if(listener_!=~std::uintptr_t(0))closesocket(static_cast<SOCKET>(listener_));
        if(pcm_!=~std::uintptr_t(0))closesocket(static_cast<SOCKET>(pcm_));
        if(directory_change_!=~std::uintptr_t(0))FindCloseChangeNotification(reinterpret_cast<HANDLE>(directory_change_));
        if(accept_thread_.joinable())accept_thread_.join();WSACleanup();throw;
    }
}
AudioServer::~AudioServer(){stopping_=true;changed_.notify_all();closesocket(static_cast<SOCKET>(listener_));closesocket(static_cast<SOCKET>(pcm_));if(accept_thread_.joinable())accept_thread_.join();if(pcm_thread_.joinable())pcm_thread_.join();for(auto& w:workers_)if(w.thread.joinable())w.thread.join();if(directory_change_!=~std::uintptr_t(0))FindCloseChangeNotification(reinterpret_cast<HANDLE>(directory_change_));WSACleanup();}
void AudioServer::status(json value){std::lock_guard<std::mutex> lock(mutex_);status_=std::move(value);}
bool AudioServer::source_active(){std::lock_guard<std::mutex> lock(mutex_);return now()-last_feed_<4;}
void AudioServer::accept_loop(){
    while(!stopping_){sockaddr_in address{};int n=sizeof address;SOCKET s=accept(static_cast<SOCKET>(listener_),reinterpret_cast<sockaddr*>(&address),&n);if(s==INVALID_SOCKET)break;
        for(auto it=workers_.begin();it!=workers_.end();)if(*it->done){it->thread.join();it=workers_.erase(it);}else ++it;
        DWORD timeout=2000;setsockopt(s,SOL_SOCKET,SO_RCVTIMEO,reinterpret_cast<char*>(&timeout),sizeof timeout);setsockopt(s,SOL_SOCKET,SO_SNDTIMEO,reinterpret_cast<char*>(&timeout),sizeof timeout);
        if(workers_.size()>=24){reply(s,503,"Too many connections");closesocket(s);continue;}
        char host[INET_ADDRSTRLEN];inet_ntop(AF_INET,&address.sin_addr,host,sizeof host);auto done=std::make_shared<std::atomic<bool>>(false);
        workers_.push_back({std::thread([this,s,peer=std::string(host),done]{try{serve(s,peer);}catch(...){/* malformed requests close only their connection */}closesocket(s);*done=true;}),done});
    }
}
void AudioServer::pcm_loop(){
    std::array<char,32768> buffer;
    while(!stopping_){int n=recv(static_cast<SOCKET>(pcm_),buffer.data(),static_cast<int>(buffer.size()),0);if(n<=0)continue;
        if(n<48||((n-48)&1)||!equal(std::string(buffer.data(),48),pcm_key_))continue;
        {std::lock_guard<std::mutex> lock(mutex_);last_feed_=now();if(n==48)continue;pcm_bytes_+=n-48;chunks_.push_back({++sequence_,std::string(buffer.data()+48,n-48)});while(chunks_.size()>25)chunks_.pop_front();}changed_.notify_all();
    }
}
json AudioServer::recordings(){
    std::lock_guard<std::mutex> scan_lock(scan_mutex_);
    {std::lock_guard<std::mutex> lock(mutex_);if(now()-scanned_at_<4)return catalog_;}
    if(directory_change_!=~std::uintptr_t(0)){
        const bool dirty=WaitForSingleObject(reinterpret_cast<HANDLE>(directory_change_),0)==WAIT_OBJECT_0;
        if(!dirty&&scanned_at_>=0){std::lock_guard<std::mutex> lock(mutex_);return catalog_;}
        if(dirty)FindNextChangeNotification(reinterpret_cast<HANDLE>(directory_change_));
    }
    std::vector<std::pair<std::string,File>> discovered;std::error_code ec;const fs::path root=fs::u8path(root_);
    std::vector<fs::directory_entry> candidates;std::vector<fs::path> directories;
    auto collect=[&](const fs::directory_entry& entry){if(lower(entry.path().extension().u8string())==".wav"&&entry.is_regular_file(ec))candidates.push_back(entry);};
    for(fs::directory_iterator it(root,fs::directory_options::skip_permission_denied,ec),end;it!=end&&!ec;it.increment(ec)){
        const auto attributes=GetFileAttributesW(it->path().c_str());if(attributes==INVALID_FILE_ATTRIBUTES||attributes&FILE_ATTRIBUTE_REPARSE_POINT)continue;
        if(it->is_directory(ec))directories.push_back(it->path());else collect(*it);
    }
    std::sort(directories.begin(),directories.end(),std::greater<fs::path>());
    for(const auto& directory:directories){
        for(fs::recursive_directory_iterator it(directory,fs::directory_options::skip_permission_denied,ec),end;it!=end&&!ec;it.increment(ec)){
            const auto attributes=GetFileAttributesW(it->path().c_str());if(attributes==INVALID_FILE_ATTRIBUTES||attributes&FILE_ATTRIBUTE_REPARSE_POINT){if(it->is_directory(ec))it.disable_recursion_pending();continue;}collect(*it);
        }
        const auto day=directory.filename().u8string();
        if(day.size()==10&&day[4]=='-'&&day[7]=='-'&&candidates.size()>=2200)break; // Day folders sort newest first.
    }
    std::sort(candidates.begin(),candidates.end(),[](const auto& a,const auto& b){return a.path().filename()>b.path().filename();});
    if(candidates.size()>2200)candidates.resize(2200);
    for(const auto& entry:candidates){
        const auto size=entry.file_size(ec);if(ec||size<44)continue;const auto modified=entry.last_write_time(ec);if(ec)continue;
        const auto path=entry.path().lexically_normal();const auto name=path.lexically_relative(root).generic_u8string();
        discovered.push_back({name,File{path.u8string(),name,size,modified.time_since_epoch().count()}});
    }
    std::map<std::string,std::string> old;
    std::map<std::string,File> previous;std::map<std::string,json> info;
    {std::lock_guard<std::mutex> lock(mutex_);previous=files_;for(const auto& [id,file]:files_)old[file.path]=id;for(const auto& item:catalog_)info[item["id"].get<std::string>()]=item;}
    std::map<std::string,File> next;json result=json::array();
    for(const auto& [name,file]:discovered){
        if(result.size()>=2000)break;
        auto found=old.find(file.path);const auto id=found==old.end()?random_key():found->second;
        auto cached=previous.find(id);if(cached!=previous.end()&&cached->second.size==file.size&&cached->second.stamp==file.stamp&&info.count(id)){next[id]=file;result.push_back(info[id]);continue;}
        std::ifstream in(fs::u8path(file.path),std::ios::binary);char header[12];if(!in.read(header,12)||std::string(header,4)!="RIFF"||std::string(header+8,4)!="WAVE")continue;std::uint32_t byte_rate=0,data_size=0;
        for(int i=0;i<64&&in&&in.tellg()<1048576;++i){char chunk[4];std::uint32_t size=0;if(!in.read(chunk,4)||!in.read(reinterpret_cast<char*>(&size),4))break;
            const auto start=in.tellg();if(std::string(chunk,4)=="fmt "&&size>=16){in.seekg(start+std::streamoff(8));in.read(reinterpret_cast<char*>(&byte_rate),4);}
            if(std::string(chunk,4)=="data"){data_size=size;break;}in.seekg(start+std::streamoff(size+(size&1)));}
        if(!data_size||!byte_rate)continue; // Active WAVs keep a zero-length data header until finalized.
        std::string date=name.substr(0,std::min<std::size_t>(10,name.size()));
        if(date.size()>=8&&date[4]!='-'&&std::all_of(date.begin(),date.begin()+8,[](char c){return c>='0'&&c<='9';}))date=date.substr(0,4)+"-"+date.substr(4,2)+"-"+date.substr(6,2);
        next[id]=file;result.push_back({{"id",id},{"name",name},{"size",file.size},{"date",date},{"seconds",static_cast<double>(data_size)/byte_rate}});
    }
    std::lock_guard<std::mutex> lock(mutex_);files_=std::move(next);scanned_at_=now();if(result!=catalog_){catalog_=result;++revision_;}return catalog_;
}

void AudioServer::serve(std::uintptr_t handle,const std::string& peer){
    SOCKET s=static_cast<SOCKET>(handle);std::string request;char buffer[2048];
    while(request.find("\r\n\r\n")==request.npos){int n=recv(s,buffer,sizeof buffer,0);if(n<=0)return;request.append(buffer,n);if(request.size()>12288){reply(s,413,"Request too large");return;}}
    const auto end=request.find("\r\n\r\n");std::istringstream input(request.substr(0,end));std::string method,path,version,line;input>>method>>path>>version;std::getline(input,line);
    std::map<std::string,std::string> headers;while(std::getline(input,line)){auto colon=line.find(':');if(colon!=line.npos)headers[lower(trim(line.substr(0,colon)))]=trim(line.substr(colon+1));}
    if(version!="HTTP/1.1"&&version!="HTTP/1.0"){reply(s,400,"Invalid HTTP request");return;}
    if(path=="/"&&method=="GET"){reply(s,200,kPage,"text/html; charset=utf-8","Content-Security-Policy: default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; media-src 'self'; connect-src 'self'; frame-ancestors 'none'\r\n");return;}
    if(path=="/client.js"&&method=="GET"){reply(s,200,kClientScript,"text/javascript; charset=utf-8");return;}
    if(method!="GET"&&method!="POST"){reply(s,405,"Method not allowed");return;}
    if(headers.count("transfer-encoding")){reply(s,400,"Unsupported request encoding");return;}
    std::size_t size=0;if(headers.count("content-length")){try{std::size_t used=0;size=std::stoull(headers["content-length"],&used);if(used!=headers["content-length"].size())throw std::runtime_error("size");}catch(...){reply(s,400,"Invalid body size");return;}}
    if(size>1024){reply(s,413,"Request too large");return;}
    std::string body=request.substr(end+4);while(body.size()<size){int n=recv(s,buffer,static_cast<int>(std::min<std::size_t>(sizeof buffer,size-body.size())),0);if(n<=0)return;body.append(buffer,n);}body.resize(size);
    if(method=="POST"&&headers.count("origin")&&headers["origin"]!="http://"+headers["host"]&&headers["origin"]!="https://"+headers["host"]){reply(s,403,"Origin not allowed");return;}
    if(path=="/api/login"&&method=="POST"){
        {std::lock_guard<std::mutex> lock(mutex_);auto& f=failures_[peer];if(now()-f.second>60)f={0,now()};if(f.first>=10){reply(s,429,"Try again later");return;}}
        const auto data=json::parse(body,nullptr,false);const std::string password=data.is_object()&&data.contains("password")&&data["password"].is_string()?data["password"].get<std::string>():"";
        if(!equal(password,password_)){std::lock_guard<std::mutex> lock(mutex_);failures_[peer].first++;reply(s,401,"Invalid access key");return;}
        const auto session=random_key();{std::lock_guard<std::mutex> lock(mutex_);for(auto it=sessions_.begin();it!=sessions_.end();)if(it->second<now())it=sessions_.erase(it);else ++it;if(sessions_.size()>=64)sessions_.erase(sessions_.begin());sessions_[session]=now()+43200;failures_.erase(peer);}
        reply(s,200,"{}","application/json","Set-Cookie: t98_session="+session+"; HttpOnly; SameSite=Strict; Path=/; Max-Age=43200\r\n");return;
    }
    std::string session;std::istringstream cookies(headers["cookie"]);while(std::getline(cookies,line,';')){line=trim(line);if(line.rfind("t98_session=",0)==0)session=line.substr(12);}
    bool authorized=false;{std::lock_guard<std::mutex> lock(mutex_);auto found=sessions_.find(session);authorized=found!=sessions_.end()&&found->second>now();}
    if(!authorized){reply(s,401,"Login required");return;}
    if(path=="/api/logout"&&method=="POST"){{std::lock_guard<std::mutex> lock(mutex_);sessions_.erase(session);}reply(s,200,"{}","application/json","Set-Cookie: t98_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0\r\n");return;}
    if(path=="/api/details"&&method=="POST"){
        json ids;try{ids=json::parse(body);}catch(...){reply(s,400,"Invalid JSON");return;}
        if(!ids.is_array()||ids.size()>16){reply(s,400,"Expected up to 16 recording IDs");return;}
        std::vector<std::pair<std::string,File>> requested;
        {std::lock_guard<std::mutex> lock(mutex_);for(const auto& id:ids){if(!id.is_string())continue;auto it=files_.find(id.get<std::string>());if(it!=files_.end())requested.push_back(*it);}}
        static std::mutex detail_mutex;std::lock_guard<std::mutex> detail_lock(detail_mutex);
        namespace kt=t98::keytool;
        const auto data=fs::u8path(root_).parent_path().u8string();
        static std::string previous_data;static std::unique_ptr<kt::ReceptionLevels> levels;static std::unique_ptr<kt::RecordingFields> fields;static std::unique_ptr<kt::RowModel> model;
        if(!model||previous_data!=data){previous_data=data;levels=std::make_unique<kt::ReceptionLevels>(data);auto alias=kt::load_csm_alias(data);fields=std::make_unique<kt::RecordingFields>(kt::layout_for(data),alias,kt::load_manual_keys_full(data),"",[&](const std::string& p){return levels->level_db(p);});model=std::make_unique<kt::RowModel>(*fields,*levels,alias,kt::load_user_alias(data));}
        json result=json::object();for(const auto& [id,file]:requested){auto base=fs::u8path(file.path).stem().u8string();if(base.size()>5&&base.substr(base.size()-5)=="_live")base.resize(base.size()-5);auto raw=(fs::u8path(data)/"raw"/kt::day_folder(base)/fs::u8path(base+".t98raw")).u8string();auto row=kt::recording_row(raw,std::nullopt,*fields);auto d=model->details(raw);row[4]=d.csm;row[5]=d.uc;row[6]=d.secret;row[7]=d.crc;row[8]=d.loss;row[9]=d.gap;row[10]=d.level;if(d.ch)row[1]=*d.ch;if(d.freq)row[2]=*d.freq;result[id]={{"columns",row},{"color",d.color}};}
        reply(s,200,result.dump(),"application/json");return;
    }
    if(method!="GET"){reply(s,405,"Method not allowed");return;}
    if(path=="/api/status"){json value;{std::lock_guard<std::mutex> lock(mutex_);value=status_;value["pcm_bytes"]=pcm_bytes_;value["sample_rate"]=48000;}reply(s,200,value.dump(),"application/json");return;}
    if(path=="/api/recordings"){
        recordings();json listing;std::string etag;{std::lock_guard<std::mutex> lock(mutex_);listing=catalog_;etag="\""+std::to_string(revision_)+"\"";}
        reply(s,headers["if-none-match"]==etag?304:200,headers["if-none-match"]==etag?"":listing.dump(),"application/json","ETag: "+etag+"\r\n");return;
    }
    if(path=="/api/silence.wav"){
        std::string wave(44+960,'\0');std::copy_n("RIFF",4,wave.data());std::copy_n("WAVEfmt ",8,wave.data()+8);
        auto u32=[&](int offset,std::uint32_t n){for(int i=0;i<4;++i)wave[offset+i]=static_cast<char>(n>>(8*i));};
        u32(4,static_cast<std::uint32_t>(wave.size()-8));u32(16,16);wave[20]=1;wave[22]=1;u32(24,48000);u32(28,96000);wave[32]=2;wave[34]=16;std::copy_n("data",4,wave.data()+36);u32(40,960);reply(s,200,wave,"audio/wav");return;
    }
    if(path.rfind("/api/recordings/",0)==0){
        File file;{std::lock_guard<std::mutex> lock(mutex_);auto found=files_.find(path.substr(16));if(found==files_.end()){reply(s,404,"Recording not found");return;}file=found->second;}
        std::error_code ec;const auto canonical=fs::weakly_canonical(fs::u8path(file.path),ec);if(ec||!inside(fs::u8path(root_),canonical)){reply(s,404,"Recording not found");return;}
        std::ifstream in(canonical,std::ios::binary);if(!in){reply(s,404,"Recording unavailable");return;}in.seekg(0,std::ios::end);const auto total=static_cast<std::uint64_t>(in.tellg());if(total<44){reply(s,404,"Recording incomplete");return;}
        std::uint64_t first=0,last=total-1;bool partial=headers.count("range")!=0;
        if(partial){try{auto range=headers["range"];if(range.rfind("bytes=",0)!=0||range.find(',')!=range.npos)throw std::runtime_error("range");range=range.substr(6);auto dash=range.find('-');if(dash==range.npos)throw std::runtime_error("range");auto number=[](const std::string& value){if(value.empty()||!std::all_of(value.begin(),value.end(),[](char c){return c>='0'&&c<='9';}))throw std::runtime_error("range");return std::stoull(value);};if(!dash){auto suffix=number(range.substr(1));if(!suffix)throw std::runtime_error("range");first=total-std::min<std::uint64_t>(total,suffix);}else{first=number(range.substr(0,dash));if(dash+1<range.size())last=std::min<std::uint64_t>(last,number(range.substr(dash+1)));}if(first>=total||first>last)throw std::runtime_error("range");}catch(...){reply(s,416,"Invalid byte range","text/plain","Content-Range: bytes */"+std::to_string(total)+"\r\n");return;}}
        std::string header=partial?"HTTP/1.1 206 Partial Content\r\n":"HTTP/1.1 200 OK\r\n";header+="Connection: close\r\nContent-Type: audio/wav\r\nAccept-Ranges: bytes\r\nCache-Control: private, no-store\r\nX-Content-Type-Options: nosniff\r\nContent-Length: "+std::to_string(last-first+1)+"\r\n";if(partial)header+="Content-Range: bytes "+std::to_string(first)+"-"+std::to_string(last)+"/"+std::to_string(total)+"\r\n";header+="\r\n";if(!send_all(s,header))return;in.seekg(first);std::array<char,65536> chunk;auto left=last-first+1;while(left&&!stopping_){auto n=static_cast<std::streamsize>(std::min<std::uint64_t>(left,chunk.size()));if(!in.read(chunk.data(),n)||!send_all(s,chunk.data(),n))return;left-=n;}return;
    }
    if(path=="/api/live"){
        if(!send_all(s,"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Type: application/octet-stream\r\nCache-Control: no-store\r\nTransfer-Encoding: chunked\r\nX-Content-Type-Options: nosniff\r\n\r\n"))return;
        std::uint64_t cursor;{std::lock_guard<std::mutex> lock(mutex_);cursor=sequence_;}
        while(!stopping_){std::vector<std::string> data;{std::unique_lock<std::mutex> lock(mutex_);changed_.wait_for(lock,std::chrono::milliseconds(200),[&]{return stopping_||sequence_>cursor;});if(!chunks_.empty()&&cursor+1<chunks_.front().sequence)cursor=chunks_.back().sequence-1;for(const auto& chunk:chunks_)if(chunk.sequence>cursor)data.push_back(chunk.pcm);cursor=sequence_;auto found=sessions_.find(session);if(found==sessions_.end()||found->second<=now())break;}
            if(data.empty())data.push_back(std::string(19200,'\0'));for(const auto& pcm:data){std::ostringstream hex;hex<<std::hex<<pcm.size()<<"\r\n";if(!send_all(s,hex.str())||!send_all(s,pcm)||!send_all(s,"\r\n"))return;}}
        send_all(s,"0\r\n\r\n");return;
    }
    reply(s,404,"Not found");
}
}
