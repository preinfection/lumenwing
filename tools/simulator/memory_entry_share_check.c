// Do two processes that map one named Mach memory entry see each other's later writes?
// This is how the simulator's Metal frames carry their vertex and parameter data: backboardd makes a shared memory object
// (mach_make_memory_entry_64 with MAP_MEM_NAMED_CREATE, measured 0x60003), maps it, hands the entry to SimMetalHost, and writes
// each frame's data into it; SimMetalHost maps the same entry and reads it when it draws. Measured 2026-12-06 in boot
// ios-standalone-8atkd8eo: the 256 KiB buffer that holds every draw's indices and vertices reached the GPU as all zeros, so
// CoreAnimation's draws covered no pixels and every framebuffer stayed black.
// Parent: makes and maps the entry, writes "before" bytes, registers the entry under a name, spawns itself as the reader, then
// writes "after" bytes once the reader has mapped it. Reader: looks the entry up, maps it, checks "before", then waits for "after".
#include <mach/mach.h>
#include <mach/mach_vm.h>
#include <servers/bootstrap.h>
#include <spawn.h>
#include <stdio.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;
static const char *service = "com.lumenwing.test.memory-entry";
enum { SIZE = 256 * 1024, AFTER = 200 * 1024 };
#ifndef MAP_MEM_NAMED_CREATE
#define MAP_MEM_NAMED_CREATE 0x020000
#endif

static int reader(void) {
    mach_port_t entry = MACH_PORT_NULL;
    kern_return_t kr = bootstrap_look_up(bootstrap_port, service, &entry);
    if (kr) { printf("reader: bootstrap_look_up failed %d\n", kr); return 5; }
    mach_vm_address_t address = 0;
    kr = mach_vm_map(mach_task_self(), &address, SIZE, 0, VM_FLAGS_ANYWHERE, entry, 0, FALSE,
                     VM_PROT_READ | VM_PROT_WRITE, VM_PROT_READ | VM_PROT_WRITE, VM_INHERIT_NONE);
    if (kr) { printf("reader: mach_vm_map failed %d\n", kr); return 6; }
    volatile unsigned char *bytes = (volatile unsigned char *)address;
    printf("reader: mapped at %#llx, before-byte %u (want 0x5a)\n", (unsigned long long)address, bytes[100]);
    int before_ok = bytes[100] == 0x5a;
    bytes[SIZE - 1] = 0x77;  // a write the other way: the parent checks it
    for (int i = 0; i < 500; i++) {  // up to ~10 s for the parent's later write
        if (bytes[AFTER] == 0xa5 && bytes[SIZE - 2] == 0xa5) {
            printf("reader: saw the later write after %d polls\n", i);
            return before_ok ? 0 : 2;
        }
        usleep(20000);
    }
    printf("reader: never saw the later write (after-byte %u)\n", bytes[AFTER]);
    return before_ok ? 3 : 4;
}

int main(int argc, char **argv) {
    setvbuf(stdout, NULL, _IONBF, 0);
    if (argc == 2 && !strcmp(argv[1], "read")) return reader();
    memory_object_size_t size = SIZE;
    mach_port_t entry = MACH_PORT_NULL;
    kern_return_t kr = mach_make_memory_entry_64(mach_task_self(), &size, 0, MAP_MEM_NAMED_CREATE | VM_PROT_READ | VM_PROT_WRITE,
                                                 &entry, MACH_PORT_NULL);
    if (kr) { printf("FAIL mach_make_memory_entry_64 %d\n", kr); return 2; }
    mach_vm_address_t address = 0;
    kr = mach_vm_map(mach_task_self(), &address, SIZE, 0, VM_FLAGS_ANYWHERE, entry, 0, FALSE,
                     VM_PROT_READ | VM_PROT_WRITE, VM_PROT_READ | VM_PROT_WRITE, VM_INHERIT_NONE);
    if (kr) { printf("FAIL mach_vm_map %d\n", kr); return 2; }
    volatile unsigned char *bytes = (volatile unsigned char *)address;
    memset((void *)bytes, 0x5a, 4096);
    kr = bootstrap_register(bootstrap_port, (char *)service, entry);
    if (kr) { printf("FAIL bootstrap_register %d\n", kr); return 3; }
    char *child_argv[] = { argv[0], "read", NULL };
    pid_t child;
    int error = posix_spawn(&child, argv[0], NULL, NULL, child_argv, environ);
    if (error) { printf("FAIL posix_spawn %d\n", error); return 4; }
    for (int i = 0; i < 1500 && bytes[SIZE - 1] != 0x77; i++) usleep(20000);  // the reader has mapped it once its write shows
    printf("creator: reader's write %s\n", bytes[SIZE - 1] == 0x77 ? "seen" : "NOT seen");
    memset((void *)(bytes + AFTER), 0xa5, SIZE - AFTER - 1);
    int status = 0;
    waitpid(child, &status, 0);
    int code = WIFEXITED(status) ? WEXITSTATUS(status) : -1;
    printf("creator: reader exited %d\n", code);
    int pass = code == 0 && bytes[SIZE - 1] == 0x77;
    puts(pass ? "PASS both processes see each other's writes to the memory entry, before and after mapping"
              : "FAIL a memory entry mapped in two processes does not share later writes");
    return pass ? 0 : 1;
}
