CC=clang-15
CFLAGS=-fPIC -Wall -Wextra -I.
LDFLAGS=-shared
TARGET=libcf_additions.so
TEST_TARGET=test_additions

all: $(TARGET) $(TEST_TARGET)

$(TARGET): cf_additions.o
	$(CC) $(LDFLAGS) -o $@ $^

$(TEST_TARGET): test_additions.o $(TARGET)
	$(CC) -o $@ test_additions.o -L. -lcf_additions

cf_additions.o: cf_additions.c cf_additions.h
	$(CC) $(CFLAGS) -c $< -o $@

test_additions.o: test_additions.c cf_additions.h
	$(CC) $(CFLAGS) -c $< -o $@

clean:
	rm -f *.o $(TARGET) $(TEST_TARGET)
