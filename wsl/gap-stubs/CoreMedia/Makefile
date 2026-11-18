CC := $(shell command -v clang-18 2>/dev/null || command -v clang 2>/dev/null || echo gcc)
CFLAGS := -O2 -Wall -Wextra -Werror -std=gnu11 -fPIC -fvisibility=default -fdollars-in-identifiers -I.
LDFLAGS_SHARED := -shared -lm -lpthread -ldl
LDFLAGS_TEST := -L. -Wl,-rpath,'$$ORIGIN' -lm -lpthread -ldl

SRCS := $(wildcard additions.c cm_*.c)
OBJS := $(SRCS:.c=.o)

SHARED_SO := libCoreMedia_additions.so
ALT_SO := CoreMedia_additions.so
LIB_DYLIB := libCoreMedia_additions.dylib
TEST_BIN := test_additions

.PHONY: all test check clean

all: $(SHARED_SO) $(ALT_SO) $(LIB_DYLIB) $(TEST_BIN)

%.o: %.c CoreMedia_additions.h cm_internal.h
	$(CC) $(CFLAGS) -c $< -o $@

$(SHARED_SO): $(OBJS)
	$(CC) $(OBJS) $(LDFLAGS_SHARED) -o $@

$(ALT_SO): $(SHARED_SO)
	cp -f $(SHARED_SO) $@

$(LIB_DYLIB): $(SHARED_SO)
	cp -f $(SHARED_SO) $@

$(TEST_BIN): test_additions.c CoreMedia_additions.h cm_expected_symbols.inc $(SHARED_SO)
	$(CC) $(CFLAGS) test_additions.c ./$(SHARED_SO) $(LDFLAGS_TEST) -o $@

test check: all
	./$(TEST_BIN)

clean:
	rm -f $(OBJS) $(SHARED_SO) $(ALT_SO) $(LIB_DYLIB) $(TEST_BIN)
