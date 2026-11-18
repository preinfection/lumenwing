
/* macrun: compatible contexts for Onyx2D's software renderer.
 * -[O2Context createCompatibleContextWithSize:unused:] (used for CGLayers)
 * calls -initWithSize:context:, which only the Win32 GDI context implemented,
 * so on Linux every CGLayer failed with "unrecognized selector". For the
 * built-in renderer a compatible context is a premultiplied 32-bit bitmap
 * context of the requested size.
 * Included at the end of Onyx2D/O2Context_builtin.m. */
#import <Onyx2D/O2ColorSpace.h>
#include <math.h>

@implementation O2Context_builtin (MacrunCompatibleContext)

- initWithSize: (O2Size) size context: (O2Context *) other {
    size_t width = size.width > 1 ? (size_t) ceil(size.width) : 1;
    size_t height = size.height > 1 ? (size_t) ceil(size.height) : 1;
    O2ColorSpaceRef colorSpace = O2ColorSpaceCreateDeviceRGB();
    O2Surface *surface = [[[self surfaceClass] alloc] initWithBytes: NULL
                                                               width: width
                                                              height: height
                                                    bitsPerComponent: 8
                                                         bytesPerRow: width * 4
                                                          colorSpace: colorSpace
                                                          bitmapInfo: kO2ImageAlphaPremultipliedFirst | kO2BitmapByteOrder32Little];
    O2ColorSpaceRelease(colorSpace);
    self = [self initWithSurface: surface flipped: NO];
    [surface release];
    return self;
}

@end
