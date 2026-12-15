// Headless Win32 test. Build as an executable with the flags and libraries
// in scripts/build-native-viewer.ps1, omitting -shared. No HWND is created.
#include "../windows/native_viewer.cpp"
#include <cassert>
#include <cstdio>

static RECT canvas_for(const WindowTile &tile,int width,int height,POINT origin={}) {
    int x,y,w,h;
    if(!fit_pixels({0,0,width,height},tile.width,tile.height,x,y,w,h))std::abort();
    return {origin.x+x,origin.y+y,origin.x+x+w,origin.y+y+h};
}

static void expect(RECT got,RECT expected) {
    if(!EqualRect(&got,&expected)){
        std::fprintf(stderr,"Got [%ld %ld %ld %ld], expected [%ld %ld %ld %ld]\n",
                     got.left,got.top,got.right,got.bottom,
                     expected.left,expected.top,expected.right,expected.bottom);
        std::abort();
    }
}

static void positions() {
    // Xcode's workspace and build notification, from a recorded window atlas.
    const WindowTile workspace{7,0,320,1280,776,0,24,0};
    const WindowTile hud{9,0,0,320,320,480,400,101};
    const RECT desktop{0,0,1920,1080};
    expect(popup_bounds(workspace,hud,canvas_for(workspace,1280,776),desktop),{480,376,800,696});
    // A maximized viewer centers its unscaled canvas inside the larger client.
    expect(popup_bounds(workspace,hud,canvas_for(workspace,1920,1080),desktop),{800,528,1120,848});
    expect(popup_bounds(workspace,hud,canvas_for(workspace,640,388),desktop),{240,188,400,348});
    // Small display. The former anchor at x=1140 was entirely off screen.
    const WindowTile menu{10,0,0,80,106,1140,120,101};
    expect(popup_bounds(workspace,menu,canvas_for(workspace,640,388),{0,0,640,388}),{570,48,610,101});
    // Negative monitor origin, owner moved to a new host position and taskbar reserved.
    expect(popup_bounds(workspace,hud,canvas_for(workspace,1280,776,{-1580,100}),{-1920,0,0,1040}),
           {-1100,476,-780,796});
    expect(popup_bounds(workspace,menu,canvas_for(workspace,1280,776,{-980,900}),{-1920,0,0,1040}),
           {-80,934,0,1040});
    // Very large menus have to shrink to fit. Extreme guest offsets must not overflow.
    const WindowTile large{11,0,0,1600,1200,INT_MIN,INT_MAX,101};
    expect(popup_bounds(workspace,large,canvas_for(workspace,1280,776),{0,0,800,600}),{0,0,800,600});
}

static void offscreen_pixels() {
    // Exercise the real GDI offscreen paint. A bright menu lives above dark
    // empty pixels in a top-down atlas. A wrong Y offset selects the dark rows.
    front.width=8;front.height=10;
    front.tiles={{7,0,4,8,6,0,24,0},{9,2,0,4,4,480,400,101}};
    front.bytes.assign(8*10*4,31);
    for(int y=0;y<4;++y)for(int x=2;x<6;++x) {
        auto *p=&front.bytes[(y*8+x)*4];
        p[0]=204;p[1]=229;p[2]=200+y;p[3]=255;
    }
    native_windows.emplace(9,NativeWindow{nullptr,0,0,true});
    HDC dc=CreateCompatibleDC(nullptr);
    BITMAPINFO info{};
    info.bmiHeader.biSize=sizeof(BITMAPINFOHEADER);
    info.bmiHeader.biWidth=4;info.bmiHeader.biHeight=-4;
    info.bmiHeader.biPlanes=1;info.bmiHeader.biBitCount=32;
    void *pixels=nullptr;
    HBITMAP output=CreateDIBSection(dc,&info,DIB_RGB_COLORS,&pixels,nullptr,0);
    HGDIOBJ old=SelectObject(dc,output);
    assert(dc && output && pixels && old && old!=HGDI_ERROR);
    if(!paint_tile(nullptr,dc,{0,0,4,4}))std::abort();
    for(int y=0;y<4;++y)for(int x=0;x<4;++x)
        assert(GetPixel(dc,x,y)==RGB(200+y,229,204));
    release_backing();
    SelectObject(dc,old);DeleteObject(output);DeleteDC(dc);
}

static void first_frame() {
    Image atlas;
    atlas.width=326;atlas.height=324;
    atlas.bytes.assign(size_t(atlas.width)*atlas.height*4,255);
    WindowTile hud{14,3,2,320,320,480,400,101};
    for(int y=2;y<322;++y)for(int x=3;x<323;++x){
        auto p=atlas.bytes.data()+4*(y*atlas.width+x);
        p[0]=p[1]=p[2]=31;
    }
    assert(pending_backdrop(atlas,hud));
    auto &last=atlas.bytes[4*(321*atlas.width+322)+2];
    last=32;
    assert(!pending_backdrop(atlas,hud));
    last=31;
    hud.level=0;
    assert(!pending_backdrop(atlas,hud));
    hud.level=101;
    native_windows.emplace(hud.id,NativeWindow{nullptr,0,0,true});
    assert(!pending_backdrop(atlas,hud));
    native_windows.erase(hud.id);
}

int main() {
    tiled_windows=true;
    first_frame();
    positions();
    offscreen_pixels();
    std::puts("First popup frame, placement and offscreen GDI pixels passed.");
}
