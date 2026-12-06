// Does a GPU render into an IOSurface-backed Metal texture reach the IOSurface's memory?
// The simulator's framebuffers are exactly such textures: if this prints red, backboardd's frames can reach the screen.
// Build with Xcode's clang; run under Lumenwing as "macrun-s59-metal-probe" (a name the simulator Metal device serves).
#import <Foundation/Foundation.h>
#import <IOSurface/IOSurface.h>
#import <Metal/Metal.h>
#include <stdio.h>
#include <unistd.h>

int main(void) {
    @autoreleasepool {
        enum { W = 64, H = 64 };
        NSDictionary *properties = @{
            (id)kIOSurfaceWidth: @(W), (id)kIOSurfaceHeight: @(H), (id)kIOSurfaceBytesPerElement: @4,
            (id)kIOSurfaceBytesPerRow: @(W * 4), (id)kIOSurfacePixelFormat: @((uint32_t)'BGRA'),
        };
        IOSurfaceRef surface = IOSurfaceCreate((__bridge CFDictionaryRef)properties);
        if (!surface) { puts("FAIL no IOSurface"); return 2; }
        id<MTLDevice> device = MTLCreateSystemDefaultDevice();
        if (!device) { puts("FAIL no Metal device"); return 3; }
        printf("device: %s\n", device.name.UTF8String);
        MTLTextureDescriptor *descriptor = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
                                                                                              width:W height:H mipmapped:NO];
        descriptor.usage = MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead;
        id<MTLTexture> texture = [device newTextureWithDescriptor:descriptor iosurface:surface plane:0];
        if (!texture) { puts("FAIL no IOSurface texture"); return 4; }
        id<MTLCommandQueue> queue = [device newCommandQueue];
        id<MTLCommandBuffer> commands = [queue commandBuffer];
        MTLRenderPassDescriptor *pass = [MTLRenderPassDescriptor renderPassDescriptor];
        pass.colorAttachments[0].texture = texture;
        pass.colorAttachments[0].loadAction = MTLLoadActionClear;
        pass.colorAttachments[0].storeAction = MTLStoreActionStore;
        pass.colorAttachments[0].clearColor = MTLClearColorMake(1, 0, 0, 1);  // opaque red
        [[commands renderCommandEncoderWithDescriptor:pass] endEncoding];
        __block volatile int completed = 0;
        [commands addCompletedHandler:^(id<MTLCommandBuffer> buffer) { (void)buffer; completed = 1; }];
        [commands commit];
        // SimMetalHost commits and continues; it does not wait on each frame. Watch the memory without waiting, as the
        // display process would; only then fall back to waitUntilCompleted.
        const volatile uint8_t *watch = IOSurfaceGetBaseAddress(surface);
        int seen_without_wait = 0;
        for (int i = 0; i < 300 && !seen_without_wait; i++) {  // up to ~3 s
            if (watch[2] == 255 && watch[0] == 0) seen_without_wait = 1; else usleep(10000);
        }
        printf("without waitUntilCompleted: %s (completion handler ran: %d)\n",
               seen_without_wait ? "red reached the memory" : "memory still not red after 3 s", completed);
        [commands waitUntilCompleted];
        // As the simulator's SimRenderServer sees a framebuffer: the memory itself, with no lock taken by the renderer's
        // process. A lock may make a copying implementation write its private copy back, which would hide the bug.
        const volatile uint8_t *raw = IOSurfaceGetBaseAddress(surface);
        printf("before any lock: first pixel BGRA %u %u %u %u\n", raw[0], raw[1], raw[2], raw[3]);
        int raw_red = raw[2] == 255 && raw[1] == 0 && raw[0] == 0;
        IOSurfaceLock(surface, kIOSurfaceLockReadOnly, NULL);
        const uint8_t *pixels = IOSurfaceGetBaseAddress(surface);
        const uint8_t *last = pixels + (H - 1) * IOSurfaceGetBytesPerRow(surface) + (W - 1) * 4;
        printf("first pixel BGRA %u %u %u %u, last pixel BGRA %u %u %u %u\n",
               pixels[0], pixels[1], pixels[2], pixels[3], last[0], last[1], last[2], last[3]);
        int red = pixels[2] == 255 && pixels[1] == 0 && pixels[0] == 0 && last[2] == 255;
        IOSurfaceUnlock(surface, kIOSurfaceLockReadOnly, NULL);
        if (red && raw_red) puts("PASS GPU render reached the IOSurface memory directly");
        else if (red) puts("FAIL GPU render reaches the IOSurface only once its renderer locks it (a copy, not the memory)");
        else puts("FAIL IOSurface memory not written by the GPU");
        return red && raw_red ? 0 : 1;
    }
}
