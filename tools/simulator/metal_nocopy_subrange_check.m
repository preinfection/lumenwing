// Variant of metal_nocopy_buffer_check.m: the no-copy buffer covers a page-aligned sub-range in the middle of a 1 MiB shared region.
// SimMetalHost wraps the memory it shares with backboardd (a named Mach memory entry) in newBufferWithBytesNoCopy buffers, and
// backboardd writes each frame's indices, vertices and parameters there afterwards. Measured 2026-12-06 (boot
// ios-standalone-8atkd8eo): the 256 KiB buffer holding every CoreAnimation draw's data reached the GPU as all zeros, the draws
// covered no pixels, and the simulator's framebuffers stayed black. In one process the plugin's owned-buffer fallback works (it
// remaps the guest pages onto its own); across processes that remap cuts the link to the other process's pages.
// Parent (the writer, as backboardd): makes and maps a named memory entry, registers it, spawns itself as the renderer, writes the
// pattern once the renderer has made its buffer. Renderer (as SimMetalHost): maps the entry, wraps it in a no-copy buffer, waits
// for the pattern, binds the buffer in a render pass (no draw, no shader needed) and commits.
// Run with LUMENWING_SIM_METAL_RECORD: the recording's buffer_write rows show what the GPU buffer held when bound.
// Build with Xcode's clang; run under Lumenwing as "macrun-s59-metal-probe" (a name the simulator Metal device serves).
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <mach/mach.h>
#include <mach/mach_vm.h>
#include <servers/bootstrap.h>
#include <spawn.h>
#include <stdio.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;
static const char *service = "com.lumenwing.test.nocopy-subrange";
enum { SIZE = 1024 * 1024, OFFSET = 256 * 1024, LENGTH = 64 * 1024 };  // a buffer in the middle of one big shared region
#ifndef MAP_MEM_NAMED_CREATE
#define MAP_MEM_NAMED_CREATE 0x020000
#endif

static int renderer(void) {
    mach_port_t entry = MACH_PORT_NULL;
    if (bootstrap_look_up(bootstrap_port, service, &entry)) { puts("renderer: lookup failed"); return 5; }
    mach_vm_address_t memory = 0;
    if (mach_vm_map(mach_task_self(), &memory, SIZE, 0, VM_FLAGS_ANYWHERE, entry, 0, FALSE, VM_PROT_READ | VM_PROT_WRITE,
                    VM_PROT_READ | VM_PROT_WRITE, VM_INHERIT_NONE)) { puts("renderer: map failed"); return 6; }
    volatile unsigned char *bytes = (volatile unsigned char *)memory;
    id<MTLDevice> device = MTLCreateSystemDefaultDevice();
    if (!device) { puts("renderer: no Metal device"); return 7; }
    id<MTLBuffer> buffer = [device newBufferWithBytesNoCopy:(void *)(memory + OFFSET) length:LENGTH options:MTLResourceStorageModeShared
                                               deallocator:nil];
    if (!buffer) { puts("renderer: no no-copy buffer"); return 8; }
    printf("renderer: contents %p, memory %p\n", buffer.contents, (void *)memory);
    bytes[0] = 1;  // tells the writer the buffer exists
    int seen = 0;
    for (int i = 0; i < 500 && !seen; i++) { if (bytes[OFFSET + LENGTH - 1] == 0xab) seen = 1; else usleep(20000); }
    printf("renderer: the writer's pattern %s in the shared memory\n", seen ? "arrived" : "NEVER arrived");
    MTLTextureDescriptor *descriptor = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
                                                                                          width:16 height:16 mipmapped:NO];
    descriptor.usage = MTLTextureUsageRenderTarget;
    id<MTLTexture> target = [device newTextureWithDescriptor:descriptor];
    id<MTLCommandBuffer> commands = [[device newCommandQueue] commandBuffer];
    MTLRenderPassDescriptor *pass = [MTLRenderPassDescriptor renderPassDescriptor];
    pass.colorAttachments[0].texture = target;
    pass.colorAttachments[0].loadAction = MTLLoadActionClear;
    pass.colorAttachments[0].storeAction = MTLStoreActionStore;
    id<MTLRenderCommandEncoder> encoder = [commands renderCommandEncoderWithDescriptor:pass];
    [encoder setVertexBuffer:buffer offset:0 atIndex:0];
    [encoder endEncoding];
    [commands commit];
    [commands waitUntilCompleted];
    const unsigned char *view = buffer.contents;
    printf("renderer: buffer.contents byte %u, command buffer status %ld\n", view[SIZE - 1], (long)commands.status);
    return seen ? 0 : 3;
}

int main(int argc, char **argv) {
    setvbuf(stdout, NULL, _IONBF, 0);
    @autoreleasepool {
        if (argc == 2 && !strcmp(argv[1], "render")) return renderer();
        memory_object_size_t size = SIZE;
        mach_port_t entry = MACH_PORT_NULL;
        if (mach_make_memory_entry_64(mach_task_self(), &size, 0, MAP_MEM_NAMED_CREATE | VM_PROT_READ | VM_PROT_WRITE, &entry,
                                      MACH_PORT_NULL)) { puts("FAIL mach_make_memory_entry_64"); return 2; }
        mach_vm_address_t memory = 0;
        if (mach_vm_map(mach_task_self(), &memory, SIZE, 0, VM_FLAGS_ANYWHERE, entry, 0, FALSE, VM_PROT_READ | VM_PROT_WRITE,
                        VM_PROT_READ | VM_PROT_WRITE, VM_INHERIT_NONE)) { puts("FAIL mach_vm_map"); return 2; }
        volatile unsigned char *bytes = (volatile unsigned char *)memory;
        if (bootstrap_register(bootstrap_port, (char *)service, entry)) { puts("FAIL bootstrap_register"); return 3; }
        char *child_argv[] = { argv[0], "render", NULL };
        pid_t child;
        if (posix_spawn(&child, argv[0], NULL, NULL, child_argv, environ)) { puts("FAIL posix_spawn"); return 4; }
        for (int i = 0; i < 1500 && bytes[0] != 1; i++) usleep(20000);  // the renderer has made its no-copy buffer
        printf("writer: renderer's buffer %s; writing the pattern\n", bytes[0] == 1 ? "exists" : "NOT seen");
        memset((void *)(bytes + 1), 0xab, SIZE - 1);
        int status = 0;
        waitpid(child, &status, 0);
        int code = WIFEXITED(status) ? WEXITSTATUS(status) : -1;
        printf("writer: renderer exited %d\n", code);
        puts(code == 0 ? "DONE the renderer saw the pattern in its mapping; the recording shows whether the GPU buffer did"
                       : "FAIL the renderer never saw the writer's pattern in its own mapping");
        return code == 0 ? 0 : 1;
    }
}
