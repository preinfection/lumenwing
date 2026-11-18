#include "network_additions.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

int main(void) {
    nw_endpoint_t first = nw_endpoint_create_host("localhost", "8080");
    nw_endpoint_t second = nw_endpoint_create_host_with_numeric_port("127.0.0.1", 8443);
    assert(first && second && first != second);
    assert(nw_endpoint_get_type(first) == nw_endpoint_type_host);
    assert(strcmp(nw_endpoint_get_hostname(first), "localhost") == 0);
    assert(nw_endpoint_get_port(first) == 8080);
    assert(nw_endpoint_get_port(second) == 8443);

    nw_array_t array = nw_array_create();
    assert(nw_stub_get_refcount(first) == 1);
    nw_array_append(array, (nw_object_t)first);
    assert(nw_stub_get_refcount(first) == 2);
    nw_release(first);
    assert(nw_array_get_count(array) == 1);
    nw_endpoint_t retained = (nw_endpoint_t)nw_array_get_object_at_index(array, 0);
    assert(strcmp(nw_endpoint_get_hostname(retained), "localhost") == 0);

    nw_frame_t frame = nw_frame_create(16);
    size_t length = 0;
    unsigned char *buffer = nw_frame_get_buffer(frame, &length);
    assert(buffer && length == 16);
    memcpy(buffer, "hello", 5);
    assert(nw_frame_claim(frame, 5));
    assert(nw_frame_unclaimed_length(frame) == 11);
    assert(!nw_frame_claim(frame, 12));
    nw_frame_reset(frame);
    assert(nw_frame_unclaimed_length(frame) == 16);

    nw_release(frame);
    nw_release(array);
    nw_release(second);
    puts("Network endpoint, retained-object, and frame lifecycle tests passed");
    return 0;
}
