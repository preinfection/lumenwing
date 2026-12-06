// Does a no-copy Metal buffer whose memory this process later shares out (MAP_MEM_VM_SHARE) see the other process's writes?
// The order where the Metal host owns the memory: it allocates, wraps the memory in newBufferWithBytesNoCopy (the plugin's
// owned-buffer fallback remaps those pages onto its own), then hands a shared memory entry of the same address to the client,
// which writes into it. If the share names the pages from before the remap, the client writes where the GPU never looks.
// Parent (renderer): vm_allocate, no-copy buffer, mach_make_memory_entry_64(MAP_MEM_VM_SHARE) of the same memory, registers it,
// spawns the writer, waits for its pattern in its own view, binds the buffer in a render pass and commits.
// Child (writer): maps the entry and writes the pattern. Run with LUMENWING_SIM_METAL_RECORD to see the GPU buffer's bytes.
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
static const char *service = "com.lumenwing.test.nocopy-shared-out";
enum { SIZE = 64 * 1024 };
#ifndef MAP_MEM_VM_SHARE
#define MAP_MEM_VM_SHARE 0x400000
#endif

static int writer(void) {
    mach_port_t entry = MACH_PORT_NULL;
    if (bootstrap_look_up(bootstrap_port, service, &entry)) { puts("writer: lookup failed"); return 5; }
    mach_vm_address_t memory = 0;
    if (mach_vm_map(mach_task_self(), &memory, SIZE, 0, VM_FLAGS_ANYWHERE, entry, 0, FALSE, VM_PROT_READ | VM_PROT_WRITE,
                    VM_PROT_READ | VM_PROT_WRITE, VM_INHERIT_NONE)) { puts("writer: map failed"); return 6; }
    memset((void *)memory, 0xab, SIZE);
    puts("writer: wrote the pattern");
    return 0;
}

int main(int argc, char **argv) {
    setvbuf(stdout, NULL, _IONBF, 0);
    @autoreleasepool {
        if (argc == 2 && !strcmp(argv[1], "write")) return writer();
        vm_address_t memory = 0;
        if (vm_allocate(mach_task_self(), &memory, SIZE, VM_FLAGS_ANYWHERE)) { puts("FAIL vm_allocate"); return 2; }
        id<MTLDevice> device = MTLCreateSystemDefaultDevice();
        if (!device) { puts("FAIL no Metal device"); return 3; }
        id<MTLBuffer> buffer = [device newBufferWithBytesNoCopy:(void *)memory length:SIZE options:MTLResourceStorageModeShared
                                                   deallocator:nil];
        if (!buffer) { puts("FAIL no no-copy buffer"); return 4; }
        memory_object_size_t size = SIZE;
        mach_port_t entry = MACH_PORT_NULL;
        kern_return_t kr = mach_make_memory_entry_64(mach_task_self(), &size, memory, MAP_MEM_VM_SHARE | VM_PROT_READ | VM_PROT_WRITE,
                                                     &entry, MACH_PORT_NULL);
        if (kr) { printf("FAIL mach_make_memory_entry_64(SHARE) %d\n", kr); return 5; }
        if (bootstrap_register(bootstrap_port, (char *)service, entry)) { puts("FAIL bootstrap_register"); return 6; }
        char *child_argv[] = { argv[0], "write", NULL };
        pid_t child;
        if (posix_spawn(&child, argv[0], NULL, NULL, child_argv, environ)) { puts("FAIL posix_spawn"); return 7; }
        int status = 0;
        waitpid(child, &status, 0);
        volatile unsigned char *mine = (volatile unsigned char *)memory;
        const unsigned char *contents = buffer.contents;
        printf("renderer: writer exited %d; my memory byte %#x, buffer.contents byte %#x\n", WIFEXITED(status) ? WEXITSTATUS(status) : -1,
               mine[100], contents[100]);
        id<MTLTexture> target = [device newTextureWithDescriptor:({
            MTLTextureDescriptor *d = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm width:16 height:16
                                                                                    mipmapped:NO];
            d.usage = MTLTextureUsageRenderTarget; d; })];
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
        int ok = mine[100] == 0xab && contents[100] == 0xab;
        puts(ok ? "PASS the client's writes reached this process's memory and buffer.contents (see the recording for the GPU)"
                : "FAIL the client's writes did not reach this process's no-copy buffer memory");
        return ok ? 0 : 1;
    }
}
