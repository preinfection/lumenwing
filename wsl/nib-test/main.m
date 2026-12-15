#import <Foundation/Foundation.h>
#import <AppKit/NSMenuItem.h>
/* Test the source decoder without colliding with the installed AppKit class. */
#define MacrunNibArchiveDecoder LumenwingNibTestDecoder
#include "../darling-additions/AppKit/nib/macrun-nibarchive.m"
@interface NSDateComponentsFormatter (MacrunDurationTestDeclarations)
- (void)setUnitsStyle:(NSInteger)style;
- (void)setAllowedUnits:(NSUInteger)units;
- (void)setMaximumUnitCount:(NSInteger)count;
- (void)setAllowsFractionalUnits:(BOOL)value;
- (void)setIncludesApproximationPhrase:(BOOL)value;
- (void)setIncludesTimeRemainingPhrase:(BOOL)value;
- (NSString *)stringFromTimeInterval:(NSTimeInterval)seconds;
@end
static int failures;
@interface NibObjectDataProbe : NSObject {
    id _root;
    NSArray *_connections;
}
- (id)root;
- (NSArray *)connections;
@end
@implementation NibObjectDataProbe
- (id)initWithCoder:(NSCoder *)coder {
    if ((self=[super init])) {
        _root=[[coder decodeObjectForKey:@"NSRoot"] retain];
        _connections=[[coder decodeObjectForKey:@"NSConnections"] retain];
    }
    return self;
}
- (id)root { return _root; }
- (NSArray *)connections { return _connections; }
- (void)dealloc { [_root release];[_connections release];[super dealloc]; }
@end
#define CHECK(c,n) do { BOOL ok=!!(c); printf("%s %s\n",ok?"ok":"FAIL",n); if(!ok) failures++; } while(0)
int main(int argc, const char **argv) {
    NSAutoreleasePool *pool=[NSAutoreleasePool new];
    NSDateComponentsFormatter *formatter=[NSDateComponentsFormatter new];
    [formatter setUnitsStyle:3];
    CHECK([[formatter stringFromTimeInterval:300] isEqualToString:@"5 minutes"],"duration full minutes");
    CHECK([[formatter stringFromTimeInterval:3600] isEqualToString:@"1 hour"],"duration singular hour");
    CHECK([[formatter stringFromTimeInterval:3661] isEqualToString:@"1 hour, 1 minute, 1 second"],"duration combined units");
    [formatter setMaximumUnitCount:1];
    CHECK([[formatter stringFromTimeInterval:3661] isEqualToString:@"1 hour"],"duration maximum units");
    [formatter setMaximumUnitCount:0]; [formatter setUnitsStyle:0];
    [formatter setAllowedUnits:NSCalendarUnitMinute|NSCalendarUnitSecond];
    CHECK([[formatter stringFromTimeInterval:3661] isEqualToString:@"61:01"],"duration restricted positional units");
    [formatter setUnitsStyle:3]; [formatter setAllowedUnits:NSCalendarUnitSecond];
    [formatter setAllowsFractionalUnits:YES];
    CHECK([[formatter stringFromTimeInterval:1.5] isEqualToString:@"1.5 seconds"],"duration fractional seconds");
    CHECK([[formatter stringFromTimeInterval:-1] isEqualToString:@"-1 second"],"duration negative interval");
    [formatter setIncludesApproximationPhrase:YES]; [formatter setIncludesTimeRemainingPhrase:YES];
    CHECK([[formatter stringFromTimeInterval:2] isEqualToString:@"About 2 seconds remaining"],"duration descriptive phrases");
    NSDateComponentsFormatter *copy=[formatter copy]; [formatter setUnitsStyle:0];
    CHECK([[copy stringFromTimeInterval:2] isEqualToString:@"About 2 seconds remaining"],"duration copy keeps independent options");
    [copy release]; [formatter release];
    NSString *dir=argc>1?[NSString stringWithUTF8String:argv[1]]:@"/Volumes/SystemRoot/root/macrun-tools/nib-fixtures";
    NSData *data=[NSData dataWithContentsOfFile:[dir stringByAppendingPathComponent:@"valid.nib"]];
    MacrunNibArchiveDecoder *d=[[MacrunNibArchiveDecoder alloc] initForReadingWithData:data];
    CHECK(d!=nil,"valid NIBArchive opens");
    CHECK([d decodeIntForKey:@"integer"]==-7,"signed integer");
    CHECK([d decodeBoolForKey:@"true"] && ![d decodeBoolForKey:@"false"],"booleans");
    CHECK([d decodeFloatForKey:@"float"]==1.25f && [d decodeDoubleForKey:@"double"]==3.5,"floating point");
    NSUInteger length=0; const uint8_t *bytes=[d decodeBytesForKey:@"bytes" returnedLength:&length];
    CHECK(length==3 && memcmp(bytes,"abc",3)==0,"byte data");
    CHECK([d decodeObjectForKey:@"nil"]==nil,"nil value");
    [d release];
    for(NSString *file in [[NSFileManager defaultManager] contentsOfDirectoryAtPath:dir error:NULL]) {
        if([@[@"valid.nib",@"graph.nib",@"dictionary.nib",@"object-data.nib",@"menu-state.nib"] containsObject:file]) continue;
        d=[[MacrunNibArchiveDecoder alloc] initForReadingWithData:[NSData dataWithContentsOfFile:[dir stringByAppendingPathComponent:file]]];
        CHECK(d==nil,[file UTF8String]); [d release];
    }
    d=[[MacrunNibArchiveDecoder alloc] initForReadingWithData:[NSData dataWithContentsOfFile:[dir stringByAppendingPathComponent:@"graph.nib"]]];
    NSMutableArray *left=[d decodeObjectForKey:@"left"];
    CHECK(left==[d decodeObjectForKey:@"right"],"shared object identity");
    CHECK([left count]==2 && [left objectAtIndex:0]==left,"array back-reference");
    CHECK([[left objectAtIndex:1] isEqualToString:@"hello"],"referenced string decoding");
    [left removeObjectAtIndex:0];
    [d release];
    d=[[MacrunNibArchiveDecoder alloc] initForReadingWithData:[NSData dataWithContentsOfFile:[dir stringByAppendingPathComponent:@"dictionary.nib"]]];
    CHECK([[[d decodeObjectForKey:@"dictionary"] objectForKey:@"key"] isEqualToString:@"value"],"dictionary pairs survive decoding");
    [d release];
    d=[[MacrunNibArchiveDecoder alloc] initForReadingWithData:[NSData dataWithContentsOfFile:[dir stringByAppendingPathComponent:@"object-data.nib"]]];
    [d setClass:[NibObjectDataProbe class] forClassName:@"NSIBObjectData"];
    NibObjectDataProbe *objectData=[d decodeObjectForKey:@"objectData"];
    CHECK([[objectData root] isEqualToString:@"owner"],"object-data named root survives");
    CHECK([[objectData connections] count]==1 && [[objectData connections] objectAtIndex:0]==[objectData root],"object-data connection identity survives");
    [d release];
    d=[[MacrunNibArchiveDecoder alloc] initForReadingWithData:[NSData dataWithContentsOfFile:[dir stringByAppendingPathComponent:@"menu-state.nib"]]];
    CHECK([[d decodeObjectForKey:@"on"] state]==1,"menu checked state survives");
    CHECK([[d decodeObjectForKey:@"mixed"] state]==-1,"menu mixed state survives");
    CHECK([[d decodeObjectForKey:@"off"] state]==0,"menu unchecked state survives");
    CHECK([[d decodeObjectForKey:@"absent"] state]==0,"menu absent state retains default");
    [d release];
    [pool drain]; return failures?1:0;
}
