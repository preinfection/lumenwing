/*
 * macrun: CFFileDescriptor for Darling's CoreFoundation.
 *
 * Original implementation of the public API in CFFileDescriptor.h, built on
 * libdispatch read/write sources. Included at the end of CFMachPort.c so it
 * shares CF's internal runtime helpers without changing the build lists.
 *
 * Semantics follow Apple's documentation: callbacks are one-shot (a fired
 * callback type is disabled until CFFileDescriptorEnableCallBacks is called
 * again) and are delivered on the run loop(s) the source is added to.
 */
#include <CoreFoundation/CFFileDescriptor.h>
#include <dispatch/dispatch.h>
#include <pthread.h>
#include <unistd.h>
#include <stdlib.h>

typedef struct {
	int fd;
	Boolean closeOnInvalidate;
	int remaining; /* dispatch sources not yet cancelled */
	pthread_mutex_t lock;
} __CFFDCloser;

struct __CFFileDescriptor {
	CFRuntimeBase _base;
	pthread_mutex_t _lock;
	int _fd;
	Boolean _valid;
	Boolean _closeOnInvalidate;
	CFFileDescriptorCallBack _callout;
	CFFileDescriptorContext _context;
	CFOptionFlags _enabled;     /* armed callback types */
	CFOptionFlags _fired;       /* types waiting to be delivered */
	dispatch_queue_t _queue;
	dispatch_source_t _read, _write;
	Boolean _readRunning, _writeRunning;
	__CFFDCloser* _closer;
	CFRunLoopSourceRef _source;
	CFMutableArrayRef _runLoops;
};

static CFTypeID __kCFFileDescriptorTypeID = _kCFRuntimeNotATypeID;

static void __CFFileDescriptorDeallocate(CFTypeRef cf);
static CFStringRef __CFFileDescriptorCopyDescription(CFTypeRef cf);

static const CFRuntimeClass __CFFileDescriptorClass = {
	0,
	"CFFileDescriptor",
	NULL,      // init
	NULL,      // copy
	__CFFileDescriptorDeallocate,
	NULL,      // equal (identity)
	NULL,      // hash
	NULL,      //
	__CFFileDescriptorCopyDescription
};

CFTypeID CFFileDescriptorGetTypeID(void) {
	static dispatch_once_t initOnce;
	dispatch_once(&initOnce, ^{ __kCFFileDescriptorTypeID = _CFRuntimeRegisterClass(&__CFFileDescriptorClass); });
	return __kCFFileDescriptorTypeID;
}

static void __CFFDCloserRelease(__CFFDCloser* c) {
	pthread_mutex_lock(&c->lock);
	int left = --c->remaining;
	pthread_mutex_unlock(&c->lock);
	if (left == 0) {
		if (c->closeOnInvalidate && c->fd >= 0)
			close(c->fd);
		pthread_mutex_destroy(&c->lock);
		free(c);
	}
}

/* Wake every run loop the source is scheduled on. Caller holds _lock. */
static void __CFFileDescriptorSignal(CFFileDescriptorRef f) {
	if (!f->_source)
		return;
	CFRunLoopSourceSignal(f->_source);
	if (f->_runLoops) {
		CFIndex n = CFArrayGetCount(f->_runLoops);
		for (CFIndex i = 0; i < n; i++)
			CFRunLoopWakeUp((CFRunLoopRef) CFArrayGetValueAtIndex(f->_runLoops, i));
	}
}

/* Runs on f->_queue when the descriptor becomes readable/writable. */
static void __CFFileDescriptorFire(CFFileDescriptorRef f, CFOptionFlags type) {
	pthread_mutex_lock(&f->_lock);
	if (f->_valid && (f->_enabled & type)) {
		f->_enabled &= ~type;
		f->_fired |= type;
		if (type == kCFFileDescriptorReadCallBack && f->_readRunning) {
			dispatch_suspend(f->_read);
			f->_readRunning = false;
		}
		if (type == kCFFileDescriptorWriteCallBack && f->_writeRunning) {
			dispatch_suspend(f->_write);
			f->_writeRunning = false;
		}
		__CFFileDescriptorSignal(f);
	}
	pthread_mutex_unlock(&f->_lock);
}

CFFileDescriptorRef CFFileDescriptorCreate(CFAllocatorRef allocator, CFFileDescriptorNativeDescriptor fd,
	Boolean closeOnInvalidate, CFFileDescriptorCallBack callout, const CFFileDescriptorContext* context) {
	if (fd < 0)
		return NULL;
	CFIndex extra = sizeof(struct __CFFileDescriptor) - sizeof(CFRuntimeBase);
	struct __CFFileDescriptor* f = (struct __CFFileDescriptor*) _CFRuntimeCreateInstance(allocator, CFFileDescriptorGetTypeID(), extra, NULL);
	if (!f)
		return NULL;

	pthread_mutex_init(&f->_lock, NULL);
	f->_fd = fd;
	f->_valid = true;
	f->_closeOnInvalidate = closeOnInvalidate;
	f->_callout = callout;
	if (context) {
		f->_context = *context;
		if (context->retain && context->info)
			f->_context.info = context->retain(context->info);
	}

	f->_closer = (__CFFDCloser*) calloc(1, sizeof(__CFFDCloser));
	f->_closer->fd = fd;
	f->_closer->closeOnInvalidate = closeOnInvalidate;
	f->_closer->remaining = 2;
	pthread_mutex_init(&f->_closer->lock, NULL);

	f->_queue = dispatch_queue_create("com.apple.CFFileDescriptor", DISPATCH_QUEUE_SERIAL);
	f->_read = dispatch_source_create(DISPATCH_SOURCE_TYPE_READ, fd, 0, f->_queue);
	f->_write = dispatch_source_create(DISPATCH_SOURCE_TYPE_WRITE, fd, 0, f->_queue);

	CFFileDescriptorRef ref = f;
	__CFFDCloser* closer = f->_closer;
	dispatch_source_set_event_handler(f->_read, ^{ __CFFileDescriptorFire(ref, kCFFileDescriptorReadCallBack); });
	dispatch_source_set_event_handler(f->_write, ^{ __CFFileDescriptorFire(ref, kCFFileDescriptorWriteCallBack); });
	dispatch_source_set_cancel_handler(f->_read, ^{ __CFFDCloserRelease(closer); });
	dispatch_source_set_cancel_handler(f->_write, ^{ __CFFDCloserRelease(closer); });
	/* sources start suspended; they are resumed while their callback is armed */
	return f;
}

CFFileDescriptorNativeDescriptor CFFileDescriptorGetNativeDescriptor(CFFileDescriptorRef f) {
	return f ? f->_fd : -1;
}

void CFFileDescriptorGetContext(CFFileDescriptorRef f, CFFileDescriptorContext* context) {
	if (f && context)
		*context = f->_context;
}

void CFFileDescriptorEnableCallBacks(CFFileDescriptorRef f, CFOptionFlags callBackTypes) {
	if (!f)
		return;
	pthread_mutex_lock(&f->_lock);
	if (f->_valid) {
		f->_enabled |= callBackTypes & (kCFFileDescriptorReadCallBack | kCFFileDescriptorWriteCallBack);
		if ((f->_enabled & kCFFileDescriptorReadCallBack) && !f->_readRunning) {
			f->_readRunning = true;
			dispatch_resume(f->_read);
		}
		if ((f->_enabled & kCFFileDescriptorWriteCallBack) && !f->_writeRunning) {
			f->_writeRunning = true;
			dispatch_resume(f->_write);
		}
	}
	pthread_mutex_unlock(&f->_lock);
}

void CFFileDescriptorDisableCallBacks(CFFileDescriptorRef f, CFOptionFlags callBackTypes) {
	if (!f)
		return;
	pthread_mutex_lock(&f->_lock);
	f->_enabled &= ~callBackTypes;
	if (!(f->_enabled & kCFFileDescriptorReadCallBack) && f->_readRunning) {
		f->_readRunning = false;
		dispatch_suspend(f->_read);
	}
	if (!(f->_enabled & kCFFileDescriptorWriteCallBack) && f->_writeRunning) {
		f->_writeRunning = false;
		dispatch_suspend(f->_write);
	}
	pthread_mutex_unlock(&f->_lock);
}

Boolean CFFileDescriptorIsValid(CFFileDescriptorRef f) {
	if (!f)
		return false;
	pthread_mutex_lock(&f->_lock);
	Boolean v = f->_valid;
	pthread_mutex_unlock(&f->_lock);
	return v;
}

void CFFileDescriptorInvalidate(CFFileDescriptorRef f) {
	if (!f)
		return;
	CFRetain(f);
	pthread_mutex_lock(&f->_lock);
	if (!f->_valid) {
		pthread_mutex_unlock(&f->_lock);
		CFRelease(f);
		return;
	}
	f->_valid = false;
	f->_enabled = 0;
	f->_fired = 0;
	dispatch_source_t rd = f->_read, wr = f->_write;
	f->_read = f->_write = NULL;
	dispatch_source_cancel(rd);
	dispatch_source_cancel(wr);
	/* a suspended source must be resumed before release, and so its
	   cancel handler (which may close the fd) can run */
	if (!f->_readRunning) dispatch_resume(rd);
	if (!f->_writeRunning) dispatch_resume(wr);
	f->_readRunning = f->_writeRunning = false;
	CFRunLoopSourceRef src = f->_source;
	f->_source = NULL;
	CFMutableArrayRef loops = f->_runLoops;
	f->_runLoops = NULL;
	void* info = f->_context.info;
	void (*release)(void*) = f->_context.release;
	f->_context.info = NULL;
	pthread_mutex_unlock(&f->_lock);

	/* wait out an event handler that may already be running */
	dispatch_sync(f->_queue, ^{});
	dispatch_release(rd);
	dispatch_release(wr);

	if (src) {
		CFRunLoopSourceInvalidate(src);
		CFRelease(src);
	}
	if (loops)
		CFRelease(loops);
	if (release && info)
		release(info);
	CFRelease(f);
}

static void __CFFileDescriptorDeallocate(CFTypeRef cf) {
	struct __CFFileDescriptor* f = (struct __CFFileDescriptor*) cf;
	if (f->_valid) {
		/* inline invalidate without retain/release of f itself */
		f->_valid = false;
		dispatch_source_cancel(f->_read);
		dispatch_source_cancel(f->_write);
		if (!f->_readRunning) dispatch_resume(f->_read);
		if (!f->_writeRunning) dispatch_resume(f->_write);
		dispatch_sync(f->_queue, ^{});
		dispatch_release(f->_read);
		dispatch_release(f->_write);
		if (f->_source) {
			CFRunLoopSourceInvalidate(f->_source);
			CFRelease(f->_source);
		}
		if (f->_runLoops)
			CFRelease(f->_runLoops);
		if (f->_context.release && f->_context.info)
			f->_context.release(f->_context.info);
	}
	dispatch_release(f->_queue);
	pthread_mutex_destroy(&f->_lock);
}

static CFStringRef __CFFileDescriptorCopyDescription(CFTypeRef cf) {
	CFFileDescriptorRef f = (CFFileDescriptorRef) cf;
	return CFStringCreateWithFormat(CFGetAllocator(f), NULL, CFSTR("<CFFileDescriptor %p [%p]>{valid = %s, fd = %d}"),
		cf, CFGetAllocator(f), f->_valid ? "Yes" : "No", f->_fd);
}

/* run loop source callbacks (version 0) */

static void __CFFDSchedule(void* info, CFRunLoopRef rl, CFStringRef mode) {
	CFFileDescriptorRef f = (CFFileDescriptorRef) info;
	pthread_mutex_lock(&f->_lock);
	if (f->_valid) {
		if (!f->_runLoops)
			f->_runLoops = CFArrayCreateMutable(kCFAllocatorSystemDefault, 0, &kCFTypeArrayCallBacks);
		if (!CFArrayContainsValue(f->_runLoops, CFRangeMake(0, CFArrayGetCount(f->_runLoops)), rl))
			CFArrayAppendValue(f->_runLoops, rl);
		if (f->_fired)
			__CFFileDescriptorSignal(f);
	}
	pthread_mutex_unlock(&f->_lock);
}

static void __CFFDCancel(void* info, CFRunLoopRef rl, CFStringRef mode) {
	CFFileDescriptorRef f = (CFFileDescriptorRef) info;
	pthread_mutex_lock(&f->_lock);
	if (f->_runLoops) {
		CFIndex idx = CFArrayGetFirstIndexOfValue(f->_runLoops, CFRangeMake(0, CFArrayGetCount(f->_runLoops)), rl);
		if (idx >= 0)
			CFArrayRemoveValueAtIndex(f->_runLoops, idx);
	}
	pthread_mutex_unlock(&f->_lock);
}

static void __CFFDPerform(void* info) {
	CFFileDescriptorRef f = (CFFileDescriptorRef) info;
	CFRetain(f);
	pthread_mutex_lock(&f->_lock);
	CFOptionFlags fired = f->_valid ? f->_fired : 0;
	f->_fired = 0;
	CFFileDescriptorCallBack callout = f->_callout;
	void* ctxInfo = f->_context.info;
	pthread_mutex_unlock(&f->_lock);
	if (fired && callout)
		callout(f, fired, ctxInfo);
	CFRelease(f);
}

CFRunLoopSourceRef CFFileDescriptorCreateRunLoopSource(CFAllocatorRef allocator, CFFileDescriptorRef f, CFIndex order) {
	if (!f)
		return NULL;
	pthread_mutex_lock(&f->_lock);
	if (!f->_valid) {
		pthread_mutex_unlock(&f->_lock);
		return NULL;
	}
	if (!f->_source) {
		CFRunLoopSourceContext ctx = {
			0, (void*) f, NULL, NULL, NULL, NULL, NULL,
			__CFFDSchedule, __CFFDCancel, __CFFDPerform
		};
		f->_source = CFRunLoopSourceCreate(allocator, order, &ctx);
	}
	CFRunLoopSourceRef src = f->_source ? (CFRunLoopSourceRef) CFRetain(f->_source) : NULL;
	pthread_mutex_unlock(&f->_lock);
	return src;
}
