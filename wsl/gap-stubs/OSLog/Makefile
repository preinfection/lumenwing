CC=clang
CFLAGS=-shared -fPIC

all: OSLog_additions.so

OSLog_additions.so: OSLog_additions.c
	$(CC) $(CFLAGS) -o $@ $^

clean:
	rm -f OSLog_additions.so
