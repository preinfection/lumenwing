#!/bin/bash
# Which corecrypto functions do Darling's frameworks need that Darling's
# libcorecrypto implements but doesn't export (hidden by its export list)?
#   find-hidden-exports.sh  -> prints the symbols, one per line, to /tmp/hidden-cc.txt
D=/usr/local/libexec/darling
LIB=$D/usr/lib/system/libcorecrypto.dylib
EXP=/root/darling/src/external/corecrypto/scripts/exported-symbols.exp
llvm-nm-15 -gU "$LIB" 2>/dev/null | awk '{print $3}' | sort -u > /tmp/cc-exported.txt
llvm-nm-15 "$LIB" 2>/dev/null | awk '$2=="t"{print $3}' | sort -u > /tmp/cc-local.txt
# every undefined _cc* symbol imported by any framework/dylib in the prefix
find $D/System/Library/Frameworks $D/System/Library/PrivateFrameworks $D/usr/lib -type f \( -name '*.dylib' -o -perm -u+x \) 2>/dev/null \
  | while read -r f; do llvm-nm-15 -u "$f" 2>/dev/null; done | awk '{print $NF}' | grep -E '^_cc' | sort -u > /tmp/cc-needed.txt
comm -23 /tmp/cc-needed.txt /tmp/cc-exported.txt > /tmp/cc-missing.txt
comm -12 /tmp/cc-missing.txt /tmp/cc-local.txt > /tmp/hidden-cc.txt
comm -23 /tmp/cc-missing.txt /tmp/cc-local.txt > /tmp/absent-cc.txt
echo "needed by frameworks: $(wc -l < /tmp/cc-needed.txt)"
echo "missing from exports: $(wc -l < /tmp/cc-missing.txt)"
echo "  implemented but hidden: $(wc -l < /tmp/hidden-cc.txt)"
echo "  not implemented at all: $(wc -l < /tmp/absent-cc.txt)"
echo "export list entries: $(wc -l < "$EXP")"
