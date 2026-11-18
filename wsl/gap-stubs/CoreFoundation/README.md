# CoreFoundation/Foundation Stubs for Darling

This project provides stub implementations for missing CoreFoundation/Foundation symbols required for compatibility in the Darling (Mac-on-Linux) environment.

## Implemented Symbols

1. `_CFStreamCreateBoundPair`
2. `__CFRunLoopIsCurrent`
3. `_NSURLContentTypeKey`
4. `NSConstantArray` (struct)
5. `NSConstantDictionary` (struct)
6. `___NSArray0__struct`
7. `___NSDictionary0__struct`

## Build

To build the dynamic library:

```bash
make
```

This will produce `libcf_additions.so`.
