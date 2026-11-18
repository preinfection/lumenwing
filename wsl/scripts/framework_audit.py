#!/usr/bin/env python3
"""Read-only Darling framework & symbol gap audit for Xcode 27.2.

Scope:
  1. Walks Xcode.app/Contents/MacOS and Xcode.app/Contents/Frameworks, extracts
     imports via `llvm-otool -L` (plus Mach-O load-command metadata for rpaths,
     LC_ID_DYLIB, weak/reexport flags), and builds the full transitive dependency
     graph across bundled Xcode binaries and macOS system frameworks/dylibs.
  2. For every system framework/dylib dependency, checks:
       (a) Presence in Darling's source tree (/root/darling/src/) and install root
       (b) Stub/patch presence in wsl/darling-additions/
       (c) Fraction of exported symbols implemented vs declared (distinguishing
           genuine implementations from Darling's auto-generated `STUB:` /
           `NSLog(@"Stub called:...")` placeholders, and tracking exact undefined
           symbols imported by Xcode via `llvm-nm -m -u`).
  3. Ranks all gaps by dependency-graph leaf depth (leaves first), number of
     referencing Xcode binaries (direct + transitive), and estimated LOC to stub.
  4. Emits machine-readable JSON (`docs/darling-gap-audit-data.json`) and a
     human-readable report with a prioritized "Next 20 Stubs to Write" list
     (`docs/darling-gap-audit-2026-11.md`).

Strictly read-only on all existing repository, Xcode, and Darling files.
"""

from __future__ import annotations

import argparse
import collections
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

HERE = Path(__file__).resolve().parent
WSL_DIR = HERE.parent
REPO_ROOT = WSL_DIR.parent

DEFAULT_XCODE = "/root/macrun-apps/Xcode27_2/Xcode.app"
DEFAULT_DARLING_SRC = "/root/darling/src"
DEFAULT_DARLING_BUILD = "/root/darling/build"
DEFAULT_DARLING_INST = "/usr/local/libexec/darling"
DEFAULT_ADDITIONS = str(WSL_DIR / "darling-additions")
DEFAULT_DYLD_CACHE = "/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e"

MAGICS = {
    b"\xcf\xfa\xed\xfe": ("<", True),
    b"\xce\xfa\xed\xfe": ("<", False),
    b"\xfe\xed\xfa\xcf": (">", True),
    b"\xfe\xed\xfa\xce": (">", False),
}
FATS = {
    b"\xca\xfe\xba\xbe": (">", False),
    b"\xbe\xba\xfe\xca": ("<", False),
    b"\xca\xfe\xba\xbf": (">", True),
    b"\xbf\xba\xfe\xca": ("<", True),
}
CPUS = {
    7: "i386",
    0x01000007: "x86_64",
    12: "arm",
    0x0100000C: "arm64",
    0x0200000C: "arm64_32",
}
LOAD_CMDS = {
    0x0C: "load",             # LC_LOAD_DYLIB
    0x80000018: "weak",       # LC_LOAD_WEAK_DYLIB
    0x8000001F: "reexport",   # LC_REEXPORT_DYLIB
    0x20: "lazy",             # LC_LAZY_LOAD_DYLIB
    0x80000023: "upward",     # LC_LOAD_UPWARD_DYLIB
}
LC_ID_DYLIB = 0x0D
LC_RPATH = 0x8000001C

KNOWN_ADDITIONS_TARGETS = {
    "AE": "/System/Library/Frameworks/CoreServices.framework/Versions/A/Frameworks/AE.framework/Versions/A/AE",
    "AppKit": "/System/Library/Frameworks/AppKit.framework/Versions/C/AppKit",
    "Onyx2D": "/System/Library/Frameworks/ApplicationServices.framework/Versions/A/Frameworks/CoreGraphics.framework/Versions/A/CoreGraphics",
    "CFNetwork": "/System/Library/Frameworks/CFNetwork.framework/Versions/A/CFNetwork",
    "CarbonCore": "/System/Library/Frameworks/CoreServices.framework/Versions/A/Frameworks/CarbonCore.framework/Versions/A/CarbonCore",
    "CloudKit": "/System/Library/Frameworks/CloudKit.framework/Versions/A/CloudKit",
    "CoreFoundation": "/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation",
    "CoreGraphics": "/System/Library/Frameworks/CoreGraphics.framework/Versions/A/CoreGraphics",
    "Foundation": "/System/Library/Frameworks/Foundation.framework/Versions/C/Foundation",
    "HIServices": "/System/Library/Frameworks/ApplicationServices.framework/Versions/A/Frameworks/HIServices.framework/Versions/A/HIServices",
    "HIToolbox": "/System/Library/Frameworks/Carbon.framework/Versions/A/Frameworks/HIToolbox.framework/Versions/A/HIToolbox",
    "QuartzCore": "/System/Library/Frameworks/QuartzCore.framework/Versions/A/QuartzCore",
    "ServiceManagement": "/System/Library/Frameworks/ServiceManagement.framework/Versions/A/ServiceManagement",
    "corecrypto": "/usr/lib/system/libcorecrypto.dylib",
    "libcompression": "/usr/lib/libcompression.dylib",
    "libtrace": "/usr/lib/system/libsystem_trace.dylib",
    "xar": "/usr/lib/libxar.1.dylib",
}


def find_tool(candidates: Iterable[str]) -> str:
    for name in candidates:
        found = shutil.which(name)
        if found:
            return found
    raise RuntimeError(f"Required toolchain binary not found; tried: {list(candidates)}")


def is_macho_file(path: Path) -> bool:
    try:
        if path.is_symlink() or not path.is_file():
            return False
        with path.open("rb") as f:
            head = f.read(8)
        if len(head) < 4:
            return False
        magic = head[:4]
        if magic in MAGICS:
            return True
        if magic in FATS and len(head) >= 8:
            endian, _ = FATS[magic]
            nfat = struct.unpack(endian + "I", head[4:8])[0]
            return 1 <= nfat <= 30
        return False
    except OSError:
        return False


def _cstr(buf: bytes, offset: int) -> str:
    if offset < 0 or offset >= len(buf):
        return ""
    end = buf.find(b"\x00", offset)
    if end < 0:
        end = len(buf)
    return buf[offset:end].decode("utf-8", "replace")


def parse_macho_metadata(path: Path) -> Optional[dict]:
    """Read Mach-O header & load commands (LC_ID_DYLIB, LC_RPATH, weak/reexport flags)."""
    try:
        with path.open("rb") as f:
            size = os.fstat(f.fileno()).st_size
            magic = f.read(4)
            slices = []
            if magic in MAGICS:
                slices.append((0, size))
            elif magic in FATS:
                endian, wide = FATS[magic]
                count = struct.unpack(endian + "I", f.read(4))[0]
                if not (1 <= count <= 30):
                    return None
                stride = 32 if wide else 20
                raw = f.read(count * stride)
                for i in range(count):
                    vals = struct.unpack_from(endian + ("IIQQII" if wide else "IIIII"), raw, i * stride)
                    slices.append((vals[2], vals[3]))
            else:
                return None

            parsed_slices = []
            for base, lim in slices:
                f.seek(base)
                smagic = f.read(4)
                if smagic not in MAGICS:
                    continue
                endian, wide64 = MAGICS[smagic]
                hdr_sz = 32 if wide64 else 28
                f.seek(base)
                hdr = struct.unpack(endian + "7I", f.read(28))
                cpu, filetype, ncmds, sizeofcmds = hdr[1], hdr[3], hdr[4], hdr[5]
                if hdr_sz + sizeofcmds > lim or sizeofcmds > 4 * 1024 * 1024:
                    continue
                f.seek(base + hdr_sz)
                cmds = f.read(sizeofcmds)
                id_dylib = None
                rpaths = []
                loads = {}
                off = 0
                for _ in range(ncmds):
                    if off + 8 > len(cmds):
                        break
                    cmd, cmdsize = struct.unpack_from(endian + "II", cmds, off)
                    if cmdsize < 8 or off + cmdsize > len(cmds):
                        break
                    chunk = cmds[off : off + cmdsize]
                    if cmd == LC_ID_DYLIB and cmdsize >= 24:
                        str_off = struct.unpack_from(endian + "I", chunk, 8)[0]
                        id_dylib = _cstr(chunk, str_off)
                    elif cmd == LC_RPATH and cmdsize >= 12:
                        str_off = struct.unpack_from(endian + "I", chunk, 8)[0]
                        rp = _cstr(chunk, str_off)
                        if rp:
                            rpaths.append(rp)
                    elif cmd in LOAD_CMDS and cmdsize >= 24:
                        str_off, marker = struct.unpack_from(endian + "II", chunk, 8)
                        flags = 0
                        if cmd in (0x0C, 0x80000018) and str_off == 28 and marker == 0x1A741800 and cmdsize >= 28:
                            flags = struct.unpack_from(endian + "I", chunk, 24)[0]
                        reexport = cmd == 0x8000001F or bool(flags & 2)
                        weak = (cmd == 0x80000018 or bool(flags & 1)) and not reexport
                        dep_path = _cstr(chunk, str_off)
                        if dep_path:
                            loads[dep_path] = {
                                "weak": weak,
                                "reexport": reexport,
                                "kind": LOAD_CMDS[cmd],
                            }
                    off += cmdsize
                parsed_slices.append({
                    "arch": CPUS.get(cpu, hex(cpu)),
                    "fileType": filetype,
                    "idDylib": id_dylib,
                    "rpaths": rpaths,
                    "loads": loads,
                })
            if not parsed_slices:
                return None
            chosen = (
                next((s for s in parsed_slices if s["arch"] == "arm64"), None)
                or next((s for s in parsed_slices if s["arch"] == "x86_64"), None)
                or parsed_slices[0]
            )
            chosen["allArchitectures"] = [s["arch"] for s in parsed_slices]
            return chosen
    except OSError:
        return None


OTOOL_DEP_RE = re.compile(r"^\t(.+?) \((?:compatibility version [^,]+, current version [^\)]+|architecture [^\)]+)\)")


def batch_otool_imports(otool_bin: str, paths: List[Path], meta_map: Dict[Path, dict]) -> Dict[Path, List[dict]]:
    """Extract linked dylibs from Mach-O binaries using `llvm-otool -L` in batches."""
    results: Dict[Path, List[dict]] = {p: [] for p in paths}
    str_to_path = {str(p): p for p in paths}
    batch_size = 64
    for i in range(0, len(paths), batch_size):
        batch = paths[i : i + batch_size]
        proc = subprocess.run(
            [otool_bin, "-L", *[str(p) for p in batch]],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            check=False,
        )
        cur_path: Optional[Path] = None
        seen_for_cur: Set[str] = set()
        for line in proc.stdout.splitlines():
            if line.startswith("/") and line.endswith(":"):
                raw_hdr = line[:-1]
                if " (architecture " in raw_hdr:
                    raw_hdr = raw_hdr.split(" (architecture ", 1)[0]
                cur_path = str_to_path.get(raw_hdr)
                seen_for_cur = {d["path"] for d in results.get(cur_path, [])} if cur_path else set()
                continue
            if cur_path is None or not line.startswith("\t"):
                continue
            m = OTOOL_DEP_RE.match(line)
            dep_str = m.group(1).strip() if m else line.strip().split(" (", 1)[0].strip()
            meta = meta_map.get(cur_path) or {}
            if meta.get("fileType") == 6 and dep_str == meta.get("idDylib") and dep_str not in meta.get("loads", {}):
                continue
            if dep_str in seen_for_cur:
                continue
            seen_for_cur.add(dep_str)
            load_info = meta.get("loads", {}).get(dep_str, {})
            results[cur_path].append({
                "path": dep_str,
                "weak": bool(load_info.get("weak", False)),
                "reexport": bool(load_info.get("reexport", False)),
            })
    return results


NM_UNDEF_RE = re.compile(r"\(undefined\)\s+(weak\s+)?external\s+(\S+)\s+\(from\s+([^\)]+)\)")


def batch_nm_undefined(nm_bin: str, paths: List[Path]) -> Dict[str, Dict[str, dict]]:
    """Extract undefined external symbols grouped by two-level namespace library shortname."""
    by_lib: Dict[str, Dict[str, dict]] = collections.defaultdict(dict)
    batch_size = 48
    for i in range(0, len(paths), batch_size):
        batch = paths[i : i + batch_size]
        proc = subprocess.run(
            [nm_bin, "-m", "-u", *[str(p) for p in batch]],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            check=False,
        )
        for line in proc.stdout.splitlines():
            m = NM_UNDEF_RE.search(line)
            if not m:
                continue
            is_weak = bool(m.group(1))
            sym = m.group(2)
            lib_short = m.group(3).strip()
            rec = by_lib[lib_short].get(sym)
            if rec is None:
                by_lib[lib_short][sym] = {"weak_only": is_weak, "ref_count": 1}
            else:
                rec["ref_count"] += 1
                if not is_weak:
                    rec["weak_only"] = False
    return by_lib


def batch_nm_defined_exports(nm_bin: str, paths: List[Path]) -> Dict[Path, Set[str]]:
    """Extract defined global exported symbols (`llvm-nm -A -gU`) from Darling Mach-O binaries in batches."""
    out: Dict[Path, Set[str]] = {p: set() for p in paths}
    str_to_path = {str(p): p for p in paths}
    batch_size = 64

    def _run_batch(batch: List[Path], extra_flags: List[str]) -> None:
        proc = subprocess.run(
            [nm_bin, "-A", "-gU", *extra_flags, *[str(p) for p in batch]],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            check=False,
        )
        for line in proc.stdout.splitlines():
            if ": " not in line:
                continue
            hdr, rest = line.split(": ", 1)
            if " (for architecture " in hdr:
                hdr = hdr.split(" (for architecture ", 1)[0]
            p = str_to_path.get(hdr)
            if p is None:
                continue
            parts = rest.split()
            if len(parts) >= 2 and parts[-1].startswith(("_", "$")):
                out[p].add(parts[-1])

    for i in range(0, len(paths), batch_size):
        _run_batch(paths[i : i + batch_size], ["--arch=x86_64"])

    # Single batched fallback for any non-x86_64 thin Mach-O
    empty_paths = [p for p in paths if not out[p]]
    for i in range(0, len(empty_paths), batch_size):
        _run_batch(empty_paths[i : i + batch_size], [])

    return out


def walk_export_trie_unbounded(data: bytes) -> Tuple[Set[str], List[Tuple[int, str]]]:
    """Cycle-safe Mach-O export trie reader with no artificial node-count cap."""
    own: Set[str] = set()
    reexports: List[Tuple[int, str]] = []
    if not data:
        return own, reexports

    def read_uleb(pos: int) -> Tuple[int, int]:
        val = 0
        shift = 0
        while pos < len(data):
            b = data[pos]
            pos += 1
            val |= (b & 0x7F) << shift
            if not (b & 0x80):
                break
            shift += 7
        return val, pos

    def read_cstr(pos: int) -> Tuple[str, int]:
        end = data.find(b"\x00", pos)
        if end < 0:
            return data[pos:].decode("utf-8", "replace"), len(data)
        return data[pos:end].decode("utf-8", "replace"), end + 1

    stack = [(0, "", frozenset())]
    while stack:
        offset, prefix, ancestors = stack.pop()
        if offset in ancestors or offset >= len(data):
            continue
        term_size, pos = read_uleb(offset)
        term_end = pos + term_size
        if term_end > len(data):
            continue
        if term_size > 0:
            flags, tpos = read_uleb(pos)
            if flags & 8:
                ordinal, tpos = read_uleb(tpos)
                alias, _ = read_cstr(tpos)
                reexports.append((ordinal, alias or prefix))
            else:
                own.add(prefix)
        if term_end >= len(data):
            continue
        child_count = data[term_end]
        cpos = term_end + 1
        next_anc = ancestors | {offset}
        for _ in range(child_count):
            if cpos >= len(data):
                break
            edge, cpos = read_cstr(cpos)
            child_off, cpos = read_uleb(cpos)
            if edge:
                stack.append((child_off, prefix + edge, next_anc))
    return own, reexports


TBD_SYM_BLOCK_RE = re.compile(r"^\s*(symbols|objc-classes|objc-eh-types|weak-def-symbols):\s*\[(.*?)\]", re.M | re.S)
TBD_INSTALL_RE = re.compile(r"^install-name:\s*['\"]?([^'\"\n]+)['\"]?", re.M)


def lookup_sdk_tbd_symbols(xcode_bundle: Path, sp: str) -> Set[str]:
    """On-demand O(1) lookup of declared symbols from MacOSX.sdk .tbd."""
    sdk = xcode_bundle / "Contents/Developer/Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk"
    if not sdk.is_dir():
        return set()
    candidates = []
    if sp.endswith(".dylib"):
        candidates.append(sdk / (sp.lstrip("/")[:-6] + ".tbd"))
    candidates.append(sdk / (sp.lstrip("/") + ".tbd"))
    if ".framework/" in sp:
        fw_base = sp.split(".framework/", 1)[0] + ".framework"
        fw_name = os.path.basename(sp)
        candidates.append(sdk / (fw_base.lstrip("/") + f"/{fw_name}.tbd"))

    for tbd_path in candidates:
        if tbd_path.is_file():
            try:
                txt = tbd_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            syms: Set[str] = set()
            for m in TBD_SYM_BLOCK_RE.finditer(txt):
                kind = m.group(1)
                body = m.group(2)
                for raw in body.replace("\n", " ").split(","):
                    tok = raw.strip().strip("'\"")
                    if not tok:
                        continue
                    if kind == "objc-classes":
                        syms.add(f"_OBJC_CLASS_$_{tok}")
                        syms.add(f"_OBJC_METACLASS_$_{tok}")
                    elif kind == "objc-eh-types":
                        syms.add(f"_OBJC_EHTYPE_$_{tok}")
                    else:
                        syms.add(tok)
            if syms:
                return syms
    return set()


CMAKE_DEST_RE = re.compile(r'file\(INSTALL DESTINATION "\$\{CMAKE_INSTALL_PREFIX\}/libexec/darling(/[^"]*)"[^)]*?FILES\s+([^\)]+)\)', re.S)
QUOTED_STR_RE = re.compile(r'"([^"]+)"')


def build_darling_source_index(darling_src: Path, darling_build: Path) -> Tuple[Dict[str, Path], Dict[str, Path]]:
    """Map canonical macOS install paths and short names -> /root/darling/src/<dir>."""
    install_to_src: Dict[str, Path] = {}
    short_to_src: Dict[str, Path] = {}

    if darling_build.is_dir():
        build_src_root = (darling_build / "src").resolve()
        for cmake_file in darling_build.rglob("cmake_install.cmake"):
            try:
                rel_dir = cmake_file.parent.resolve().relative_to(build_src_root)
            except ValueError:
                continue
            cand_src = darling_src / rel_dir
            if not cand_src.is_dir():
                continue
            try:
                txt = cmake_file.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for m in CMAKE_DEST_RE.finditer(txt):
                dest_dir = m.group(1).rstrip("/")
                for qm in QUOTED_STR_RE.finditer(m.group(2)):
                    fname = os.path.basename(qm.group(1))
                    full_macos = f"{dest_dir}/{fname}"
                    install_to_src[full_macos] = cand_src
                    short_to_src.setdefault(fname, cand_src)

    for group_rel in ("frameworks", "private-frameworks", "external", ""):
        base = darling_src / group_rel if group_rel else darling_src
        if not base.is_dir():
            continue
        for child in sorted(base.iterdir()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            short_to_src.setdefault(child.name, child)
            for sub_cm in child.rglob("CMakeLists.txt"):
                try:
                    cm_txt = sub_cm.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                for m in re.finditer(r"\b(?:add_framework|add_darling_library)\s*\(\s*([A-Za-z0-9_\-\+]+)", cm_txt):
                    tname = m.group(1)
                    short_to_src.setdefault(tname, sub_cm.parent)
                    if group_rel == "frameworks":
                        install_to_src.setdefault(f"/System/Library/Frameworks/{tname}.framework/Versions/A/{tname}", sub_cm.parent)
                    elif group_rel == "private-frameworks":
                        install_to_src.setdefault(f"/System/Library/PrivateFrameworks/{tname}.framework/Versions/A/{tname}", sub_cm.parent)

    return install_to_src, short_to_src


C_STUB_FUNC_RE = re.compile(
    r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\([^;{}]*\)\s*\{\s*"
    r'(?:if\s*\(\s*verbose\s*\)\s*(?:puts|printf)\s*\(\s*"STUB:[^"]*"\s*\)\s*;|STUB\s*\(\s*\)\s*;|UNIMPLEMENTED[^;]*;)'
    r"\s*(?:return[^;]*;\s*)?\}",
    re.S,
)
OBJC_IMPL_BLOCK_RE = re.compile(r"@implementation\s+([A-Za-z_][A-Za-z0-9_]*)\s*(?:\([^\)]*\))?(.*?)@end", re.S)


def scan_darling_stub_symbols(src_dir: Optional[Path], cache_dict: Dict[Path, Set[str]]) -> Set[str]:
    """Identify symbols in a Darling source directory that are auto-generated `STUB:` placeholders."""
    if src_dir is None or not src_dir.is_dir():
        return set()
    if src_dir in cache_dict:
        return cache_dict[src_dir]
    stubs: Set[str] = set()
    for root, dirs, files in os.walk(src_dir):
        dirs[:] = [d for d in dirs if d not in (".git", "test", "tests", "Documentation")]
        for fn in files:
            if fn.endswith(".macrun-orig") or fn.startswith("macrun-"):
                continue
            if not fn.endswith((".c", ".cpp", ".cc", ".m", ".mm")):
                continue
            fp = Path(root) / fn
            try:
                if fp.stat().st_size > 4 * 1024 * 1024:
                    continue
                txt = fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if "STUB:" in txt or "STUB(" in txt or "UNIMPLEMENTED" in txt:
                for m in C_STUB_FUNC_RE.finditer(txt):
                    stubs.add("_" + m.group(1))
            if "Stub called:" in txt:
                for m in OBJC_IMPL_BLOCK_RE.finditer(txt):
                    cls_name, body = m.group(1), m.group(2)
                    if "Stub called:" in body and body.count("- (") + body.count("+ (") <= 3:
                        stubs.add(f"_OBJC_CLASS_$_{cls_name}")
                        stubs.add(f"_OBJC_METACLASS_$_{cls_name}")
    cache_dict[src_dir] = stubs
    return stubs


def scan_darling_additions(additions_dir: Path) -> Dict[str, dict]:
    """Read-only scan of wsl/darling-additions components and implemented symbols."""
    out: Dict[str, dict] = {}
    if not additions_dir.is_dir():
        return out
    c_fn_re = re.compile(r'^(?:extern\s+(?:"C"\s+)?)?(?:[A-Za-z_][A-Za-z0-9_\s\*]*?\s+)\*?([A-Za-z_][A-Za-z0-9_]*)\s*\([^;]*\)\s*\{', re.M)
    objc_re = re.compile(r"^@implementation\s+([A-Za-z_][A-Za-z0-9_]*)\s*(?:\(([A-Za-z_][A-Za-z0-9_]*)\))?", re.M)
    const_re = re.compile(r"^(?:const\s+)?(?:NSString|CFStringRef|CATransform3D)[A-Za-z0-9_\s\*]*\b([A-Za-z_][A-Za-z0-9_]*)\s*=", re.M)
    skip = {"if", "while", "for", "switch", "sizeof", "return", "static"}

    for comp_dir in sorted(additions_dir.iterdir()):
        if not comp_dir.is_dir() or comp_dir.name.startswith("."):
            continue
        comp = comp_dir.name
        files = []
        syms = set()
        loc = 0
        for fp in sorted(comp_dir.rglob("*")):
            if not fp.is_file():
                continue
            rel = fp.relative_to(additions_dir).as_posix()
            files.append(rel)
            try:
                txt = fp.read_text(encoding="utf-8", errors="replace")
                loc += len(txt.splitlines())
            except OSError:
                continue
            if fp.suffix in (".c", ".cpp", ".m", ".mm"):
                for m in c_fn_re.finditer(txt):
                    ls = txt.rfind("\n", 0, m.start()) + 1
                    if m.group(1) not in skip and "static " not in txt[ls : m.start()]:
                        syms.add("_" + m.group(1))
                for m in objc_re.finditer(txt):
                    if not m.group(2):
                        syms.add(f"_OBJC_CLASS_$_{m.group(1)}")
                        syms.add(f"_OBJC_METACLASS_$_{m.group(1)}")
                for m in const_re.finditer(txt):
                    ls = txt.rfind("\n", 0, m.start()) + 1
                    if "static " not in txt[ls : m.start()]:
                        syms.add("_" + m.group(1))

        macos_target = KNOWN_ADDITIONS_TARGETS.get(comp)
        if not macos_target:
            if comp.startswith("lib"):
                macos_target = f"/usr/lib/{comp}.dylib"
            else:
                macos_target = f"/System/Library/Frameworks/{comp}.framework/Versions/A/{comp}"

        entry = out.setdefault(macos_target, {"components": [], "files": [], "symbols": set(), "loc": 0})
        entry["components"].append(comp)
        entry["files"].extend(files)
        entry["symbols"].update(syms)
        entry["loc"] += loc
    return out


def short_library_name(install_name: str) -> str:
    """Extract dyld two-level namespace short name from an install path."""
    base = os.path.basename(install_name)
    if base.endswith(".dylib"):
        stem = base[:-6]
        if stem == "libSystem.B":
            return "libSystem"
        if stem == "libobjc.A":
            return "libobjc"
        parts = stem.split(".")
        while len(parts) > 1 and (parts[-1].isdigit() or len(parts[-1]) == 1):
            parts.pop()
        return ".".join(parts)
    return base


def expand_rpath_token(raw: str, loader: Path, main_exec: Path) -> str:
    if raw == "@loader_path" or raw.startswith("@loader_path/"):
        return str(loader.parent) + raw[len("@loader_path") :]
    if raw == "@executable_path" or raw.startswith("@executable_path/"):
        return str(main_exec.parent) + raw[len("@executable_path") :]
    return raw


def resolve_xcode_import(
    dep_path: str,
    loader: Path,
    main_exec: Path,
    rpaths: List[str],
    xcode_bundle: Path,
    bundle_fallback_dirs: List[Path],
    darling_inst: Path,
    dyld_cache,
) -> Tuple[str, Optional[Path], Optional[str]]:
    """Classify an import from an Xcode binary into ('bundled', Path, None) or ('system', None, sys_path)."""
    if dep_path.startswith("/Applications/Xcode.app/"):
        cand = xcode_bundle / dep_path[len("/Applications/Xcode.app/") :]
        if cand.is_file():
            return ("bundled", cand.resolve(), None)

    if dep_path.startswith(("/System/", "/usr/lib/", "/Library/")):
        return ("system", None, dep_path)

    if dep_path.startswith("@rpath/"):
        rel = dep_path[len("@rpath/") :]
        sys_rpath_cands: List[str] = []
        # 1. Check real files on LC_RPATH inside the app bundle first (dyld skips non-existent rpath entries!)
        for rp in rpaths:
            if rp.startswith("@rpath"):
                continue
            exp = expand_rpath_token(rp, loader, main_exec)
            if exp.startswith(("/System/", "/usr/lib/", "/Library/")):
                sys_rpath_cands.append(exp.rstrip("/") + "/" + rel)
                continue
            cand = Path(exp) / rel
            if cand.is_file():
                return ("bundled", cand.resolve(), None)
        # 2. Check standard Xcode bundle search roots (including Contents/ for @rpath/Frameworks/* and @rpath/SharedFrameworks/*)
        for bdir in bundle_fallback_dirs:
            cand = bdir / rel
            if cand.is_file():
                return ("bundled", cand.resolve(), None)
        # 3. Only if absent from the bundle, check system rpath candidates (e.g. /usr/lib/swift/libswift*.dylib)
        for sys_cand in sys_rpath_cands:
            if (dyld_cache is not None and dyld_cache.canonical(sys_cand) in dyld_cache.images) or (darling_inst / sys_cand.lstrip("/")).exists():
                return ("system", None, sys_cand)
        if rel.startswith("libswift") and rel.endswith(".dylib"):
            return ("system", None, f"/usr/lib/swift/{rel}")
        return ("unresolved-rpath", None, dep_path)

    expanded = expand_rpath_token(dep_path, loader, main_exec)
    cand = Path(expanded)
    if cand.is_absolute() and cand.is_file():
        if str(cand.resolve()).startswith(str(xcode_bundle.resolve())):
            return ("bundled", cand.resolve(), None)
    return ("unresolved", None, dep_path)


def canonicalize_system_path(raw_path: str, darling_inst: Path, dyld_cache) -> str:
    if dyld_cache is not None:
        canon = dyld_cache.canonical(raw_path)
        if canon in dyld_cache.images:
            return canon
    inst_cand = darling_inst / raw_path.lstrip("/")
    if inst_cand.exists():
        try:
            real = inst_cand.resolve()
            rel = "/" + real.relative_to(darling_inst.resolve()).as_posix()
            return rel
        except ValueError:
            pass
    return raw_path


def estimate_stub_loc(
    in_darling_src: bool,
    installed_in_darling: bool,
    xcode_missing_syms: Set[str],
    xcode_stub_syms: Set[str],
    declared_count: int,
    implemented_count: int,
) -> int:
    """Estimate realistic C/ObjC/CMake lines of code needed in wsl/darling-additions to stub this gap."""
    base_scaffold = 18 if (in_darling_src and installed_in_darling) else 45
    actionable = xcode_missing_syms | xcode_stub_syms

    if actionable:
        objc_classes = {
            s.split("$_", 1)[1]
            for s in actionable
            if s.startswith(("_OBJC_CLASS_$_", "_OBJC_METACLASS_$_"))
        }
        swift_syms = [s for s in actionable if s.startswith(("_$s", "$s", "_$S", "__swift"))]
        other_syms = [
            s for s in actionable
            if not s.startswith(("_OBJC_CLASS_$_", "_OBJC_METACLASS_$_", "_OBJC_IVAR_$_", "_OBJC_EHTYPE_$_", "_$s", "$s", "_$S", "__swift"))
        ]
        loc = (
            base_scaffold
            + len(objc_classes) * 32
            + len(other_syms) * 10
            + len(swift_syms) * 28
        )
        return max(25, loc)

    if not installed_in_darling:
        # Linkable Mach-O stub dylib/framework with LC_ID_DYLIB + constructor when 0 undefined symbols are imported directly
        return base_scaffold + 10
    unimpl = max(1, declared_count - implemented_count)
    return base_scaffold + min(250, max(20, int(6 * math.sqrt(unimpl))))


def run_audit(
    xcode_path: Path,
    darling_src: Path,
    darling_build: Path,
    darling_inst: Path,
    additions_path: Path,
    dyld_cache_path: Optional[Path],
) -> dict:
    t_start = time.time()
    otool_bin = find_tool(["llvm-otool-18", "llvm-otool-15", "llvm-otool", "otool"])
    nm_bin = find_tool(["llvm-nm-18", "llvm-nm-15", "llvm-nm", "nm"])

    dyld_cache = None
    if dyld_cache_path and dyld_cache_path.is_file():
        sys.path.insert(0, str(WSL_DIR))
        from dyld_cache import Cache
        dyld_cache = Cache(dyld_cache_path)

    try:
        main_exec = xcode_path / "Contents/MacOS/Xcode"
        seed_dirs = [xcode_path / "Contents/MacOS", xcode_path / "Contents/Frameworks"]
        seed_binaries: List[Path] = []
        for sdir in seed_dirs:
            if not sdir.is_dir():
                continue
            for root, _, files in os.walk(sdir, followlinks=False):
                for fn in sorted(files):
                    fp = Path(root) / fn
                    if is_macho_file(fp):
                        seed_binaries.append(fp.resolve())

        bundle_fallback_dirs = [
            xcode_path / "Contents",
            xcode_path / "Contents/Frameworks",
            xcode_path / "Contents/SharedFrameworks",
            xcode_path / "Contents/SystemFrameworks",
            xcode_path / "Contents/PlugIns",
            xcode_path / "Contents/Library/Frameworks",
            xcode_path / "Contents/Developer/Frameworks",
            xcode_path / "Contents/Developer/Library/Frameworks",
            xcode_path / "Contents/Developer/usr/lib",
            xcode_path / "Contents/Developer/Toolchains/XcodeDefault.xctoolchain/usr/lib",
        ]

        main_meta = parse_macho_metadata(main_exec) or {"rpaths": []}
        main_rpaths = [expand_rpath_token(r, main_exec, main_exec) for r in main_meta.get("rpaths", [])]

        visited_xcode: Dict[Path, dict] = {}
        xcode_meta: Dict[Path, dict] = {}
        queue = collections.deque((p, 0) for p in seed_binaries)
        queued_set = set(seed_binaries)

        xcode_to_bundled: Dict[str, Set[str]] = collections.defaultdict(set)
        xcode_to_sys: Dict[str, Dict[str, bool]] = collections.defaultdict(dict)
        unresolved_imports: Dict[str, List[str]] = collections.defaultdict(list)
        min_hop_from_seeds: Dict[str, int] = {}

        while queue:
            batch_items = []
            while queue and len(batch_items) < 64:
                p, dist = queue.popleft()
                if p in visited_xcode:
                    continue
                meta = parse_macho_metadata(p)
                if meta is None:
                    continue
                xcode_meta[p] = meta
                visited_xcode[p] = {"dist": dist, "is_seed": p in set(seed_binaries)}
                batch_items.append((p, dist))

            if not batch_items:
                continue

            batch_paths = [p for p, _ in batch_items]
            otool_map = batch_otool_imports(otool_bin, batch_paths, xcode_meta)

            for p, dist in batch_items:
                rel_p = p.relative_to(xcode_path.resolve()).as_posix()
                meta = xcode_meta[p]
                combined_rpaths = list(meta.get("rpaths", [])) + main_rpaths
                for dep in otool_map.get(p, []):
                    kind, bundled_target, sys_raw = resolve_xcode_import(
                        dep["path"],
                        p,
                        main_exec,
                        combined_rpaths,
                        xcode_path.resolve(),
                        bundle_fallback_dirs,
                        darling_inst,
                        dyld_cache,
                    )
                    if kind == "bundled" and bundled_target is not None:
                        rel_target = bundled_target.relative_to(xcode_path.resolve()).as_posix()
                        if rel_target != rel_p:
                            xcode_to_bundled[rel_p].add(rel_target)
                        if bundled_target not in queued_set:
                            queued_set.add(bundled_target)
                            queue.append((bundled_target, dist + 1))
                    elif kind == "system" and sys_raw is not None:
                        canon = canonicalize_system_path(sys_raw, darling_inst, dyld_cache)
                        prev_weak = xcode_to_sys[rel_p].get(canon, True)
                        xcode_to_sys[rel_p][canon] = prev_weak and dep["weak"]
                        hop = dist + 1
                        if canon not in min_hop_from_seeds or hop < min_hop_from_seeds[canon]:
                            min_hop_from_seeds[canon] = hop
                    else:
                        unresolved_imports[dep["path"]].append(rel_p)

        all_xcode_rels = sorted(p.relative_to(xcode_path.resolve()).as_posix() for p in visited_xcode)
        seed_xcode_rels = {p.relative_to(xcode_path.resolve()).as_posix() for p in seed_binaries if p in visited_xcode}

        def transitive_sys_for_xcode_bin(start_rel: str, memo: Dict[str, Dict[str, bool]], visiting: Set[str]) -> Dict[str, bool]:
            if start_rel in memo:
                return memo[start_rel]
            if start_rel in visiting:
                return {}
            visiting.add(start_rel)
            acc: Dict[str, bool] = dict(xcode_to_sys.get(start_rel, {}))
            for child_rel in xcode_to_bundled.get(start_rel, ()):
                for sp, wk in transitive_sys_for_xcode_bin(child_rel, memo, visiting).items():
                    acc[sp] = acc.get(sp, True) and wk
            visiting.remove(start_rel)
            memo[start_rel] = acc
            return acc

        tx_memo: Dict[str, Dict[str, bool]] = {}
        for xb in all_xcode_rels:
            transitive_sys_for_xcode_bin(xb, tx_memo, set())

        initial_sys_deps: Set[str] = set()
        for xb_map in tx_memo.values():
            initial_sys_deps.update(xb_map.keys())

        sys_edges: Dict[str, Set[str]] = collections.defaultdict(set)
        sys_reexports: Dict[str, Set[str]] = collections.defaultdict(set)
        darling_inst_files: Dict[str, Path] = {}
        darling_meta_map: Dict[Path, dict] = {}

        sys_queue = collections.deque((sp, min_hop_from_seeds.get(sp, 1)) for sp in sorted(initial_sys_deps))
        discovered_sys: Set[str] = set(initial_sys_deps)
        inspected_darling_sys: Set[str] = set()

        while sys_queue:
            darling_batch: List[Tuple[str, Path, int]] = []
            missing_batch: List[Tuple[str, int]] = []
            while sys_queue and len(darling_batch) < 64:
                sp, hop = sys_queue.popleft()
                if sp in inspected_darling_sys:
                    continue
                inspected_darling_sys.add(sp)
                inst_p = darling_inst / sp.lstrip("/")
                if is_macho_file(inst_p.resolve() if inst_p.exists() else inst_p):
                    real_p = inst_p.resolve()
                    darling_inst_files[sp] = real_p
                    meta = parse_macho_metadata(real_p)
                    if meta is not None:
                        darling_meta_map[real_p] = meta
                        darling_batch.append((sp, real_p, hop))
                else:
                    missing_batch.append((sp, hop))

            if darling_batch:
                otool_res = batch_otool_imports(otool_bin, [rp for _, rp, _ in darling_batch], darling_meta_map)
                for sp, rp, hop in darling_batch:
                    meta = darling_meta_map.get(rp, {})
                    rpaths = [expand_rpath_token(r, rp, rp) for r in meta.get("rpaths", [])]
                    for dep in otool_res.get(rp, []):
                        raw_d = dep["path"]
                        if raw_d.startswith("@"):
                            exp = expand_rpath_token(raw_d, rp, rp)
                            if exp.startswith("@rpath/"):
                                rel = exp[len("@rpath/") :]
                                for rdir in rpaths:
                                    cand = Path(rdir) / rel
                                    if cand.exists():
                                        exp = str(cand)
                                        break
                            if exp.startswith(str(darling_inst.resolve())):
                                raw_d = "/" + Path(exp).resolve().relative_to(darling_inst.resolve()).as_posix()
                        if not raw_d.startswith("/"):
                            continue
                        canon_d = canonicalize_system_path(raw_d, darling_inst, dyld_cache)
                        if canon_d == sp:
                            continue
                        sys_edges[sp].add(canon_d)
                        if dep.get("reexport"):
                            sys_reexports[sp].add(canon_d)
                        if canon_d not in min_hop_from_seeds or hop + 1 < min_hop_from_seeds[canon_d]:
                            min_hop_from_seeds[canon_d] = hop + 1
                        if canon_d not in discovered_sys:
                            discovered_sys.add(canon_d)
                            sys_queue.append((canon_d, hop + 1))

            if dyld_cache is not None:
                for sp, hop in missing_batch:
                    cimg = dyld_cache.image(sp)
                    if cimg is None:
                        continue
                    for lib_entry in cimg.info.get("libraries", []):
                        canon_d = canonicalize_system_path(lib_entry["path"], darling_inst, dyld_cache)
                        if canon_d == sp:
                            continue
                        is_core_or_known = (
                            canon_d in discovered_sys
                            or canon_d.startswith(("/usr/lib/", "/System/Library/Frameworks/"))
                            or lib_entry.get("reexport", False)
                        )
                        if is_core_or_known:
                            sys_edges[sp].add(canon_d)
                            if lib_entry.get("reexport"):
                                sys_reexports[sp].add(canon_d)
                            if canon_d not in min_hop_from_seeds or hop + 1 < min_hop_from_seeds[canon_d]:
                                min_hop_from_seeds[canon_d] = hop + 1
                            if canon_d not in discovered_sys:
                                discovered_sys.add(canon_d)
                                sys_queue.append((canon_d, hop + 1))

        # Only add dyld_shared_cache inter-edges for libraries NOT already installed in Darling,
        # so installed Darling libraries (e.g. Darling's libobjc) keep their actual Darling otool -L graph
        # rather than inheriting Apple Silicon-only dependencies like libRosetta.dylib.
        if dyld_cache is not None:
            for sp in list(discovered_sys):
                if sp in darling_inst_files:
                    continue
                cimg = dyld_cache.image(sp)
                if cimg is None:
                    continue
                for lib_entry in cimg.info.get("libraries", []):
                    canon_d = canonicalize_system_path(lib_entry["path"], darling_inst, dyld_cache)
                    if canon_d != sp and canon_d in discovered_sys:
                        sys_edges[sp].add(canon_d)
                        if lib_entry.get("reexport"):
                            sys_reexports[sp].add(canon_d)

        sys_reach_memo: Dict[str, Set[str]] = {}

        def sys_closure(sp: str, visiting: Set[str]) -> Set[str]:
            if sp in sys_reach_memo:
                return sys_reach_memo[sp]
            if sp in visiting:
                return {sp}
            visiting.add(sp)
            res = {sp}
            for ch in sys_edges.get(sp, ()):
                res.update(sys_closure(ch, visiting))
            visiting.remove(sp)
            sys_reach_memo[sp] = res
            return res

        for sp in discovered_sys:
            sys_closure(sp, set())

        direct_xcode_refs_map: Dict[str, Set[str]] = collections.defaultdict(set)
        direct_seed_refs_map: Dict[str, Set[str]] = collections.defaultdict(set)
        strong_xcode_refs_map: Dict[str, Set[str]] = collections.defaultdict(set)
        transitive_xcode_refs_map: Dict[str, Set[str]] = collections.defaultdict(set)

        for xb in all_xcode_rels:
            for sp, wk in xcode_to_sys.get(xb, {}).items():
                direct_xcode_refs_map[sp].add(xb)
                if xb in seed_xcode_rels:
                    direct_seed_refs_map[sp].add(xb)
                if not wk:
                    strong_xcode_refs_map[sp].add(xb)
            for sp, wk in tx_memo.get(xb, {}).items():
                if not wk:
                    strong_xcode_refs_map[sp].add(xb)
                for trans_sp in sys_reach_memo.get(sp, {sp}):
                    transitive_xcode_refs_map[trans_sp].add(xb)

        all_xcode_paths = sorted(visited_xcode.keys())
        xcode_undef_by_short = batch_nm_undefined(nm_bin, all_xcode_paths)

        short_to_sys: Dict[str, List[str]] = collections.defaultdict(list)
        for sp in sorted(discovered_sys):
            short_to_sys[short_library_name(sp)].append(sp)

        install_to_src, short_to_src = build_darling_source_index(darling_src, darling_build)
        additions_map = scan_darling_additions(additions_path)

        unique_darling_machos = sorted(set(darling_inst_files.values()))
        darling_raw_exports = batch_nm_defined_exports(nm_bin, unique_darling_machos)

        stub_scan_cache: Dict[Path, Set[str]] = {}
        darling_eff_exports_memo: Dict[str, Tuple[Set[str], Set[str]]] = {}

        def get_darling_exports_and_stubs(sp: str, visiting: Set[str]) -> Tuple[Set[str], Set[str]]:
            if sp in darling_eff_exports_memo:
                return darling_eff_exports_memo[sp]
            if sp in visiting:
                return set(), set()
            visiting.add(sp)

            inst_p = darling_inst_files.get(sp)
            own_exp = set(darling_raw_exports.get(inst_p, set())) if inst_p else set()

            sname = short_library_name(sp)
            src_d = install_to_src.get(sp) or short_to_src.get(sname) or short_to_src.get(sname.removeprefix("lib"))
            own_stubs = set(scan_darling_stub_symbols(src_d, stub_scan_cache))

            add_entry = additions_map.get(sp)
            if add_entry:
                own_stubs -= add_entry["symbols"]
                own_exp |= add_entry["symbols"]

            for reexp_child in sys_reexports.get(sp, ()):
                c_exp, c_stubs = get_darling_exports_and_stubs(reexp_child, visiting)
                own_exp |= c_exp
                own_stubs |= (c_stubs - (own_exp - own_stubs))

            visiting.remove(sp)
            darling_eff_exports_memo[sp] = (own_exp, own_stubs)
            return own_exp, own_stubs

        declared_memo: Dict[str, Tuple[Set[str], str]] = {}

        def get_declared_symbols(sp: str, visiting: Set[str]) -> Tuple[Set[str], str]:
            if sp in declared_memo:
                return declared_memo[sp]
            if sp in visiting:
                return set(), "cycle"
            visiting.add(sp)

            syms: Set[str] = set()
            source_kind = "none"

            if dyld_cache is not None:
                cimg = dyld_cache.image(sp)
                if cimg is not None:
                    if cimg.export_trie is not None:
                        own, reexps = walk_export_trie_unbounded(cimg.export_trie.data)
                        syms.update(own)
                        for _, alias in reexps:
                            syms.add(alias)
                    for ord_idx in cimg.reexport_ordinals:
                        if 1 <= ord_idx <= len(cimg.info["libraries"]):
                            child_p = canonicalize_system_path(cimg.info["libraries"][ord_idx - 1]["path"], darling_inst, dyld_cache)
                            c_syms, _ = get_declared_symbols(child_p, visiting)
                            syms.update(c_syms)
                    source_kind = "dyld_shared_cache_27.2"

            if not syms:
                tbd_syms = lookup_sdk_tbd_symbols(xcode_path, sp)
                if tbd_syms:
                    syms.update(tbd_syms)
                    source_kind = "macosx27.2_sdk_tbd"

            if not syms and sp in darling_inst_files:
                d_exp, _ = get_darling_exports_and_stubs(sp, set())
                syms.update(d_exp)
                source_kind = "darling_binary_exports"

            visiting.remove(sp)
            declared_memo[sp] = (syms, source_kind)
            return syms, source_kind

        dep_records: Dict[str, dict] = {}
        for sp in sorted(discovered_sys):
            sname = short_library_name(sp)
            src_dir = install_to_src.get(sp) or short_to_src.get(sname)
            if src_dir is None and sname.startswith("lib"):
                src_dir = short_to_src.get(sname[3:])
            in_darling_src = src_dir is not None
            installed_in_darling = sp in darling_inst_files

            add_info = additions_map.get(sp)
            in_additions = add_info is not None

            declared_syms, declared_source = get_declared_symbols(sp, set())
            darling_exp, darling_stubs = get_darling_exports_and_stubs(sp, set())
            darling_non_stub = darling_exp - darling_stubs

            if declared_syms:
                declared_count = len(declared_syms)
                implemented_count = len(declared_syms & darling_non_stub)
                stub_only_count = len(declared_syms & darling_stubs)
                exported_declared_count = len(declared_syms & darling_exp)
            else:
                declared_count = len(darling_exp)
                implemented_count = len(darling_non_stub)
                stub_only_count = len(darling_stubs)
                exported_declared_count = len(darling_exp)

            impl_ratio = (implemented_count / declared_count) if declared_count > 0 else (1.0 if installed_in_darling else 0.0)

            candidates_for_short = short_to_sys.get(sname, [sp])
            primary_for_short = sorted(candidates_for_short, key=lambda x: (len(x), x))[0]
            xc_sym_map = xcode_undef_by_short.get(sname, {}) if sp == primary_for_short else {}

            xc_impl: Set[str] = set()
            xc_stub: Set[str] = set()
            xc_miss: Set[str] = set()
            xc_strong_miss: Set[str] = set()
            for sym, sinfo in xc_sym_map.items():
                if sym in darling_non_stub:
                    xc_impl.add(sym)
                elif sym in darling_stubs:
                    xc_stub.add(sym)
                else:
                    xc_miss.add(sym)
                    if not sinfo["weak_only"]:
                        xc_strong_miss.add(sym)

            direct_refs = len(direct_xcode_refs_map.get(sp, ()))
            seed_refs = len(direct_seed_refs_map.get(sp, ()))
            trans_refs = len(transitive_xcode_refs_map.get(sp, ()))
            strong_refs = len(strong_xcode_refs_map.get(sp, ()))

            gap_reasons = []
            if not installed_in_darling:
                gap_reasons.append("missing-library")
            if xc_miss:
                gap_reasons.append("missing-xcode-symbols")
            if xc_stub:
                gap_reasons.append("stub-only-xcode-symbols")
            if installed_in_darling and not xc_miss and not xc_stub and declared_count > 0 and impl_ratio < 0.15 and direct_refs > 0:
                gap_reasons.append("hollow-stub-framework")

            is_gap = len(gap_reasons) > 0
            est_loc = estimate_stub_loc(
                in_darling_src=in_darling_src,
                installed_in_darling=installed_in_darling,
                xcode_missing_syms=xc_miss,
                xcode_stub_syms=xc_stub,
                declared_count=declared_count,
                implemented_count=implemented_count,
            ) if is_gap else 0

            domain = "xcode-companion-pkg" if sp.startswith("/Library/Developer/") else "darling-system"
            dep_records[sp] = {
                "install_name": sp,
                "short_name": sname,
                "domain": domain,
                "in_darling_src": in_darling_src,
                "darling_src_dir": str(src_dir.relative_to(darling_src.parent)) if src_dir and src_dir.is_relative_to(darling_src.parent) else (str(src_dir) if src_dir else None),
                "installed_in_darling": installed_in_darling,
                "in_darling_additions": in_additions,
                "darling_additions_components": add_info["components"] if add_info else [],
                "darling_additions_files": add_info["files"] if add_info else [],
                "declared_symbols_source": declared_source,
                "declared_symbols_count": declared_count,
                "darling_exported_count": len(darling_exp),
                "darling_exported_of_declared_count": exported_declared_count,
                "implemented_symbols_count": implemented_count,
                "stub_only_symbols_count": stub_only_count,
                "implemented_vs_declared_ratio": round(impl_ratio, 4),
                "xcode_imports_total": len(xc_sym_map),
                "xcode_imports_implemented": len(xc_impl),
                "xcode_imports_stub_only": len(xc_stub),
                "xcode_imports_missing": len(xc_miss),
                "xcode_imports_strong_missing": len(xc_strong_miss),
                "sample_missing_symbols": sorted(xc_miss)[:25],
                "sample_stub_only_symbols": sorted(xc_stub)[:25],
                "direct_seed_binary_refs": seed_refs,
                "direct_xcode_binary_refs": direct_refs,
                "transitive_xcode_binary_refs": trans_refs,
                "strong_xcode_binary_refs": strong_refs,
                "weak_only_in_xcode": (strong_refs == 0 and trans_refs > 0),
                "min_hop_from_xcode_seeds": min_hop_from_seeds.get(sp, 99),
                "system_dependencies": sorted(sys_edges.get(sp, ())),
                "is_gap": is_gap,
                "gap_reasons": gap_reasons,
                "estimated_loc_to_stub": est_loc,
            }

        # Leaf Tier (`leaf_tier`): 0 if `sp` has NO uninstalled (`missing-library`) dependencies
        # in Darling, so c1 can compile and link `sp` immediately against `/usr/local/libexec/darling`!
        missing_lib_gaps = {
            sp for sp, rec in dep_records.items()
            if not rec["installed_in_darling"]
        }
        all_gaps = {sp for sp, rec in dep_records.items() if rec["is_gap"]}

        def compute_height(target_set: Optional[Set[str]]) -> Dict[str, int]:
            memo: Dict[str, int] = {}
            visiting: Set[str] = set()

            def dfs(node: str) -> int:
                if node in memo:
                    return memo[node]
                if node in visiting:
                    return 0
                visiting.add(node)
                relevant_children = [
                    ch for ch in sys_edges.get(node, ())
                    if ch != node and (target_set is None or ch in target_set)
                ]
                h = 0 if not relevant_children else 1 + max(dfs(ch) for ch in relevant_children)
                visiting.remove(node)
                memo[node] = h
                return h

            for sp in dep_records:
                dfs(sp)
            return memo

        unmet_missing_lib_depth = compute_height(missing_lib_gaps)
        unmet_any_gap_depth = compute_height(all_gaps)
        sys_dag_height = compute_height(None)

        for sp, rec in dep_records.items():
            unmet_children = sorted(ch for ch in sys_edges.get(sp, ()) if ch != sp and ch in missing_lib_gaps)
            rec["unmet_missing_library_deps"] = unmet_children
            rec["leaf_tier"] = unmet_missing_lib_depth[sp]
            rec["any_gap_depth"] = unmet_any_gap_depth[sp]
            rec["system_dag_height"] = sys_dag_height[sp]

        gaps_list = [rec for rec in dep_records.values() if rec["is_gap"]]

        def priority_score(rec: dict) -> float:
            trans = rec["transitive_xcode_binary_refs"]
            direct = rec["direct_xcode_binary_refs"]
            seeds = rec["direct_seed_binary_refs"]
            ref_signal = trans + 0.5 * direct + 1.5 * seeds

            if not rec["installed_in_darling"] and not rec["weak_only_in_xcode"]:
                mult = 4.0
            elif rec["xcode_imports_strong_missing"] > 0 and not rec["weak_only_in_xcode"]:
                mult = 3.2
            elif not rec["installed_in_darling"]:
                mult = 1.8
            elif rec["xcode_imports_stub_only"] > 0 or rec["xcode_imports_missing"] > 0:
                mult = 1.5
            else:
                mult = 0.6

            loc_penalty = math.sqrt(max(25.0, float(rec["estimated_loc_to_stub"])))
            leaf_penalty = 1.0 + 0.85 * rec["leaf_tier"] + 0.04 * rec["system_dag_height"]
            return round((ref_signal * mult) / (loc_penalty * leaf_penalty), 3)

        for rec in gaps_list:
            rec["priority_score"] = priority_score(rec)

        gaps_list.sort(
            key=lambda r: (
                0 if r["domain"] == "darling-system" else 1,  # Darling OS libs before Xcode .pkg payloads
                r["leaf_tier"],                               # Leaves first (0 = zero missing-lib deps!)
                1 if r["weak_only_in_xcode"] else 0,          # Strong load blockers before weak-only
                -r["priority_score"],                         # Highest Xcode fan-in per LOC
                -r["transitive_xcode_binary_refs"],
                r["estimated_loc_to_stub"],
                r["install_name"],
            )
        )

        for idx, rec in enumerate(gaps_list, start=1):
            rec["rank"] = idx

        darling_system_gaps = [r for r in gaps_list if r["domain"] == "darling-system"]
        companion_pkg_gaps = [r for r in gaps_list if r["domain"] == "xcode-companion-pkg"]

        elapsed = round(time.time() - t_start, 2)
        summary = {
            "generated_at": "2026-11-17",
            "elapsed_seconds": elapsed,
            "xcode_bundle": str(xcode_path),
            "darling_src": str(darling_src),
            "darling_inst": str(darling_inst),
            "darling_additions": "wsl/darling-additions",
            "otool_binary": otool_bin,
            "nm_binary": nm_bin,
            "seed_macho_count": len(seed_binaries),
            "transitive_bundled_macho_count": len(visited_xcode),
            "total_system_dependencies": len(dep_records),
            "present_in_darling_src_count": sum(1 for r in dep_records.values() if r["in_darling_src"]),
            "installed_in_darling_count": sum(1 for r in dep_records.values() if r["installed_in_darling"]),
            "stubbed_in_darling_additions_count": sum(1 for r in dep_records.values() if r["in_darling_additions"]),
            "total_gap_count": len(gaps_list),
            "darling_system_gap_count": len(darling_system_gaps),
            "xcode_companion_pkg_gap_count": len(companion_pkg_gaps),
            "missing_library_gap_count": sum(1 for r in gaps_list if "missing-library" in r["gap_reasons"]),
            "missing_symbol_gap_count": sum(1 for r in gaps_list if "missing-xcode-symbols" in r["gap_reasons"] and "missing-library" not in r["gap_reasons"]),
            "stub_only_gap_count": sum(1 for r in gaps_list if "missing-library" not in r["gap_reasons"] and "missing-xcode-symbols" not in r["gap_reasons"]),
            "leaf_tier_0_gap_count": sum(1 for r in darling_system_gaps if r["leaf_tier"] == 0),
            "unresolved_non_system_imports_count": len(unresolved_imports),
        }

        return {
            "summary": summary,
            "next_20_stubs": darling_system_gaps[:20],
            "ranked_gaps": gaps_list,
            "all_system_dependencies": [dep_records[k] for k in sorted(dep_records)],
            "unresolved_imports": {k: sorted(set(v)) for k, v in sorted(unresolved_imports.items())},
        }
    finally:
        if dyld_cache is not None:
            dyld_cache.close()


def render_markdown(data: dict) -> str:
    s = data["summary"]
    next20 = data["next_20_stubs"]
    gaps = data["ranked_gaps"]
    all_deps = data["all_system_dependencies"]

    lines = [
        "# Darling Framework & Symbol Gap Audit for Xcode 27.2 (November 2026)",
        "",
        f"- **Date:** {s['generated_at']}",
        "- **Agent:** c8",
        "- **Branch:** `analysis/darling-gap-2026-11`",
        "- **Audit tool:** `wsl/scripts/framework_audit.py` (read-only, deterministic, re-runnable)",
        "- **Machine-readable dataset:** `docs/darling-gap-audit-data.json`",
        f"- **Target app:** `{s['xcode_bundle']}` (`Xcode 27.2`)",
        "",
        "---",
        "",
        "## 1. Executive Summary",
        "",
        "| Metric | Count |",
        "|---|---:|",
        f"| Seed Mach-O binaries walked (`Contents/MacOS` + `Contents/Frameworks`) | **{s['seed_macho_count']}** |",
        f"| Transitive Xcode bundled Mach-O binaries (`+SharedFrameworks`, `SystemFrameworks`, etc.) | **{s['transitive_bundled_macho_count']}** |",
        f"| Total transitive macOS / Developer dependencies required | **{s['total_system_dependencies']}** |",
        f"| Present in `/root/darling/src/` | **{s['present_in_darling_src_count']} / {s['total_system_dependencies']}** |",
        f"| Installed in `/usr/local/libexec/darling/` | **{s['installed_in_darling_count']} / {s['total_system_dependencies']}** |",
        f"| Patched/stubbed in `wsl/darling-additions/` | **{s['stubbed_in_darling_additions_count']}** |",
        f"| **Total Identified Gaps** (`{s['darling_system_gap_count']}` Darling OS + `{s['xcode_companion_pkg_gap_count']}` `/Library/Developer` `.pkg` payloads) | **{s['total_gap_count']}** |",
        f"| — Missing library completely (`dyld: Library not loaded`) | **{s['missing_library_gap_count']}** |",
        f"| — Library present, missing Xcode-imported symbols (`dyld: Symbol not found`) | **{s['missing_symbol_gap_count']}** |",
        f"| — Library present, Xcode-imported symbols are auto-generated `STUB:`s / hollow shells | **{s['stub_only_gap_count']}** |",
        f"| — **Actionable Leaf Tier-0 Darling OS Gaps** (`0` missing-library deps; buildable today) | **{s['leaf_tier_0_gap_count']}** |",
        "",
        "> **Note on `/Library/Developer/...` companion frameworks (`{pkg_n}` entries at the tail of Section 4):** Frameworks under `/Library/Developer/PrivateFrameworks/` (`CoreDevice`, `CoreSimulator`, `ROCKit`, `DVTDownloads`) are **Apple Xcode first-launch `.pkg` payloads** (`Contents/Resources/Packages/{{XcodeSystemResources.pkg, MobileDeviceDevelopment.pkg}}`, already unpacked in `/root/macrun-tools/xcode-system-resources-27.2/Library/` and `/root/macrun-tools/mobiledevice-27.2/`), not macOS libraries in `/root/darling/src/`. They should be staged into `/usr/local/libexec/darling/Library/Developer/` rather than re-stubbed in C, so Section 2 focuses strictly on true Darling `/System/Library` and `/usr/lib` targets.".format(pkg_n=s['xcode_companion_pkg_gap_count']),
        "",
        "---",
        "",
        "## 2. Prioritized \"Next 20 Stubs to Write\" Worklist (for `c1`)",
        "",
        "Ordered top-to-bottom so `c1` can implement them sequentially without hitting downstream link blockers:",
        "1. **Leaves first (`Leaf Tier = 0`):** Every library below has zero uninstalled (`missing-library`) dependencies — all of its own `LC_LOAD_DYLIB` targets already exist in `/usr/local/libexec/darling`.",
        "2. **Strong load-graph blockers before weak-only links:** Prioritizes libraries/symbols that abort `dyld` / `dlopen` during Xcode startup (`libIDEApplicationLoader` -> `DVTFoundation` -> `SymbolicationDT` -> `DebugSymbolsDT` -> `IDEKit`).",
        "3. **Maximum Xcode binary fan-in per LOC (WSJF):** Ranked by `(Xcode binary refs * blocker weight) / (sqrt(est_LOC) * depth_factor)`.",
        "",
        "| # | Dependency (`install_name`) | In `darling/src` | In `additions` | Impl / Decl (%) | Xcode Refs (Trans / Dir) | Xcode Syms (Miss / Stub / Tot) | Leaf Tier | Est. LOC | Action for `c1` |",
        "|---:|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]

    for r in next20:
        pct = f"{r['implemented_vs_declared_ratio'] * 100:.1f}%"
        impl_decl = f"{r['implemented_symbols_count']}/{r['declared_symbols_count']} ({pct})"
        refs = f"{r['transitive_xcode_binary_refs']} / {r['direct_xcode_binary_refs']}"
        xsyms = f"{r['xcode_imports_missing']} / {r['xcode_imports_stub_only']} / {r['xcode_imports_total']}"
        in_src = "Yes" if r["in_darling_src"] else "**No**"
        in_add = "Yes" if r["in_darling_additions"] else "No"

        if not r["installed_in_darling"]:
            if r["in_darling_src"]:
                action = f"Enable/build `{r['darling_src_dir']}` & export {r['xcode_imports_missing']} Xcode syms"
            else:
                action = f"New stub target (`{r['short_name']}`); export {r['xcode_imports_missing']} Xcode syms"
        elif r["xcode_imports_missing"] > 0:
            action = f"Add {r['xcode_imports_missing']} missing exports (+{r['xcode_imports_stub_only']} stubs) in `darling-additions/{r['short_name']}`"
        else:
            action = f"Replace {r['xcode_imports_stub_only']} `STUB:` placeholders called by Xcode"

        lines.append(
            f"| {r['rank']} | `{r['install_name']}` | {in_src} | {in_add} | {impl_decl} | {refs} | {xsyms} | {r['leaf_tier']} | ~{r['estimated_loc_to_stub']} | {action} |"
        )

    lines.extend([
        "",
        "### Concrete Symbol Targets for the Top 20 Worklist",
        "",
    ])
    for r in next20:
        miss = r["sample_missing_symbols"][:10]
        stubs = r["sample_stub_only_symbols"][:8]
        parts = []
        if miss:
            parts.append("missing: `" + "`, `".join(miss) + ("`, ..." if r["xcode_imports_missing"] > len(miss) else "`"))
        if stubs:
            parts.append("stub-only: `" + "`, `".join(stubs) + ("`, ..." if r["xcode_imports_stub_only"] > len(stubs) else "`"))
        if not parts:
            parts.append("umbrella / transitive / ObjC runtime lookup (provide linkable dylib + `LC_ID_DYLIB`)")
        src_note = f" (`{r['darling_src_dir']}`)" if r["darling_src_dir"] else " *(absent from `/root/darling/src`)*"
        lines.append(f"{r['rank']}. **`{r['short_name']}`**{src_note} — {'; '.join(parts)}")

    lines.extend([
        "",
        "---",
        "",
        "## 3. Methodology",
        "",
        "1. **Binary & Transitive Import Extraction (`llvm-otool-18 -L` + Mach-O load commands):**",
        f"   - Walked `Xcode.app/Contents/MacOS` and `Xcode.app/Contents/Frameworks` ({s['seed_macho_count']} seed Mach-O binaries).",
        f"   - Resolved `@rpath`, `@loader_path`, and `@executable_path` across `LC_RPATH` entries and Xcode's bundle directories (`SharedFrameworks`, `SystemFrameworks`, `PlugIns`, `Library/Frameworks`, `Developer/...`), transitively expanding via `llvm-otool-18 -L` to **{s['transitive_bundled_macho_count']}** Xcode Mach-O images.",
        f"   - Transitively expanded system dependencies across `/usr/local/libexec/darling/` via `llvm-otool-18 -L` and cross-checked missing libraries' direct system prerequisites against macOS 27.2's `dyld_shared_cache_arm64e`, yielding **{s['total_system_dependencies']}** canonical macOS system libraries.",
        "2. **Darling Presence & Symbol Implementation Audit:**",
        "   - **(a) `/root/darling/src/`:** Indexed all 659 `/root/darling/build/**/cmake_install.cmake` install manifests plus `/root/darling/src/{frameworks,private-frameworks,external}` `CMakeLists.txt` targets.",
        "   - **(b) `wsl/darling-additions/`:** Indexed all component directories, source files, and exported C/ObjC/constant symbols.",
        "   - **(c) Implemented vs Declared Symbols:** Extracted authoritative macOS 27.2 declared symbol sets from `dyld_shared_cache_arm64e` export tries (with `MacOSX27.2.sdk` `.tbd` fallback and full `LC_REEXPORT_DYLIB` umbrella expansion). Extracted Darling's actual binary exports via `llvm-nm-18 -gU`, then scanned `/root/darling/src/` C/ObjC sources to subtract auto-generated placeholders (`puts(\"STUB: ...\")`, `NSLog(@\"Stub called: ...\")`, `STUB()`, `UNIMPLEMENTED`). Simultaneously extracted all undefined symbols imported by Xcode (`llvm-nm-18 -m -u`) per two-level namespace library.",
        "3. **Leaf-First Graph Ranking & LOC Estimation:**",
        "   - `Leaf Tier = 0` means zero uninstalled (`missing-library`) dependencies in `/usr/local/libexec/darling`; higher tiers equal `1 + max(child.leaf_tier)` over the system dependency graph.",
        "   - `Estimated LOC` models target scaffolding (`18` LOC existing Darling target vs `45` LOC new CMake target) plus per-symbol costs calibrated against existing `wsl/darling-additions/` implementations (`~10` LOC/C fn, `~32` LOC/ObjC class, `~28` LOC/Swift descriptor).",
        "",
        "---",
        "",
        f"## 4. Complete Ranked Gap List ({len(gaps)} Gaps)",
        "",
        "| Rank | Dependency | Short Name | `darling/src` | Installed | `additions` | Impl / Decl | Xcode Refs (T/D) | Weak Only | Xcode Miss / Stub | Leaf Tier | Est. LOC | Score |",
        "|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ])

    for r in gaps:
        pct = f"{r['implemented_vs_declared_ratio'] * 100:.0f}%"
        lines.append(
            f"| {r['rank']} | `{r['install_name']}` | `{r['short_name']}` | "
            f"{'Y' if r['in_darling_src'] else 'N'} | {'Y' if r['installed_in_darling'] else 'N'} | "
            f"{'Y' if r['in_darling_additions'] else 'N'} | "
            f"{r['implemented_symbols_count']}/{r['declared_symbols_count']} ({pct}) | "
            f"{r['transitive_xcode_binary_refs']}/{r['direct_xcode_binary_refs']} | "
            f"{'Y' if r['weak_only_in_xcode'] else 'N'} | "
            f"{r['xcode_imports_missing']}/{r['xcode_imports_stub_only']} | "
            f"{r['leaf_tier']} | {r['estimated_loc_to_stub']} | {r['priority_score']} |"
        )

    satisfied = [d for d in all_deps if not d["is_gap"]]
    lines.extend([
        "",
        "---",
        "",
        f"## 5. Non-Gap / Satisfied System Dependencies ({len(satisfied)} Libraries)",
        "",
        "Libraries present and installed in Darling where 100% of Xcode's imported symbols are non-stub implementations:",
        "",
        "| Dependency | `darling/src` Dir | `additions` | Impl / Decl (%) | Xcode Refs (T/D) | Xcode Syms Impl |",
        "|---|---|---:|---:|---:|---:|",
    ])
    for d in satisfied:
        pct = f"{d['implemented_vs_declared_ratio'] * 100:.1f}%"
        lines.append(
            f"| `{d['install_name']}` | `{d['darling_src_dir'] or '-'}` | "
            f"{'Yes' if d['in_darling_additions'] else 'No'} | "
            f"{d['implemented_symbols_count']}/{d['declared_symbols_count']} ({pct}) | "
            f"{d['transitive_xcode_binary_refs']}/{d['direct_xcode_binary_refs']} | "
            f"{d['xcode_imports_implemented']}/{d['xcode_imports_total']} |"
        )

    lines.append("")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--xcode", default=DEFAULT_XCODE, help="Path to Xcode.app bundle")
    ap.add_argument("--darling-src", default=DEFAULT_DARLING_SRC, help="Path to /root/darling/src")
    ap.add_argument("--darling-build", default=DEFAULT_DARLING_BUILD, help="Path to /root/darling/build")
    ap.add_argument("--darling-inst", default=DEFAULT_DARLING_INST, help="Path to /usr/local/libexec/darling")
    ap.add_argument("--additions", default=DEFAULT_ADDITIONS, help="Path to wsl/darling-additions")
    ap.add_argument("--dyld-cache", default=DEFAULT_DYLD_CACHE, help="Optional path to macOS 27.2 dyld_shared_cache_arm64e")
    ap.add_argument("--json-out", help="Path to write machine-readable JSON audit data")
    ap.add_argument("--md-out", help="Path to write Markdown gap audit report")
    args = ap.parse_args()

    xcode_p = Path(args.xcode)
    if not xcode_p.is_dir():
        print(f"Error: Xcode bundle not found at {xcode_p}", file=sys.stderr)
        return 2

    cache_p = Path(args.dyld_cache) if args.dyld_cache else None
    data = run_audit(
        xcode_path=xcode_p,
        darling_src=Path(args.darling_src),
        darling_build=Path(args.darling_build),
        darling_inst=Path(args.darling_inst),
        additions_path=Path(args.additions),
        dyld_cache_path=cache_p if (cache_p and cache_p.is_file()) else None,
    )

    if args.json_out:
        out_j = Path(args.json_out)
        out_j.parent.mkdir(parents=True, exist_ok=True)
        out_j.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    if args.md_out:
        out_m = Path(args.md_out)
        out_m.parent.mkdir(parents=True, exist_ok=True)
        out_m.write_text(render_markdown(data), encoding="utf-8")

    s = data["summary"]
    print(
        f"Audit complete in {s['elapsed_seconds']}s: "
        f"{s['seed_macho_count']} seed Mach-Os -> {s['transitive_bundled_macho_count']} bundled Mach-Os -> "
        f"{s['total_system_dependencies']} system deps | {s['total_gap_count']} gaps "
        f"({s['leaf_tier_0_gap_count']} leaf tier-0)."
    )
    print("\nTop 15 Ranked Gaps:")
    for r in data["next_20_stubs"][:15]:
        print(
            f"  #{r['rank']:2d} [tier={r['leaf_tier']}] {r['install_name']} "
            f"(refs={r['transitive_xcode_binary_refs']}/{r['direct_xcode_binary_refs']}, "
            f"miss={r['xcode_imports_missing']}, stub={r['xcode_imports_stub_only']}, "
            f"impl={r['implemented_symbols_count']}/{r['declared_symbols_count']}, "
            f"~{r['estimated_loc_to_stub']} LOC, score={r['priority_score']})"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
