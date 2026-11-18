CC = clang
CFLAGS ?= -O2 -fPIC -Wall -Wextra -std=gnu11 -fdollars-in-identifiers -I.
LDFLAGS ?= -shared
LDLIBS ?= -lpthread -ldl -lm

SUBSYSTEM_SRCS := \
	swiftcore_concurrency.c \
	swiftcore_collections.c \
	swiftcore_string.c \
	swiftcore_swiftui.c \
	swiftcore_combine.c \
	swiftcore_foundation.c \
	swiftcore_testing.c \
	swiftcore_numerics.c

SUBSYSTEM_OBJS := $(SUBSYSTEM_SRCS:.c=.o)
TARGET := libswiftCore_additions.so
TEST_TARGET := test_additions

.PHONY: all test clean

all: $(TARGET) $(TEST_TARGET)

$(TARGET): $(SUBSYSTEM_OBJS)
	$(CC) $(LDFLAGS) -o $@ $^ $(LDLIBS)

%.o: %.c swiftcore_common.h
	$(CC) $(CFLAGS) -c $< -o $@

$(TEST_TARGET): test_additions.c $(TARGET) swiftcore_common.h
	$(CC) $(CFLAGS) -o $@ test_additions.c -L. -lswiftCore_additions -Wl,-rpath,'$$ORIGIN' $(LDLIBS)

test: $(TEST_TARGET)
	./$(TEST_TARGET)

clean:
	rm -f $(SUBSYSTEM_OBJS) $(TARGET) $(TEST_TARGET)
