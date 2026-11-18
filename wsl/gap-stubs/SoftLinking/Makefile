CC=clang
CFLAGS=-shared -fPIC

all: SoftLinking_additions.so

SoftLinking_additions.so: SoftLinking_additions.c
	$(CC) $(CFLAGS) -o $@ $^

clean:
	rm -f SoftLinking_additions.so
