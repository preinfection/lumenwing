#include <compression.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include "lzfse.h"
extern size_t lzvn_encode_scratch_size(void);
extern size_t lzvn_encode_buffer(void *, size_t, const void *, size_t, void *);
static int failures;
#define CHECK(c, name) do { int ok = !!(c); printf("%s %s\n", ok ? "ok" : "FAIL", name); if (!ok) failures++; } while (0)
int main(void) {
    uint8_t source[8192], encoded[16384], decoded[8192];
    for (size_t i=0; i<sizeof source; i++) source[i]=(uint8_t)(i%37);
    size_t n=compression_encode_buffer(encoded,sizeof encoded,source,sizeof source,NULL,COMPRESSION_LZFSE);
    CHECK(n>0,"LZFSE encode");
    size_t got=compression_decode_buffer(decoded,sizeof decoded,encoded,n,NULL,COMPRESSION_LZFSE);
    CHECK(got==sizeof source && memcmp(source,decoded,sizeof source)==0,"LZFSE round trip bytes");
    void *scratch=malloc(lzvn_encode_scratch_size());
    n=lzvn_encode_buffer(encoded,sizeof encoded,source,sizeof source,scratch); free(scratch);
    got=compression_decode_buffer(decoded,sizeof decoded,encoded,n,NULL,(compression_algorithm)0x900);
    CHECK(n>0 && got==sizeof source && memcmp(source,decoded,sizeof source)==0,"raw LZVN round trip bytes");
    uint8_t large[16384];
    got=compression_decode_buffer(large,sizeof large,encoded,n,NULL,(compression_algorithm)0x900);
    CHECK(got==sizeof source && memcmp(source,large,sizeof source)==0,"raw LZVN larger destination");
    CHECK(compression_decode_buffer(large,sizeof large,encoded,3,NULL,(compression_algorithm)0x900)==0,"truncated raw LZVN rejected");
    const uint8_t deflate[]={0xcb,0x48,0xcd,0xc9,0xc9,0x57,0xc8,0x40,0x90,0x00};
    got=compression_decode_buffer(decoded,sizeof decoded,deflate,sizeof deflate,NULL,COMPRESSION_ZLIB);
    CHECK(got==17 && memcmp(decoded,"hello hello hello",17)==0,"raw deflate known vector");
    got=compression_decode_buffer(decoded,sizeof decoded,deflate,3,NULL,COMPRESSION_ZLIB);
    CHECK(got==0,"truncated deflate rejected");
    CHECK(compression_decode_buffer(decoded,sizeof decoded,(const uint8_t*)"garbage",7,NULL,COMPRESSION_LZFSE)==0,"malformed LZFSE rejected");
    CHECK(compression_decode_buffer(decoded,0,encoded,n,NULL,COMPRESSION_LZFSE)==0,"zero output capacity");
    CHECK(compression_decode_buffer(decoded,sizeof decoded,encoded,n,NULL,COMPRESSION_LZMA)==0,"unsupported algorithm");
    return failures ? 1 : 0;
}
