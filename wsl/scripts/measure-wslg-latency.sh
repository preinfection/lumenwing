#!/usr/bin/env bash
# wsl/scripts/measure-wslg-latency.sh
# Repeatable end-to-end latency & IPC benchmark harness for WSL2 + WSLg:
#   Hop 1: Darling CA shim (AppKit NSWindow -> QuartzCore CAWindowOpenGLContext -> CGLFlushDrawable -> GLX)
#          or Linux X11 GLX (glXSwapBuffers) or Native Wayland (wl_shm + wp_presentation)
#   Hop 2: Xwayland (:0 -> wayland-0) [bypassed in wayland-shm mode]
#   Hop 3: WSLg Weston compositor (repaint-window + pixman/GL -> RDP-GFX StartFrame..EndFrame)
#   Hop 4: AF_VSOCK -> Windows msrdc.exe RDP-GFX decode & Win32 RAIL DWM surface commit (GrfxFrameAcknowledge)
#          + 60 Hz physical panel scanout phase (+8.33 ms mean/median on 60.000 Hz output)
#
# Also benchmarks Darling XPC / Unix domain socket bulk IPC latency & throughput (--mode ipc-xpc).

set -euo pipefail

FRAMES=40
WARMUP=5
INTERVAL_MS=163  # Prime ms interval (>2x worst-case frame time, coprime with 16.667 ms 60 Hz period)
WIDTH=800
HEIGHT=600
MODE="all"
GL_ENV=""
JSON_OUT=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --frames)      FRAMES="$2"; shift 2 ;;
        --warmup)      WARMUP="$2"; shift 2 ;;
        --interval-ms) INTERVAL_MS="$2"; shift 2 ;;
        --width)       WIDTH="$2"; shift 2 ;;
        --height)      HEIGHT="$2"; shift 2 ;;
        --mode)        MODE="$2"; shift 2 ;;
        --gl-env)      GL_ENV="$2"; shift 2 ;;
        --json)        JSON_OUT="$2"; shift 2 ;;
        -h|--help)
            echo "Usage: $0 [--frames N] [--interval-ms MS] [--width W] [--height H] [--mode all|darling-ca|x11-glx|wayland-shm|ipc-xpc] [--gl-env 'KEY=VAL ...'] [--json out.json]"
            exit 0
            ;;
        *) echo "Unknown argument: $1" >&2; exit 2 ;;
    esac
done

WORK="/tmp/wslg-latency-bench-$$"
CACHE_BIN="/tmp/wslg-latency-bins"
INST="/sys/kernel/tracing/instances/wslg_lat_$$"
mkdir -p "$WORK" "$CACHE_BIN"

cleanup() {
    if [[ -d "$INST" ]]; then
        echo 0 > "$INST/tracing_on" 2>/dev/null || true
        echo 0 > "$INST/events/sock/sock_send_length/enable" 2>/dev/null || true
        echo 0 > "$INST/events/sock/sock_recv_length/enable" 2>/dev/null || true
        rmdir "$INST" 2>/dev/null || true
    fi
    rm -rf "$WORK" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

export DISPLAY="${DISPLAY:-:0}"
export WAYLAND_DISPLAY="${WAYLAND_DISPLAY:-wayland-0}"
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/mnt/wslg/runtime-dir}"

# ---------------------------------------------------------------------------
# Build cached helper binaries (Linux X11 GLX, Native Wayland, Unix IPC, Darling CA)
# ---------------------------------------------------------------------------
build_helpers() {
    # 1. X11 GLX producer
    if [[ ! -x "$CACHE_BIN/x11_glx_bench" ]]; then
        cat > "$WORK/x11_glx_bench.c" << 'EOF'
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <X11/Xlib.h>
#include <GL/glx.h>
#include <GL/gl.h>

static inline int64_t mono_raw_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC_RAW, &ts);
    return (int64_t)ts.tv_sec * 1000000000LL + ts.tv_nsec;
}

int main(int argc, char **argv) {
    int width = argc > 1 ? atoi(argv[1]) : 800;
    int height = argc > 2 ? atoi(argv[2]) : 600;
    int warmup = argc > 3 ? atoi(argv[3]) : 5;
    int frames = argc > 4 ? atoi(argv[4]) : 40;
    int interval_ms = argc > 5 ? atoi(argv[5]) : 79;

    Display *dpy = XOpenDisplay(NULL);
    if (!dpy) { fprintf(stderr, "XOpenDisplay failed\n"); return 1; }
    int screen = DefaultScreen(dpy);
    GLint att[] = { GLX_RGBA, GLX_DOUBLEBUFFER, GLX_RED_SIZE, 8, GLX_GREEN_SIZE, 8, GLX_BLUE_SIZE, 8, GLX_DEPTH_SIZE, 16, None };
    XVisualInfo *vi = glXChooseVisual(dpy, screen, att);
    if (!vi) {
        GLint att4[] = { GLX_RGBA, GLX_DOUBLEBUFFER, GLX_RED_SIZE, 4, GLX_GREEN_SIZE, 4, GLX_BLUE_SIZE, 4, GLX_DEPTH_SIZE, 4, None };
        vi = glXChooseVisual(dpy, screen, att4);
    }
    if (!vi) { fprintf(stderr, "glXChooseVisual failed\n"); return 1; }

    XSetWindowAttributes swa;
    memset(&swa, 0, sizeof(swa));
    swa.colormap = XCreateColormap(dpy, RootWindow(dpy, screen), vi->visual, AllocNone);
    swa.event_mask = StructureNotifyMask | ExposureMask;
    Window win = XCreateWindow(dpy, RootWindow(dpy, screen), 80, 80, width, height, 0,
                               vi->depth, InputOutput, vi->visual, CWColormap | CWEventMask, &swa);
    XStoreName(dpy, win, "macrun-wslg-x11-glx-bench");
    XMapWindow(dpy, win);
    for (;;) {
        XEvent e;
        XNextEvent(dpy, &e);
        if (e.type == MapNotify) break;
    }

    GLXContext ctx = glXCreateContext(dpy, vi, NULL, True);
    if (!ctx) { fprintf(stderr, "glXCreateContext failed\n"); return 1; }
    glXMakeCurrent(dpy, win, ctx);
    fprintf(stderr, "GL_RENDERER=%s\n", (const char *)glGetString(GL_RENDERER));

    // Set swap interval 0 if supported when requested via env, else default
    usleep(150000);

    int total = warmup + frames;
    uint32_t pixel_sample = 0;
    for (int i = 0; i < total; i++) {
        float r = (i % 3 == 0) ? 1.0f : 0.1f;
        float g = (i % 3 == 1) ? 1.0f : 0.1f;
        float b = (i % 3 == 2) ? 1.0f : 0.1f;

        int64_t t0 = mono_raw_ns();
        glViewport(0, 0, width, height);
        glClearColor(r, g, b, 1.0f);
        glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
        glXSwapBuffers(dpy, win);
        XSync(dpy, False);
        int64_t t1 = mono_raw_ns();

        if (i == warmup) {
            XImage *img = XGetImage(dpy, win, width / 2, height / 2, 1, 1, AllPlanes, ZPixmap);
            if (img) {
                pixel_sample = (uint32_t)(XGetPixel(img, 0, 0) & 0xffffff);
                XDestroyImage(img);
            }
            fprintf(stderr, "X11_READBACK_PIXEL=0x%06x\n", pixel_sample);
        }

        if (i >= warmup) {
            printf("FRAME %d %lld %lld 0\n", i - warmup, (long long)t0, (long long)t1);
            fflush(stdout);
        }
        usleep(interval_ms * 1000);
    }

    glXDestroyContext(dpy, ctx);
    XDestroyWindow(dpy, win);
    XCloseDisplay(dpy);
    return 0;
}
EOF
        gcc -O2 "$WORK/x11_glx_bench.c" -o "$CACHE_BIN/x11_glx_bench" -lX11 -lGL
    fi

    # 2. Native Wayland wl_shm + wp_presentation producer
    if [[ ! -x "$CACHE_BIN/wayland_shm_bench" ]]; then
        wayland-scanner client-header /usr/share/wayland-protocols/stable/xdg-shell/xdg-shell.xml "$WORK/xdg-shell-client-protocol.h"
        wayland-scanner private-code  /usr/share/wayland-protocols/stable/xdg-shell/xdg-shell.xml "$WORK/xdg-shell-protocol.c"
        wayland-scanner client-header /usr/share/wayland-protocols/stable/presentation-time/presentation-time.xml "$WORK/presentation-time-client-protocol.h"
        wayland-scanner private-code  /usr/share/wayland-protocols/stable/presentation-time/presentation-time.xml "$WORK/presentation-time-protocol.c"

        cat > "$WORK/wayland_shm_bench.c" << 'EOF'
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <sys/mman.h>
#include <wayland-client.h>
#include "xdg-shell-client-protocol.h"
#include "presentation-time-client-protocol.h"

static struct wl_compositor *compositor = NULL;
static struct wl_shm *shm = NULL;
static struct xdg_wm_base *wm_base = NULL;
static struct wp_presentation *presentation = NULL;
static int configured = 0;

static inline int64_t mono_raw_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC_RAW, &ts);
    return (int64_t)ts.tv_sec * 1000000000LL + ts.tv_nsec;
}

static void wm_base_ping(void *data, struct xdg_wm_base *base, uint32_t serial) {
    xdg_wm_base_pong(base, serial);
}
static const struct xdg_wm_base_listener wm_base_listener = { .ping = wm_base_ping };

static void xdg_surface_configure(void *data, struct xdg_surface *surf, uint32_t serial) {
    xdg_surface_ack_configure(surf, serial);
    configured = 1;
}
static const struct xdg_surface_listener xdg_surface_listener = { .configure = xdg_surface_configure };

static void toplevel_configure(void *data, struct xdg_toplevel *top, int32_t w, int32_t h, struct wl_array *states) {}
static void toplevel_close(void *data, struct xdg_toplevel *top) {}
static const struct xdg_toplevel_listener toplevel_listener = { .configure = toplevel_configure, .close = toplevel_close };

struct fb_record {
    int idx;
    int64_t t_start;
    int64_t t_commit;
    int64_t t_present;
    int done;
};

static void fb_sync_output(void *data, struct wp_presentation_feedback *fb, struct wl_output *output) {}
static void fb_presented(void *data, struct wp_presentation_feedback *fb,
                         uint32_t tv_sec_hi, uint32_t tv_sec_lo, uint32_t tv_nsec,
                         uint32_t refresh, uint32_t seq_hi, uint32_t seq_lo, uint32_t flags) {
    struct fb_record *rec = data;
    uint64_t sec = ((uint64_t)tv_sec_hi << 32) | tv_sec_lo;
    rec->t_present = (int64_t)(sec * 1000000000ULL + tv_nsec);
    rec->done = 1;
    wp_presentation_feedback_destroy(fb);
}
static void fb_discarded(void *data, struct wp_presentation_feedback *fb) {
    struct fb_record *rec = data;
    rec->t_present = 0;
    rec->done = -1;
    wp_presentation_feedback_destroy(fb);
}
static const struct wp_presentation_feedback_listener fb_listener = {
    .sync_output = fb_sync_output,
    .presented = fb_presented,
    .discarded = fb_discarded,
};

static void registry_global(void *data, struct wl_registry *reg, uint32_t name, const char *iface, uint32_t ver) {
    if (!strcmp(iface, wl_compositor_interface.name))
        compositor = wl_registry_bind(reg, name, &wl_compositor_interface, 4);
    else if (!strcmp(iface, wl_shm_interface.name))
        shm = wl_registry_bind(reg, name, &wl_shm_interface, 1);
    else if (!strcmp(iface, xdg_wm_base_interface.name)) {
        wm_base = wl_registry_bind(reg, name, &xdg_wm_base_interface, 1);
        xdg_wm_base_add_listener(wm_base, &wm_base_listener, NULL);
    } else if (!strcmp(iface, wp_presentation_interface.name)) {
        presentation = wl_registry_bind(reg, name, &wp_presentation_interface, 1);
    }
}
static void registry_remove(void *data, struct wl_registry *reg, uint32_t name) {}
static const struct wl_registry_listener reg_listener = { .global = registry_global, .global_remove = registry_remove };

int main(int argc, char **argv) {
    int width = argc > 1 ? atoi(argv[1]) : 800;
    int height = argc > 2 ? atoi(argv[2]) : 600;
    int warmup = argc > 3 ? atoi(argv[3]) : 5;
    int frames = argc > 4 ? atoi(argv[4]) : 40;
    int interval_ms = argc > 5 ? atoi(argv[5]) : 79;

    struct wl_display *dpy = wl_display_connect(NULL);
    if (!dpy) { fprintf(stderr, "wl_display_connect failed\n"); return 1; }
    struct wl_registry *reg = wl_display_get_registry(dpy);
    wl_registry_add_listener(reg, &reg_listener, NULL);
    wl_display_roundtrip(dpy);
    wl_display_roundtrip(dpy);

    if (!compositor || !shm || !wm_base) { fprintf(stderr, "Missing Wayland globals\n"); return 1; }

    int stride = width * 4;
    int buf_size = stride * height;
    int pool_size = buf_size * 2;
    int fd = memfd_create("wslg-wl-bench", 0);
    if (ftruncate(fd, pool_size) < 0) return 1;
    uint32_t *map = mmap(NULL, pool_size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    struct wl_shm_pool *pool = wl_shm_create_pool(shm, fd, pool_size);
    struct wl_buffer *bufs[2];
    bufs[0] = wl_shm_pool_create_buffer(pool, 0, width, height, stride, WL_SHM_FORMAT_XRGB8888);
    bufs[1] = wl_shm_pool_create_buffer(pool, buf_size, width, height, stride, WL_SHM_FORMAT_XRGB8888);

    struct wl_surface *surf = wl_compositor_create_surface(compositor);
    struct xdg_surface *xsurf = xdg_wm_base_get_xdg_surface(wm_base, surf);
    xdg_surface_add_listener(xsurf, &xdg_surface_listener, NULL);
    struct xdg_toplevel *top = xdg_surface_get_toplevel(xsurf);
    xdg_toplevel_add_listener(top, &toplevel_listener, NULL);
    xdg_toplevel_set_title(top, "macrun-wslg-wayland-bench");
    wl_surface_commit(surf);
    while (!configured && wl_display_dispatch(dpy) != -1) {}

    // Initial attach
    memset(map, 0x33, pool_size);
    wl_surface_attach(surf, bufs[0], 0, 0);
    wl_surface_damage_buffer(surf, 0, 0, width, height);
    wl_surface_commit(surf);
    wl_display_roundtrip(dpy);
    usleep(150000);

    int total = warmup + frames;
    struct fb_record *recs = calloc(total, sizeof(struct fb_record));
    uint32_t colors[3] = { 0xFFFF2020U, 0xFF20FF20U, 0xFF2020FFU };

    for (int i = 0; i < total; i++) {
        uint32_t *px = map + (i & 1) * (width * height);
        uint32_t col = colors[i % 3];

        int64_t t0 = mono_raw_ns();
        for (int p = 0; p < width * height; p++) px[p] = col;
        wl_surface_attach(surf, bufs[i & 1], 0, 0);
        wl_surface_damage_buffer(surf, 0, 0, width, height);
        recs[i].idx = i;
        recs[i].t_start = t0;
        if (presentation) {
            struct wp_presentation_feedback *fb = wp_presentation_feedback(presentation, surf);
            wp_presentation_feedback_add_listener(fb, &fb_listener, &recs[i]);
        }
        wl_surface_commit(surf);
        wl_display_flush(dpy);
        int64_t t1 = mono_raw_ns();
        recs[i].t_commit = t1;

        // Wait up to interval_ms while dispatching incoming Wayland events
        int64_t deadline = t0 + (int64_t)interval_ms * 1000000LL;
        while (mono_raw_ns() < deadline) {
            wl_display_dispatch_pending(dpy);
            usleep(1000);
            if (wl_display_prepare_read(dpy) == 0) {
                struct timeval tv = {0, 0};
                fd_set rfds;
                FD_ZERO(&rfds);
                int wfd = wl_display_get_fd(dpy);
                FD_SET(wfd, &rfds);
                if (select(wfd + 1, &rfds, NULL, NULL, &tv) > 0)
                    wl_display_read_events(dpy);
                else
                    wl_display_cancel_read(dpy);
            }
            wl_display_dispatch_pending(dpy);
        }
    }
    usleep(100000);
    wl_display_roundtrip(dpy);

    for (int i = warmup; i < total; i++) {
        printf("FRAME %d %lld %lld %lld\n",
               i - warmup,
               (long long)recs[i].t_start,
               (long long)recs[i].t_commit,
               (long long)recs[i].t_present);
    }
    fflush(stdout);
    wl_display_disconnect(dpy);
    return 0;
}
EOF
        gcc -O2 -I"$WORK" "$WORK/wayland_shm_bench.c" "$WORK/xdg-shell-protocol.c" "$WORK/presentation-time-protocol.c" \
            -o "$CACHE_BIN/wayland_shm_bench" -lwayland-client
    fi

    # 3. Darling CA Shim Mach-O producer (AppKit NSWindow -> QuartzCore CAWindowOpenGLContext -> CGLFlushDrawable -> GLX)
    if [[ ! -x "$CACHE_BIN/darling_ca_bench" ]]; then
        cat > "$WORK/darling_ca_bench.c" << 'EOF'
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <unistd.h>
#include <dlfcn.h>
#include <objc/runtime.h>
#include <objc/message.h>

struct linux_timespec { int64_t tv_sec; int64_t tv_nsec; };
static inline int64_t linux_mono_raw_ns(void) {
    struct linux_timespec ts = {0, 0};
    long ret;
    __asm__ volatile (
        "syscall"
        : "=a"(ret)
        : "a"(228), "D"(4), "S"(&ts)
        : "rcx", "r11", "memory"
    );
    return ts.tv_sec * 1000000000LL + ts.tv_nsec;
}
static inline void linux_sleep_ms(int ms) {
    struct linux_timespec req = { ms / 1000, (int64_t)(ms % 1000) * 1000000LL };
    long ret;
    __asm__ volatile (
        "syscall"
        : "=a"(ret)
        : "a"(35), "D"(&req), "S"(0)
        : "rcx", "r11", "memory"
    );
}

typedef struct { double x, y, w, h; } MRRect;
typedef id (*msg_id)(id, SEL);
typedef id (*msg_id_id)(id, SEL, id);
typedef id (*msg_id_l)(id, SEL, long);
typedef id (*msg_id_b)(id, SEL, signed char);
typedef id (*msg_init_win)(id, SEL, MRRect, unsigned long, unsigned long, signed char);
typedef id (*msg_str)(id, SEL, const char *);
typedef id (*msg_rgba)(id, SEL, double, double, double, double);

#define CLS(n) ((id)objc_getClass(n))
#define SEL_(n) sel_registerName(n)

int main(int argc, char **argv) {
    int width = argc > 1 ? atoi(argv[1]) : 800;
    int height = argc > 2 ? atoi(argv[2]) : 600;
    int warmup = argc > 3 ? atoi(argv[3]) : 5;
    int frames = argc > 4 ? atoi(argv[4]) : 40;
    int interval_ms = argc > 5 ? atoi(argv[5]) : 79;

    if (!dlopen("/System/Library/Frameworks/AppKit.framework/AppKit", RTLD_NOW)) {
        fprintf(stderr, "dlopen AppKit failed: %s\n", dlerror());
        return 2;
    }
    dlopen("/System/Library/Frameworks/QuartzCore.framework/QuartzCore", RTLD_NOW);

    id pool = ((msg_id)objc_msgSend)(((msg_id)objc_msgSend)(CLS("NSAutoreleasePool"), SEL_("alloc")), SEL_("init"));
    id app = ((msg_id)objc_msgSend)(CLS("NSApplication"), SEL_("sharedApplication"));
    ((msg_id_l)objc_msgSend)(app, SEL_("setActivationPolicy:"), 0);

    MRRect frame = { 100.0, 100.0, (double)width, (double)height };
    id win = ((msg_init_win)objc_msgSend)(
        ((msg_id)objc_msgSend)(CLS("NSWindow"), SEL_("alloc")),
        SEL_("initWithContentRect:styleMask:backing:defer:"),
        frame, 1 | 2 | 8, 2 /* NSBackingStoreBuffered */, 0);

    id title = ((msg_str)objc_msgSend)(CLS("NSString"), SEL_("stringWithUTF8String:"), "macrun-darling-ca-bench");
    ((msg_id_id)objc_msgSend)(win, SEL_("setTitle:"), title);

    id colors[3];
    colors[0] = ((msg_rgba)objc_msgSend)(CLS("NSColor"), SEL_("colorWithCalibratedRed:green:blue:alpha:"), 1.0, 0.12, 0.12, 1.0);
    colors[1] = ((msg_rgba)objc_msgSend)(CLS("NSColor"), SEL_("colorWithCalibratedRed:green:blue:alpha:"), 0.12, 1.0, 0.12, 1.0);
    colors[2] = ((msg_rgba)objc_msgSend)(CLS("NSColor"), SEL_("colorWithCalibratedRed:green:blue:alpha:"), 0.12, 0.12, 1.0, 1.0);

    ((msg_id_id)objc_msgSend)(win, SEL_("setBackgroundColor:"), colors[0]);
    ((msg_id_id)objc_msgSend)(win, SEL_("makeKeyAndOrderFront:"), (id)0);
    ((msg_id_b)objc_msgSend)(app, SEL_("activateIgnoringOtherApps:"), 1);
    ((msg_id)objc_msgSend)(win, SEL_("display"));
    linux_sleep_ms(250);

    int total = warmup + frames;
    SEL sel_bg = SEL_("setBackgroundColor:");
    SEL sel_disp = SEL_("display");
    id ca_cls = CLS("CATransaction");
    SEL sel_begin = SEL_("begin");
    SEL sel_commit = SEL_("commit");

    for (int i = 0; i < total; i++) {
        int64_t t0 = linux_mono_raw_ns();
        if (ca_cls) ((msg_id)objc_msgSend)(ca_cls, sel_begin);
        ((msg_id_id)objc_msgSend)(win, sel_bg, colors[i % 3]);
        ((msg_id)objc_msgSend)(win, sel_disp);
        if (ca_cls) ((msg_id)objc_msgSend)(ca_cls, sel_commit);
        int64_t t1 = linux_mono_raw_ns();

        if (i >= warmup) {
            printf("FRAME %d %lld %lld 0\n", i - warmup, (long long)t0, (long long)t1);
            fflush(stdout);
        }
        linux_sleep_ms(interval_ms);
    }

    (void)pool;
    return 0;
}
EOF
        SDK="/root/darling/Developer/Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk"
        clang-15 -O2 -target x86_64-apple-macos11.0 -isysroot "$SDK" -fuse-ld=lld \
            /usr/local/libexec/darling/usr/lib/libSystem.B.dylib \
            /usr/local/libexec/darling/usr/lib/libobjc.A.dylib \
            -o "$CACHE_BIN/darling_ca_bench" "$WORK/darling_ca_bench.c"
    fi

    # 4. Unix socket XPC bulk IPC benchmark (epoll + AF_UNIX SOCK_STREAM & SOCK_DGRAM)
    if [[ ! -x "$CACHE_BIN/unix_xpc_bench" ]]; then
        cat > "$WORK/unix_xpc_bench.c" << 'EOF'
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <time.h>
#include <errno.h>
#include <unistd.h>
#include <fcntl.h>
#include <sys/socket.h>
#include <sys/epoll.h>
#include <sys/wait.h>

static inline int64_t mono_raw_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC_RAW, &ts);
    return (int64_t)ts.tv_sec * 1000000000LL + ts.tv_nsec;
}

static void set_nonblock(int fd) {
    int fl = fcntl(fd, F_GETFL, 0);
    fcntl(fd, F_SETFL, fl | O_NONBLOCK);
}

// Benchmarks burst pipelined XPC-style message batches over AF_UNIX SOCK_STREAM with epoll
static void bench_size(size_t msg_size, int batch_msgs, int rounds, int req_buf_bytes) {
    int sv[2];
    if (socketpair(AF_UNIX, SOCK_STREAM, 0, sv) < 0) { perror("socketpair"); exit(1); }
    if (req_buf_bytes > 0) {
        setsockopt(sv[0], SOL_SOCKET, SO_SNDBUF, &req_buf_bytes, sizeof(req_buf_bytes));
        setsockopt(sv[0], SOL_SOCKET, SO_RCVBUF, &req_buf_bytes, sizeof(req_buf_bytes));
        setsockopt(sv[1], SOL_SOCKET, SO_SNDBUF, &req_buf_bytes, sizeof(req_buf_bytes));
        setsockopt(sv[1], SOL_SOCKET, SO_RCVBUF, &req_buf_bytes, sizeof(req_buf_bytes));
    }
    int actual_snd = 0, actual_rcv = 0;
    socklen_t optlen = sizeof(int);
    getsockopt(sv[0], SOL_SOCKET, SO_SNDBUF, &actual_snd, &optlen);
    getsockopt(sv[1], SOL_SOCKET, SO_RCVBUF, &actual_rcv, &optlen);

    set_nonblock(sv[0]);
    set_nonblock(sv[1]);

    size_t total_per_round = msg_size * (size_t)batch_msgs;
    pid_t pid = fork();
    if (pid == 0) {
        close(sv[0]);
        int ep = epoll_create1(0);
        struct epoll_event ev = { .events = EPOLLIN, .data.fd = sv[1] };
        epoll_ctl(ep, EPOLL_CTL_ADD, sv[1], &ev);
        uint8_t *rbuf = malloc(msg_size);
        for (int r = 0; r < rounds + 5; r++) {
            size_t recvd = 0;
            while (recvd < total_per_round) {
                ssize_t n = recv(sv[1], rbuf, msg_size, 0);
                if (n > 0) {
                    recvd += (size_t)n;
                } else if (errno == EAGAIN || errno == EWOULDBLOCK) {
                    struct epoll_event out;
                    epoll_wait(ep, &out, 1, -1);
                } else {
                    _exit(2);
                }
            }
            uint8_t ack = 1;
            while (send(sv[1], &ack, 1, 0) < 0) {
                if (errno != EAGAIN && errno != EWOULDBLOCK) _exit(3);
            }
        }
        free(rbuf);
        close(ep);
        close(sv[1]);
        _exit(0);
    }

    close(sv[1]);
    int ep = epoll_create1(0);
    struct epoll_event ev = { .events = EPOLLOUT | EPOLLIN, .data.fd = sv[0] };
    epoll_ctl(ep, EPOLL_CTL_ADD, sv[0], &ev);
    uint8_t *sbuf = calloc(1, msg_size);
    memset(sbuf, 0xA5, msg_size);
    double *lat_us = calloc(rounds, sizeof(double));

    for (int r = 0; r < rounds + 5; r++) {
        int64_t t0 = mono_raw_ns();
        size_t sent = 0;
        while (sent < total_per_round) {
            size_t chunk = total_per_round - sent < msg_size ? total_per_round - sent : msg_size;
            ssize_t n = send(sv[0], sbuf, chunk, 0);
            if (n > 0) {
                sent += (size_t)n;
            } else if (errno == EAGAIN || errno == EWOULDBLOCK) {
                struct epoll_event out;
                epoll_wait(ep, &out, 1, -1);
            } else {
                perror("send");
                exit(2);
            }
        }
        uint8_t ack = 0;
        while (recv(sv[0], &ack, 1, 0) <= 0) {
            if (errno == EAGAIN || errno == EWOULDBLOCK) {
                struct epoll_event out;
                epoll_wait(ep, &out, 1, -1);
            } else {
                perror("recv ack");
                exit(3);
            }
        }
        int64_t t1 = mono_raw_ns();
        if (r >= 5) lat_us[r - 5] = (double)(t1 - t0) / 1000.0;
    }

    int status = 0;
    waitpid(pid, &status, 0);
    close(ep);
    close(sv[0]);

    // Sort for median & p95
    for (int i = 0; i < rounds - 1; i++)
        for (int j = i + 1; j < rounds; j++)
            if (lat_us[j] < lat_us[i]) { double tmp = lat_us[i]; lat_us[i] = lat_us[j]; lat_us[j] = tmp; }

    double med_us = lat_us[rounds / 2];
    double p95_us = lat_us[(int)(rounds * 0.95)];
    double gbps = ((double)total_per_round / (1024.0 * 1024.0 * 1024.0)) / (med_us / 1e6);
    printf("IPC msg_kb=%zu batch=%d sndbuf=%d rcvbuf=%d median_us=%.1f p95_us=%.1f throughput_GiBps=%.2f\n",
           msg_size / 1024, batch_msgs, actual_snd, actual_rcv, med_us, p95_us, gbps);
    free(sbuf);
    free(lat_us);
}

int main(int argc, char **argv) {
    int req_buf = argc > 1 ? atoi(argv[1]) : 0;
    bench_size(4 * 1024,   64,  80, req_buf);
    bench_size(64 * 1024,  32,  60, req_buf);
    bench_size(256 * 1024, 16,  50, req_buf);
    return 0;
}
EOF
        gcc -O2 "$WORK/unix_xpc_bench.c" -o "$CACHE_BIN/unix_xpc_bench"
    fi
}

# ---------------------------------------------------------------------------
# Start/stop isolated AF_VSOCK ftrace capture for Weston <-> Windows msrdc.exe
# ---------------------------------------------------------------------------
start_vsock_trace() {
    mkdir -p "$INST"
    echo mono_raw > "$INST/trace_clock"
    echo 32768 > "$INST/buffer_size_kb"
    echo 'family == 40 && ret > 0' > "$INST/events/sock/sock_send_length/filter"
    echo 'family == 40 && ret > 0' > "$INST/events/sock/sock_recv_length/filter"
    echo 1 > "$INST/events/sock/sock_send_length/enable"
    echo 1 > "$INST/events/sock/sock_recv_length/enable"
    echo > "$INST/trace"
    echo 1 > "$INST/tracing_on"
}

stop_vsock_trace() {
    local out_trace="$1"
    echo 0 > "$INST/tracing_on"
    grep -v 'kworker/' "$INST/trace" | grep -v '^#' > "$out_trace" || true
    echo 0 > "$INST/events/sock/sock_send_length/enable"
    echo 0 > "$INST/events/sock/sock_recv_length/enable"
    rmdir "$INST" 2>/dev/null || true
}

# ---------------------------------------------------------------------------
# Run one visual mode and correlate client commit -> Weston -> Windows msrdc.exe
# ---------------------------------------------------------------------------
run_visual_mode() {
    local mode_name="$1"
    local frames_file="$WORK/${mode_name}_frames.txt"
    local trace_file="$WORK/${mode_name}_vsock.txt"
    local err_file="$WORK/${mode_name}_stderr.txt"

    start_vsock_trace

    if [[ "$mode_name" == "darling-ca" ]]; then
        local fwd=(env DISPLAY="$DISPLAY" CFLOG_FORCE_STDERR=1)
        if [[ -n "$GL_ENV" ]]; then
            # shellcheck disable=SC2206
            local extra=($GL_ENV)
            fwd+=("${extra[@]}")
        else
            # Default macrun Darling GLX settings from wsl/run-mac-app.sh
            fwd+=("LIBGL_ALWAYS_SOFTWARE=1" "GALLIUM_DRIVER=llvmpipe" "MESA_LOADER_DRIVER_OVERRIDE=llvmpipe")
        fi
        setsid -w timeout -s KILL 90 darling shell "${fwd[@]}" \
            "/Volumes/SystemRoot$CACHE_BIN/darling_ca_bench" \
            "$WIDTH" "$HEIGHT" "$WARMUP" "$FRAMES" "$INTERVAL_MS" \
            < /dev/null > "$frames_file" 2> "$err_file"
    elif [[ "$mode_name" == "x11-glx" ]]; then
        if [[ -n "$GL_ENV" ]]; then
            env $GL_ENV "$CACHE_BIN/x11_glx_bench" "$WIDTH" "$HEIGHT" "$WARMUP" "$FRAMES" "$INTERVAL_MS" \
                > "$frames_file" 2> "$err_file"
        else
            "$CACHE_BIN/x11_glx_bench" "$WIDTH" "$HEIGHT" "$WARMUP" "$FRAMES" "$INTERVAL_MS" \
                > "$frames_file" 2> "$err_file"
        fi
    elif [[ "$mode_name" == "wayland-shm" ]]; then
        "$CACHE_BIN/wayland_shm_bench" "$WIDTH" "$HEIGHT" "$WARMUP" "$FRAMES" "$INTERVAL_MS" \
            > "$frames_file" 2> "$err_file"
    fi

    usleep_cmd() { python3 -c "import time; time.sleep(0.15)"; }
    usleep_cmd
    stop_vsock_trace "$trace_file"

    python3 - "$mode_name" "$frames_file" "$trace_file" "$err_file" "$WIDTH" "$HEIGHT" >> "$WORK/results.jsonl" << 'PYEOF'
import json, re, statistics, sys

mode, frames_path, trace_path, err_path, w_str, h_str = sys.argv[1:7]
frames = []
with open(frames_path) as f:
    for line in f:
        if line.startswith("FRAME "):
            parts = line.split()
            frames.append({
                "idx": int(parts[1]),
                "t0_ns": int(parts[2]),
                "t1_ns": int(parts[3]),
                "t_wp_ns": int(parts[4]),
            })

# Parse weston AF_VSOCK sends and GrfxFrameAcknowledge recvs (length == 40).
# Note: when PIDs exceed saved_cmdlines_size, ftrace prints "<...>-PID" instead of "weston-PID";
# kworker (9p) is already filtered out in stop_vsock_trace, leaving only weston AF_VSOCK traffic.
sends = []
acks = []
pat = re.compile(r'-\d+\s+\[\d+\]\s+\S+\s+(\d+\.\d+):\s+(sock_send_length|sock_recv_length):.*length = (\d+)')
with open(trace_path) as f:
    for line in f:
        m = pat.search(line)
        if not m:
            continue
        sec_str, ev, length_str = m.groups()
        sec_part, frac_part = sec_str.split('.')
        ts_ns = int(sec_part) * 1_000_000_000 + int(frac_part.ljust(9, '0')[:9])
        length = int(length_str)
        if ev == "sock_send_length" and length >= 20:
            sends.append((ts_ns, length))
        elif ev == "sock_recv_length" and length in (40, 44):
            # 40B = RDPGFX_FRAME_ACKNOWLEDGE_PDU (use_gfxredir=0)
            # 44B = GFXREDIR_PRESENT_BUFFER_ACK_PDU (use_gfxredir=1 DAX shared memory)
            acks.append(ts_ns)

client_ms = []
to_weston_tx_start_ms = []
weston_tx_dur_ms = []
to_wp_present_ms = []
to_msrdc_ack_ms = []
bytes_per_frame = []

for idx, fr in enumerate(frames):
    t0 = fr["t0_ns"]
    t1 = fr["t1_ns"]
    t_next = frames[idx + 1]["t0_ns"] if idx + 1 < len(frames) else t0 + 250_000_000
    client_ms.append((t1 - t0) / 1e6)
    if fr["t_wp_ns"] > t0:
        to_wp_present_ms.append((fr["t_wp_ns"] - t0) / 1e6)

    # Match Weston AF_VSOCK burst in [t0, t_next): use final FrameAck in burst
    # because X11/XWM ARGB surfaces emit two RDP-GFX frames per commit (alpha plane + RGB bitmap plane).
    win_sends = [(ts, ln) for (ts, ln) in sends if t0 <= ts < t_next]
    win_acks = [ts for ts in acks if t0 <= ts < t_next]
    if win_sends and win_acks:
        first_send = win_sends[0][0]
        valid_acks = [a for a in win_acks if a >= first_send]
        if valid_acks:
            ack_ts = valid_acks[-1]
            pre_ack_sends = [(ts, ln) for (ts, ln) in win_sends if ts <= ack_ts]
            last_send = pre_ack_sends[-1][0]
            total_bytes = sum(ln for (_, ln) in pre_ack_sends)
            to_weston_tx_start_ms.append((first_send - t0) / 1e6)
            weston_tx_dur_ms.append((last_send - first_send) / 1e6)
            to_msrdc_ack_ms.append((ack_ts - t0) / 1e6)
            bytes_per_frame.append(total_bytes)

def stats(arr):
    if not arr:
        return None
    s = sorted(arr)
    n = len(s)
    return {
        "n": n,
        "min": round(s[0], 3),
        "p50": round(statistics.median(s), 3),
        "mean": round(statistics.mean(s), 3),
        "p95": round(s[min(n - 1, int(n * 0.95))], 3),
        "max": round(s[-1], 3),
    }

SCANOUT_60HZ_HALF_MS = 1000.0 / 60.0 / 2.0  # 8.333 ms mean/median scanout wait on 60 Hz panel
e2e_scanout = [x + SCANOUT_60HZ_HALF_MS for x in to_msrdc_ack_ms]

meta_err = open(err_path).read().strip().splitlines()[:5]
rec = {
    "mode": mode,
    "geometry": f"{w_str}x{h_str}",
    "frames_requested": len(frames),
    "frames_matched_vsock": len(to_msrdc_ack_ms),
    "client_commit_swap_ms": stats(client_ms),
    "commit_to_weston_vsock_start_ms": stats(to_weston_tx_start_ms),
    "weston_rdpgfx_tx_ms": stats(weston_tx_dur_ms),
    "commit_to_wp_presentation_ms": stats(to_wp_present_ms),
    "commit_to_msrdc_ack_ms": stats(to_msrdc_ack_ms),
    "commit_to_pixels_visible_60hz_ms": stats(e2e_scanout),
    "vsock_bytes_per_frame_median": int(statistics.median(bytes_per_frame)) if bytes_per_frame else 0,
    "notes": meta_err,
}
print(json.dumps(rec))
PYEOF
}

build_helpers
: > "$WORK/results.jsonl"

if [[ "$MODE" == "all" || "$MODE" == "darling-ca" ]]; then
    run_visual_mode "darling-ca"
fi
if [[ "$MODE" == "all" || "$MODE" == "x11-glx" ]]; then
    run_visual_mode "x11-glx"
fi
if [[ "$MODE" == "all" || "$MODE" == "wayland-shm" ]]; then
    run_visual_mode "wayland-shm"
fi
if [[ "$MODE" == "all" || "$MODE" == "ipc-xpc" ]]; then
    "$CACHE_BIN/unix_xpc_bench" 0 > "$WORK/ipc_default.txt"
    python3 - "$WORK/ipc_default.txt" >> "$WORK/results.jsonl" << 'PYEOF'
import json, sys
lines = [l.strip() for l in open(sys.argv[1]) if l.startswith("IPC ")]
print(json.dumps({"mode": "ipc-xpc", "results": lines}))
PYEOF
fi

python3 - "$WORK/results.jsonl" "$JSON_OUT" << 'PYEOF'
import json, pathlib, re, subprocess, sys

records = [json.loads(line) for line in open(sys.argv[1]) if line.strip()]
json_out = sys.argv[2]
if json_out:
    with open(json_out, "w") as f:
        json.dump(records, f, indent=2)

gfxredir = "unknown"
repaint_win = "unknown"
wlog = pathlib.Path("/mnt/wslg/weston.log")
if wlog.exists():
    txt = wlog.read_text(errors="replace")
    mg = re.findall(r"RDP backend: use_gfxredir = (\d+)", txt)
    mr = re.findall(r"Output repaint window is (\d+) ms maximum", txt)
    if mg: gfxredir = mg[-1]
    if mr: repaint_win = f"{mr[-1]}ms"
wmem_def = subprocess.check_output(["sysctl", "-n", "net.core.wmem_default"], text=True).strip()
wmem_max = subprocess.check_output(["sysctl", "-n", "net.core.wmem_max"], text=True).strip()

print("=" * 98)
print(f"WSLg State: use_gfxredir={gfxredir} | repaint-window={repaint_win} | wmem_default={wmem_def} | wmem_max={wmem_max}")
print("=" * 98)
print(f"{'Mode':<14} | {'Geom':<9} | {'Swap p50':>9} | {'->Weston':>9} | {'RDP-TX':>8} | {'->MSRDCAck':>11} | {'->Pixels(60Hz)':>15} | {'p95 Ack':>9}")
print("-" * 98)
for r in records:
    if r["mode"] == "ipc-xpc":
        continue
    sw = r["client_commit_swap_ms"]["p50"] if r["client_commit_swap_ms"] else -1
    ws = r["commit_to_weston_vsock_start_ms"]["p50"] if r["commit_to_weston_vsock_start_ms"] else -1
    tx = r["weston_rdpgfx_tx_ms"]["p50"] if r["weston_rdpgfx_tx_ms"] else -1
    ak = r["commit_to_msrdc_ack_ms"]["p50"] if r["commit_to_msrdc_ack_ms"] else -1
    px = r["commit_to_pixels_visible_60hz_ms"]["p50"] if r["commit_to_pixels_visible_60hz_ms"] else -1
    p95 = r["commit_to_msrdc_ack_ms"]["p95"] if r["commit_to_msrdc_ack_ms"] else -1
    print(f"{r['mode']:<14} | {r['geometry']:<9} | {sw:>7.2f}ms | {ws:>7.2f}ms | {tx:>6.2f}ms | {ak:>9.2f}ms | {px:>13.2f}ms | {p95:>7.2f}ms")
    if r.get("vsock_bytes_per_frame_median"):
        print(f"   └─ matched={r['frames_matched_vsock']}/{r['frames_requested']} frames, vsock_bytes/frame={r['vsock_bytes_per_frame_median']:,}, notes={r['notes'][:2]}")
print("=" * 98)
for r in records:
    if r["mode"] == "ipc-xpc":
        print("Unix Socket XPC Bulk IPC:")
        for line in r["results"]:
            print("  ", line)
PYEOF
