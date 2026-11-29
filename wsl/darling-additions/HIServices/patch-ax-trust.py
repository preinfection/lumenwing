#!/usr/bin/env python3
"""macrun: accessibility trust answers for Darling's HIServices (idempotent).

AXIsProcessTrusted / AXIsProcessTrustedWithOptions / AXAPIEnabled were stubs
returning NULL, i.e. "not trusted". Under Darling there is no accessibility
permission to grant, so apps that gate on it (clipboard managers, window
tools) show a "tick this app in Accessibility" alert forever. Report trusted
and never prompt; LUMENWING_AX_TRUSTED=0 reports untrusted (for testing).

usage: patch-ax-trust.py <HIServices/src/HIServices.c>
"""
import sys, os

p = sys.argv[1]
s = open(p).read()
MARK = 'macrun: accessibility trust'
if MARK in s:
    sys.exit(0)

def body(name):
    return ('void* %s(void)\n{\n    if (verbose) puts("STUB: %s called");\n    return NULL;\n}' % (name, name))

helper = '''/* macrun: accessibility trust. No permission gate exists under Darling:
   report trusted (and never prompt); LUMENWING_AX_TRUSTED=0 reports untrusted. */
static Boolean macrun_ax_trusted(void)
{
    const char* v = getenv("LUMENWING_AX_TRUSTED");
    return !(v && v[0] == '0');
}

'''
new = {
    'AXAPIEnabled': 'Boolean AXAPIEnabled(void)\n{\n    return macrun_ax_trusted();\n}',
    'AXIsProcessTrusted': 'Boolean AXIsProcessTrusted(void)\n{\n    return macrun_ax_trusted();\n}',
    'AXIsProcessTrustedWithOptions': 'Boolean AXIsProcessTrustedWithOptions(CFDictionaryRef options)\n{\n    return macrun_ax_trusted();\n}',
}
first = True
for name, repl in new.items():
    old = body(name)
    if s.count(old) != 1:
        sys.exit('HIServices.c: stub for %s not found' % name)
    s = s.replace(old, (helper if first else '') + repl)
    first = False
if not os.path.exists(p + '.macrun-orig'):
    open(p + '.macrun-orig', 'w').write(open(p).read())
open(p, 'w').write(s)
print('patched HIServices.c')
