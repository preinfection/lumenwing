# Makefile for wsl/gap-stubs/libSystem
#
# Builds both:
#   1. Host x86-64 shared library (`build/libSystem_additions.so`) + `build/test_additions`
#   2. Apple Silicon ARM64 Mach-O (`build/macho_root/usr/lib/libSystem.B.dylib` +
#      `build/macho_root/test_macho_arm64`) verified end-to-end under `macrun`.

CC       := clang
MACHO_CC := $(shell command -v clang-15 2>/dev/null || command -v clang-18 2>/dev/null || echo clang)

BUILD_DIR  := build
MACHO_ROOT := $(BUILD_DIR)/macho_root
MACHO_LIB  := $(MACHO_ROOT)/usr/lib/libSystem.B.dylib
MACHO_TEST := $(MACHO_ROOT)/test_macho_arm64

HOST_SO    := $(BUILD_DIR)/libSystem_additions.so
HOST_TEST  := $(BUILD_DIR)/test_additions

SRCS := \
	libsystem_pthread.c \
	libsystem_dispatch.c \
	libsystem_os.c \
	libsystem_mach.c \
	libsystem_xpc.c \
	libsystem_voucher.c \
	libsystem_networking.c

HOST_CFLAGS  := -O2 -Wall -Wextra -fPIC -fvisibility=default -I.
HOST_LDFLAGS := -lpthread -ldl

MACHO_CFLAGS := -target arm64-apple-macos11 -O2 -Wall -Wextra \
	-DSL_STANDALONE_MACHO -ffreestanding -nostdlib -fno-builtin \
	-fno-stack-protector -fuse-ld=lld -I.

.PHONY: all host macho test test-host test-macho clean

all: host macho

host: $(HOST_SO) $(HOST_TEST)

$(HOST_SO): $(SRCS) libsystem_stub.h
	@mkdir -p $(BUILD_DIR)
	$(CC) $(HOST_CFLAGS) -shared $(SRCS) -o $@ $(HOST_LDFLAGS)

$(HOST_TEST): test_additions.c $(HOST_SO)
	$(CC) $(HOST_CFLAGS) test_additions.c -L$(BUILD_DIR) -l:libSystem_additions.so \
		-Wl,-rpath,'$$ORIGIN' -o $@ $(HOST_LDFLAGS)

macho: $(MACHO_LIB) $(MACHO_TEST)

$(MACHO_LIB): $(SRCS) libsystem_stub.h
	@mkdir -p $(MACHO_ROOT)/usr/lib
	$(MACHO_CC) $(MACHO_CFLAGS) -dynamiclib \
		-Wl,-install_name,/usr/lib/libSystem.B.dylib \
		$(SRCS) -o $@

$(MACHO_TEST): test_additions.c $(MACHO_LIB)
	$(MACHO_CC) $(MACHO_CFLAGS) -Wl,-e,_main \
		test_additions.c $(MACHO_LIB) -o $@

test-host: host
	./$(HOST_TEST)

test-macho: macho
	python3 verify_macrun_macho.py

test: test-host test-macho

clean:
	rm -rf $(BUILD_DIR)
