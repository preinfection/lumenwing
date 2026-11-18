/*
 * macrun crashlog: a tiny dylib for diagnosing Mac apps under Darling.
 * Inject with DYLD_INSERT_LIBRARIES=/path/crashlog.dylib. On a fatal signal it
 * prints the signal, the faulting address and a symbolized backtrace to stderr,
 * and logs uncaught Objective-C exceptions, then lets the process die as before.
 */
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
#include <execinfo.h>
#include <dlfcn.h>
#include <sys/ucontext.h>

/* the SDK headers label write() as write$UNIX2003, which Darling's libSystem
   doesn't export; bind the plain symbol */
extern ssize_t macrun_write(int, const void*, size_t) __asm("_write");
#define write macrun_write

static void report(int sig, siginfo_t* info, void* uctx)
{
	char line[256];
	int n = snprintf(line, sizeof line, "\n*** macrun crashlog: signal %d (%s) at address %p ***\n",
		sig, strsignal(sig), info ? info->si_addr : NULL);
	write(2, line, n);
#if defined(__x86_64__)
	if (uctx) {
		ucontext_t* uc = (ucontext_t*) uctx;
		void* pc = (void*) uc->uc_mcontext->__ss.__rip;
		n = snprintf(line, sizeof line, "registers rdi=%llx rsi=%llx rax=%llx r14=%llx\n",
			(unsigned long long)uc->uc_mcontext->__ss.__rdi,
			(unsigned long long)uc->uc_mcontext->__ss.__rsi,
			(unsigned long long)uc->uc_mcontext->__ss.__rax,
			(unsigned long long)uc->uc_mcontext->__ss.__r14);
		write(2, line, n);
		Dl_info di;
		if (dladdr(pc, &di) && di.dli_sname)
			n = snprintf(line, sizeof line, "faulting pc %p = %s + %ld (%s)\n", pc, di.dli_sname,
				(long) ((char*) pc - (char*) di.dli_saddr), di.dli_fname ? di.dli_fname : "?");
		else
			n = snprintf(line, sizeof line, "faulting pc %p (%s)\n", pc, di.dli_fname ? di.dli_fname : "?");
		write(2, line, n);
		/* walk the frame-pointer chain (backtrace() isn't reliable in a
		   signal handler under Darling) */
		void** fp = (void**) uc->uc_mcontext->__ss.__rbp;
		for (int i = 0; i < 40 && fp && ((unsigned long) fp & 7) == 0; i++) {
			void* ret = fp[1];
			if (!ret)
				break;
			if (dladdr(ret, &di) && di.dli_sname)
				n = snprintf(line, sizeof line, "  #%-2d %p %s + %ld (%s)\n", i, ret, di.dli_sname,
					(long) ((char*) ret - (char*) di.dli_saddr), di.dli_fname ? strrchr(di.dli_fname, '/') + 1 : "?");
			else
				n = snprintf(line, sizeof line, "  #%-2d %p (%s)\n", i, ret, dladdr(ret, &di) && di.dli_fname ? strrchr(di.dli_fname, '/') + 1 : "?");
			write(2, line, n);
			void** next = (void**) fp[0];
			if (next <= fp)
				break;
			fp = next;
		}
	}
#endif
	if (sig == SIGUSR1)
		return; /* a requested snapshot: keep running */
	signal(sig, SIG_DFL);
	raise(sig);
}

/* uncaught Objective-C exceptions, via the runtime's C API */
typedef void (*objc_uncaught_handler)(void* exception);
extern objc_uncaught_handler objc_setUncaughtExceptionHandler(objc_uncaught_handler) __attribute__((weak_import));
static objc_uncaught_handler previous;
static void on_exception(void* exc)
{
	const char* msg = "\n*** macrun crashlog: uncaught Objective-C exception ***\n";
	write(2, msg, strlen(msg));
	void* frames[64];
	int count = backtrace(frames, 64);
	backtrace_symbols_fd(frames, count, 2);
	if (previous)
		previous(exc);
}

__attribute__((constructor)) static void install(void)
{
	struct sigaction sa;
	memset(&sa, 0, sizeof sa);
	sa.sa_sigaction = report;
	sa.sa_flags = SA_SIGINFO | SA_ONSTACK;
	/* SIGUSR1 = "where are you?": print the backtrace and continue */
	int sigs[] = { SIGSEGV, SIGBUS, SIGILL, SIGFPE, SIGABRT, SIGTRAP, SIGSYS, SIGUSR1 };
	for (unsigned i = 0; i < sizeof sigs / sizeof sigs[0]; i++)
		sigaction(sigs[i], &sa, NULL);
	if (objc_setUncaughtExceptionHandler)
		previous = objc_setUncaughtExceptionHandler(on_exception);
	const char* hello = "macrun crashlog: armed\n";
	write(2, hello, strlen(hello));
}
