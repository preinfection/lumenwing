#include <stdio.h>

// Declare the force load symbol
extern void __swift_FORCE_LOAD_$_swift_Builtin_float();

int main() {
    printf("Testing libswiftDarwin additions...\n");
    __swift_FORCE_LOAD_$_swift_Builtin_float();
    printf("Successfully called __swift_FORCE_LOAD_$_swift_Builtin_float\n");
    return 0;
}
