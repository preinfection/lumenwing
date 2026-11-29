// Native Win32 presentation, input collection and distinct-frame FPS accounting.
// Network authentication and source-epoch validation stay in the launcher.
#define WIN32_LEAN_AND_MEAN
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
#include <thread>
#include <vector>

struct Receipt { uint64_t sequence,drawn,completed; unsigned char hash[32]; };
struct Input { uint64_t sequence; uint32_t type,vk,scan,flags; double x,y; int32_t lines,clicks; wchar_t text[8]; };
struct Timing { uint64_t sequence,qpc_ns,unix_ns,period_ns; };
struct Image { uint64_t sequence=0;int width=0,height=0;std::vector<unsigned char> bytes; };
static std::mutex gate;
static Image pending,front;
static std::deque<Receipt> receipts;
static std::deque<Input> inputs;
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
static bool have_hash=false,enable_input=false,test_window=false,gpu_window=false;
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
static bool fit(HWND hwnd,int &left,int &top,int &width,int &height) {
    RECT rect;GetClientRect(hwnd,&rect);
    if(!front.width || !front.height || rect.right<=0 || rect.bottom<=0)return false;
    double scale=std::min(double(rect.right)/front.width,double(rect.bottom)/front.height);
    width=std::max(1,int(front.width*scale));height=std::max(1,int(front.height*scale));
    left=(rect.right-width)/2;top=(rect.bottom-height)/2;return true;
}
static void title(HWND hwnd) {
    uint64_t now=ticks();while(!samples.empty() && now-samples.front()>uint64_t(frequency.QuadPart))samples.pop_front();
    wchar_t text[180];
    if(samples.empty())swprintf(text,180,L"%lsmacrun | 0 FPS | waiting for a changing frame",test_window?L"TEST - ":L"");
    else swprintf(text,180,L"%lsmacrun | %zu FPS | %.2f ms",test_window?L"TEST - ":L"",samples.size(),last_interval);
    SetWindowTextW(hwnd,text);
}
static void paint(HWND hwnd) {
    PAINTSTRUCT ps;HDC dc=BeginPaint(hwnd,&ps);RECT rect;GetClientRect(hwnd,&rect);
    // Retain the newest pending frame until an actual visible client can draw
    // it. A hidden/minimized window must not emit presentation/FPS receipts.
    if(IsIconic(hwnd) || !IsWindowVisible(hwnd) || rect.right<=0 || rect.bottom<=0){EndPaint(hwnd,&ps);return;}
    if(gpu_window){EndPaint(hwnd,&ps);return;}
    bool next=false;
    {std::lock_guard<std::mutex> lock(gate);if(pending.sequence){front=std::move(pending);pending=Image{};next=true;}}
    int left,top,width,height;
    if(fit(hwnd,left,top,width,height)) {
        int cw=rect.right,ch=rect.bottom;
        if(cw!=backing_w || ch!=backing_h){
            release_backing();backing=CreateCompatibleDC(dc);bitmap=CreateCompatibleBitmap(dc,cw,ch);
            if(backing && bitmap){previous_bitmap=SelectObject(backing,bitmap);backing_w=cw;backing_h=ch;}
            else failed=true;
        }
        if(backing && bitmap){
            FillRect(backing,&rect,static_cast<HBRUSH>(GetStockObject(BLACK_BRUSH)));
            BITMAPINFO info{};info.bmiHeader.biSize=sizeof(BITMAPINFOHEADER);
            info.bmiHeader.biWidth=front.width;info.bmiHeader.biHeight=-front.height;
            info.bmiHeader.biPlanes=1;info.bmiHeader.biBitCount=32;info.bmiHeader.biCompression=BI_RGB;
            SetStretchBltMode(backing,COLORONCOLOR);
            int result=StretchDIBits(backing,left,top,width,height,0,0,front.width,front.height,
                front.bytes.data(),&info,DIB_RGB_COLORS,SRCCOPY);
            if(!result || result==int(GDI_ERROR) || !BitBlt(dc,0,0,cw,ch,backing,0,0,SRCCOPY))failed=true;
        }
    }
    EndPaint(hwnd,&ps);
    if(next && !failed){
        Receipt receipt{};receipt.sequence=front.sequence;receipt.drawn=nanoseconds(ticks());
        if(!hash_frame(front.bytes.data(),front.bytes.size(),receipt.hash) || FAILED(DwmFlush())){failed=true;return;}
        receipt.completed=nanoseconds(ticks());shown_sequence=front.sequence;
        if(!have_hash || memcmp(previous_hash.data(),receipt.hash,32)){
            uint64_t now=ticks();last_interval=last_draw?double(now-last_draw)*1000/frequency.QuadPart:0;
            last_draw=now;memcpy(previous_hash.data(),receipt.hash,32);have_hash=true;samples.push_back(now);
            std::lock_guard<std::mutex> lock(gate);
            if(receipts.size()==1024)failed=true;else receipts.push_back(receipt);
        }
        title(hwnd);
    }
}
static void collect(HWND hwnd,UINT message,WPARAM wp,LPARAM lp) {
    if(!enable_input || !shown_sequence)return;
    Input event{};event.sequence=shown_sequence;
    if(message==WM_KEYDOWN || message==WM_KEYUP || message==WM_SYSKEYDOWN || message==WM_SYSKEYUP){
        event.type=(message==WM_KEYDOWN || message==WM_SYSKEYDOWN)?6:7;event.vk=uint32_t(wp);event.scan=(lp>>16)&255;
        BYTE keys[256];GetKeyboardState(keys);
        event.flags=(keys[VK_CAPITAL]&1)?0x10000:0;
        for(auto pair:{std::pair<int,uint32_t>{VK_SHIFT,0x20000},{VK_CONTROL,0x40000},{VK_MENU,0x80000},{VK_LWIN,0x100000},{VK_RWIN,0x100000}})
            if(keys[pair.first]&128)event.flags|=pair.second;
        if(ToUnicode(event.vk,event.scan,keys,event.text,7,4)<=0)event.text[0]=0;
    }else{
        POINT point{GET_X_LPARAM(lp),GET_Y_LPARAM(lp)};if(message==WM_MOUSEWHEEL)ScreenToClient(hwnd,&point);
        int left,top,width,height;if(!fit(hwnd,left,top,width,height))return;
        bool release=message==WM_LBUTTONUP;
        if(!release && (point.x<left || point.x>=left+width || point.y<top || point.y>=top+height))return;
        event.x=std::clamp(int(point.x)-left,0,width-1)*double(front.width)/width;
        event.y=std::clamp(int(point.y)-top,0,height-1)*double(front.height)/height;
        if(message==WM_LBUTTONDOWN){
            static DWORD previous=0;static double x=0,y=0;static int clicks=0;
            DWORD now=GetMessageTime();
            clicks=previous && now-previous<=GetDoubleClickTime() && std::abs(x-event.x)<=4 && std::abs(y-event.y)<=4 && clicks<3?clicks+1:1;
            previous=now;x=event.x;y=event.y;event.type=1;event.clicks=clicks;SetCapture(hwnd);
        }
        if(release){event.type=2;ReleaseCapture();}
        if(message==WM_MOUSEMOVE)event.type=(wp&MK_LBUTTON)?4:3;
        if(message==WM_MOUSEWHEEL){event.type=5;static int remainder=0;remainder+=GET_WHEEL_DELTA_WPARAM(wp);
            event.lines=(remainder/WHEEL_DELTA)*3;remainder%=WHEEL_DELTA;if(!event.lines)return;}
    }
    std::lock_guard<std::mutex> lock(gate);
    if(!inputs.empty() && (event.type==3 || event.type==4) && inputs.back().type==event.type && inputs.back().sequence==event.sequence)inputs.back()=event;
    else if(inputs.size()==256)failed=true;else inputs.push_back(event);
}
static LRESULT CALLBACK procedure(HWND hwnd,UINT message,WPARAM wp,LPARAM lp) {
    if(message==WM_PAINT){paint(hwnd);return 0;}
    if(message==WM_ERASEBKGND)return 1;
    if(message==WM_APP){InvalidateRect(hwnd,nullptr,FALSE);return 0;}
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
    if(message==WM_SIZE){InvalidateRect(hwnd,nullptr,FALSE);return 0;}
    if(message==WM_TIMER){title(hwnd);if(failed)DestroyWindow(hwnd);return 0;}
    if(message==WM_DESTROY){PostQuitMessage(0);return 0;}
    if(message==WM_CLOSE){DestroyWindow(hwnd);return 0;}
    if(message==WM_MOUSEMOVE || message==WM_MOUSEWHEEL || message==WM_LBUTTONDOWN || message==WM_LBUTTONUP ||
       message==WM_KEYDOWN || message==WM_KEYUP || message==WM_SYSKEYDOWN || message==WM_SYSKEYUP){collect(hwnd,message,wp,lp);return 0;}
    return DefWindowProcW(hwnd,message,wp,lp);
}
extern "C" {
struct PixelProof { unsigned char hash[32];uint64_t nonzero,alpha_nonzero; };
static_assert(sizeof(PixelProof)==48,"pixel proof ABI");
__declspec(dllexport) int macrun_viewer_abi() { return 5; }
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
__declspec(dllexport) int macrun_viewer_start(int input,int test) {
    if(ui.joinable())return 0;
    pending=Image{};front=Image{};receipts.clear();inputs.clear();samples.clear();gpu_completions.clear();
    timing=Timing{};timing_udp=false;
    have_hash=false;shown_sequence=last_draw=0;last_interval=0;
    enable_input=input!=0;test_window=(test&1)!=0;gpu_window=(test&2)!=0;failed=false;ready=CreateEventW(nullptr,TRUE,FALSE,nullptr);if(!ready)return 0;
    ui=std::thread([]{
        QueryPerformanceFrequency(&frequency);
        if(BCryptOpenAlgorithmProvider(&sha,BCRYPT_SHA256_ALGORITHM,nullptr,0)<0){failed=true;SetEvent(ready);return;}
        HINSTANCE instance=GetModuleHandleW(nullptr);WNDCLASSW type{};type.lpfnWndProc=procedure;
        type.hInstance=instance;type.lpszClassName=L"macrunNativeViewer";type.hCursor=LoadCursorW(nullptr,IDC_ARROW);
        if(!RegisterClassW(&type) && GetLastError()!=ERROR_CLASS_ALREADY_EXISTS){failed=true;SetEvent(ready);return;}
        HWND hwnd=CreateWindowExW(0,type.lpszClassName,test_window?L"TEST - macrun":L"macrun",WS_OVERLAPPEDWINDOW,CW_USEDEFAULT,CW_USEDEFAULT,496,671,nullptr,nullptr,instance,nullptr);
        window=hwnd;running=hwnd!=nullptr;if(!hwnd)failed=true;SetEvent(ready);
        if(hwnd){ShowWindow(hwnd,SW_SHOWNOACTIVATE);SetTimer(hwnd,1,250,nullptr);MSG message;
            while(GetMessageW(&message,nullptr,0,0)>0){TranslateMessage(&message);DispatchMessageW(&message);}}
        running=false;window=nullptr;release_backing();if(sha)BCryptCloseAlgorithmProvider(sha,0);sha=nullptr;
    });
    return WaitForSingleObject(ready,10000)==WAIT_OBJECT_0 && running && !failed;
}
__declspec(dllexport) int macrun_viewer_present(const void *bytes,int width,int height,int stride,uint64_t sequence) {
    if(gpu_window || !running || failed || !bytes || width<1 || height<1 || width>4096 || height>4096 || stride!=width*4 || !sequence)return 0;
    Image image;image.sequence=sequence;image.width=width;image.height=height;
    const auto *source=static_cast<const unsigned char *>(bytes);image.bytes.assign(source,source+size_t(stride)*height);
    {std::lock_guard<std::mutex> lock(gate);pending=std::move(image);}PostMessageW(window,WM_APP,0,0);return 1;
}
__declspec(dllexport) int macrun_viewer_receipt(Receipt *out) {
    std::lock_guard<std::mutex> lock(gate);if(receipts.empty())return 0;*out=receipts.front();receipts.pop_front();return 1;
}
__declspec(dllexport) int macrun_viewer_input(Input *out) {
    std::lock_guard<std::mutex> lock(gate);if(inputs.empty())return 0;*out=inputs.front();inputs.pop_front();return 1;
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
    HWND hwnd=window;if(hwnd)PostMessageW(hwnd,WM_CLOSE,0,0);if(ui.joinable())ui.join();
    if(timing_worker.joinable())timing_worker.join();
    if(ready){CloseHandle(ready);ready=nullptr;}
}
}
