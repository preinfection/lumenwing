#include <stdio.h>
#include <assert.h>
#include <objc/runtime.h>
#include <dlfcn.h>

// Function signatures
void __class_setCustomDeallocInitiation(Class cls, void* imp);
id _objc_claimAutoreleasedReturnValue(id obj);
void _objc_enumerateClasses(void (*fn)(Class, void*), void* ctx);

void dummy_class_enum(Class cls, void* ctx) {
    printf("Found class: %s\n", class_getName(cls));
}

int main() {
    printf("Testing libobjc_additions...\n");

    // Test 1: __class_setCustomDeallocInitiation
    __class_setCustomDeallocInitiation(objc_getClass("NSObject"), NULL);
    printf("Test 1 passed: __class_setCustomDeallocInitiation called\n");

    // Test 2: _objc_claimAutoreleasedReturnValue
    id obj = [[objc_getClass("NSObject") alloc] init];
    id obj2 = _objc_claimAutoreleasedReturnValue(obj);
    assert(obj2 == obj);
    printf("Test 2 passed: _objc_claimAutoreleasedReturnValue returned correctly\n");

    // Test 3: _objc_enumerateClasses
    _objc_enumerateClasses(dummy_class_enum, NULL);
    printf("Test 3 passed: _objc_enumerateClasses finished\n");

    return 0;
}
