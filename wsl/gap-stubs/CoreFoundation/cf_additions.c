#include "cf_additions.h"
#include <stdio.h>

// 1. _CFStreamCreateBoundPair
void CFStreamCreateBoundPair(CFAllocatorRef alloc, CFReadStreamRef *readStream, CFWriteStreamRef *writeStream, CFIndex transferBufferSize) {
    (void)alloc; (void)transferBufferSize;
    printf("Stub: CFStreamCreateBoundPair called\n");
    *readStream = NULL;
    *writeStream = NULL;
}

// 2. __CFRunLoopIsCurrent
unsigned char _CFRunLoopIsCurrent(CFRunLoopRef rl) {
    (void)rl;
    printf("Stub: _CFRunLoopIsCurrent called\n");
    return 1; // True
}

// 3. _NSURLContentTypeKey
const CFStringRef NSURLContentTypeKey = (void*)"NSURLContentTypeKey";

// 4, 5, 6, 7. Constants and structures
NSConstantArray ___NSArray0__struct = { .isa = (void*)0 };
NSConstantDictionary ___NSDictionary0__struct = { .isa = (void*)0 };

