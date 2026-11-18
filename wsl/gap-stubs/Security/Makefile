# Makefile for Security stub
all: libSecurity_additions.so

libSecurity_additions.so: Security_stubs.c
	$(CC) -shared -fPIC -o $@ $^
