/* Original loading test: no app, document, asset catalog or GUI is launched. */
#import <Foundation/Foundation.h>
#include <dlfcn.h>
#include <objc/runtime.h>
#include <stdio.h>
static int failures;
#define CHECK(c,n) do { BOOL ok=!!(c);printf("%s %s\n",ok?"ok":"FAIL",n);if(!ok)failures++; } while(0)
int main(void) {
    NSAutoreleasePool *pool=[NSAutoreleasePool new];
    void *video=dlopen("/System/Library/Frameworks/CoreVideo.framework/Versions/A/CoreVideo",RTLD_NOW|RTLD_LOCAL);
    CHECK(video!=NULL,"Darling CoreVideo loads");
    id *alignment=video?dlsym(video,"kCVPixelBufferPlaneAlignmentKey"):NULL;
    CHECK(alignment && [*alignment isEqualToString:@"PlaneAlignment"],"plane-alignment key links and has the observed native value");
    if(alignment) {
        NSDictionary *attributes=[NSDictionary dictionaryWithObject:@64 forKey:*alignment];
        CHECK([[attributes objectForKey:@"PlaneAlignment"] intValue]==64,"constant works as an attributes dictionary key");
    }
    void *theme=dlopen("/System/Library/PrivateFrameworks/CoreThemeDefinition.framework/Versions/A/CoreThemeDefinition",RTLD_NOW|RTLD_LOCAL);
    CHECK(theme!=NULL,"Darling CoreThemeDefinition loads");
    id *domain=theme?dlsym(theme,"CoreThemeDefinitionErrorDomain"):NULL;
    CHECK(domain && [*domain isEqualToString:@"com.apple.CoreThemeDefinition.ErrorDomain"],"error domain links and has the observed native value");
    for(NSString *name in @[@"CoreThemeDocument",@"TDDistiller",@"TDNamedAssetImportInfo",@"TDThemeBitSource"]) {
        Class cls=NSClassFromString(name);
        id object=cls?[[cls alloc] init]:nil;
        CHECK(object!=nil,[name UTF8String]);
        [object release];
    }
    /* Classes stay registered until process exit; do not dlclose ObjC images. */
    [pool drain];return failures?1:0;
}
