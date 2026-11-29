/*
 * macrun: asset catalog (Assets.car) images for +[NSImage imageNamed:],
 * original code. Cocotron only found loose image files, and nearly every app
 * built with a recent Xcode keeps its images in Contents/Resources/Assets.car.
 *
 * Format (public reverse-engineering notes; big-endian BOM container,
 * little-endian CoreUI structures inside):
 *   BOMStore header -> block index (address, length) + named variables.
 *   KEYFORMAT  : 'kfmt', version, count, count uint32 attribute ids
 *   FACETKEYS  : BOM tree, name -> {hotspot x,y; count; (attribute, value)...}
 *                attribute 17 = identifier
 *   RENDITIONS : BOM tree, key = uint16 per KEYFORMAT attribute,
 *                value = 'CTSI' header (184 bytes: version, flags, width,
 *                height, scale*100, pixel format, colour space, modtime,
 *                layout, name[128], TLV length, ?, ?, payload length),
 *                TLV list, payload.
 *   payload    : 'CELM' (version, compression, length; v0 = one stream,
 *                v1 = 'KCBC' chunks of rows), or 'RAWD' (raw file data:
 *                PNG/JPEG/PDF/...). No payload + TLV 1010 'INLK' = a rectangle
 *                inside a packed atlas rendition named by attribute pairs.
 *   pixels     : ARGB = premultiplied BGRA, GA8 = grey + alpha; top row first.
 * LZFSE/LZVN streams are decoded with Darling's libcompression.
 *
 * Included at the end of AppKit/NSImage.m.
 */
#import <Foundation/Foundation.h>
#import <AppKit/NSBitmapImageRep.h>
#include <dlfcn.h>

enum { kAttrAppearance = 7, kAttrScale = 12, kAttrIdentifier = 17 };

/* diagnostics: LUMENWING_NIB_LOG=1 -> /tmp/macrun-nib.log */
static void carLog(NSString *format, ...) {
    if (getenv("LUMENWING_NIB_LOG") == NULL)
        return;
    va_list ap;
    va_start(ap, format);
    NSString *line = [[[NSString alloc] initWithFormat: format arguments: ap] autorelease];
    va_end(ap);
    FILE *f = fopen("/Volumes/SystemRoot/tmp/macrun-nib.log", "a");
    if (f != NULL) {
        fprintf(f, "car: %s\n", [line UTF8String]);
        fclose(f);
    }
}

typedef struct {
    uint16_t attrs[32];      /* value per attribute id (0..31) */
    const uint8_t *csi;
    uint32_t csiLength;
} MacrunRendition;

@interface MacrunAssetCatalog : NSObject {
    NSData *_data;
    const uint8_t *_b;
    NSUInteger _len;
    uint32_t (*_blocks)[2];
    uint32_t _blockCount;
    NSMutableDictionary *_vars;      /* name -> block index */
    uint32_t _keyFormat[32];
    uint32_t _keyCount;
    NSMutableDictionary *_facets;    /* name -> identifier */
    MacrunRendition *_renditions;
    uint32_t _renditionCount;
}
+ (MacrunAssetCatalog *) catalogForBundle: (NSBundle *) bundle;
- (NSImage *) imageNamed: (NSString *) name;
@end

static uint32_t be32(const uint8_t *p) { return (uint32_t) p[0] << 24 | (uint32_t) p[1] << 16 | (uint32_t) p[2] << 8 | p[3]; }
static uint16_t be16(const uint8_t *p) { return (uint16_t) (p[0] << 8 | p[1]); }
static uint32_t le32(const uint8_t *p) { uint32_t v; memcpy(&v, p, 4); return v; }
static uint16_t le16(const uint8_t *p) { uint16_t v; memcpy(&v, p, 2); return v; }

typedef size_t (*MacrunDecodeFn)(uint8_t *, size_t, const uint8_t *, size_t, void *, int);

/* The catalog conversion below writes RGBA bytes in memory. Onyx2D treats
 * the default word order as native-endian; specify the byte order explicitly. */
@interface MacrunAssetBitmapImageRep : NSBitmapImageRep
@end
@implementation MacrunAssetBitmapImageRep
- (CGBitmapInfo) CGBitmapInfo {
    return kCGBitmapByteOrder32Big | kCGImageAlphaPremultipliedLast;
}
@end

static MacrunDecodeFn macrunDecoder(void) {
    static MacrunDecodeFn fn = NULL;
    static BOOL looked = NO;
    if (!looked) {
        looked = YES;
        void *h = dlopen("/usr/lib/libcompression.dylib", RTLD_LAZY);
        if (h != NULL)
            fn = (MacrunDecodeFn) dlsym(h, "compression_decode_buffer");
    }
    return fn;
}

@implementation MacrunAssetCatalog

+ (MacrunAssetCatalog *) catalogForBundle: (NSBundle *) bundle {
    static NSMutableDictionary *cache = nil;
    if (cache == nil)
        cache = [[NSMutableDictionary alloc] init];
    NSString *path = [bundle pathForResource: @"Assets" ofType: @"car"];
    carLog(@"bundle %@ -> %@", [bundle bundlePath], path);
    if (path == nil)
        return nil;
    id cached = [cache objectForKey: path];
    if (cached != nil)
        return cached == [NSNull null] ? nil : cached;
    MacrunAssetCatalog *catalog = [[[MacrunAssetCatalog alloc] initWithPath: path] autorelease];
    [cache setObject: catalog ? (id) catalog : (id) [NSNull null] forKey: path];
    return catalog;
}

- (NSData *) block: (uint32_t) index {
    if (index >= _blockCount || (uint64_t) _blocks[index][0] + _blocks[index][1] > _len)
        return nil;
    return [NSData dataWithBytesNoCopy: (void *) (_b + _blocks[index][0]) length: _blocks[index][1] freeWhenDone: NO];
}

/* calls body(key, keyLength, value, valueLength) for every leaf entry of a BOM tree */
- (BOOL) walkTree: (NSString *) name with: (void (^)(const uint8_t *, uint32_t, const uint8_t *, uint32_t)) body {
    NSNumber *var = [_vars objectForKey: name];
    NSData *tree = var ? [self block: [var unsignedIntValue]] : nil;
    if ([tree length] < 12 || memcmp([tree bytes], "tree", 4) != 0)
        return NO;
    uint32_t node = be32((const uint8_t *) [tree bytes] + 8);
    for (int guard = 0; guard < 64; guard++) { /* down to the leftmost leaf */
        NSData *p = [self block: node];
        if ([p length] < 12)
            return NO;
        const uint8_t *q = [p bytes];
        if (be16(q))
            break;
        if ([p length] < 16)
            return NO;
        node = be32(q + 12);
    }
    for (uint32_t guard = 0; node != 0 && guard < 1000000; guard++) {
        NSData *p = [self block: node];
        if ([p length] < 12)
            return NO;
        const uint8_t *q = [p bytes];
        uint16_t count = be16(q + 2);
        uint32_t forward = be32(q + 4);
        for (uint16_t k = 0; k < count && 12 + 8 * (NSUInteger) (k + 1) <= [p length]; k++) {
            NSData *value = [self block: be32(q + 12 + 8 * k)];
            NSData *key = [self block: be32(q + 16 + 8 * k)];
            body([key bytes], (uint32_t) [key length], [value bytes], (uint32_t) [value length]);
        }
        node = forward;
    }
    return YES;
}

- initWithPath: (NSString *) path {
    if ((self = [super init]) == nil)
        return nil;
    _data = [[NSData alloc] initWithContentsOfFile: path options: NSDataReadingMappedIfSafe error: NULL];
    _b = [_data bytes];
    _len = [_data length];
    if (_len < 32 || memcmp(_b, "BOMStore", 8) != 0) {
        [self release];
        return nil;
    }
    uint32_t indexOffset = be32(_b + 16), varsOffset = be32(_b + 24);
    if (indexOffset + 4 > _len || varsOffset + 4 > _len) {
        [self release];
        return nil;
    }
    _blockCount = be32(_b + indexOffset);
    if (indexOffset + 4 + (uint64_t) _blockCount * 8 > _len) {
        [self release];
        return nil;
    }
    _blocks = calloc(_blockCount ? _blockCount : 1, sizeof(uint32_t[2]));
    for (uint32_t k = 0; k < _blockCount; k++) {
        _blocks[k][0] = be32(_b + indexOffset + 4 + 8 * k);
        _blocks[k][1] = be32(_b + indexOffset + 8 + 8 * k);
    }
    _vars = [[NSMutableDictionary alloc] init];
    uint32_t varCount = be32(_b + varsOffset);
    NSUInteger i = varsOffset + 4;
    for (uint32_t k = 0; k < varCount && i + 5 <= _len; k++) {
        uint32_t index = be32(_b + i);
        uint8_t n = _b[i + 4];
        i += 5;
        if (i + n > _len)
            break;
        NSString *name = [[[NSString alloc] initWithBytes: _b + i length: n encoding: NSUTF8StringEncoding] autorelease];
        if (name)
            [_vars setObject: [NSNumber numberWithUnsignedInt: index] forKey: name];
        i += n;
    }

    NSNumber *kf = [_vars objectForKey: @"KEYFORMAT"];
    NSData *keyFormat = kf ? [self block: [kf unsignedIntValue]] : nil;
    if ([keyFormat length] < 12) {
        [self release];
        return nil;
    }
    const uint8_t *k = [keyFormat bytes];
    _keyCount = le32(k + 8);
    if (_keyCount > 32 || 12 + 4 * (NSUInteger) _keyCount > [keyFormat length]) {
        [self release];
        return nil;
    }
    for (uint32_t a = 0; a < _keyCount; a++)
        _keyFormat[a] = le32(k + 12 + 4 * a);

    _facets = [[NSMutableDictionary alloc] init];
    NSMutableDictionary *facets = _facets;
    [self walkTree: @"FACETKEYS" with: ^(const uint8_t *key, uint32_t keyLength, const uint8_t *value, uint32_t valueLength) {
        if (valueLength < 6)
            return;
        NSString *name = [[[NSString alloc] initWithBytes: key length: keyLength encoding: NSUTF8StringEncoding] autorelease];
        uint16_t n = le16(value + 4);
        for (uint16_t j = 0; j < n && 6 + 4 * (uint32_t) (j + 1) <= valueLength; j++)
            if (le16(value + 6 + 4 * j) == kAttrIdentifier && name)
                [facets setObject: [NSNumber numberWithUnsignedShort: le16(value + 8 + 4 * j)] forKey: name];
    }];

    NSMutableData *list = [NSMutableData data];
    uint32_t keyCount = _keyCount;
    uint32_t *keyFormatIds = _keyFormat;
    [self walkTree: @"RENDITIONS" with: ^(const uint8_t *key, uint32_t keyLength, const uint8_t *value, uint32_t valueLength) {
        if (valueLength < 184 || keyLength < 2 * keyCount)
            return;
        MacrunRendition r;
        memset(&r, 0, sizeof r);
        for (uint32_t a = 0; a < keyCount; a++)
            if (keyFormatIds[a] < 32)
                r.attrs[keyFormatIds[a]] = le16(key + 2 * a);
        r.csi = value;
        r.csiLength = valueLength;
        [list appendBytes: &r length: sizeof r];
    }];
    _renditionCount = (uint32_t) ([list length] / sizeof(MacrunRendition));
    carLog(@"%@: %lu facets, %u renditions", path, (unsigned long) [_facets count], _renditionCount);
    _renditions = malloc([list length] ? [list length] : 1);
    memcpy(_renditions, [list bytes], [list length]);
    return self;
}

- (void) dealloc {
    free(_blocks);
    free(_renditions);
    [_vars release];
    [_facets release];
    [_data release];
    [super dealloc];
}

/* ---- pixel decoding ---- */

/* decompress one CELM stream */
static NSData *macrunInflate(uint32_t compression, const uint8_t *src, size_t length, size_t expected) {
    if (expected > 256 * 1024 * 1024)
        return nil;
    if (compression == 0)
        return length <= expected ? [NSData dataWithBytes: src length: length] : nil;
    MacrunDecodeFn decode = macrunDecoder();
    if (decode == NULL)
        return nil;
    int algorithm;
    switch (compression) {
    case 2: algorithm = 0x205; break;  /* zlib (raw deflate) */
    case 3: algorithm = 0x900; break;  /* LZVN */
    case 4: algorithm = 0x801; break;  /* LZFSE */
    default: return nil;
    }
    NSMutableData *out = [NSMutableData dataWithLength: expected];
    size_t got = decode([out mutableBytes], expected, src, length, NULL, algorithm);
    if (got == 0 && algorithm == 0x900) /* some LZVN streams carry the LZFSE container */
        got = decode([out mutableBytes], expected, src, length, NULL, 0x801);
    if (got == 0 || got > expected)
        return nil;
    [out setLength: got];
    return out;
}

/* CoreUI pixel rows include storage padding (for example 120 visible bytes
 * occupy 128 bytes). Derive the pitch from the decoded chunk rather than
 * treating a destination-full partial decode as a complete image. */
static NSData *macrunUnpadRows(NSData *pixels, size_t rowBytes, uint32_t rows) {
    if (rows == 0 || [pixels length] % rows != 0)
        return nil;
    size_t pitch = [pixels length] / rows;
    if (pitch < rowBytes || pitch > ((rowBytes + 63) & ~(size_t)63))
        return nil;
    NSMutableData *out = [NSMutableData dataWithCapacity: rowBytes * rows];
    const uint8_t *bytes = [pixels bytes];
    for (uint32_t row = 0; row < rows; row++)
        [out appendBytes: bytes + row * pitch length: rowBytes];
    return out;
}

/* the decoded pixel buffer of a rendition (rows top to bottom) */
- (NSData *) pixelsOfCSI: (const uint8_t *) csi length: (uint32_t) csiLength
                   width: (uint32_t) w height: (uint32_t) h bytesPerPixel: (uint32_t) bpp {
    uint32_t tlvLength = le32(csi + 168), payloadLength = le32(csi + 180);
    if (184 + (uint64_t) tlvLength + payloadLength > csiLength || payloadLength < 16)
        return nil;
    const uint8_t *p = csi + 184 + tlvLength;
    if (memcmp(p, "MLEC", 4) != 0)
        return nil;
    uint32_t version = le32(p + 4), compression = le32(p + 8), n = le32(p + 12);
    size_t rowBytes = (size_t) w * bpp, total = rowBytes * h;
    size_t capacityPerRow = (rowBytes + 63) & ~(size_t)63;
    if (version == 0)
        return macrunUnpadRows(macrunInflate(compression, p + 16, MIN((size_t) n, payloadLength - 16), capacityPerRow * h), rowBytes, h);
    if (version != 1)
        return nil;
    /* version 1: n chunks of rows */
    NSMutableData *out = [NSMutableData dataWithCapacity: total];
    const uint8_t *q = p + 16, *end = p + payloadLength;
    for (uint32_t c = 0; c < n && q + 20 <= end; c++) {
        if (memcmp(q, "KCBC", 4) != 0)
            return nil;
        uint32_t rows = le32(q + 12), length = le32(q + 16);
        if (q + 20 + length > end)
            return nil;
        if (rows == 0 || rows > h || [out length] > total - rowBytes * rows)
            return nil;
        NSData *chunk = macrunUnpadRows(macrunInflate(compression, q + 20, length, capacityPerRow * rows), rowBytes, rows);
        if (chunk == nil)
            return nil;
        [out appendData: chunk];
        q += 20 + length;
    }
    return [out length] >= total ? out : nil;
}

/* an RGBA bitmap rep (premultiplied) from a rendition's pixels, cropped to rect */
static NSBitmapImageRep *macrunRep(NSData *pixels, uint32_t fmt, uint32_t w, uint32_t h,
                                   NSRect crop, CGFloat scale) {
    uint32_t bpp = fmt == 'ARGB' ? 4 : 2;
    NSInteger cx = (NSInteger) crop.origin.x, cy = (NSInteger) crop.origin.y;
    NSInteger cw = (NSInteger) crop.size.width, ch = (NSInteger) crop.size.height;
    if (cw <= 0 || ch <= 0 || cx < 0 || cy < 0 || cx + cw > w || cy + ch > h ||
        [pixels length] < (uint64_t) w * h * bpp)
        return nil;
    NSBitmapImageRep *rep = [[[MacrunAssetBitmapImageRep alloc] initWithBitmapDataPlanes: NULL
                                                                      pixelsWide: cw
                                                                      pixelsHigh: ch
                                                                   bitsPerSample: 8
                                                                 samplesPerPixel: 4
                                                                        hasAlpha: YES
                                                                        isPlanar: NO
                                                                  colorSpaceName: NSDeviceRGBColorSpace
                                                                     bytesPerRow: cw * 4
                                                                    bitsPerPixel: 32] autorelease];
    uint8_t *dst = [rep bitmapData];
    const uint8_t *src = [pixels bytes];
    for (NSInteger y = 0; y < ch; y++) {
        const uint8_t *row = src + ((size_t) (cy + y) * w + cx) * bpp;
        uint8_t *o = dst + (size_t) y * cw * 4;
        for (NSInteger x = 0; x < cw; x++, row += bpp, o += 4) {
            if (bpp == 4) { /* BGRA -> RGBA */
                o[0] = row[2]; o[1] = row[1]; o[2] = row[0]; o[3] = row[3];
            } else {        /* grey, alpha */
                o[0] = o[1] = o[2] = row[0]; o[3] = row[1];
            }
        }
    }
    [rep setSize: NSMakeSize(cw / scale, ch / scale)];
    return rep;
}

/* the rendition a packed-atlas link (TLV 1010, 'INLK') points into */
- (MacrunRendition *) atlasForLink: (const uint8_t *) link length: (uint32_t) length rect: (NSRect *) rect {
    if (length < 30 || memcmp(link, "KLNI", 4) != 0)
        return NULL;
    *rect = NSMakeRect(le32(link + 8), le32(link + 12), le32(link + 16), le32(link + 20));
    uint32_t keyBytes = le32(link + 26);
    if (30 + (uint64_t) keyBytes > length)
        return NULL;
    for (uint32_t r = 0; r < _renditionCount; r++) {
        BOOL match = YES;
        for (uint32_t j = 0; j + 4 <= keyBytes; j += 4) {
            uint16_t attr = le16(link + 30 + j), value = le16(link + 32 + j);
            if (attr == 0 && value == 0)
                continue;
            if (attr < 32 && _renditions[r].attrs[attr] != value) {
                match = NO;
                break;
            }
        }
        if (match && le32(_renditions[r].csi + 180) > 0)
            return &_renditions[r];
    }
    return NULL;
}

/* one image rep for one rendition, or nil */
- (NSImageRep *) repForRendition: (MacrunRendition *) r {
    const uint8_t *csi = r->csi;
    if (memcmp(csi, "ISTC", 4) != 0)
        return nil;
    uint32_t w = le32(csi + 12), h = le32(csi + 16), fmt = le32(csi + 24);
    CGFloat scale = le32(csi + 20) / 100.0;
    if (scale <= 0)
        scale = 1;
    uint32_t tlvLength = le32(csi + 168), payloadLength = le32(csi + 180);
    if (184 + (uint64_t) tlvLength + payloadLength > r->csiLength)
        return nil;

    /* raw file data (PNG, JPEG, PDF...) */
    const uint8_t *payload = csi + 184 + tlvLength;
    if (payloadLength >= 12 && memcmp(payload, "DWAR", 4) == 0) {
        uint32_t n = le32(payload + 8);
        if (12 + (uint64_t) n > payloadLength)
            return nil;
        NSData *raw = [NSData dataWithBytes: payload + 12 length: n];
        NSArray *reps = [NSImageRep imageRepsWithData: raw];
        NSImageRep *rep = [reps count] ? [reps objectAtIndex: 0] : nil;
        if (rep != nil && w > 0 && h > 0)
            [rep setSize: NSMakeSize(w / scale, h / scale)];
        return rep;
    }

    if (fmt != 'ARGB' && fmt != 'GA8 ')
        return nil;
    uint32_t bpp = fmt == 'ARGB' ? 4 : 2;

    if (payloadLength > 0) {
        NSData *pixels = [self pixelsOfCSI: csi length: r->csiLength width: w height: h bytesPerPixel: bpp];
        return pixels ? macrunRep(pixels, fmt, w, h, NSMakeRect(0, 0, w, h), scale) : nil;
    }

    /* no pixels of its own: find the atlas link */
    const uint8_t *t = csi + 184, *tend = t + tlvLength;
    while (t + 8 <= tend) {
        uint32_t type = le32(t), length = le32(t + 4);
        if (t + 8 + length > tend)
            break;
        if (type == 1010) {
            NSRect rect;
            MacrunRendition *atlas = [self atlasForLink: t + 8 length: length rect: &rect];
            carLog(@"  link -> atlas %p rect %@", atlas, NSStringFromRect(rect));
            if (atlas == NULL)
                return nil;
            const uint8_t *a = atlas->csi;
            uint32_t aw = le32(a + 12), ah = le32(a + 16), afmt = le32(a + 24);
            uint32_t abpp = afmt == 'ARGB' ? 4 : 2;
            if (afmt != 'ARGB' && afmt != 'GA8 ')
                return nil;
            NSData *pixels = [self pixelsOfCSI: a length: atlas->csiLength width: aw height: ah bytesPerPixel: abpp];
            if (getenv("LUMENWING_ASSET_DUMP") != NULL)
                [pixels writeToFile: [NSString stringWithFormat: @"/Volumes/SystemRoot/root/macrun-tools/atlas-%ux%u-%u.raw", aw, ah, abpp] atomically: YES];
            carLog(@"  atlas %ux%u decoded %lu bytes (decoder %p)", aw, ah, (unsigned long) [pixels length], macrunDecoder());
            return pixels ? macrunRep(pixels, afmt, aw, ah, rect, scale) : nil;
        }
        t += 8 + length;
    }
    return nil;
}

- (NSImage *) imageNamed: (NSString *) name {
    NSNumber *ident = [_facets objectForKey: name];
    carLog(@"imageNamed %@ -> identifier %@", name, ident);
    if (ident == nil)
        return nil;
    uint16_t identifier = [ident unsignedShortValue];
    NSImage *image = nil;
    BOOL haveScale[4] = {NO, NO, NO, NO};
    /* light ("any") appearance first, then anything */
    for (int pass = 0; pass < 2; pass++) {
        for (uint32_t r = 0; r < _renditionCount; r++) {
            MacrunRendition *rendition = &_renditions[r];
            if (rendition->attrs[kAttrIdentifier] != identifier)
                continue;
            if (pass == 0 && rendition->attrs[kAttrAppearance] != 0)
                continue;
            uint16_t s = rendition->attrs[kAttrScale];
            if (s > 3)
                continue;
            if (haveScale[s])
                continue;
            NSImageRep *rep = [self repForRendition: rendition];
            carLog(@"  rendition %u scale %u -> %@", r, s, rep);
            if (rep == nil)
                continue;
            if (image == nil)
                image = [[[NSImage alloc] initWithSize: [rep size]] autorelease];
            /* the 1x (or only) rep sets the image's point size */
            if (s <= 1 || [[image representations] count] == 0)
                [image setSize: [rep size]];
            [image addRepresentation: rep];
            haveScale[s] = YES;
        }
        if (image != nil)
            break;
    }
    if (image != nil && [name hasSuffix: @"Template"] && [image respondsToSelector: @selector(setTemplate:)])
        [image setTemplate: YES];
    return image;
}

@end
