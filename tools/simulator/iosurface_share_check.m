// Do two processes that share one IOSurface see the same memory?
// The simulator's framebuffers are made by SimRenderServer and drawn by SimMetalHost (for backboardd): if a
// writer's pixels never reach the creator, every frame stays black there. No GPU needed.
// Parent: creates the surface, spawns itself as the writer, then reads the memory. Writer: looks the surface up
// by its mach port (as CoreSimulator passes framebuffers) and by global ID, writes red, exits.
#import <Foundation/Foundation.h>
#import <IOSurface/IOSurface.h>
#include <mach/mach.h>
#include <servers/bootstrap.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/wait.h>

extern char **environ;
enum { W = 64, H = 64 };

static int writer(uint32_t global_id) {
    IOSurfaceRef surface = IOSurfaceLookup(global_id);
    if (!surface) { printf("writer: IOSurfaceLookup(%u) failed\n", global_id); return 5; }
    IOSurfaceLock(surface, 0, NULL);
    uint8_t *pixels = IOSurfaceGetBaseAddress(surface);
    size_t row = IOSurfaceGetBytesPerRow(surface);
    for (int y = 0; y < H; y++)
        for (int x = 0; x < W; x++) { uint8_t *p = pixels + y * row + x * 4; p[0] = 0; p[1] = 0; p[2] = 255; p[3] = 255; }
    IOSurfaceUnlock(surface, 0, NULL);
    printf("writer: wrote red into surface %u\n", global_id);
    CFRelease(surface);
    return 0;
}

int main(int argc, char **argv) {
    @autoreleasepool {
        if (argc == 3 && !strcmp(argv[1], "write")) return writer((uint32_t)strtoul(argv[2], NULL, 10));
        NSDictionary *properties = @{
            (id)kIOSurfaceWidth: @(W), (id)kIOSurfaceHeight: @(H), (id)kIOSurfaceBytesPerElement: @4,
            (id)kIOSurfaceBytesPerRow: @(W * 4), (id)kIOSurfacePixelFormat: @((uint32_t)'BGRA'),
            (id)kIOSurfaceIsGlobal: @YES,
        };
        IOSurfaceRef surface = IOSurfaceCreate((__bridge CFDictionaryRef)properties);
        if (!surface) { puts("FAIL no IOSurface"); return 2; }
        uint32_t global_id = IOSurfaceGetID(surface);
        const volatile uint8_t *pixels = IOSurfaceGetBaseAddress(surface);
        printf("creator: surface %u, first pixel before %u %u %u %u\n", global_id, pixels[0], pixels[1], pixels[2], pixels[3]);
        char id_text[16]; snprintf(id_text, sizeof id_text, "%u", global_id);
        char *child_argv[] = { argv[0], "write", id_text, NULL };
        pid_t child;
        int error = posix_spawn(&child, argv[0], NULL, NULL, child_argv, environ);
        if (error) { printf("FAIL posix_spawn %d\n", error); return 3; }
        int status = 0;
        waitpid(child, &status, 0);
        printf("creator: writer exited %d\n", WIFEXITED(status) ? WEXITSTATUS(status) : -1);
        const volatile uint8_t *last = pixels + (H - 1) * IOSurfaceGetBytesPerRow(surface) + (W - 1) * 4;
        printf("creator: first pixel after BGRA %u %u %u %u, last %u %u %u %u\n",
               pixels[0], pixels[1], pixels[2], pixels[3], last[0], last[1], last[2], last[3]);
        int red = pixels[2] == 255 && pixels[0] == 0 && last[2] == 255;
        puts(red ? "PASS the writer's pixels reached the creator's memory"
                 : "FAIL the creator never sees the other process's writes (each has its own copy)");
        return red ? 0 : 1;
    }
}
