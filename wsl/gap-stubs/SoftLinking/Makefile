CC := clang
CFLAGS := -O2 -Wall -Wextra -fPIC -fvisibility=default

BUILD_DIR := build
SO_OUT    := $(BUILD_DIR)/SoftLinking_additions.so
TEST_BIN  := $(BUILD_DIR)/test_additions

.PHONY: all test clean

all: $(SO_OUT) $(TEST_BIN)

$(SO_OUT): SoftLinking_additions.c
	@mkdir -p $(BUILD_DIR)
	$(CC) $(CFLAGS) -shared SoftLinking_additions.c -o $@ -ldl

$(TEST_BIN): test_additions.c $(SO_OUT)
	$(CC) $(CFLAGS) test_additions.c -L$(BUILD_DIR) -l:SoftLinking_additions.so \
		-Wl,-rpath,'$$ORIGIN' -o $@ -ldl

test: all
	./$(TEST_BIN)

clean:
	rm -rf $(BUILD_DIR)
