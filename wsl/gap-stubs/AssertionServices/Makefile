CC ?= $(shell command -v clang-18 2>/dev/null || command -v clang-15 2>/dev/null || command -v clang 2>/dev/null || echo cc)
CFLAGS ?= -O2 -fPIC -Wall -Wextra -Werror -std=c11 -fdollars-in-identifiers -I.
LDFLAGS ?= -shared
LDLIBS ?= -ldl -lpthread

TARGET = libAssertionServices_additions.so
TEST_BIN = test_additions

.PHONY: all test clean

all: $(TARGET) $(TEST_BIN)

$(TARGET): additions.o
	$(CC) $(LDFLAGS) -o $@ $^ $(LDLIBS)

additions.o: additions.c assertion_additions.h
	$(CC) $(CFLAGS) -c $< -o $@

$(TEST_BIN): test_additions.o $(TARGET)
	$(CC) -o $@ test_additions.o -L. -lAssertionServices_additions -Wl,-rpath,'$$ORIGIN' $(LDLIBS)

test_additions.o: test_additions.c assertion_additions.h
	$(CC) $(CFLAGS) -c $< -o $@

test: $(TEST_BIN)
	./$(TEST_BIN)

clean:
	rm -f *.o $(TARGET) $(TEST_BIN)
