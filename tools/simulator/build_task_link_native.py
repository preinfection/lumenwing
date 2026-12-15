"""Build the optional CPython task-link scan for this interpreter on Linux."""
import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import sysconfig


def main():
    source=Path(__file__).resolve().parents[2]/'wsl/arm64_task_link_native_v2.c'
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-directory',type=Path,default=source.parent)
    args=parser.parse_args()
    if os.name!='posix':parser.error('Build using the Linux Python interpreter that runs the simulator')
    include=Path(sysconfig.get_path('include'))
    if not (include/'Python.h').is_file():parser.error('This interpreter requires its Python development headers')
    args.output_directory.mkdir(parents=True,exist_ok=True)
    sources=[(source,'cc',[])]
    if sys.version_info[:2]==(3,12):
        sources.append((source.with_name('arm64_dict_watch.cpp'),'c++',['-std=c++17']))
    for source,compiler,flags in sources:
        if source.suffix=='.cpp':flags=[*flags,'-DMACRUN_SOURCE_SHA256="'+hashlib.sha256(source.read_bytes()).hexdigest()+'"']
        target=args.output_directory/(source.stem+sysconfig.get_config_var('EXT_SUFFIX'))
        temporary=target.with_name(target.name+f'.building-{os.getpid()}')
        try:
            subprocess.run([compiler,*flags,'-O2','-shared','-fPIC','-I'+str(include),str(source),'-o',str(temporary)],check=True)
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
        print(target)


if __name__=='__main__':main()
