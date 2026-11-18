#include <stdio.h>
#include "cf_additions.h"

int main() {
    printf("Running tests for cf_additions...\n");

    // Test 1: _CFStreamCreateBoundPair
    CFReadStreamRef rs;
    CFWriteStreamRef ws;
    CFStreamCreateBoundPair(NULL, &rs, &ws, 0);

    // Test 2: _CFRunLoopIsCurrent
    if (_CFRunLoopIsCurrent(NULL)) {
        printf("Test: _CFRunLoopIsCurrent passed\n");
    }

    // Test 3: _NSURLContentTypeKey
    if (NSURLContentTypeKey != NULL) {
        printf("Test: _NSURLContentTypeKey exists\n");
    }

    // Test 6/7: Arrays/Dictionaries
    if (&___NSArray0__struct != NULL) {
        printf("Test: ___NSArray0__struct exists\n");
    }
    if (&___NSDictionary0__struct != NULL) {
        printf("Test: ___NSDictionary0__struct exists\n");
    }

    printf("Tests complete.\n");
    return 0;
}
