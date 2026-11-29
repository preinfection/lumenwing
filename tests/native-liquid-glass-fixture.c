/* Own AppKit probe. Use Apple's public glass view over a layer-backed
 * view, so the saved transactions can be replayed by the native companion. */
typedef void *id;
typedef void *SEL;
typedef struct { double x, y, w, h; } Rect;
typedef signed char Bool;

static long length(const char *s) {
    long n = 0;
    while (s[n]) n++;
    return n;
}

static void mark(const char *s) {
    int error;
    sys(4, 1, (long)s, length(s), 0, 0, 0, &error);
}

int main(void) {
    void *(*open)(const char *, int) = (void *)N_dlopen;
    void *(*symbol)(void *, const char *) = (void *)N_dlsym;
    void *appkit = open("/System/Library/Frameworks/AppKit.framework/AppKit", 1);
    if (!appkit) return 90;
    mark("GLASS_APPKIT_LOADED\n");
    void *objc = open("/usr/lib/libobjc.A.dylib", 1);
    void *qc = open("/System/Library/Frameworks/QuartzCore.framework/QuartzCore", 1);
    void *lib = open("/usr/lib/libSystem.B.dylib", 1);
    if (!objc || !qc || !lib) return 91;
    SEL (*sel)(const char *) = symbol(objc, "sel_registerName");
    id (*cls)(const char *) = symbol(objc, "objc_getClass");
    void *send = symbol(objc, "objc_msgSend");
    int (*sleep)(unsigned) = symbol(lib, "usleep");
    if (!sel || !cls || !send || !sleep) return 92;
#define GET(o,n) ((id (*)(id,SEL))send)(o,sel(n))
#define CALL(o,n) ((void (*)(id,SEL))send)(o,sel(n))
#define OBJECT(o,n,v) ((void (*)(id,SEL,id))send)(o,sel(n),v)
#define BOOL(o,n,v) ((void (*)(id,SEL,Bool))send)(o,sel(n),v)
#define RECT(o,n,v) ((id (*)(id,SEL,Rect))send)(o,sel(n),v)
    id glass_class = cls("NSGlassEffectView");
    if (!glass_class) return 93;
    mark("GLASS_CLASS_FOUND\n");
    id pool = GET(GET(cls("NSAutoreleasePool"), "alloc"), "init");
    if (!pool || !GET(cls("NSApplication"), "sharedApplication")) return 94;
    mark("GLASS_APP_INITIALIZED\n");
    id win = ((id (*)(id,SEL,Rect,unsigned long,unsigned long,Bool))send)(
        GET(cls("NSWindow"), "alloc"), sel("initWithContentRect:styleMask:backing:defer:"),
        (Rect){80, 80, 320, 200}, 1, 2, 0);
    if (!win) return 95;
    id content = GET(win, "contentView");
    BOOL(content, "setWantsLayer:", 1);
    id layer = GET(content, "layer");
    if (!layer) return 96;
    OBJECT(layer, "setBackgroundColor:", GET(GET(cls("NSColor"), "systemBlueColor"), "CGColor"));

    Rect glass_frame = {70, 55, 180, 90};
    id glass = RECT(GET(glass_class, "alloc"), "initWithFrame:", glass_frame);
    if (!glass) return 97;
    ((void (*)(id,SEL,double))send)(glass, sel("setCornerRadius:"), 22.0);
    OBJECT(content, "addSubview:", glass);
    mark("GLASS_VIEW_ATTACHED\n");
    OBJECT(win, "orderFront:", 0);
    CALL(win, "display");
    CALL(cls("CATransaction"), "flush");
    mark("GLASS_FIRST_FLUSH\n");
    sleep(100000);
    id red = GET(GET(cls("NSColor"), "systemRedColor"), "CGColor");
    id blue = GET(GET(cls("NSColor"), "systemBlueColor"), "CGColor");
    for (unsigned frame = 1; frame < GLASS_FRAMES; frame++) {
        CALL(cls("CATransaction"), "begin");
        BOOL(cls("CATransaction"), "setDisableActions:", 1);
        OBJECT(layer, "setBackgroundColor:", frame % 2 ? red : blue);
        CALL(win, "display");
        CALL(cls("CATransaction"), "commit");
        CALL(cls("CATransaction"), "flush");
    }
    mark("GLASS_SECOND_FLUSH\n");
    sleep(100000);
    return 42;
}
