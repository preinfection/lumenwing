/*
 * libsystem_networking.c — Darwin kernel descriptor (`dup3`, `pipe2`),
 *                          batch datagram I/O (`sendmsg_x`, `recvmsg_x`),
 *                          multipath `connectx`/`disconnectx`, and NECP stubs.
 *
 * Covers Xcode 27.2's remaining 2 missing libSystem imports (`_dup3`, `_pipe2`)
 * plus `_necp_drop_dest_copy_dest_entry_list` and Darwin socket extensions.
 */

#define _GNU_SOURCE
#include "libsystem_stub.h"

#if !defined(SL_STANDALONE_MACHO)
#include <fcntl.h>
#include <sys/socket.h>
#include <sys/uio.h>
#endif

/* Darwin vs Linux O_CLOEXEC / O_NONBLOCK flag translation */
#define SL_DARWIN_O_NONBLOCK 0x00000004
#define SL_DARWIN_O_CLOEXEC  0x01000000

struct sl_iovec {
    void  *iov_base;
    size_t iov_len;
};

/* Darwin `<sys/socket.h>` `struct msghdr_x` layout for `sendmsg_x` / `recvmsg_x` */
struct sl_msghdr_x {
    void            *msg_name;
    uint32_t         msg_namelen;
    struct sl_iovec *msg_iov;
    int              msg_iovlen;
    void            *msg_control;
    uint32_t         msg_controllen;
    int              msg_flags;
    size_t           msg_datalen;
};

/* Darwin `<sys/socket.h>` `sa_endpoints_t` layout for `connectx` */
struct sl_sa_endpoints {
    unsigned int sae_srcif;
    const void  *sae_srcaddr;
    uint32_t     sae_srcaddrlen;
    const void  *sae_dstaddr;
    uint32_t     sae_dstaddrlen;
};

/* =========================================================================
 * Standalone In-Memory Pipe/Socket/FD Table (when SL_STANDALONE_MACHO=1)
 * ========================================================================= */
#if defined(SL_STANDALONE_MACHO)

#define SL_FD_MAX  64
#define SL_PIPE_SZ 4096

struct sl_mem_channel {
    uint8_t buf[SL_PIPE_SZ];
    size_t  rpos;
    size_t  wpos;
    int     refs;
};

struct sl_fd_entry {
    bool                   open;
    int                    flags;
    bool                   write_end;
    struct sl_mem_channel *chan;
};

static sl_spinlock_t      g_fd_lock = 0;
static struct sl_fd_entry g_fd_table[SL_FD_MAX];
static bool               g_fd_inited = false;

static void sl_fd_ensure_init(void) {
    if (!g_fd_inited) {
        for (int i = 0; i < 3; i++) {
            g_fd_table[i].open = true;
        }
        g_fd_inited = true;
    }
}

static int sl_alloc_fd_locked(int min_fd) {
    for (int fd = min_fd; fd < SL_FD_MAX; fd++) {
        if (!g_fd_table[fd].open) return fd;
    }
    return -1;
}

SL_EXPORT int pipe2(int pipefd[2], int flags) {
    if (pipefd == NULL) return -1;
    sl_spin_lock(&g_fd_lock);
    sl_fd_ensure_init();
    int rfd = sl_alloc_fd_locked(3);
    if (rfd < 0) { sl_spin_unlock(&g_fd_lock); return -1; }
    g_fd_table[rfd].open = true;
    int wfd = sl_alloc_fd_locked(rfd + 1);
    if (wfd < 0) {
        g_fd_table[rfd].open = false;
        sl_spin_unlock(&g_fd_lock);
        return -1;
    }
    struct sl_mem_channel *ch = (struct sl_mem_channel *)sl_calloc(1, sizeof(*ch));
    if (ch == NULL) {
        g_fd_table[rfd].open = false;
        sl_spin_unlock(&g_fd_lock);
        return -1;
    }
    ch->refs = 2;
    g_fd_table[rfd].flags = flags;
    g_fd_table[rfd].write_end = false;
    g_fd_table[rfd].chan = ch;

    g_fd_table[wfd].open = true;
    g_fd_table[wfd].flags = flags;
    g_fd_table[wfd].write_end = true;
    g_fd_table[wfd].chan = ch;
    sl_spin_unlock(&g_fd_lock);

    pipefd[0] = rfd;
    pipefd[1] = wfd;
    return 0;
}

SL_EXPORT int dup3(int oldfd, int newfd, int flags) {
    if (oldfd < 0 || newfd < 0 || oldfd >= SL_FD_MAX || newfd >= SL_FD_MAX || oldfd == newfd) {
        return -1; /* EINVAL / EBADF */
    }
    sl_spin_lock(&g_fd_lock);
    sl_fd_ensure_init();
    if (!g_fd_table[oldfd].open) {
        sl_spin_unlock(&g_fd_lock);
        return -1;
    }
    if (g_fd_table[newfd].open && g_fd_table[newfd].chan != NULL) {
        g_fd_table[newfd].chan->refs--;
    }
    g_fd_table[newfd] = g_fd_table[oldfd];
    g_fd_table[newfd].flags = flags;
    if (g_fd_table[newfd].chan != NULL) {
        g_fd_table[newfd].chan->refs++;
    }
    sl_spin_unlock(&g_fd_lock);
    return newfd;
}

SL_EXPORT int socketpair_cloexec_darwin(int sv[2]) {
    return pipe2(sv, SL_DARWIN_O_CLOEXEC);
}

SL_EXPORT long sendmsg_x(int s, const struct sl_msghdr_x *msgp, unsigned int cnt, int flags) {
    (void)flags;
    if (s < 0 || s >= SL_FD_MAX || msgp == NULL) return -1;
    sl_spin_lock(&g_fd_lock);
    struct sl_mem_channel *ch = g_fd_table[s].open ? g_fd_table[s].chan : NULL;
    if (ch == NULL) {
        sl_spin_unlock(&g_fd_lock);
        return -1;
    }
    unsigned int sent = 0;
    for (unsigned int i = 0; i < cnt; i++) {
        for (int v = 0; v < msgp[i].msg_iovlen; v++) {
            const uint8_t *src = (const uint8_t *)msgp[i].msg_iov[v].iov_base;
            size_t len = msgp[i].msg_iov[v].iov_len;
            for (size_t b = 0; b < len && ch->wpos < SL_PIPE_SZ; b++) {
                ch->buf[ch->wpos++] = src[b];
            }
        }
        sent++;
    }
    sl_spin_unlock(&g_fd_lock);
    return (long)sent;
}

SL_EXPORT long recvmsg_x(int s, struct sl_msghdr_x *msgp, unsigned int cnt, int flags) {
    (void)flags;
    if (s < 0 || s >= SL_FD_MAX || msgp == NULL) return -1;
    sl_spin_lock(&g_fd_lock);
    struct sl_mem_channel *ch = g_fd_table[s].open ? g_fd_table[s].chan : NULL;
    if (ch == NULL) {
        sl_spin_unlock(&g_fd_lock);
        return -1;
    }
    unsigned int recvd = 0;
    for (unsigned int i = 0; i < cnt; i++) {
        if (ch->rpos >= ch->wpos) break;
        size_t total = 0;
        for (int v = 0; v < msgp[i].msg_iovlen; v++) {
            uint8_t *dst = (uint8_t *)msgp[i].msg_iov[v].iov_base;
            size_t len = msgp[i].msg_iov[v].iov_len;
            size_t copied = 0;
            while (copied < len && ch->rpos < ch->wpos) {
                dst[copied++] = ch->buf[ch->rpos++];
            }
            total += copied;
        }
        msgp[i].msg_datalen = total;
        recvd++;
    }
    sl_spin_unlock(&g_fd_lock);
    return (long)recvd;
}

SL_EXPORT int connectx(
    int sock,
    const struct sl_sa_endpoints *endpoints,
    uint32_t associd,
    unsigned int flags,
    const struct sl_iovec *iov,
    unsigned int iovcnt,
    size_t *len_out,
    uint32_t *connid_out
) {
    (void)associd;
    (void)flags;
    (void)iov;
    (void)iovcnt;
    if (sock < 0 || endpoints == NULL || endpoints->sae_dstaddr == NULL) return -1;
    if (len_out != NULL) *len_out = 0u;
    if (connid_out != NULL) *connid_out = 1u;
    return 0;
}

SL_EXPORT int disconnectx(int sock, uint32_t associd, uint32_t connid) {
    (void)associd;
    (void)connid;
    return (sock >= 0) ? 0 : -1;
}

#else /* Hosted Linux / Darwin */

static int sl_translate_fd_flags(int flags) {
    int out = 0;
#if defined(O_CLOEXEC)
    if (flags & (O_CLOEXEC | SL_DARWIN_O_CLOEXEC)) out |= O_CLOEXEC;
#endif
#if defined(O_NONBLOCK)
    if (flags & (O_NONBLOCK | SL_DARWIN_O_NONBLOCK)) out |= O_NONBLOCK;
#endif
    return out;
}

SL_EXPORT int darwin_dup3(int oldfd, int newfd, int flags) {
    if (oldfd < 0 || newfd < 0 || oldfd == newfd) {
        errno = (oldfd == newfd) ? EINVAL : EBADF;
        return -1;
    }
    int host_flags = sl_translate_fd_flags(flags);
#if defined(__linux__)
    return dup3(oldfd, newfd, host_flags);
#else
    int r = dup2(oldfd, newfd);
    if (r >= 0 && (host_flags & O_CLOEXEC)) {
        (void)fcntl(newfd, F_SETFD, FD_CLOEXEC);
    }
    return r;
#endif
}

SL_EXPORT int darwin_pipe2(int pipefd[2], int flags) {
    if (pipefd == NULL) {
        errno = EFAULT;
        return -1;
    }
    int host_flags = sl_translate_fd_flags(flags);
#if defined(__linux__)
    return pipe2(pipefd, host_flags);
#else
    if (pipe(pipefd) != 0) return -1;
    if (host_flags & O_CLOEXEC) {
        (void)fcntl(pipefd[0], F_SETFD, FD_CLOEXEC);
        (void)fcntl(pipefd[1], F_SETFD, FD_CLOEXEC);
    }
    if (host_flags & O_NONBLOCK) {
        (void)fcntl(pipefd[0], F_SETFL, O_NONBLOCK);
        (void)fcntl(pipefd[1], F_SETFL, O_NONBLOCK);
    }
    return 0;
#endif
}

SL_EXPORT int socketpair_cloexec_darwin(int sv[2]) {
    if (sv == NULL) return -1;
#if defined(SOCK_CLOEXEC)
    return socketpair(AF_UNIX, SOCK_DGRAM | SOCK_CLOEXEC, 0, sv);
#else
    return socketpair(AF_UNIX, SOCK_DGRAM, 0, sv);
#endif
}

SL_EXPORT ssize_t sendmsg_x(int s, const struct sl_msghdr_x *msgp, unsigned int cnt, int flags) {
    if (msgp == NULL) {
        errno = EINVAL;
        return -1;
    }
    unsigned int sent = 0;
    for (unsigned int i = 0; i < cnt; i++) {
        struct msghdr mh;
        memset(&mh, 0, sizeof(mh));
        mh.msg_name       = msgp[i].msg_name;
        mh.msg_namelen    = msgp[i].msg_namelen;
        mh.msg_iov        = (struct iovec *)(void *)msgp[i].msg_iov;
        mh.msg_iovlen     = (size_t)msgp[i].msg_iovlen;
        mh.msg_control    = msgp[i].msg_control;
        mh.msg_controllen = msgp[i].msg_controllen;
        mh.msg_flags      = msgp[i].msg_flags;

        ssize_t n = sendmsg(s, &mh, flags);
        if (n < 0) {
            return (sent > 0) ? (ssize_t)sent : -1;
        }
        sent++;
    }
    return (ssize_t)sent;
}

SL_EXPORT ssize_t recvmsg_x(int s, struct sl_msghdr_x *msgp, unsigned int cnt, int flags) {
    if (msgp == NULL) {
        errno = EINVAL;
        return -1;
    }
    unsigned int recvd = 0;
    for (unsigned int i = 0; i < cnt; i++) {
        struct msghdr mh;
        memset(&mh, 0, sizeof(mh));
        mh.msg_name       = msgp[i].msg_name;
        mh.msg_namelen    = msgp[i].msg_namelen;
        mh.msg_iov        = (struct iovec *)(void *)msgp[i].msg_iov;
        mh.msg_iovlen     = (size_t)msgp[i].msg_iovlen;
        mh.msg_control    = msgp[i].msg_control;
        mh.msg_controllen = msgp[i].msg_controllen;

        int call_flags = flags | (recvd > 0 ? MSG_DONTWAIT : 0);
        ssize_t n = recvmsg(s, &mh, call_flags);
        if (n < 0) {
            return (recvd > 0) ? (ssize_t)recvd : -1;
        }
        msgp[i].msg_namelen    = mh.msg_namelen;
        msgp[i].msg_controllen = (uint32_t)mh.msg_controllen;
        msgp[i].msg_flags      = mh.msg_flags;
        msgp[i].msg_datalen    = (size_t)n;
        recvd++;
    }
    return (ssize_t)recvd;
}

SL_EXPORT int connectx(
    int sock,
    const struct sl_sa_endpoints *endpoints,
    uint32_t associd,
    unsigned int flags,
    const struct sl_iovec *iov,
    unsigned int iovcnt,
    size_t *len_out,
    uint32_t *connid_out
) {
    (void)associd;
    (void)flags;
    if (endpoints == NULL || endpoints->sae_dstaddr == NULL) {
        errno = EINVAL;
        return -1;
    }
    if (endpoints->sae_srcaddr != NULL && endpoints->sae_srcaddrlen > 0) {
        if (bind(sock, (const struct sockaddr *)endpoints->sae_srcaddr, endpoints->sae_srcaddrlen) != 0) {
            return -1;
        }
    }
    if (connect(sock, (const struct sockaddr *)endpoints->sae_dstaddr, endpoints->sae_dstaddrlen) != 0) {
        return -1;
    }
    size_t written = 0;
    if (iov != NULL && iovcnt > 0) {
        ssize_t w = writev(sock, (const struct iovec *)(const void *)iov, (int)iovcnt);
        if (w > 0) written = (size_t)w;
    }
    if (len_out != NULL) *len_out = written;
    if (connid_out != NULL) *connid_out = 1u;
    return 0;
}

SL_EXPORT int disconnectx(int sock, uint32_t associd, uint32_t connid) {
    (void)associd;
    (void)connid;
    struct sockaddr sa;
    memset(&sa, 0, sizeof(sa));
    sa.sa_family = AF_UNSPEC;
    (void)connect(sock, &sa, sizeof(sa));
    return 0;
}

#endif /* SL_STANDALONE_MACHO */

/* =========================================================================
 * Network Extension Control Policy (`necp_*`) & IPv4 Formatting Helpers
 * ========================================================================= */
extern void *xpc_dictionary_create_empty(void);
extern void *xpc_array_create_empty(void);
extern void  xpc_dictionary_set_value_stub(void *xdict, const char *key, void *val);
extern void  xpc_release_stub(void *raw);

static sl_spinlock_t g_necp_lock = 0;
static int           g_necp_next_fd = 900;

SL_EXPORT void *necp_drop_dest_copy_dest_entry_list(void) {
    void *dict = xpc_dictionary_create_empty();
    void *entries = xpc_array_create_empty();
    if (dict != NULL && entries != NULL) {
        xpc_dictionary_set_value_stub(dict, "entries", entries);
    }
    if (entries != NULL) {
        xpc_release_stub(entries);
    }
    return dict;
}

SL_EXPORT int necp_open(int flags) {
    (void)flags;
    sl_spin_lock(&g_necp_lock);
    int fd = ++g_necp_next_fd;
    sl_spin_unlock(&g_necp_lock);
    return fd;
}

SL_EXPORT int necp_client_action(
    int necp_fd,
    uint32_t action,
    sl_uuid_t client_id,
    size_t client_id_len,
    void *buffer,
    size_t buffer_size
) {
    (void)action;
    (void)client_id;
    (void)client_id_len;
    if (necp_fd <= 0) return -1;
    if (buffer != NULL && buffer_size > 0) {
        memset(buffer, 0, buffer_size);
    }
    return 0;
}

SL_EXPORT int necp_match_policy(const uint8_t *parameters, size_t parameters_size, void *returned_result) {
    (void)parameters;
    (void)parameters_size;
    if (returned_result != NULL) {
        memset(returned_result, 0, 16);
    }
    return 0;
}

SL_EXPORT int necp_session_open(int flags) {
    return necp_open(flags);
}

SL_EXPORT int necp_session_action(
    int necp_fd,
    uint32_t action,
    void *in_buffer,
    size_t in_length,
    void *out_buffer,
    size_t out_length
) {
    (void)action;
    (void)in_buffer;
    (void)in_length;
    if (necp_fd <= 0) return -1;
    if (out_buffer != NULL && out_length > 0) {
        memset(out_buffer, 0, out_length);
    }
    return 0;
}

SL_EXPORT const char *inet_ntop4_darwin(const uint8_t src[4], char *dst, size_t size) {
    if (src == NULL || dst == NULL || size < 16) return NULL;
    size_t pos = 0;
    for (int octet = 0; octet < 4; octet++) {
        uint32_t v = src[octet];
        char digits[3];
        int nd = 0;
        if (v == 0) {
            digits[nd++] = '0';
        } else {
            while (v > 0) {
                digits[nd++] = (char)('0' + (v % 10u));
                v /= 10u;
            }
        }
        while (nd > 0) {
            dst[pos++] = digits[--nd];
        }
        if (octet < 3) dst[pos++] = '.';
    }
    dst[pos] = '\0';
    return dst;
}

/* =========================================================================
 * Phase 8 Extensions: `libsystem_dnssd.dylib` Attribute & Browse APIs
 * (`DNSServiceAttribute*`, `DNSServiceAttr*`, `DNSServiceBrowseEx`)
 * ========================================================================= */
struct sl_dns_service_attr_s {
    uint32_t aaaa_policy;
    uint32_t failover_policy;
    uint32_t timestamp;
    uint8_t  host_key_hash[32];
    bool     has_resolver_override;
};

struct sl_dns_service_ref_s {
    int  sockfd;
    char regtype[128];
    char domain[128];
};

SL_EXPORT const struct sl_dns_service_attr_s kDNSServiceAttributeAAAAFallback = {
    .aaaa_policy = 1u,
    .failover_policy = 0u,
    .timestamp = 0u,
    .host_key_hash = {0},
    .has_resolver_override = false,
};

SL_EXPORT void *DNSServiceAttributeCreate(void) {
    return sl_calloc(1, sizeof(struct sl_dns_service_attr_s));
}

SL_EXPORT void DNSServiceAttributeDeallocate(void *attr) {
    sl_free(attr);
}

SL_EXPORT int32_t DNSServiceAttributeSetAAAAPolicy(void *attr, uint32_t policy) {
    if (attr == NULL) return -65540; /* kDNSServiceErr_BadParam */
    ((struct sl_dns_service_attr_s *)attr)->aaaa_policy = policy;
    return 0; /* kDNSServiceErr_NoError */
}

SL_EXPORT int32_t DNSServiceAttributeSetTimestamp(void *attr, uint32_t timestamp) {
    if (attr == NULL) return -65540;
    ((struct sl_dns_service_attr_s *)attr)->timestamp = timestamp;
    return 0;
}

SL_EXPORT int32_t DNSServiceAttributeSetHostKeyHash(void *attr, uint32_t hash_len, const void *hash_bytes) {
    if (attr == NULL || (hash_len > 0 && hash_bytes == NULL)) return -65540;
    struct sl_dns_service_attr_s *a = (struct sl_dns_service_attr_s *)attr;
    size_t copy = hash_len < sizeof(a->host_key_hash) ? hash_len : sizeof(a->host_key_hash);
    if (copy > 0) memcpy(a->host_key_hash, hash_bytes, copy);
    return 0;
}

SL_EXPORT int32_t DNSServiceAttributeSetResolverOverride(void *attr, const void *resolver_uuid) {
    (void)resolver_uuid;
    if (attr == NULL) return -65540;
    ((struct sl_dns_service_attr_s *)attr)->has_resolver_override = true;
    return 0;
}

SL_EXPORT void *DNSServiceAttrCreate(void) {
    return DNSServiceAttributeCreate();
}

SL_EXPORT void DNSServiceAttrFree(void *attr) {
    DNSServiceAttributeDeallocate(attr);
}

SL_EXPORT int32_t DNSServiceAttrSetFailoverPolicy(void *attr, uint32_t policy) {
    if (attr == NULL) return -65540;
    ((struct sl_dns_service_attr_s *)attr)->failover_policy = policy;
    return 0;
}

SL_EXPORT int32_t DNSServiceBrowseEx(
    void **sdRef_out,
    uint32_t flags,
    uint32_t interfaceIndex,
    const char *regtype,
    const char *domain,
    void *callBack,
    void *context,
    const void *attr
) {
    (void)flags;
    (void)interfaceIndex;
    (void)callBack;
    (void)context;
    (void)attr;
    if (sdRef_out == NULL || regtype == NULL) return -65540;
    struct sl_dns_service_ref_s *ref =
        (struct sl_dns_service_ref_s *)sl_calloc(1, sizeof(*ref));
    if (ref == NULL) return -65539; /* kDNSServiceErr_NoMemory */
    ref->sockfd = necp_open(0);
    strlcpy(ref->regtype, regtype, sizeof(ref->regtype));
    strlcpy(ref->domain, domain ? domain : "local.", sizeof(ref->domain));
    *sdRef_out = ref;
    return 0;
}
