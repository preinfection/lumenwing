CC=clang
CFLAGS=-shared -fPIC -Wall

all: libswiftDarwin_additions.dylib test_additions

libswiftDarwin_additions.dylib: additions.c
	$(CC) $(CFLAGS) -o $@ $^

test_additions: test_additions.c libswiftDarwin_additions.dylib
	$(CC) -o $@ $< ./libswiftDarwin_additions.dylib

clean:
	rm -f libswiftDarwin_additions.dylib test_additions
