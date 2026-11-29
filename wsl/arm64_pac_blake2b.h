/* BLAKE2b for PACGA's existing, fixed contract: 16-byte key, two little-endian
 * uint64 inputs and four output bytes. The cached first block depends only on
 * the key. This changes neither the per-run key nor the Python hash format. */
#include <string.h>

static const uint64_t pac_blake_iv[8] = {
    0x6a09e667f3bcc908ULL, 0xbb67ae8584caa73bULL,
    0x3c6ef372fe94f82bULL, 0xa54ff53a5f1d36f1ULL,
    0x510e527fade682d1ULL, 0x9b05688c2b3e6c1fULL,
    0x1f83d9abfb41bd6bULL, 0x5be0cd19137e2179ULL
};
static const unsigned char pac_blake_sigma[12][16] = {
    {0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15},
    {14,10,4,8,9,15,13,6,1,12,0,2,11,7,5,3},
    {11,8,12,0,5,2,15,13,10,14,3,6,7,1,9,4},
    {7,9,3,1,13,12,11,14,2,6,5,10,4,0,15,8},
    {9,0,5,7,2,4,10,15,14,1,11,12,6,8,3,13},
    {2,12,6,10,0,11,8,3,4,13,7,5,15,14,1,9},
    {12,5,1,15,14,13,4,10,0,7,6,3,9,2,8,11},
    {13,11,7,14,12,1,3,9,5,0,15,4,8,6,2,10},
    {6,15,14,9,11,3,0,8,12,2,13,7,1,4,10,5},
    {10,2,8,4,7,6,1,5,15,11,9,14,3,12,13,0},
    {0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15},
    {14,10,4,8,9,15,13,6,1,12,0,2,11,7,5,3}
};
static inline uint64_t pac_rotr(uint64_t x, unsigned n) {
    return (x >> n) | (x << (64 - n));
}
static void pac_blake_compress(uint64_t h[8], const uint64_t m[16],
                               uint64_t count, int last) {
    uint64_t v[16];
    memcpy(v, h, 64);
    memcpy(v + 8, pac_blake_iv, 64);
    v[12] ^= count;
    if (last) v[14] = ~v[14];
#define PAC_G(a,b,c,d,x,y) do { \
    v[a] += v[b] + (x); v[d] = pac_rotr(v[d] ^ v[a], 32); \
    v[c] += v[d]; v[b] = pac_rotr(v[b] ^ v[c], 24); \
    v[a] += v[b] + (y); v[d] = pac_rotr(v[d] ^ v[a], 16); \
    v[c] += v[d]; v[b] = pac_rotr(v[b] ^ v[c], 63); \
} while (0)
    for (unsigned round = 0; round < 12; round++) {
        const unsigned char *s = pac_blake_sigma[round];
        PAC_G(0,4,8,12,m[s[0]],m[s[1]]);
        PAC_G(1,5,9,13,m[s[2]],m[s[3]]);
        PAC_G(2,6,10,14,m[s[4]],m[s[5]]);
        PAC_G(3,7,11,15,m[s[6]],m[s[7]]);
        PAC_G(0,5,10,15,m[s[8]],m[s[9]]);
        PAC_G(1,6,11,12,m[s[10]],m[s[11]]);
        PAC_G(2,7,8,13,m[s[12]],m[s[13]]);
        PAC_G(3,4,9,14,m[s[14]],m[s[15]]);
    }
#undef PAC_G
    for (unsigned i = 0; i < 8; i++) h[i] ^= v[i] ^ v[i + 8];
}
static uint32_t pac_blake_fixed(const unsigned char key[16], const uint64_t input[2]) {
    /* Each host thread owns its cache; comparing the entire key also covers
     * two emulators with different keys alternating on the same host thread. */
    static _Thread_local struct {
        unsigned char key[16];
        uint64_t h[8];
        int valid;
    } cache;
    uint64_t h[8], block[16] = {0};
    if (!cache.valid || memcmp(cache.key, key, 16)) {
        memcpy(cache.h, pac_blake_iv, 64);
        cache.h[0] ^= 0x01011004;
        for (unsigned i = 0; i < 16; i++)
            block[i / 8] |= (uint64_t)key[i] << (8 * (i % 8));
        pac_blake_compress(cache.h, block, 128, 0);
        memcpy(cache.key, key, 16);
        cache.valid = 1;
        memset(block, 0, sizeof(block));
    }
    memcpy(h, cache.h, sizeof(h));
    block[0] = input[0]; block[1] = input[1];
    pac_blake_compress(h, block, 144, 1);
    return (uint32_t)h[0];
}
