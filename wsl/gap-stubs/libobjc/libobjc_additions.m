#include <objc/runtime.h>
#include <objc/message.h>
#include <stdlib.h>

// Stubs for Xcode 27.2

void __class_setCustomDeallocInitiation(Class cls, void* imp) {
    // Stub: In many objc4 versions this was an internal mechanism
    // for custom dealloc handling. If not strictly required to *be*
    // functional, a no-op or logging may suffice.
}

id _objc_claimAutoreleasedReturnValue(id obj) {
    return objc_retainAutoreleaseReturnValue(obj);
}

void _objc_enumerateClasses(void (*fn)(Class, void*), void* ctx) {
    unsigned int count;
    Class* classes = objc_copyClassList(&count);
    if (classes) {
        for (unsigned int i = 0; i < count; i++) {
            fn(classes[i], ctx);
        }
        free(classes);
    }
}
