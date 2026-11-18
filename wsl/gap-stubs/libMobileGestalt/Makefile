CC := clang
CFLAGS := -O2 -Wall -Wextra -fPIC -fvisibility=default

BUILD_DIR := build
SO_OUT    := $(BUILD_DIR)/libMobileGestalt_additions.so
TEST_BIN  := $(BUILD_DIR)/test_additions

.PHONY: all test clean

all: $(SO_OUT) $(TEST_BIN)

$(SO_OUT): libMobileGestalt_additions.c
	@mkdir -p $(BUILD_DIR)
	$(CC) $(CFLAGS) -shared libMobileGestalt_additions.c -o $@

$(TEST_BIN): test_additions.c $(SO_OUT)
	$(CC) $(CFLAGS) test_additions.c -L$(BUILD_DIR) -l:libMobileGestalt_additions.so \
		-Wl,-rpath,'$$ORIGIN' -o $@

test: all
	./$(TEST_BIN)

clean:
	rm -rf $(BUILD_DIR)
