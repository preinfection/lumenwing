CC := clang
OBJC_INC := $(shell dirname $$(dpkg -L libobjc-12-dev 2>/dev/null | grep 'objc/runtime.h' | head -n 1) 2>/dev/null)/..
CFLAGS := -O2 -Wall -Wextra -fPIC -fvisibility=default -I$(OBJC_INC)

BUILD_DIR := build
SO_OUT    := $(BUILD_DIR)/libobjc_additions.so
TEST_BIN  := $(BUILD_DIR)/test_additions

.PHONY: all test clean

all: $(SO_OUT) $(TEST_BIN)

$(SO_OUT): libobjc_additions.m
	@mkdir -p $(BUILD_DIR)
	$(CC) $(CFLAGS) -shared libobjc_additions.m -o $@ -lobjc

$(TEST_BIN): test_additions.c $(SO_OUT)
	$(CC) $(CFLAGS) test_additions.c -L$(BUILD_DIR) -l:libobjc_additions.so \
		-Wl,-rpath,'$$ORIGIN' -o $@ -lobjc

test: all
	./$(TEST_BIN)

clean:
	rm -rf $(BUILD_DIR)
