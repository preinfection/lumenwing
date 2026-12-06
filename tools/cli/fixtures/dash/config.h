/* config.h for dash 0.5.12 on macOS arm64, written by hand (dash's configure needs a shell, which is what is being built).
   Differences from a Linux configure run: no mempcpy, strchrnul or glibc st_mtim on Darwin, and Mach-O has no alias attribute;
   dash's system.h supplies its own versions of the missing functions. */
#define HAVE_ALLOCA_H 1
#define HAVE_BSEARCH 1
#define HAVE_DECL_ISBLANK 1
#define HAVE_FACCESSAT 1
#define HAVE_FNMATCH 1
#define HAVE_GETPWNAM 1
#define HAVE_GETRLIMIT 1
#define HAVE_INTTYPES_H 1
#define HAVE_ISALPHA 1
#define HAVE_KILLPG 1
#define HAVE_PATHS_H 1
#define HAVE_SIGSETMASK 1
#define HAVE_STDINT_H 1
#define HAVE_STDIO_H 1
#define HAVE_STDLIB_H 1
#define HAVE_STPCPY 1
#define HAVE_STRINGS_H 1
#define HAVE_STRING_H 1
#define HAVE_STRSIGNAL 1
#define HAVE_STRTOD 1
#define HAVE_STRTOIMAX 1
#define HAVE_STRTOUMAX 1
#define HAVE_SYSCONF 1
#define HAVE_SYS_STAT_H 1
#define HAVE_SYS_TYPES_H 1
#define HAVE_UNISTD_H 1
#define HAVE_WCHAR_H 1
#define PACKAGE "dash"
#define PACKAGE_BUGREPORT ""
#define PACKAGE_NAME "dash"
#define PACKAGE_STRING "dash 0.5.12"
#define PACKAGE_TARNAME "dash"
#define PACKAGE_URL ""
#define PACKAGE_VERSION "0.5.12"
#define SIZEOF_INTMAX_T 8
#define SIZEOF_LONG_LONG_INT 8
#define SMALL 1
#define STDC_HEADERS 1
#define _DARWIN_C_SOURCE 1
/* What configure.ac defines when the 64-bit names are absent, as on Darwin (whose stat is already 64-bit). */
#define stat64 stat
#define fstat64 fstat
#define lstat64 lstat
#define open64 open
#define dirent64 dirent
#define readdir64 readdir
