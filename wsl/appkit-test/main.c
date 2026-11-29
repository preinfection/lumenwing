// Minimal AppKit window test in plain C via the Objective-C runtime (no SDK
// headers needed). Loads AppKit at run time, opens one titled window with a
// label, and logs progress to stderr. Used to test Darling's window support.
#include <stdio.h>
#include <dlfcn.h>
#include <objc/runtime.h>
#include <objc/message.h>

typedef struct { double x, y, w, h; } Rect;
typedef id (*msg_id)(id, SEL);
typedef id (*msg_id_id)(id, SEL, id);
typedef id (*msg_id_l)(id, SEL, long);
typedef id (*msg_id_b)(id, SEL, signed char);
typedef id (*msg_id_d)(id, SEL, double);
typedef id (*msg_init_win)(id, SEL, Rect, unsigned long, unsigned long, signed char);
typedef id (*msg_init_rect)(id, SEL, Rect);
typedef id (*msg_str)(id, SEL, const char *);
typedef signed char (*msg_bool)(id, SEL);

#define CLS(n) ((id)objc_getClass(n))
#define SEL_(n) sel_registerName(n)

int main(void) {
  fprintf(stderr, "LUMENWING_APPKIT_START\n"); fflush(stderr);
  if (!dlopen("/System/Library/Frameworks/AppKit.framework/AppKit", RTLD_NOW)) {
    fprintf(stderr, "LUMENWING_APPKIT_NO_APPKIT %s\n", dlerror()); return 2;
  }
  fprintf(stderr, "LUMENWING_APPKIT_LOADED\n"); fflush(stderr);
  id pool = ((msg_id)objc_msgSend)(((msg_id)objc_msgSend)(CLS("NSAutoreleasePool"), SEL_("alloc")), SEL_("init"));
  id app = ((msg_id)objc_msgSend)(CLS("NSApplication"), SEL_("sharedApplication"));
  ((msg_id_l)objc_msgSend)(app, SEL_("setActivationPolicy:"), 0);
  fprintf(stderr, "LUMENWING_APPKIT_APP %p\n", (void *)app); fflush(stderr);

  Rect frame = { 200, 200, 480, 220 };
  id win = ((msg_init_win)objc_msgSend)(((msg_id)objc_msgSend)(CLS("NSWindow"), SEL_("alloc")),
      SEL_("initWithContentRect:styleMask:backing:defer:"), frame, 1 | 2 | 8, 2, 0);
  // Bright red background: shows whether window contents reach the screen at all.
  id red = ((msg_id)objc_msgSend)(CLS("NSColor"), SEL_("redColor"));
  ((msg_id_id)objc_msgSend)(win, SEL_("setBackgroundColor:"), red);
  id title = ((msg_str)objc_msgSend)(CLS("NSString"), SEL_("stringWithUTF8String:"), "macrun AppKit test");
  ((msg_id_id)objc_msgSend)(win, SEL_("setTitle:"), title);

  Rect lf = { 20, 90, 440, 40 };
  id label = ((msg_init_rect)objc_msgSend)(((msg_id)objc_msgSend)(CLS("NSTextField"), SEL_("alloc")), SEL_("initWithFrame:"), lf);
  id text = ((msg_str)objc_msgSend)(CLS("NSString"), SEL_("stringWithUTF8String:"), "Hello from a native Mac (AppKit) app on Windows");
  ((msg_id_id)objc_msgSend)(label, SEL_("setStringValue:"), text);
  ((msg_id_b)objc_msgSend)(label, SEL_("setBezeled:"), 0);
  ((msg_id_b)objc_msgSend)(label, SEL_("setDrawsBackground:"), 0);
  ((msg_id_b)objc_msgSend)(label, SEL_("setEditable:"), 0);
  id content = ((msg_id)objc_msgSend)(win, SEL_("contentView"));
  ((msg_id_id)objc_msgSend)(content, SEL_("addSubview:"), label);

  ((msg_id_id)objc_msgSend)(win, SEL_("makeKeyAndOrderFront:"), (id)0);
  ((msg_id_b)objc_msgSend)(app, SEL_("activateIgnoringOtherApps:"), 1);
  fprintf(stderr, "LUMENWING_APPKIT_WINDOW_SHOWN visible=%d\n", (int)((msg_bool)objc_msgSend)(win, SEL_("isVisible"))); fflush(stderr);

  ((msg_id)objc_msgSend)(app, SEL_("run"));
  (void)pool;
  return 0;
}
