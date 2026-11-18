CC := clang
OBJC_INC := $(shell dirname $$(find /usr/lib/gcc -name Object.h 2>/dev/null | head -n 1))
ifeq ($(OBJC_INC),)
OBJC_INC := /usr/lib/gcc/x86_64-linux-gnu/13/include
else
OBJC_INC := $(abspath $(OBJC_INC)/..)
endif
OBJC_LIBDIR := $(abspath $(OBJC_INC)/..)

COMMON_WARN := -O2 -Wall -Wextra -fdollars-in-identifiers
CFLAGS := $(COMMON_WARN) -std=c11 -fPIC
OBJCFLAGS := $(COMMON_WARN) -fPIC -fobjc-runtime=gcc -idirafter $(OBJC_INC)
LDFLAGS_SHARED := -shared -L$(OBJC_LIBDIR) -lobjc -lm -lpthread
LDFLAGS_TEST := -L. -L$(OBJC_LIBDIR) -Wl,-rpath,'$$ORIGIN' -lobjc -lm -lpthread

SHARED_SO := QuartzCore_additions.so
LIB_SO := libQuartzCore_additions.so
LIB_DYLIB := libQuartzCore_additions.dylib
OBJS := additions.o QuartzCore_objc.o

.PHONY: all test check clean

all: $(SHARED_SO) $(LIB_SO) $(LIB_DYLIB) test_additions

additions.o: additions.c QuartzCore_additions.h
	$(CC) $(CFLAGS) -c additions.c -o $@

QuartzCore_objc.o: QuartzCore_objc.m QuartzCore_objc.h QuartzCore_additions.h
	$(CC) $(OBJCFLAGS) -c QuartzCore_objc.m -o $@

$(SHARED_SO): $(OBJS)
	$(CC) $(OBJS) $(LDFLAGS_SHARED) -o $@

$(LIB_SO): $(SHARED_SO)
	cp -f $(SHARED_SO) $@

$(LIB_DYLIB): $(SHARED_SO)
	cp -f $(SHARED_SO) $@

test_additions: test_additions.c QuartzCore_additions.h QuartzCore_objc.h $(SHARED_SO)
	$(CC) -x objective-c $(OBJCFLAGS) test_additions.c -x none ./$(SHARED_SO) $(LDFLAGS_TEST) -o $@

test check: all
	./test_additions

clean:
	rm -f $(OBJS) $(SHARED_SO) $(LIB_SO) $(LIB_DYLIB) test_additions
