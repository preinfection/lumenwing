/*
 * macrun: symbolic (system-wide) hot key API for Darling's HIToolbox.
 * Included at the end of HIToolbox/src/constants.c.
 *
 * macOS keeps a table of system shortcuts (Spotlight, Mission Control...).
 * Darling has none, so the table is empty. Apps such as clipboard managers
 * push a "disable system hot keys" mode while recording a shortcut and pop it
 * afterwards; the mode stack is tracked so GetSymbolicHotKeyMode stays truthful.
 */
#include <CoreFoundation/CoreFoundation.h>
#include <pthread.h>
#include <stdlib.h>

typedef UInt32 macrun_OptionBits;

static pthread_mutex_t g_hkLock = PTHREAD_MUTEX_INITIALIZER;
static macrun_OptionBits g_hkMode = 0;

typedef struct macrun_hk_token {
	macrun_OptionBits previous;
} macrun_hk_token;

/* OSStatus CopySymbolicHotKeys(CFArrayRef *outHotKeyArray) */
SInt32 CopySymbolicHotKeys(CFArrayRef* outHotKeyArray)
{
	if (!outHotKeyArray)
		return -50; /* paramErr */
	*outHotKeyArray = CFArrayCreate(kCFAllocatorDefault, NULL, 0, &kCFTypeArrayCallBacks);
	return 0;
}

/* void *PushSymbolicHotKeyMode(OptionBits inOptions) */
void* PushSymbolicHotKeyMode(macrun_OptionBits inOptions)
{
	macrun_hk_token* t = (macrun_hk_token*) malloc(sizeof *t);
	if (!t)
		return NULL;
	pthread_mutex_lock(&g_hkLock);
	t->previous = g_hkMode;
	g_hkMode = inOptions;
	pthread_mutex_unlock(&g_hkLock);
	return t;
}

/* void PopSymbolicHotKeyMode(void *inToken) */
void PopSymbolicHotKeyMode(void* inToken)
{
	macrun_hk_token* t = (macrun_hk_token*) inToken;
	if (!t)
		return;
	pthread_mutex_lock(&g_hkLock);
	g_hkMode = t->previous;
	pthread_mutex_unlock(&g_hkLock);
	free(t);
}

/* OptionBits GetSymbolicHotKeyMode(void) */
macrun_OptionBits GetSymbolicHotKeyMode(void)
{
	pthread_mutex_lock(&g_hkLock);
	macrun_OptionBits m = g_hkMode;
	pthread_mutex_unlock(&g_hkLock);
	return m;
}
