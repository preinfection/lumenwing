CC := clang
COMMON_WARN := -O2 -Wall -Wextra -Werror=implicit-function-declaration -fdollars-in-identifiers
CFLAGS := $(COMMON_WARN) -std=gnu11 -fPIC -fvisibility=default -I.
LDFLAGS_SHARED := -shared -lm -lpthread -ldl
LDFLAGS_TEST := -L. -Wl,-rpath,'$$ORIGIN' -lm -lpthread -ldl

SRCS := $(wildcard additions.c cg_*.c)
OBJS := $(SRCS:.c=.o)

SHARED_SO := CoreGraphics_additions.so
LIB_SO := libCoreGraphics_additions.so
LIB_DYLIB := libCoreGraphics_additions.dylib
TEST_BIN := test_additions

.PHONY: all test check clean

all: $(SHARED_SO) $(LIB_SO) $(LIB_DYLIB) $(TEST_BIN)

%.o: %.c CoreGraphics_additions.h cg_internal.h
	$(CC) $(CFLAGS) -c $< -o $@

$(SHARED_SO): $(OBJS)
	$(CC) $(OBJS) $(LDFLAGS_SHARED) -o $@

$(LIB_SO): $(SHARED_SO)
	cp -f $(SHARED_SO) $@

$(LIB_DYLIB): $(SHARED_SO)
	cp -f $(SHARED_SO) $@

$(TEST_BIN): test_additions.c CoreGraphics_additions.h cg_expected_symbols.inc $(SHARED_SO)
	$(CC) $(CFLAGS) test_additions.c ./$(SHARED_SO) $(LDFLAGS_TEST) -o $@

test check: all
	./$(TEST_BIN)

clean:
	rm -f $(OBJS) $(SHARED_SO) $(LIB_SO) $(LIB_DYLIB) $(TEST_BIN)
