#ifndef CF_ADDITIONS_H
#define CF_ADDITIONS_H

#include <stdint.h>

// Forward declarations to avoid complex CF headers for stubs
typedef void* CFAllocatorRef;
typedef void* CFReadStreamRef;
typedef void* CFWriteStreamRef;
typedef long CFIndex;
typedef void* CFRunLoopRef;
typedef unsigned char Boolean;
typedef void* CFStringRef;

// Stubs for missing symbols
void CFStreamCreateBoundPair(CFAllocatorRef alloc, CFReadStreamRef *readStream, CFWriteStreamRef *writeStream, CFIndex transferBufferSize);
Boolean _CFRunLoopIsCurrent(CFRunLoopRef rl);

extern const CFStringRef NSURLContentTypeKey;

// Structural definitions for constants
typedef struct {
    void *isa;
} NSConstantArray;

typedef struct {
    void *isa;
} NSConstantDictionary;

extern NSConstantArray ___NSArray0__struct;
extern NSConstantDictionary ___NSDictionary0__struct;

#endif // CF_ADDITIONS_H
