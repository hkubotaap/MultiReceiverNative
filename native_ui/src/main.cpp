/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "renderer.hpp"
#include "controller_client.hpp"
#include "console.hpp"
#include "cards_view.hpp"
#include "notifier.hpp"
#include "imgui_impl_dx11.h"
#include "imgui_impl_win32.h"
#include <windows.h>
#include <shellapi.h>
#include <psapi.h>
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstring>
#include <exception>
#include <fstream>
#include <functional>
#include <iomanip>
#include <memory>
#include <numeric>
#include <stdexcept>

extern IMGUI_IMPL_API LRESULT ImGui_ImplWin32_WndProcHandler(HWND,UINT,WPARAM,LPARAM);
namespace {
using namespace t98;
using Clock=std::chrono::steady_clock;
UINT resize_width=0,resize_height=0;
float requested_dpi=0;
NoticeTray* notice_tray=nullptr;   // receives the tray icon's callback messages
// While the mouse holds the title bar / a border, Windows runs a modal loop inside DefWindowProc and the
// main loop stalls. A timer fires inside that loop and renders one frame through this hook.
std::function<void()> modal_frame;
constexpr UINT_PTR MODAL_TIMER=0x7398;
LRESULT WINAPI window_proc(HWND hwnd,UINT message,WPARAM w,LPARAM l) {
    if(ImGui_ImplWin32_WndProcHandler(hwnd,message,w,l)) return 1;
    switch(message) {
    case WM_ENTERSIZEMOVE: SetTimer(hwnd,MODAL_TIMER,8,nullptr);break;
    case WM_EXITSIZEMOVE: KillTimer(hwnd,MODAL_TIMER);break;
    case WM_NCLBUTTONDOWN: {
        SetTimer(hwnd,MODAL_TIMER,8,nullptr);
        LRESULT result=DefWindowProcW(hwnd,message,w,l);   // returns when the press/drag ends
        KillTimer(hwnd,MODAL_TIMER);return result; }
    case WM_TIMER: if(w==MODAL_TIMER){if(modal_frame)modal_frame();return 0;}break;
    case WM_SIZE: if(w!=SIZE_MINIMIZED){resize_width=LOWORD(l);resize_height=HIWORD(l);}return 0;
    case WM_DPICHANGED: {
        requested_dpi=HIWORD(w)/96.f;auto* rect=reinterpret_cast<RECT*>(l);
        SetWindowPos(hwnd,nullptr,rect->left,rect->top,rect->right-rect->left,rect->bottom-rect->top,SWP_NOZORDER|SWP_NOACTIVATE);return 0; }
    case WM_SYSCOMMAND: if((w&0xfff0)==SC_KEYMENU)return 0;break;
    case NoticeTray::CALLBACK_MESSAGE: if(notice_tray)notice_tray->on_tray_message(l);return 0;
    case WM_DESTROY:PostQuitMessage(0);return 0;
    }
    return DefWindowProcW(hwnd,message,w,l);
}

std::string utf8(const std::wstring& text) {
    int size=WideCharToMultiByte(CP_UTF8,0,text.data(),static_cast<int>(text.size()),nullptr,0,nullptr,nullptr);
    std::string result(size,'\0');WideCharToMultiByte(CP_UTF8,0,text.data(),static_cast<int>(text.size()),result.data(),size,nullptr,nullptr);return result;
}
struct Options {
    std::filesystem::path replay,report,capture;
    bool benchmark=false,software=false,self_test=false,card_gallery=false,controller_test=false;
    std::string endpoint,token;
    int frames=240,width=1500,height=940,settings_tab=-1,audio_tab=-1,tools_tab=-1,perf_tab=-1,usage_tab=-1;
    bool cleanup=false,gain_monitor=false,patrol=false,eye=false,compare=false,dqpsk=false,usage_bulk=false,bands=false;
    float scale=0;
};
Options options() {
    wchar_t executable[32768];GetModuleFileNameW(nullptr,executable,32768);
    Options o;o.replay=std::filesystem::path(executable).parent_path().parent_path()/L"data/demo.t98ui";
    int count=0;auto** args=CommandLineToArgvW(GetCommandLineW(),&count);
    if(!args)throw std::runtime_error("Cannot parse arguments");
    try {
        for(int i=1;i<count;++i) {
            std::wstring arg=args[i];
            auto value=[&]()->std::wstring{if(++i>=count)throw std::runtime_error("Missing argument value");return args[i];};
            if(arg==L"--replay")o.replay=value();
            else if(arg==L"--connect")o.endpoint=utf8(value());
            else if(arg==L"--token")o.token=utf8(value());
            else if(arg==L"--self-test-controller"){o.controller_test=true;o.benchmark=true;}
            else if(arg==L"--report")o.report=value();
            else if(arg==L"--capture")o.capture=value();
            else if(arg==L"--benchmark")o.benchmark=true;
            else if(arg==L"--card-gallery"){o.card_gallery=true;o.benchmark=true;}
            else if(arg==L"--software")o.software=true;
            else if(arg==L"--self-test-ui"){o.self_test=true;o.benchmark=true;}
            else if(arg==L"--frames")o.frames=std::stoi(value());
            else if(arg==L"--width")o.width=std::stoi(value());
            else if(arg==L"--height")o.height=std::stoi(value());
            else if(arg==L"--scale")o.scale=std::stof(value());
            else if(arg==L"--settings-tab")o.settings_tab=std::stoi(value());   // capture a given settings tab
            else if(arg==L"--audio-tab")o.audio_tab=std::stoi(value());
            else if(arg==L"--tools-tab")o.tools_tab=std::stoi(value());
            else if(arg==L"--perf-tab")o.perf_tab=std::stoi(value());           // open 処理状況モニタ on a tab (captures)
            else if(arg==L"--usage-tab")o.usage_tab=std::stoi(value());         // open 利用監視 on a tab (captures)
            else if(arg==L"--bands")o.bands=true;                               // open 帯域の管理 (captures)
            else if(arg==L"--usage-bulk")o.usage_bulk=true;                     // まとめて許可に追加 waits for the controller's proposals (captures)
            else if(arg==L"--dqpsk-analysis")o.dqpsk=true;                      // open データ受信の解析 (captures)
            else if(arg==L"--gain-compare")o.compare=true;                      // open ゲイン比較 (captures)
            else if(arg==L"--eye")o.eye=true;                                   // open アイパターン (captures)
            else if(arg==L"--patrol")o.patrol=true;                             // open 帯域の巡回 (captures)
            else if(arg==L"--cleanup")o.cleanup=true;                           // open データ整理 (captures)
            else if(arg==L"--gain-monitor")o.gain_monitor=true;                 // open ゲインの動き (captures)         // open 音声設定 on a tab (captures)
            else throw std::runtime_error("Unknown option: "+utf8(arg));
        }
    } catch(...) {LocalFree(args);throw;}
    LocalFree(args);
    if(o.frames<30||o.frames>100000||o.width<640||o.height<480||o.width>7680||o.height>4320
       ||!std::isfinite(o.scale)||o.scale<0||o.scale>4)throw std::runtime_error("Arguments outside supported bounds");
    if(o.controller_test&&o.endpoint.empty())throw std::runtime_error("Controller test requires a mock endpoint");
    return o;
}

struct Graphics {
    ComPtr<ID3D11Device> device;ComPtr<ID3D11DeviceContext> context;
    ComPtr<IDXGISwapChain> swap;ComPtr<ID3D11RenderTargetView> target;
    ComPtr<ID3D11Query> begin,end,disjoint;
    std::string adapter;bool software=false;
    unsigned resize_count=0;
    Graphics(HWND hwnd,bool force_software) {
        DXGI_SWAP_CHAIN_DESC d{};d.BufferCount=2;d.BufferDesc.Format=DXGI_FORMAT_R8G8B8A8_UNORM;
        d.BufferUsage=DXGI_USAGE_RENDER_TARGET_OUTPUT;d.OutputWindow=hwnd;d.SampleDesc.Count=1;d.Windowed=TRUE;
        d.SwapEffect=DXGI_SWAP_EFFECT_DISCARD;
        const D3D_FEATURE_LEVEL levels[]={D3D_FEATURE_LEVEL_11_0,D3D_FEATURE_LEVEL_10_0};D3D_FEATURE_LEVEL actual;
        auto create=[&](D3D_DRIVER_TYPE type){return D3D11CreateDeviceAndSwapChain(nullptr,type,nullptr,0,levels,2,
            D3D11_SDK_VERSION,&d,&swap,&device,&actual,&context);};
        HRESULT hr=create(force_software?D3D_DRIVER_TYPE_WARP:D3D_DRIVER_TYPE_HARDWARE);
        software=force_software;
        if(FAILED(hr)&&!force_software){hr=create(D3D_DRIVER_TYPE_WARP);software=true;}
        check(hr,"Create Direct3D 11 device");
        ComPtr<IDXGIDevice> dxgi;ComPtr<IDXGIAdapter> a;DXGI_ADAPTER_DESC desc{};
        check(device.As(&dxgi),"Get DXGI device");check(dxgi->GetAdapter(&a),"Get GPU adapter");check(a->GetDesc(&desc),"Get GPU name");adapter=utf8(desc.Description);
        make_target();
        D3D11_QUERY_DESC q{D3D11_QUERY_TIMESTAMP,0};check(device->CreateQuery(&q,&begin),"Create GPU timer");check(device->CreateQuery(&q,&end),"Create GPU timer");
        q.Query=D3D11_QUERY_TIMESTAMP_DISJOINT;check(device->CreateQuery(&q,&disjoint),"Create GPU frequency query");
    }
    void make_target(){ComPtr<ID3D11Texture2D> buffer;check(swap->GetBuffer(0,IID_PPV_ARGS(&buffer)),"Get backbuffer");check(device->CreateRenderTargetView(buffer.Get(),nullptr,&target),"Create backbuffer target");}
    void resize(UINT width,UINT height){context->OMSetRenderTargets(0,nullptr,nullptr);target.Reset();check(swap->ResizeBuffers(0,width,height,DXGI_FORMAT_UNKNOWN,0),"Resize backbuffer");make_target();++resize_count;}
    void timer_begin(){context->Begin(disjoint.Get());context->End(begin.Get());}
    template<class T> void result(ID3D11Query* q,T& data){
        const auto deadline=Clock::now()+std::chrono::seconds(5);
        HRESULT hr;
        while((hr=context->GetData(q,&data,sizeof(T),D3D11_ASYNC_GETDATA_DONOTFLUSH))==S_FALSE){
            if(Clock::now()>deadline)throw std::runtime_error("GPU timer timed out");Sleep(0);
        }
        check(hr,"Read GPU timer");
    }
    double timer_end(){context->End(end.Get());context->End(disjoint.Get());context->Flush();
        D3D11_QUERY_DATA_TIMESTAMP_DISJOINT info{};UINT64 first=0,last=0;
        result(disjoint.Get(),info);result(begin.Get(),first);result(end.Get(),last);
        return info.Disjoint?0:1000.*static_cast<double>(last-first)/static_cast<double>(info.Frequency);
    }
    void capture(const std::filesystem::path& path){
        ComPtr<ID3D11Texture2D> buffer,staging;check(swap->GetBuffer(0,IID_PPV_ARGS(&buffer)),"Capture backbuffer");
        D3D11_TEXTURE2D_DESC d{};buffer->GetDesc(&d);d.Usage=D3D11_USAGE_STAGING;d.BindFlags=0;d.CPUAccessFlags=D3D11_CPU_ACCESS_READ;
        check(device->CreateTexture2D(&d,nullptr,&staging),"Create capture staging texture");context->CopyResource(staging.Get(),buffer.Get());
        D3D11_MAPPED_SUBRESOURCE data{};check(context->Map(staging.Get(),0,D3D11_MAP_READ,0,&data),"Read capture pixels");
        std::vector<uint8_t> pixels(d.Width*d.Height*4);
        for(UINT y=0;y<d.Height;++y)for(UINT x=0;x<d.Width;++x){auto* source=static_cast<const uint8_t*>(data.pData)+y*data.RowPitch+x*4;auto* dest=pixels.data()+(y*d.Width+x)*4;
            dest[0]=source[2];dest[1]=source[1];dest[2]=source[0];dest[3]=255;}
        context->Unmap(staging.Get(),0);
        BITMAPFILEHEADER file{};file.bfType=0x4d42;file.bfOffBits=sizeof(file)+sizeof(BITMAPINFOHEADER);file.bfSize=file.bfOffBits+static_cast<DWORD>(pixels.size());
        BITMAPINFOHEADER info{};info.biSize=sizeof(info);info.biWidth=d.Width;info.biHeight=-static_cast<LONG>(d.Height);info.biPlanes=1;info.biBitCount=32;info.biCompression=BI_RGB;
        std::ofstream stream(path,std::ios::binary);stream.write(reinterpret_cast<char*>(&file),sizeof(file));stream.write(reinterpret_cast<char*>(&info),sizeof(info));stream.write(reinterpret_cast<char*>(pixels.data()),pixels.size());
        if(!stream)throw std::runtime_error("Cannot write capture");
    }
};

double percentile(std::vector<double> values,double q){if(values.empty())return 0;std::sort(values.begin(),values.end());return values[static_cast<size_t>((values.size()-1)*q)];}
uint64_t cpu_time(){FILETIME created,exit,kernel,user;GetProcessTimes(GetCurrentProcess(),&created,&exit,&kernel,&user);
    ULARGE_INTEGER k{},u{};k.LowPart=kernel.dwLowDateTime;k.HighPart=kernel.dwHighDateTime;u.LowPart=user.dwLowDateTime;u.HighPart=user.dwHighDateTime;return k.QuadPart+u.QuadPart;}

Replay blank_trace() {
    std::vector<uint8_t> bytes;
    auto append=[&](auto value){auto* p=reinterpret_cast<const uint8_t*>(&value);bytes.insert(bytes.end(),p,p+sizeof(value));};
    const char magic[]="T98UI001";bytes.insert(bytes.end(),magic,magic+8);
    append(uint16_t(1));append(uint16_t(1));append(uint32_t(16));append(uint32_t(1));append(uint32_t(0));append(351293750.);append(800000.);
    append(uint16_t(1));append(uint16_t(1));bytes.insert(bytes.end(),8,0);append(351293750.);append(0.);
    bytes.insert(bytes.end(),4,0);append(-1.f);append(uint16_t(65535));append(uint16_t(65535));bytes.insert(bytes.end(),16,0);
    for(int i=0;i<16;++i)append(-120.f);
    return Replay(std::move(bytes));
}

int run(const Options& opt) {
    Replay trace=opt.endpoint.empty()?Replay(opt.replay):blank_trace();
    std::unique_ptr<ControllerClient> client;
    if(!opt.endpoint.empty())client=std::make_unique<ControllerClient>(opt.endpoint,opt.token);
    nlohmann::json status;std::uint64_t status_seen=0;bool has_snapshot=false;unsigned snapshots=0;int controller_step=0;
    ConsoleState console;console.select_tab=opt.settings_tab;console.tools_open=opt.tools_tab>=0;console.select_tools_tab=opt.tools_tab;console.audio.open=opt.audio_tab>=0;console.audio.select_tab=opt.audio_tab;console.perf.open=opt.perf_tab>=0;console.perf.select_tab=opt.perf_tab;console.usage.open=opt.usage_tab>=0;console.usage.select_tab=opt.usage_tab;console.cleanup.open=opt.cleanup;console.gain_monitor.open=opt.gain_monitor;console.patrol.open=opt.patrol;console.eye.open=opt.eye;console.compare.open=opt.compare;console.profile_tools.dqpsk_window.open=opt.dqpsk;console.usage.bulk_open=opt.usage_bulk;console.bands.open=opt.bands;CardsView cards_view;HistorySelection history_selection;int last_selected=0;
    ImGui_ImplWin32_EnableDpiAwareness();
    float dpi=opt.scale?opt.scale:ImGui_ImplWin32_GetDpiScaleForMonitor(MonitorFromPoint({0,0},MONITOR_DEFAULTTOPRIMARY));
    WNDCLASSEXW wc{sizeof(wc),CS_CLASSDC,window_proc,0,0,GetModuleHandleW(nullptr),nullptr,LoadCursor(nullptr,IDC_ARROW),nullptr,nullptr,L"T98NativePreview",nullptr};
    if(!RegisterClassExW(&wc))throw std::runtime_error("Cannot register native window");
    RECT rect{0,0,opt.width,opt.height};AdjustWindowRectEx(&rect,WS_OVERLAPPEDWINDOW,FALSE,0);
    HWND hwnd=CreateWindowExW(0,wc.lpszClassName,L"MultiReceiver Native Preview — 表示データ再生",WS_OVERLAPPEDWINDOW,
                             CW_USEDEFAULT,CW_USEDEFAULT,rect.right-rect.left,rect.bottom-rect.top,nullptr,nullptr,wc.hInstance,nullptr);
    if(!hwnd)throw std::runtime_error("Cannot create native window");
    if(client)SetWindowTextW(hwnd,L"MultiReceiver Native");
    // Notices pop up only in normal use; hidden test/benchmark windows record them without a toast or sound.
    std::unique_ptr<NoticeTray> tray;if(client){tray=std::make_unique<NoticeTray>(hwnd,!opt.benchmark);notice_tray=tray.get();}
    // The controller adds this window to the 処理状況モニタ CPU rows.
    if(client)client->command({{"action","window"},{"pid",static_cast<long long>(GetCurrentProcessId())}});
    Graphics graphics(hwnd,opt.software);resize_width=resize_height=0;
    IMGUI_CHECKVERSION();ImGui::CreateContext();auto& io=ImGui::GetIO();io.IniFilename=nullptr;io.LogFilename=nullptr;io.ConfigFlags|=ImGuiConfigFlags_NavEnableKeyboard;
    ImGui::StyleColorsDark();auto& style=ImGui::GetStyle();style.FontSizeBase=15;style.FontScaleDpi=dpi;style.ScaleAllSizes(dpi);style.WindowBorderSize=0;
    style.Colors[ImGuiCol_WindowBg]={11/255.f,10/255.f,13/255.f,1};style.Colors[ImGuiCol_ChildBg]={7/255.f,6/255.f,10/255.f,1};
    style.Colors[ImGuiCol_CheckMark]={1,.60f,.12f,1};
    style.Colors[ImGuiCol_Header]={.067f,.059f,.078f,1};
    style.Colors[ImGuiCol_HeaderHovered]={.17f,.14f,.10f,1};
    style.Colors[ImGuiCol_HeaderActive]={.29f,.20f,.11f,1};
    ui::style_controls(style,dpi);
    style.Colors[ImGuiCol_SliderGrab]={1,.60f,.12f,1};style.Colors[ImGuiCol_SliderGrabActive]={1,.70f,.30f,1};style.Colors[ImGuiCol_Text]={.92f,.85f,.75f,1};
    install_legacy_fonts();
    if(!ImGui_ImplWin32_Init(hwnd)||!ImGui_ImplDX11_Init(graphics.device.Get(),graphics.context.Get()))throw std::runtime_error("Cannot initialize native UI backend");
    auto renderer=std::make_unique<Renderer>(graphics.device.Get(),graphics.context.Get(),static_cast<unsigned>(trace.frame(0).spectrum.size()),static_cast<unsigned>(trace.channels().size()));
    if(!opt.benchmark){ShowWindow(hwnd,SW_SHOWDEFAULT);UpdateWindow(hwnd);}
    bool done=false,playing=true,rf_history=true,channel_history=true;int selected=0,current=-1,seek=0;
    float zoom=1.f,speed=1;bool zoom_loaded=false;char memo[256]={};double play_time=0;auto last=Clock::now();
    std::vector<double> cpu,gpu;int iterations=0;uint64_t start_cpu=cpu_time();auto started=Clock::now();
    Frame frame=trace.frame(0);
    bool in_step=false;std::exception_ptr step_error;
    auto frame_step=[&](bool input) {
        if(!opt.benchmark&&IsIconic(hwnd)){if(client)eye_window_visible(*client,console.eye,false);MsgWaitForMultipleObjectsEx(0,nullptr,100,QS_ALLINPUT,MWMO_INPUTAVAILABLE);last=Clock::now();return;}
        if(resize_width&&resize_height){graphics.resize(resize_width,resize_height);resize_width=resize_height=0;}
        if(requested_dpi>0){style.ScaleAllSizes(requested_dpi/dpi);dpi=requested_dpi;style.FontScaleDpi=dpi;requested_dpi=0;}
        if(opt.self_test&&iterations==40){SetWindowPos(hwnd,nullptr,0,0,1050,720,SWP_NOMOVE|SWP_NOZORDER|SWP_NOACTIVATE);}
        if(opt.self_test&&iterations==80){style.ScaleAllSizes(1.5f/dpi);dpi=1.5f;style.FontScaleDpi=dpi;zoom=.7f;}
        if(opt.self_test&&iterations==120){SetWindowPos(hwnd,nullptr,0,0,opt.width,opt.height,SWP_NOMOVE|SWP_NOZORDER|SWP_NOACTIVATE);}
        auto now=Clock::now();double elapsed=std::chrono::duration<double>(now-last).count();last=now;
        if(!client&&opt.benchmark)seek=iterations%static_cast<int>(trace.count());
        else if(!client) {
            if(playing)play_time+=elapsed*speed;
            if(play_time>trace.time(trace.count()-1)+.1){play_time=0;current=-1;renderer->reset();}
            seek=std::max(0,current);
            while(seek+1<static_cast<int>(trace.count())&&trace.time(seek+1)<=play_time)++seek;
        }
        auto cpu_start=Clock::now();if(opt.benchmark)graphics.timer_begin();
        if(!client&&seek<current){renderer->reset();current=-1;}
        if(!client&&seek!=current){
            // A display-only backlog is bounded to the visible history duration.
            if(seek-current>150){renderer->reset();current=seek-150;}
            for(int index=current+1;index<=seek;++index){frame=trace.frame(index);renderer->update(frame);}
            current=seek;
        }
        if(client) {
            client->status_if_changed(status,status_seen);auto bytes=client->snapshot();
            tray->update(status,std::chrono::duration<double>(Clock::now().time_since_epoch()).count());
            console.perf.frame(std::chrono::duration<double>(Clock::now().time_since_epoch()).count());
            if(!bytes.empty()) {
                Replay next(std::move(bytes));auto next_frame=next.frame(0);
                bool changed=next.channels().size()!=trace.channels().size()||next_frame.spectrum.size()!=frame.spectrum.size()||next.center()!=trace.center()||next.rate()!=trace.rate();
                if(!changed)for(size_t i=0;i<next.channels().size();++i){const auto&a=next.channels()[i];const auto&b=trace.channels()[i];
                    if(a.slot!=b.slot||a.number!=b.number||a.group!=b.group||a.frequency!=b.frequency){changed=true;break;}}
                if(changed){renderer=std::make_unique<Renderer>(graphics.device.Get(),graphics.context.Get(),static_cast<unsigned>(next_frame.spectrum.size()),static_cast<unsigned>(next.channels().size()));selected=0;history_selection={};cards_view.reset();}
                else if(next_frame.seconds<frame.seconds)renderer->reset();
                trace=std::move(next);frame=std::move(next_frame);renderer->update(frame);has_snapshot=true;++snapshots;
            }
            if(opt.controller_test) {
                if(status.value("state","")=="disconnected")throw std::runtime_error("Mock controller disconnected");
                if(status.contains("mock")&&status.value("state","")!="connecting"&&!status.value("mock",false))throw std::runtime_error("Automatic controller test requires mock=true");
                auto state=status.value("state","");
                if(controller_step==0&&status.value("mock",false)&&state=="stopped"){client->command({{"action","start"}});controller_step=1;}
                else if(controller_step==1&&state=="running"&&status.value("has_data",false)){client->command({{"action","gain"},{"value",42.},{"auto",false}});client->command({{"action","squelch"},{"value",-63.}});controller_step=2;}
                else if(controller_step==2&&status.value("gain",0.)==42.&&status.value("squelch",0.)==-63.&&!status.value("auto_gain",true)&&snapshots>=3&&renderer->history_column>0)controller_step=10;
                // Right-click the 4th history column, then pick 受信・録音から除外 in the role menu (simulated ImGui input).
                else if(controller_step>=10&&controller_step<20) {
                    const float x=renderer->history_origin.x+renderer->history_left+renderer->history_column*3.5f,y=renderer->history_origin.y+renderer->history_header+10*dpi;
                    if(controller_step==10){io.AddMousePosEvent(x,y);controller_step=11;}
                    else if(controller_step==11){io.AddMouseButtonEvent(1,true);controller_step=12;}
                    else if(controller_step==12){io.AddMouseButtonEvent(1,false);controller_step=13;}
                    else if(controller_step==13&&role_menu_open){io.AddMousePosEvent(role_menu_probe.x,role_menu_probe.y);controller_step=14;}
                    else if(controller_step==14){io.AddMouseButtonEvent(0,true);controller_step=15;}
                    else if(controller_step==15){io.AddMouseButtonEvent(0,false);controller_step=16;}
                    else if(controller_step==16&&status.contains("roles")) {
                        for(const auto& slot:status["roles"]["exclude"])if(slot==trace.channels()[3].slot){client->command({{"action","stop"}});controller_step=3;}
                    }
                }
                else if(controller_step==3&&state=="stopped"&&!status.value("has_data",true)){controller_step=4;}
            }
        }
        ImGui_ImplDX11_NewFrame();ImGui_ImplWin32_NewFrame();
        if(opt.self_test||opt.controller_test)io.AddFocusEvent(true); // Internal hidden-window input test, not OS input.
        if(opt.self_test&&iterations==6)io.AddInputCharactersUTF8("日本語");
        ImGui::NewFrame();
        const auto* viewport=ImGui::GetMainViewport();ImGui::SetNextWindowPos(viewport->WorkPos);ImGui::SetNextWindowSize(viewport->WorkSize);
        // MainWindow root layout: 20/18/20/14 margins (the status bar sits in the bottom margin).
        if(client)ImGui::PushStyleVar(ImGuiStyleVar_WindowPadding,{20,18});   // Qt layout px (not DPI-scaled in Qt 5)
        ImGui::Begin("MultiReceiver",nullptr,ImGuiWindowFlags_NoDecoration|ImGuiWindowFlags_NoMove|ImGuiWindowFlags_NoSavedSettings|ImGuiWindowFlags_NoBringToFrontOnFocus);
        if(client)ImGui::PopStyleVar();
        if(opt.card_gallery)renderer->draw_cards(frame,trace,dpi,selected);
        else {
        // Connected: everything above the status bar scrolls, so the status bar (and the notices it
        // shows) stays at the bottom however tall the settings panel gets.
        if(client){ImGui::PushStyleColor(ImGuiCol_ChildBg,ImVec4(0,0,0,0));ImGui::BeginChild("body",{0,-status_bar_height(dpi)});ImGui::PopStyleColor();}
        if(client) {
            const float gap=std::max(0.f,14*dpi-ImGui::GetStyle().ItemSpacing.y);
            draw_console(*client,status,dpi,console);ImGui::Dummy({0,gap});
            if(console.settings_open){draw_settings_panel(*client,status,dpi,console);ImGui::Dummy({0,gap});}
            if(status.contains("processes")&&!status["processes"].empty()){draw_process_strip(status,dpi);ImGui::Dummy({0,gap});}
            cards_view.update(frame,std::chrono::duration<double>(Clock::now().time_since_epoch()).count());
            draw_history_header(cards_view.active_count(),static_cast<int>(frame.cells.size()),cards_view.recent_count(),dpi);
        }
        else {
        ImGui::TextColored({1,.62f,.18f,1},"表示データの再生 — RF接続なし");ImGui::SameLine();
        if(ui::button(playing?"一時停止":"再生"))playing=!playing;
        ImGui::SameLine();if(ui::button("先頭へ")){play_time=0;current=-1;renderer->reset();}
        ImGui::SameLine();ImGui::SetNextItemWidth(110*dpi);ImGui::SliderFloat("速度",&speed,.25f,4,"%.2fx");
        ImGui::SameLine();ImGui::Text("%zu ch  %.1f / %.1f s",trace.channels().size(),frame.seconds,trace.time(trace.count()-1));
        int position=current;ImGui::SetNextItemWidth(240*dpi);
        if(ImGui::SliderInt("再生位置",&position,0,static_cast<int>(trace.count())-1)){play_time=trace.time(position);current=-1;renderer->reset();}
        }
        // Connected mode uses the Qt application font (MS UI Gothic 9 pt) as the console does.
        if(client)ImGui::PushFont(legacy_font(6),12.f);
        // A frame-delivery client receives no IQ: no spectrum or RF history to show, so they are left out.
        const std::string no_iq=client?status.value("spectrum_note",""):"";
        if(no_iq.empty()){fusion_checkbox("RF履歴",&rf_history);ImGui::SameLine();}
        fusion_checkbox("受信履歴",&channel_history);
        ImGui::SameLine();ImGui::SetNextItemWidth(100*dpi);
        // The connected window keeps the zoom (status view.card_zoom, 0.1–1.2): read once, saved when the slider is let go.
        if(client&&!zoom_loaded&&status.contains("view")&&status["view"].is_object()){zoom=status["view"].value("card_zoom",1.f);zoom_loaded=true;}
        ImGui::SliderFloat("カード倍率",&zoom,.1f,1.2f,"%.2f",ImGuiSliderFlags_AlwaysClamp);
        if(client&&ImGui::IsItemDeactivatedAfterEdit())client->command({{"action","view"},{"name","card_zoom"},{"value",std::round(zoom*100)/100}});
        if(client)ImGui::PopFont();
        if(!client) {
        ImGui::SameLine();ImGui::SetNextItemWidth(150*dpi);
        if(opt.self_test&&iterations==3)ImGui::SetKeyboardFocusHere();
        ImGui::InputText("メモ",memo,sizeof(memo));
        ImGui::Text("描画 %.2f ms  |  背景 %u 枚  |  履歴転送 %.1f KiB",io.Framerate>0?1000/io.Framerate:0,renderer->cached_cards(),renderer->uploaded_bytes/1024.);
        }
        if(!client||has_snapshot) {
        const float plot_scale=client?std::clamp((ImGui::GetContentRegionAvail().y/dpi-280.f)/390.f,.35f,1.f):1.f;
        renderer->align_to_history=channel_history;
        if(no_iq.empty()) {
            if(ImGui::CollapsingHeader("スペクトラム",ImGuiTreeNodeFlags_DefaultOpen))renderer->draw_spectrum(frame,trace,95*dpi*plot_scale,selected);
            if(rf_history)renderer->draw_waterfall(115*dpi*plot_scale,false,trace,selected,client?&history_selection:nullptr);
        } else {
            ImGui::PushFont(legacy_font(6),12.f);
            ImGui::TextColored(ImVec4(.61f,.53f,.41f,1),"%s",no_iq.c_str());
            ImGui::PopFont();
        }
        std::vector<uint8_t> roles;if(client)roles=channel_roles(status,trace);
        // Clicks on the spectrum or cards select a single channel, as Qt's select_channel().
        // Clicking a call notice selects its channel, as Qt's _on_notice_clicked.
        if(tray)if(int slot=tray->take_clicked_slot();slot>=0)for(size_t i=0;i<trace.channels().size();++i)if(static_cast<int>(trace.channels()[i].slot)==slot){selected=static_cast<int>(i);history_selection.indices={selected};history_selection.anchor=selected;}
        if(selected!=last_selected&&!history_selection.contains(selected)){history_selection.indices={selected};history_selection.anchor=selected;}
        if(channel_history){
            if(client)ImGui::PushFont(legacy_font(6),12.f);
            ImGui::TextUnformatted("チャンネル受信履歴（新しい状態が上）");
            if(client&&std::any_of(roles.begin(),roles.end(),[](uint8_t r){return r&RoleRecord;})) {   // 自動記録の監視対象の凡例
                const bool off=std::any_of(roles.begin(),roles.end(),[](uint8_t r){return r&RoleRecordOff;});
                ImGui::SameLine();ImGui::TextColored(off?ImVec4(.88f,.24f,.24f,.55f):ImVec4(.88f,.24f,.24f,1.f),"%s",off?"　● 自動記録の対象（現在は無効）":"　● 自動記録の対象");
            }
            if(client)ImGui::PopFont();
            renderer->draw_waterfall(180*dpi*plot_scale,true,trace,selected,client?&history_selection:nullptr,client?&roles:nullptr);}
        if(client)draw_role_menu(*client,status,trace,history_selection,roles,dpi);
        last_selected=selected;
        const auto& meta=trace.channels()[selected];const auto& cell=frame.cells[selected];
        if(client)ImGui::PushFont(legacy_font(6),12.f);
        if(client&&history_selection.indices.size()>1)ImGui::TextUnformatted(selection_text(trace,history_selection).c_str());
        else if(cell.crc<0)ImGui::Text("選択 %s CH%02u  %.5f MHz  CRC --  CSM %s",meta.group.c_str(),meta.number,meta.frequency/1e6,cell.csm.c_str());
        else ImGui::Text("選択 %s CH%02u  %.5f MHz  CRC %.1f %%  CSM %s",meta.group.c_str(),meta.number,meta.frequency/1e6,cell.crc,cell.csm.c_str());
        if(client)ImGui::PopFont();
        if(client) {
            if(cards_view.draw_bar(*client,status,dpi)) {
                ImGui::BeginChild("cards",{0,std::max(ImGui::GetContentRegionAvail().y,120*dpi)},ImGuiChildFlags_None,ImGuiWindowFlags_HorizontalScrollbar);
                cards_view.draw(*renderer,frame,trace,status.value("state","")=="running",zoom*dpi,dpi,selected);ImGui::EndChild();
            }
        } else {
        ImGui::BeginChild("cards",{0,0},ImGuiChildFlags_None,ImGuiWindowFlags_HorizontalScrollbar);
        if(opt.self_test&&iterations>=140)ImGui::SetScrollY(ImGui::GetScrollMaxY());
        renderer->draw_cards(frame,trace,zoom*dpi,selected);ImGui::EndChild();
        }
        }
        if(client)ImGui::EndChild();
        if(client){draw_status_bar(status,dpi,tray->line(std::chrono::duration<double>(Clock::now().time_since_epoch()).count()));
            ImGui::PushFont(legacy_font(6),12.f);draw_perf_status_button(status,dpi,console.perf);ImGui::PopFont();}
        }
        ImGui::End();
        if(client)draw_audio_window(*client,status,dpi,console.audio);   // tool windows float above the main window
        if(client)draw_tools_window(*client,status,dpi,console);
        if(client)draw_web_window(*client,status,dpi,console);
        if(client)sync_radio_bench_view(*client,console.audio);
        if(client)draw_perf_window(*client,status,dpi,console.perf);
        if(client)draw_usage_window(*client,status,dpi,console.usage);
        if(client)draw_cleanup_window(*client,status,dpi,console.cleanup);
        if(client)draw_gain_window(*client,status,dpi,console);
        if(client)draw_patrol_window(*client,status,dpi,console.patrol);
        if(client)draw_dqpsk_window(*client,status,dpi,console.profile_tools.dqpsk_window);
        if(client)draw_band_window(*client,status,dpi,console.bands);
        if(client)draw_compare_window(*client,status,dpi,console.compare);
        if(client)draw_eye_window(*client,status,dpi,graphics.device.Get(),graphics.context.Get(),console.eye);
        ImGui::Render();
        ID3D11RenderTargetView* targets[]={graphics.target.Get()};graphics.context->OMSetRenderTargets(1,targets,nullptr);
        const float clear[]={.043f,.039f,.051f,1};graphics.context->ClearRenderTargetView(graphics.target.Get(),clear);
        ImGui_ImplDX11_RenderDrawData(ImGui::GetDrawData());
        double cpu_ms=std::chrono::duration<double,std::milli>(Clock::now()-cpu_start).count();
        if(opt.benchmark){double gpu_ms=graphics.timer_end();if(iterations>=20){cpu.push_back(cpu_ms);gpu.push_back(gpu_ms);}}
        else {HRESULT hr=graphics.swap->Present(1,0);
            if(hr==DXGI_STATUS_OCCLUDED)MsgWaitForMultipleObjectsEx(0,nullptr,100,QS_ALLINPUT,MWMO_INPUTAVAILABLE);else check(hr,"Present native GUI");}
        if(opt.controller_test)Sleep(10);
        ++iterations;
        if(opt.benchmark&&iterations>=opt.frames){done=true;return;}
        if(!client&&!opt.benchmark&&!playing&&!input)MsgWaitForMultipleObjectsEx(0,nullptr,50,QS_ALLINPUT,MWMO_INPUTAVAILABLE);
    };
    // Frames rendered from the modal move/size loop must not re-enter a running frame or leak exceptions into the OS.
    modal_frame=[&]{if(in_step||done)return;in_step=true;try{frame_step(true);}catch(...){step_error=std::current_exception();done=true;}in_step=false;};
    while(!done) {
        MSG message;bool input=false;
        while(PeekMessageW(&message,nullptr,0,0,PM_REMOVE)){TranslateMessage(&message);DispatchMessageW(&message);input=true;if(message.message==WM_QUIT)done=true;}
        if(step_error)break;
        if(done)break;
        in_step=true;
        try{frame_step(input);}catch(...){in_step=false;modal_frame=nullptr;throw;}
        in_step=false;
    }
    modal_frame=nullptr;
    if(step_error)std::rethrow_exception(step_error);
    if(opt.controller_test&&controller_step!=4)throw std::runtime_error("Controller start/control/stop test did not complete (step "+std::to_string(controller_step)+")");
    bool input_ok=!opt.self_test||std::strstr(memo,"日本語")!=nullptr;
    if(!opt.capture.empty())graphics.capture(opt.capture);
    if(!opt.report.empty()) {
        PROCESS_MEMORY_COUNTERS memory{};GetProcessMemoryInfo(GetCurrentProcess(),&memory,sizeof(memory));
        double wall=std::chrono::duration<double>(Clock::now()-started).count();
        std::ofstream report(opt.report);
        report<<"{\n  \"backend\":\"C++/Dear ImGui/D3D11\",\n  \"adapter\":"<<std::quoted(graphics.adapter)
          <<",\n  \"software\":"<<(graphics.software?"true":"false")<<",\n  \"channels\":"<<trace.channels().size()
          <<",\n  \"frames\":"<<iterations<<",\n  \"warmup_frames\":20,\n  \"width\":"<<opt.width<<",\n  \"height\":"<<opt.height<<",\n  \"dpi_scale\":"<<dpi
          <<",\n  \"cpu_frame_median_ms\":"<<percentile(cpu,.5)<<",\n  \"cpu_frame_p95_ms\":"<<percentile(cpu,.95)
          <<",\n  \"gpu_frame_median_ms\":"<<percentile(gpu,.5)<<",\n  \"gpu_frame_p95_ms\":"<<percentile(gpu,.95)
          <<",\n  \"process_cpu_seconds\":"<<(cpu_time()-start_cpu)/1e7<<",\n  \"wall_seconds\":"<<wall
          <<",\n  \"working_set_bytes\":"<<memory.WorkingSetSize<<",\n  \"history_upload_bytes\":"<<renderer->uploaded_bytes
          <<",\n  \"history_uploaded_rows\":"<<renderer->uploaded_rows<<",\n  \"card_textures\":"<<renderer->cached_cards()
          <<",\n  \"resize_count\":"<<graphics.resize_count
          <<",\n  \"japanese_input_test\":"<<(opt.self_test?(input_ok?"true":"false"):"null")<<",\n  \"controller_self_test\":"<<(opt.controller_test?(controller_step==4?"true":"false"):"null")
          <<",\n  \"controller_snapshots\":"<<snapshots
          <<",\n  \"notices_shown\":"<<(tray?tray->shown():0)
          <<",\n  \"rf_connected\":"<<((client&&!status.value("mock",false)&&status.value("state","")=="running")?"true":"false")<<"\n}\n";
        if(!report)throw std::runtime_error("Cannot write report");
    }
    ImGui_ImplDX11_Shutdown();ImGui_ImplWin32_Shutdown();ImGui::DestroyContext();DestroyWindow(hwnd);UnregisterClassW(wc.lpszClassName,wc.hInstance);
    if(!input_ok)throw std::runtime_error("Japanese input test failed");
    if(opt.self_test&&graphics.resize_count<2)throw std::runtime_error("Resize test failed");
    return 0;
}
}

int WINAPI wWinMain(HINSTANCE,HINSTANCE,PWSTR,int) {
    Options opt;
    try {opt=options();return run(opt);}
    catch(const std::exception& error) {
        std::ofstream("native_ui_error.log")<<error.what()<<'\n';
        if(!opt.benchmark)MessageBoxA(nullptr,error.what(),"MultiReceiver Native Preview",MB_OK|MB_ICONERROR);
        return 1;
    }
}
