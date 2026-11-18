# Makefile for wsl/gap-stubs/Network
#
# Builds both:
#   1. Host x86-64 shared library (`build/Network_additions.so`) + `build/test_additions`
#   2. Apple Silicon ARM64 Mach-O (`build/Network.framework/Versions/A/Network`)

CC       := clang
MACHO_CC := $(shell command -v clang-15 2>/dev/null || command -v clang-18 2>/dev/null || echo clang)

BUILD_DIR  := build
HOST_SO    := $(BUILD_DIR)/Network_additions.so
HOST_TEST  := $(BUILD_DIR)/test_additions
MACHO_DIR  := $(BUILD_DIR)/Network.framework/Versions/A
MACHO_LIB  := $(MACHO_DIR)/Network

COMMON_WARN  := -O2 -Wall -Wextra -Wno-unused-parameter -fdollars-in-identifiers -I.
HOST_CFLAGS  := $(COMMON_WARN) -fPIC -fvisibility=default
HOST_LDFLAGS := -lpthread -ldl

MACHO_CFLAGS := -target arm64-apple-macos11 $(COMMON_WARN) \
	-DNW_STANDALONE_MACHO -ffreestanding -nostdlib -fno-builtin \
	-fno-stack-protector -fvisibility=default -fuse-ld=lld

TEST_SRC := $(wildcard test_additions.c)

.PHONY: all lib host macho test clean

all: lib $(if $(TEST_SRC),$(HOST_TEST))

lib: $(HOST_SO) $(MACHO_LIB)

host: $(HOST_SO) $(if $(TEST_SRC),$(HOST_TEST))

$(HOST_SO): additions.c network_additions.h
	@mkdir -p $(BUILD_DIR)
	$(CC) $(HOST_CFLAGS) -shared additions.c -o $@ $(HOST_LDFLAGS)

$(HOST_TEST): test_additions.c $(HOST_SO)
	$(CC) $(HOST_CFLAGS) test_additions.c -L$(BUILD_DIR) -l:Network_additions.so \
		-Wl,-rpath,'$$ORIGIN' -o $@ $(HOST_LDFLAGS)

macho: $(MACHO_LIB)

$(MACHO_LIB): additions.c network_additions.h
	@mkdir -p $(MACHO_DIR)
	$(MACHO_CC) $(MACHO_CFLAGS) -dynamiclib \
		-Wl,-install_name,/System/Library/Frameworks/Network.framework/Versions/A/Network \
		additions.c -o $@

test: host macho
	./$(HOST_TEST)

clean:
	rm -rf $(BUILD_DIR)
