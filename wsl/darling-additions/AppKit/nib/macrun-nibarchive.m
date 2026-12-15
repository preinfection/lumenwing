/*
 * macrun: a reader for "NIBArchive" nibs, original code.
 *
 * Xcode compiles .xib/.storyboard files for modern deployment targets into a
 * binary format whose files start with the bytes "NIBArchive". Cocotron only
 * read keyed-archive (bplist) nibs, so apps built that way loaded nothing.
 * This decoder serves the same keyed NSCoder interface NSKeyedUnarchiver does,
 * so every existing -initWithCoder: works unchanged.
 *
 * Layout (all integers little-endian):
 *   "NIBArchive", uint32 format, uint32 coder version,
 *   uint32 objectCount, objectsOffset, keyCount, keysOffset,
 *          valueCount, valuesOffset, classCount, classesOffset
 *   object:  varint classIndex, varint firstValueIndex, varint valueCount
 *   key:     varint length, UTF-8 bytes
 *   value:   varint keyIndex, uint8 type, payload
 *            0 int8, 1 int16, 2 int32, 3 int64, 4 false, 5 true,
 *            6 float, 7 double, 8 data (varint length + bytes), 9 nil,
 *            10 object reference (uint32 index)
 *   class:   varint length (incl. NUL), varint fallbackCount,
 *            fallbackCount int32 class indices, name bytes
 * A varint stores 7 bits per byte, low bits first; a byte with the high bit
 * SET is the last one.
 *
 * Object #0 is the archive root (keys like IB.objectdata). Strings, numbers,
 * data, NSValue and collections are stored in fixed forms (NS.bytes,
 * NS.intval/dblval/boolval, repeated UINibEncoderEmptyKey elements, ...) and
 * are built here directly; every other class gets -initWithCoder: with this
 * decoder positioned on its own key/value list.
 *
 * Included near the top of nib.subproj/NSNib.m.
 */
#import <Foundation/Foundation.h>
#import <objc/runtime.h>

enum {
    kNibInt8 = 0, kNibInt16, kNibInt32, kNibInt64, kNibFalse, kNibTrue,
    kNibFloat, kNibDouble, kNibData, kNibNil, kNibObject
};

typedef struct {
    uint32_t key;
    uint8_t type;
    union { int64_t i; double d; uint32_t ref; struct { const uint8_t *p; uint32_t n; } data; } v;
} MacrunNibValue;

typedef struct {
    uint32_t cls, first, count;
} MacrunNibObject;

static NSString *const kNibEmptyKey = @"UINibEncoderEmptyKey";

/* diagnostics: LUMENWING_NIB_LOG=1 -> /tmp/macrun-nib.log (Linux /tmp); NSLog
   output isn't reliably visible once an app runs under Darling */
static void nibLog(NSString *format, ...) {
    if (getenv("LUMENWING_NIB_LOG") == NULL)
        return;
    va_list ap;
    va_start(ap, format);
    NSString *line = [[[NSString alloc] initWithFormat: format arguments: ap] autorelease];
    va_end(ap);
    FILE *f = fopen("/Volumes/SystemRoot/tmp/macrun-nib.log", "a");
    if (f != NULL) {
        fprintf(f, "%s\n", [line UTF8String]);
        fclose(f);
    }
}

@interface MacrunNibArchiveDecoder : NSCoder {
    NSData *_data;
    MacrunNibObject *_objects;
    uint32_t _objectCount;
    NSString **_keys;
    uint32_t _keyCount;
    MacrunNibValue *_values;
    uint32_t _valueCount;
    NSString **_classNames;
    uint32_t **_classFallbacks;
    uint32_t *_classFallbackCounts;
    uint32_t _classCount;
    id *_decoded;              /* retained, per object index */
    uint8_t *_state;           /* 0 = not yet, 1 = decoding, 2 = done */
    uint32_t *_stack;          /* object whose values are being read */
    uint32_t _depth, _stackCap;
    id _delegate;
    NSMutableDictionary *_classMap;
    NSMutableSet *_reported;
}
+ (BOOL) isNibArchiveData: (NSData *) data;
- initForReadingWithData: (NSData *) data;
- (void) setDelegate: delegate;
- delegate;
- (void) setClass: (Class) cls forClassName: (NSString *) name;
- (id) objectForValue: (MacrunNibValue *) v;
- (id) objectAtIndex: (uint32_t) index;
- (void) pushObject: (uint32_t) index;
@end

@implementation MacrunNibArchiveDecoder

+ (BOOL) isNibArchiveData: (NSData *) data {
    return [data length] >= 50 && memcmp([data bytes], "NIBArchive", 10) == 0;
}

static BOOL nibVarint(const uint8_t *b, NSUInteger len, NSUInteger *i, uint32_t *out) {
    uint64_t v = 0;
    unsigned shift = 0;
    while (*i < len && shift < 35) {
        uint8_t c = b[(*i)++];
        v |= (uint64_t) (c & 0x7f) << shift;
        shift += 7;
        if (c & 0x80) {
            if (v > UINT32_MAX)
                return NO;
            *out = (uint32_t) v;
            return YES;
        }
    }
    return NO;
}

static uint32_t rd32(const uint8_t *p) {
    uint32_t v;
    memcpy(&v, p, 4);
    return v; /* x86: little-endian */
}

- (void) reportOnce: (NSString *) what {
    if (_reported == nil)
        _reported = [[NSMutableSet alloc] init];
    if ([_reported containsObject: what])
        return;
    [_reported addObject: what];
    NSLog(@"NIBArchive: %@", what);
    nibLog(@"%@", what);
}

- initForReadingWithData: (NSData *) data {
    if ((self = [super init]) == nil)
        return nil;
    _data = [data retain];
    const uint8_t *b = [data bytes];
    NSUInteger len = [data length];
    if (![[self class] isNibArchiveData: data]) {
        [self release];
        return nil;
    }
    uint32_t h[8];
    for (int k = 0; k < 8; k++)
        h[k] = rd32(b + 18 + 4 * k);
    _objectCount = h[0];
    _keyCount = h[2];
    _valueCount = h[4];
    _classCount = h[6];
    if (_objectCount == 0 || _classCount == 0 ||
        _objectCount > len / 3 || _keyCount > len ||
        _valueCount > len / 2 || _classCount > len / 2 ||
        h[1] < 50 || h[3] < 50 || h[5] < 50 || h[7] < 50 ||
        h[1] > len || h[3] > len || h[5] > len || h[7] > len)
        goto bad;

    NSUInteger i = h[1];
    _objects = calloc(_objectCount ? _objectCount : 1, sizeof(MacrunNibObject));
    for (uint32_t o = 0; o < _objectCount; o++)
        if (!nibVarint(b, len, &i, &_objects[o].cls) || !nibVarint(b, len, &i, &_objects[o].first)
            || !nibVarint(b, len, &i, &_objects[o].count))
            goto bad;

    i = h[3];
    _keys = calloc(_keyCount ? _keyCount : 1, sizeof(NSString *));
    for (uint32_t k = 0; k < _keyCount; k++) {
        uint32_t n;
        if (!nibVarint(b, len, &i, &n) || i + n > len)
            goto bad;
        _keys[k] = [[NSString alloc] initWithBytes: b + i length: n encoding: NSUTF8StringEncoding];
        i += n;
    }

    i = h[5];
    _values = calloc(_valueCount ? _valueCount : 1, sizeof(MacrunNibValue));
    for (uint32_t v = 0; v < _valueCount; v++) {
        MacrunNibValue *val = &_values[v];
        if (!nibVarint(b, len, &i, &val->key) || i >= len || val->key >= _keyCount)
            goto bad;
        val->type = b[i++];
        switch (val->type) {
        case kNibInt8: if (i + 1 > len) goto bad; val->v.i = (int8_t) b[i]; i += 1; break;
        case kNibInt16: { if (i + 2 > len) goto bad; int16_t x; memcpy(&x, b + i, 2); val->v.i = x; i += 2; break; }
        case kNibInt32: { if (i + 4 > len) goto bad; int32_t x; memcpy(&x, b + i, 4); val->v.i = x; i += 4; break; }
        case kNibInt64: { if (i + 8 > len) goto bad; int64_t x; memcpy(&x, b + i, 8); val->v.i = x; i += 8; break; }
        case kNibFalse: val->v.i = 0; break;
        case kNibTrue: val->v.i = 1; break;
        case kNibFloat: { if (i + 4 > len) goto bad; float x; memcpy(&x, b + i, 4); val->v.d = x; i += 4; break; }
        case kNibDouble: { if (i + 8 > len) goto bad; double x; memcpy(&x, b + i, 8); val->v.d = x; i += 8; break; }
        case kNibData: {
            uint32_t n;
            if (!nibVarint(b, len, &i, &n) || i + n > len)
                goto bad;
            val->v.data.p = b + i;
            val->v.data.n = n;
            i += n;
            break;
        }
        case kNibNil: break;
        case kNibObject: if (i + 4 > len) goto bad; val->v.ref = rd32(b + i); if (val->v.ref >= _objectCount) goto bad; i += 4; break;
        default:
            NSLog(@"NIBArchive: unknown value type %u", val->type);
            goto bad;
        }
    }

    i = h[7];
    _classNames = calloc(_classCount ? _classCount : 1, sizeof(NSString *));
    _classFallbacks = calloc(_classCount ? _classCount : 1, sizeof(uint32_t *));
    _classFallbackCounts = calloc(_classCount ? _classCount : 1, sizeof(uint32_t));
    for (uint32_t c = 0; c < _classCount; c++) {
        uint32_t n, extra;
        if (!nibVarint(b, len, &i, &n) || !nibVarint(b, len, &i, &extra) || i + 4ULL * extra + n > len)
            goto bad;
        _classFallbackCounts[c] = extra;
        if (extra) {
            _classFallbacks[c] = calloc(extra, sizeof(uint32_t));
            for (uint32_t e = 0; e < extra; e++)
                _classFallbacks[c][e] = rd32(b + i + 4 * e);
        }
        i += 4 * extra;
        NSUInteger nameLen = n;
        while (nameLen > 0 && b[i + nameLen - 1] == 0)
            nameLen--;
        _classNames[c] = [[NSString alloc] initWithBytes: b + i length: nameLen encoding: NSUTF8StringEncoding];
        i += n;
    }

    for (uint32_t o = 0; o < _objectCount; o++) {
        if (_objects[o].cls >= _classCount || (uint64_t) _objects[o].first + _objects[o].count > _valueCount)
            goto bad;
        NSString *name = _classNames[_objects[o].cls];
        if ([name isEqualToString: @"NSDictionary"] || [name isEqualToString: @"NSMutableDictionary"]) {
            uint32_t elements = 0;
            for (uint32_t v = _objects[o].first; v < _objects[o].first + _objects[o].count; v++)
                if ([_keys[_values[v].key] isEqualToString: kNibEmptyKey])
                    elements++;
            /* An incomplete pair must fail before lazy object decoding. */
            if (elements & 1)
                goto bad;
        }
    }

    _decoded = calloc(_objectCount ? _objectCount : 1, sizeof(id));
    _state = calloc(_objectCount ? _objectCount : 1, 1);
    _stackCap = 64;
    _stack = calloc(_stackCap, sizeof(uint32_t));
    _stack[_depth++] = 0; /* the root object's keys */
    _classMap = [[NSMutableDictionary alloc] init];
    nibLog(@"opened: %u objects, %u keys, %u values, %u classes", _objectCount, _keyCount, _valueCount, _classCount);
    return self;

bad:
    NSLog(@"NIBArchive: malformed archive");
    [self release];
    return nil;
}

- (void) dealloc {
    for (uint32_t k = 0; k < _keyCount && _keys; k++)
        [_keys[k] release];
    for (uint32_t c = 0; c < _classCount && _classNames; c++) {
        [_classNames[c] release];
        if (_classFallbacks)
            free(_classFallbacks[c]);
    }
    for (uint32_t o = 0; o < _objectCount && _decoded; o++)
        [_decoded[o] release];
    free(_objects);
    free(_keys);
    free(_values);
    free(_classNames);
    free(_classFallbacks);
    free(_classFallbackCounts);
    free(_decoded);
    free(_state);
    free(_stack);
    [_classMap release];
    [_reported release];
    [_data release];
    [super dealloc];
}

- (void) pushObject: (uint32_t) index {
    if (_depth == _stackCap) {
        _stackCap *= 2;
        _stack = realloc(_stack, _stackCap * sizeof(uint32_t));
    }
    _stack[_depth++] = index;
}

- (void) setDelegate: delegate {
    _delegate = delegate;
}

- delegate {
    return _delegate;
}

- (void) setClass: (Class) cls forClassName: (NSString *) name {
    if (cls)
        [_classMap setObject: cls forKey: name];
    else
        [_classMap removeObjectForKey: name];
}

- (Class) classForClassName: (NSString *) name {
    return [_classMap objectForKey: name];
}

- (BOOL) allowsKeyedCoding {
    return YES;
}

- (BOOL) requiresSecureCoding {
    return NO;
}

- (NSInteger) versionForClassName: (NSString *) className {
    return 0;
}

- (void) finishDecoding {
}

/* Nib loading swaps placeholders (NSCustomObject, the file's owner, external
   objects) for real instances: later references to that archive object must
   resolve to the replacement, as with NSKeyedUnarchiver. */
- (void) replaceObject: (id) object withObject: (id) replacement {
    if ([_delegate respondsToSelector: @selector(unarchiver:willReplaceObject:withObject:)])
        [_delegate unarchiver: (id) self willReplaceObject: object withObject: replacement];
    if (object == replacement)
        return;
    for (uint32_t i = 0; i < _objectCount; i++) {
        if (_decoded[i] == object) {
            [replacement retain];
            [_decoded[i] release];
            _decoded[i] = replacement;
        }
    }
}

/* ---- values of the object currently being decoded ---- */

- (MacrunNibValue *) nibValueForKey: (NSString *) key {
    MacrunNibObject *o = &_objects[_stack[_depth - 1]];
    for (uint32_t v = o->first; v < o->first + o->count; v++)
        if ([_keys[_values[v].key] isEqualToString: key])
            return &_values[v];
    return NULL;
}

- (BOOL) containsValueForKey: (NSString *) key {
    return [self nibValueForKey: key] != NULL;
}

/* the elements stored under the empty key, in order */
- (NSArray *) elementsOfObject: (uint32_t) index {
    MacrunNibObject *o = &_objects[index];
    NSMutableArray *items = [NSMutableArray arrayWithCapacity: o->count];
    for (uint32_t v = o->first; v < o->first + o->count; v++) {
        MacrunNibValue *val = &_values[v];
        if (![_keys[val->key] isEqualToString: kNibEmptyKey])
            continue;
        id item = [self objectForValue: val];
        [items addObject: item ? item : [NSNull null]];
    }
    return items;
}

static NSString *stringFromValue(MacrunNibValue *v) {
    if (v == NULL || v->type != kNibData)
        return nil;
    return [[[NSString alloc] initWithBytes: v->v.data.p length: v->v.data.n encoding: NSUTF8StringEncoding] autorelease];
}

/* objects stored in a fixed form rather than through -initWithCoder: */
- (id) newSpecialObjectAtIndex: (uint32_t) index className: (NSString *) name handled: (BOOL *) handled {
    *handled = YES;
    [self pushObject: index];
    id result = nil;
    @try {
        if ([name isEqualToString: @"NSString"] || [name isEqualToString: @"NSLocalizableString"]) {
            NSString *s = stringFromValue([self nibValueForKey: @"NS.bytes"]);
            result = [(s ? s : @"") copy];
        } else if ([name isEqualToString: @"NSMutableString"]) {
            NSString *s = stringFromValue([self nibValueForKey: @"NS.bytes"]);
            result = [[NSMutableString alloc] initWithString: s ? s : @""];
        } else if ([name isEqualToString: @"NSNumber"]) {
            MacrunNibValue *v;
            if ((v = [self nibValueForKey: @"NS.intval"]) != NULL)
                result = [[NSNumber alloc] initWithLongLong: v->type >= kNibFloat && v->type <= kNibDouble ? (long long) v->v.d : v->v.i];
            else if ((v = [self nibValueForKey: @"NS.dblval"]) != NULL)
                result = [[NSNumber alloc] initWithDouble: v->type == kNibFloat || v->type == kNibDouble ? v->v.d : (double) v->v.i];
            else if ((v = [self nibValueForKey: @"NS.boolval"]) != NULL)
                result = [[NSNumber alloc] initWithBool: v->v.i != 0];
            else
                result = [[NSNumber alloc] initWithInt: 0];
        } else if ([name isEqualToString: @"NSData"] || [name isEqualToString: @"NSMutableData"]) {
            MacrunNibValue *v = [self nibValueForKey: @"NS.bytes"];
            Class cls = [name isEqualToString: @"NSData"] ? [NSData class] : [NSMutableData class];
            result = [[cls alloc] initWithBytes: v && v->type == kNibData ? v->v.data.p : NULL
                                         length: v && v->type == kNibData ? v->v.data.n : 0];
        } else if ([name isEqualToString: @"NSArray"] || [name isEqualToString: @"NSMutableArray"]) {
            NSArray *items = [self elementsOfObject: index];
            result = [name isEqualToString: @"NSArray"] ? [[NSArray alloc] initWithArray: items]
                                                       : [[NSMutableArray alloc] initWithArray: items];
        } else if ([name isEqualToString: @"NSSet"] || [name isEqualToString: @"NSMutableSet"]) {
            NSArray *items = [self elementsOfObject: index];
            result = [name isEqualToString: @"NSSet"] ? [[NSSet alloc] initWithArray: items]
                                                     : [[NSMutableSet alloc] initWithArray: items];
        } else if ([name isEqualToString: @"NSOrderedSet"] || [name isEqualToString: @"NSMutableOrderedSet"]) {
            Class cls = NSClassFromString(name);
            result = [[cls alloc] initWithArray: [self elementsOfObject: index]];
        } else if ([name isEqualToString: @"NSDictionary"] || [name isEqualToString: @"NSMutableDictionary"]) {
            NSArray *items = [self elementsOfObject: index];
            NSMutableDictionary *d = [[NSMutableDictionary alloc] initWithCapacity: [items count] / 2];
            for (NSUInteger k = 0; k + 1 < [items count]; k += 2)
                [d setObject: [items objectAtIndex: k + 1] forKey: [items objectAtIndex: k]];
            if ([name isEqualToString: @"NSDictionary"]) {
                result = [[NSDictionary alloc] initWithDictionary: d];
                [d release];
            } else
                result = d;
        } else if ([name isEqualToString: @"NSValue"]) {
            long long special = [self decodeInt64ForKey: @"NS.special"];
            switch (special) {
            case 1: result = [[NSValue valueWithPoint: NSPointFromString([self decodeObjectForKey: @"NS.pointval"])] retain]; break;
            case 2: result = [[NSValue valueWithSize: NSSizeFromString([self decodeObjectForKey: @"NS.sizeval"])] retain]; break;
            case 3: result = [[NSValue valueWithRect: NSRectFromString([self decodeObjectForKey: @"NS.rectval"])] retain]; break;
            case 4: {
                NSRange r = NSMakeRange((NSUInteger) [self decodeInt64ForKey: @"NS.rangeval.location"],
                                        (NSUInteger) [self decodeInt64ForKey: @"NS.rangeval.length"]);
                result = [[NSValue valueWithRange: r] retain];
                break;
            }
            default:
                *handled = NO; /* let NSValue's own coding have a go */
            }
        } else {
            *handled = NO;
        }
    } @finally {
        _depth--;
    }
    return result;
}

- (Class) classForObjectAtIndex: (uint32_t) index name: (NSString **) nameOut {
    uint32_t c = _objects[index].cls;
    NSString *name = _classNames[c];
    *nameOut = name;
    Class cls = [_classMap objectForKey: name];
    if (cls == Nil)
        cls = [NSKeyedUnarchiver classForClassName: name];
    if (cls == Nil)
        cls = NSClassFromString(name);
    for (uint32_t e = 0; cls == Nil && e < _classFallbackCounts[c]; e++) {
        uint32_t f = _classFallbacks[c][e];
        if (f < _classCount)
            cls = NSClassFromString(_classNames[f]);
    }
    return cls;
}

- (id) objectAtIndex: (uint32_t) index {
    if (index >= _objectCount)
        return nil;
    if (_state[index] != 0)
        return _decoded[index]; /* done, or a reference back into an object still being decoded */

    NSString *name = nil;
    Class cls = [self classForObjectAtIndex: index name: &name];
    if ([name isEqualToString: @"NSArray"] || [name isEqualToString: @"NSMutableArray"]) {
        /* Publish collection identity before following references: nib graphs
         * may reference their own collection or share it with another object. */
        NSMutableArray *array = [[NSMutableArray alloc] init];
        _decoded[index] = array;
        _state[index] = 1;
        MacrunNibObject *entry = &_objects[index];
        for (uint32_t v = entry->first; v < entry->first + entry->count; v++) {
            MacrunNibValue *value = &_values[v];
            if ([_keys[value->key] isEqualToString: kNibEmptyKey]) {
                id item = [self objectForValue: value];
                [array addObject: item ? item : [NSNull null]];
            }
        }
        _state[index] = 2;
        return array;
    }
    BOOL handled = NO;
    id object = [self newSpecialObjectAtIndex: index className: name handled: &handled];
    if (handled) {
        _decoded[index] = object;
        _state[index] = 2;
        return object;
    }
    if (cls == Nil) {
        [self reportOnce: [NSString stringWithFormat: @"no class %@; object left out", name]];
        _state[index] = 2;
        return nil;
    }

    _state[index] = 1;
    object = [cls allocWithZone: NULL];
    _decoded[index] = object; /* visible to cycles while it decodes */
    [self pushObject: index];
    id result = nil;
    @try {
        result = [object initWithCoder: self];
    } @catch (NSException *e) {
        nibLog(@"-[%@ initWithCoder:] raised %@: %@", name, [e name], [e reason]);
        _depth--;
        _state[index] = 2;
        @throw;
    }
    _depth--;
    if (result != object) {
        /* -initWithCoder: returned another object (or nil, releasing self) */
        [result retain];
        _decoded[index] = result;
    }
    if (result != nil && [result respondsToSelector: @selector(awakeAfterUsingCoder:)]) {
        id awake = [result awakeAfterUsingCoder: self];
        if (awake != result) {
            [awake retain];
            [result release];
            result = awake;
            _decoded[index] = result;
        }
    }
    if (result != nil && [_delegate respondsToSelector: @selector(unarchiver:didDecodeObject:)]) {
        id replacement = [_delegate unarchiver: (id) self didDecodeObject: result];
        if (replacement != result) {
            if ([_delegate respondsToSelector: @selector(unarchiver:willReplaceObject:withObject:)])
                [_delegate unarchiver: (id) self willReplaceObject: result withObject: replacement];
            [replacement retain];
            [result release];
            result = replacement;
            _decoded[index] = result;
        }
    }
    _state[index] = 2;
    return result;
}

- (id) objectForValue: (MacrunNibValue *) v {
    if (v == NULL)
        return nil;
    switch (v->type) {
    case kNibObject: return [self objectAtIndex: v->v.ref];
    case kNibNil: return nil;
    case kNibData: return [NSData dataWithBytes: v->v.data.p length: v->v.data.n];
    case kNibFalse: case kNibTrue: return [NSNumber numberWithBool: v->v.i != 0];
    case kNibFloat: case kNibDouble: return [NSNumber numberWithDouble: v->v.d];
    default: return [NSNumber numberWithLongLong: v->v.i];
    }
}

/* ---- keyed decoding ---- */

- (id) decodeObjectForKey: (NSString *) key {
    return [self objectForValue: [self nibValueForKey: key]];
}

- (id) decodeObjectOfClass: (Class) cls forKey: (NSString *) key {
    return [self decodeObjectForKey: key];
}

- (id) decodeObjectOfClasses: (NSSet *) classes forKey: (NSString *) key {
    return [self decodeObjectForKey: key];
}

- (id) decodeTopLevelObjectForKey: (NSString *) key error: (NSError **) error {
    return [self decodeObjectForKey: key];
}

- (id) decodeArrayOfObjectsOfClass: (Class) cls forKey: (NSString *) key {
    return [self decodeObjectForKey: key];
}

- (id) decodeArrayOfObjectsOfClasses: (NSSet *) classes forKey: (NSString *) key {
    return [self decodeObjectForKey: key];
}

- (id) decodeDictionaryWithKeysOfClass: (Class) k objectsOfClass: (Class) o forKey: (NSString *) key {
    return [self decodeObjectForKey: key];
}

static int64_t intOf(MacrunNibValue *v) {
    if (v == NULL)
        return 0;
    if (v->type == kNibFloat || v->type == kNibDouble)
        return (int64_t) v->v.d;
    if (v->type <= kNibTrue)
        return v->v.i;
    return 0;
}

static double doubleOf(MacrunNibValue *v) {
    if (v == NULL)
        return 0;
    if (v->type == kNibFloat || v->type == kNibDouble)
        return v->v.d;
    if (v->type <= kNibTrue)
        return (double) v->v.i;
    return 0;
}

- (BOOL) decodeBoolForKey: (NSString *) key {
    return intOf([self nibValueForKey: key]) != 0;
}

- (int) decodeIntForKey: (NSString *) key {
    return (int) intOf([self nibValueForKey: key]);
}

- (int32_t) decodeInt32ForKey: (NSString *) key {
    return (int32_t) intOf([self nibValueForKey: key]);
}

- (int64_t) decodeInt64ForKey: (NSString *) key {
    return intOf([self nibValueForKey: key]);
}

- (NSInteger) decodeIntegerForKey: (NSString *) key {
    return (NSInteger) intOf([self nibValueForKey: key]);
}

- (float) decodeFloatForKey: (NSString *) key {
    return (float) doubleOf([self nibValueForKey: key]);
}

- (double) decodeDoubleForKey: (NSString *) key {
    return doubleOf([self nibValueForKey: key]);
}

- (const uint8_t *) decodeBytesForKey: (NSString *) key returnedLength: (NSUInteger *) length {
    MacrunNibValue *v = [self nibValueForKey: key];
    if (v != NULL && v->type == kNibData) {
        if (length)
            *length = v->v.data.n;
        return v->v.data.p;
    }
    id object = [self objectForValue: v];
    if ([object isKindOfClass: [NSData class]]) {
        if (length)
            *length = [object length];
        return [object bytes];
    }
    if ([object isKindOfClass: [NSString class]]) {
        const char *s = [object UTF8String];
        if (length)
            *length = strlen(s);
        return (const uint8_t *) s;
    }
    if (length)
        *length = 0;
    return NULL;
}

/* geometry is stored as strings, as in keyed archives */
- (NSPoint) decodePointForKey: (NSString *) key {
    id o = [self decodeObjectForKey: key];
    if ([o isKindOfClass: [NSString class]]) return NSPointFromString(o);
    if ([o isKindOfClass: [NSValue class]]) return [o pointValue];
    return NSZeroPoint;
}

- (NSSize) decodeSizeForKey: (NSString *) key {
    id o = [self decodeObjectForKey: key];
    if ([o isKindOfClass: [NSString class]]) return NSSizeFromString(o);
    if ([o isKindOfClass: [NSValue class]]) return [o sizeValue];
    return NSZeroSize;
}

- (NSRect) decodeRectForKey: (NSString *) key {
    id o = [self decodeObjectForKey: key];
    if ([o isKindOfClass: [NSString class]]) return NSRectFromString(o);
    if ([o isKindOfClass: [NSValue class]]) return [o rectValue];
    return NSZeroRect;
}

/* anything else a class might ask of a keyed unarchiver: log once, answer zero */
- (NSMethodSignature *) methodSignatureForSelector: (SEL) sel {
    NSMethodSignature *sig = [super methodSignatureForSelector: sel];
    if (sig == nil)
        sig = [NSKeyedUnarchiver instanceMethodSignatureForSelector: sel];
    if (sig == nil)
        sig = [NSMethodSignature signatureWithObjCTypes: "@@:"];
    return sig;
}

- (void) forwardInvocation: (NSInvocation *) invocation {
    [self reportOnce: [NSString stringWithFormat: @"unsupported coder call -%@", NSStringFromSelector([invocation selector])]];
    NSUInteger size = [[invocation methodSignature] methodReturnLength];
    if (size > 0) {
        void *zero = calloc(1, size);
        [invocation setReturnValue: zero];
        free(zero);
    }
}

@end
