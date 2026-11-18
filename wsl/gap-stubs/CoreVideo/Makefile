CC := clang
CFLAGS := -O2 -Wall -Wextra -std=c11 -fPIC
LDFLAGS_SHARED := -shared -lm -lpthread
LDFLAGS_TEST := -L. -Wl,-rpath,'$$ORIGIN' -lm -lpthread

SHARED_SO := CoreVideo_additions.so
LIB_SO := libCoreVideo_additions.so
LIB_DYLIB := libCoreVideo_additions.dylib
OBJS := additions.o cv_pool_metal_displaylink.o

.PHONY: all test check clean

all: $(SHARED_SO) $(LIB_SO) $(LIB_DYLIB) test_additions

additions.o: additions.c CoreVideo_additions.h cv_internal.h
	$(CC) $(CFLAGS) -c additions.c -o $@

cv_pool_metal_displaylink.o: cv_pool_metal_displaylink.c CoreVideo_additions.h cv_internal.h
	$(CC) $(CFLAGS) -c cv_pool_metal_displaylink.c -o $@

$(SHARED_SO): $(OBJS)
	$(CC) $(OBJS) $(LDFLAGS_SHARED) -o $@

$(LIB_SO): $(SHARED_SO)
	cp -f $(SHARED_SO) $@

$(LIB_DYLIB): $(SHARED_SO)
	cp -f $(SHARED_SO) $@

test_additions: test_additions.c CoreVideo_additions.h $(SHARED_SO)
	$(CC) $(CFLAGS) test_additions.c ./$(SHARED_SO) $(LDFLAGS_TEST) -o $@

test check: all
	./test_additions

clean:
	rm -f $(OBJS) $(SHARED_SO) $(LIB_SO) $(LIB_DYLIB) test_additions
