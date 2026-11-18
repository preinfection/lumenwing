CC=gcc
CFLAGS=-shared -fPIC -fobjc-runtime=gnustep -I/usr/include

all: libobjc_additions.so

libobjc_additions.so: libobjc_additions.m
	$(CC) $(CFLAGS) -o $@ $^

clean:
	rm -f libobjc_additions.so
