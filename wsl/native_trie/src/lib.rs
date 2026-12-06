//! Mach-O export trie lookup, the same walk as `dyld_cache.ExportTrie.walk` (Python), answer for answer and error for error.
//!
//! Measured 2026-12-06 (py-spy over a whole signed Hello xcodebuild): export trie walks were ~7% of all build time, every
//! process re-walking Apple's tries in Python to resolve its imports. This is a C ABI library loaded with ctypes, no dependencies.
//!
//! `lw_trie_lookup(data, len, name, name_len, out)` returns:
//!   0 = absent (the Python walk returns None)
//!   1 = found; `out` holds the terminal
//!  <0 = the Python walk raises ValueError; the code names which message (see `ERRORS`, mirrored in dyld_cache.py)

#[repr(C)]
#[derive(Default)]
pub struct Terminal {
    pub flags: u64,
    /// kind 0/1: offset from the image base (Python adds the base); kind 2: absolute
    pub value: u64,
    pub has_resolver: u8,
    pub resolver: u64,
    /// re-export (flags & 8): library ordinal and the alias name's place in `data` (length 0 = same name)
    pub reexport_ordinal: u64,
    pub alias_offset: u64,
    pub alias_length: u64,
}

const NAME_TOO_LONG: i32 = -1; // 'Symbol name exceeds lookup budget'
const CYCLIC: i32 = -2; // 'Cyclic/out-of-range export trie node'
const BUDGET: i32 = -3; // 'Export lookup exceeds traversal budget'
const TERMINAL_BOUNDS: i32 = -4; // 'Export terminal exceeds bounds'
const UNKNOWN_KIND: i32 = -5; // 'Unknown export kind'
const TERMINAL_PAYLOAD: i32 = -6; // 'Unexpected export terminal payload'
const EMPTY_EDGE: i32 = -7; // 'Empty export edge'
const AMBIGUOUS: i32 = -8; // 'Ambiguous export trie edges'
const TRUNCATED: i32 = -9; // Cursor.byte: 'Truncated fixup opcode'
const OVERSIZED: i32 = -10; // Cursor.leb: 'Oversized fixup integer'
const UNTERMINATED: i32 = -11; // Cursor.string: 'Unterminated binding symbol'
const BAD_UTF8: i32 = -12; // Cursor.string decode: UnicodeDecodeError (a ValueError) in Python
const BAD_ARGUMENT: i32 = -13; // null pointer from the caller

/// Cursor over `data[start..end]`, as arm64_dyld.Cursor over a bytes slice.
struct Cursor<'a> {
    data: &'a [u8],
    pos: usize,
}

impl<'a> Cursor<'a> {
    fn byte(&mut self) -> Result<u8, i32> {
        let b = *self.data.get(self.pos).ok_or(TRUNCATED)?;
        self.pos += 1;
        Ok(b)
    }
    /// Unsigned ULEB128, at most 10 bytes, value below 2**64 (Cursor.leb(signed=False)).
    fn leb(&mut self) -> Result<u64, i32> {
        let mut value: u128 = 0;
        let mut shift = 0u32;
        for _ in 0..10 {
            let b = self.byte()?;
            value |= ((b & 127) as u128) << shift;
            shift += 7;
            if b & 128 == 0 {
                if value >= 1u128 << 64 {
                    return Err(OVERSIZED);
                }
                return Ok(value as u64);
            }
        }
        Err(OVERSIZED)
    }
    /// NUL-terminated UTF-8 (Cursor.string): (start, length) within `data`.
    fn string(&mut self) -> Result<(usize, usize), i32> {
        let rest = self.data.get(self.pos..).ok_or(UNTERMINATED)?;
        let length = rest.iter().position(|&b| b == 0).ok_or(UNTERMINATED)?;
        std::str::from_utf8(&rest[..length]).map_err(|_| BAD_UTF8)?;
        let start = self.pos;
        self.pos += length + 1;
        Ok((start, length))
    }
}

fn walk(data: &[u8], name: &[u8], out: &mut Terminal) -> Result<bool, i32> {
    // Python checks len(name) in characters; for valid UTF-8 a byte count over 65536 can include names that are not over in
    // characters, so the byte length is only checked when it could matter, and then in characters.
    if name.len() > 65536 {
        let chars = std::str::from_utf8(name).map(|s| s.chars().count()).unwrap_or(name.len());
        if chars > 65536 {
            return Err(NAME_TOO_LONG);
        }
    }
    let mut offset = 0usize;
    let mut consumed = 0usize;
    let mut seen = std::collections::HashSet::new();
    loop {
        if offset >= data.len() || !seen.insert(offset) {
            return Err(CYCLIC);
        }
        if seen.len() > 65536 {
            return Err(BUDGET);
        }
        let mut cursor = Cursor { data, pos: offset };
        let size = cursor.leb()?;
        let end = (cursor.pos as u128) + (size as u128);
        if end >= data.len() as u128 {
            return Err(TERMINAL_BOUNDS);
        }
        let end = end as usize;
        if consumed == name.len() && size != 0 {
            let mut terminal = Cursor { data: &data[cursor.pos..end], pos: 0 };
            let base = cursor.pos;
            let flags = terminal.leb()?;
            *out = Terminal::default();
            out.flags = flags;
            if flags & 8 != 0 {
                out.reexport_ordinal = terminal.leb()?;
                let (start, length) = terminal.string()?;
                out.alias_offset = (base + start) as u64;
                out.alias_length = length as u64;
            } else {
                out.value = terminal.leb()?;
                if flags & 3 == 3 {
                    return Err(UNKNOWN_KIND);
                }
                if flags & 16 != 0 {
                    out.has_resolver = 1;
                    out.resolver = terminal.leb()?;
                }
            }
            if terminal.pos != terminal.data.len() {
                return Err(TERMINAL_PAYLOAD);
            }
            return Ok(true);
        }
        cursor.pos = end;
        let count = cursor.byte()?;
        let mut matched: Option<(usize, usize)> = None;
        for _ in 0..count {
            let (start, length) = cursor.string()?;
            let child = cursor.leb()?;
            if length == 0 {
                return Err(EMPTY_EDGE);
            }
            let edge = &data[start..start + length];
            if name.len() >= consumed + length && &name[consumed..consumed + length] == edge {
                if matched.is_some() {
                    return Err(AMBIGUOUS);
                }
                matched = Some((child as usize, consumed + length));
            }
        }
        match matched {
            None => return Ok(false),
            Some((child, next)) => {
                offset = child;
                consumed = next;
            }
        }
    }
}

/// # Safety
/// `data` must point to `len` readable bytes and `name` to `name_len` readable bytes; `out` must be writable.
#[no_mangle]
pub unsafe extern "C" fn lw_trie_lookup(data: *const u8, len: usize, name: *const u8, name_len: usize, out: *mut Terminal) -> i32 {
    if data.is_null() || out.is_null() || (name.is_null() && name_len != 0) {
        return BAD_ARGUMENT;
    }
    let data = std::slice::from_raw_parts(data, len);
    let name = if name_len == 0 { &[][..] } else { std::slice::from_raw_parts(name, name_len) };
    match walk(data, name, &mut *out) {
        Ok(true) => 1,
        Ok(false) => 0,
        Err(code) => code,
    }
}

/// ABI version, checked by the Python loader before use.
#[no_mangle]
pub extern "C" fn lw_trie_abi() -> u32 {
    1
}
