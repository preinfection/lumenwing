CC := gcc
CFLAGS := -O2 -Wall -Wextra -Werror -std=c11 -fPIC
LDFLAGS_SHARED := -shared -lz -llzma -ldl
LDFLAGS_TEST := -L. -Wl,-rpath,'$$ORIGIN' -lz -llzma -ldl

SHARED_SO := libAppleArchive_additions.so
LIB_DYLIB := libAppleArchive_additions.dylib

.PHONY: all test check clean

all: $(SHARED_SO) $(LIB_DYLIB) test_additions

$(SHARED_SO): additions.c AppleArchive_additions.h
	$(CC) $(CFLAGS) additions.c $(LDFLAGS_SHARED) -o $@

$(LIB_DYLIB): $(SHARED_SO)
	cp -f $(SHARED_SO) $@

test_additions: test_additions.c AppleArchive_additions.h $(SHARED_SO)
	$(CC) $(CFLAGS) test_additions.c ./$(SHARED_SO) $(LDFLAGS_TEST) -o $@

test check: all
	./test_additions

clean:
	rm -f *.o $(SHARED_SO) $(LIB_DYLIB) test_additions
