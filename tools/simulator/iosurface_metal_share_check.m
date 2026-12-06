// Does a GPU render by one process reach an IOSurface that another process created and passed to it by Mach port?
// This is the simulator's framebuffer path: SimRenderServer creates the framebuffers, CoreSimulator hands them by Mach
// port to SimMetalHost, which renders backboardd's frames into IOSurface-backed Metal textures. Measured 2026-12-06 in
// boot ios-standalone-idbqdk6g: 3 frames committed and read back, yet all three framebuffers stayed exactly zero.
// Parent: creates the surface, registers its Mach port with launchd under a name, spawns itself as the renderer, then
// reads the memory with no lock. Renderer: looks the name up, gets the surface from the port, clears it to
// opaque red with a render pass, draws nothing else, commits and waits.
// Build with Xcode's clang; run under Lumenwing as "macrun-s59-metal-probe" (a name the simulator Metal device serves).
#import <Foundation/Foundation.h>
#import <IOSurface/IOSurface.h>
#import <Metal/Metal.h>
#include <mach/mach.h>
#include <servers/bootstrap.h>
#include <spawn.h>
#include <stdio.h>
#include <string.h>
#include <sys/wait.h>

extern char **environ;
enum { W = 64, H = 64 };

static const char *service = "com.lumenwing.test.framebuffer";

static int render(void) {
    mach_port_t port = MACH_PORT_NULL;
    kern_return_t kr = bootstrap_look_up(bootstrap_port, service, &port);
    if (kr || !MACH_PORT_VALID(port)) { printf("renderer: bootstrap_look_up(%s) failed %d\n", service, kr); return 5; }
    IOSurfaceRef surface = IOSurfaceLookupFromMachPort(port);
    if (!surface) { puts("renderer: IOSurfaceLookupFromMachPort failed"); return 6; }
    printf("renderer: surface %u, %zux%zu, base %p\n", IOSurfaceGetID(surface), IOSurfaceGetWidth(surface), IOSurfaceGetHeight(surface),
           IOSurfaceGetBaseAddress(surface));
    id<MTLDevice> device = MTLCreateSystemDefaultDevice();
    if (!device) { puts("renderer: no Metal device"); return 7; }
    MTLTextureDescriptor *descriptor = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
                                                                                          width:W height:H mipmapped:NO];
    descriptor.usage = MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead;
    id<MTLTexture> texture = [device newTextureWithDescriptor:descriptor iosurface:surface plane:0];
    if (!texture) { puts("renderer: no IOSurface texture"); return 8; }
    id<MTLCommandQueue> queue = [device newCommandQueue];
    id<MTLCommandBuffer> commands = [queue commandBuffer];
    MTLRenderPassDescriptor *pass = [MTLRenderPassDescriptor renderPassDescriptor];
    pass.colorAttachments[0].texture = texture;
    pass.colorAttachments[0].loadAction = MTLLoadActionClear;
    pass.colorAttachments[0].storeAction = MTLStoreActionStore;
    pass.colorAttachments[0].clearColor = MTLClearColorMake(1, 0, 0, 1);  // opaque red
    [[commands renderCommandEncoderWithDescriptor:pass] endEncoding];
    [commands commit];
    [commands waitUntilCompleted];
    const volatile uint8_t *mine = IOSurfaceGetBaseAddress(surface);
    printf("renderer: after waitUntilCompleted its own view BGRA %u %u %u %u (status %ld)\n", mine[0], mine[1], mine[2], mine[3],
           (long)commands.status);
    CFRelease(surface);
    return 0;
}

int main(int argc, char **argv) {
    setvbuf(stdout, NULL, _IONBF, 0);
    @autoreleasepool {
        if (argc == 2 && !strcmp(argv[1], "render")) return render();
        NSDictionary *properties = @{
            (id)kIOSurfaceWidth: @(W), (id)kIOSurfaceHeight: @(H), (id)kIOSurfaceBytesPerElement: @4,
            (id)kIOSurfaceBytesPerRow: @(W * 4), (id)kIOSurfacePixelFormat: @((uint32_t)'BGRA'),
        };
        IOSurfaceRef surface = IOSurfaceCreate((__bridge CFDictionaryRef)properties);
        if (!surface) { puts("FAIL no IOSurface"); return 2; }
        mach_port_t port = IOSurfaceCreateMachPort(surface);
        if (!MACH_PORT_VALID(port)) { puts("FAIL no surface Mach port"); return 3; }
        // The surface port travels in a message (launchd's lookup reply), as CoreSimulator's XPC carries framebuffers.
        kern_return_t kr = bootstrap_register(bootstrap_port, (char *)service, port);
        if (kr) { printf("FAIL bootstrap_register %d\n", kr); return 3; }
        const volatile uint8_t *pixels = IOSurfaceGetBaseAddress(surface);
        printf("creator: surface %u, first pixel before %u %u %u %u\n", IOSurfaceGetID(surface), pixels[0], pixels[1], pixels[2], pixels[3]);
        char *child_argv[] = { argv[0], "render", NULL };
        pid_t child;
        int error = posix_spawn(&child, argv[0], NULL, NULL, child_argv, environ);
        if (error) { printf("FAIL posix_spawn %d\n", error); return 4; }
        int status = 0;
        waitpid(child, &status, 0);
        printf("creator: renderer exited %d\n", WIFEXITED(status) ? WEXITSTATUS(status) : -1);
        const volatile uint8_t *last = pixels + (H - 1) * IOSurfaceGetBytesPerRow(surface) + (W - 1) * 4;
        printf("creator: first pixel after BGRA %u %u %u %u, last %u %u %u %u\n",
               pixels[0], pixels[1], pixels[2], pixels[3], last[0], last[1], last[2], last[3]);
        int red = pixels[2] == 255 && pixels[1] == 0 && pixels[0] == 0 && pixels[3] == 255 && last[2] == 255;
        puts(red ? "PASS the other process's GPU render reached the creator's memory"
                 : "FAIL the creator never sees the other process's GPU render");
        return red ? 0 : 1;
    }
}
