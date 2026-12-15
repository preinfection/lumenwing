/* Our transport/render driver. All layer decoding and pixel drawing run in
 * unmodified Apple QuartzCore. No AppKit, replacement controls or host art. */
typedef unsigned int u32; typedef unsigned long u64;
typedef struct {double x,y,w,h;} Rect;
static void *(*sym)(void*,const char*);
static long sys(long n,long a,long b,long c,long d,long e,long f,int *failed){
 register long x0 __asm__("x0")=a,x1 __asm__("x1")=b,x2 __asm__("x2")=c,x3 __asm__("x3")=d,x4 __asm__("x4")=e,x5 __asm__("x5")=f,x16 __asm__("x16")=n;long carry;
 __asm__ volatile("svc #0x80\ncset %[c],cs":[c]"=r"(carry),"+r"(x0),"+r"(x1),"+r"(x2),"+r"(x3),"+r"(x4),"+r"(x5),"+r"(x16)::"memory","cc");*failed=carry;return x0;
}
static void wait_packet(unsigned microseconds,int(*sleep_)(unsigned)){
#if EVENT_SOURCE_WAIT
 int error;sys(32755,microseconds,0,0,0,0,0,&error);
#else
 sleep_(microseconds);
#endif
}
/* The host acts on complete lines. Each marker needs one guest/host write,
 * including its numbers, instead of one transition per field. */
static char log_line[512];
static unsigned log_size;
static void say(const char*s){
 while(*s){
  char ch=*s++;log_line[log_size++]=ch;
  if(ch=='\n'||log_size==sizeof(log_line)){
   int error;sys(4,1,(long)log_line,log_size,0,0,0,&error);log_size=0;
  }
 }
}
static void number(u64 v){char s[24];int i=23;s[i]=0;do{s[--i]='0'+v%10;v/=10;}while(v);say(s+i);}
static void value(const char*k,u64 v){say(k);number(v);say("\n");}
static void *need(void*l,const char*n){void*p=sym(l,n);if(!p){say("MISSING ");say(n);say("\n");}return p;}
/* r68: a commit's image can be a real IOSurface. This process makes its own real one, same shape and bytes, and sends its port as real QuartzCore sent the source's.
 * Each stays alive here for good: the surface must outlast the commit, and QuartzCore holds no promise to keep the ref we would release. Exit codes as in the companion's driver_stops. */
static void *cf_lib,*surface_lib;
static int surface_number(void*d,void*key,u32 number){
 void*(*create)(void*,long,const void*)=need(cf_lib,"CFNumberCreate");void(*set)(void*,void*,void*)=need(cf_lib,"CFDictionarySetValue");void(*release)(void*)=need(cf_lib,"CFRelease");
 if(!create||!set||!release||!key)return 1;int n=(int)number;void*value=create(0,3,&n);if(!value)return 1;set(d,*(void**)key,value);release(value);return 0;
}
/* r72: a commit's sync request. This process makes its own send-once right for its own real server to answer; the source's own waiter was answered when the commit was accepted. */
static int sync_port(u32 task,u32*port,void*lib){
 int(*allocate)(u32,int,u32*)=need(lib,"mach_port_allocate");int(*insert)(u32,u32,u32,u32)=need(lib,"mach_port_insert_right");
 if(!allocate||!insert||allocate(task,1,port)||insert(task,*port,*port,21))return 121;
 return 0;
}
/* A captured context client port is an endpoint identity, not pixel storage.
 * Register a real receive/send endpoint on the corresponding native context,
 * using the same 40205 setup message sent by the source's QuartzCore. */
static int context_client_port(u32 task,u32 server,u32*port,void*lib){
 int(*allocate)(u32,int,u32*)=need(lib,"mach_port_allocate");int(*insert)(u32,u32,u32,u32)=need(lib,"mach_port_insert_right");
 int(*task_name)(u32,int,u32*)=need(lib,"task_name_for_pid");int(*getpid_)(void)=need(lib,"getpid");
 int(*mach)(void*,int,u32,u32,u32,u32,u32)=need(lib,"mach_msg");
 u32 name=0;if(!allocate||!insert||!task_name||!getpid_||!mach)return 140;
 if(allocate(task,1,port)||insert(task,*port,*port,20)||task_name(task,getpid_(),&name))return 141;
 u32 message[16]={0x80000013u,64,server,0,0,40205,3,name,0,19u<<16,*port,0,19u<<16,0,0,19u<<16};
 if(mach(message,1,64,0,0,0,0))return 142;
 return 0;
}
static int surface_port(unsigned char*record,u64 size,void*(*copy)(void*,const void*,u64),u32*port){
 u32*f=(u32*)record;if(size<24||f[5]!=size-24||f[0]==0||f[1]==0)return 117;
 void*(*make)(void*,long,void*,void*)=need(cf_lib,"CFDictionaryCreateMutable");void*keys=need(cf_lib,"kCFTypeDictionaryKeyCallBacks"),*values=need(cf_lib,"kCFTypeDictionaryValueCallBacks");
 void*(*create)(void*)=need(surface_lib,"IOSurfaceCreate");void*(*base)(void*)=need(surface_lib,"IOSurfaceGetBaseAddress");u64(*row)(void*)=need(surface_lib,"IOSurfaceGetBytesPerRow");u64(*total)(void*)=need(surface_lib,"IOSurfaceGetAllocSize");
 int(*lock)(void*,u32,u32*)=need(surface_lib,"IOSurfaceLock");int(*unlock)(void*,u32,u32*)=need(surface_lib,"IOSurfaceUnlock");u32(*mach_port)(void*)=need(surface_lib,"IOSurfaceCreateMachPort");void(*release)(void*)=need(cf_lib,"CFRelease");
 if(!make||!keys||!values||!create||!base||!row||!total||!lock||!unlock||!mach_port||!release)return 116;
 void*d=make(0,0,keys,values);if(!d)return 116;
 if(surface_number(d,need(surface_lib,"kIOSurfaceWidth"),f[0])||surface_number(d,need(surface_lib,"kIOSurfaceHeight"),f[1])||surface_number(d,need(surface_lib,"kIOSurfaceBytesPerRow"),f[2])
  ||surface_number(d,need(surface_lib,"kIOSurfacePixelFormat"),f[3])||surface_number(d,need(surface_lib,"kIOSurfaceBytesPerElement"),f[4])||surface_number(d,need(surface_lib,"kIOSurfaceAllocSize"),f[5]))return 116;
 void*s=create(d);release(d);if(!s)return 118;
 if(row(s)!=f[2]||total(s)<f[5])return 119;
 u32 seed=0;if(lock(s,0,&seed))return 119;copy(base(s),record+24,f[5]);unlock(s,0,&seed);
 *port=mach_port(s);return *port?0:120;
}
#ifndef DISPLAY_MODE
#define DISPLAY_MODE 0
#endif
#if DISPLAY_MODE
#define DRAW_CONTEXT display_native
#define CLIENT_PORT(src,e) do{int ck;FIND_CONTEXT(src,ck);if(!nclient[ck]){int stop=context_client_port(*task,nport[ck],&nclient[ck],lib);if(stop)return stop;}e=nclient[ck];}while(0)
/* The native context for one source window context: an existing one, the first (unassigned) slot, or a new native context with its own port. */
#define FIND_CONTEXT(src,k) do{k=-1;for(int i_=0;i_<ncount;i_++)if(nsrc[i_]==(src)){k=i_;break;} \
  if(k<0){if(ncount==1&&nsrc[0]==0)k=0;else{if(ncount>=64)return 128;void*c_=newctx(0);if(!c_)return 128;u32 p_=ctxport(c_);if(!p_||insert(*task,p_,p_,20))return 128; \
   nctx[ncount]=c_;nport[ncount]=p_;k=ncount++;}nsrc[k]=(src);}}while(0)
#else
#define DRAW_CONTEXT ctx
#define CLIENT_PORT(src,e) do{if((src)!=source_context)return 143;if(!single_client){int stop=context_client_port(*task,port,&single_client,lib);if(stop)return stop;}e=single_client;}while(0)
#endif
int main(void){
 void *(*dlopen_)(const char*,int)=(void*)N_dlopen;sym=(void*)N_dlsym;
 void *lib=dlopen_("/usr/lib/libSystem.B.dylib",1),*qc=dlopen_("/System/Library/Frameworks/QuartzCore.framework/Versions/A/QuartzCore",1);if(!lib||!qc)return 90;
 cf_lib=dlopen_("/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation",1);surface_lib=dlopen_("/System/Library/Frameworks/IOSurface.framework/Versions/A/IOSurface",1);if(!cf_lib||!surface_lib)return 90;
 void*(*copy_)(void*,const void*,u64)=need(lib,"memcpy");if(!copy_)return 91;
 int(*open_)(const char*,int,...)=need(lib,"open");long(*read_)(int,void*,u64)=need(lib,"read");int(*close_)(int)=need(lib,"close");
 void*(*alloc)(u64,u64)=need(lib,"calloc");void(*free_)(void*)=need(lib,"free");void*(*clear_)(void*,int,u64)=need(lib,"memset");int(*sleep_)(u32)=need(lib,"usleep");u32*task=need(lib,"mach_task_self_");
 int(*vm_alloc)(u32,u64*,u64,int)=need(lib,"vm_allocate");int(*vm_free)(u32,u64,u64)=need(lib,"vm_deallocate");
 int(*entry)(u32,u64*,u64,int,u32*,u32)=need(lib,"mach_make_memory_entry_64");int(*insert)(u32,u32,u32,u32)=need(lib,"mach_port_insert_right");
 int(*mach)(void*,int,u32,u32,u32,u32,u32)=need(lib,"mach_msg");void(*start)(void)=need(qc,"CARenderServerStart");void*(*newctx)(void*)=need(qc,"CARenderContextNew");
 u32(*ctxport)(void*)=need(qc,"CARenderContextGetServerPort");u32(*ctxid)(void*)=need(qc,"CARenderContextGetId");u32(*seed)(void*)=need(qc,"CARenderContextGetCommitSeed");void*(*root)(void*)=need(qc,"CARenderContextGetRootLayer");
 double(*now)(void)=need(qc,"CACurrentMediaTime");void*callbacks=need(qc,"kCARenderSoftwareCallbacks");void*(*make)(void*,void*,long)=need(qc,"CARenderOGLNew");
 void(*dest)(void*,void*,long,u64,void*,long,int,int,int,int)=need(qc,"CARenderSoftwareSetDestination");void*(*begin)(void*,u64,double,void*,unsigned,void*)=need(qc,"CARenderUpdateBegin");
 void(*add)(void*,void*)=need(qc,"CARenderUpdateAddContext");void(*added)(void*)=need(qc,"CARenderUpdateAddedAllContexts");void(*rect)(void*,const Rect*)=need(qc,"CARenderUpdateAddRect");void(*render)(void*,void*)=need(qc,"CARenderOGLRender");void(*finish)(void*)=need(qc,"CARenderUpdateFinish");
#if RENDER_SEED_MODE
 u32(*update_seed)(void*)=need(qc,"CARenderUpdateGetSeed");if(!update_seed)return 123;
#endif
 if(!open_||!read_||!close_||!alloc||!free_||!clear_||!sleep_||!task||!vm_alloc||!vm_free||!entry||!insert||!mach||!start||!newctx||!ctxport||!ctxid||!seed||!root||!now||!callbacks||!make||!dest||!begin||!add||!added||!rect||!render||!finish)return 91;
 start();void*ctx=newctx(0);if(!ctx)return 92;u32 port=ctxport(ctx);if(!port||insert(*task,port,port,20))return 93;
 void*renderer=make(callbacks,0,0);if(!renderer)return 94;
 unsigned char*pixels=alloc(WIDTH*HEIGHT,4);void*storage=alloc(1,1<<20);void*stamp=alloc(1,128);unsigned char*message=alloc(1,8*1024*1024+8192);
 if(!pixels||!storage||!stamp||!message)return 95;
 Rect bounds={0,0,WIDTH,HEIGHT};dest(renderer,pixels,WIDTH*4,32,0,0,0,0,WIDTH,HEIGHT);
 void *behind_native=0;
#if DISPLAY_MODE
 /* The whole display, composed as a WindowServer composes it: each source window context is applied to its own native context
  * (commits keep their own context), and one local display context holds a real CALayerHost per ordered window, at the window's
  * place in the server's published layout (/codex-live/layout.bin), bottom to top. Original Apple CALayerHost and CARenderOGLRender
  * draw it; no pixels come from here. CA geometry is bottom-left, the layout top-left: y is converted. */
 void*nctx[64];u32 nsrc[64],nport[64];int ncount=1;nctx[0]=ctx;nsrc[0]=0;nport[0]=port;u32 layout_serial=0;
 void *d_objc=dlopen_("/usr/lib/libobjc.A.dylib",1);if(!d_objc)return 127;
 void*(*d_sel)(const char*)=need(d_objc,"sel_registerName");void*(*d_cls)(const char*)=need(d_objc,"objc_getClass");void*d_send=need(d_objc,"objc_msgSend");
 if(!d_sel||!d_cls||!d_send)return 127;
 typedef struct {double x,y;} DPoint;
 #define D0(o,n) ((void*(*)(void*,void*))d_send)(o,d_sel(n))
 #define D1(o,n,a) ((void*(*)(void*,void*,void*))d_send)(o,d_sel(n),a)
 #define DB(o,n,a) ((void(*)(void*,void*,int))d_send)(o,d_sel(n),a)
 #define DU(o,n,a) ((void(*)(void*,void*,u32))d_send)(o,d_sel(n),a)
 #define DR(o,n,a) ((void(*)(void*,void*,Rect))d_send)(o,d_sel(n),a)
 #define DP(o,n,a) ((void(*)(void*,void*,DPoint))d_send)(o,d_sel(n),a)
 if(!d_cls("CALayerHost"))return 127;
 D0(d_cls("CATransaction"),"begin");DB(d_cls("CATransaction"),"setDisableActions:",1);
 void*display=D0(d_cls("CALayer"),"layer");DR(display,"setBounds:",bounds);DP(display,"setPosition:",((DPoint){WIDTH/2.0,HEIGHT/2.0}));
 { /* the desktop behind every window: a plain grey (DISPLAY_BACKGROUND), as an empty macOS desktop has a colour, not an Apple picture */
  void*d_cg=dlopen_("/System/Library/Frameworks/CoreGraphics.framework/Versions/A/CoreGraphics",1);void*(*d_rgb)(double,double,double,double)=d_cg?need(d_cg,"CGColorCreateSRGB"):0;
  if(!d_rgb)return 127;D1(display,"setBackgroundColor:",d_rgb(DISPLAY_BACKGROUND,DISPLAY_BACKGROUND,DISPLAY_BACKGROUND,1.0));}
 void*display_context=D0(d_cls("CAContext"),"localContext");if(!display_context)return 127;D1(display_context,"setLayer:",display);
 D0(d_cls("CATransaction"),"commit");D0(d_cls("CATransaction"),"flush");
 void*display_native=D0(display_context,"renderContext");if(!display_native)return 127;
 value("LIVE_DISPLAY_CONTEXT=",ctxid(display_native));
#endif
#if BEHIND_ENABLED
 /* A configured compositor backing, drawn by original Apple CALayer code on
  * its own real context. It is NOT an invented Xcode view or button. */
 void *objc=dlopen_("/usr/lib/libobjc.A.dylib",1),*cg=dlopen_("/System/Library/Frameworks/CoreGraphics.framework/Versions/A/CoreGraphics",1);
 void*(*sel)(const char*)=need(objc,"sel_registerName");void*(*cls)(const char*)=need(objc,"objc_getClass");void*send=need(objc,"objc_msgSend");void*(*rgb)(double,double,double,double)=need(cg,"CGColorCreateSRGB");
 if(!objc||!cg||!sel||!cls||!send||!rgb)return 111;
 #define M0(o,n) ((void*(*)(void*,void*))send)(o,sel(n))
 #define M1(o,n,a) ((void*(*)(void*,void*,void*))send)(o,sel(n),a)
 typedef struct {double x,y;} Point;
 M0(cls("CATransaction"),"begin");void*behind=M0(cls("CALayer"),"layer");
 ((void(*)(void*,void*,Rect))send)(behind,sel("setBounds:"),bounds);
 ((void(*)(void*,void*,Point))send)(behind,sel("setPosition:"),(Point){WIDTH/2.0,HEIGHT/2.0});
 M1(behind,"setBackgroundColor:",rgb(BEHIND_GREY,BEHIND_GREY,BEHIND_GREY,1.0));
 void*behind_context=M0(cls("CAContext"),"localContext");if(!behind_context)return 112;M1(behind_context,"setLayer:",behind);
 M0(cls("CATransaction"),"commit");M0(cls("CATransaction"),"flush");behind_native=M0(behind_context,"renderContext");if(!behind_native)return 113;
#endif
 void(*show)(void*)=need(qc,"CARenderShow");
#if DAMAGE_ONLY
 Rect(*changed)(void*)=need(qc,"CARenderUpdateGetBounds");if(!changed)return 116;
#if NATIVE_DAMAGE_REGION
 void*graphics=dlopen_("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics",1);if(!graphics)return 124;
 void*(*copy_region)(void*)=need(qc,"CARenderUpdateCopyRegion");
 int(*region_bounds)(void*,Rect*)=need(graphics,"CGSGetRegionBounds");
 int(*release_region)(void*)=need(graphics,"CGSReleaseRegion");
 if(!copy_region||!region_bounds||!release_region)return 124;
#if SKIP_IDLE_RENDERS
 double(*next_time)(void*)=need(qc,"CARenderUpdateGetNextTime");if(!next_time)return 126;
#endif
#endif
 int drawn_once=0;
 int last_drawn_static=0; /* the last drawn update had no pending animation (SKIP_IDLE_RENDERS) */
#if SKIP_HIDDEN_DRAWS
 /* Display mode: the source contexts the current layout shows. A transaction for any other context (a window that is
  * not ordered in) is applied, in order, but cannot change a displayed pixel, so it alone does not pay for a full
  * display draw. Measured 2026-12-06 on live Xcode: 4 of every 5 transactions were empty commits to unordered windows,
  * each costing a ~95 ms draw and readback, so the renderer fell up to 21 s behind and a click showed 14 s late. */
 u32 shown[64];u32 shown_n=0;int layout_dirty=1;int last_animating=1;
 int pending_visible=0;
 double(*hidden_next_time)(void*)=need(qc,"CARenderUpdateGetNextTime");if(!hidden_next_time)return 129;
#endif
#endif
 u32 nclient[64]={0},single_client=0;
 value("LIVE_NATIVE_CONTEXT=",ctxid(ctx));say("LIVE_READY\n");u32 expected=1,source_context=0;u64 retained_source_bytes=0;
 unsigned packet_wait=POLL_PACKET_US;
 unsigned group_count=0;double group_started=0;
 u32 previous_render_seed=0;
 for(;;){
  int fd=open_("/codex-live/next.bin",0);
  if(fd<0){wait_packet(packet_wait,sleep_);if(packet_wait<POLL_IDLE_US)packet_wait*=2;if(packet_wait>POLL_IDLE_US)packet_wait=POLL_IDLE_US;continue;}
  u32 h[8];long got=read_(fd,h,sizeof(h));if(got!=sizeof(h)){close_(fd);return 96;}
  if(h[0]!=0x4d524341||(h[1]!=1&&h[1]!=2)){close_(fd);return 97;}
  if(h[2]==0){close_(fd);say("LIVE_DONE\n");return 42;}
  if(h[2]<expected){close_(fd);wait_packet(packet_wait,sleep_);if(packet_wait<POLL_IDLE_US)packet_wait*=2;if(packet_wait>POLL_IDLE_US)packet_wait=POLL_IDLE_US;continue;}
  if(h[2]!=expected||h[5]!=WIDTH||h[6]!=HEIGHT||h[7]<1||h[7]>128){close_(fd);return 98;}
  packet_wait=POLL_PACKET_US;
#if DISPLAY_MODE
  {int k;FIND_CONTEXT(h[4],k);ctx=nctx[k];port=nport[k];}source_context=h[4];
  {int lf=open_("/codex-live/layout.bin",0);
   if(lf>=0){u32 lh[3];
    if(read_(lf,lh,12)==12&&lh[0]==0x5459414c&&lh[2]<=64&&lh[1]!=layout_serial){
     u32 e[5*64];long want=(long)lh[2]*20;
     if(read_(lf,e,want)==want){
      layout_serial=lh[1];
#if SKIP_HIDDEN_DRAWS
      shown_n=lh[2];for(u32 i=0;i<lh[2];i++)shown[i]=e[i*5];layout_dirty=1;
#endif
      D0(d_cls("CATransaction"),"begin");DB(d_cls("CATransaction"),"setDisableActions:",1);
      D1(display,"setSublayers:",(void*)0);
      for(u32 i=0;i<lh[2];i++){
       int k;FIND_CONTEXT(e[i*5],k);
       void*host=D0(d_cls("CALayerHost"),"layer");DU(host,"setContextId:",ctxid(nctx[k]));
       DR(host,"setBounds:",((Rect){0,0,(double)e[i*5+3],(double)e[i*5+4]}));
#if DISPLAY_ATLAS
       DB(host,"setMasksToBounds:",1);
#endif
       DP(host,"setAnchorPoint:",((DPoint){0,0}));
       DP(host,"setPosition:",((DPoint){(double)(int)e[i*5+1],(double)HEIGHT-(double)(int)e[i*5+2]-(double)e[i*5+4]}));
       D1(display,"addSublayer:",host);
      }
      D0(d_cls("CATransaction"),"commit");D0(d_cls("CATransaction"),"flush");
      say("LIVE_LAYOUT=");number(lh[1]);say(",");number(lh[2]);say("\n");
     }
    }
    close_(lf);
   }
  }
#else
  if(source_context&&source_context!=h[4])return 99;source_context=h[4];
#endif
  u64 addr[128],size[128];u32 kind[128];int inline_in_message=0;int content_update=0;
  for(u32 i=0;i<h[7];i++){
   u32 item[2];if(read_(fd,item,8)!=8||item[0]>6||!item[1]||item[1]>64*1024*1024)return 100;
   if(item[0]==0||item[0]==3)content_update=1; /* new backing-store or surface pixels: invisible to CA damage */
   if(item[0]==0||item[0]==3){retained_source_bytes+=(item[1]+16383u)&~16383u;if(retained_source_bytes>512ul*1024*1024){say("LIVE_RETAINED_MEMORY_LIMIT\n");return 110;}}
   kind[i]=item[0];size[i]=item[1];addr[i]=0;
   if(i==0&&h[7]==1&&kind[0]==2){
    /* There are no descriptors ahead of this small commit's inline body.
     * Read directly into the reusable Mach message, with no VM map or copy. */
    if(size[0]<12||size[0]>8*1024*1024)return 103;
    addr[0]=(u64)(message+24);inline_in_message=1;
   }else if(vm_alloc(*task,&addr[i],size[i],1))return 101;
   u64 n=0;while(n<size[i]){long r=read_(fd,(void*)(addr[i]+n),size[i]-n);if(r<=0)return 102;n+=r;}
  }
  u32 patches=0;
  if(h[1]==2){
   if(read_(fd,&patches,4)!=4||patches>256)return 114;
   for(u32 i=0;i<patches;i++){u32 offset;if(read_(fd,&offset,4)!=4||offset+4>size[0]||*(u32*)(addr[0]+offset)!=source_context)return 115;*(u32*)(addr[0]+offset)=ctxid(ctx);}
  }
  close_(fd);value("LIVE_PORTAL_RELOCATIONS=",patches);u32 previous=seed(ctx);u32*mh=(u32*)message;unsigned char*d;
  int retimed=0;
  double frame_time=0;
#if REPLAY_RECORDED_FRAME_TIME
  /* Replay diagnostic only: compare original QuartzCore at the same recorded
   * transaction time despite different host run speeds. Never live FPS data. */
  u64 recorded_offset=(kind[0]==2&&h[7]==1)?12:8;
  if((kind[0]!=1&&kind[0]!=2)||size[0]<recorded_offset+sizeof(double))return 126;
  copy_(&frame_time,(void*)(addr[0]+recorded_offset),sizeof(frame_time));
  if(!__builtin_isfinite(frame_time)||frame_time<=0)return 126;
#endif
#if APPLY_FUTURE_COMMITS_NOW
  /* Saved transactions can outlive the monotonic clock that produced them.
   * Adjust the scheduling header in this private replay copy only. A simple
   * 40002 has an extra leading word; complex 40002 and 40003 do not. */
  u64 time_offset=(kind[0]==2&&h[7]==1)?12:8;
  if((kind[0]==1||kind[0]==2)&&size[0]>=time_offset+sizeof(double)){
   void*field=(void*)(addr[0]+time_offset);
   double source_time,local_time=now();
   copy_(&source_time,field,sizeof(source_time));
   if(__builtin_isfinite(source_time)&&source_time>local_time){
    copy_(field,&local_time,sizeof(local_time));retimed=1;
   }
  }
#endif
  mh[2]=port;mh[3]=0;mh[4]=0;
  if(kind[0]==2){
   /* r53: 40002 can carry descriptors, as a complex message: header, count, descriptors, then the stream. Its id is then at +4, not +8. */
   u32 extra=h[7]-1;if(size[0]<12||size[0]>8*1024*1024)return 103;mh[0]=(extra?0x80000000u:0)|19;mh[5]=40002;d=message+24;
   if(extra){mh[6]=extra;d=message+28;
    for(u32 i=1;i<h[7];i++){
     if(kind[i]==1){*(u64*)d=addr[i];d[8]=0;d[9]=1;d[10]=0;d[11]=1;*(u32*)(d+12)=size[i];d+=16;}
     else if(kind[i]==0){u64 n=size[i];u32 e=0;if(entry(*task,&n,addr[i],0x400003,&e,0))return 105;*(u32*)d=e;*(u32*)(d+4)=0;*(u32*)(d+8)=17u<<16;d+=12;}
     else if(kind[i]==3){u32 e=0;int stop=surface_port((unsigned char*)addr[i],size[i],copy_,&e);if(stop)return stop;*(u32*)d=e;*(u32*)(d+4)=0;*(u32*)(d+8)=17u<<16;d+=12;}
     else if(kind[i]==4){u32 e=0;int stop=sync_port(*task,&e,lib);if(stop)return stop;*(u32*)d=e;*(u32*)(d+4)=0;*(u32*)(d+8)=18u<<16;d+=12;}
     else if(kind[i]==5){*(u32*)d=0;*(u32*)(d+4)=0;*(u32*)(d+8)=17u<<16;d+=12;} /* MACH_PORT_NULL, as the source commit sent it */
     else if(kind[i]==6){if(size[i]!=4||!*(u32*)addr[i])return 144;u32 e;CLIENT_PORT(*(u32*)addr[i],e);*(u32*)d=e;*(u32*)(d+4)=0;*(u32*)(d+8)=19u<<16;d+=12;}
     else return 106;
    }
   }
   if(!inline_in_message)copy_(d,(const void*)addr[0],size[0]);
   *(u32*)(d+(extra?4:8))=ctxid(ctx);d+=size[0];
  }else{
   if(kind[0]!=1||size[0]<8)return 104;*(u32*)(addr[0]+4)=ctxid(ctx);
   mh[0]=0x80000000u|19;mh[5]=40003;mh[6]=h[7];d=message+28;
   for(u32 i=0;i<h[7];i++){
    if(kind[i]==1){*(u64*)d=addr[i];d[8]=0;d[9]=1;d[10]=0;d[11]=1;*(u32*)(d+12)=size[i];d+=16;}
    else if(kind[i]==0){u64 n=size[i];u32 e=0;if(entry(*task,&n,addr[i],0x400003,&e,0))return 105;*(u32*)d=e;*(u32*)(d+4)=0;*(u32*)(d+8)=17u<<16;d+=12;}
    else if(kind[i]==3){u32 e=0;int stop=surface_port((unsigned char*)addr[i],size[i],copy_,&e);if(stop)return stop;*(u32*)d=e;*(u32*)(d+4)=0;*(u32*)(d+8)=17u<<16;d+=12;}
    else if(kind[i]==4){u32 e=0;int stop=sync_port(*task,&e,lib);if(stop)return stop;*(u32*)d=e;*(u32*)(d+4)=0;*(u32*)(d+8)=18u<<16;d+=12;}
     else if(kind[i]==5){*(u32*)d=0;*(u32*)(d+4)=0;*(u32*)(d+8)=17u<<16;d+=12;} /* MACH_PORT_NULL, as the source commit sent it */
     else if(kind[i]==6){if(size[i]!=4||!*(u32*)addr[i])return 144;u32 e;CLIENT_PORT(*(u32*)addr[i],e);*(u32*)d=e;*(u32*)(d+4)=0;*(u32*)(d+8)=19u<<16;d+=12;}
    else return 106;
   }
  }
  mh[1]=(u32)((d-message+3)&~3ul);int sent=mach(message,1,mh[1],0,0,0,0);if(sent){value("LIVE_SEND_ERROR=",sent);return 107;}
  u32 current=seed(ctx);double deadline=now()+20.0;unsigned seed_wait=POLL_SEED_US;
  if(current==previous){
   /* Sending makes the native server runnable. Give it the CPU before
    * paying for a timed wait; future transactions still follow its timer. */
   int error;sys(-61,0,0,0,0,0,0,&error);current=seed(ctx);
  }
  while(current==previous&&now()<deadline){
   sleep_(seed_wait);current=seed(ctx);
   if(seed_wait<50000)seed_wait*=2;
   if(seed_wait>50000)seed_wait=50000;
  }
  if(current==previous){say("LIVE_COMMIT_TIMEOUT\n");return 108;}
  say("LIVE_APPLIED=");number(h[2]);say(",");number(h[3]);say(",");number(source_context);say(",");number(current);say(",");number(root(ctx)!=0);say(",");number(retimed);say("\n");
  int draw_now=1;
#if CATCHUP_BEFORE > 0
  /* Restore the same source's full layer state after a viewer restart.
   * Only the historical presentations are suppressed, never the commits. */
  if(h[3]<CATCHUP_BEFORE)draw_now=0;
#endif
#if COALESCE_COMMITS > 1
  /* Always apply in order. A popup can enqueue eight contexts per update.
   * For larger opt-in batches allow up to 180 ms of application work before
   * drawing. An empty queue always flushes immediately. No waiting for input. */
  const double batch_seconds = COALESCE_COMMITS > 8 ? 0.180 : 0.016666667;
  if(!group_count)group_started=now();group_count++;
  if(root(DRAW_CONTEXT)&&group_count<COALESCE_COMMITS&&now()-group_started<batch_seconds){
   int policy=open_("/codex-live/render-policy",0);u32 ready=0;
   if(policy>=0){long count=read_(policy,&ready,4);close_(policy);if(count!=4)return 122;}
   if(ready)draw_now=0;
  }
#endif
#if SKIP_HIDDEN_DRAWS
  /* Not shown, layout unchanged since the last draw: skip this draw when nothing on screen is animating (the pixels
   * would be identical) or when the next transaction is already queued (a draw follows at once). Otherwise draw, so a
   * displayed animation keeps advancing while the source commits only to hidden windows. */
  /* A visible transaction may have deferred its draw to this commit.
   * A trailing hidden commit must flush it even when nothing animates. */
  int visible=0;for(u32 i=0;i<shown_n;i++)if(shown[i]==h[4])visible=1;
  if(!draw_now&&visible)pending_visible=1;
  if(draw_now&&drawn_once&&!layout_dirty&&!pending_visible){
   if(!visible){
    u32 ready=0;
    if(last_animating){int policy=open_("/codex-live/render-policy",0);
     if(policy>=0){long count=read_(policy,&ready,4);close_(policy);if(count!=4)return 122;}}
    if(!last_animating||ready){draw_now=0;say("LIVE_HIDDEN_SKIP\n");}
   }
  }
  if(draw_now)pending_visible=0;
#endif
  if(!draw_now){say("LIVE_COALESCED=");number(h[2]);say("\n");}
  if(draw_now&&root(DRAW_CONTEXT)){
   int rendered=1;
#if !REPLAY_RECORDED_FRAME_TIME
   frame_time=now();
#endif
#if DAMAGE_ONLY
   /* Only what real QuartzCore itself says changed, as real -[CARenderer updateBounds] reports it, over the pixels it drew last time. The first frame draws everything. */
   {void*u=begin(storage,1<<20,frame_time,stamp,RENDER_SEED_MODE==1?previous_render_seed:0,&bounds);if(!u)return 109;add(u,DRAW_CONTEXT);if(behind_native)add(u,behind_native);added(u);
    Rect c=changed(u);
#if NATIVE_DAMAGE_REGION
    /* GetBounds is the viewport. CopyRegion converts the update's actual
     * CA::Shape damage to an owned CGS region, as CARenderer.updateBounds
     * queries the same shape. All region conversion stays in Apple code. */
    void*dirty=copy_region(u);if(!dirty)return 125;
    int region_error=region_bounds(dirty,&c);release_region(dirty);if(region_error)return 125;
    if(c.w>0&&c.h>0){say("LIVE_NATIVE_DIRTY=");number((u64)c.x);say(",");number((u64)c.y);say(",");number((u64)c.w);say(",");number((u64)c.h);say("\n");}
    else say("LIVE_NATIVE_DIRTY_EMPTY\n");
#if SKIP_IDLE_RENDERS
    /* Real QuartzCore reports no damage and no pending animation (its next update time is infinite): this update
     * would redraw the same pixels, so it is not drawn. Anything animating, or the first frame, still draws in full. */
    if(drawn_once&&last_drawn_static&&group_count<=1&&!content_update&&!(c.w>0&&c.h>0)&&next_time(u)>1e300){finish(u);rendered=0;say("LIVE_IDLE_SKIP\n");goto after_draw;}
#endif
#endif
    /* An intervening transaction can change a filtered edge whose old
     * intermediate image was never drawn. Invalidate the native target for
     * combined updates rather than reuse incremental damage history. */
    /* Empty geometric damage alone does not prove that time-dependent layers
     * are unchanged. Preserve the original full draw in that case. For a
     * partial clear, also invalidate the entire bounding rectangle: a shape
     * can contain holes whose retained pixels the clear would otherwise lose. */
    if(DISPLAY_MODE||!drawn_once||group_count>1||!(c.w>0&&c.h>0)||(CLEAR_NATIVE_TARGET&&!PARTIAL_NATIVE_CLEAR)){rect(u,&bounds);drawn_once=1;c=bounds;}
#if PARTIAL_NATIVE_CLEAR
    else {rect(u,&c);}
#endif
    if(c.w>0&&c.h>0){render(renderer,u);
#if SKIP_HIDDEN_DRAWS
     last_animating=hidden_next_time(u)<1e300;layout_dirty=0;
#endif
#if SKIP_IDLE_RENDERS
     last_drawn_static=next_time(u)>1e300; /* an animation in flight at this draw may end before the next update */
#endif
#if RENDER_SEED_MODE
     u32 rendered_seed=update_seed(u);say("LIVE_RENDER_SEED=");number(rendered_seed);say(",");number(previous_render_seed);say("\n");previous_render_seed=rendered_seed;
#endif
     say("LIVE_DAMAGE=");number((u64)c.x);say(",");number((u64)c.y);say(",");number((u64)c.w);say(",");number((u64)c.h);say("\n");}
    else {rendered=0;say("LIVE_NO_DAMAGE\n");}
    finish(u);
   }
#else
   for(int pass=0;pass<FRAMES_PER_COMMIT;pass++){
    if(pass)sleep_(100000);
    /* Scratch clearing executes original Apple libc, never our own raster code. */
    clear_(pixels,0,WIDTH*HEIGHT*4);
    void*u=begin(storage,1<<20,now(),stamp,RENDER_SEED_MODE==1?previous_render_seed:0,&bounds);if(!u)return 109;add(u,DRAW_CONTEXT);if(behind_native)add(u,behind_native);added(u);rect(u,&bounds);render(renderer,u);
#if RENDER_SEED_MODE
    previous_render_seed=update_seed(u);
#endif
    finish(u);
   }
#endif
#if DUMP_NATIVE_TREE
   if(show)show(root(ctx));
#endif
#if SKIP_IDLE_RENDERS
   after_draw:
#endif
   if(rendered){say("LIVE_FRAME=");number(h[2]);say(",");number(h[3]);say(",");number(source_context);say(",");number(current);say(",");number((u64)pixels);say("\n");}
  }
  if(draw_now){group_count=0;if(!root(DRAW_CONTEXT))say("LIVE_NO_ROOT\n");}
  /* Receipt follows completed drawing; next.bin is only advanced on this marker. */
  say("LIVE_ACK=");number(h[2]);say("\n");expected++;
  /* QuartzCore retained any live shared entry; do not free its guest pages here.
   * OOL virtual-copy source pages can be released once commit seed advanced. */
  for(u32 i=0;i<h[7];i++)if(kind[i]!=0&&!(i==0&&inline_in_message))vm_free(*task,addr[i],size[i]);
 }
}
