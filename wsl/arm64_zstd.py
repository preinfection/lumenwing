"""Byte-exact in-memory Zstandard compression for local graphics transport."""
import ctypes as c


class Zstandard:
    def __init__(self, library):
        native = self.native = c.CDLL(str(library))
        self.bound = native.ZSTD_compressBound
        self.bound.argtypes, self.bound.restype = [c.c_size_t], c.c_size_t
        self.encode = native.ZSTD_compress
        self.encode.argtypes = [c.c_void_p, c.c_size_t, c.c_void_p, c.c_size_t, c.c_int]
        self.encode.restype = c.c_size_t
        self.decode = native.ZSTD_decompress
        self.decode.argtypes = [c.c_void_p, c.c_size_t, c.c_void_p, c.c_size_t]
        self.decode.restype = c.c_size_t
        self.is_error = native.ZSTD_isError
        self.is_error.argtypes, self.is_error.restype = [c.c_size_t], c.c_uint

    @staticmethod
    def pointer(data):
        view = memoryview(data).cast('B')
        if view.readonly:
            return c.c_char_p(data if isinstance(data, bytes) else view.tobytes())
        return (c.c_ubyte * len(view)).from_buffer(view)

    def compress(self, data):
        output = bytearray(self.bound(len(data)))
        written = self.encode(self.pointer(output), len(output), self.pointer(data), len(data), -3)
        if self.is_error(written):
            raise ValueError('Could not compress graphics payload')
        return memoryview(output)[:written]

    def decompress(self, data, size):
        output = bytearray(size)
        written = self.decode(self.pointer(output), size, self.pointer(data), len(data))
        if self.is_error(written) or written != size:
            raise ValueError('Compressed graphics payload does not match its declared size')
        return memoryview(output)
