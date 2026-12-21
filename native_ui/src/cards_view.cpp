/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "cards_view.hpp"
#include <algorithm>
#include <cstdio>
#include <set>
#include <string>

namespace t98 {
namespace {
constexpr double RECENT_CHANNEL_SECONDS = 10.0;
ImU32 rgb(unsigned v,unsigned alpha=255){return IM_COL32((v>>16)&255,(v>>8)&255,v&255,alpha);}
ImVec4 col(unsigned v){return ImGui::ColorConvertU32ToFloat4(rgb(v));}
// CARD_ACCENTS and their QColor.darker(160) for just-ended rows.
unsigned accent(const char* key,bool ended) {
    const std::string k=key;
    if(k=="good")return ended?0x249f55:0x39ff88;
    if(k=="fair")return ended?0x9f8d30:0xffe14d;
    if(k=="poor")return ended?0x9f2035:0xff3355;
    if(k=="open")return ended?0x9f6013:0xff9a1f;
    return ended?0x433322:0x6b5236;
}
const char* quality(float crc){return crc<0?"":crc>=80?"good":crc>=50?"fair":"poor";}
// The card's "key=K | status" line as ChannelList's 鍵 column; key 0 means no key, as in Qt.
std::string key_column(const Cell& c) {
    if(!c.has_details)return "";
    const std::string& s=c.secret;auto bar=s.find(" | ");
    std::string key=s.rfind("key=",0)==0&&bar!=std::string::npos?s.substr(4,bar-4):"";
    std::string state=bar!=std::string::npos?s.substr(bar+3):s;
    if(!key.empty()&&key!="00000")return key+" "+state;
    return state!="Idle"?state:"";
}
}

void CardsView::reset(){tracker_.reset();}

void CardsView::update(const Frame& frame,double now){now_=now;tracker_.update(frame.cells,now);}

bool CardsView::draw_bar(ControllerClient& client,const nlohmann::json& status,float dpi) {
    if(!applied_&&status.contains("view")){open_=status["view"].value("detail_cards_open",false);list_=status["view"].value("cards_view","list")=="list";applied_=true;}
    // QToolButton (autoRaise, checkable) with an arrow, and the historyZoom combo on the right.
    const char* label=open_?"▼ 詳細カード":"▶ 詳細カード";
    ImGui::PushStyleColor(ImGuiCol_Button,ImVec4(0,0,0,0));
    if(ui::button(label)){open_=!open_;client.command({{"action","view"},{"name","detail_cards_open"},{"value",open_}});}
    ImGui::PopStyleColor();
    ImGui::SetItemTooltip("チャンネルごとの詳しい状態（受信・復号・音声・秘話鍵・CSM・SACCH）をカードで表示します。");
    if(open_) {
        const char* names[]={"一覧","六角カード"};float w=120*dpi;
        ImGui::SameLine(std::max(ImGui::GetCursorPosX(),ImGui::GetWindowContentRegionMax().x-w));ImGui::SetNextItemWidth(w);
        int view=list_?0:1;
        if(ImGui::Combo("##cards_view",&view,names,2)){list_=view==0;client.command({{"action","view"},{"name","cards_view"},{"value",list_?"list":"tiles"}});}
        ImGui::SetItemTooltip("一覧: 受信中のchを1行ずつ表示します（狭い領域でも多くのchが見えます）。\n六角カード: chごとの大きなカードで表示します。");
    }
    return open_;
}

void CardsView::draw(Renderer& renderer,const Frame& frame,const Replay& trace,bool running,float scale,float dpi,int& selected) {
    // Receiving channels in channel order, then the just-ended ones (_refresh_channel_list).
    std::vector<int> rows=tracker_.active;for(const auto& [i,v]:tracker_.recent)if(tracker_.ended(i))rows.push_back(i);
    if(list_) {
        // ChannelList: COLUMNS, 24 px rows, #07060a body, #120f16 header in #9c8668.
        ImGui::PushStyleColor(ImGuiCol_TableHeaderBg,col(0x120f16));ImGui::PushStyleColor(ImGuiCol_ChildBg,col(0x07060a));
        ImGui::PushStyleColor(ImGuiCol_TableRowBg,col(0x07060a));ImGui::PushStyleColor(ImGuiCol_TableRowBgAlt,col(0x07060a));
        const char* columns[]={"ch","MHz","状態","CRC","CSM","UC / MK / 通話","鍵","経過"};
        if(ImGui::BeginTable("channel-list",8,ImGuiTableFlags_ScrollY|ImGuiTableFlags_SizingFixedFit|ImGuiTableFlags_RowBg,{0,0})) {
            ImGui::TableSetupScrollFreeze(0,1);
            for(int c=0;c<8;++c)ImGui::TableSetupColumn(columns[c],c==7?ImGuiTableColumnFlags_WidthStretch:0);
            ImGui::PushStyleColor(ImGuiCol_Text,col(0x9c8668));ImGui::TableHeadersRow();ImGui::PopStyleColor();
            for(int i:rows) {
                const bool ended=tracker_.ended(i);
                const Cell& c=frame.cells[i];const auto& meta=trace.channels()[i];
                char values[8][300]{};
                std::snprintf(values[0],300,"%s CH%02u",meta.group.c_str(),meta.number);
                std::snprintf(values[1],300,"%.5f",meta.frequency/1e6);
                std::snprintf(values[2],300,"%s",ended?"受信終了":card_appearance(c).badge);
                if(c.crc<0)std::snprintf(values[3],300,"--");else std::snprintf(values[3],300,"%.0f%%",c.crc);
                std::snprintf(values[4],300,"%s",c.csm.empty()?"Waiting...":c.csm.c_str());
                std::snprintf(values[5],300,"%s",c.has_details?c.sacch.c_str():"");
                std::snprintf(values[6],300,"%s",key_column(c).c_str());
                if(ended)std::snprintf(values[7],300,"あと %.1fs",std::max(0.,tracker_.recent.at(i).first-now_));
                else if(c.has_details)std::snprintf(values[7],300,"%.1fs",c.age);
                const char* key=quality(c.crc);const bool open=c.receiving&&!ended;
                const unsigned tone=accent(open&&*key?key:ended||!c.receiving?"close":"open",ended);
                ImGui::TableNextRow(0,24*dpi);
                for(int k=0;k<8;++k) {
                    ImGui::TableSetColumnIndex(k);
                    ImGui::PushStyleColor(ImGuiCol_Text,col(k==0||k==2||k==3?tone:ended?0x7a6a55:0xf0b46e));
                    if(k==0){if(ImGui::Selectable(values[0],selected==i,ImGuiSelectableFlags_SpanAllColumns))selected=i;}
                    else ImGui::TextUnformatted(values[k]);
                    ImGui::PopStyleColor();
                }
            }
            ImGui::EndTable();
        }
        ImGui::PopStyleColor(4);
        return;
    }
    if(rows.empty()) {
        // QFrame#emptyState: dashed outline, 19 px bold title and the hint (_update_empty_state).
        auto* d=ImGui::GetWindowDrawList();ImVec2 p=ImGui::GetCursorScreenPos();float w=ImGui::GetContentRegionAvail().x,h=130*dpi;
        for(float x=p.x;x<p.x+w;x+=8*dpi){d->AddLine({x,p.y},{std::min(x+4*dpi,p.x+w),p.y},rgb(0x3a2c1c));d->AddLine({x,p.y+h},{std::min(x+4*dpi,p.x+w),p.y+h},rgb(0x3a2c1c));}
        for(float y=p.y;y<p.y+h;y+=8*dpi){d->AddLine({p.x,y},{p.x,std::min(y+4*dpi,p.y+h)},rgb(0x3a2c1c));d->AddLine({p.x+w,y},{p.x+w,std::min(y+4*dpi,p.y+h)},rgb(0x3a2c1c));}
        const char* title=running?"信号を待っています":"受信待機中";
        const char* hint=running?"受信を検知したチャンネルがここに表示されます。":"受信を開始すると、信号のあるチャンネルだけをここに表示します。";
        ImFont* font=legacy_font(6);float tw=font->CalcTextSizeA(19*dpi,10000,0,title).x,hw=font->CalcTextSizeA(12*dpi,10000,0,hint).x;
        d->AddText(font,19*dpi,{p.x+(w-tw)*.5f,p.y+44*dpi},rgb(0xead9bf),title);d->AddText(font,19*dpi,{p.x+(w-tw)*.5f+1,p.y+44*dpi},rgb(0xead9bf),title);
        d->AddText(font,12*dpi,{p.x+(w-hw)*.5f,p.y+44*dpi+19*dpi+8*dpi},rgb(0xead9bf),hint);
        ImGui::Dummy({w,h});
        return;
    }
    std::vector<CardItem> items;
    for(int i:rows) {
        CardItem item;item.index=i;item.slot=tracker_.slots.count(i)?tracker_.slots.at(i):0;
        auto it=tracker_.recent.find(i);const bool ended=tracker_.ended(i);
        item.cell=ended?it->second.second:frame.cells[i];item.recent=ended?static_cast<float>(std::max(0.,it->second.first-now_)):-1.f;
        items.push_back(std::move(item));
    }
    std::sort(items.begin(),items.end(),[](const CardItem& a,const CardItem& b){return a.slot<b.slot;});
    renderer.draw_cards(frame,trace,scale,selected,&items);
}
}
