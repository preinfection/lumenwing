CC := clang
OBJC_HEADER := $(shell find /usr/lib/gcc -name Object.h 2>/dev/null | sort -V | tail -n 1)
OBJC_INC := $(abspath $(dir $(OBJC_HEADER))/..)
OBJC_LIBDIR := $(abspath $(OBJC_INC)/..)

CFLAGS := -O2 -Wall -Wextra -Werror -Wno-objc-root-class -fPIC \
          -x objective-c -fobjc-runtime=gcc -fdollars-in-identifiers \
          -idirafter $(OBJC_INC)
LDFLAGS_SHARED := -shared -L$(OBJC_LIBDIR) -lobjc -lm -ldl -lpthread
LDFLAGS_TEST := -L. -Wl,-rpath,'$$ORIGIN' -L$(OBJC_LIBDIR) -lobjc -lm -ldl -lpthread

SHARED_SO := libAVFoundation_additions.so
LIB_DYLIB := libAVFoundation_additions.dylib

.PHONY: all test check clean

all: $(SHARED_SO) $(LIB_DYLIB) test_additions

$(SHARED_SO): additions.c AVFoundation_additions.h
	$(CC) $(CFLAGS) -c additions.c -o additions.o
	printf 'extern void _avf_post_objc_init(void);\n__attribute__((constructor)) static void _avf_ctor(void) { _avf_post_objc_init(); }\n' | $(CC) -O2 -fPIC -x c -c - -o avf_ctor.o
	$(CC) additions.o avf_ctor.o $(LDFLAGS_SHARED) -o $@
	rm -f additions.o avf_ctor.o

$(LIB_DYLIB): $(SHARED_SO)
	cp -f $(SHARED_SO) $@

test_additions: test_additions.c AVFoundation_additions.h $(SHARED_SO)
	$(CC) $(CFLAGS) test_additions.c -x none ./$(SHARED_SO) $(LDFLAGS_TEST) -o $@

test check: all
	./test_additions

clean:
	rm -f *.o $(SHARED_SO) $(LIB_DYLIB) test_additions
