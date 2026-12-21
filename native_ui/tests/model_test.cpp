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
#include <cmath>
#include <fstream>
#include <iostream>
#include <set>
#include <sstream>
#include <stdexcept>
#include <fcntl.h>
#include <io.h>

int main(int argc,char** argv) {
    try {
        if(argc==2&&std::string(argv[1])=="--card-grid") {
            for(int width=1;width<=2000;++width){const auto grid=t98::card_grid(width);std::cout<<width<<','<<grid.per_row<<','<<grid.left<<'\n';}
            return 0;
        }
        if(argc==2&&std::string(argv[1])=="--card-policy") {
            for(int mode=0;mode<=t98::Excluded;++mode)for(int rx=0;rx<2;++rx)for(int playing=0;playing<2;++playing) {
                t98::Cell c{rx!=0,playing!=0,static_cast<uint8_t>(mode),0,96,28,28,""};
                const auto p=t98::card_appearance(c);
                std::cout<<mode<<','<<rx<<','<<playing<<','<<p.badge<<','<<p.color<<','<<p.layout<<','<<p.live<<','<<p.crc_visible<<'\n';
            }
            return 0;
        }
        if(argc==2&&std::string(argv[1])=="--card-slots") {
            // One visible set per input line (space-separated indices); prints index:slot pairs per line.
            t98::CardTracker tracker;std::string line;
            while(std::getline(std::cin,line)){std::set<int> visible;std::istringstream in(line);int v;while(in>>v)visible.insert(v);
                tracker.place(visible);for(const auto& [i,s]:tracker.slots)std::cout<<i<<':'<<s<<' ';std::cout<<'\n';}
            return 0;
        }
        if(argc==2&&std::string(argv[1])=="--card-tracker") {
            // Receiving 0,1,2 -> 1,2 end (kept 10 s with their last state) -> 1 returns -> 2 expires, 3 takes its slot.
            auto cells=[](std::initializer_list<int> on,float crc){std::vector<t98::Cell> v(4,t98::Cell{false,false,0,0,-1,0,0,""});for(int i:on){v[i].receiving=true;v[i].crc=crc;}return v;};
            t98::CardTracker t;t.update(cells({0,1,2},90),0);t.update(cells({0},10),1);
            if(t.active!=std::vector<int>{0}||!t.ended(1)||!t.ended(2)||t.recent.at(1).second.crc!=90||t.recent_count()!=2)throw std::runtime_error("Recent card not kept");
            if(t.slots.at(0)!=0||t.slots.at(1)!=1||t.slots.at(2)!=2)throw std::runtime_error("Slots moved");
            t.update(cells({0,1},50),5);
            if(t.ended(1)||t.recent_count()!=1)throw std::runtime_error("Returning channel still ended");
            t.update(cells({0,1,3},50),11.5);
            if(t.recent.count(2)||t.slots.count(2)||t.slots.at(3)!=2)throw std::runtime_error("Expired card or free slot reuse wrong");
            std::cout<<"Card tracker passed\n";return 0;
        }
        if(argc!=2&&argc!=3)throw std::runtime_error("Expected replay file");
        t98::Replay trace(argv[1]);
        if(argc==3&&std::string(argv[2])=="--dump-details") {
            _setmode(_fileno(stdout),_O_BINARY);
            const auto c=trace.frame(0).cells[0];const char present=c.has_details?1:0;
            std::cout.write(&present,1);std::cout.write(reinterpret_cast<const char*>(&c.age),sizeof(c.age));
            for(const auto* value:{&c.protocol,&c.audio,&c.secret,&c.sacch}){
                const uint32_t length=static_cast<uint32_t>(value->size());std::cout.write(reinterpret_cast<const char*>(&length),4);std::cout.write(value->data(),length);
            }
            return 0;
        }
        if(argc==3){std::cout<<trace.count()<<" frames valid\n";return 0;}
        if(trace.channels().size()!=97||trace.count()!=300||trace.frame(0).spectrum.size()!=4096)
            throw std::runtime_error("Interop dimensions mismatch");
        if(trace.channels()[27].group!="3R"||trace.channels()[27].number!=1||std::abs(trace.channels()[27].frequency-351200000)>1)
            throw std::runtime_error("Channel mapping mismatch");
        const auto a=trace.frame(0),b=trace.frame(299);
        if(a.seconds!=0||std::abs(b.seconds-29.9)>1e-10)throw std::runtime_error("Timestamp mismatch");
        if(a.cells[0].csm!="000000001"||a.cells[0].user!=1)throw std::runtime_error("Cell mapping mismatch");
        bool rejected=false;try{trace.frame(trace.count());}catch(const std::out_of_range&){rejected=true;}
        if(!rejected)throw std::runtime_error("Out-of-range frame accepted");
        std::cout<<"Native replay interoperability passed: 97 channels, 300 frames, 4096 bins\n";
        return 0;
    }catch(const std::exception& error){std::cerr<<error.what()<<'\n';return 1;}
}
