#include <stdio.h>

// Force load symbol to pull in libswift_Builtin_float.dylib functionality
void __swift_FORCE_LOAD_$_swift_Builtin_float() {
    // This is a minimal stub to satisfy the linker. 
    // In a real environment, this would ensure the corresponding library is loaded.
    printf("libswiftDarwin: __swift_FORCE_LOAD_$_swift_Builtin_float called\n");
}
