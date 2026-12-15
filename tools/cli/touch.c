/* Minimal ARM64 Darwin touch -c for the Xcode bundle build phase.
 * Use guest utimes on existing paths. Missing paths stay missing. */
static long update(const char *path) {
    register const char *arg0 __asm__("x0") = path;
    register long arg1 __asm__("x1") = 0;
    register long number __asm__("x16") = 138;
    __asm__ volatile("svc #0x80" : "+r"(arg0), "+r"(arg1), "+r"(number) : : "memory", "cc");
    return (long)arg0;
}

int main(int argc, char **argv) {
    if (argc < 3 || argv[1][0] != '-' || argv[1][1] != 'c' || argv[1][2]) return 64;
    int failed = 0;
    for (int i = 2; i < argc; ++i) {
        if (argv[i][0] == '-') return 64;
        long error = update(argv[i]);
        if (error && error != 2) failed = 1;
    }
    return failed;
}
