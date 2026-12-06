// Compare the guest's clocks over a 2 s sleep and a dispatch timer: mach_absolute_time (with its timebase), mach_continuous_time,
// clock_gettime(MONOTONIC/UPTIME_RAW), gettimeofday. Every line should say about 2.0 s; a timer of 2 s should fire after about 2.0 s.
#include <dispatch/dispatch.h>
#include <mach/mach_time.h>
#include <stdio.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>
static double now_tv(void){struct timeval t;gettimeofday(&t,0);return t.tv_sec+t.tv_usec/1e6;}
static double now_mono(clockid_t c){struct timespec t;clock_gettime(c,&t);return t.tv_sec+t.tv_nsec/1e9;}
int main(void){
  setvbuf(stdout,NULL,_IONBF,0);
  mach_timebase_info_data_t tb;mach_timebase_info(&tb);printf("timebase %u/%u\n",tb.numer,tb.denom);
  uint64_t a0=mach_absolute_time(),c0=mach_continuous_time();double t0=now_tv(),m0=now_mono(CLOCK_MONOTONIC),u0=now_mono(CLOCK_UPTIME_RAW);
  sleep(2);
  uint64_t a1=mach_absolute_time(),c1=mach_continuous_time();double t1=now_tv(),m1=now_mono(CLOCK_MONOTONIC),u1=now_mono(CLOCK_UPTIME_RAW);
  printf("sleep(2): gettimeofday %.3f  monotonic %.3f  uptime_raw %.3f  absolute %.3f  continuous %.3f\n",t1-t0,m1-m0,u1-u0,
         (double)(a1-a0)*tb.numer/tb.denom/1e9,(double)(c1-c0)*tb.numer/tb.denom/1e9);
  double s=now_tv();dispatch_semaphore_t done=dispatch_semaphore_create(0);
  dispatch_after(dispatch_time(DISPATCH_TIME_NOW,2*NSEC_PER_SEC),dispatch_get_global_queue(0,0),^{dispatch_semaphore_signal(done);});
  dispatch_semaphore_wait(done,DISPATCH_TIME_FOREVER);printf("dispatch_after(2 s) fired after %.3f s\n",now_tv()-s);
  s=now_tv();long r=dispatch_semaphore_wait(dispatch_semaphore_create(0),dispatch_time(DISPATCH_TIME_NOW,2*NSEC_PER_SEC));
  printf("semaphore wait(2 s) timed out=%ld after %.3f s\n",r,now_tv()-s);
  return 0;
}
