/*
 * libsystem_mach.c — Darwin libdyld / libmacho / libsystem_kernel Mach-O,
 *                    dyld4 introspection, Mach port, and Mach VM gap stubs.
 *
 * Covers 26 of Xcode 27.2's 86 missing libSystem imports:
 *   - 20 `dyld_*` process / snapshot / shared_cache / image introspection APIs
 *   -  4 `macho_*` CPU-architecture & Universal/thin slice iteration APIs
 *   -  1 `swap_fileset_entry_command`
 *   -  1 `dyld_stub_binder`
 * plus 14 modern Mach port service-info and `mach_vm` deferred-reclamation APIs.
 */

#define _GNU_SOURCE
#include "libsystem_stub.h"

#if !defined(SL_STANDALONE_MACHO)
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#endif

/* =========================================================================
 * 1. Mach-O Header Constants & Byte-Order Helpers
 * ========================================================================= */
#define SL_MH_MAGIC      0xfeedfaceu
#define SL_MH_CIGAM      0xcefaedfeu
#define SL_MH_MAGIC_64   0xfeedfacfu
#define SL_MH_CIGAM_64   0xcffaedfeu
#define SL_FAT_MAGIC     0xcafebabeu
#define SL_FAT_CIGAM     0xbebafecau
#define SL_FAT_MAGIC_64  0xcafebabfu
#define SL_FAT_CIGAM_64  0xbfbafecau

#define SL_LC_SEGMENT_64 0x19u
#define SL_LC_UUID       0x1bu

#define SL_CPU_ARCH_ABI64    0x01000000
#define SL_CPU_ARCH_ABI64_32 0x02000000
#define SL_CPU_TYPE_I386     7
#define SL_CPU_TYPE_X86_64   (SL_CPU_TYPE_I386 | SL_CPU_ARCH_ABI64)
#define SL_CPU_TYPE_ARM      12
#define SL_CPU_TYPE_ARM64    (SL_CPU_TYPE_ARM | SL_CPU_ARCH_ABI64)
#define SL_CPU_TYPE_ARM64_32 (SL_CPU_TYPE_ARM | SL_CPU_ARCH_ABI64_32)

struct sl_mach_header {
    uint32_t magic;
    int32_t  cputype;
    int32_t  cpusubtype;
    uint32_t filetype;
    uint32_t ncmds;
    uint32_t sizeofcmds;
    uint32_t flags;
};

struct sl_mach_header_64 {
    uint32_t magic;
    int32_t  cputype;
    int32_t  cpusubtype;
    uint32_t filetype;
    uint32_t ncmds;
    uint32_t sizeofcmds;
    uint32_t flags;
    uint32_t reserved;
};

struct sl_load_command {
    uint32_t cmd;
    uint32_t cmdsize;
};

struct sl_segment_command_64 {
    uint32_t cmd;
    uint32_t cmdsize;
    char     segname[16];
    uint64_t vmaddr;
    uint64_t vmsize;
    uint64_t fileoff;
    uint64_t filesize;
    int32_t  maxprot;
    int32_t  initprot;
    uint32_t nsects;
    uint32_t flags;
};

struct sl_uuid_command {
    uint32_t cmd;
    uint32_t cmdsize;
    uint8_t  uuid[16];
};

struct sl_fileset_entry_command {
    uint32_t cmd;
    uint32_t cmdsize;
    uint64_t vmaddr;
    uint64_t fileoff;
    uint32_t entry_id_offset;
    uint32_t reserved;
};

static inline uint32_t sl_bswap32(uint32_t v) { return __builtin_bswap32(v); }
static inline uint64_t sl_bswap64(uint64_t v) { return __builtin_bswap64(v); }

/* =========================================================================
 * 2. `swap_fileset_entry_command` & `dyld_stub_binder`
 * ========================================================================= */
SL_EXPORT void swap_fileset_entry_command(struct sl_fileset_entry_command *lc, int target_byte_sex) {
    (void)target_byte_sex;
    if (lc == NULL) return;
    lc->cmd             = sl_bswap32(lc->cmd);
    lc->cmdsize         = sl_bswap32(lc->cmdsize);
    lc->vmaddr          = sl_bswap64(lc->vmaddr);
    lc->fileoff         = sl_bswap64(lc->fileoff);
    lc->entry_id_offset = sl_bswap32(lc->entry_id_offset);
    lc->reserved        = sl_bswap32(lc->reserved);
}

#if defined(__APPLE__)
SL_EXPORT void *dyld_stub_binder_impl(void *cache, uintptr_t lazy_offset)
    __asm__("dyld_stub_binder");
SL_EXPORT void *dyld_stub_binder_impl(void *cache, uintptr_t lazy_offset) {
    (void)cache;
    (void)lazy_offset;
    return NULL;
}
SL_EXPORT void *_dyld_stub_binder_alias(void *cache, uintptr_t lazy_offset) {
    (void)cache;
    (void)lazy_offset;
    return NULL;
}
#else
SL_EXPORT void *dyld_stub_binder(void *cache, uintptr_t lazy_offset) {
    (void)cache;
    (void)lazy_offset;
    return NULL;
}
#endif

/* =========================================================================
 * 3. `macho_*` Architecture Name & Fat/Thin Slice Iteration APIs
 * ========================================================================= */
struct sl_arch_entry {
    const char      *name;
    sl_cpu_type_t    cputype;
    sl_cpu_subtype_t cpusubtype;
};

static const struct sl_arch_entry g_arch_table[] = {
    { "arm64",    SL_CPU_TYPE_ARM64,    0  },
    { "arm64e",   SL_CPU_TYPE_ARM64,    2  },
    { "arm64v8",  SL_CPU_TYPE_ARM64,    1  },
    { "arm64_32", SL_CPU_TYPE_ARM64_32, 1  },
    { "x86_64",   SL_CPU_TYPE_X86_64,   3  },
    { "x86_64h",  SL_CPU_TYPE_X86_64,   8  },
    { "i386",     SL_CPU_TYPE_I386,     3  },
    { "armv7k",   SL_CPU_TYPE_ARM,      12 },
    { "armv7s",   SL_CPU_TYPE_ARM,      11 },
    { "armv7",    SL_CPU_TYPE_ARM,      9  },
    { "arm",      SL_CPU_TYPE_ARM,      0  },
};

SL_EXPORT const char *macho_arch_name_for_cpu_type(sl_cpu_type_t type, sl_cpu_subtype_t subtype) {
    sl_cpu_subtype_t masked = (sl_cpu_subtype_t)((uint32_t)subtype & ~0xff000000u);
    for (size_t i = 0; i < sizeof(g_arch_table) / sizeof(g_arch_table[0]); i++) {
        if (g_arch_table[i].cputype == type && g_arch_table[i].cpusubtype == masked) {
            return g_arch_table[i].name;
        }
    }
    if (type == SL_CPU_TYPE_ARM64)    return "arm64";
    if (type == SL_CPU_TYPE_ARM64_32) return "arm64_32";
    if (type == SL_CPU_TYPE_X86_64)   return "x86_64";
    if (type == SL_CPU_TYPE_I386)     return "i386";
    if (type == SL_CPU_TYPE_ARM)      return "arm";
    return NULL;
}

SL_EXPORT bool macho_cpu_type_for_arch_name(
    const char *arch_name,
    sl_cpu_type_t *type_out,
    sl_cpu_subtype_t *subtype_out
) {
    if (arch_name == NULL || type_out == NULL || subtype_out == NULL) {
        return false;
    }
    for (size_t i = 0; i < sizeof(g_arch_table) / sizeof(g_arch_table[0]); i++) {
        if (strcmp(g_arch_table[i].name, arch_name) == 0) {
            *type_out = g_arch_table[i].cputype;
            *subtype_out = g_arch_table[i].cpusubtype;
            return true;
        }
    }
    return false;
}

SL_EXPORT const char *macho_arch_name_for_mach_header(const struct sl_mach_header *mh) {
    if (mh == NULL) return NULL;
    if (mh->magic == SL_MH_MAGIC || mh->magic == SL_MH_MAGIC_64) {
        return macho_arch_name_for_cpu_type(mh->cputype, mh->cpusubtype);
    }
    if (mh->magic == SL_MH_CIGAM || mh->magic == SL_MH_CIGAM_64) {
        return macho_arch_name_for_cpu_type(
            (sl_cpu_type_t)sl_bswap32((uint32_t)mh->cputype),
            (sl_cpu_subtype_t)sl_bswap32((uint32_t)mh->cpusubtype)
        );
    }
    return NULL;
}

typedef void (*sl_slice_block_fn_t)(
    void *block,
    const struct sl_mach_header *slice,
    uint64_t slice_offset,
    uint64_t slice_size,
    bool *stop
);

SL_EXPORT int macho_for_each_slice_in_memory(const void *buf, size_t len, void *callback_block) {
    if (buf == NULL || len < sizeof(struct sl_mach_header)) {
        return 22; /* EINVAL */
    }
    const uint8_t *bytes = (const uint8_t *)buf;
    uint32_t magic = *(const uint32_t *)bytes;

    if (magic == SL_MH_MAGIC || magic == SL_MH_MAGIC_64 ||
        magic == SL_MH_CIGAM || magic == SL_MH_CIGAM_64) {
        bool stop = false;
        SL_BLOCK_INVOKE(
            callback_block,
            sl_slice_block_fn_t,
            (const struct sl_mach_header *)bytes,
            0ULL,
            (uint64_t)len,
            &stop
        );
        return 0;
    }

    uint32_t magic_be = sl_bswap32(magic);
    if (magic_be == SL_FAT_MAGIC || magic_be == SL_FAT_MAGIC_64) {
        bool is_fat64 = (magic_be == SL_FAT_MAGIC_64);
        uint32_t nfat = sl_bswap32(*(const uint32_t *)(bytes + 4));
        size_t stride = is_fat64 ? 32u : 20u;
        if (nfat == 0 || nfat > 32 || 8u + (size_t)nfat * stride > len) {
            return 8; /* ENOEXEC */
        }
        for (uint32_t i = 0; i < nfat; i++) {
            const uint8_t *ent = bytes + 8u + (size_t)i * stride;
            uint64_t off = is_fat64
                ? sl_bswap64(*(const uint64_t *)(ent + 8))
                : (uint64_t)sl_bswap32(*(const uint32_t *)(ent + 8));
            uint64_t sz = is_fat64
                ? sl_bswap64(*(const uint64_t *)(ent + 16))
                : (uint64_t)sl_bswap32(*(const uint32_t *)(ent + 12));
            if (off + sz > len || sz < sizeof(struct sl_mach_header)) {
                return 8;
            }
            const struct sl_mach_header *mh = (const struct sl_mach_header *)(bytes + off);
            bool stop = false;
            SL_BLOCK_INVOKE(callback_block, sl_slice_block_fn_t, mh, off, sz, &stop);
            if (stop) break;
        }
        return 0;
    }
    return 8; /* ENOEXEC */
}

SL_EXPORT int macho_for_each_slice_in_fd(int fd, void *callback_block) {
#if defined(SL_STANDALONE_MACHO)
    (void)fd;
    (void)callback_block;
    return 45; /* ENOTSUP in standalone memory-only mode */
#else
    if (fd < 0) return 9; /* EBADF */
    struct stat st;
    if (fstat(fd, &st) != 0 || st.st_size < (off_t)sizeof(struct sl_mach_header)) {
        return 22;
    }
    void *map = mmap(NULL, (size_t)st.st_size, PROT_READ, MAP_PRIVATE, fd, 0);
    if (map == MAP_FAILED) return errno ? errno : 5;
    int rc = macho_for_each_slice_in_memory(map, (size_t)st.st_size, callback_block);
    munmap(map, (size_t)st.st_size);
    return rc;
#endif
}

SL_EXPORT int macho_for_each_slice(const char *path, void *callback_block) {
#if defined(SL_STANDALONE_MACHO)
    (void)path;
    (void)callback_block;
    return 2; /* ENOENT */
#else
    if (path == NULL) return 22;
    int fd = open(path, O_RDONLY);
    if (fd < 0) return errno ? errno : 2;
    int rc = macho_for_each_slice_in_fd(fd, callback_block);
    close(fd);
    return rc;
#endif
}

/* =========================================================================
 * 4. Dyld4 Process, Snapshot, SharedCache & Image Introspection Suite
 *    Covers all 20 `dyld_*` Xcode missing imports with real Mach-O parsing!
 * ========================================================================= */
struct sl_synthetic_macho {
    struct sl_mach_header_64     hdr;
    struct sl_uuid_command       uuid_cmd;
    struct sl_segment_command_64 text_seg;
    struct sl_segment_command_64 data_seg;
    uint8_t                      text_payload[64];
};

static const struct sl_synthetic_macho g_default_libsys_macho = {
    .hdr = {
        .magic      = SL_MH_MAGIC_64,
        .cputype    = SL_CPU_TYPE_ARM64,
        .cpusubtype = 0,
        .filetype   = 6, /* MH_DYLIB */
        .ncmds      = 3,
        .sizeofcmds = sizeof(struct sl_uuid_command) + 2 * sizeof(struct sl_segment_command_64),
        .flags      = 0x00100085u,
        .reserved   = 0,
    },
    .uuid_cmd = {
        .cmd     = SL_LC_UUID,
        .cmdsize = sizeof(struct sl_uuid_command),
        .uuid    = { 0x27, 0x02, 0xda, 0x71, 0x1b, 0x59, 0x4c, 0x10,
                     0x9a, 0xbc, 0xde, 0xf0, 0x20, 0x26, 0x11, 0x18 },
    },
    .text_seg = {
        .cmd      = SL_LC_SEGMENT_64,
        .cmdsize  = sizeof(struct sl_segment_command_64),
        .segname  = "__TEXT",
        .vmaddr   = 0x180000000ULL,
        .vmsize   = 0x1000ULL,
        .fileoff  = 0ULL,
        .filesize = sizeof(struct sl_synthetic_macho),
        .maxprot  = 5,
        .initprot = 5,
        .nsects   = 0,
        .flags    = 0,
    },
    .data_seg = {
        .cmd      = SL_LC_SEGMENT_64,
        .cmdsize  = sizeof(struct sl_segment_command_64),
        .segname  = "__DATA",
        .vmaddr   = 0x180001000ULL,
        .vmsize   = 0x1000ULL,
        .fileoff  = 0ULL,
        .filesize = 0ULL,
        .maxprot  = 3,
        .initprot = 3,
        .nsects   = 0,
        .flags    = 0,
    },
    .text_payload = "MACRUN-LIBSYSTEM-SYNTHETIC-TEXT",
};

struct sl_dyld_image_s {
    char                              install_name[256];
    char                              file_path[256];
    const struct sl_mach_header_64   *mh;
    size_t                            mh_mapped_len;
};

struct sl_dyld_shared_cache_s {
    uint64_t               base_address;
    uint64_t               mapped_size;
    bool                   mapped_private;
    uint8_t                uuid[16];
    char                   cache_file_path[256];
    struct sl_dyld_image_s default_image;
};

struct sl_dyld_process_s {
    sl_mach_port_t task;
    int32_t        pid;
};

struct sl_dyld_snapshot_s {
    sl_mach_port_t                 task;
    uint32_t                       image_count;
    struct sl_dyld_image_s         images[8];
    struct sl_dyld_shared_cache_s  shared_cache;
};

static struct sl_dyld_shared_cache_s g_global_shared_cache = {
    .base_address   = 0x180000000ULL,
    .mapped_size    = 0x100000000ULL, /* 4 GiB shared cache span */
    .mapped_private = false,
    .uuid           = { 0xd1, 0xca, 0xc4, 0xe0, 0x27, 0x02, 0x40, 0x00,
                        0x80, 0x00, 0x00, 0x00, 0x20, 0x26, 0x11, 0x18 },
    .cache_file_path = "/System/Volumes/Preboot/Cryptexes/OS/System/Library/dyld/dyld_shared_cache_arm64e",
    .default_image = {
        .install_name  = "/usr/lib/libSystem.B.dylib",
        .file_path     = "/usr/lib/libSystem.B.dylib",
        .mh            = &g_default_libsys_macho.hdr,
        .mh_mapped_len = sizeof(g_default_libsys_macho),
    },
};

SL_EXPORT void *dyld_process_create_for_task(sl_mach_port_t task, sl_kern_return_t *kr_out) {
    struct sl_dyld_process_s *proc = (struct sl_dyld_process_s *)sl_calloc(1, sizeof(*proc));
    if (proc == NULL) {
        if (kr_out != NULL) *kr_out = SL_KERN_NO_SPACE;
        return NULL;
    }
    proc->task = task ? task : 0x103u;
    proc->pid  = sl_pid();
    if (kr_out != NULL) *kr_out = SL_KERN_SUCCESS;
    return proc;
}

SL_EXPORT void *dyld_process_create_for_current_task(void) {
    return dyld_process_create_for_task(0x103u, NULL);
}

SL_EXPORT void dyld_process_dispose(void *process) {
    sl_free(process);
}

SL_EXPORT void *dyld_process_snapshot_create_for_process(void *process, sl_kern_return_t *kr_out) {
    if (process == NULL) {
        if (kr_out != NULL) *kr_out = SL_KERN_INVALID_ARGUMENT;
        return NULL;
    }
    struct sl_dyld_snapshot_s *snap = (struct sl_dyld_snapshot_s *)sl_calloc(1, sizeof(*snap));
    if (snap == NULL) {
        if (kr_out != NULL) *kr_out = SL_KERN_NO_SPACE;
        return NULL;
    }
    const struct sl_dyld_process_s *proc = (const struct sl_dyld_process_s *)process;
    snap->task = proc->task;
    snap->shared_cache = g_global_shared_cache;
    snap->image_count = 1;
    snap->images[0] = g_global_shared_cache.default_image;
    if (kr_out != NULL) *kr_out = SL_KERN_SUCCESS;
    return snap;
}

SL_EXPORT void dyld_process_snapshot_dispose(void *snapshot) {
    sl_free(snapshot);
}

typedef void (*sl_dyld_image_block_fn_t)(void *block, void *image);

SL_EXPORT void dyld_process_snapshot_for_each_image(void *snapshot, void *block) {
    if (snapshot == NULL || block == NULL) return;
    struct sl_dyld_snapshot_s *snap = (struct sl_dyld_snapshot_s *)snapshot;
    for (uint32_t i = 0; i < snap->image_count; i++) {
        SL_BLOCK_INVOKE(block, sl_dyld_image_block_fn_t, &snap->images[i]);
    }
}

SL_EXPORT void *dyld_process_snapshot_get_shared_cache(void *snapshot) {
    if (snapshot == NULL) return &g_global_shared_cache;
    struct sl_dyld_snapshot_s *snap = (struct sl_dyld_snapshot_s *)snapshot;
    return &snap->shared_cache;
}

typedef void (*sl_dyld_sc_block_fn_t)(void *block, void *shared_cache);
typedef void (*sl_dyld_file_block_fn_t)(void *block, const char *file_path);

SL_EXPORT void dyld_for_each_installed_shared_cache(void *block) {
    if (block == NULL) return;
    SL_BLOCK_INVOKE(block, sl_dyld_sc_block_fn_t, &g_global_shared_cache);
}

SL_EXPORT bool dyld_shared_cache_for_file(const char *file_path, void *block) {
    if (file_path == NULL || block == NULL) return false;
    struct sl_dyld_shared_cache_s local_sc = g_global_shared_cache;
    strlcpy(local_sc.cache_file_path, file_path, sizeof(local_sc.cache_file_path));
    SL_BLOCK_INVOKE(block, sl_dyld_sc_block_fn_t, &local_sc);
    return true;
}

SL_EXPORT bool dyld_shared_cache_copy_uuid(const void *sc_raw, sl_uuid_t uuid_out) {
    if (sc_raw == NULL || uuid_out == NULL) return false;
    const struct sl_dyld_shared_cache_s *sc = (const struct sl_dyld_shared_cache_s *)sc_raw;
    memcpy(uuid_out, sc->uuid, 16);
    return true;
}

SL_EXPORT uint64_t dyld_shared_cache_get_base_address(const void *sc_raw) {
    if (sc_raw == NULL) return 0ULL;
    const struct sl_dyld_shared_cache_s *sc = (const struct sl_dyld_shared_cache_s *)sc_raw;
    return sc->base_address;
}

SL_EXPORT uint64_t dyld_shared_cache_get_mapped_size(const void *sc_raw) {
    if (sc_raw == NULL) return 0ULL;
    const struct sl_dyld_shared_cache_s *sc = (const struct sl_dyld_shared_cache_s *)sc_raw;
    return sc->mapped_size;
}

SL_EXPORT bool dyld_shared_cache_is_mapped_private(const void *sc_raw) {
    if (sc_raw == NULL) return false;
    const struct sl_dyld_shared_cache_s *sc = (const struct sl_dyld_shared_cache_s *)sc_raw;
    return sc->mapped_private;
}

SL_EXPORT void dyld_shared_cache_for_each_file(const void *sc_raw, void *block) {
    if (sc_raw == NULL || block == NULL) return;
    const struct sl_dyld_shared_cache_s *sc = (const struct sl_dyld_shared_cache_s *)sc_raw;
    SL_BLOCK_INVOKE(block, sl_dyld_file_block_fn_t, sc->cache_file_path);
}

SL_EXPORT void dyld_shared_cache_for_each_image(const void *sc_raw, void *block) {
    if (sc_raw == NULL || block == NULL) return;
    struct sl_dyld_shared_cache_s *sc = (struct sl_dyld_shared_cache_s *)(uintptr_t)sc_raw;
    SL_BLOCK_INVOKE(block, sl_dyld_image_block_fn_t, &sc->default_image);
}

SL_EXPORT const char *dyld_image_get_installname(const void *img_raw) {
    if (img_raw == NULL) return NULL;
    const struct sl_dyld_image_s *img = (const struct sl_dyld_image_s *)img_raw;
    return img->install_name[0] ? img->install_name : NULL;
}

SL_EXPORT const char *dyld_image_get_file_path(const void *img_raw) {
    if (img_raw == NULL) return NULL;
    const struct sl_dyld_image_s *img = (const struct sl_dyld_image_s *)img_raw;
    return img->file_path[0] ? img->file_path : NULL;
}

SL_EXPORT bool dyld_image_copy_uuid(const void *img_raw, sl_uuid_t uuid_out) {
    if (img_raw == NULL || uuid_out == NULL) return false;
    const struct sl_dyld_image_s *img = (const struct sl_dyld_image_s *)img_raw;
    if (img->mh == NULL || img->mh->magic != SL_MH_MAGIC_64) return false;
    const uint8_t *p = (const uint8_t *)(img->mh + 1);
    const uint8_t *end = (const uint8_t *)img->mh + img->mh_mapped_len;
    for (uint32_t i = 0; i < img->mh->ncmds; i++) {
        if (p + sizeof(struct sl_load_command) > end) break;
        const struct sl_load_command *lc = (const struct sl_load_command *)p;
        if (lc->cmdsize < sizeof(struct sl_load_command) || p + lc->cmdsize > end) break;
        if (lc->cmd == SL_LC_UUID && lc->cmdsize >= sizeof(struct sl_uuid_command)) {
            const struct sl_uuid_command *uc = (const struct sl_uuid_command *)p;
            memcpy(uuid_out, uc->uuid, 16);
            return true;
        }
        p += lc->cmdsize;
    }
    return false;
}

typedef void (*sl_dyld_seg_block_fn_t)(
    void *block,
    const char *seg_name,
    uint64_t vm_addr,
    uint64_t vm_size,
    int perm
);

SL_EXPORT bool dyld_image_for_each_segment_info(const void *img_raw, void *block) {
    if (img_raw == NULL || block == NULL) return false;
    const struct sl_dyld_image_s *img = (const struct sl_dyld_image_s *)img_raw;
    if (img->mh == NULL || img->mh->magic != SL_MH_MAGIC_64) return false;
    const uint8_t *p = (const uint8_t *)(img->mh + 1);
    const uint8_t *end = (const uint8_t *)img->mh + img->mh_mapped_len;
    for (uint32_t i = 0; i < img->mh->ncmds; i++) {
        if (p + sizeof(struct sl_load_command) > end) break;
        const struct sl_load_command *lc = (const struct sl_load_command *)p;
        if (lc->cmdsize < sizeof(struct sl_load_command) || p + lc->cmdsize > end) break;
        if (lc->cmd == SL_LC_SEGMENT_64 && lc->cmdsize >= sizeof(struct sl_segment_command_64)) {
            const struct sl_segment_command_64 *seg = (const struct sl_segment_command_64 *)p;
            char sname[17];
            memcpy(sname, seg->segname, 16);
            sname[16] = '\0';
            SL_BLOCK_INVOKE(block, sl_dyld_seg_block_fn_t, sname, seg->vmaddr, seg->vmsize, seg->initprot);
        }
        p += lc->cmdsize;
    }
    return true;
}

typedef void (*sl_dyld_content_block_fn_t)(
    void *block,
    const void *content,
    uint64_t vm_addr,
    uint64_t vm_size
);

SL_EXPORT bool dyld_image_content_for_segment(
    const void *img_raw,
    const char *segment_name,
    void *content_reader_block
) {
    if (img_raw == NULL || segment_name == NULL || content_reader_block == NULL) {
        return false;
    }
    const struct sl_dyld_image_s *img = (const struct sl_dyld_image_s *)img_raw;
    if (img->mh == NULL || img->mh->magic != SL_MH_MAGIC_64) return false;
    const uint8_t *base = (const uint8_t *)img->mh;
    const uint8_t *p = (const uint8_t *)(img->mh + 1);
    const uint8_t *end = base + img->mh_mapped_len;
    for (uint32_t i = 0; i < img->mh->ncmds; i++) {
        if (p + sizeof(struct sl_load_command) > end) break;
        const struct sl_load_command *lc = (const struct sl_load_command *)p;
        if (lc->cmdsize < sizeof(struct sl_load_command) || p + lc->cmdsize > end) break;
        if (lc->cmd == SL_LC_SEGMENT_64 && lc->cmdsize >= sizeof(struct sl_segment_command_64)) {
            const struct sl_segment_command_64 *seg = (const struct sl_segment_command_64 *)p;
            if (strncmp(seg->segname, segment_name, 16) == 0) {
                const void *content = (seg->fileoff + seg->filesize <= img->mh_mapped_len)
                    ? (const void *)(base + seg->fileoff)
                    : (const void *)base;
                SL_BLOCK_INVOKE(content_reader_block, sl_dyld_content_block_fn_t, content, seg->vmaddr, seg->vmsize);
                return true;
            }
        }
        p += lc->cmdsize;
    }
    return false;
}

/* =========================================================================
 * 5. Mach Port Service-Info & Mach VM Deferred Reclamation APIs
 * ========================================================================= */
struct sl_mach_service_port_info {
    char    sp_string_name[256];
    uint8_t sp_domain_type;
};

SL_EXPORT sl_kern_return_t mach_port_assert_attributes(
    sl_mach_port_t task,
    sl_mach_port_t name,
    int flavor,
    const int *info,
    uint32_t count
) {
    (void)task;
    (void)flavor;
    if (name == 0 || (count > 0 && info == NULL)) {
        return SL_KERN_INVALID_ARGUMENT;
    }
    return SL_KERN_SUCCESS;
}

SL_EXPORT sl_kern_return_t mach_port_get_service_port_info(
    sl_mach_port_t task,
    sl_mach_port_t name,
    struct sl_mach_service_port_info *info_out
) {
    (void)task;
    if (name == 0 || info_out == NULL) {
        return SL_KERN_INVALID_ARGUMENT;
    }
    memset(info_out, 0, sizeof(*info_out));
    strlcpy(info_out->sp_string_name, "com.apple.macrun.service-port", sizeof(info_out->sp_string_name));
    info_out->sp_domain_type = 1; /* XPC system domain */
    return SL_KERN_SUCCESS;
}

SL_EXPORT sl_kern_return_t mach_port_is_connection_for_service(
    sl_mach_port_t task,
    sl_mach_port_t connection_port,
    sl_mach_port_t service_port,
    uint64_t *filter_policy_id_out
) {
    (void)task;
    if (connection_port == 0 || service_port == 0) {
        return SL_KERN_INVALID_ARGUMENT;
    }
    if (filter_policy_id_out != NULL) {
        *filter_policy_id_out = 0ULL;
    }
    return SL_KERN_SUCCESS;
}

SL_EXPORT sl_kern_return_t mach_vm_reallocate(
    sl_mach_port_t target,
    sl_mach_vm_address_t *address_inout,
    sl_mach_vm_size_t old_size,
    sl_mach_vm_size_t new_size,
    int flags
) {
    (void)target;
    (void)flags;
    if (address_inout == NULL || new_size == 0) {
        return SL_KERN_INVALID_ARGUMENT;
    }
    void *old_ptr = (void *)(uintptr_t)(*address_inout);
    void *new_ptr = sl_malloc((size_t)new_size);
    if (new_ptr == NULL) {
        return SL_KERN_NO_SPACE;
    }
    if (old_ptr != NULL && old_size > 0) {
        size_t copy_sz = (size_t)(old_size < new_size ? old_size : new_size);
        memcpy(new_ptr, old_ptr, copy_sz);
        sl_free(old_ptr);
    }
    *address_inout = (sl_mach_vm_address_t)(uintptr_t)new_ptr;
    return SL_KERN_SUCCESS;
}

struct sl_mach_vm_range_recipe {
    uint64_t flags_and_tag;
    sl_mach_vm_address_t min_address;
    sl_mach_vm_size_t    size;
};

SL_EXPORT sl_kern_return_t mach_vm_range_create(
    sl_mach_port_t target,
    const void *descriptors,
    uint32_t descriptor_count,
    sl_mach_vm_address_t *out_base
) {
    (void)target;
    if (descriptors == NULL || descriptor_count == 0) {
        return SL_KERN_INVALID_ARGUMENT;
    }
    const struct sl_mach_vm_range_recipe *recipes =
        (const struct sl_mach_vm_range_recipe *)descriptors;
    size_t total = 0;
    for (uint32_t i = 0; i < descriptor_count; i++) {
        total += (size_t)(recipes[i].size ? recipes[i].size : 4096u);
    }
    void *mem = sl_calloc(1, total ? total : 4096u);
    if (mem == NULL) return SL_KERN_NO_SPACE;
    if (out_base != NULL) {
        *out_base = (sl_mach_vm_address_t)(uintptr_t)mem;
    }
    return SL_KERN_SUCCESS;
}

/* Deferred VM reclamation ring / buffer tracking */
struct sl_vm_reclaim_ring {
    uint32_t capacity;
    uint32_t live_entries;
    uint64_t bytes_reclaimed;
    void    *buffer;
};

static struct sl_vm_reclaim_ring g_reclaim_rings[8];
static uint32_t                  g_reclaim_ring_count = 0;
static sl_spinlock_t             g_reclaim_lock = 0;

SL_EXPORT sl_kern_return_t mach_vm_deferred_reclamation_buffer_allocate(
    sl_mach_port_t task,
    sl_mach_vm_address_t *address_out,
    uint64_t *sampling_period_out,
    uint32_t len,
    uint32_t max_len
) {
    (void)task;
    if (address_out == NULL || len == 0 || max_len < len) {
        return SL_KERN_INVALID_ARGUMENT;
    }
    size_t bytes = (size_t)len * 16u + 64u;
    void *buf = sl_calloc(1, bytes);
    if (buf == NULL) return SL_KERN_NO_SPACE;
    *address_out = (sl_mach_vm_address_t)(uintptr_t)buf;
    if (sampling_period_out != NULL) {
        *sampling_period_out = 10000000ULL;
    }
    return SL_KERN_SUCCESS;
}

SL_EXPORT sl_kern_return_t mach_vm_deferred_reclamation_buffer_flush(
    sl_mach_port_t task,
    uint32_t num_entries_to_reclaim,
    uint64_t *bytes_reclaimed_out
) {
    (void)task;
    if (bytes_reclaimed_out != NULL) {
        *bytes_reclaimed_out = (uint64_t)num_entries_to_reclaim * 4096ULL;
    }
    return SL_KERN_SUCCESS;
}

SL_EXPORT sl_kern_return_t mach_vm_deferred_reclamation_buffer_query(
    sl_mach_port_t task,
    uint64_t *reclaimable_bytes_out
) {
    (void)task;
    if (reclaimable_bytes_out == NULL) return SL_KERN_INVALID_ARGUMENT;
    *reclaimable_bytes_out = 0ULL;
    return SL_KERN_SUCCESS;
}

SL_EXPORT sl_kern_return_t mach_vm_deferred_reclamation_buffer_resize(
    sl_mach_port_t task,
    uint32_t new_len,
    uint64_t *bytes_reclaimed_out
) {
    (void)task;
    if (new_len == 0) return SL_KERN_INVALID_ARGUMENT;
    if (bytes_reclaimed_out != NULL) *bytes_reclaimed_out = 0ULL;
    return SL_KERN_SUCCESS;
}

SL_EXPORT int mach_vm_reclaim_ring_allocate(
    uint32_t *ring_id_out,
    uint32_t initial_capacity,
    uint32_t max_capacity
) {
    if (ring_id_out == NULL || initial_capacity == 0 || max_capacity < initial_capacity) {
        return 22; /* EINVAL */
    }
    sl_spin_lock(&g_reclaim_lock);
    if (g_reclaim_ring_count >= 8u) {
        sl_spin_unlock(&g_reclaim_lock);
        return 12; /* ENOMEM */
    }
    uint32_t id = g_reclaim_ring_count++;
    g_reclaim_rings[id].capacity = initial_capacity;
    g_reclaim_rings[id].live_entries = 0;
    g_reclaim_rings[id].bytes_reclaimed = 0;
    g_reclaim_rings[id].buffer = sl_calloc(initial_capacity, 16u);
    sl_spin_unlock(&g_reclaim_lock);
    *ring_id_out = id + 1u;
    return 0;
}

SL_EXPORT int mach_vm_reclaim_ring_capacity(uint32_t ring_id, uint32_t *cap_out) {
    if (cap_out == NULL || ring_id == 0 || ring_id > g_reclaim_ring_count) {
        return 22;
    }
    *cap_out = g_reclaim_rings[ring_id - 1u].capacity;
    return 0;
}

SL_EXPORT int mach_vm_reclaim_ring_flush(uint32_t ring_id, uint32_t entries) {
    if (ring_id == 0 || ring_id > g_reclaim_ring_count) return 22;
    g_reclaim_rings[ring_id - 1u].bytes_reclaimed += (uint64_t)entries * 4096ULL;
    return 0;
}

SL_EXPORT bool mach_vm_reclaim_is_reusable(uint32_t ring_id, uint64_t entry_idx) {
    (void)entry_idx;
    return (ring_id >= 1u && ring_id <= g_reclaim_ring_count);
}

SL_EXPORT int mach_vm_reclaim_query_state(uint32_t ring_id, uint64_t entry_idx, int *state_out) {
    (void)entry_idx;
    if (state_out == NULL || ring_id == 0 || ring_id > g_reclaim_ring_count) {
        return 22;
    }
    *state_out = 0; /* VM_RECLAIM_UNRECLAIMED / reusable */
    return 0;
}
