#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#ifndef MACRUN_SOURCE_SHA256
#define MACRUN_SOURCE_SHA256 "unversioned"
#endif
uint32_t macrun_cache_trie_abi(void) { return 1; }
const char *macrun_cache_trie_source_sha256(void) { return MACRUN_SOURCE_SHA256; }

struct child {
    uint32_t start, length, offset;
};

struct scan {
    const uint8_t *input;
    size_t size, names, visits;
    uint8_t *output, *active;
    size_t capacity, used;
    uint8_t path[4096];
};

static bool uleb(const uint8_t *input, size_t *pos, size_t end, uint64_t *value) {
    *value = 0;
    for (unsigned shift = 0; shift < 70 && *pos < end; shift += 7) {
        uint8_t byte = input[(*pos)++];
        if (shift == 63 && byte > 1) return false;
        *value |= (uint64_t)(byte & 127) << shift;
        if (byte < 128) return true;
    }
    return false;
}

static bool visit(struct scan *s, size_t offset, size_t length, unsigned depth) {
    // Unusual depth and non-ASCII edges are handled by the checked Python decoder.
    if (depth > 256 || ++s->visits > 131072 || s->active[offset]) return false;
    s->active[offset] = 1;
    size_t cursor = offset;
    uint64_t terminal_size;
    if (!uleb(s->input, &cursor, s->size, &terminal_size) || terminal_size >= s->size - cursor)
        return false;
    size_t end = cursor + (size_t)terminal_size;
    if (terminal_size) {
        uint64_t index;
        if (!uleb(s->input, &cursor, end, &index) || cursor != end || index >= s->names)
            return false;
        if (length && s->path[0] == '/') {
            if (8 + length > s->capacity - s->used) return false;
            uint32_t header[] = {(uint32_t)index, (uint32_t)length};
            memcpy(s->output + s->used, header, sizeof(header));
            memcpy(s->output + s->used + sizeof(header), s->path, length);
            s->used += sizeof(header) + length;
        }
    }

    unsigned count = s->input[end];
    struct child children[255];
    cursor = end + 1;
    for (unsigned i = 0; i < count; ++i) {
        size_t start = cursor;
        while (cursor < s->size && s->input[cursor]) {
            if (s->input[cursor] >= 128) return false;
            ++cursor;
        }
        size_t edge = cursor - start;
        if (cursor == s->size || !edge || edge > sizeof(s->path) - length) return false;
        ++cursor;
        uint64_t target;
        if (!uleb(s->input, &cursor, s->size, &target) || target >= s->size) return false;
        children[i] = (struct child){(uint32_t)start, (uint32_t)edge, (uint32_t)target};
    }
    // The Python trie stack visits the last encoded child first.
    while (count) {
        struct child child = children[--count];
        memcpy(s->path + length, s->input + child.start, child.length);
        if (!visit(s, child.offset, length + child.length, depth + 1)) return false;
    }
    s->active[offset] = 0;
    return true;
}

// Returns SIZE_MAX for malformed input, insufficient output, or Python fallback.
size_t macrun_scan_cache_trie(const uint8_t *input, size_t size, size_t names,
                              uint8_t *output, size_t capacity) {
    if (!size || size > 2 * 1024 * 1024) return SIZE_MAX;
    uint8_t *active = calloc(size, 1);
    if (!active) return SIZE_MAX;
    struct scan s = {.input=input, .size=size, .names=names, .output=output,
                     .capacity=capacity, .active=active};
    bool valid = visit(&s, 0, 0, 0);
    free(active);
    return valid ? s.used : SIZE_MAX;
}
