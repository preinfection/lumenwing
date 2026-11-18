#include <stdio.h>
#include <assert.h>
#include <stdbool.h>

void* MGCopyAnswer(const char *key);
bool MGGetBoolAnswer(const char *key);

int main() {
    printf("Testing libMobileGestalt_additions...\n");
    void* answer = MGCopyAnswer("HWModelStr");
    assert(answer != NULL);
    bool boolAnswer = MGGetBoolAnswer("HasInternalDiagnostics");
    assert(boolAnswer == true);
    printf("libMobileGestalt tests passed.\n");
    return 0;
}
