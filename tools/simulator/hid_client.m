// A macOS guest in the same bootstrap world as the owned CoreSimulator session.
// Wire fields and service protocol are documented in tools/simulator/input.md.
#import <Foundation/Foundation.h>
#include <dispatch/dispatch.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <objc/runtime.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdio.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>
#include <xpc/xpc.h>

static const char *service = "com.apple.coredevice.feature.remote.hid.digitizer";
static const char *framework = "/Library/Developer/PrivateFrameworks/CoreSimulator.framework/Versions/A/CoreSimulator";

@protocol Device
- (NSUInteger)state;
- (mach_port_t)lookup:(NSString *)service error:(NSError **)error;
@end

@protocol DeviceSet
- (NSDictionary<NSUUID *, id<Device>> *)devicesByUDID;
@end

@protocol ServiceContext
+ (id<ServiceContext>)sharedServiceContextForDeveloperDir:(NSString *)directory error:(NSError **)error;
- (id<DeviceSet>)defaultDeviceSetWithError:(NSError **)error;
@end

enum { Connect, TouchStart, TouchMove, TouchEnd, KeyDown, KeyUp, HomeDown, HomeUp };
typedef struct {
    uint32_t kind, usage;
    double x, y;
} Event;
_Static_assert(sizeof(Event) == 24, "relay event ABI");
static atomic_bool interrupted;

static NSString *ns_string(const char *value) {
    return [objc_getClass("NSString") stringWithUTF8String:value];
}

static id<Device> simulator_device(const char *developer, const char *uuid) {
    static void *framework_handle;
    if (!framework_handle) framework_handle = dlopen(framework, RTLD_NOW | RTLD_GLOBAL);
    if (!framework_handle) {
        fprintf(stderr, "CoreSimulator framework: %s\n", dlerror());
        return nil;
    }
    NSError *error = nil;
    Class<ServiceContext> cls = (Class<ServiceContext>)objc_getClass("SimServiceContext");
    NSUUID *identifier = [[[objc_getClass("NSUUID") alloc] initWithUUIDString:ns_string(uuid)] autorelease];
    if (!identifier) return nil;
    id<ServiceContext> context = [cls sharedServiceContextForDeveloperDir:ns_string(developer) error:&error];
    id<DeviceSet> set = [context defaultDeviceSetWithError:&error];
    id<Device> device = [set devicesByUDID][identifier];
    if (!device || [device state] != 3) { // SimDeviceStateBooted
        fprintf(stderr, "CoreSimulator device %s has not booted (%s)\n",
                uuid, [[error description] UTF8String] ?: "device not booted");
        return nil;
    }
    return device;
}

static xpc_connection_t open_digitizer(id<Device> device, unsigned char *status) {
    xpc_endpoint_t (*make_endpoint)(mach_port_t, uint64_t, uint64_t) =
        dlsym(RTLD_DEFAULT, "xpc_endpoint_create_mach_port_4sim");
    void (*enable_sim2host)(xpc_connection_t) =
        dlsym(RTLD_DEFAULT, "xpc_connection_enable_sim2host_4sim");
    if (!make_endpoint || !enable_sim2host) {
        *status = 'S';
        fprintf(stderr, "libxpc is missing Simulator endpoint APIs\n");
        return NULL;
    }
    NSError *error = nil;
    mach_port_t port = [device lookup:ns_string(service) error:&error];
    if (port == MACH_PORT_NULL) {
        *status = 'L';
        fprintf(stderr, "Simulator digitizer lookup: %s\n", [[error description] UTF8String] ?: "no port");
        return NULL;
    }
    xpc_endpoint_t endpoint = make_endpoint(port, 0, 0);
    if (!endpoint) {
        mach_port_deallocate(mach_task_self(), port);
        *status = 'E';
        return NULL;
    }
    xpc_connection_t connection = xpc_connection_create_from_endpoint(endpoint);
    xpc_release(endpoint);
    if (!connection) {
        *status = 'E';
        return NULL;
    }
    enable_sim2host(connection);
    atomic_store(&interrupted, false);
    xpc_connection_set_event_handler(connection, ^(xpc_object_t event) {
        if (xpc_get_type(event) == XPC_TYPE_ERROR)
            atomic_store(&interrupted, true);
    });
    xpc_connection_activate(connection);
    return connection;
}

static xpc_object_t envelope(Event event, bool barrier) {
    xpc_object_t payload = xpc_dictionary_create(NULL, NULL, 0);
    const char *type;
    if (event.kind >= TouchStart && event.kind <= TouchEnd) {
        type = "IndigoDigitizerEvent";
        xpc_object_t point = xpc_dictionary_create(NULL, NULL, 0);
        xpc_dictionary_set_double(point, "x", event.x);
        xpc_dictionary_set_double(point, "y", event.y);
        xpc_dictionary_set_value(payload, "pointOne", point);
        xpc_release(point);
        xpc_dictionary_set_uint64(payload, "eventType", event.kind - TouchStart);
        xpc_dictionary_set_uint64(payload, "edge", 0);
        xpc_dictionary_set_uint64(payload, "target", 0);
    } else if (event.kind == HomeDown || event.kind == HomeUp) {
        type = "IndigoButtonEvent";
        xpc_dictionary_set_uint64(payload, "usagePage", 0x0c);
        xpc_dictionary_set_uint64(payload, "usageCode", 0x40);
        xpc_dictionary_set_uint64(payload, "state", event.kind == HomeDown ? 1 : 2);
    } else {
        type = "IndigoKeyboardButtonEvent";
        xpc_dictionary_set_uint64(payload, "usageCode", event.usage);
        xpc_dictionary_set_uint64(payload, "state", event.kind == KeyDown ? 1 : 2);
    }
    xpc_object_t message = xpc_dictionary_create(NULL, NULL, 0);
    xpc_dictionary_set_string(message, "messageType", type);
    xpc_dictionary_set_string(message, "featureIdentifier", service);
    xpc_dictionary_set_bool(message, "isBarrier", barrier);
    xpc_dictionary_set_value(message, "payload", payload);
    xpc_release(payload);
    return message;
}

static bool daemon_replied(xpc_connection_t connection, int64_t seconds) {
    xpc_object_t message = envelope((Event){ .kind = KeyUp }, true);
    dispatch_semaphore_t reply_received = dispatch_semaphore_create(0);
    __block bool valid = false;
    // The block can outlive a timeout. Give it a separate semaphore reference.
    dispatch_retain(reply_received);
    xpc_connection_send_message_with_reply(connection, message,
        dispatch_get_global_queue(QOS_CLASS_DEFAULT, 0), ^(xpc_object_t reply) {
            valid = xpc_get_type(reply) == XPC_TYPE_DICTIONARY;
            dispatch_semaphore_signal(reply_received);
            dispatch_release(reply_received);
        });
    xpc_release(message);
    bool live = dispatch_semaphore_wait(reply_received,
        dispatch_time(DISPATCH_TIME_NOW, seconds * NSEC_PER_SEC)) == 0 && valid;
    dispatch_release(reply_received);
    return live && !atomic_load(&interrupted);
}

static void send_event(xpc_connection_t connection, Event event) {
    xpc_object_t message = envelope(event, false);
    xpc_connection_send_message(connection, message);
    xpc_release(message);
}

static bool transfer(int socket, void *buffer, size_t count, bool write_data) {
    unsigned char *bytes = buffer;
    while (count) {
        ssize_t result = write_data ? write(socket, bytes, count) : read(socket, bytes, count);
        if (result < 0 && errno == EINTR) continue;
        if (result <= 0) return false;
        bytes += result;
        count -= (size_t)result;
    }
    return true;
}

static int relay_socket(const char *path, pid_t expected) {
    struct sockaddr_un address = { .sun_family = AF_UNIX };
    size_t length = strlen(path);
    if (length >= sizeof(address.sun_path) || expected <= 0) return -1;
    memcpy(address.sun_path, path, length + 1);
    address.sun_len = (uint8_t)(offsetof(struct sockaddr_un, sun_path) + length + 1);
    int fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (fd < 0) return -1;
    fcntl(fd, F_SETNOSIGPIPE, 1);
    pid_t peer = 0;
    socklen_t size = sizeof(peer);
    if (connect(fd, (struct sockaddr *)&address, address.sun_len) != 0 ||
        getsockopt(fd, SOL_LOCAL, LOCAL_PEERPID, &peer, &size) != 0 || peer != expected) {
        close(fd);
        return -1;
    }
    return fd;
}

int main(int argc, const char **argv) {
    if (argc != 5) {
        fprintf(stderr, "usage: macrun-hid-client GUEST_SOCKET RELAY_PID DEVELOPER_DIR DEVICE_UDID\n");
        return 64;
    }
    int fd = relay_socket(argv[1], (pid_t)strtol(argv[2], NULL, 10));
    if (fd < 0) {
        fprintf(stderr, "Could not authenticate the owned Simulator input relay\n");
        return 65;
    }
    @autoreleasepool {
        xpc_connection_t connection = NULL;
        Event event, last_touch = {0};
        bool touching = false, home = false;
        bool pressed[256] = { false };
        while (transfer(fd, &event, sizeof(event), false)) {
            unsigned char status = 'Y';
            if (event.kind == Connect) {
                @autoreleasepool {
                    if (connection && atomic_load(&interrupted)) {
                        // A connection that has interrupted has lost its held state.
                        xpc_connection_cancel(connection);
                        xpc_release(connection);
                        connection = NULL;
                    }
                    if (!connection) {
                        id<Device> device = simulator_device(argv[3], argv[4]);
                        if (device) connection = open_digitizer(device, &status);
                        else status = 'B';
                    }
                    if (connection && !daemon_replied(connection, 30)) {
                        status = 'T';
                        // A cold daemon can still be opening its virtual
                        // devices. Keep that actual session for the next
                        // readiness probe; only an XPC interruption retires it.
                    }
                    if (connection) usleep(200000); // Let the live daemon open its HID devices.
                    touching = home = false;
                    memset(pressed, 0, sizeof(pressed));
                }
            } else if (!connection || atomic_load(&interrupted)) {
                status = 'I';
                // The relay will disconnect the viewer and establish a fresh XPC connection.
            } else if (event.kind >= TouchStart && event.kind <= TouchEnd &&
                       event.x >= 0 && event.x <= 1 && event.y >= 0 && event.y <= 1) {
                touching = event.kind != TouchEnd;
                last_touch = event;
                send_event(connection, event);
            } else if ((event.kind == KeyDown || event.kind == KeyUp) && event.usage > 0 && event.usage < 256) {
                pressed[event.usage] = event.kind == KeyDown;
                send_event(connection, event);
            } else if (event.kind == HomeDown || event.kind == HomeUp) {
                home = event.kind == HomeDown;
                send_event(connection, event);
            } else status = 'P';
            if (!transfer(fd, &status, sizeof(status), true)) break;
        }
        if (connection) {
            if (!atomic_load(&interrupted)) {
                if (touching) {
                    last_touch.kind = TouchEnd;
                    send_event(connection, last_touch);
                }
                for (unsigned i = 1; i < 256; ++i)
                    if (pressed[i]) send_event(connection, (Event){ .kind = KeyUp, .usage = i });
                if (home) send_event(connection, (Event){ .kind = HomeUp });
                // Queue an ordered last barrier so releases have a chance to drain.
                daemon_replied(connection, 4);
            }
            xpc_connection_cancel(connection);
            xpc_release(connection);
        }
    }
    close(fd);
    return 0;
}
