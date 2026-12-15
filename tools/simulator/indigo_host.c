// Lumenwing's stand-in for the Mac side of Simulator input (SimulatorKit on a Mac).
//
// In a simulator, backboardd loads Apple's SimulatorHID (SimulatorClient's IndigoHIDSystemSpawnLoopback). SimulatorHID
// builds the phone's virtual HID services and registers its receive port, once, at the bootstrap name
// IndigoHIDRegistrationPort. On a Mac the host holds that name and turns the Simulator window's clicks into "Indigo"
// Mach messages for that port. This launchd job (MachServices IndigoHIDRegistrationPort) is that host here: it takes
// the registration, creates the main display's touchscreen, and plays the touch requests a host tool drops in a file.
//
// Request file (argv[1]; renamed to <file>.done when played, a log beside it in <file>.log), one command per line:
//   display <uid>                     the main display's UID (backboardd's CADisplay uniqueId); before the first touch
//   swipe <x1> <y1> <x2> <y2> <ms> [edge]   one finger, coordinates 0..1 from the top left; edge none|top|left|bottom|right
//   tap <x> <y>
//   wait <ms>
//
// Message layout (CoreSimulator 1174.21 / Xcode 27.2): mach_msg_header_t, u32 payload size 0xa0 at 0x18, u8 payload
// count at 0x1c, payloads from 0x20. A touch is two payloads, the hand then its finger (type 0xb, digitizer).
#include <mach/mach.h>
#include <mach/mach_time.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

extern mach_port_t bootstrap_port;
extern kern_return_t bootstrap_check_in(mach_port_t, const char *, mach_port_t *);

enum { HEAD = 0x20, PAYLOAD = 0xa0, TYPE_DIGITIZER = 0xb, TYPE_SERVICE = 0x7fff0001, TARGET_TOUCH = 0x32 };
enum { PHASE_DOWN, PHASE_MOVE, PHASE_UP };

static FILE *logf_;
static void say(const char *format, ...) {
    if (!logf_) return;
    time_t now = time(NULL);
    struct tm tm;
    localtime_r(&now, &tm);
    fprintf(logf_, "%02d:%02d:%02d ", tm.tm_hour, tm.tm_min, tm.tm_sec);
    va_list args;
    va_start(args, format);
    vfprintf(logf_, format, args);
    va_end(args);
    fputc('\n', logf_);
    fflush(logf_);
}

static uint64_t now_ns(void) {
    static mach_timebase_info_data_t base;
    if (!base.denom) mach_timebase_info(&base);
    return mach_absolute_time() * base.numer / base.denom;
}

static void put32(uint8_t *m, unsigned at, uint32_t v) { memcpy(m + at, &v, 4); }
static void put64(uint8_t *m, unsigned at, uint64_t v) { memcpy(m + at, &v, 8); }
static void putf(uint8_t *m, unsigned at, double v) { memcpy(m + at, &v, 8); }

static uint8_t *message(unsigned payloads) {
    uint8_t *m = calloc(1, HEAD + payloads * PAYLOAD);
    if (!m) return NULL;
    put32(m, 0x18, PAYLOAD);
    m[0x1c] = (uint8_t)payloads;
    return m;
}

static mach_port_t hid = MACH_PORT_NULL;

static int send_message(uint8_t *m) {
    if (!m) return -1;
    if (hid == MACH_PORT_NULL) { free(m); return -1; }
    mach_msg_header_t *h = (mach_msg_header_t *)m;
    h->msgh_bits = MACH_MSGH_BITS(MACH_MSG_TYPE_COPY_SEND, 0);
    h->msgh_size = HEAD + m[0x1c] * PAYLOAD;
    h->msgh_remote_port = hid;
    h->msgh_local_port = MACH_PORT_NULL;
    h->msgh_id = 0;
    kern_return_t kr = mach_msg(h, MACH_SEND_MSG | MACH_SEND_TIMEOUT, h->msgh_size, 0, MACH_PORT_NULL, 2000, MACH_PORT_NULL);
    free(m);
    if (kr) say("send failed: 0x%x", kr);
    return kr ? -1 : 0;
}

// Service op 1: a touchscreen for a display (built in, the display's UID from 0x45), filed by SimulatorHID as target 0x32.
static int create_touchscreen(const char *uid) {
    uint8_t *m = message(1);
    if (!m) return -1;
    put32(m, 0x20, TYPE_SERVICE);
    put32(m, 0x30, 1);
    put32(m, 0x40, 0x40000001);
    m[0x44] = 1;
    size_t n = strlen(uid);
    memcpy(m + 0x45, uid, n > 63 ? 63 : n);
    say("touchscreen for display %s", uid);
    return send_message(m);
}

// One finger at (x, y), 0..1 from the top left. Down and up carry range and touch (mask 3), a move the position (4);
// the edge a touch began on rides on every message, as Simulator sends it.
static int touch(int phase, double x, double y, unsigned edge) {
    static const uint32_t edges[5] = {0, 0x02040000, 0x08040000, 0x01040000, 0x04040000};
    uint32_t mask = edge <= 4 ? edges[edge] : 0x40000;
    uint32_t touching = phase != PHASE_UP;
    mask |= phase == PHASE_MOVE ? 4 : 3;
    uint8_t *m = message(2);
    if (!m) return -1;
    uint64_t ns = now_ns();
    put32(m, 0x20, TYPE_DIGITIZER);
    put64(m, 0x24, ns);
    put32(m, 0x30, 0x00400002);
    put32(m, 0x34, 1);
    put32(m, 0x38, mask);
    putf(m, 0x3c, x);
    putf(m, 0x44, y);
    put32(m, 0x64, touching);
    put32(m, 0x68, touching);
    put32(m, 0x6c, TARGET_TOUCH);
    put32(m, 0x70, 1);
    put32(m, 0x74, 2);
    m[0xb0] = 0xff;
    m[0xb1] = 0x01;
    // the finger: the hand's payload with its own identity and shape
    memcpy(m + 0xc0, m + 0x20, PAYLOAD);
    put32(m, 0xd0, 1);
    put32(m, 0xd4, 2);
    putf(m, 0xfc, 90.0);
    putf(m, 0x118, 1.5);
    putf(m, 0x120, 1.5);
    putf(m, 0x128, 0.0);
    putf(m, 0x130, 4.6);
    putf(m, 0x138, 3.8);
    return send_message(m);
}

static unsigned edge_named(const char *name) {
    static const char *names[5] = {"none", "top", "left", "bottom", "right"};
    for (unsigned i = 0; i < 5; i++)
        if (name && !strcmp(name, names[i])) return i;
    return 0;
}

static void pause_ms(double ms) { if (ms > 0) usleep((useconds_t)(ms * 1000)); }

static void swipe(double x1, double y1, double x2, double y2, double ms, unsigned edge) {
    int steps = ms > 40 ? (int)(ms / 20) : 2;
    touch(PHASE_DOWN, x1, y1, edge);
    for (int i = 1; i <= steps; i++) {
        pause_ms(ms / steps);
        double t = (double)i / steps;
        touch(PHASE_MOVE, x1 + (x2 - x1) * t, y1 + (y2 - y1) * t, edge);
    }
    touch(PHASE_UP, x2, y2, edge);
    say("swipe %.3f,%.3f -> %.3f,%.3f in %.0f ms (%d moves, edge %u)", x1, y1, x2, y2, ms, steps, edge);
}

static void play(const char *path) {
    FILE *f = fopen(path, "r");
    if (!f) return;
    char line[256];
    while (fgets(line, sizeof line, f)) {
        char word[16] = {0}, extra[16] = {0};
        double a, b, c, d, e;
        if (sscanf(line, "%15s", word) != 1) continue;
        if (!strcmp(word, "display")) {
            char uid[64] = {0};
            if (sscanf(line, "%*s %63s", uid) == 1) create_touchscreen(uid);
        } else if (!strcmp(word, "swipe") && sscanf(line, "%*s %lf %lf %lf %lf %lf %15s", &a, &b, &c, &d, &e, extra) >= 5) {
            swipe(a, b, c, d, e, edge_named(extra));
        } else if (!strcmp(word, "tap") && sscanf(line, "%*s %lf %lf", &a, &b) == 2) {
            touch(PHASE_DOWN, a, b, 0);
            pause_ms(60);
            touch(PHASE_UP, a, b, 0);
            say("tap %.3f,%.3f", a, b);
        } else if (!strcmp(word, "wait") && sscanf(line, "%*s %lf", &a) == 1) {
            pause_ms(a);
        } else {
            say("unknown request: %s", word);
        }
    }
    fclose(f);
    char done[1024];
    snprintf(done, sizeof done, "%s.done", path);
    rename(path, done);
}

int main(int argc, char **argv) {
    if (argc < 2) return 64;
    char logpath[1024];
    snprintf(logpath, sizeof logpath, "%s.log", argv[1]);
    logf_ = fopen(logpath, "a");
    mach_port_t registration = MACH_PORT_NULL;
    kern_return_t kr = bootstrap_check_in(bootstrap_port, "IndigoHIDRegistrationPort", &registration);
    say("started, check-in 0x%x, requests in %s", kr, argv[1]);
    if (kr) return 1;
    for (;;) {
        struct { mach_msg_header_t h; uint8_t body[512]; mach_msg_trailer_t t; } in;
        memset(&in, 0, sizeof in);
        kr = mach_msg(&in.h, MACH_RCV_MSG | MACH_RCV_TIMEOUT | MACH_RCV_LARGE, 0, sizeof in, registration, 500, MACH_PORT_NULL);
        if (kr == MACH_MSG_SUCCESS) {
            if (in.h.msgh_remote_port != MACH_PORT_NULL) {
                if (hid != MACH_PORT_NULL) mach_port_deallocate(mach_task_self(), hid);
                hid = in.h.msgh_remote_port;
                say("SimulatorHID registered (port 0x%x, id 0x%x, %u bytes)", hid, in.h.msgh_id, in.h.msgh_size);
            } else {
                mach_msg_destroy(&in.h);
            }
        } else if (kr != MACH_RCV_TIMED_OUT) {
            say("registration receive: 0x%x", kr);
            usleep(200000);
        }
        if (hid != MACH_PORT_NULL && access(argv[1], R_OK) == 0) play(argv[1]);
    }
}
