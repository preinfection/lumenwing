#include <stdlib.h>
#include <stdio.h>  // for fprintf(stderr, "unimplemented")

#include <pthread.h>

#include <OpenGL/OpenGL.h>
#include <OpenGL/CGLInternal.h>
#include <CoreFoundation/CFDictionary.h>
#include <pthread.h>

// macrun: window contents are drawn through GLX instead of EGL. On WSLg, frames
// presented through EGL on X11 never reach the X server (windows stay black),
// while GLX presents correctly (verified by reading the window back). Cocotron
// already creates its X11 windows with a glXChooseVisual visual, so contexts are
// created from that same visual and always match the window.
// Minimal GLX declarations (opaque types), resolved through Darling's libGL bridge.
typedef unsigned long MRXID;
typedef void *MRGLXContext;
extern void *glXChooseVisual(void *dpy, int screen, int *attribList);
extern MRGLXContext glXCreateContext(void *dpy, void *vis, MRGLXContext share, int direct);
extern int glXMakeCurrent(void *dpy, MRXID drawable, MRGLXContext ctx);
extern void glXSwapBuffers(void *dpy, MRXID drawable);
extern void glXDestroyContext(void *dpy, MRGLXContext ctx);
extern void (*glXGetProcAddress(const unsigned char *name))(void);

// Same attributes Cocotron's X11Window uses for its windows.
static int glx_visual_attrs[] = { 4 /*GLX_RGBA*/, 5 /*GLX_DOUBLEBUFFER*/, 8 /*RED*/, 4, 9 /*GREEN*/, 4, 10 /*BLUE*/, 4, 12 /*DEPTH*/, 4, 0 };

static void *display;      // X Display* registered by the window server backend
static void *visual_info;  // XVisualInfo* for display

struct _CGLDisplay
{
    void *display;
    void *visual_info;
};

static CFMutableDictionaryRef g_displays;
static pthread_mutex_t g_displaysMutex = PTHREAD_MUTEX_INITIALIZER;

struct _CGLContextObj {
    GLuint retain_count;
    pthread_mutex_t lock;
    MRGLXContext glx_context;
    void *display;
    MRXID drawable;
    // GLX has no portable way to read the swap interval back; keep the last value.
    int swap_interval;
};

struct _CGLPixelFormatObj {
    GLuint retain_count;
    CGLPixelFormatAttribute *attributes;
};

static inline int attribute_has_argument(CGLPixelFormatAttribute attr) {
    switch (attr) {
    case kCGLPFAAuxBuffers:
    case kCGLPFAColorSize:
    case kCGLPFAAlphaSize:
    case kCGLPFADepthSize:
    case kCGLPFAStencilSize:
    case kCGLPFAAccumSize:
    case kCGLPFARendererID:
    case kCGLPFADisplayMask:
        return 1;
    default:
        return 0;
   }
}

__attribute__((constructor))
static void _CGLInitialize(void)
{
    g_displays = CFDictionaryCreateMutable(NULL, 0, NULL, NULL);
}

static int attributes_count(const CGLPixelFormatAttribute *attrs) {
    int result;
    for (result = 0; attrs[result] != 0; result++) {
        if (attribute_has_argument(attrs[result])) {
            result++;
        }
    }
    return result;
}

CGLError CGLRegisterNativeDisplay(void *native_display) {
    if (!native_display)
        return kCGLBadConnection;
    display = native_display;
    visual_info = glXChooseVisual(display, 0, glx_visual_attrs);
    if (!visual_info) {
        fprintf(stderr, "macrun CGL: glXChooseVisual failed\n");
        return kCGLBadConnection;
    }
    return kCGLNoError;
}

static struct _CGLDisplay* getCGLDisplay(CGSConnectionID cid)
{
    struct _CGLDisplay* rv;

    pthread_mutex_lock(&g_displaysMutex);
    rv = (struct _CGLDisplay*) CFDictionaryGetValue(g_displays, (const void*)(unsigned long) cid);
    pthread_mutex_unlock(&g_displaysMutex);

    if (!rv)
    {
        void *dpy = _CGSNativeDisplay(cid);
        if (!dpy)
            return NULL;

        rv = (struct _CGLDisplay*) malloc(sizeof(*rv));
        rv->display = dpy;
        rv->visual_info = (dpy == display && visual_info) ? visual_info : glXChooseVisual(dpy, 0, glx_visual_attrs);

        pthread_mutex_lock(&g_displaysMutex);
        CFDictionaryAddValue(g_displays, (const void*)(unsigned long) cid, rv);
        pthread_mutex_unlock(&g_displaysMutex);
    }

    return rv;
}

CGLError CGLSetSurface(CGLContextObj gl, CGSConnectionID cid, CGSWindowID wid, CGSSurfaceID sid)
{
    struct _CGLDisplay* disp = getCGLDisplay(cid);
    if (!disp)
        return kCGLBadConnection;

    MRXID window;
    if (sid)
        window = (MRXID) _CGSNativeWindowForSurfaceID(cid, wid, sid);
    else
        window = (MRXID) _CGSNativeWindowForID(cid, wid);

    if (!window)
        return kCGLBadWindow;

    // With GLX the X window itself is the drawable.
    gl->display = disp->display;
    gl->drawable = window;
    return kCGLNoError;
}

CGLWindowRef CGLGetWindow(void *native_window) {
    // The X window id doubles as the "window surface" handle.
    return (CGLWindowRef) native_window;
}

CGL_EXPORT void CGLDestroyWindow(CGLWindowRef window) {
    // Nothing to free: GLX draws into the X window directly.
}

CGL_EXPORT CGLError CGLContextMakeCurrentAndAttachToWindow(CGLContextObj context, CGLWindowRef window) {
    if (!context)
        return kCGLBadContext;
    context->drawable = (MRXID) window;
    return CGLSetCurrentContext(context);
}

static pthread_key_t current_context_key;

static void make_key() {
    pthread_key_create(&current_context_key, NULL);
}

static pthread_key_t get_current_context_key() {
    static pthread_once_t key_once = PTHREAD_ONCE_INIT;
    pthread_once(&key_once, make_key);
    return current_context_key;
}

CGLContextObj CGLGetCurrentContext(void) {
    pthread_key_t key = get_current_context_key();
    return pthread_getspecific(key);
}

CGLError CGLSetCurrentContext(CGLContextObj context) {
    pthread_key_t key = get_current_context_key();
    pthread_setspecific(key, context);

    if (context != NULL) {
        if (context->drawable) {
            if (!glXMakeCurrent(context->display, context->drawable, context->glx_context)) {
                fprintf(stderr, "macrun CGL: glXMakeCurrent failed\n");
                return kCGLBadDrawable;
            }
        }
        // No drawable yet: GLX can't bind a context without one; it is bound once a window is attached.
    } else if (display) {
        glXMakeCurrent(display, 0, NULL);
    }

    return kCGLNoError;
}

CGLError CGLSetFullScreen(CGLContextObj ctx) {
    printf("STUB: CGLSetFullScreen\n");

    return kCGLNoError;
}

CGLError CGLChoosePixelFormat(
    const CGLPixelFormatAttribute *attrs,
    CGLPixelFormatObj *result,
    GLint *number_of_screens
) {
    CGLPixelFormatObj format = malloc(sizeof(struct _CGLPixelFormatObj));
    int count = attributes_count(attrs);

    format->retain_count = 1;
    format->attributes = malloc(sizeof(CGLPixelFormatAttribute) * count);
    for (int i = 0; i < count; i++) {
        format->attributes[i] = attrs[i];
    }

    *result = format;
    *number_of_screens = 1;

    return kCGLNoError;
}

CGLError CGLClearDrawable(CGLContextObj ctx)
{
    printf("STUB: CGLClearDrawable\n");

    return kCGLNoError;
}

CGLError CGLDescribePixelFormat(
    CGLPixelFormatObj format,
    GLint sreen_num,
    CGLPixelFormatAttribute attr,
    GLint *value
) {
    for (int i = 0; format->attributes[i] != 0; i++) {
        int has_arg = attribute_has_argument(format->attributes[i]);

        if (format->attributes[i] == attr) {
            if (has_arg) {
                *value = format->attributes[i + 1];
            } else {
                *value = 1;
            }
            return kCGLNoError;
        }

        if (has_arg) {
            i++;
        }
    }

    *value = 0;
    return kCGLNoError;
}

CGLPixelFormatObj CGLRetainPixelFormat(CGLPixelFormatObj format) {
    if (format == NULL) {
        return NULL;
    }

    format->retain_count++;
    return format;
}

void CGLReleasePixelFormat(CGLPixelFormatObj format) {
    if (format == NULL) {
        return;
    }

    format->retain_count--;

    if (format->retain_count == 0) {
        free(format->attributes);
        free(format);
    }
}

CGLError CGLDestroyPixelFormat(CGLPixelFormatObj pixelFormat) {
    CGLReleasePixelFormat(pixelFormat);
    return kCGLNoError;
}

GLuint CGLGetPixelFormatRetainCount(CGLPixelFormatObj pixelFormat) {
    return pixelFormat->retain_count;
}

CGLError CGLCreateContext(CGLPixelFormatObj pixelFormat, CGLContextObj share, CGLContextObj *resultp) {
    if (!display || !visual_info) {
        fprintf(stderr, "macrun CGL: no display registered before CGLCreateContext\n");
        return kCGLBadConnection;
    }

    MRGLXContext glx_share = share != NULL ? share->glx_context : NULL;
    MRGLXContext glx_context = glXCreateContext(display, visual_info, glx_share, 1);

    if (!glx_context) {
        fprintf(stderr, "macrun CGL: glXCreateContext failed\n");
        return kCGLBadContext;
    }

    CGLContextObj context = malloc(sizeof(struct _CGLContextObj));

    context->retain_count = 1;
    pthread_mutex_init(&(context->lock), NULL);
    context->glx_context = glx_context;
    context->display = display;
    context->drawable = 0;
    context->swap_interval = 1;

    *resultp = context;

    return kCGLNoError;
}

CGLContextObj CGLRetainContext(CGLContextObj context) {
    if (context == NULL) {
        return NULL;
    }

    context->retain_count++;
    return context;
}

void CGLReleaseContext(CGLContextObj context) {
    if (context == NULL) {
        return;
    }

    context->retain_count--;

    if (context->retain_count != 0) {
        return;
    }

    if (CGLGetCurrentContext() == context) {
        CGLSetCurrentContext(NULL);
    }

    pthread_mutex_destroy(&(context->lock));

    glXDestroyContext(context->display, context->glx_context);

    free(context);
}

GLuint CGLGetContextRetainCount(CGLContextObj context) {
    if (context == NULL) {
        return 0;
    }

    return context->retain_count;
}

CGLError CGLDestroyContext(CGLContextObj context) {
    CGLReleaseContext(context);

    return kCGLNoError;
}

CGLError CGLLockContext(CGLContextObj context) {
    pthread_mutex_lock(&(context->lock));
    return kCGLNoError;
}

CGLError CGLUnlockContext(CGLContextObj context) {
    pthread_mutex_unlock(&(context->lock));
    return kCGLNoError;
}

CGLError CGLFlushDrawable(CGLContextObj context) {
    if (context && context->drawable)
        glXSwapBuffers(context->display, context->drawable);
    return kCGLNoError;
}

CGLError CGLSetParameter(CGLContextObj context, CGLContextParameter parameter, const GLint *value) {
    if (!value)
        return kCGLBadAddress;

    if (parameter == kCGLCPSwapInterval)
    {
        GLint v = *value;
        // GLX_EXT_swap_control when available; harmless when not.
        typedef void (*swap_ext_t)(void *, MRXID, int);
        swap_ext_t swap_ext = (swap_ext_t) glXGetProcAddress((const unsigned char *) "glXSwapIntervalEXT");
        if (swap_ext && context && context->drawable)
            swap_ext(context->display, context->drawable, v);
        context->swap_interval = v;
        return kCGLNoError;
    }
    fprintf(stderr, "CGLSetParameter unimplemented for parameter %d\n", parameter);
    return kCGLNoError;
}

CGLError CGLGetParameter(CGLContextObj context, CGLContextParameter parameter, GLint *value) {
    if (!value)
        return kCGLBadAddress;

    if (parameter == kCGLCPSwapInterval)
    {
        *value = context->swap_interval;
        return kCGLNoError;
    }
    fprintf(stderr, "CGLGetParameter unimplemented for parameter %d\n", parameter);
    return kCGLNoError;
}

CGLError CGLDescribeRenderer(CGLRendererInfoObj rend, long rend_num, CGLRendererProperty prop, long *value) {
    return kCGLNoError;
}

CGLError CGLQueryRendererInfo(unsigned long display_mask, CGLRendererInfoObj *rend, long *nrend) {
    return kCGLNoError;
}

CGLError CGLDestroyRendererInfo(CGLRendererInfoObj rend) {
    return kCGLNoError;
}