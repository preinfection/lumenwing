
/* macrun: NSFormatter's entry points for NSNumberFormatter (Darling had only
 * -stringFromNumber:/-numberFromString:, so every text field with a number
 * formatter raised "stringForObjectValue: requires a subclass implementation").
 * Included at the end of foundation/src/NSNumberFormatter.m. */
@implementation NSNumberFormatter (MacrunFormatterEntryPoints)

- (NSString *)stringForObjectValue:(id)obj
{
    if (obj == nil || obj == [NSNull null])
        return [self nilSymbol];
    if ([obj isKindOfClass:[NSNumber class]])
        return [self stringFromNumber:obj];
    if ([obj isKindOfClass:[NSString class]]) {
        /* a numeric string formats like its number */
        NSNumber *n = [self numberFromString:obj];
        if (n == nil) {
            double d = [obj doubleValue];
            n = [NSNumber numberWithDouble:d];
        }
        return [self stringFromNumber:n];
    }
    if ([obj respondsToSelector:@selector(doubleValue)])
        return [self stringFromNumber:[NSNumber numberWithDouble:[obj doubleValue]]];
    return nil;
}

- (NSString *)editingStringForObjectValue:(id)obj
{
    return [self stringForObjectValue:obj];
}

- (BOOL)getObjectValue:(out id *)obj forString:(NSString *)string range:(inout NSRange *)rangep error:(out NSError **)error
{
    NSString *text = string;
    if (rangep != NULL && rangep->location != NSNotFound && NSMaxRange(*rangep) <= [string length] && rangep->length > 0)
        text = [string substringWithRange:*rangep];
    NSString *trimmed = [text stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]];

    if ([trimmed length] == 0) {
        if (obj != NULL)
            *obj = nil; /* an empty field means no value, as in AppKit */
        return YES;
    }
    NSNumber *number = [self numberFromString:trimmed];
    if (number == nil) {
        if (error != NULL)
            *error = [NSError errorWithDomain:NSCocoaErrorDomain
                                         code:2048 /* NSFormattingError */
                                     userInfo:[NSDictionary dictionaryWithObject:@"Invalid number" forKey:NSLocalizedDescriptionKey]];
        return NO;
    }
    if (rangep != NULL)
        *rangep = NSMakeRange(0, [string length]);
    if (obj != NULL)
        *obj = number;
    return YES;
}

@end
