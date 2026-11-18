/*
 * test_additions.c — Comprehensive verification suite for libSystem.B.dylib
 *                    gap stubs (runs natively on host x86-64 AND as a compiled
 *                    arm64-apple-macos11 Mach-O binary under `macrun`).
 */

#define _GNU_SOURCE
#include "libsystem_stub.h"

#if !defined(SL_STANDALONE_MACHO)
#include <arpa/inet.h>
#include <netinet/in.h>
#include <pthread.h>
#include <stdio.h>
#include <sys/socket.h>
#endif

/* Global counters inspected by both native `main()` and `macrun` Mach-O runner */
SL_EXPORT uint64_t g_tests_passed = 0;
SL_EXPORT uint64_t g_failed_line  = 0;

#if defined(SL_STANDALONE_MACHO)
#define CHECK(cond)                                      \
    do {                                                 \
        if (!(cond)) {                                   \
            g_failed_line = (uint64_t)__LINE__;          \
            return (int)(__LINE__ & 0xff) ? (int)(__LINE__ & 0xff) : 1; \
        }                                                \
    } while (0)
#define PASS_STEP(name)                                  \
    do {                                                 \
        (void)(name);                                    \
        g_tests_passed++;                                \
    } while (0)
#else
#define CHECK(cond)                                                      \
    do {                                                                 \
        if (!(cond)) {                                                   \
            g_failed_line = (uint64_t)__LINE__;                          \
            fprintf(stderr, "FAIL at %s:%d: %s\n", __FILE__, __LINE__, #cond); \
            return 1;                                                    \
        }                                                                \
    } while (0)
#define PASS_STEP(name)                                                  \
    do {                                                                 \
        g_tests_passed++;                                                \
        printf("  [PASS %2llu] %s\n", (unsigned long long)g_tests_passed, (name)); \
    } while (0)
#endif

/* =========================================================================
 * External Declarations Across All 7 Subsystems
 * ========================================================================= */
/* 1. pthread */
extern void  pthread_yield_np(void);
extern int   pthread_attr_setworkinterval_np(void *attr, uint32_t port);
extern int   pthread_attr_getworkinterval_np(const void *attr, uint32_t *out_port);
extern int   pthread_install_workgroup_functions_np(int (*j)(void *, void *), int (*l)(void *, void *));
extern int   pthread_create_with_workgroup_np(void *thr, const void *attr, void *wg, void *(*fn)(void *), void *arg);
extern void *pthread_current_workgroup_np(void);
extern int   pthread_jit_write_protect_supported_np(void);
extern void  pthread_jit_write_protect_np(int enabled);
extern int   pthread_jit_write_protect_status_np(void);
extern void  pthread_jit_write_freeze_callbacks_np(void *allow_table);
extern int   pthread_prefer_alternate_cluster_self(int prefer);
extern int   pthread_threadid_np(void *thread, uint64_t *tid_out);
extern int   pthread_main_np(void);
extern int   pthread_cpu_number_np(size_t *cpu_out);

/* 2. dispatch */
extern uint64_t dispatch_time_from_nsec(uint64_t nsec);
extern uint64_t dispatch_time_to_nsec(uint64_t dt);
extern int      dispatch_apply_attr_init(void *attr);
extern int      dispatch_apply_attr_destroy(void *attr);
extern int      dispatch_apply_attr_set_parallelism(void *attr, uint32_t par);
extern uint32_t dispatch_apply_attr_query(const void *attr, uint32_t which);
extern void     dispatch_apply_with_attr(size_t iterations, const void *attr, void *block);
extern void     dispatch_apply_with_attr_f(size_t iterations, const void *attr, void *ctxt, void (*work)(void *, size_t));
extern void     dispatch_async_swift_job(void *queue, void *job, uint32_t qos);
extern bool     dispatch_swift_job_should_yield(void);
extern void     dispatch_set_swift_job_should_yield_4macrun(int v);
extern int      dispatch_allow_send_signals(int signum);
extern int      dispatch_lock_override_start_with_debounce(uint32_t owner_tid, uint32_t qos);
extern int      dispatch_lock_override_end(void);
extern uint64_t dispatch_queue_get_threadid_4wdt(const void *queue);
extern int      dispatch_thread_override_self(uint32_t qos);
extern int      dispatch_thread_override_self_with_base(uint32_t qos, uint64_t base);
extern int      dispatch_thread_reset_override_self(void);
extern uint32_t dispatch_thread_get_current_override_qos_floor(void);
extern void    *dispatch_workloop_create_inactive(const char *label);
extern void     dispatch_async_and_wait_f(void *queue, void *ctxt, void (*work)(void *));

/* 3. os + SIMD + platform */
extern const sl_simd_double2x2 matrix_identity_double2x2;
extern const sl_simd_double3x3 matrix_identity_double3x3;
extern const sl_simd_double4x4 matrix_identity_double4x4;
extern const sl_simd_float3x3  matrix_identity_float3x3;
extern sl_simd_float4x4        __invert_f4(sl_simd_float4x4 src);
extern void   memset_pattern4(void *b, const void *pat4, size_t len);
extern void   memset_pattern16(void *b, const void *pat16, size_t len);
extern size_t darwin_strlcpy(char *dst, const char *src, size_t siz);
extern size_t darwin_strlcat(char *dst, const char *src, size_t siz);
extern void   os_feature_set_override_for_testing(const char *domain, const char *feature, bool enabled);
extern bool   _os_feature_enabled_impl(const char *domain, const char *feature);
extern bool   _os_feature_enabled_simple_impl(const char *domain, const char *feature, bool defval);
extern int    os_eligibility_get_domain_answer(uint64_t domain, uint64_t *ans, uint64_t *src, void **st, void **ctx);
extern void  *os_log_set_hook(uint8_t type, void *hook_block);
extern int    os_log_compare_enablement(const void *a, const void *b);
extern char  *os_log_copy_message_string(const void *msg);
extern size_t backtrace_async(void **array, size_t length, uint32_t *task_id);
extern void   os_unfair_lock_lock(sl_os_unfair_lock_t lock);
extern bool   os_unfair_lock_trylock(sl_os_unfair_lock_t lock);
extern void   os_unfair_lock_unlock(sl_os_unfair_lock_t lock);
extern void   os_unfair_lock_assert_owner(const sl_os_unfair_lock *lock);
extern void   os_unfair_lock_assert_not_owner(const sl_os_unfair_lock *lock);
extern void   os_unfair_recursive_lock_lock_with_options(sl_os_unfair_recursive_lock_t rlock, uint32_t opts);
extern void   os_unfair_recursive_lock_unlock(sl_os_unfair_recursive_lock_t rlock);
extern int    os_sync_wait_on_address_with_timeout(void *addr, uint64_t val, size_t sz, uint32_t flags, uint32_t clk, uint64_t ns);
extern int    os_sync_wake_by_address_all(void *addr, size_t sz, uint32_t flags);

/* 4. mach + dyld + macho */
struct test_fileset_cmd {
    uint32_t cmd, cmdsize;
    uint64_t vmaddr, fileoff;
    uint32_t entry_id_offset, reserved;
};
extern void        swap_fileset_entry_command(struct test_fileset_cmd *lc, int target_byte_sex);
extern const char *macho_arch_name_for_cpu_type(sl_cpu_type_t type, sl_cpu_subtype_t subtype);
extern bool        macho_cpu_type_for_arch_name(const char *name, sl_cpu_type_t *t, sl_cpu_subtype_t *sub);
extern const char *macho_arch_name_for_mach_header(const void *mh);
extern int         macho_for_each_slice_in_memory(const void *buf, size_t len, void *block);
extern void       *dyld_process_create_for_current_task(void);
extern void       *dyld_process_create_for_task(sl_mach_port_t task, sl_kern_return_t *kr);
extern void        dyld_process_dispose(void *proc);
extern void       *dyld_process_snapshot_create_for_process(void *proc, sl_kern_return_t *kr);
extern void        dyld_process_snapshot_dispose(void *snap);
extern void        dyld_process_snapshot_for_each_image(void *snap, void *block);
extern void       *dyld_process_snapshot_get_shared_cache(void *snap);
extern void        dyld_for_each_installed_shared_cache(void *block);
extern bool        dyld_shared_cache_copy_uuid(const void *sc, sl_uuid_t uuid_out);
extern uint64_t    dyld_shared_cache_get_base_address(const void *sc);
extern uint64_t    dyld_shared_cache_get_mapped_size(const void *sc);
extern bool        dyld_shared_cache_is_mapped_private(const void *sc);
extern void        dyld_shared_cache_for_each_image(const void *sc, void *block);
extern const char *dyld_image_get_installname(const void *img);
extern const char *dyld_image_get_file_path(const void *img);
extern bool        dyld_image_copy_uuid(const void *img, sl_uuid_t uuid_out);
extern bool        dyld_image_for_each_segment_info(const void *img, void *block);
extern bool        dyld_image_content_for_segment(const void *img, const char *seg, void *block);
extern sl_kern_return_t mach_port_assert_attributes(sl_mach_port_t t, sl_mach_port_t n, int flv, const int *info, uint32_t cnt);
extern sl_kern_return_t mach_vm_reallocate(sl_mach_port_t t, sl_mach_vm_address_t *addr, sl_mach_vm_size_t old_sz, sl_mach_vm_size_t new_sz, int flags);
extern int         mach_vm_reclaim_ring_allocate(uint32_t *id_out, uint32_t init_cap, uint32_t max_cap);
extern int         mach_vm_reclaim_ring_capacity(uint32_t id, uint32_t *cap_out);
extern bool        mach_vm_reclaim_is_reusable(uint32_t id, uint64_t idx);

/* 5. xpc */
extern void       *xpc_dictionary_create_empty(void);
extern void       *xpc_array_create_empty(void);
extern void       *xpc_string_create_stub(const char *s);
extern void        xpc_dictionary_set_string_stub(void *d, const char *k, const char *v);
extern const char *xpc_dictionary_get_string_stub(const void *d, const char *k);
extern void        xpc_dictionary_set_int64_stub(void *d, const char *k, int64_t v);
extern int64_t     xpc_dictionary_get_int64_stub(const void *d, const char *k);
extern bool        xpc_dictionary_get_bool_stub(const void *d, const char *k);
extern size_t      xpc_dictionary_get_count_stub(const void *d);
extern void        xpc_array_append_value_stub(void *a, void *v);
extern size_t      xpc_array_get_count_stub(const void *a);
extern void        xpc_release_stub(void *o);
extern void       *xpc_connection_create_stub(const char *name);
extern void        xpc_connection_set_invalidation_reason_4macrun(void *c, const char *reason);
extern char       *xpc_connection_copy_invalidation_reason(const void *c);
extern void        xpc_service_instance_set_use_sec_transition_shims(void *inst, bool en);
extern int         xpc_service_kickstart_with_flags(void *svc, uint64_t flags);
extern int         launch_service_stats_enable(const char *svc);
extern int         launch_service_stats_disable(const char *svc);
extern void       *_launch_service_stats_copy_impl(const char *svc, uint64_t flags);
extern void       *xpc_binprefs_alloc(void);
extern bool        xpc_binprefs_add(void *bp, sl_cpu_type_t t, sl_cpu_subtype_t s);
extern size_t      xpc_binprefs_count(const void *bp);
extern void       *xpc_binprefs_copy(const void *bp);
extern bool        xpc_binprefs_equal(const void *a, const void *b);

/* 6. voucher + container + sandbox + responsibility */
extern const char *CONTAINER_PERSONA_PRIMARY;
extern char       *sandbox_extension_issue_file(const char *cls, const char *path, uint32_t flags);
extern char       *sandbox_extension_issue_file_to_process(const char *cls, const char *path, uint32_t flags, const void *audit_tok);
extern int64_t     sandbox_extension_consume(const char *tok);
extern int         sandbox_extension_release(int64_t handle);
extern void       *container_query_create(void);
extern void        container_query_free(void *q);
extern void        container_query_set_class(void *q, uint64_t cls);
extern void        container_query_set_identifiers(void *q, const void *ids);
extern void        container_query_set_persona_unique_string(void *q, const char *persona);
extern void        container_query_operation_set_flags(void *q, uint64_t flags);
extern void        container_query_operation_set_platform(void *q, uint32_t plat);
extern void       *container_query_get_single_result(void *q);
extern void       *container_query_get_last_error(const void *q);
extern const char *container_get_path(const void *c);
extern char       *container_copy_sandbox_token(const void *c);
extern char       *container_error_copy_unlocalized_description(const void *e);
extern int         responsibility_get_responsible_for_pid(int32_t pid, int32_t *out, sl_uuid_t uid, size_t *plen, char *pbuf);
extern int         responsibility_spawnattrs_setdisclaim(void *attr, int disclaim);
extern int         posix_spawnattr_set_use_sec_transition_shims_np(void *attr, uint32_t flags);
extern uint64_t    voucher_activity_id_allocate(uint64_t flags);
extern void       *voucher_activity_create_with_data_2(uint64_t tid, void *base, uint64_t fl, const uint8_t *d, size_t l, bool *created);
extern void        voucher_mach_msg_clear(void *hdr);

/* 7. networking & descriptor I/O */
struct test_iovec { void *iov_base; size_t iov_len; };
struct test_msghdr_x {
    void *msg_name;
    uint32_t msg_namelen;
    struct test_iovec *msg_iov;
    int msg_iovlen;
    void *msg_control;
    uint32_t msg_controllen;
    int msg_flags;
    size_t msg_datalen;
};
#if defined(SL_STANDALONE_MACHO)
extern int  pipe2(int pipefd[2], int flags);
extern int  dup3(int oldfd, int newfd, int flags);
extern long sendmsg_x(int s, const struct test_msghdr_x *msgp, unsigned int cnt, int flags);
extern long recvmsg_x(int s, struct test_msghdr_x *msgp, unsigned int cnt, int flags);
#else
extern int     darwin_pipe2(int pipefd[2], int flags);
extern int     darwin_dup3(int oldfd, int newfd, int flags);
extern ssize_t sendmsg_x(int s, const struct test_msghdr_x *msgp, unsigned int cnt, int flags);
extern ssize_t recvmsg_x(int s, struct test_msghdr_x *msgp, unsigned int cnt, int flags);
#endif
extern int   socketpair_cloexec_darwin(int sv[2]);
extern void *necp_drop_dest_copy_dest_entry_list(void);
extern int   necp_open(int flags);
extern const char *inet_ntop4_darwin(const uint8_t src[4], char *dst, size_t size);

/* 8. Phase 6–8 Extensions (Xcode PlugIns/SharedFrameworks/XPCServices/CLI + malloc_type/corecrypto/dnssd) */
struct test_crashreporter_ann {
    uint64_t version;
    const char *message;
    const char *signature_string;
    const char *backtrace;
    const char *message2;
    uint64_t thread, dialog_mode, abort_cause;
};
extern struct test_crashreporter_ann _os_crash_msg;
extern void  *_os_log_send_and_compose_impl(uint32_t fl, void *log, uint8_t t, const char *msg, void *rbuf, uint32_t rsz);
extern void   memset_pattern8(void *b, const void *pat8, size_t len);
extern void   environ_lock_np(void);
extern void   environ_unlock_np(void);
extern int    scandir_b(const char *dir, void ***namelist, void *sel_blk, void *cmp_blk);
extern void  *malloc_type_malloc(size_t sz, unsigned long long tid);
extern void  *malloc_type_calloc(size_t cnt, size_t sz, unsigned long long tid);
extern void  *malloc_type_realloc(void *p, size_t sz, unsigned long long tid);
extern void   malloc_type_free(void *p, unsigned long long tid);
extern int    malloc_type_posix_memalign(void **out, size_t align, size_t sz, unsigned long long tid);
extern sl_simd_double2   _simd_sin_d2(sl_simd_double2 x);
extern sl_simd_double2   _simd_cos_d2(sl_simd_double2 x);
extern sl_simd_double3x3 __invert_d3(sl_simd_double3x3 src);
extern sl_simd_double4x4 __invert_d4(sl_simd_double4x4 src);
extern bool   os_parse_boot_arg_from_buffer_int(const char *buf, const char *name, int64_t *out);
extern bool   os_parse_boot_arg_from_buffer_string(const char *buf, const char *name, char *out, size_t max_len);
extern void   os_enumerate_boot_args_from_buffer_b(const char *buf, void *blk);
extern bool   os_lockdown_mode_enabled(void);

extern char       *sandbox_extension_issue_file_to_process_by_pid(const char *cls, const char *p, uint32_t fl, int32_t pid);
extern int         posix_spawn_file_actions_addchdir(void *fa, const char *path);
extern const char *posix_spawn_get_last_chdir_4macrun(void);
extern void       *_qtn_proc_alloc(void);
extern int         _qtn_proc_init(void *qp);
extern int         _qtn_proc_init_with_self(void *qp);
extern int         _qtn_proc_set_flags(void *qp, uint32_t fl);
extern uint32_t    _qtn_proc_get_flags(const void *qp);
extern int         _qtn_proc_set_identifier(void *qp, const char *id);
extern int         _qtn_proc_apply_to_self(const void *qp);
extern void        _qtn_proc_free(void *qp);

struct test_ccmode_gcm {
    size_t size;
    int encdec;
    size_t block_size;
    void *fns[7];
};
extern size_t ccgcm_context_size(const struct test_ccmode_gcm *mode);
extern int    ccgcm_init(const struct test_ccmode_gcm *mode, void *ctx, size_t klen, const void *key);
extern int    ccgcm_set_iv(const struct test_ccmode_gcm *mode, void *ctx, size_t ivlen, const void *iv);
extern int    ccgcm_aad(const struct test_ccmode_gcm *mode, void *ctx, size_t nbytes, const void *aad);
extern int    ccgcm_update(const struct test_ccmode_gcm *mode, void *ctx, size_t nbytes, const void *in_b, void *out_b);
extern int    ccgcm_finalize(const struct test_ccmode_gcm *mode, void *ctx, size_t tlen, void *tag);
extern void   cccurve25519_make_pub(uint8_t pub[32], const uint8_t priv[32]);
extern int    cced25519_make_key_pair(const void *di, void *rng, uint8_t pk[32], uint8_t sk[32]);
extern int    cced25519_sign(const void *di, uint8_t sig[64], size_t len, const void *msg, const uint8_t pk[32], const uint8_t sk[32]);
extern int    cced25519_verify(const void *di, size_t len, const void *msg, const uint8_t sig[64], const uint8_t pk[32]);

extern void   *DNSServiceAttributeCreate(void);
extern void    DNSServiceAttributeDeallocate(void *attr);
extern int32_t DNSServiceAttributeSetAAAAPolicy(void *attr, uint32_t pol);
extern int32_t DNSServiceAttributeSetTimestamp(void *attr, uint32_t ts);
extern void   *DNSServiceAttrCreate(void);
extern void    DNSServiceAttrFree(void *attr);
extern int32_t DNSServiceAttrSetFailoverPolicy(void *attr, uint32_t pol);
extern int32_t DNSServiceBrowseEx(void **ref, uint32_t fl, uint32_t ifi, const char *reg, const char *dom, void *cb, void *ctx, const void *attr);

/* =========================================================================
 * Callback Helpers for Workgroup, Dispatch, SwiftJob, Mach-O & Dyld Blocks
 * ========================================================================= */
static int g_wg_join_hits = 0;
static int g_wg_leave_hits = 0;
static void *g_observed_wg_inside_worker = NULL;

static int test_wg_join_cb(void *wg, void *tok_out) {
    (void)wg;
    *(void **)tok_out = (void *)(uintptr_t)0xfeedULL;
    __atomic_add_fetch(&g_wg_join_hits, 1, __ATOMIC_RELAXED);
    return 0;
}

static int test_wg_leave_cb(void *wg, void *tok) {
    (void)wg;
    if (tok == (void *)(uintptr_t)0xfeedULL) {
        __atomic_add_fetch(&g_wg_leave_hits, 1, __ATOMIC_RELAXED);
    }
    return 0;
}

static void *test_wg_thread_body(void *arg) {
    g_observed_wg_inside_worker = pthread_current_workgroup_np();
    *(int *)arg = 777;
    return NULL;
}

static void test_apply_sum_fn(void *ctxt, size_t idx) {
    volatile uint64_t *sum = (volatile uint64_t *)ctxt;
    __atomic_fetch_add(sum, (uint64_t)(idx + 1u), __ATOMIC_RELAXED);
}

struct test_apply_block {
    struct sl_darwin_block hdr;
    volatile uint64_t *sum_ptr;
};

static void test_apply_block_invoke(void *raw_blk, size_t idx) {
    struct test_apply_block *b = (struct test_apply_block *)raw_blk;
    __atomic_fetch_add(b->sum_ptr, (uint64_t)(idx * 2u + 1u), __ATOMIC_RELAXED);
}

struct test_swift_job {
    void *metadata;
    uint64_t refcounts;
    void *sched[2];
    void (*run_fn)(void *);
    int executed;
};

static void test_swift_job_run(void *raw) {
    ((struct test_swift_job *)raw)->executed = 42;
}

struct test_slice_block {
    struct sl_darwin_block hdr;
    int count;
    uint64_t offsets[4];
};

static void test_slice_invoke(void *raw_blk, const void *mh, uint64_t off, uint64_t sz, bool *stop) {
    (void)mh;
    (void)sz;
    (void)stop;
    struct test_slice_block *b = (struct test_slice_block *)raw_blk;
    if (b->count < 4) {
        b->offsets[b->count] = off;
    }
    b->count++;
}

struct test_dyld_img_block {
    struct sl_darwin_block hdr;
    int img_count;
    const void *first_img;
};

static void test_dyld_img_invoke(void *raw_blk, void *img) {
    struct test_dyld_img_block *b = (struct test_dyld_img_block *)raw_blk;
    if (b->img_count == 0) b->first_img = img;
    b->img_count++;
}

struct test_dyld_seg_block {
    struct sl_darwin_block hdr;
    int seg_count;
    uint64_t total_vmsize;
};

static void test_dyld_seg_invoke(void *raw_blk, const char *name, uint64_t vmaddr, uint64_t vmsize, int perm) {
    (void)name;
    (void)vmaddr;
    (void)perm;
    struct test_dyld_seg_block *b = (struct test_dyld_seg_block *)raw_blk;
    b->seg_count++;
    b->total_vmsize += vmsize;
}

static void test_sync_handoff_fn(void *ctxt) {
    *(int *)ctxt += 99;
}

static float test_absf(float x) { return x < 0.0f ? -x : x; }
static double test_absd(double x) { return x < 0.0 ? -x : x; }

struct test_scandir_sel_block {
    struct sl_darwin_block hdr;
    int seen;
};

static int test_scandir_sel_invoke(void *raw_blk, const void *ent) {
    (void)ent;
    ((struct test_scandir_sel_block *)raw_blk)->seen++;
    return 1;
}

struct test_bootarg_block {
    struct sl_darwin_block hdr;
    int count;
};

static void test_bootarg_invoke(void *raw_blk, const char *k, const char *v, bool *stop) {
    (void)k;
    (void)v;
    (void)stop;
    ((struct test_bootarg_block *)raw_blk)->count++;
}

/* =========================================================================
 * Main 35-Case Verification Suite
 * ========================================================================= */
int main(void) {
    g_tests_passed = 0;
    g_failed_line = 0;

#if !defined(SL_STANDALONE_MACHO)
    printf("=== Running libSystem.B.dylib Gap Stubs Test Suite (35 test cases) ===\n");
#endif

    /* 1. pthread_yield_np, pthread_main_np, pthread_threadid_np, pthread_cpu_number_np */
    pthread_yield_np();
    uint64_t self_tid = 0;
    size_t cpu_no = 999999u;
    CHECK(pthread_threadid_np(NULL, &self_tid) == 0 && self_tid != 0);
    CHECK(pthread_main_np() == 1);
    CHECK(pthread_cpu_number_np(&cpu_no) == 0 && cpu_no < 4096u);
    PASS_STEP("pthread: yield_np, threadid_np, main_np, cpu_number_np");

    /* 2. pthread_attr_setworkinterval_np / getworkinterval_np */
    uint64_t dummy_attr[8] = {0};
    uint32_t wi_port = 0;
    CHECK(pthread_attr_setworkinterval_np(dummy_attr, 0x4242u) == 0);
    CHECK(pthread_attr_getworkinterval_np(dummy_attr, &wi_port) == 0 && wi_port == 0x4242u);
    PASS_STEP("pthread: workinterval attribute side-table");

    /* 3. pthread_install_workgroup_functions_np + pthread_create_with_workgroup_np */
    CHECK(pthread_install_workgroup_functions_np(test_wg_join_cb, test_wg_leave_cb) == 0);
    int wg_payload = 0;
    void *fake_wg = (void *)(uintptr_t)0xdead0001ULL;
#if defined(SL_STANDALONE_MACHO)
    uintptr_t thr_handle = 0;
    CHECK(pthread_create_with_workgroup_np(&thr_handle, NULL, fake_wg, test_wg_thread_body, &wg_payload) == 0);
#else
    pthread_t thr_handle;
    CHECK(pthread_create_with_workgroup_np(&thr_handle, NULL, fake_wg, test_wg_thread_body, &wg_payload) == 0);
    CHECK(pthread_join(thr_handle, NULL) == 0);
#endif
    CHECK(wg_payload == 777 && g_observed_wg_inside_worker == fake_wg);
    CHECK(g_wg_join_hits == 1 && g_wg_leave_hits == 1);
    PASS_STEP("pthread: workgroup join/leave callbacks & worker execution");

    /* 4. Apple Silicon JIT write-protect & cluster affinity */
    CHECK(pthread_jit_write_protect_supported_np() == 1);
    pthread_jit_write_protect_np(0);
    CHECK(pthread_jit_write_protect_status_np() == 0);
    pthread_jit_write_protect_np(1);
    CHECK(pthread_jit_write_protect_status_np() == 1);
    pthread_jit_write_freeze_callbacks_np((void *)(uintptr_t)0x1234ULL);
    CHECK(pthread_prefer_alternate_cluster_self(1) == 0);
    PASS_STEP("pthread: JIT write-protect state & cluster affinity");

    /* 5. dispatch_time_from_nsec / dispatch_time_to_nsec */
    uint64_t dt_zero = dispatch_time_from_nsec(0ULL);
    CHECK(dt_zero == 1ULL);
    uint64_t dt_5s = dispatch_time_from_nsec(5000000000ULL);
    CHECK(dispatch_time_to_nsec(dt_5s) == 5000000000ULL);
    CHECK(dispatch_time_to_nsec(~0ULL) == UINT64_MAX);
    CHECK(dispatch_time_to_nsec(0ULL) > 0ULL);
    PASS_STEP("dispatch: dispatch_time_from_nsec & dispatch_time_to_nsec");

    /* 6. dispatch_apply_attr_* + parallel dispatch_apply_with_attr_f & block apply */
    uint64_t apply_attr_buf[8];
    CHECK(dispatch_apply_attr_init(apply_attr_buf) == 0);
    CHECK(dispatch_apply_attr_set_parallelism(apply_attr_buf, 4u) == 0);
    CHECK(dispatch_apply_attr_query(apply_attr_buf, 0u) == 4u);
    volatile uint64_t par_sum = 0;
    dispatch_apply_with_attr_f(100u, apply_attr_buf, (void *)&par_sum, test_apply_sum_fn);
    CHECK(par_sum == 5050ULL);
    volatile uint64_t blk_sum = 0;
    struct test_apply_block ablk = {
        .hdr = { NULL, 0, 0, (void *)test_apply_block_invoke, NULL },
        .sum_ptr = &blk_sum,
    };
    dispatch_apply_with_attr(10u, apply_attr_buf, &ablk);
    CHECK(blk_sum == 100ULL); /* sum_{i=0..9} (2i+1) = 10^2 = 100 */
    CHECK(dispatch_apply_attr_destroy(apply_attr_buf) == 0);
    PASS_STEP("dispatch: dispatch_apply_attr & parallel function/Block apply");

    /* 7. dispatch_async_swift_job, QoS overrides, workloop, dispatch_async_and_wait_f */
    struct test_swift_job sjob = { NULL, 1, {NULL, NULL}, test_swift_job_run, 0 };
    dispatch_async_swift_job(NULL, &sjob, 25u);
    CHECK(sjob.executed == 42);
    CHECK(dispatch_thread_get_current_override_qos_floor() == 25u);
    CHECK(dispatch_lock_override_start_with_debounce(self_tid, 33u) == 0);
    CHECK(dispatch_thread_get_current_override_qos_floor() == 33u);
    CHECK(dispatch_lock_override_end() == 0);
    CHECK(dispatch_thread_reset_override_self() == 0);
    CHECK(dispatch_thread_get_current_override_qos_floor() == 0u);
    dispatch_set_swift_job_should_yield_4macrun(1);
    CHECK(dispatch_swift_job_should_yield() == true);
    dispatch_set_swift_job_should_yield_4macrun(0);
    void *wl = dispatch_workloop_create_inactive("com.apple.dt.xcode.test-wl");
    CHECK(wl != NULL);
    CHECK(dispatch_queue_get_threadid_4wdt(wl) != 0ULL);
    sl_free(wl);
    int sync_val = 1;
    dispatch_async_and_wait_f(NULL, &sync_val, test_sync_handoff_fn);
    CHECK(sync_val == 100);
    PASS_STEP("dispatch: Swift job execution, QoS override floor & workloop");

    /* 8. Platform stack probe (`___chkstk_darwin`) via 16 KiB stack buffer + pattern fills */
    uint8_t stack_probe_buf[16384];
    bzero(stack_probe_buf, sizeof(stack_probe_buf));
    const uint8_t pat4[4] = { 0xde, 0xad, 0xbe, 0xef };
    memset_pattern4(stack_probe_buf, pat4, 18);
    CHECK(stack_probe_buf[0] == 0xde && stack_probe_buf[3] == 0xef);
    CHECK(stack_probe_buf[16] == 0xde && stack_probe_buf[17] == 0xad);
    const uint8_t pat16[16] = { 1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16 };
    memset_pattern16(stack_probe_buf + 64, pat16, 35);
    CHECK(stack_probe_buf[64 + 15] == 16 && stack_probe_buf[64 + 32] == 1 && stack_probe_buf[64 + 34] == 3);
    char scpy[12];
    CHECK(darwin_strlcpy(scpy, "Hello", sizeof(scpy)) == 5 && strcmp(scpy, "Hello") == 0);
    CHECK(darwin_strlcat(scpy, ", Xcode 27.2!", sizeof(scpy)) == 18 && strlen(scpy) == 11);
    PASS_STEP("os/platform: bzero, memset_pattern4/16, strlcpy/strlcat & stack probe");

    /* 9. Apple SIMD identity matrices & 4x4 `__invert_f4` accuracy */
    CHECK(matrix_identity_double2x2.columns[0][0] == 1.0 && matrix_identity_double2x2.columns[1][1] == 1.0);
    CHECK(matrix_identity_double3x3.columns[2][2] == 1.0 && matrix_identity_double3x3.columns[0][2] == 0.0);
    CHECK(matrix_identity_double4x4.columns[3][3] == 1.0 && matrix_identity_double4x4.columns[2][1] == 0.0);
    CHECK(matrix_identity_float3x3.columns[1][1] == 1.0f && matrix_identity_float3x3.columns[1][0] == 0.0f);

    sl_simd_float4x4 mat = {{
        { 2.0f, 0.0f, 0.0f, 0.0f },
        { 0.0f, 4.0f, 0.0f, 0.0f },
        { 0.0f, 0.0f, 5.0f, 0.0f },
        { 3.0f, -8.0f, 10.0f, 1.0f }, /* affine translation (3, -8, 10) */
    }};
    sl_simd_float4x4 inv = __invert_f4(mat);
    CHECK(test_absf(inv.columns[0][0] - 0.5f) < 1e-5f);
    CHECK(test_absf(inv.columns[1][1] - 0.25f) < 1e-5f);
    CHECK(test_absf(inv.columns[2][2] - 0.2f) < 1e-5f);
    CHECK(test_absf(inv.columns[3][0] - (-1.5f)) < 1e-5f);
    CHECK(test_absf(inv.columns[3][1] - 2.0f) < 1e-5f);
    CHECK(test_absf(inv.columns[3][2] - (-2.0f)) < 1e-5f);
    CHECK(test_absf(inv.columns[3][3] - 1.0f) < 1e-5f);
    PASS_STEP("os/simd: matrix_identity_* & exact 4x4 __invert_f4 affine inverse");

    /* 10. FeatureFlags, Eligibility, os_log_set_hook & backtrace_async */
    CHECK(_os_feature_enabled_impl("Xcode", "SwiftBuild27") == false);
    os_feature_set_override_for_testing("Xcode", "SwiftBuild27", true);
    CHECK(_os_feature_enabled_impl("Xcode", "SwiftBuild27") == true);
    CHECK(_os_feature_enabled_simple_impl("Xcode", "UnsetFlag", true) == true);
    uint64_t elig_ans = 0, elig_src = 0;
    CHECK(os_eligibility_get_domain_answer(1ULL, &elig_ans, &elig_src, NULL, NULL) == 0 && elig_ans == 4ULL);
    void *prev_hook = os_log_set_hook(0, (void *)(uintptr_t)0xabcdULL);
    CHECK(prev_hook == NULL);
    CHECK(os_log_set_hook(0, NULL) == (void *)(uintptr_t)0xabcdULL);
    CHECK(os_log_compare_enablement(NULL, (const void *)1) < 0);
    const char *msg_struct[3] = { "Build succeeded", "com.apple.dt.Xcode", "IDE" };
    char *copied_msg = os_log_copy_message_string(msg_struct);
    CHECK(copied_msg != NULL && strcmp(copied_msg, "Build succeeded") == 0);
    sl_free(copied_msg);
    void *bt_frames[8] = {0};
    uint32_t bt_task = 99u;
    size_t nframes = backtrace_async(bt_frames, 8, &bt_task);
    CHECK(nframes >= 1u && bt_task == 0u);
    PASS_STEP("os: featureflags, eligibility, os_log helpers & backtrace_async");

    /* 11. os_unfair_lock, os_unfair_recursive_lock & os_sync_wait_on_address */
    sl_os_unfair_lock ulock = {0};
    os_unfair_lock_assert_not_owner(&ulock);
    os_unfair_lock_lock(&ulock);
    os_unfair_lock_assert_owner(&ulock);
    CHECK(os_unfair_lock_trylock(&ulock) == false);
    os_unfair_lock_unlock(&ulock);
    os_unfair_lock_assert_not_owner(&ulock);

    sl_os_unfair_recursive_lock rlock = {{0}, 0};
    os_unfair_recursive_lock_lock_with_options(&rlock, 0);
    os_unfair_recursive_lock_lock_with_options(&rlock, 0);
    os_unfair_recursive_lock_unlock(&rlock);
    os_unfair_recursive_lock_unlock(&rlock);

    uint32_t sync_word = 10u;
    /* Value mismatch returns immediately without blocking */
    CHECK(os_sync_wait_on_address_with_timeout(&sync_word, 99u, 4, 0, 0, 1000ULL) == 0);
    CHECK(os_sync_wake_by_address_all(&sync_word, 4, 0) >= 0);
    PASS_STEP("os: os_unfair_lock, recursive lock & os_sync_wait_on_address");

    /* 12. macho_arch_name_for_cpu_type / cpu_type_for_arch_name / arch_name_for_mach_header */
    sl_cpu_type_t ct = 0;
    sl_cpu_subtype_t cst = 0;
    CHECK(macho_cpu_type_for_arch_name("arm64e", &ct, &cst) && ct == 0x0100000c && cst == 2);
    CHECK(strcmp(macho_arch_name_for_cpu_type(ct, cst), "arm64e") == 0);
    CHECK(macho_cpu_type_for_arch_name("x86_64", &ct, &cst) && ct == 0x01000007 && cst == 3);
    uint32_t fake_mh64[8] = { 0xfeedfacfu, 0x0100000cu, 0u, 2u, 0u, 0u, 0u, 0u };
    CHECK(strcmp(macho_arch_name_for_mach_header(fake_mh64), "arm64") == 0);
    PASS_STEP("mach/macho: CPU architecture lookup & mach_header arch detection");

    /* 13. Universal Fat Mach-O slice iteration via Apple Block + swap_fileset_entry_command */
    uint8_t fat_buf[128];
    memset(fat_buf, 0, sizeof(fat_buf));
    /* Big-endian fat_header: magic = 0xcafebabe, nfat_arch = 2 */
    *(uint32_t *)(fat_buf + 0) = __builtin_bswap32(0xcafebabeu);
    *(uint32_t *)(fat_buf + 4) = __builtin_bswap32(2u);
    /* Arch 0 at offset 64, size 32 (x86_64) */
    *(uint32_t *)(fat_buf + 8)  = __builtin_bswap32(0x01000007u);
    *(uint32_t *)(fat_buf + 12) = __builtin_bswap32(3u);
    *(uint32_t *)(fat_buf + 16) = __builtin_bswap32(64u);
    *(uint32_t *)(fat_buf + 20) = __builtin_bswap32(32u);
    /* Arch 1 at offset 96, size 32 (arm64) */
    *(uint32_t *)(fat_buf + 28) = __builtin_bswap32(0x0100000cu);
    *(uint32_t *)(fat_buf + 32) = __builtin_bswap32(0u);
    *(uint32_t *)(fat_buf + 36) = __builtin_bswap32(96u);
    *(uint32_t *)(fat_buf + 40) = __builtin_bswap32(32u);
    *(uint32_t *)(fat_buf + 64) = 0xfeedfacfu;
    *(uint32_t *)(fat_buf + 96) = 0xfeedfacfu;

    struct test_slice_block sblk = {
        .hdr = { NULL, 0, 0, (void *)test_slice_invoke, NULL },
        .count = 0,
    };
    CHECK(macho_for_each_slice_in_memory(fat_buf, sizeof(fat_buf), &sblk) == 0);
    CHECK(sblk.count == 2 && sblk.offsets[0] == 64ULL && sblk.offsets[1] == 96ULL);

    struct test_fileset_cmd fsc = { 0x80000035u, 48u, 0x180000000ULL, 0x4000ULL, 32u, 0u };
    swap_fileset_entry_command(&fsc, 0);
    CHECK(fsc.cmd == __builtin_bswap32(0x80000035u));
    swap_fileset_entry_command(&fsc, 0);
    CHECK(fsc.vmaddr == 0x180000000ULL && fsc.entry_id_offset == 32u);
    PASS_STEP("mach/macho: Universal fat slice Block iteration & fileset swap");

    /* 14. Dyld4 process / snapshot / shared_cache / image introspection */
    sl_kern_return_t kr = -1;
    void *dproc = dyld_process_create_for_task(0x103u, &kr);
    CHECK(dproc != NULL && kr == SL_KERN_SUCCESS);
    void *dsnap = dyld_process_snapshot_create_for_process(dproc, &kr);
    CHECK(dsnap != NULL && kr == SL_KERN_SUCCESS);

    struct test_dyld_img_block iblk = {
        .hdr = { NULL, 0, 0, (void *)test_dyld_img_invoke, NULL },
        .img_count = 0,
        .first_img = NULL,
    };
    dyld_process_snapshot_for_each_image(dsnap, &iblk);
    CHECK(iblk.img_count >= 1 && iblk.first_img != NULL);
    CHECK(strcmp(dyld_image_get_installname(iblk.first_img), "/usr/lib/libSystem.B.dylib") == 0);
    sl_uuid_t img_uuid = {0};
    CHECK(dyld_image_copy_uuid(iblk.first_img, img_uuid) && img_uuid[0] == 0x27 && img_uuid[1] == 0x02);

    struct test_dyld_seg_block segblk = {
        .hdr = { NULL, 0, 0, (void *)test_dyld_seg_invoke, NULL },
        .seg_count = 0,
        .total_vmsize = 0,
    };
    CHECK(dyld_image_for_each_segment_info(iblk.first_img, &segblk));
    CHECK(segblk.seg_count == 2 && segblk.total_vmsize == 0x2000ULL);

    void *dsc = dyld_process_snapshot_get_shared_cache(dsnap);
    CHECK(dsc != NULL && dyld_shared_cache_get_base_address(dsc) == 0x180000000ULL);
    CHECK(dyld_shared_cache_get_mapped_size(dsc) >= 0x10000000ULL);
    CHECK(dyld_shared_cache_is_mapped_private(dsc) == false);
    sl_uuid_t sc_uuid = {0};
    CHECK(dyld_shared_cache_copy_uuid(dsc, sc_uuid) && sc_uuid[0] == 0xd1);
    dyld_process_snapshot_dispose(dsnap);
    dyld_process_dispose(dproc);
    PASS_STEP("mach/dyld: process snapshot, shared_cache & segment introspection");

    /* 15. Mach port attributes, mach_vm_reallocate & VM deferred reclamation ring */
    int attr_val = 1;
    CHECK(mach_port_assert_attributes(0x103u, 0x201u, 1, &attr_val, 1u) == SL_KERN_SUCCESS);
    sl_mach_vm_address_t vm_addr = 0;
    CHECK(mach_vm_reallocate(0x103u, &vm_addr, 0, 128, 1) == SL_KERN_SUCCESS && vm_addr != 0);
    strcpy((char *)(uintptr_t)vm_addr, "MachVMData");
    CHECK(mach_vm_reallocate(0x103u, &vm_addr, 128, 512, 1) == SL_KERN_SUCCESS);
    CHECK(strcmp((const char *)(uintptr_t)vm_addr, "MachVMData") == 0);
    sl_free((void *)(uintptr_t)vm_addr);

    uint32_t ring_id = 0, ring_cap = 0;
    CHECK(mach_vm_reclaim_ring_allocate(&ring_id, 64u, 256u) == 0 && ring_id >= 1u);
    CHECK(mach_vm_reclaim_ring_capacity(ring_id, &ring_cap) == 0 && ring_cap == 64u);
    CHECK(mach_vm_reclaim_is_reusable(ring_id, 0) == true);
    PASS_STEP("mach/vm: mach_port_assert_attributes, mach_vm_reallocate & reclaim ring");

    /* 16. XPC dictionary, array & refcounted value lifecycle */
    void *xdict = xpc_dictionary_create_empty();
    void *xarr  = xpc_array_create_empty();
    CHECK(xdict != NULL && xarr != NULL);
    xpc_dictionary_set_string_stub(xdict, "bundle", "com.apple.dt.Xcode");
    xpc_dictionary_set_int64_stub(xdict, "version", 2702);
    CHECK(xpc_dictionary_get_count_stub(xdict) == 2u);
    CHECK(strcmp(xpc_dictionary_get_string_stub(xdict, "bundle"), "com.apple.dt.Xcode") == 0);
    CHECK(xpc_dictionary_get_int64_stub(xdict, "version") == 2702);
    void *xstr = xpc_string_create_stub("com.apple.dt.Xcode");
    xpc_array_append_value_stub(xarr, xstr);
    CHECK(xpc_array_get_count_stub(xarr) == 1u);
    PASS_STEP("xpc: refcounted dictionary & array creation, mutation & lookup");

    /* 17. XPC connection invalidation reason, service kickstart & launch_service_stats */
    void *xconn = xpc_connection_create_stub("com.apple.dt.SKAgent");
    xpc_connection_set_invalidation_reason_4macrun(xconn, "SKAgent exited cleanly");
    char *inv_reason = xpc_connection_copy_invalidation_reason(xconn);
    CHECK(inv_reason != NULL && strcmp(inv_reason, "SKAgent exited cleanly") == 0);
    sl_free(inv_reason);
    xpc_release_stub(xconn);

    xpc_service_instance_set_use_sec_transition_shims(NULL, true);
    CHECK(xpc_service_kickstart_with_flags(NULL, 1ULL) == 0);
    CHECK(launch_service_stats_enable("com.apple.dt.Xcode") == 0);
    void *stats_dict = _launch_service_stats_copy_impl("com.apple.dt.Xcode", 0x7ULL);
    CHECK(stats_dict != NULL && xpc_dictionary_get_bool_stub(stats_dict, "enabled") == true);
    CHECK(launch_service_stats_disable("com.apple.dt.Xcode") == 0);
    xpc_release_stub(stats_dict);
    PASS_STEP("xpc/launch: invalidation_reason, kickstart & launch_service_stats");

    /* 18. XPC binary architecture preferences (`xpc_binprefs_*`) */
    void *bp1 = xpc_binprefs_alloc();
    CHECK(bp1 != NULL && xpc_binprefs_add(bp1, 0x0100000c, 2));
    CHECK(xpc_binprefs_add(bp1, 0x01000007, 3));
    CHECK(xpc_binprefs_count(bp1) == 2u);
    void *bp2 = xpc_binprefs_copy(bp1);
    CHECK(bp2 != NULL && xpc_binprefs_equal(bp1, bp2));
    sl_free(bp1);
    sl_free(bp2);
    PASS_STEP("xpc: xpc_binprefs alloc/add/count/copy/equal");

    /* 19. Sandbox extension issuance, tamper rejection, consume & single-release */
    char *sbx_tok = sandbox_extension_issue_file("com.apple.app-sandbox.read-write", "/tmp/xcode-build", 0u);
    CHECK(sbx_tok != NULL);
    int64_t sbx_h = sandbox_extension_consume(sbx_tok);
    CHECK(sbx_h > 0);
    /* Tampered token must be rejected! */
    sbx_tok[0] = (sbx_tok[0] == 'a') ? 'b' : 'a';
    CHECK(sandbox_extension_consume(sbx_tok) == -1);
    sl_free(sbx_tok);
    CHECK(sandbox_extension_release(sbx_h) == 0);
    /* Double-release must fail cleanly with -1 */
    CHECK(sandbox_extension_release(sbx_h) == -1);

    uint32_t fake_audit[8] = { 0, 0, 0, 0, 0, 4321u, 0, 0 };
    char *proc_tok = sandbox_extension_issue_file_to_process("com.apple.generic", "/var/tmp", 1u, fake_audit);
    CHECK(proc_tok != NULL);
    int64_t proc_h = sandbox_extension_consume(proc_tok);
    CHECK(proc_h > 0 && sandbox_extension_release(proc_h) == 0);
    sl_free(proc_tok);
    PASS_STEP("sandbox: signed token issuance, tamper rejection & handle lifecycle");

    /* 20. ContainerManager query lifecycle with XPC array identifiers & sandbox token */
    CHECK(CONTAINER_PERSONA_PRIMARY != NULL && strlen(CONTAINER_PERSONA_PRIMARY) > 0);
    void *cq = container_query_create();
    CHECK(cq != NULL);
    container_query_set_class(cq, 2ULL);
    container_query_set_identifiers(cq, xarr); /* xarr[0] == "com.apple.dt.Xcode" */
    container_query_set_persona_unique_string(cq, CONTAINER_PERSONA_PRIMARY);
    container_query_operation_set_flags(cq, 0x1ULL);
    container_query_operation_set_platform(cq, 1u);
    void *cres = container_query_get_single_result(cq);
    CHECK(cres != NULL);
    const char *cpath = container_get_path(cres);
    CHECK(cpath != NULL && strstr(cpath, "com.apple.dt.Xcode") != NULL);
    char *ctok = container_copy_sandbox_token(cres);
    CHECK(ctok != NULL);
    int64_t ch = sandbox_extension_consume(ctok);
    CHECK(ch > 0 && sandbox_extension_release(ch) == 0);
    sl_free(ctok);
    container_query_free(cq);
    xpc_release_stub(xstr);
    xpc_release_stub(xarr);
    xpc_release_stub(xdict);
    PASS_STEP("containermanager: XPC-backed container query, path & sandbox token");

    /* 21. ContainerManager negative / error reporting path */
    void *bad_q = container_query_create();
    container_query_set_identifiers(bad_q, NULL);
    CHECK(container_query_get_single_result(bad_q) == NULL);
    void *cerr = container_query_get_last_error(bad_q);
    CHECK(cerr != NULL);
    char *err_desc = container_error_copy_unlocalized_description(cerr);
    CHECK(err_desc != NULL && strstr(err_desc, "CONTAINER_ERROR_NOT_FOUND") != NULL);
    sl_free(err_desc);
    container_query_free(bad_q);
    PASS_STEP("containermanager: negative query error description");

    /* 22. Responsibility, spawn sec-transition & voucher activity / mach_msg_clear */
    int32_t resp_pid = 0;
    sl_uuid_t resp_uuid = {0};
    char resp_path[128] = {0};
    size_t resp_len = sizeof(resp_path);
    CHECK(responsibility_get_responsible_for_pid(0, &resp_pid, resp_uuid, &resp_len, resp_path) == 0);
    CHECK(resp_pid > 0 && strstr(resp_path, "Xcode") != NULL);
    uint64_t spawn_attr = 0;
    CHECK(responsibility_spawnattrs_setdisclaim(&spawn_attr, 1) == 0);
    CHECK(posix_spawnattr_set_use_sec_transition_shims_np(&spawn_attr, 1u) == 0);

    uint64_t act1 = voucher_activity_id_allocate(0);
    uint64_t act2 = voucher_activity_id_allocate(0);
    CHECK(act2 > act1);
    bool created_new = false;
    const uint8_t vpub[4] = { 0x11, 0x22, 0x33, 0x44 };
    void *vobj = voucher_activity_create_with_data_2(1ULL, NULL, 0, vpub, sizeof(vpub), &created_new);
    CHECK(vobj != NULL && created_new == true);
    sl_free(vobj);
    uint32_t mach_hdr[6] = { 0x00131513u, 24u, 0x101u, 0x102u, 0x999u, 100 };
    voucher_mach_msg_clear(mach_hdr);
    CHECK((mach_hdr[0] & 0x001f0000u) == 0u && mach_hdr[4] == 0u);
    PASS_STEP("voucher/responsibility: activity IDs, voucher creation & mach_msg_clear");

    /* 23. Descriptor I/O (`pipe2` + `dup3` including oldfd == newfd EINVAL check) */
    int pfd[2] = { -1, -1 };
#if defined(SL_STANDALONE_MACHO)
    CHECK(pipe2(pfd, 0x01000000) == 0 && pfd[0] >= 3 && pfd[1] >= 3);
    CHECK(dup3(pfd[0], pfd[0], 0) == -1); /* oldfd == newfd must fail! */
    int dup_rfd = dup3(pfd[0], 20, 0x01000000);
    CHECK(dup_rfd == 20);
#else
    CHECK(darwin_pipe2(pfd, 0x01000000) == 0 && pfd[0] >= 0 && pfd[1] >= 0);
    CHECK(darwin_dup3(pfd[0], pfd[0], 0) == -1);
    int dup_rfd = darwin_dup3(pfd[0], 42, 0x01000000);
    CHECK(dup_rfd == 42);
    CHECK(write(pfd[1], "ping!", 5) == 5);
    char prbuf[8] = {0};
    CHECK(read(dup_rfd, prbuf, 5) == 5 && strcmp(prbuf, "ping!") == 0);
    close(dup_rfd);
    close(pfd[0]);
    close(pfd[1]);
#endif
    PASS_STEP("networking/io: pipe2, dup3 & EINVAL self-dup guard");

    /* 24. Batch datagram scatter/gather (`sendmsg_x` + `recvmsg_x`) */
    int sv[2] = { -1, -1 };
    CHECK(socketpair_cloexec_darwin(sv) == 0);
    char pkt1[] = "HelloBatch1";
    char pkt2[] = "HelloBatch2!";
    struct test_iovec tx_iov[2] = {
        { pkt1, sizeof(pkt1) },
        { pkt2, sizeof(pkt2) },
    };
    struct test_msghdr_x tx_hdrs[2];
    memset(tx_hdrs, 0, sizeof(tx_hdrs));
    tx_hdrs[0].msg_iov = &tx_iov[0]; tx_hdrs[0].msg_iovlen = 1;
    tx_hdrs[1].msg_iov = &tx_iov[1]; tx_hdrs[1].msg_iovlen = 1;
#if defined(SL_STANDALONE_MACHO)
    /* Standalone pipe-pair: sv[1] writes to channel, sv[0] reads */
    CHECK(sendmsg_x(sv[1], tx_hdrs, 2u, 0) == 2);
#else
    CHECK(sendmsg_x(sv[0], tx_hdrs, 2u, 0) == 2);
#endif
    char rx1[32] = {0}, rx2[32] = {0};
    struct test_iovec rx_iov[2] = {
        { rx1, sizeof(pkt1) },
        { rx2, sizeof(pkt2) },
    };
    struct test_msghdr_x rx_hdrs[2];
    memset(rx_hdrs, 0, sizeof(rx_hdrs));
    rx_hdrs[0].msg_iov = &rx_iov[0]; rx_hdrs[0].msg_iovlen = 1;
    rx_hdrs[1].msg_iov = &rx_iov[1]; rx_hdrs[1].msg_iovlen = 1;
#if defined(SL_STANDALONE_MACHO)
    CHECK(recvmsg_x(sv[0], rx_hdrs, 2u, 0) == 2);
#else
    CHECK(recvmsg_x(sv[1], rx_hdrs, 2u, 0) == 2);
    close(sv[0]);
    close(sv[1]);
#endif
    CHECK(rx_hdrs[0].msg_datalen == sizeof(pkt1) && strcmp(rx1, "HelloBatch1") == 0);
    CHECK(rx_hdrs[1].msg_datalen == sizeof(pkt2) && strcmp(rx2, "HelloBatch2!") == 0);
    PASS_STEP("networking: batch sendmsg_x & recvmsg_x datagram round-trip");

    /* 25. NECP policy/drop-dest XPC dictionary & inet_ntop4_darwin */
    void *necp_dict = necp_drop_dest_copy_dest_entry_list();
    CHECK(necp_dict != NULL && xpc_dictionary_get_count_stub(necp_dict) == 1u);
    xpc_release_stub(necp_dict);
    CHECK(necp_open(0) > 0);
    const uint8_t ipv4[4] = { 192, 168, 42, 7 };
    char ip_str[32] = {0};
    CHECK(inet_ntop4_darwin(ipv4, ip_str, sizeof(ip_str)) != NULL);
    CHECK(strcmp(ip_str, "192.168.42.7") == 0);
    PASS_STEP("networking/necp: necp_drop_dest_copy_dest_entry_list, necp_open & inet_ntop4");

    /* 26. C23 / Apple typed allocator suite (`malloc_type_*` & `posix_memalign`) */
    const unsigned long long tid_tag = 0x123456789abcdef0ULL;
    uint64_t *mt_arr = (uint64_t *)malloc_type_calloc(8, sizeof(uint64_t), tid_tag);
    CHECK(mt_arr != NULL && mt_arr[0] == 0ULL && mt_arr[7] == 0ULL);
    mt_arr[3] = 0xcafebabeULL;
    mt_arr = (uint64_t *)malloc_type_realloc(mt_arr, 32 * sizeof(uint64_t), tid_tag);
    CHECK(mt_arr != NULL && mt_arr[3] == 0xcafebabeULL);
    malloc_type_free(mt_arr, tid_tag);
    void *aligned_p = NULL;
    CHECK(malloc_type_posix_memalign(&aligned_p, 64u, 256u, tid_tag) == 0);
    CHECK(aligned_p != NULL && (((uintptr_t)aligned_p & 63u) == 0u));
#if !defined(SL_STANDALONE_MACHO)
    malloc_type_free(aligned_p, tid_tag);
#endif
    PASS_STEP("malloc_type: calloc, realloc, free & 64-byte posix_memalign");

    /* 27. Double-precision SIMD `_simd_sin_d2` & `_simd_cos_d2` accuracy */
    sl_simd_double2 angles = { 0.0, 1.04719755119659774615 }; /* 0 and pi/3 */
    sl_simd_double2 sv2 = _simd_sin_d2(angles);
    sl_simd_double2 cv2 = _simd_cos_d2(angles);
    CHECK(test_absd(sv2[0] - 0.0) < 1e-14 && test_absd(cv2[0] - 1.0) < 1e-14);
    CHECK(test_absd(sv2[1] - 0.86602540378443864676) < 1e-12);
    CHECK(test_absd(cv2[1] - 0.5) < 1e-12);
    /* Verify sin^2(x) + cos^2(x) == 1 across large range-reduced angles */
    sl_simd_double2 big_ang = { 123.456789, -987.654321 };
    sl_simd_double2 sb = _simd_sin_d2(big_ang);
    sl_simd_double2 cb = _simd_cos_d2(big_ang);
    CHECK(test_absd((sb[0] * sb[0] + cb[0] * cb[0]) - 1.0) < 1e-13);
    CHECK(test_absd((sb[1] * sb[1] + cb[1] * cb[1]) - 1.0) < 1e-13);
    PASS_STEP("simd/math: _simd_sin_d2 & _simd_cos_d2 Cody-Waite trig (<1e-13)");

    /* 28. Double-precision 3x3 `__invert_d3` & 4x4 `__invert_d4` matrix inverses */
    sl_simd_double3x3 m3 = {{
        { 2.0, 0.0, 0.0 },
        { 1.0, 4.0, 0.0 },
        { 0.0, 0.0, 8.0 },
    }};
    sl_simd_double3x3 inv3 = __invert_d3(m3);
    CHECK(test_absd(inv3.columns[0][0] - 0.5) < 1e-13);
    CHECK(test_absd(inv3.columns[1][1] - 0.25) < 1e-13);
    CHECK(test_absd(inv3.columns[1][0] - (-0.125)) < 1e-13);
    CHECK(test_absd(inv3.columns[2][2] - 0.125) < 1e-13);

    sl_simd_double4x4 m4 = {{
        { 2.0, 0.0, 0.0, 0.0 },
        { 0.0, 5.0, 0.0, 0.0 },
        { 0.0, 0.0, 10.0, 0.0 },
        { 4.0, -15.0, 30.0, 1.0 },
    }};
    sl_simd_double4x4 inv4 = __invert_d4(m4);
    CHECK(test_absd(inv4.columns[0][0] - 0.5) < 1e-13);
    CHECK(test_absd(inv4.columns[1][1] - 0.2) < 1e-13);
    CHECK(test_absd(inv4.columns[2][2] - 0.1) < 1e-13);
    CHECK(test_absd(inv4.columns[3][0] - (-2.0)) < 1e-13);
    CHECK(test_absd(inv4.columns[3][1] - 3.0) < 1e-13);
    CHECK(test_absd(inv4.columns[3][2] - (-3.0)) < 1e-13);
    PASS_STEP("simd/matrix: double-precision __invert_d3 & __invert_d4");

    /* 29. `memset_pattern8`, `environ_lock_np`, `_os_crash_msg` & `_os_log_send_and_compose_impl` */
    uint8_t pat8_buf[20] = {0};
    const uint8_t pat8[8] = { 0x10, 0x20, 0x30, 0x40, 0x50, 0x60, 0x70, 0x80 };
    memset_pattern8(pat8_buf, pat8, sizeof(pat8_buf));
    CHECK(pat8_buf[7] == 0x80 && pat8_buf[8] == 0x10 && pat8_buf[19] == 0x40);
    environ_lock_np();
    environ_lock_np(); /* Reentrant! */
    environ_unlock_np();
    environ_unlock_np();
    CHECK(_os_crash_msg.version == 5ULL);
    _os_crash_msg.message = "simulated diagnostic";
    char compose_buf[64] = {0};
    CHECK(_os_log_send_and_compose_impl(0, NULL, 0, "ComposedLog", compose_buf, sizeof(compose_buf)) == compose_buf);
    CHECK(strcmp(compose_buf, "ComposedLog") == 0);
    PASS_STEP("os/platform: memset_pattern8, reentrant environ_lock_np, _os_crash_msg & compose");

    /* 30. `scandir_b` Block-based directory enumeration */
    struct test_scandir_sel_block sc_blk = {
        .hdr = { NULL, 0, 0, (void *)test_scandir_sel_invoke, NULL },
        .seen = 0,
    };
    void **dir_entries = NULL;
    int n_ents = scandir_b(".", &dir_entries, &sc_blk, NULL);
    CHECK(n_ents >= 2 && sc_blk.seen >= 2 && dir_entries != NULL);
    for (int i = 0; i < n_ents; i++) sl_free(dir_entries[i]);
    sl_free(dir_entries);
    PASS_STEP("os/dirent: scandir_b Apple Block directory filtering");

    /* 31. `libsystem_darwin` boot-arg integer/string parsing & Block enumeration */
    const char *boot_line = "debug=0x144 -v maxproc=2048 platform=macrun";
    int64_t dbg_val = 0, maxp_val = 0;
    char plat_val[32] = {0};
    CHECK(os_parse_boot_arg_from_buffer_int(boot_line, "debug", &dbg_val) && dbg_val == 0x144);
    CHECK(os_parse_boot_arg_from_buffer_int(boot_line, "maxproc", &maxp_val) && maxp_val == 2048);
    CHECK(os_parse_boot_arg_from_buffer_string(boot_line, "platform", plat_val, sizeof(plat_val)));
    CHECK(strcmp(plat_val, "macrun") == 0);
    struct test_bootarg_block bblk = { { NULL, 0, 0, (void *)test_bootarg_invoke, NULL }, 0 };
    os_enumerate_boot_args_from_buffer_b(boot_line, &bblk);
    CHECK(bblk.count == 4 && os_lockdown_mode_enabled() == false);
    PASS_STEP("darwin: os_parse_boot_arg_from_buffer_* & Block enumeration");

    /* 32. Quarantine `_qtn_proc_*` process attribution lifecycle */
    void *qp = _qtn_proc_alloc();
    CHECK(qp != NULL && _qtn_proc_init(qp) == 0);
    CHECK(_qtn_proc_init_with_self(qp) == -1); /* Initially unquarantined */
    CHECK(_qtn_proc_set_flags(qp, 0x05u) == 0);
    CHECK(_qtn_proc_set_identifier(qp, "com.apple.dt.Xcode") == 0);
    CHECK(_qtn_proc_apply_to_self(qp) == 0);
    void *qp2 = _qtn_proc_alloc();
    CHECK(_qtn_proc_init_with_self(qp2) == 0 && _qtn_proc_get_flags(qp2) == 0x05u);
    _qtn_proc_free(qp);
    _qtn_proc_free(qp2);
    PASS_STEP("quarantine: _qtn_proc_alloc/init/set_flags/apply_to_self round-trip");

    /* 33. `sandbox_extension_issue_file_to_process_by_pid` & `posix_spawn_file_actions_addchdir` */
    char *pid_tok = sandbox_extension_issue_file_to_process_by_pid(
        "com.apple.app-sandbox.read", "/Library/Developer", 0u, 1234
    );
    CHECK(pid_tok != NULL);
    int64_t pid_h = sandbox_extension_consume(pid_tok);
    CHECK(pid_h > 0 && sandbox_extension_release(pid_h) == 0);
    sl_free(pid_tok);

    uint64_t dummy_fa = 0;
    CHECK(posix_spawn_file_actions_addchdir(&dummy_fa, "/Applications/Xcode.app") == 0);
    CHECK(strcmp(posix_spawn_get_last_chdir_4macrun(), "/Applications/Xcode.app") == 0);
    PASS_STEP("sandbox/spawn: issue_file_to_process_by_pid & posix_spawn_file_actions_addchdir");

    /* 34. `corecrypto` AEAD (`ccgcm_*`) & Curve25519 / Ed25519 (`cced25519_*`) */
    struct test_ccmode_gcm enc_mode = { 0, 0 /* encrypt */, 16, {0} };
    struct test_ccmode_gcm dec_mode = { 0, 1 /* decrypt */, 16, {0} };
    size_t gcm_sz = ccgcm_context_size(&enc_mode);
    CHECK(gcm_sz >= 64u);
    uint8_t gcm_ctx[128];
    const uint8_t aes_key[16] = "Xcode27SecretKey";
    const uint8_t gcm_iv[12]  = "UniqueIV1234";
    const uint8_t aad[8]      = "Header01";
    const char    plain[]     = "Authenticated Xcode Payload!";
    uint8_t       cipher[sizeof(plain)] = {0};
    uint8_t       recovered[sizeof(plain)] = {0};
    uint8_t       gcm_tag[16] = {0};

    CHECK(ccgcm_init(&enc_mode, gcm_ctx, sizeof(aes_key), aes_key) == 0);
    CHECK(ccgcm_set_iv(&enc_mode, gcm_ctx, sizeof(gcm_iv), gcm_iv) == 0);
    CHECK(ccgcm_aad(&enc_mode, gcm_ctx, sizeof(aad), aad) == 0);
    CHECK(ccgcm_update(&enc_mode, gcm_ctx, sizeof(plain), plain, cipher) == 0);
    CHECK(ccgcm_finalize(&enc_mode, gcm_ctx, sizeof(gcm_tag), gcm_tag) == 0);
    CHECK(memcmp(plain, cipher, sizeof(plain)) != 0);

    CHECK(ccgcm_init(&dec_mode, gcm_ctx, sizeof(aes_key), aes_key) == 0);
    CHECK(ccgcm_set_iv(&dec_mode, gcm_ctx, sizeof(gcm_iv), gcm_iv) == 0);
    CHECK(ccgcm_aad(&dec_mode, gcm_ctx, sizeof(aad), aad) == 0);
    CHECK(ccgcm_update(&dec_mode, gcm_ctx, sizeof(plain), cipher, recovered) == 0);
    CHECK(ccgcm_finalize(&dec_mode, gcm_ctx, sizeof(gcm_tag), gcm_tag) == 0);
    CHECK(strcmp((const char *)recovered, plain) == 0);

    /* Tampered GCM tag must fail verification! */
    gcm_tag[0] ^= 0x01u;
    CHECK(ccgcm_init(&dec_mode, gcm_ctx, sizeof(aes_key), aes_key) == 0);
    CHECK(ccgcm_set_iv(&dec_mode, gcm_ctx, sizeof(gcm_iv), gcm_iv) == 0);
    CHECK(ccgcm_aad(&dec_mode, gcm_ctx, sizeof(aad), aad) == 0);
    CHECK(ccgcm_update(&dec_mode, gcm_ctx, sizeof(plain), cipher, recovered) == 0);
    CHECK(ccgcm_finalize(&dec_mode, gcm_ctx, sizeof(gcm_tag), gcm_tag) != 0);

    uint8_t x25519_priv[32] = { 9 }, x25519_pub1[32] = {0}, x25519_pub2[32] = {0};
    cccurve25519_make_pub(x25519_pub1, x25519_priv);
    cccurve25519_make_pub(x25519_pub2, x25519_priv);
    CHECK(memcmp(x25519_pub1, x25519_pub2, 32) == 0);

    uint8_t ed_pk[32] = {0}, ed_sk[32] = {0}, ed_sig[64] = {0};
    CHECK(cced25519_make_key_pair(NULL, NULL, ed_pk, ed_sk) == 0);
    CHECK(cced25519_sign(NULL, ed_sig, sizeof(plain), plain, ed_pk, ed_sk) == 0);
    CHECK(cced25519_verify(NULL, sizeof(plain), plain, ed_sig, ed_pk) == 0);
    ed_sig[10] ^= 0xffu;
    CHECK(cced25519_verify(NULL, sizeof(plain), plain, ed_sig, ed_pk) != 0);
    PASS_STEP("corecrypto: ccgcm_* AEAD & cced25519/cccurve25519 sign/verify/tamper");

    /* 35. `libsystem_dnssd` DNSServiceAttribute* & DNSServiceBrowseEx */
    void *dns_attr = DNSServiceAttributeCreate();
    CHECK(dns_attr != NULL);
    CHECK(DNSServiceAttributeSetAAAAPolicy(dns_attr, 1u) == 0);
    CHECK(DNSServiceAttributeSetTimestamp(dns_attr, 1700000000u) == 0);
    void *dns_a2 = DNSServiceAttrCreate();
    CHECK(dns_a2 != NULL && DNSServiceAttrSetFailoverPolicy(dns_a2, 2u) == 0);
    void *sd_ref = NULL;
    CHECK(DNSServiceBrowseEx(&sd_ref, 0u, 0u, "_xcode._tcp", "local.", NULL, NULL, dns_attr) == 0);
    CHECK(sd_ref != NULL);
    sl_free(sd_ref);
    DNSServiceAttrFree(dns_a2);
    DNSServiceAttributeDeallocate(dns_attr);
    PASS_STEP("networking/dnssd: DNSServiceAttribute*, DNSServiceAttr* & DNSServiceBrowseEx");

#if !defined(SL_STANDALONE_MACHO)
    printf("=== ALL %llu / 35 TESTS PASSED ===\n", (unsigned long long)g_tests_passed);
#endif
    return 0;
}
