/* Exact changed-page discovery for owned CPU buffer mirrors. */
#include <stdint.h>
#include <stddef.h>
#include <string.h>

size_t macrun_metal_changed_pages(const void *before, const void *after,
                                size_t length, uint32_t *offsets, size_t capacity)
{
    const unsigned char *a=before, *b=after;
    size_t count=0;
    if(length>64u*1024u*1024u) return (size_t)-1;
    for(size_t offset=0;offset<length;offset+=4096) {
        size_t size=length-offset<4096?length-offset:4096;
        if(memcmp(a+offset,b+offset,size)) {
            if(count>=capacity) return (size_t)-1;
            offsets[count++]=(uint32_t)offset;
        }
    }
    return count;
}
