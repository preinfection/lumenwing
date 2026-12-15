"""Exercise the decision block of the production QuartzCore companion with a stubbed transaction queue."""
from pathlib import Path
import shutil, subprocess, tempfile, unittest
source = (Path(__file__).resolve().parents[1] / "wsl/arm64_ca_companion.c").read_text()
policy = source[source.index("  int draw_now=1;"):source.index("  if(!draw_now){say(")]
template = r"""
#include <stdio.h>
#define SKIP_HIDDEN_DRAWS 1
#define DRAW_CONTEXT 1
#define root(x) 1
#define say(...) ((void)0)
#define open_(...) 1
#define close_(...) ((void)0)
#define read_(fd,p,size) (*(p) = more, 4)
#define now() (i*seconds)
typedef unsigned u32;
int main(){
 unsigned limit, mask; double seconds;
 while(scanf("%u %u %lf",&limit,&mask,&seconds)==3){
  int drawn_once=1,layout_dirty=0,last_animating=0,pending_visible=0;
  unsigned group_count=0,shown[1]={1},shown_n=1;
  double group_started=0;
  unsigned applied=0,drawn=0,draws=0;
  for(unsigned i=0;i<limit;i++){
   unsigned h[5]={0,0,0,i,(mask>>i)&1};int more=i+1<limit;
   applied+=h[4];
   /* ACTUAL POLICY */
   if(draw_now){drawn=applied;draws++;group_count=0;}
  }
  printf("%u %u %u\n",applied,drawn,draws);
 }
}
"""
@unittest.skipUnless(shutil.which("cc"), "requires a C compiler")
class DrawTests(unittest.TestCase):
 def test_recovery_applies_history_and_draws_at_the_live_edge(self):
  with tempfile.TemporaryDirectory() as directory:
   path=Path(directory)
   src=path/"recovery.c"
   src.write_text(template.replace("/* ACTUAL POLICY */",policy))
   for bound in (1,32):
    subprocess.run(["cc","-DCATCHUP_BEFORE=5","-DCOALESCE_COMMITS="+str(bound),
                    str(src),"-o",str(path/"recovery")],check=True)
    # Five historical frames, then a visible or hidden final transaction.
    # A normal visible update after recovery must also draw.
    rows=subprocess.check_output([str(path/"recovery")],input="5 31 1\n6 63 1\n6 31 1\n7 127 1\n",text=True)
    self.assertEqual(rows.splitlines(),["5 0 0","6 6 1","5 5 1","7 7 2"])
 def test_all_tails(self):
  with tempfile.TemporaryDirectory() as directory:
   path=Path(directory)
   src=path/"policy.c"
   src.write_text(template.replace("/* ACTUAL POLICY */",policy))
   for bound in (1,2,4,8,16,24,32):
    subprocess.run(["cc", "-O1", "-DCOALESCE_COMMITS="+str(bound), str(src),"-o",str(path/"policy")],check=True)
    cases=[(n,m,t) for n in range(1,11) for m in range(1<<n) for t in (0,0.020)]
    for n in (16,24,31,32):
     cases.extend((n,m,t) for m in (0,1,1<<(n-1),0x41414141 & ((1<<n)-1),(1<<n)-1) for t in (0,0.004,0.020,0.181))
    lines=subprocess.check_output([str(path/"policy")],input="".join("%d %d %.3f\n"%c for c in cases),text=True).splitlines()
    self.assertEqual(len(lines),len(cases))
    for (n,mask,interval),row in zip(cases,lines):
     applied,drawn,draws=map(int,row.split())
     self.assertEqual((applied,drawn),(mask.bit_count(),)*2,(bound,n,mask,interval))
     if bound==1:self.assertEqual(draws,applied)
     # The deadline is checked after applying a successor, once per transaction.
     if mask==2**n-1 and bound>1 and (interval>=0.181 or (interval==0.020 and bound<=8)):
      self.assertEqual(draws,(n+1)//2)
     if mask==2**n-1 and interval==0.004 and bound>8:self.assertEqual(draws,(n+bound-1)//bound)
     if not mask:self.assertEqual(draws,0)
     if mask==2**n-1 and not interval:self.assertEqual(draws,(n+bound-1)//bound)
if __name__=="__main__":unittest.main()
