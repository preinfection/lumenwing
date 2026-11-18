// Reproduces Darling's window drawing setup on Linux, checking every step:
// Cocotron makes an X window with a glXChooseVisual visual; Darling's OpenGL.c
// then picks an EGL config with {R1,G1,B1}, binds desktop GL, creates a context
// and a window surface, and swaps. Prints the EGL error at each step.
//   repro [fixed]   ("fixed" = choose the EGL config that matches the window's visual + OpenGL bit)
#include <stdio.h>
#include <string.h>
#include <unistd.h>
#include <X11/Xlib.h>
#include <GL/glx.h>
#include <EGL/egl.h>
#include <GL/gl.h>

static const char *err(void) {
  static char b[32]; EGLint e = eglGetError();
  if (e == EGL_SUCCESS) return "ok";
  snprintf(b, sizeof b, "0x%04x", e); return b;
}

int main(int argc, char **argv) {
  int fixed = argc > 1 && !strcmp(argv[1], "fixed");
  Display *dpy = XOpenDisplay(NULL);
  if (!dpy) { printf("no X display\n"); return 1; }
  int screen = DefaultScreen(dpy);
  GLint att[] = { GLX_RGBA, GLX_DOUBLEBUFFER, GLX_RED_SIZE, 4, GLX_GREEN_SIZE, 4, GLX_BLUE_SIZE, 4, GLX_DEPTH_SIZE, 4, None };
  XVisualInfo *vi = glXChooseVisual(dpy, screen, att);
  printf("glXChooseVisual: %s visualid=0x%lx depth=%d\n", vi ? "ok" : "FAILED", vi ? vi->visualid : 0, vi ? vi->depth : 0);
  XSetWindowAttributes xa; memset(&xa, 0, sizeof xa);
  xa.colormap = XCreateColormap(dpy, RootWindow(dpy, screen), vi->visual, AllocNone);
  xa.border_pixel = 0;
  Window win = XCreateWindow(dpy, RootWindow(dpy, screen), 100, 100, 320, 200, 0, vi->depth, InputOutput, vi->visual, CWColormap | CWBorderPixel, &xa);
  XStoreName(dpy, win, fixed ? "egl repro (fixed)" : "egl repro (darling)");
  XMapWindow(dpy, win); XSync(dpy, False);

  if (argc > 1 && !strcmp(argv[1], "glx")) {
    // Control: the same window, drawn through GLX instead of EGL.
    GLXContext gc = glXCreateContext(dpy, vi, NULL, True);
    printf("glXCreateContext: %s\n", gc ? "ok" : "FAILED");
    glXMakeCurrent(dpy, win, gc);
    for (int i = 0; i < 40; i++) { glClearColor(1, 0, 0, 1); glClear(GL_COLOR_BUFFER_BIT); glXSwapBuffers(dpy, win); usleep(100000); }
    XImage *img = XGetImage(dpy, win, 160, 100, 1, 1, AllPlanes, ZPixmap);
    printf("PIXEL 0x%06lx %s\n", img ? (XGetPixel(img, 0, 0) & 0xffffff) : 0, img && (XGetPixel(img, 0, 0) & 0xffffff) == 0xff0000 ? "RED (works)" : "not red");
    return 0;
  }
  EGLDisplay ed = eglGetDisplay((EGLNativeDisplayType)dpy);
  EGLint maj, min; eglInitialize(ed, &maj, &min);
  printf("eglInitialize: %s (EGL %d.%d) vendor=%s\n", err(), maj, min, eglQueryString(ed, EGL_VENDOR));
  EGLConfig cfg; EGLint n = 0;
  if (!fixed) {
    EGLint attrs[] = { EGL_RED_SIZE, 1, EGL_GREEN_SIZE, 1, EGL_BLUE_SIZE, 1, EGL_NONE };
    eglChooseConfig(ed, attrs, &cfg, 1, &n);
  } else {
    EGLint attrs[] = { EGL_RED_SIZE, 1, EGL_GREEN_SIZE, 1, EGL_BLUE_SIZE, 1, EGL_SURFACE_TYPE, EGL_WINDOW_BIT, EGL_RENDERABLE_TYPE, EGL_OPENGL_BIT, EGL_NONE };
    EGLConfig all[256]; EGLint cnt = 0;
    eglChooseConfig(ed, attrs, all, 256, &cnt);
    n = 0;
    for (int i = 0; i < cnt; i++) { EGLint vid; eglGetConfigAttrib(ed, all[i], EGL_NATIVE_VISUAL_ID, &vid); if ((VisualID)vid == vi->visualid) { cfg = all[i]; n = 1; break; } }
    if (!n && cnt) { cfg = all[0]; n = 1; }
  }
  EGLint vid = 0, rt = 0, st = 0;
  if (n) { eglGetConfigAttrib(ed, cfg, EGL_NATIVE_VISUAL_ID, &vid); eglGetConfigAttrib(ed, cfg, EGL_RENDERABLE_TYPE, &rt); eglGetConfigAttrib(ed, cfg, EGL_SURFACE_TYPE, &st); }
  printf("eglChooseConfig: %s n=%d visual=0x%x renderable=0x%x (OpenGL bit %s) surface=0x%x (window bit %s)\n", err(), n, vid, rt, (rt & EGL_OPENGL_BIT) ? "yes" : "NO", st, (st & EGL_WINDOW_BIT) ? "yes" : "NO");
  eglBindAPI(EGL_OPENGL_API); printf("eglBindAPI(OpenGL): %s\n", err());
  EGLContext ctx = eglCreateContext(ed, cfg, EGL_NO_CONTEXT, NULL); printf("eglCreateContext: %s %s\n", ctx ? "ok" : "FAILED", err());
  EGLSurface surf = eglCreateWindowSurface(ed, cfg, (EGLNativeWindowType)win, NULL); printf("eglCreateWindowSurface: %s %s\n", surf ? "ok" : "FAILED", err());
  EGLBoolean mc = eglMakeCurrent(ed, surf, surf, ctx); printf("eglMakeCurrent: %s %s\n", mc ? "ok" : "FAILED", err());
  if (mc) {
    for (int i = 0; i < 40; i++) { glClearColor(1, 0, 0, 1); glClear(GL_COLOR_BUFFER_BIT); eglSwapBuffers(ed, surf); usleep(100000); }
    printf("drew red frames, swap: %s\n", err());
    // What the X server actually has in the window (red = frames arrive).
    XImage *img = XGetImage(dpy, win, 160, 100, 1, 1, AllPlanes, ZPixmap);
    printf("PIXEL 0x%06lx %s\n", img ? (XGetPixel(img, 0, 0) & 0xffffff) : 0, img && (XGetPixel(img, 0, 0) & 0xffffff) == 0xff0000 ? "RED (works)" : "not red");
  }
  sleep(1);
  return 0;
}
