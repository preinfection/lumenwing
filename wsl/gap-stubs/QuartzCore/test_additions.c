#include <stdio.h>

extern void _CAAtomGetString();
extern void _CABackingStoreCreate();

int main() {
    printf("Testing QuartzCore additions...\n");
    _CAAtomGetString();
    _CABackingStoreCreate();
    printf("Successfully called QuartzCore stubs\n");
    return 0;
}
