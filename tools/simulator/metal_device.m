#include <Foundation/Foundation.h>
#include <Metal/Metal.h>
#include <dispatch/dispatch.h>
#include <dlfcn.h>
#include <objc/runtime.h>

static id<MTLDevice> device;
static dispatch_once_t initialize_device;

static id<MTLCommandQueue> queue_with_descriptor(id<MTLDevice> target, SEL selector,
                                                 MTLCommandQueueDescriptor *descriptor) NS_RETURNS_RETAINED;

static id<MTLCommandQueue> queue_with_descriptor(id<MTLDevice> target, SEL selector,
                                                 MTLCommandQueueDescriptor *descriptor) {
    (void)selector;
    NSUInteger limit = descriptor.maxCommandBufferCount;
    return limit ? [target newCommandQueueWithMaxCommandBufferCount:limit] : [target newCommandQueue];
}

static void open_device(void *context) {
    (void)context;
    void *bridge = dlopen("/usr/local/lib/libmacrun_xnu_cpu_metal.dylib", RTLD_NOW | RTLD_LOCAL);
    if (!bridge) {
        fprintf(stderr, "Simulator Metal plugin: %s\n", dlerror());
        return;
    }
    id<MTLDevice> (*open)(const char *, const char *, const char *, unsigned) =
        dlsym(bridge, "xnu_cpu_metal_open_device");
    if (open) device = open("host", NULL, NULL, 0);
    if (device) {
        // MTLSimImplementation constructs this descriptor from the guest queue request.
        class_addMethod(object_getClass(device), @selector(newCommandQueueWithDescriptor:),
                        (IMP)queue_with_descriptor, "@24@0:8@16");
    }
}

static id<MTLDevice> available_device(void) {
    dispatch_once_f(&initialize_device, NULL, open_device);
    return device;
}

id<MTLDevice> macrun_default_metal_device(void) {
    return [available_device() retain];
}

NSArray<id<MTLDevice>> *macrun_copy_metal_devices(void) {
    id<MTLDevice> candidate = available_device();
    Class array = objc_getClass("NSArray");
    return candidate ? [[array alloc] initWithObjects:&candidate count:1] : [[array alloc] init];
}

NSArray<id<MTLDevice>> *macrun_observe_metal_devices(id *observer, MTLDeviceNotificationHandler handler) {
    (void)handler;
    // The owned Vulkan device is fixed for the lifetime of a simulator task.
    if (observer) *observer = [[[objc_getClass("NSObject") alloc] init] autorelease];
    return macrun_copy_metal_devices();
}

void macrun_remove_metal_observer(id observer) {
    (void)observer;
}

id<MTLDevice> macrun_metal_device_with_registry_id(uint64_t registry_id) {
    id<MTLDevice> candidate = available_device();
    return candidate && candidate.registryID == registry_id ? [candidate retain] : nil;
}
