// Is stat of an unchanged file stable? Print what SourceKit compares (dev, ino, size, mtime/ctime ns) three times, 1 s apart, for each path given.
#include <stdio.h>
#include <sys/stat.h>
#include <unistd.h>
int main(int argc,char**argv){
  setvbuf(stdout,NULL,_IONBF,0);
  for(int round=0;round<3;round++){
    for(int i=1;i<argc;i++){struct stat s;int r=stat(argv[i],&s);
      printf("%d %s: r=%d dev=%d ino=%llu size=%lld mtime=%ld.%09ld ctime=%ld.%09ld\n",round,argv[i],r,s.st_dev,(unsigned long long)s.st_ino,(long long)s.st_size,
             (long)s.st_mtimespec.tv_sec,(long)s.st_mtimespec.tv_nsec,(long)s.st_ctimespec.tv_sec,(long)s.st_ctimespec.tv_nsec);}
    sleep(1);}
  return 0;
}
