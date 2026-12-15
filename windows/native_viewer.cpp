// Native Win32 presentation, input collection and distinct-frame FPS accounting.
// Network authentication and source-epoch validation stay in the launcher.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#define UNICODE
#define _WIN32_WINNT 0x0602
#include <windows.h>
#include <windowsx.h>
#include <winsock2.h>
#include <ws2tcpip.h>
#include <dwmapi.h>
#include <bcrypt.h>
#include <dxgi1_2.h>
#include <algorithm>
#include <array>
#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <deque>
#include <mutex>
#include <map>
#include <thread>
#include <vector>

struct Receipt { uint64_t sequence,drawn,completed; unsigned char hash[32]; };
struct Snapshot { Receipt receipt;uint64_t captured,bytes;int width,height; };
struct Input { uint64_t sequence; uint32_t type,vk,scan,flags; double x,y; int32_t lines,clicks; wchar_t text[8]; };
struct TimedInput { Input event; uint64_t qpc_ns; uint32_t window; };
struct Timing { uint64_t sequence,qpc_ns,unix_ns,period_ns; };
struct WindowTile { uint32_t id;int x,y,width,height,screen_x,screen_y,level; };
// Xcode window levels at or above this are menus, popovers and the like (NSPopUpMenuWindowLevel is 101, NSStatusWindowLevel 25): shown
// borderless, without taking focus, at their place beside the main window, rather than as a separate window with a title bar and close box.
static constexpr int ATTACHED_LEVEL=20;
struct Image {
    uint64_t sequence=0;
    int width=0,height=0;
    std::vector<unsigned char> bytes;
    std::vector<WindowTile> tiles;
};
struct NativeWindow { HWND handle; int width=0,height=0; bool attached=false; };
static std::map<uint32_t,NativeWindow> native_windows;
static uint32_t main_window_id=0;
static bool tiled_windows=false,dark_chrome=false;
static std::atomic<bool> viewer_closing{false};
static size_t caption_fps=0;
static constexpr wchar_t XCODE_TITLE[]=L"Xcode | Lumenwing | 0 FPS";
static constexpr COLORREF XCODE_DARK_BACKGROUND=RGB(30,30,30);
static HICON large_icon=nullptr,small_icon=nullptr;
static std::mutex gate;
static Image pending,front,spare;
static Receipt snapshot_frame_receipt{};
static Snapshot snapshot{};
static std::vector<unsigned char> snapshot_pixels;
static std::deque<Receipt> receipts;
static std::deque<TimedInput> inputs;
static Input held_touch{};
static UINT32 contact_pointer=0;
static std::vector<Input> held_keys;
static int wheel_remainder=0;
static DWORD previous_click=0;
static Input previous_down{};
static std::thread ui;
static std::thread timing_worker;
static Timing timing{};
static bool timing_udp=false;
static sockaddr_in timing_destination{};
static std::array<unsigned char,32> timing_token{};
struct NativeClockTransport {
    SOCKET value=INVALID_SOCKET;
    bool initialized=false;
    ~NativeClockTransport(){if(value!=INVALID_SOCKET)closesocket(value);if(initialized)WSACleanup();}
};
static std::atomic<HWND> window{nullptr};
static std::atomic<bool> running{false},failed{false};
static HANDLE ready=nullptr;
static BCRYPT_ALG_HANDLE sha=nullptr;
static LARGE_INTEGER frequency;
static std::deque<uint64_t> samples;
static std::array<unsigned char,32> previous_hash{};
static bool have_hash=false,enable_input=false,simulator_input=false,test_window=false,gpu_window=false,snapshots=false;
struct GpuCompletion { uint64_t sequence;int width,height;std::array<unsigned char,32> hash; };
static std::deque<GpuCompletion> gpu_completions;
static uint64_t shown_sequence=0,last_draw=0;
static double last_interval=0;
static HDC backing=nullptr;static HBITMAP bitmap=nullptr;static HGDIOBJ previous_bitmap=nullptr;
static int backing_w=0,backing_h=0;
static uint64_t ticks() { LARGE_INTEGER value;QueryPerformanceCounter(&value);return value.QuadPart; }
static uint64_t nanoseconds(uint64_t value) {
    return value/frequency.QuadPart*1000000000ULL+(value%frequency.QuadPart)*1000000000ULL/frequency.QuadPart;
}
static void observe_vblank() {
    NativeClockTransport transport;WSADATA winsock{};
    transport.initialized=timing_udp && WSAStartup(MAKEWORD(2,2),&winsock)==0;
    if(transport.initialized){
        transport.value=socket(AF_INET,SOCK_DGRAM,IPPROTO_UDP);u_long nonblocking=1;
        if(transport.value!=INVALID_SOCKET && ioctlsocket(transport.value,FIONBIO,&nonblocking)){
            closesocket(transport.value);transport.value=INVALID_SOCKET;
        }
    }
    IDXGIFactory1 *factory=nullptr;IDXGIOutput *chosen=nullptr;
    if(FAILED(CreateDXGIFactory1(__uuidof(IDXGIFactory1),reinterpret_cast<void **>(&factory))))return;
    HMONITOR monitor=MonitorFromWindow(window,MONITOR_DEFAULTTOPRIMARY);
    for(UINT index=0;index<24 && !chosen;index++){
        IDXGIAdapter1 *adapter=nullptr;if(factory->EnumAdapters1(index,&adapter)!=S_OK)break;
        for(UINT output_index=0;output_index<24;output_index++){
            IDXGIOutput *output=nullptr;if(adapter->EnumOutputs(output_index,&output)!=S_OK)break;
            DXGI_OUTPUT_DESC description{};
            if(SUCCEEDED(output->GetDesc(&description)) && description.AttachedToDesktop && description.Monitor==monitor){chosen=output;break;}
            output->Release();
        }
        adapter->Release();
    }
    factory->Release();if(!chosen)return;
    uint64_t previous=0,sequence=0;std::deque<uint64_t> intervals;
    while(running){
        if(MonitorFromWindow(window,MONITOR_DEFAULTTOPRIMARY)!=monitor)break;
        if(FAILED(chosen->WaitForVBlank()))break;
        uint64_t now=nanoseconds(ticks());FILETIME wall;GetSystemTimePreciseAsFileTime(&wall);
        uint64_t wall_ticks=(uint64_t(wall.dwHighDateTime)<<32)|wall.dwLowDateTime;
        sequence++;
        if(previous){intervals.push_back(now-previous);if(intervals.size()>120)intervals.pop_front();}
        previous=now;
        if(intervals.size()<20)continue;
        std::vector<uint64_t> sorted(intervals.begin(),intervals.end());std::sort(sorted.begin(),sorted.end());
        size_t middle=sorted.size()/2;
        uint64_t period=sorted[middle];if(sorted.size()%2==0)period=(period+sorted[middle-1])/2;
        Timing observed{sequence,now,(wall_ticks-116444736000000000ULL)*100,period};
        if(transport.value!=INVALID_SOCKET){
            unsigned char packet[72];memcpy(packet,timing_token.data(),32);
            uint64_t fields[]={sequence,now,observed.unix_ns,period,GetCurrentProcessId()};
            for(size_t i=0;i<5;i++)for(size_t byte=0;byte<8;byte++)packet[32+i*8+byte]=(fields[i]>>(byte*8))&255;
            sendto(transport.value,reinterpret_cast<const char *>(packet),sizeof(packet),0,
                reinterpret_cast<const sockaddr *>(&timing_destination),sizeof(timing_destination));
        }
        {std::lock_guard<std::mutex> lock(gate);timing=observed;}
    }
    chosen->Release();
    std::lock_guard<std::mutex> lock(gate);timing=Timing{};
}
static bool hash_frame(unsigned char *bytes,size_t size,unsigned char *digest) {
    BCRYPT_HASH_HANDLE hash=nullptr;
    if(BCryptCreateHash(sha,&hash,nullptr,0,nullptr,0,0)<0)return false;
    bool ok=BCryptHashData(hash,bytes,ULONG(size),0)>=0 && BCryptFinishHash(hash,digest,32,0)>=0;
    BCryptDestroyHash(hash);return ok;
}
static void release_backing() {
    if(backing){SelectObject(backing,previous_bitmap);DeleteObject(bitmap);DeleteDC(backing);}
    backing=nullptr;bitmap=nullptr;previous_bitmap=nullptr;backing_w=backing_h=0;
}
static bool ensure_backing(HDC target,int width,int height) {
    if(backing && backing_w>=width && backing_h>=height)return true;
    width=std::max(backing_w,width);
    height=std::max(backing_h,height);
    release_backing();
    HDC next=CreateCompatibleDC(target);
    HBITMAP next_bitmap=next?CreateCompatibleBitmap(target,width,height):nullptr;
    auto previous=next_bitmap?SelectObject(next,next_bitmap):nullptr;
    if(!previous || previous==HGDI_ERROR){
        if(next_bitmap)DeleteObject(next_bitmap);
        if(next)DeleteDC(next);
        return false;
    }
    backing=next;bitmap=next_bitmap;previous_bitmap=previous;
    backing_w=width;backing_h=height;
    return true;
}
static const WindowTile *tile_for(HWND hwnd) {
    for(const auto &tile:front.tiles) {
        auto view=native_windows.find(tile.id);
        if(view!=native_windows.end() && view->second.handle==hwnd)return &tile;
    }
    return nullptr;
}
static bool fit_pixels(const RECT &rect,int w,int h,int &left,int &top,int &width,int &height) {
    if(!w || !h || rect.right<=0 || rect.bottom<=0)return false;
    double scale=std::min(double(rect.right)/w,double(rect.bottom)/h);
    if(tiled_windows)scale=std::min(1.0,scale);
    width=std::max(1,int(w*scale));height=std::max(1,int(h*scale));
    left=(rect.right-width)/2;top=(rect.bottom-height)/2;return true;
}
static bool fit(HWND hwnd,int &left,int &top,int &width,int &height) {
    RECT rect{};
    if(!GetClientRect(hwnd,&rect))return false;
    const auto *tile=tiled_windows?tile_for(hwnd):nullptr;
    if(tiled_windows && !tile)return false;
    return fit_pixels(rect,tile?tile->width:front.width,tile?tile->height:front.height,left,top,width,height);
}
static void set_window_chrome(HWND hwnd) {
    if(large_icon)SendMessageW(hwnd,WM_SETICON,ICON_BIG,reinterpret_cast<LPARAM>(large_icon));
    if(small_icon)SendMessageW(hwnd,WM_SETICON,ICON_SMALL,reinterpret_cast<LPARAM>(small_icon));
    if(!dark_chrome)return;
    const BOOL dark=TRUE;
    const COLORREF foreground=RGB(242,242,242);
    const COLORREF border=RGB(55,55,55);
    DwmSetWindowAttribute(hwnd,20,&dark,sizeof(dark)); // DWMWA_USE_IMMERSIVE_DARK_MODE
    DwmSetWindowAttribute(hwnd,35,&XCODE_DARK_BACKGROUND,sizeof(XCODE_DARK_BACKGROUND)); // DWMWA_CAPTION_COLOR
    DwmSetWindowAttribute(hwnd,36,&foreground,sizeof(foreground)); // DWMWA_TEXT_COLOR
    DwmSetWindowAttribute(hwnd,34,&border,sizeof(border)); // DWMWA_BORDER_COLOR
}
static void title(HWND hwnd) {
    uint64_t now=ticks();while(!samples.empty() && now-samples.front()>uint64_t(frequency.QuadPart))samples.pop_front();
    wchar_t text[180];
    if(tiled_windows){
        if(caption_fps!=samples.size()){
            caption_fps=samples.size();
            swprintf(text,180,L"Xcode | Lumenwing | %zu FPS",caption_fps);
            for(const auto &entry:native_windows)SetWindowTextW(entry.second.handle,text);
        }
        return;
    }
    if(samples.empty())swprintf(text,180,L"%lsmacrun | 0 FPS | waiting for a changing frame",test_window?L"TEST - ":L"");
    else swprintf(text,180,L"%lsmacrun | %zu FPS | %.2f ms",test_window?L"TEST - ":L"",samples.size(),last_interval);
    SetWindowTextW(hwnd,text);
}
static void record_draw(HWND hwnd) {
    Receipt receipt{};receipt.sequence=front.sequence;receipt.drawn=nanoseconds(ticks());
    if(FAILED(DwmFlush())){failed=true;return;}
    const uint64_t composed=ticks();
    receipt.completed=nanoseconds(composed);
    if(!hash_frame(front.bytes.data(),front.bytes.size(),receipt.hash)){failed=true;return;}
    shown_sequence=front.sequence;
    if(snapshots)snapshot_frame_receipt=receipt;
    if(!have_hash || memcmp(previous_hash.data(),receipt.hash,32)){
        last_interval=last_draw?double(composed-last_draw)*1000/frequency.QuadPart:0;
        last_draw=composed;memcpy(previous_hash.data(),receipt.hash,32);have_hash=true;samples.push_back(composed);
        std::lock_guard<std::mutex> lock(gate);
        if(receipts.size()==1024)failed=true;else receipts.push_back(receipt);
    }
    title(hwnd);
}
static bool paint_tile(HWND hwnd,HDC dc,const RECT &client) {
    const auto *tile=tile_for(hwnd);
    int left,top,width,height;
    if(!tile || !fit_pixels(client,tile->width,tile->height,left,top,width,height))return false;
    if(!ensure_backing(dc,client.right,client.bottom)){failed=true;return false;}
    // Compose offscreen. Clearing a visible window can expose a gray frame
    // to DWM just before its new contents are drawn.
    SetDCBrushColor(backing,dark_chrome?XCODE_DARK_BACKGROUND:RGB(232,232,232));
    FillRect(backing,&client,static_cast<HBRUSH>(GetStockObject(DC_BRUSH)));
    BITMAPINFO info{};
    info.bmiHeader.biSize=sizeof(BITMAPINFOHEADER);
    info.bmiHeader.biWidth=front.width;info.bmiHeader.biHeight=-front.height;
    info.bmiHeader.biPlanes=1;info.bmiHeader.biBitCount=32;info.bmiHeader.biCompression=BI_RGB;
    SetStretchBltMode(backing,COLORONCOLOR);
    // StretchDIBits' source rectangle counts y from the bottom of the DIB.
    const int source_y=front.height-tile->y-tile->height;
    int result=StretchDIBits(backing,left,top,width,height,tile->x,source_y,tile->width,tile->height,
        front.bytes.data(),&info,DIB_RGB_COLORS,SRCCOPY);
    if(!result || result==int(GDI_ERROR) || !BitBlt(dc,0,0,client.right,client.bottom,backing,0,0,SRCCOPY)){
        failed=true;
        return false;
    }
    return true;
}
static bool presenting_tiles=false,painted_tile=false;
static void paint(HWND hwnd) {
    PAINTSTRUCT ps;HDC dc=BeginPaint(hwnd,&ps);RECT rect;GetClientRect(hwnd,&rect);
    // Retain the newest pending frame until an actual visible client can draw
    // it. A hidden/minimized window must not emit presentation/FPS receipts.
    if(IsIconic(hwnd) || !IsWindowVisible(hwnd) || rect.right<=0 || rect.bottom<=0){EndPaint(hwnd,&ps);return;}
    if(gpu_window){EndPaint(hwnd,&ps);return;}
    if(tiled_windows){
        const bool drawn=paint_tile(hwnd,dc,rect);EndPaint(hwnd,&ps);
        if(presenting_tiles)painted_tile|=drawn;
        else if(drawn && front.sequence!=shown_sequence && !failed)record_draw(hwnd);
        return;
    }
    bool next=false;
    {
        std::lock_guard<std::mutex> lock(gate);
        if(pending.sequence){
            if(front.bytes.capacity()>spare.bytes.capacity())front.bytes.swap(spare.bytes);
            front=std::move(pending);pending=Image{};next=true;
        }
    }
    int left,top,width,height;
    if(fit(hwnd,left,top,width,height)) {
        int cw=rect.right,ch=rect.bottom;
        if(ensure_backing(dc,cw,ch)){
            FillRect(backing,&rect,static_cast<HBRUSH>(GetStockObject(BLACK_BRUSH)));
            BITMAPINFO info{};info.bmiHeader.biSize=sizeof(BITMAPINFOHEADER);
            info.bmiHeader.biWidth=front.width;info.bmiHeader.biHeight=-front.height;
            info.bmiHeader.biPlanes=1;info.bmiHeader.biBitCount=32;info.bmiHeader.biCompression=BI_RGB;
            SetStretchBltMode(backing,COLORONCOLOR);
            int result=StretchDIBits(backing,left,top,width,height,0,0,front.width,front.height,
                front.bytes.data(),&info,DIB_RGB_COLORS,SRCCOPY);
            if(!result || result==int(GDI_ERROR) || !BitBlt(dc,0,0,cw,ch,backing,0,0,SRCCOPY))failed=true;
        }else failed=true;
    }
    EndPaint(hwnd,&ps);
    if(next && !failed)record_draw(hwnd);
}
static void enqueue_input(HWND hwnd,const Input &event) {
    const auto *tile=tiled_windows?tile_for(hwnd):nullptr;
    if(tiled_windows && !tile)return;
    TimedInput queued{event,nanoseconds(ticks()),tile?tile->id:0};
    std::lock_guard<std::mutex> lock(gate);
    if(event.type==3){
        if(!inputs.empty() && inputs.back().event.type==3 && inputs.back().window==queued.window){inputs.back()=queued;return;}
        if(inputs.size()>=256)return;
    }
    inputs.push_back(queued);
    // Stop accepting ordinary input if the consumer cannot keep up. Leave the
    // queue and its eventual releases available to drain, even after close.
    if(inputs.size()>=512)failed=true;
}
static void release_touch(HWND hwnd,bool release_capture) {
    if(!held_touch.sequence)return;
    held_touch.type=2;
    enqueue_input(hwnd,held_touch);
    held_touch={};
    contact_pointer=0;
    if(release_capture && GetCapture()==hwnd)ReleaseCapture();
}
static void cancel_input(HWND hwnd) {
    release_touch(hwnd,true);
    for(auto key=held_keys.rbegin();key!=held_keys.rend();++key){
        auto release=*key;
        release.type=7;
        release.text[0]=0;
        if(!simulator_input)release.scan&=255;
        // AppKit receives releases in reverse press order, with no stale
        // modifier state left over from the inactive Windows window.
        release.flags=0;
        if(shown_sequence)release.sequence=shown_sequence;
        enqueue_input(hwnd,release);
    }
    held_keys.clear();
    wheel_remainder=0;
    previous_click=0;
}
static void collect_key(HWND hwnd,UINT message,WPARAM wp,LPARAM lp) {
    Input event{};
    event.sequence=shown_sequence;
    const bool down=message==WM_KEYDOWN || message==WM_SYSKEYDOWN;
    event.type=down?6:7;
    event.vk=uint32_t(wp);
    const uint32_t physical_scan=(lp>>16)&511;
    event.scan=simulator_input?physical_scan:physical_scan&255;
    auto held=std::find_if(held_keys.begin(),held_keys.end(),[&](const Input &key){
        return key.vk==event.vk && key.scan==physical_scan;
    });
    if(down && (held!=held_keys.end() || (lp&(1L<<30)))){
        if(simulator_input || held==held_keys.end())return;
    }else if(!down && held==held_keys.end())return;
    BYTE keys[256]{};
    GetKeyboardState(keys);
    event.flags=(keys[VK_CAPITAL]&1)?0x10000:0;
    for(auto pair:{std::pair<int,uint32_t>{VK_SHIFT,0x20000},{VK_CONTROL,0x40000},{VK_MENU,0x80000},{VK_LWIN,0x100000},{VK_RWIN,0x100000}})
        if(keys[pair.first]&128)event.flags|=pair.second;
    if(!simulator_input && ToUnicode(event.vk,event.scan,keys,event.text,7,4)<=0)event.text[0]=0;
    if(down && held==held_keys.end()){
        Input key=event;
        key.scan=physical_scan;
        held_keys.push_back(key);
    }else if(!down)held_keys.erase(held);
    enqueue_input(hwnd,event);
}
static bool position_pointer(HWND hwnd,POINT point,bool clamp,Input &event) {
    int left,top,width,height;
    if(!fit(hwnd,left,top,width,height))return false;
    if(!clamp && (point.x<left || point.x>=left+width || point.y<top || point.y>=top+height))return false;
    const double center=simulator_input?0.5:0.0;
    event.sequence=shown_sequence;
    const auto *tile=tiled_windows?tile_for(hwnd):nullptr;
    const int w=tile?tile->width:front.width,h=tile?tile->height:front.height;
    event.x=(std::clamp(int(point.x)-left,0,width-1)+center)*w/width;
    event.y=(std::clamp(int(point.y)-top,0,height-1)+center)*h/height;
    return true;
}
static void collect_pointer(HWND hwnd,UINT message,WPARAM wp,LPARAM lp) {
    if(contact_pointer)return; // Native touch or pen already owns this contact.
    const bool held=held_touch.sequence!=0;
    const bool release=message==WM_LBUTTONUP;
    if(release && !held)return;
    if(message==WM_LBUTTONDOWN && held)return;
    if(message==WM_MOUSEMOVE && !held && (simulator_input || (wp&MK_LBUTTON)))return;
    if(simulator_input && held && message==WM_MOUSEWHEEL)return;
    POINT point{GET_X_LPARAM(lp),GET_Y_LPARAM(lp)};
    if(message==WM_MOUSEWHEEL && !ScreenToClient(hwnd,&point))return;
    const bool dragging=held && message==WM_MOUSEMOVE;
    Input event{};
    if(!position_pointer(hwnd,point,release || dragging,event)){
        if(release)release_touch(hwnd,true);
        return;
    }
    if(message==WM_LBUTTONDOWN){
        SetCapture(hwnd);
        if(GetCapture()!=hwnd)return;
        DWORD now=GetMessageTime();
        event.type=1;
        event.clicks=previous_click && now-previous_click<=GetDoubleClickTime() &&
            std::abs(previous_down.x-event.x)<=4 && std::abs(previous_down.y-event.y)<=4 && previous_down.clicks<3?
            previous_down.clicks+1:1;
        previous_click=now;
        previous_down=held_touch=event;
    }else if(release){
        held_touch=event;
        release_touch(hwnd,true);
        return;
    }else if(message==WM_MOUSEMOVE){
        event.type=dragging?4:3;
        if(dragging)held_touch=event;
    }else{
        event.type=5;
        wheel_remainder+=GET_WHEEL_DELTA_WPARAM(wp);
        event.lines=(wheel_remainder/WHEEL_DELTA)*3;
        wheel_remainder%=WHEEL_DELTA;
        if(!event.lines)return;
    }
    enqueue_input(hwnd,event);
}
static void collect_contact(HWND hwnd,UINT message,WPARAM wp) {
    UINT32 id=GET_POINTERID_WPARAM(wp);
    bool begin=message==WM_POINTERDOWN;
    bool end=message==WM_POINTERUP;
    if(begin?held_touch.sequence!=0:id!=contact_pointer || !contact_pointer)return;
    POINTER_INFO info{};
    if(!GetPointerInfo(id,&info) || (info.pointerType!=PT_TOUCH && info.pointerType!=PT_PEN) ||
        (info.pointerFlags&POINTER_FLAG_CANCELED)){
        if(!begin)release_touch(hwnd,false);
        return;
    }
    if(begin && !(info.pointerFlags&POINTER_FLAG_FIRSTBUTTON))return;
    Input event{};
    POINT point=info.ptPixelLocation;
    if(!ScreenToClient(hwnd,&point) || !position_pointer(hwnd,point,!begin,event)){
        if(end)release_touch(hwnd,false);
        return;
    }
    event.type=begin?1:end?2:4;
    event.clicks=begin?1:0;
    held_touch=event;
    contact_pointer=id;
    if(end)release_touch(hwnd,false);
    else enqueue_input(hwnd,event);
}
static void capture_snapshot(HWND hwnd) {
    if(!snapshot_frame_receipt.sequence || front.sequence!=snapshot_frame_receipt.sequence ||
        front.bytes.empty() || failed || IsIconic(hwnd) || !IsWindowVisible(hwnd))return;
    std::lock_guard<std::mutex> lock(gate);
    if(!snapshot_pixels.empty())return;
    snapshot_pixels=front.bytes;
    snapshot={snapshot_frame_receipt,nanoseconds(ticks()),snapshot_pixels.size(),front.width,front.height};
}
static constexpr auto VIEWER_CLASS=L"macrunNativeViewer";
static void size_native_window(NativeWindow &view,const WindowTile &tile,HWND owner) {
    if(view.attached)return; // Borderless popups follow the fitted canvas, including on WM_SIZE.
    HWND hwnd=view.handle;
    if(view.width==tile.width && view.height==tile.height)return;
    if(IsZoomed(hwnd) || IsIconic(hwnd))return;
    const bool first=view.width==0;
    view.width=tile.width;view.height=tile.height;
    MONITORINFO monitor{sizeof(MONITORINFO),{},{},0};
    GetMonitorInfoW(MonitorFromWindow(first && owner?owner:hwnd,MONITOR_DEFAULTTOPRIMARY),&monitor);
    RECT borders{};
    const DWORD style=DWORD(GetWindowLongPtrW(hwnd,GWL_STYLE)),ex=DWORD(GetWindowLongPtrW(hwnd,GWL_EXSTYLE));
    HMODULE user32=GetModuleHandleW(L"user32.dll");
    using AdjustForDpi=BOOL (WINAPI *)(LPRECT,DWORD,BOOL,DWORD,UINT);
    using DpiForWindow=UINT (WINAPI *)(HWND);
    const auto adjust=reinterpret_cast<AdjustForDpi>(reinterpret_cast<void *>(GetProcAddress(user32,"AdjustWindowRectExForDpi")));
    const auto dpi=reinterpret_cast<DpiForWindow>(reinterpret_cast<void *>(GetProcAddress(user32,"GetDpiForWindow")));
    if(adjust && dpi)adjust(&borders,style,FALSE,ex,dpi(hwnd));
    else AdjustWindowRectEx(&borders,style,FALSE,ex);
    const int nonclient_w=borders.right-borders.left,nonclient_h=borders.bottom-borders.top;
    const auto &work=monitor.rcWork;
    const int width=std::min(tile.width+nonclient_w,int(work.right-work.left));
    const int height=std::min(tile.height+nonclient_h,int(work.bottom-work.top));
    RECT position{};
    GetWindowRect(first && owner?owner:hwnd,&position);
    if(first && !owner)position=work;
    int x=first?(position.left+position.right-width)/2:position.left;
    int y=first?(position.top+position.bottom-height)/2:position.top;
    x=std::clamp(x,int(work.left),int(work.right)-width);
    y=std::clamp(y,int(work.top),int(work.bottom)-height);
    SetWindowPos(hwnd,nullptr,x,y,width,height,SWP_NOZORDER|SWP_NOACTIVATE);
}
// Match the same content rectangle used by paint_tile and position_pointer.
// Guest screen coordinates are in pixels of the original unscaled window.
static RECT popup_bounds(const WindowTile &main,const WindowTile &popup,const RECT &canvas,const RECT &work) {
    const double sx=double(canvas.right-canvas.left)/main.width;
    const double sy=double(canvas.bottom-canvas.top)/main.height;
    const double scale=std::min({sx,sy,double(work.right-work.left)/popup.width,
                                double(work.bottom-work.top)/popup.height});
    const LONG width=std::max(1L,std::lround(popup.width*scale));
    const LONG height=std::max(1L,std::lround(popup.height*scale));
    const double x=canvas.left+std::round((double(popup.screen_x)-main.screen_x)*sx);
    const double y=canvas.top+std::round((double(popup.screen_y)-main.screen_y)*sy);
    const LONG left=LONG(std::clamp(x,double(work.left),double(work.right-width)));
    const LONG top=LONG(std::clamp(y,double(work.top),double(work.bottom-height)));
    return {left,top,left+width,top+height};
}
static void place_popups(HWND primary) {
    if(native_windows.size()<2 || IsIconic(primary))return;
    const auto *main=tile_for(primary);
    int x,y,w,h;
    if(!main || !fit(primary,x,y,w,h))return;
    POINT origin{x,y};
    MONITORINFO monitor{sizeof(MONITORINFO),{},{},0};
    if(!ClientToScreen(primary,&origin) ||
       !GetMonitorInfoW(MonitorFromWindow(primary,MONITOR_DEFAULTTONEAREST),&monitor))return;
    const RECT canvas{origin.x,origin.y,origin.x+w,origin.y+h};
    for(const auto &tile:front.tiles){
        auto it=native_windows.find(tile.id);
        if(it==native_windows.end() || !it->second.attached)continue;
        HWND hwnd=it->second.handle;
        const RECT bounds=popup_bounds(*main,tile,canvas,monitor.rcWork);
        RECT now{};
        if(!GetWindowRect(hwnd,&now) || !EqualRect(&now,&bounds))
            SetWindowPos(hwnd,HWND_TOPMOST,bounds.left,bounds.top,bounds.right-bounds.left,
                         bounds.bottom-bounds.top,SWP_NOACTIVATE);
    }
}
// A menu-level window may arrive with only its neutral backing store.
// Wait for the first visible detail before creating its topmost HWND.
// No timer or frame substitution. Already visible windows keep painting.
static bool pending_backdrop(const Image &image,const WindowTile &tile) {
    if(tile.level<101 || native_windows.count(tile.id))return false;
    const auto *start=image.bytes.data()+(size_t(tile.y)*image.width+tile.x)*4;
    const unsigned char gray=start[0];
    if(start[1]!=gray || start[2]!=gray)return false;
    for(int row=0;row<tile.height;++row){
        const auto *p=start+size_t(row)*image.width*4;
        for(int col=0;col<tile.width;++col,p+=4){
            if(p[0]!=gray || p[1]!=gray || p[2]!=gray)return false;
        }
    }
    return true;
}
static void show_window_tiles(HWND primary) {
    {
        std::lock_guard<std::mutex> lock(gate);
        if(!pending.sequence)return;
        if(front.bytes.capacity()>spare.bytes.capacity())front.bytes.swap(spare.bytes);
        front=std::move(pending);pending=Image{};
    }
    auto shown=[](uint32_t id){
        return std::any_of(front.tiles.begin(),front.tiles.end(),[id](const WindowTile &tile){return tile.id==id;});
    };
    if(!shown(main_window_id)){  // A menu or popover is never the main window.
        const auto first=std::find_if(front.tiles.begin(),front.tiles.end(),[](const WindowTile &t){return t.level<ATTACHED_LEVEL;});
        main_window_id=first==front.tiles.end()?0:first->id;
    }
    for(auto it=native_windows.begin();it!=native_windows.end();){
        const bool root=it->second.handle==primary;
        if(!shown(it->first) || root!=(it->first==main_window_id)){
            if(!root)DestroyWindow(it->second.handle);
            it=native_windows.erase(it);
        }else ++it;
    }
    if(!main_window_id){ShowWindow(primary,SW_HIDE);return;}
    native_windows.try_emplace(main_window_id,NativeWindow{primary});
    for(const auto &tile:front.tiles){
        if(pending_backdrop(front,tile))continue;
        auto it=native_windows.find(tile.id);
        if(it==native_windows.end()){
            // Owned, independently movable native windows. Their close box asks Xcode to close that window (WM_CLOSE below).
            wchar_t caption[56];
            swprintf(caption,56,L"Xcode | Lumenwing | %zu FPS",caption_fps);
            const bool attached=tile.level>=ATTACHED_LEVEL;
            HWND child=attached
                ?CreateWindowExW(WS_EX_TOOLWINDOW|WS_EX_NOACTIVATE|WS_EX_TOPMOST,VIEWER_CLASS,caption,WS_POPUP,
                    0,0,tile.width,tile.height,primary,nullptr,GetModuleHandleW(nullptr),nullptr)
                :CreateWindowExW(WS_EX_TOOLWINDOW,VIEWER_CLASS,caption,WS_OVERLAPPED|WS_CAPTION|WS_SYSMENU|WS_THICKFRAME,
                    CW_USEDEFAULT,CW_USEDEFAULT,240,240,primary,nullptr,GetModuleHandleW(nullptr),nullptr);
            if(!child){failed=true;return;}
            if(!attached)set_window_chrome(child);
            it=native_windows.emplace(tile.id,NativeWindow{child,0,0,attached}).first;
        }
        auto &view=it->second;
        size_native_window(view,tile,view.handle==primary?nullptr:primary);
    }
    // Atlas order can put the menu before its owner. Size the owner first.
    place_popups(primary);
    // Paint the whole set before allowing the frame's DWM flush. Waiting
    // for a later WM_PAINT can expose an empty newly shown pop-up.
    presenting_tiles=true;
    painted_tile=false;
    for(const auto &tile:front.tiles){
        auto it=native_windows.find(tile.id);
        if(it==native_windows.end())continue;
        HWND hwnd=it->second.handle;
        if(!IsWindowVisible(hwnd))ShowWindow(hwnd,SW_SHOWNOACTIVATE);
        RedrawWindow(hwnd,nullptr,nullptr,RDW_INVALIDATE|RDW_NOERASE|RDW_UPDATENOW);
    }
    presenting_tiles=false;
    if(painted_tile && front.sequence!=shown_sequence && !failed)record_draw(primary);
}
static LRESULT CALLBACK procedure(HWND hwnd,UINT message,WPARAM wp,LPARAM lp) {
    if(message==WM_PAINT){paint(hwnd);return 0;}
    if(message==WM_PRINTCLIENT && tiled_windows){
        RECT client{};GetClientRect(hwnd,&client);
        paint_tile(hwnd,reinterpret_cast<HDC>(wp),client);
        return 0;
    }
    if(message==WM_ERASEBKGND)return 1;
    if(message==WM_APP){
        if(tiled_windows)show_window_tiles(hwnd);
        else InvalidateRect(hwnd,nullptr,FALSE);
        return 0;
    }
    if(message==WM_APP+2 && gpu_window){
        GpuCompletion image{};
        {std::lock_guard<std::mutex> lock(gate);if(gpu_completions.empty())return 0;image=gpu_completions.front();gpu_completions.pop_front();}
        if(IsIconic(hwnd)||!IsWindowVisible(hwnd))return 0;
        RECT rect;GetClientRect(hwnd,&rect);if(rect.right<=0||rect.bottom<=0)return 0;
        Receipt receipt{};receipt.sequence=image.sequence;receipt.drawn=nanoseconds(ticks());
        memcpy(receipt.hash,image.hash.data(),32);
        if(FAILED(DwmFlush())){failed=true;return 0;}
        receipt.completed=nanoseconds(ticks());shown_sequence=image.sequence;
        front.width=image.width;front.height=image.height;
        if(!have_hash||memcmp(previous_hash.data(),receipt.hash,32)){
            uint64_t now=ticks();last_interval=last_draw?double(now-last_draw)*1000/frequency.QuadPart:0;
            last_draw=now;memcpy(previous_hash.data(),receipt.hash,32);have_hash=true;samples.push_back(now);
            std::lock_guard<std::mutex> lock(gate);if(receipts.size()==1024)failed=true;else receipts.push_back(receipt);
        }
        title(hwnd);return 0;
    }
    if(message==WM_DPICHANGED && (simulator_input || tiled_windows)){
        const auto &bounds=*reinterpret_cast<const RECT *>(lp);
        SetWindowPos(hwnd,nullptr,bounds.left,bounds.top,bounds.right-bounds.left,bounds.bottom-bounds.top,
            SWP_NOZORDER|SWP_NOACTIVATE);
        return 0;
    }
    if(message==WM_MOVE && tiled_windows && hwnd==window)place_popups(hwnd);
    if(message==WM_SIZE){
        if(tiled_windows && wp==SIZE_RESTORED)
            if(const auto *tile=tile_for(hwnd))
                size_native_window(native_windows.at(tile->id),*tile,hwnd==window?nullptr:window.load());
        if(tiled_windows && hwnd==window)place_popups(hwnd);
        InvalidateRect(hwnd,nullptr,FALSE);
        return 0;
    }
    if(message==WM_TIMER){title(hwnd);if(failed)DestroyWindow(hwnd);return 0;}
    if(message==WM_DESTROY){
        if(!tiled_windows || hwnd==window){cancel_input(hwnd);PostQuitMessage(0);}
        return 0;
    }
    if(message==WM_CLOSE){
        // Separate windows: every close box closes its own Xcode window, the main one too (when Welcome goes, a popup becomes the main native
        // window, and its close box ended the whole viewer: measured 2026-12-07). Only macrun_viewer_close ends the viewer.
        if(!tiled_windows || viewer_closing || !tile_for(hwnd))DestroyWindow(hwnd);
        else{
            // A popup's close box: input type 8 for its guest window. Xcode closes it (arm64_window_close.py) and the layout then drops this native window.
            // It carries the pointer, clamped into the window: Xcode is told of it as a mouse move first, as a real click there would be, which also wakes its event loop.
            Input close{};POINT cursor{};
            if(GetCursorPos(&cursor) && ScreenToClient(hwnd,&cursor))position_pointer(hwnd,cursor,true,close);
            close.sequence=shown_sequence;close.type=8;enqueue_input(hwnd,close);
        }
        return 0;
    }
    if(message==WM_KILLFOCUS || message==WM_CANCELMODE)cancel_input(hwnd);
    if(message==WM_CAPTURECHANGED && !contact_pointer)release_touch(hwnd,false);
    if(snapshots && wp==VK_F11 && (message==WM_KEYDOWN || message==WM_KEYUP)){
        if(message==WM_KEYDOWN && !(lp&(1L<<30)))capture_snapshot(hwnd);
        return 0;
    }
    if(simulator_input){
        if(message==WM_POINTERCAPTURECHANGED){
            if(contact_pointer && contact_pointer==GET_POINTERID_WPARAM(wp))release_touch(hwnd,false);
            return 0;
        }
        if(message==WM_POINTERDOWN || message==WM_POINTERUPDATE || message==WM_POINTERUP){
            if(shown_sequence && !failed)collect_contact(hwnd,message,wp);
            return 0;
        }
    }
    if(message==WM_MOUSEMOVE || message==WM_MOUSEWHEEL || message==WM_LBUTTONDOWN || message==WM_LBUTTONUP ||
       message==WM_KEYDOWN || message==WM_KEYUP || message==WM_SYSKEYDOWN || message==WM_SYSKEYUP){
        if(!enable_input || !shown_sequence || failed)return DefWindowProcW(hwnd,message,wp,lp);
        if(message==WM_KEYDOWN || message==WM_KEYUP || message==WM_SYSKEYDOWN || message==WM_SYSKEYUP){
            // Let Windows handle Alt+F4 without stranding a guest modifier.
            if(message==WM_SYSKEYDOWN && wp==VK_F4)return DefWindowProcW(hwnd,message,wp,lp);
            collect_key(hwnd,message,wp,lp);
        }else collect_pointer(hwnd,message,wp,lp);
        return 0;
    }
    return DefWindowProcW(hwnd,message,wp,lp);
}
extern "C" {
struct PixelProof { unsigned char hash[32];uint64_t nonzero,alpha_nonzero; };
static_assert(sizeof(PixelProof)==48,"pixel proof ABI");
__declspec(dllexport) int macrun_viewer_abi() { return 9; }  // 9: WindowTile carries screen_x, screen_y, level
__declspec(dllexport) void *macrun_viewer_gpu_window() { return gpu_window?window.load():nullptr; }
__declspec(dllexport) int macrun_viewer_gpu_complete(uint64_t sequence,int width,int height,const void *hash) {
    if(!gpu_window||!running||failed||!hash||!sequence||width<1||height<1||width>4096||height>4096)return 0;
    GpuCompletion value{};value.sequence=sequence;value.width=width;value.height=height;memcpy(value.hash.data(),hash,32);
    {std::lock_guard<std::mutex> lock(gate);if(gpu_completions.size()>=1024)return 0;gpu_completions.push_back(value);}
    return PostMessageW(window,WM_APP+2,0,0)!=0;
}
__declspec(dllexport) int macrun_viewer_prepare_pixels(const void *raw,uint64_t size,void *out,uint64_t capacity,int width,int height,int stride,PixelProof *proof) {
    if(!raw||!out||!proof||width<1||height<1||width>4096||height>4096||stride!=width*4||size!=uint64_t(stride)*height||capacity<size)return 0;
    uintptr_t source=reinterpret_cast<uintptr_t>(raw),destination=reinterpret_cast<uintptr_t>(out);
    if(source<=destination?destination-source<size:source-destination<size)return 0;
    const auto *input=static_cast<const unsigned char *>(raw);auto *pixels=static_cast<unsigned char *>(out);
    PixelProof value{};
    for(int y=0;y<height;y++){
        auto *row=pixels+size_t(y)*stride;memcpy(row,input+size_t(height-y-1)*stride,size_t(stride));
        for(int x=0;x<stride;x++)value.nonzero+=row[x]!=0;
        for(int x=3;x<stride;x+=4)value.alpha_nonzero+=row[x]!=0;
    }
    BCRYPT_ALG_HANDLE algorithm=nullptr;BCRYPT_HASH_HANDLE hash=nullptr;
    if(BCryptOpenAlgorithmProvider(&algorithm,BCRYPT_SHA256_ALGORITHM,nullptr,0)<0)return 0;
    bool ok=BCryptCreateHash(algorithm,&hash,nullptr,0,nullptr,0,0)>=0;
    if(ok)ok=BCryptHashData(hash,pixels,ULONG(size),0)>=0 && BCryptFinishHash(hash,value.hash,32,0)>=0;
    if(hash)BCryptDestroyHash(hash);
    BCryptCloseAlgorithmProvider(algorithm,0);
    if(ok)*proof=value;
    return ok;
}
__declspec(dllexport) int macrun_viewer_set_icon_file(const wchar_t *path) {
    if(ui.joinable() || !path || !path[0])return 0;
    const auto load=[path](int size){
        return static_cast<HICON>(LoadImageW(nullptr,path,IMAGE_ICON,size,size,LR_LOADFROMFILE));
    };
    HICON big=load(GetSystemMetrics(SM_CXICON)),small=load(GetSystemMetrics(SM_CXSMICON));
    if(!big || !small){if(big)DestroyIcon(big);if(small)DestroyIcon(small);return 0;}
    if(large_icon)DestroyIcon(large_icon);
    if(small_icon)DestroyIcon(small_icon);
    large_icon=big;small_icon=small;
    return 1;
}
__declspec(dllexport) int macrun_viewer_start(int input,int test) {
    if(ui.joinable())return 0;
    pending=Image{};front=Image{};spare=Image{};receipts.clear();inputs.clear();samples.clear();gpu_completions.clear();
    snapshot_frame_receipt={};snapshot={};snapshot_pixels.clear();
    held_touch={};held_keys.clear();contact_pointer=0;wheel_remainder=0;previous_click=0;previous_down={};
    timing=Timing{};timing_udp=false;
    have_hash=false;shown_sequence=last_draw=0;last_interval=0;
    enable_input=input!=0;simulator_input=input==2;test_window=(test&1)!=0;gpu_window=(test&2)!=0;
    snapshots=(test&4)!=0 && !gpu_window;failed=false;
    tiled_windows=(test&8)!=0;dark_chrome=(test&16)!=0;viewer_closing=false;
    presenting_tiles=painted_tile=false;
    native_windows.clear();main_window_id=0;caption_fps=0;
    if(tiled_windows && (gpu_window || simulator_input))return 0;
    ready=CreateEventW(nullptr,TRUE,FALSE,nullptr);if(!ready)return 0;
    ui=std::thread([]{
        if(simulator_input || tiled_windows){
            using SetDpi=HANDLE (WINAPI *)(HANDLE);
            auto set_dpi=reinterpret_cast<SetDpi>(reinterpret_cast<void *>(GetProcAddress(GetModuleHandleW(L"user32.dll"),"SetThreadDpiAwarenessContext")));
            if(set_dpi)set_dpi(reinterpret_cast<HANDLE>(-4)); // Per-monitor aware v2.
        }
        QueryPerformanceFrequency(&frequency);
        if(BCryptOpenAlgorithmProvider(&sha,BCRYPT_SHA256_ALGORITHM,nullptr,0)<0){failed=true;SetEvent(ready);return;}
        HINSTANCE instance=GetModuleHandleW(nullptr);WNDCLASSW type{};type.lpfnWndProc=procedure;
        type.hInstance=instance;type.lpszClassName=VIEWER_CLASS;type.hCursor=LoadCursorW(nullptr,IDC_ARROW);
        type.hIcon=large_icon;
        if(!RegisterClassW(&type) && GetLastError()!=ERROR_CLASS_ALREADY_EXISTS){failed=true;SetEvent(ready);return;}
        const wchar_t *caption=tiled_windows?XCODE_TITLE:test_window?L"TEST - macrun":L"macrun";
        HWND hwnd=CreateWindowExW(0,type.lpszClassName,caption,WS_OVERLAPPEDWINDOW,CW_USEDEFAULT,CW_USEDEFAULT,496,671,nullptr,nullptr,instance,nullptr);
        if(hwnd)set_window_chrome(hwnd);
        window=hwnd;running=hwnd!=nullptr;if(!hwnd)failed=true;SetEvent(ready);
        if(hwnd){if(!tiled_windows)ShowWindow(hwnd,SW_SHOWNOACTIVATE);SetTimer(hwnd,1,250,nullptr);MSG message;
            while(GetMessageW(&message,nullptr,0,0)>0){TranslateMessage(&message);DispatchMessageW(&message);}}
        running=false;window=nullptr;release_backing();if(sha)BCryptCloseAlgorithmProvider(sha,0);sha=nullptr;
        UnregisterClassW(VIEWER_CLASS,instance);
    });
    return WaitForSingleObject(ready,10000)==WAIT_OBJECT_0 && running && !failed;
}
static int submit_frame(const void *bytes,int width,int height,int stride,uint64_t sequence,const WindowTile *tiles,uint32_t count) {
    if(gpu_window || !running || failed || !bytes || width<1 || height<1 || width>4096 || height>4096 || stride!=width*4 || !sequence)return 0;
    Image image;image.sequence=sequence;image.width=width;image.height=height;
    if(count)image.tiles.assign(tiles,tiles+count);
    {std::lock_guard<std::mutex> lock(gate);image.bytes.swap(spare.bytes);}
    const auto *source=static_cast<const unsigned char *>(bytes);image.bytes.assign(source,source+size_t(stride)*height);
    {
        std::lock_guard<std::mutex> lock(gate);
        if(pending.bytes.capacity()>spare.bytes.capacity())pending.bytes.swap(spare.bytes);
        pending=std::move(image);
    }
    return PostMessageW(window,WM_APP,0,0)!=0;
}
__declspec(dllexport) int macrun_viewer_present(const void *bytes,int width,int height,int stride,uint64_t sequence) {
    return !tiled_windows && submit_frame(bytes,width,height,stride,sequence,nullptr,0);
}
__declspec(dllexport) int macrun_viewer_present_tiles(const void *bytes,int width,int height,int stride,uint64_t sequence,const WindowTile *tiles,uint32_t count) {
    if(!tiled_windows || count>63 || (count && !tiles))return 0;
    for(uint32_t i=0;i<count;i++){
        const auto &tile=tiles[i];
        if(!tile.id || tile.x<0 || tile.y<0 || tile.width<1 || tile.height<1 ||
            tile.width>width-tile.x || tile.height>height-tile.y)return 0;
    }
    return submit_frame(bytes,width,height,stride,sequence,tiles,count);
}
__declspec(dllexport) int macrun_viewer_receipt(Receipt *out) {
    std::lock_guard<std::mutex> lock(gate);if(receipts.empty())return 0;*out=receipts.front();receipts.pop_front();return 1;
}
static int pop_input(Input *out,uint64_t *time,uint32_t *id) {
    std::lock_guard<std::mutex> lock(gate);
    if(inputs.empty())return 0;
    *out=inputs.front().event;
    if(time)*time=inputs.front().qpc_ns;
    if(id)*id=inputs.front().window;
    inputs.pop_front();
    return 1;
}
__declspec(dllexport) int macrun_viewer_input_timed(Input *out,uint64_t *time) {return pop_input(out,time,nullptr);}
__declspec(dllexport) int macrun_viewer_input_window(Input *out,uint32_t *id) {return pop_input(out,nullptr,id);}
__declspec(dllexport) int macrun_viewer_input(Input *out) { return macrun_viewer_input_timed(out,nullptr); }
__declspec(dllexport) int macrun_viewer_snapshot(Snapshot *info,void *pixels,uint64_t capacity,uint64_t sequence) {
    if(!info)return 0;
    std::lock_guard<std::mutex> lock(gate);
    if(snapshot_pixels.empty())return 0;
    if(pixels){
        if(sequence!=snapshot.receipt.sequence || capacity<snapshot.bytes)return 0;
        memcpy(pixels,snapshot_pixels.data(),snapshot_pixels.size());
        snapshot_pixels.clear();
    }
    *info=snapshot;
    return 1;
}
__declspec(dllexport) int macrun_viewer_running() { return failed?-1:running?1:0; }
__declspec(dllexport) int macrun_viewer_enable_timing() {
    if(!running || timing_worker.joinable())return 0;
    timing_worker=std::thread(observe_vblank);return 1;
}
__declspec(dllexport) int macrun_viewer_enable_timing_udp(const char *host,uint16_t port,const void *token) {
    if(!running || timing_worker.joinable() || !host || !port || !token)return 0;
    timing_destination={};timing_destination.sin_family=AF_INET;timing_destination.sin_port=htons(port);
    if(InetPtonA(AF_INET,host,&timing_destination.sin_addr)!=1)return 0;
    memcpy(timing_token.data(),token,32);timing_udp=true;
    timing_worker=std::thread(observe_vblank);return 1;
}
__declspec(dllexport) int macrun_viewer_timing(Timing *out) {
    std::lock_guard<std::mutex> lock(gate);*out=timing;return timing.sequence!=0;
}
__declspec(dllexport) uint32_t macrun_viewer_read_pixel(int x,int y) {
    HWND hwnd=window;if(!hwnd)return CLR_INVALID;HDC dc=GetDC(hwnd);COLORREF pixel=GetPixel(dc,x,y);ReleaseDC(hwnd,dc);return pixel;
}
__declspec(dllexport) void macrun_viewer_close() {
    viewer_closing=true;HWND hwnd=window;if(hwnd)PostMessageW(hwnd,WM_CLOSE,0,0);if(ui.joinable())ui.join();
    if(timing_worker.joinable())timing_worker.join();
    if(large_icon)DestroyIcon(large_icon);
    if(small_icon)DestroyIcon(small_icon);
    large_icon=small_icon=nullptr;
    {std::lock_guard<std::mutex> lock(gate);spare=Image{};}
    if(ready){CloseHandle(ready);ready=nullptr;}
}
}
