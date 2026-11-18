CC=clang
CFLAGS=-shared -fPIC -Wall

all: libQuartzCore_additions.dylib test_additions

libQuartzCore_additions.dylib: additions.c
	$(CC) $(CFLAGS) -o $@ $^

test_additions: test_additions.c libQuartzCore_additions.dylib
	$(CC) -o $@ $< ./libQuartzCore_additions.dylib

clean:
	rm -f libQuartzCore_additions.dylib test_additions
