#pragma once
#include <stddef.h>
#include <stdint.h>
#define MR_CPU_ABI_VERSION 2
#ifdef __cplusplus
extern "C" {
#endif
/* Versioned process-local ABI. Runtime IDs are checked registry keys, not pointers. */
typedef struct {
    uint64_t x[31], q[32][2], sp, pc, tpidr, tpidrro;
    uint32_t pstate, fpcr, fpsr, reserved;
} mr_cpu_state;
typedef struct {
    mr_cpu_state state;
    uint64_t fault_address;
    uint32_t reason, detail;
    uint32_t fault_access, fault_size;
    uint64_t fault_value;
} mr_cpu_result;
typedef struct {
    uint64_t contexts, context_switches, code_reads, invalidated_pages, live_code_pages, jit_instances;
} mr_cpu_statistics;
typedef struct {uint64_t begin, end;} mr_cpu_hook_range;
typedef struct {uint64_t begin,end;uint32_t protection,reserved;} mr_cpu_memory_region;
uint32_t mr_cpu_mutable_image_abi(void);
int mr_cpu_mutable_image_scope(uint64_t runtime,uint64_t context,uint64_t block,uint32_t images);
uint32_t mr_cpu_selector_abi(void);
uint32_t mr_cpu_abi_version(void);
size_t mr_cpu_state_size(void);
size_t mr_cpu_result_size(void);
const char* mr_cpu_last_error(void);
int mr_cpu_open(size_t cache_bytes, uint64_t* runtime);
int mr_cpu_close(uint64_t runtime);
int mr_cpu_create(uint64_t runtime, uint64_t* context);
int mr_cpu_destroy(uint64_t runtime, uint64_t context);
int mr_cpu_map(uint64_t runtime, uint64_t context, uint64_t address, const void* bytes, size_t size, uint32_t kind);
int mr_cpu_map_memory(uint64_t runtime,uint64_t context,uint64_t address,const void* bytes,size_t size,uint32_t protection);
int mr_cpu_shared_memory(uint64_t runtime,uint64_t context,uint64_t address,int fd,uint64_t offset,size_t size,uint32_t protection);
int mr_cpu_shared_file(uint64_t runtime,uint64_t context,uint64_t address,int fd,uint64_t offset,size_t size,uint32_t protection);
int mr_cpu_private_file(uint64_t runtime,uint64_t context,uint64_t address,int fd,uint64_t offset,size_t size,uint32_t protection);
int mr_cpu_protect(uint64_t runtime,uint64_t context,uint64_t address,size_t size,uint32_t protection);
int mr_cpu_host_write(uint64_t runtime,uint64_t context,uint64_t address,const void* bytes,size_t size);
int mr_cpu_host_write_fd(uint64_t runtime,uint64_t context,uint64_t address,int fd,uint64_t offset,size_t size);
int mr_cpu_notify_write(uint64_t runtime,uint64_t context,uint64_t address,size_t size);
int mr_cpu_notify_file(uint64_t runtime,int fd,uint64_t offset,size_t size);
int mr_cpu_notify_backing(uint64_t runtime,int fd,uint64_t offset,size_t size);
int mr_cpu_regions(uint64_t runtime,uint64_t context,mr_cpu_memory_region* regions,size_t capacity,size_t* needed);
int mr_cpu_unmap(uint64_t runtime, uint64_t context, uint64_t address, size_t size);
int mr_cpu_map_shared(uint64_t runtime, uint64_t context, uint64_t address, int fd, uint64_t offset, size_t size, uint32_t writable);
int mr_cpu_read(uint64_t runtime, uint64_t context, uint64_t address, void* bytes, size_t size);
int mr_cpu_write(uint64_t runtime, uint64_t context, uint64_t address, const void* bytes, size_t size);
int mr_cpu_get(uint64_t runtime, uint64_t context, mr_cpu_state* state);
int mr_cpu_set(uint64_t runtime, uint64_t context, const mr_cpu_state* state);
int mr_cpu_run(uint64_t runtime, uint64_t context, uint64_t budget, mr_cpu_result* result);
int mr_cpu_step(uint64_t runtime, uint64_t context, mr_cpu_result* result);
int mr_cpu_hooks(uint64_t runtime, uint64_t context, const mr_cpu_hook_range* ranges, size_t count);
int mr_cpu_clear_exclusive(uint64_t runtime, uint64_t context);
int mr_cpu_keys_off(uint64_t runtime,uint64_t context,uint32_t enabled);
int mr_cpu_code_domain(uint64_t runtime,uint64_t context,uint32_t domain);
int mr_cpu_cache_affinity(uint64_t runtime,uint64_t context,uint32_t enabled);
/* Six uint64 words per record: address,value,auxiliary,instruction,kind,enabled. */
int mr_cpu_dyld_metadata(uint64_t runtime,uint64_t context,const uint64_t* records,size_t count);
int mr_cpu_dyld_metadata_counts(uint64_t runtime,uint64_t context,uint64_t* output,size_t capacity,size_t* needed);
uint32_t mr_cpu_guest_clock_abi(void);
int mr_cpu_guest_clock(uint64_t runtime,int fd);
int mr_cpu_native_clock(uint64_t runtime,uint64_t context,uint32_t enabled,uint64_t poll_ns);
int mr_cpu_stats(uint64_t runtime, mr_cpu_statistics* result);
#ifdef __cplusplus
}
#endif
