# Ports Darling's OpenGL.framework (CGL) from EGL to GLX.
# Input: wsl/darling-OpenGL.c.orig  Output: wsl/darling-OpenGL-glx.c
# Why: on WSLg, frames presented through EGL on X11 never reach the X server
# (Mac windows stay black); GLX presents correctly. Cocotron already creates its
# X11 windows with a glXChooseVisual visual, so contexts use that same visual.
import re, pathlib

here = pathlib.Path(__file__).parent
src = (here / 'darling-OpenGL.c.orig').read_text(encoding='utf8')
NL = '\n'
BS = chr(92)

def between(s, start, end, new):
    i = s.index(start)
    j = s.index(end, i)
    return s[:i] + new + s[j:]

GLX_BLOCK = '''// macrun: window contents are drawn through GLX instead of EGL. On WSLg, frames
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

'''
src = between(src, '// Try to get the right (generic) type definitions.', 'struct _CGLPixelFormatObj {', GLX_BLOCK)

src = between(src, 'CGLError CGLRegisterNativeDisplay(void *native_display) {', 'static struct _CGLDisplay* getCGLDisplay(CGSConnectionID cid)', '''CGLError CGLRegisterNativeDisplay(void *native_display) {
    if (!native_display)
        return kCGLBadConnection;
    display = native_display;
    visual_info = glXChooseVisual(display, 0, glx_visual_attrs);
    if (!visual_info) {
        fprintf(stderr, "macrun CGL: glXChooseVisual failed" NEWLINE);
        return kCGLBadConnection;
    }
    return kCGLNoError;
}

''')

src = between(src, 'static struct _CGLDisplay* getCGLDisplay(CGSConnectionID cid)', 'CGLError CGLSetSurface(', '''static struct _CGLDisplay* getCGLDisplay(CGSConnectionID cid)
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

''')

src = between(src, 'CGLError CGLSetSurface(', 'static pthread_key_t current_context_key;', '''CGLError CGLSetSurface(CGLContextObj gl, CGSConnectionID cid, CGSWindowID wid, CGSSurfaceID sid)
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

''')

src = between(src, 'CGLError CGLSetCurrentContext(CGLContextObj context) {', 'CGLError CGLSetFullScreen(', '''CGLError CGLSetCurrentContext(CGLContextObj context) {
    pthread_key_t key = get_current_context_key();
    pthread_setspecific(key, context);

    if (context != NULL) {
        if (context->drawable) {
            if (!glXMakeCurrent(context->display, context->drawable, context->glx_context)) {
                fprintf(stderr, "macrun CGL: glXMakeCurrent failed" NEWLINE);
                return kCGLBadDrawable;
            }
        }
        // No drawable yet: GLX can't bind a context without one; it is bound once a window is attached.
    } else if (display) {
        glXMakeCurrent(display, 0, NULL);
    }

    return kCGLNoError;
}

''')

src = between(src, 'CGLError CGLCreateContext(CGLPixelFormatObj pixelFormat, CGLContextObj share, CGLContextObj *resultp) {', 'CGLContextObj CGLRetainContext(', '''CGLError CGLCreateContext(CGLPixelFormatObj pixelFormat, CGLContextObj share, CGLContextObj *resultp) {
    if (!display || !visual_info) {
        fprintf(stderr, "macrun CGL: no display registered before CGLCreateContext" NEWLINE);
        return kCGLBadConnection;
    }

    MRGLXContext glx_share = share != NULL ? share->glx_context : NULL;
    MRGLXContext glx_context = glXCreateContext(display, visual_info, glx_share, 1);

    if (!glx_context) {
        fprintf(stderr, "macrun CGL: glXCreateContext failed" NEWLINE);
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

''')

src = src.replace('    eglDestroyContext(display, context->egl_context);', '    glXDestroyContext(context->display, context->glx_context);')

src = between(src, 'CGLError CGLFlushDrawable(CGLContextObj context) {', 'CGLError CGLGetParameter(', '''CGLError CGLFlushDrawable(CGLContextObj context) {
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
    fprintf(stderr, "CGLSetParameter unimplemented for parameter %d" NEWLINE, parameter);
    return kCGLNoError;
}

''')

# "\n" inside C string literals, written without backslashes in this script.
src = src.replace('" NEWLINE', BS + 'n"')
# The original CGLGetParameter keeps its own "\n" literal; fine.
(here / 'darling-OpenGL-glx.c').write_text(src, encoding='utf8', newline=NL)
left = [l for l in src.splitlines() if re.search(r'\begl[A-Z]|EGL', l)]
print('remaining EGL references:', len(left))
for l in left[:8]:
    print('   ', l)
