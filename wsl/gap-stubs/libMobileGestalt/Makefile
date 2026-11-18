CC=clang
CFLAGS=-shared -fPIC

all: libMobileGestalt_additions.so

libMobileGestalt_additions.so: libMobileGestalt_additions.c
	$(CC) $(CFLAGS) -o $@ $^

clean:
	rm -f libMobileGestalt_additions.so
