
typedef void *id;
typedef void *SEL;
#define CLASS ((id(*)(const char*))N_objc_getClass)
#define SELECTOR ((SEL(*)(const char*))N_sel_registerName)
#define MSG0 ((id(*)(id,SEL))N_objc_msgSend)
#define MSG1 ((id(*)(id,SEL,id))N_objc_msgSend)
#define GETCONTEXT ((id(*)(id,SEL,id,id*))N_objc_msgSend)
#define GETSET ((id(*)(id,SEL,id*))N_objc_msgSend)
#define BOOT ((void(*)(id,SEL,id,void*,void*))N_objc_msgSend)
#define INTEGER ((long(*)(id,SEL))N_objc_msgSend)
#define BOOLARG ((int(*)(id,SEL,id))N_objc_msgSend)
#define RETAIN ((id(*)(id))N_objc_retain)
#define STRING ((id(*)(void*,const char*,unsigned))N_CFStringCreateWithCString)
#define PRINT ((int(*)(const char*,...))N_printf)
#define FLUSH ((int(*)(void*))N_fflush)
#define EXIT ((void(*)(int))N_exit)
#define GETENV ((char*(*)(const char*))N_getenv)
static int compare(const char *a,const char *b) { while (*a && *a==*b) { a++; b++; } return (unsigned char)*a-(unsigned char)*b; }
#define COMPARE compare
#define QUEUE ((void*(*)(long,unsigned long))N_dispatch_get_global_queue)
#define ASYNC ((void(*)(void*,void*))N_dispatch_async)
#define MAIN ((void(*)(void))N_dispatch_main)
struct descriptor { unsigned long reserved,size; const char *signature; };
struct block { void *isa; int flags,reserved; void (*invoke)(void*); struct descriptor *descriptor; };
static const char *requested_device;
static id retained_context,retained_set,retained_device;
static struct descriptor start_descriptor={0,sizeof(struct block),"v8@?0"};
static struct descriptor completion_descriptor={0,sizeof(struct block),"v16@?0@8"};
static void report_error(const char *step,id error,int status) {
    long code=error ? INTEGER(error,SELECTOR("code")) : 0;
    id description=error ? MSG0(error,SELECTOR("localizedDescription")) : 0;
    const char *text=description ? (const char*)MSG0(description,SELECTOR("UTF8String")) : "No error object";
    PRINT("NATIVE_ASYNC_ERROR step=%s code=%ld description=%s\n",step,code,text); FLUSH(0);
    EXIT(status);
}
static void completed(void *block,id error) {
    if (error) report_error("boot_completion",error,60);
    PRINT("NATIVE_ASYNC_BOOT_CALLBACK_OK device=%s\n",requested_device); FLUSH(0);
    /* Keep the real native client and its connection alive for the UI session. */
}
static struct block completion_block={(void*)N__NSConcreteGlobalBlock,(1<<28)|(1<<30),0,(void(*)(void*))completed,&completion_descriptor};
static void start(void *block) {
    const char *developer=GETENV("DEVELOPER_DIR");
    if (!developer || !developer[0]) { PRINT("Missing DEVELOPER_DIR\n"); FLUSH(0); EXIT(61); }
    id error=0;
    id directory=STRING(0,developer,0x08000100);
    retained_context=RETAIN(GETCONTEXT(CLASS("SimServiceContext"),SELECTOR("sharedServiceContextForDeveloperDir:error:"),directory,&error));
    if (!retained_context || error) report_error("service_context",error,62);
    retained_set=RETAIN(GETSET(retained_context,SELECTOR("defaultDeviceSetWithError:"),&error));
    if (!retained_set || error) report_error("default_device_set",error,63);
    id text=STRING(0,requested_device,0x08000100);
    id uuid=MSG1(MSG0(CLASS("NSUUID"),SELECTOR("alloc")),SELECTOR("initWithUUIDString:"),text);
    id devices=MSG0(retained_set,SELECTOR("devicesByUDID"));
    retained_device=RETAIN(MSG1(devices,SELECTOR("objectForKey:"),uuid));
    if (!retained_device) { PRINT("Requested original device was not found\n"); FLUSH(0); EXIT(64); }
    id actual=MSG0(MSG0(retained_device,SELECTOR("UDID")),SELECTOR("UUIDString"));
    if (!BOOLARG(actual,SELECTOR("isEqualToString:"),text)) EXIT(65);
    id options=MSG0(CLASS("NSDictionary"),SELECTOR("new"));
    PRINT("NATIVE_ASYNC_BOOT_REQUEST device=%s\n",requested_device); FLUSH(0);
    BOOT(retained_device,SELECTOR("bootAsyncWithOptions:completionQueue:completionHandler:"),options,QUEUE(0,0),&completion_block);
    PRINT("NATIVE_ASYNC_BOOT_QUEUED device=%s\n",requested_device); FLUSH(0);
}
static struct block start_block={(void*)N__NSConcreteGlobalBlock,(1<<28)|(1<<30),0,start,&start_descriptor};
int main(int argc,char **argv) {
    if (argc==2 && !COMPARE(argv[1],"--probe")) {
        id cls=CLASS("SimDevice");
        void *method=((void*(*)(id,SEL))N_class_getInstanceMethod)(cls,SELECTOR("bootAsyncWithOptions:completionQueue:completionHandler:"));
        const char *encoding=method ? ((const char*(*)(void*))N_method_getTypeEncoding)(method) : 0;
        PRINT("NATIVE_ASYNC_API class=%p encoding=%s\n",cls,encoding ? encoding : "missing"); FLUSH(0);
        return cls && encoding && encoding[0]=='v' && CLASS("SimServiceContext") ? 0 : 66;
    }
    if (argc!=3 || COMPARE(argv[1],"--device")) return 67;
    requested_device=argv[2];
    ASYNC(QUEUE(0,0),&start_block);
    MAIN();
    return 68;
}
