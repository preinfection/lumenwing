
/*
 * macrun: CAShapeLayer for Cocotron's QuartzCore (Darling's class was empty, so
 * -setPath: & co. raised "unrecognized selector"). Original implementation of
 * the documented API: the layer draws its path, filled and/or stroked, into its
 * contents; strokeStart/strokeEnd draw only that fraction of the path's length
 * (used for progress rings). Properties live in associated objects because the
 * framework is also built for i386 (no ivars outside the @interface there).
 * Included at the end of CAShapeLayer.m.
 */
#import <objc/runtime.h>
#import <CoreGraphics/CoreGraphics.h>
#include <math.h>

static char kPath, kFillColor, kFillRule, kStrokeColor, kStrokeStart, kStrokeEnd, kLineWidth,
    kMiterLimit, kLineCap, kLineJoin, kDashPhase, kDashPattern, kFillColorSet;

#define ASSOC_GET(key) objc_getAssociatedObject(self, &key)
#define ASSOC_SET(key, value) objc_setAssociatedObject(self, &key, value, OBJC_ASSOCIATION_RETAIN_NONATOMIC)

static CGFloat numberOr(id n, CGFloat fallback) {
    return n != nil ? (CGFloat) [n doubleValue] : fallback;
}

/* ---- path trimming: keep the part between fractions [from, to] of the length ---- */

typedef struct {
    CGPoint *pts;      /* flattened points */
    BOOL *starts;      /* YES where a new subpath begins */
    size_t count, cap;
    CGPoint current, subpathStart;
} MacrunFlatPath;

static void flatAdd(MacrunFlatPath *f, CGPoint p, BOOL start) {
    if (f->count == f->cap) {
        f->cap = f->cap ? f->cap * 2 : 64;
        f->pts = realloc(f->pts, f->cap * sizeof(CGPoint));
        f->starts = realloc(f->starts, f->cap * sizeof(BOOL));
    }
    f->pts[f->count] = p;
    f->starts[f->count] = start;
    f->count++;
    f->current = p;
}

static void flattenElement(void *info, const CGPathElement *e) {
    MacrunFlatPath *f = info;
    const int steps = 24;
    switch (e->type) {
    case kCGPathElementMoveToPoint:
        flatAdd(f, e->points[0], YES);
        f->subpathStart = e->points[0];
        break;
    case kCGPathElementAddLineToPoint:
        flatAdd(f, e->points[0], NO);
        break;
    case kCGPathElementAddQuadCurveToPoint: {
        CGPoint p0 = f->current, c = e->points[0], p1 = e->points[1];
        for (int i = 1; i <= steps; i++) {
            CGFloat t = (CGFloat) i / steps, u = 1 - t;
            flatAdd(f, CGPointMake(u * u * p0.x + 2 * u * t * c.x + t * t * p1.x,
                                   u * u * p0.y + 2 * u * t * c.y + t * t * p1.y), NO);
        }
        break;
    }
    case kCGPathElementAddCurveToPoint: {
        CGPoint p0 = f->current, c1 = e->points[0], c2 = e->points[1], p1 = e->points[2];
        for (int i = 1; i <= steps; i++) {
            CGFloat t = (CGFloat) i / steps, u = 1 - t;
            CGFloat a = u * u * u, b = 3 * u * u * t, c = 3 * u * t * t, d = t * t * t;
            flatAdd(f, CGPointMake(a * p0.x + b * c1.x + c * c2.x + d * p1.x,
                                   a * p0.y + b * c1.y + c * c2.y + d * p1.y), NO);
        }
        break;
    }
    case kCGPathElementCloseSubpath:
        flatAdd(f, f->subpathStart, NO);
        break;
    }
}

static CGPathRef createTrimmedPath(CGPathRef path, CGFloat from, CGFloat to) {
    MacrunFlatPath f = {0};
    CGPathApply(path, &f, flattenElement);
    CGFloat total = 0;
    for (size_t i = 1; i < f.count; i++)
        if (!f.starts[i])
            total += hypot(f.pts[i].x - f.pts[i - 1].x, f.pts[i].y - f.pts[i - 1].y);
    CGMutablePathRef out = CGPathCreateMutable();
    if (total > 0) {
        CGFloat a = from * total, b = to * total, walked = 0;
        BOOL drawing = NO;
        for (size_t i = 1; i < f.count; i++) {
            if (f.starts[i]) {
                drawing = NO;
                continue;
            }
            CGPoint p = f.pts[i - 1], q = f.pts[i];
            CGFloat len = hypot(q.x - p.x, q.y - p.y);
            CGFloat s0 = walked, s1 = walked + len;
            walked = s1;
            if (len <= 0 || s1 < a || s0 > b)
                continue;
            CGFloat t0 = s0 < a ? (a - s0) / len : 0;
            CGFloat t1 = s1 > b ? (b - s0) / len : 1;
            CGPoint m = CGPointMake(p.x + (q.x - p.x) * t0, p.y + (q.y - p.y) * t0);
            CGPoint n = CGPointMake(p.x + (q.x - p.x) * t1, p.y + (q.y - p.y) * t1);
            if (!drawing) {
                CGPathMoveToPoint(out, NULL, m.x, m.y);
                drawing = YES;
            }
            CGPathAddLineToPoint(out, NULL, n.x, n.y);
        }
    }
    free(f.pts);
    free(f.starts);
    return out;
}

@implementation CAShapeLayer (MacrunShapeLayer)

/* path (copied, as documented) */
- (CGPathRef) path {
    return (CGPathRef) ASSOC_GET(kPath);
}

- (void) setPath: (CGPathRef) path {
    CGPathRef copy = path ? CGPathCreateCopy(path) : NULL;
    ASSOC_SET(kPath, (id) copy);
    if (copy)
        CGPathRelease(copy);
    [self setNeedsDisplay];
}

/* fill: opaque black unless set (nil = no fill) */
- (CGColorRef) fillColor {
    if (ASSOC_GET(kFillColorSet) == nil) {
        static CGColorRef black = NULL;
        if (black == NULL) {
            CGColorSpaceRef cs = CGColorSpaceCreateDeviceRGB();
            CGFloat c[4] = {0, 0, 0, 1};
            black = CGColorCreate(cs, c);
            CGColorSpaceRelease(cs);
        }
        return black;
    }
    return (CGColorRef) ASSOC_GET(kFillColor);
}

- (void) setFillColor: (CGColorRef) color {
    ASSOC_SET(kFillColorSet, @YES);
    ASSOC_SET(kFillColor, (id) color);
    [self setNeedsDisplay];
}

- (NSString *) fillRule {
    return ASSOC_GET(kFillRule) ?: kCAFillRuleNonZero;
}

- (void) setFillRule: (NSString *) rule {
    ASSOC_SET(kFillRule, [[rule copy] autorelease]);
    [self setNeedsDisplay];
}

/* stroke: none unless set */
- (CGColorRef) strokeColor {
    return (CGColorRef) ASSOC_GET(kStrokeColor);
}

- (void) setStrokeColor: (CGColorRef) color {
    ASSOC_SET(kStrokeColor, (id) color);
    [self setNeedsDisplay];
}

- (CGFloat) strokeStart { return numberOr(ASSOC_GET(kStrokeStart), 0); }
- (void) setStrokeStart: (CGFloat) v { ASSOC_SET(kStrokeStart, [NSNumber numberWithDouble: v]); [self setNeedsDisplay]; }
- (CGFloat) strokeEnd { return numberOr(ASSOC_GET(kStrokeEnd), 1); }
- (void) setStrokeEnd: (CGFloat) v { ASSOC_SET(kStrokeEnd, [NSNumber numberWithDouble: v]); [self setNeedsDisplay]; }
- (CGFloat) lineWidth { return numberOr(ASSOC_GET(kLineWidth), 1); }
- (void) setLineWidth: (CGFloat) v { ASSOC_SET(kLineWidth, [NSNumber numberWithDouble: v]); [self setNeedsDisplay]; }
- (CGFloat) miterLimit { return numberOr(ASSOC_GET(kMiterLimit), 10); }
- (void) setMiterLimit: (CGFloat) v { ASSOC_SET(kMiterLimit, [NSNumber numberWithDouble: v]); [self setNeedsDisplay]; }
- (CGFloat) lineDashPhase { return numberOr(ASSOC_GET(kDashPhase), 0); }
- (void) setLineDashPhase: (CGFloat) v { ASSOC_SET(kDashPhase, [NSNumber numberWithDouble: v]); [self setNeedsDisplay]; }

- (NSString *) lineCap { return ASSOC_GET(kLineCap) ?: kCALineCapButt; }
- (void) setLineCap: (NSString *) v { ASSOC_SET(kLineCap, [[v copy] autorelease]); [self setNeedsDisplay]; }
- (NSString *) lineJoin { return ASSOC_GET(kLineJoin) ?: kCALineJoinMiter; }
- (void) setLineJoin: (NSString *) v { ASSOC_SET(kLineJoin, [[v copy] autorelease]); [self setNeedsDisplay]; }
- (NSArray *) lineDashPattern { return ASSOC_GET(kDashPattern); }
- (void) setLineDashPattern: (NSArray *) v { ASSOC_SET(kDashPattern, [[v copy] autorelease]); [self setNeedsDisplay]; }

- (void) drawInContext: (CGContextRef) ctx {
    CGPathRef path = [self path];
    if (path == NULL || ctx == NULL)
        return;
    CGContextSaveGState(ctx);

    CGColorRef fill = [self fillColor];
    if (fill != NULL) {
        CGContextAddPath(ctx, path);
        CGContextSetFillColorWithColor(ctx, fill);
        if ([[self fillRule] isEqualToString: kCAFillRuleEvenOdd])
            CGContextEOFillPath(ctx);
        else
            CGContextFillPath(ctx);
    }

    CGColorRef stroke = [self strokeColor];
    CGFloat width = [self lineWidth];
    CGFloat from = MAX(0, MIN(1, [self strokeStart])), to = MAX(0, MIN(1, [self strokeEnd]));
    if (stroke != NULL && width > 0 && to > from) {
        CGPathRef strokePath = (from <= 0 && to >= 1) ? CGPathRetain(path) : createTrimmedPath(path, from, to);
        CGContextSetStrokeColorWithColor(ctx, stroke);
        CGContextSetLineWidth(ctx, width);
        CGContextSetMiterLimit(ctx, [self miterLimit]);
        NSString *cap = [self lineCap], *join = [self lineJoin];
        CGContextSetLineCap(ctx, [cap isEqualToString: kCALineCapRound] ? kCGLineCapRound
                                 : [cap isEqualToString: kCALineCapSquare] ? kCGLineCapSquare : kCGLineCapButt);
        CGContextSetLineJoin(ctx, [join isEqualToString: kCALineJoinRound] ? kCGLineJoinRound
                                  : [join isEqualToString: kCALineJoinBevel] ? kCGLineJoinBevel : kCGLineJoinMiter);
        NSArray *dashes = [self lineDashPattern];
        if ([dashes count] > 0) {
            CGFloat *lengths = malloc([dashes count] * sizeof(CGFloat));
            for (NSUInteger i = 0; i < [dashes count]; i++)
                lengths[i] = [[dashes objectAtIndex: i] doubleValue];
            CGContextSetLineDash(ctx, [self lineDashPhase], lengths, [dashes count]);
            free(lengths);
        }
        CGContextAddPath(ctx, strokePath);
        CGContextStrokePath(ctx);
        CGPathRelease(strokePath);
    }
    CGContextRestoreGState(ctx);
}

@end
