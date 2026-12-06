// Frame-path benchmark for the simulator Metal device (run with tools/cli/run_tool.py --sim-metal): per frame, clear an iPhone-sized
// 1206x2622 BGRA texture to a new colour and blit it into a second texture, the data movement of compositing a full screen; every 10th
// frame reads one pixel back and checks the colour. No shaders, so no Metal compiler is needed. Prints frames, ms per frame and checks.
// Usage: metal_frame_bench [frames=60]. Built with Xcode's clang under Lumenwing (-framework Foundation -framework Metal).
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <stdio.h>
#include <stdlib.h>

int main(int argc, char **argv) {
    @autoreleasepool {
        setvbuf(stdout, NULL, _IONBF, 0);
        int frames = argc > 1 ? atoi(argv[1]) : 60;
        id<MTLDevice> device = MTLCreateSystemDefaultDevice();
        if (!device) { printf("no Metal device\n"); return 2; }
        printf("device: %s\n", device.name.UTF8String);
        MTLTextureDescriptor *desc = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm width:1206 height:2622 mipmapped:NO];
        desc.usage = MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead;
        desc.storageMode = MTLStorageModePrivate;
        id<MTLTexture> screen = [device newTextureWithDescriptor:desc], composed = [device newTextureWithDescriptor:desc];
        MTLTextureDescriptor *probeDesc = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm width:1206 height:2622 mipmapped:NO];
        probeDesc.storageMode = MTLStorageModeShared;
        id<MTLTexture> probe = [device newTextureWithDescriptor:probeDesc];
        id<MTLCommandQueue> queue = [device newCommandQueue];
        int checks = 0, bad = 0;
        NSDate *start = [NSDate date];
        for (int frame = 0; frame < frames; frame++) {
            double red = (frame % 10) / 10.0, green = 1.0 - red;
            id<MTLCommandBuffer> buffer = [queue commandBuffer];
            MTLRenderPassDescriptor *pass = [MTLRenderPassDescriptor renderPassDescriptor];
            pass.colorAttachments[0].texture = screen;
            pass.colorAttachments[0].loadAction = MTLLoadActionClear;
            pass.colorAttachments[0].storeAction = MTLStoreActionStore;
            pass.colorAttachments[0].clearColor = MTLClearColorMake(red, green, 0.25, 1);
            [[buffer renderCommandEncoderWithDescriptor:pass] endEncoding];
            id<MTLBlitCommandEncoder> blit = [buffer blitCommandEncoder];
            MTLOrigin zero = MTLOriginMake(0, 0, 0); MTLSize all = MTLSizeMake(1206, 2622, 1);
            [blit copyFromTexture:screen sourceSlice:0 sourceLevel:0 sourceOrigin:zero sourceSize:all toTexture:composed destinationSlice:0 destinationLevel:0 destinationOrigin:zero];
            bool check = frame % 10 == 9;
            if (check) [blit copyFromTexture:composed sourceSlice:0 sourceLevel:0 sourceOrigin:zero sourceSize:all toTexture:probe destinationSlice:0 destinationLevel:0 destinationOrigin:zero];
            [blit endEncoding];
            [buffer commit];
            [buffer waitUntilCompleted];
            if (check) {
                static uint8_t row[1206 * 4]; uint8_t *pixel = row;  // a whole row: the readback checks bytesPerRow against the buffer
                [probe getBytes:row bytesPerRow:1206 * 4 fromRegion:MTLRegionMake2D(0, 1311, 1206, 1) mipmapLevel:0]; pixel = row + 603 * 4;
                int expectRed = (int)(red * 255 + 0.5), expectGreen = (int)(green * 255 + 0.5);
                checks++;
                if (abs(pixel[2] - expectRed) > 1 || abs(pixel[1] - expectGreen) > 1 || abs(pixel[0] - 64) > 1) {
                    bad++; printf("frame %d: pixel BGRA %d %d %d %d, expected R %d G %d B 64\n", frame, pixel[0], pixel[1], pixel[2], pixel[3], expectRed, expectGreen);
                }
            }
        }
        double seconds = -[start timeIntervalSinceNow];
        printf("RESULT frames=%d seconds=%.2f ms_per_frame=%.1f fps=%.1f checks=%d bad=%d\n", frames, seconds, seconds * 1000 / frames, frames / seconds, checks, bad);
        return bad ? 1 : 0;
    }
}
