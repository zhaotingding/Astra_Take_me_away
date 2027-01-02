//! 原生单遍日志提纯与延迟上下文分词暂存。
//! 使用独立 VirtualAlloc 页块保存待分词片段，完成后整块归还操作系统，避免污染进程默认堆与 Python 小对象池。
use std::collections::VecDeque;
use std::ptr;
use std::slice;
use std::sync::{Mutex, OnceLock};

pub const STATUS_SKIP: i32 = 0;
pub const STATUS_DISTILLED: i32 = 1;
pub const STATUS_PASSTHROUGH: i32 = 2;
pub const STATUS_BUFFER_TOO_SMALL: i32 = 3;
pub const STATUS_BAD_JSON: i32 = -1;
pub const STATUS_BAD_SHAPE: i32 = -2;

pub const CAT_SKILLS: u8 = 0;
pub const CAT_RULES: u8 = 1;
pub const CAT_PLUGINS: u8 = 2;
pub const CAT_TOOLS: u8 = 3;
pub const CAT_MEMORY: u8 = 4;
pub const CAT_COLLABORATION: u8 = 5;
pub const CAT_RUNTIME: u8 = 6;
pub const CAT_SYSTEM: u8 = 7;
pub const CAT_MESSAGES: u8 = 8;
pub const CAT_OTHER: u8 = 9;
pub const CAT_EXCHANGE: u8 = 10;
pub const CAT_COUNT: usize = 11;
const CAT_TOOLS_RESET: u8 = 255;

const CHUNK_SIZE: usize = 512 * 1024;
const MAX_JSON_DEPTH: usize = 192;

#[cfg(windows)]
mod os_mem {
    extern "system" {
        fn VirtualAlloc(addr: *mut u8, size: usize, alloc_type: u32, protect: u32) -> *mut u8;
        fn VirtualFree(addr: *mut u8, size: usize, free_type: u32) -> i32;
    }
    const MEM_COMMIT: u32 = 0x1000;
    const MEM_RESERVE: u32 = 0x2000;
    const MEM_RELEASE: u32 = 0x8000;
    const PAGE_READWRITE: u32 = 0x04;

    pub unsafe fn alloc_pages(size: usize) -> (*mut u8, usize) {
        let cap = size.max(65536).next_multiple_of(65536);
        let ptr = unsafe {
            VirtualAlloc(
                std::ptr::null_mut(),
                cap,
                MEM_COMMIT | MEM_RESERVE,
                PAGE_READWRITE,
            )
        };
        if ptr.is_null() {
            std::alloc::handle_alloc_error(std::alloc::Layout::from_size_align_unchecked(
                cap, 4096,
            ));
        }
        (ptr, cap)
    }

    pub unsafe fn free_pages(ptr: *mut u8, _cap: usize) {
        if !ptr.is_null() {
            unsafe {
                VirtualFree(ptr, 0, MEM_RELEASE);
            }
        }
    }
}

#[cfg(not(windows))]
mod os_mem {
    use std::alloc::{alloc, dealloc, handle_alloc_error, Layout};

    pub unsafe fn alloc_pages(size: usize) -> (*mut u8, usize) {
        let cap = size.max(65536).next_multiple_of(4096);
        let layout = unsafe { Layout::from_size_align_unchecked(cap, 4096) };
        let ptr = unsafe { alloc(layout) };
        if ptr.is_null() {
            handle_alloc_error(layout);
        }
        (ptr, cap)
    }

    pub unsafe fn free_pages(ptr: *mut u8, cap: usize) {
        if !ptr.is_null() {
            let layout = unsafe { Layout::from_size_align_unchecked(cap, 4096) };
            unsafe { dealloc(ptr, layout) };
        }
    }
}

struct PageChunk {
    ptr: *mut u8,
    cap: usize,
    used: usize,
}

unsafe impl Send for PageChunk {}

impl Drop for PageChunk {
    fn drop(&mut self) {
        unsafe { os_mem::free_pages(self.ptr, self.cap) };
        self.ptr = ptr::null_mut();
    }
}

#[derive(Clone, Copy)]
struct FragRef {
    chunk: u32,
    start: u32,
    len: u32,
    cat: u8,
    cacheable: bool,
    is_tools_decl: bool,
}

#[derive(Clone, Copy)]
struct ItemSpan {
    first_frag: u32,
    frag_count: u32,
}

#[derive(Clone, Copy)]
pub struct ArenaMark {
    chunks_len: usize,
    last_used: usize,
    frags_len: usize,
    items_len: usize,
    compacts_len: usize,
}

/// 跨会话共享 512 条规则和工具声明的固定词表计数，不保存原文。
struct SharedCounts {
    entries: VecDeque<([u8; 32], u64)>,
}

impl SharedCounts {
    fn new() -> Self {
        Self {
            entries: VecDeque::with_capacity(512),
        }
    }

    fn get_or_compute(&mut self, digest: [u8; 32], text: &str) -> u64 {
        if let Some(pos) = self.entries.iter().position(|(k, _)| *k == digest) {
            let pair = self.entries.remove(pos).unwrap();
            let count = pair.1;
            self.entries.push_back(pair);
            return count;
        }
        let count = count_tokens(text);
        if self.entries.len() >= 512 {
            self.entries.pop_front();
        }
        self.entries.push_back((digest, count));
        count
    }
}

fn shared_cache() -> &'static Mutex<SharedCounts> {
    static CACHE: OnceLock<Mutex<SharedCounts>> = OnceLock::new();
    CACHE.get_or_init(|| Mutex::new(SharedCounts::new()))
}

fn count_tokens(text: &str) -> u64 {
    let mut n = 0u64;
    super::encode(text, &mut |_| n += 1);
    n
}

fn sha256(data: &[u8]) -> [u8; 32] {
    const K: [u32; 64] = [
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4,
        0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe,
        0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f,
        0x4a7484aa, 0x5cb0a9dc, 0x76f988da, 0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7,
        0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc,
        0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b,
        0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070, 0x19a4c116,
        0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
        0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7,
        0xc67178f2,
    ];
    let mut h: [u32; 8] = [
        0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab,
        0x5be0cd19,
    ];
    let bit_len = (data.len() as u64).wrapping_mul(8);
    let mut blocks = data.chunks_exact(64);
    let compress = |state: &mut [u32; 8], block: &[u8; 64]| {
        let mut w = [0u32; 64];
        for (i, word) in w[..16].iter_mut().enumerate() {
            *word = u32::from_be_bytes(block[i * 4..i * 4 + 4].try_into().unwrap());
        }
        for i in 16..64 {
            let s0 = w[i - 15].rotate_right(7) ^ w[i - 15].rotate_right(18) ^ (w[i - 15] >> 3);
            let s1 = w[i - 2].rotate_right(17) ^ w[i - 2].rotate_right(19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16]
                .wrapping_add(s0)
                .wrapping_add(w[i - 7])
                .wrapping_add(s1);
        }
        let [mut a, mut b, mut c, mut d, mut e, mut f, mut g, mut hh] = *state;
        for i in 0..64 {
            let s1 = e.rotate_right(6) ^ e.rotate_right(11) ^ e.rotate_right(25);
            let ch = (e & f) ^ ((!e) & g);
            let temp1 = hh
                .wrapping_add(s1)
                .wrapping_add(ch)
                .wrapping_add(K[i])
                .wrapping_add(w[i]);
            let s0 = a.rotate_right(2) ^ a.rotate_right(13) ^ a.rotate_right(22);
            let maj = (a & b) ^ (a & c) ^ (b & c);
            let temp2 = s0.wrapping_add(maj);
            hh = g;
            g = f;
            f = e;
            e = d.wrapping_add(temp1);
            d = c;
            c = b;
            b = a;
            a = temp1.wrapping_add(temp2);
        }
        for (dst, val) in state.iter_mut().zip([a, b, c, d, e, f, g, hh]) {
            *dst = dst.wrapping_add(val);
        }
    };
    for block in &mut blocks {
        compress(&mut h, block.try_into().unwrap());
    }
    let rem = blocks.remainder();
    let mut tail = [0u8; 128];
    tail[..rem.len()].copy_from_slice(rem);
    tail[rem.len()] = 0x80;
    let total = if rem.len() < 56 { 64 } else { 128 };
    tail[total - 8..total].copy_from_slice(&bit_len.to_be_bytes());
    for chunk in tail[..total].chunks_exact(64) {
        compress(&mut h, chunk.try_into().unwrap());
    }
    let mut out = [0u8; 32];
    for (i, word) in h.into_iter().enumerate() {
        out[i * 4..i * 4 + 4].copy_from_slice(&word.to_be_bytes());
    }
    out
}

pub struct RolloutStore {
    chunks: Vec<PageChunk>,
    frags: Vec<FragRef>,
    items: Vec<ItemSpan>,
    compacts: Vec<ItemSpan>,
    scratch: Vec<u8>,
}

impl RolloutStore {
    fn new() -> Self {
        Self {
            chunks: Vec::new(),
            frags: Vec::new(),
            items: Vec::new(),
            compacts: Vec::new(),
            scratch: Vec::with_capacity(8192),
        }
    }

    fn mark(&self) -> ArenaMark {
        ArenaMark {
            chunks_len: self.chunks.len(),
            last_used: self.chunks.last().map_or(0, |c| c.used),
            frags_len: self.frags.len(),
            items_len: self.items.len(),
            compacts_len: self.compacts.len(),
        }
    }

    fn truncate(&mut self, mark: ArenaMark) {
        if mark.chunks_len < self.chunks.len() {
            self.chunks.truncate(mark.chunks_len);
        }
        if let Some(last) = self.chunks.last_mut() {
            last.used = last.used.min(mark.last_used);
        }
        self.frags.truncate(mark.frags_len);
        self.items.truncate(mark.items_len);
        self.compacts.truncate(mark.compacts_len);
    }

    fn push_bytes(&mut self, bytes: &[u8]) -> (u32, u32, u32) {
        let len = bytes.len();
        if len == 0 {
            return (0, 0, 0);
        }
        let need_new = match self.chunks.last() {
            Some(c) => c.cap - c.used < len,
            None => true,
        };
        if need_new {
            let alloc_size = len.max(CHUNK_SIZE);
            let (ptr, cap) = unsafe { os_mem::alloc_pages(alloc_size) };
            self.chunks.push(PageChunk { ptr, cap, used: 0 });
        }
        let idx = self.chunks.len() - 1;
        let chunk = &mut self.chunks[idx];
        let start = chunk.used;
        unsafe {
            ptr::copy_nonoverlapping(bytes.as_ptr(), chunk.ptr.add(start), len);
        }
        chunk.used += len;
        (idx as u32, start as u32, len as u32)
    }

    fn push_frag(&mut self, cat: u8, cacheable: bool, is_tools_decl: bool, bytes: &[u8]) {
        if bytes.is_empty() {
            return;
        }
        let (chunk, start, len) = self.push_bytes(bytes);
        self.frags.push(FragRef {
            chunk,
            start,
            len,
            cat,
            cacheable,
            is_tools_decl,
        });
    }

    fn push_tools_reset(&mut self) {
        self.frags.push(FragRef {
            chunk: 0,
            start: 0,
            len: 0,
            cat: CAT_TOOLS_RESET,
            cacheable: false,
            is_tools_decl: true,
        });
    }

    fn slice_of(&self, frag: &FragRef) -> &str {
        let chunk = &self.chunks[frag.chunk as usize];
        let bytes =
            unsafe { slice::from_raw_parts(chunk.ptr.add(frag.start as usize), frag.len as usize) };
        unsafe { std::str::from_utf8_unchecked(bytes) }
    }

    fn count_span(
        &self,
        span: ItemSpan,
        counts_out: &mut [u64; CAT_COUNT],
        tools_out: &mut [u64; CAT_COUNT],
        has_tools_decl: &mut bool,
    ) {
        let start = span.first_frag as usize;
        let end = start + span.frag_count as usize;
        for frag in &self.frags[start..end] {
            if frag.cat == CAT_TOOLS_RESET {
                *tools_out = [0u64; CAT_COUNT];
                *has_tools_decl = true;
                continue;
            }
            let text = self.slice_of(frag);
            let n = if frag.cacheable {
                let digest = sha256(text.as_bytes());
                shared_cache()
                    .lock()
                    .unwrap_or_else(|e| e.into_inner())
                    .get_or_compute(digest, text)
            } else {
                count_tokens(text)
            };
            if frag.is_tools_decl {
                tools_out[frag.cat as usize] += n;
            } else {
                counts_out[frag.cat as usize] += n;
            }
        }
    }
}

fn category(role: &str, kind: &str) -> u8 {
    if kind.starts_with("host_skills.")
        || kind.starts_with("cloud_skills.")
        || kind.starts_with("skills.")
    {
        CAT_SKILLS
    } else if kind.starts_with("agents_md.") || kind.starts_with("permissions.") {
        CAT_RULES
    } else if kind.starts_with("plugins.") || kind.starts_with("tools.deferred_namespaces") {
        CAT_PLUGINS
    } else if kind.starts_with("tools.") {
        CAT_TOOLS
    } else if kind.starts_with("memories.") {
        CAT_MEMORY
    } else if kind.starts_with("multi_agent.") {
        CAT_COLLABORATION
    } else if kind.starts_with("current_time.")
        || kind.starts_with("exec.")
        || kind.starts_with("environments.")
        || kind.starts_with("persistent_mode.turn_budget")
    {
        CAT_RUNTIME
    } else if matches!(role, "developer" | "system") {
        CAT_SYSTEM
    } else if matches!(role, "user" | "assistant") {
        CAT_MESSAGES
    } else {
        CAT_OTHER
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum JKind {
    Null,
    Bool,
    Num,
    Str,
    Arr,
    Obj,
}

#[derive(Clone, Copy)]
struct JVal {
    kind: JKind,
    start: usize,
    end: usize,
    has_escape: bool,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum ParseErr {
    Syntax,
    Fallback,
}

struct Scanner<'a> {
    b: &'a [u8],
    pos: usize,
}

impl<'a> Scanner<'a> {
    fn new(b: &'a [u8]) -> Self {
        Self { b, pos: 0 }
    }

    fn skip_ws(&mut self) {
        while let Some(&c) = self.b.get(self.pos) {
            if matches!(c, b' ' | b'\t' | b'\n' | b'\r') {
                self.pos += 1;
            } else {
                break;
            }
        }
    }

    fn parse_string(&mut self) -> Result<JVal, ParseErr> {
        let start = self.pos;
        if self.b.get(self.pos) != Some(&b'"') {
            return Err(ParseErr::Syntax);
        }
        self.pos += 1;
        let mut has_escape = false;
        while let Some(&c) = self.b.get(self.pos) {
            if c == b'"' {
                self.pos += 1;
                return Ok(JVal {
                    kind: JKind::Str,
                    start,
                    end: self.pos,
                    has_escape,
                });
            }
            if c < 0x20 {
                return Err(ParseErr::Syntax);
            }
            if c == b'\\' {
                has_escape = true;
                self.pos += 1;
                let Some(&esc) = self.b.get(self.pos) else {
                    return Err(ParseErr::Syntax);
                };
                match esc {
                    b'"' | b'\\' | b'/' | b'b' | b'f' | b'n' | b'r' | b't' => self.pos += 1,
                    b'u' => {
                        let Some(hex) = self.b.get(self.pos + 1..self.pos + 5) else {
                            return Err(ParseErr::Syntax);
                        };
                        let code = parse_hex4(hex).ok_or(ParseErr::Syntax)?;
                        self.pos += 5;
                        if (0xD800..=0xDBFF).contains(&code) {
                            if self.b.get(self.pos..self.pos + 2) == Some(b"\\u") {
                                if let Some(h2) = self.b.get(self.pos + 2..self.pos + 6) {
                                    let lo = parse_hex4(h2).ok_or(ParseErr::Syntax)?;
                                    if (0xDC00..=0xDFFF).contains(&lo) {
                                        self.pos += 6;
                                        continue;
                                    }
                                }
                            }
                            return Err(ParseErr::Fallback);
                        } else if (0xDC00..=0xDFFF).contains(&code) {
                            return Err(ParseErr::Fallback);
                        }
                    }
                    _ => return Err(ParseErr::Syntax),
                }
            } else {
                self.pos += 1;
            }
        }
        Err(ParseErr::Syntax)
    }

    fn parse_number(&mut self) -> Result<JVal, ParseErr> {
        let start = self.pos;
        if self.b.get(self.pos) == Some(&b'-') {
            self.pos += 1;
            if self
                .b
                .get(self.pos..)
                .is_some_and(|s| s.starts_with(b"Infinity"))
            {
                return Err(ParseErr::Fallback);
            }
        }
        match self.b.get(self.pos) {
            Some(b'0') => {
                self.pos += 1;
                if self.b.get(self.pos).is_some_and(u8::is_ascii_digit) {
                    return Err(ParseErr::Syntax);
                }
            }
            Some(b'1'..=b'9') => {
                self.pos += 1;
                while self.b.get(self.pos).is_some_and(u8::is_ascii_digit) {
                    self.pos += 1;
                }
            }
            _ => return Err(ParseErr::Syntax),
        }
        if self.b.get(self.pos) == Some(&b'.') {
            self.pos += 1;
            if !self.b.get(self.pos).is_some_and(u8::is_ascii_digit) {
                return Err(ParseErr::Syntax);
            }
            while self.b.get(self.pos).is_some_and(u8::is_ascii_digit) {
                self.pos += 1;
            }
        }
        if matches!(self.b.get(self.pos), Some(b'e' | b'E')) {
            self.pos += 1;
            if matches!(self.b.get(self.pos), Some(b'+' | b'-')) {
                self.pos += 1;
            }
            if !self.b.get(self.pos).is_some_and(u8::is_ascii_digit) {
                return Err(ParseErr::Syntax);
            }
            while self.b.get(self.pos).is_some_and(u8::is_ascii_digit) {
                self.pos += 1;
            }
        }
        Ok(JVal {
            kind: JKind::Num,
            start,
            end: self.pos,
            has_escape: false,
        })
    }

    fn parse_value(&mut self, depth: usize) -> Result<JVal, ParseErr> {
        if depth > MAX_JSON_DEPTH {
            return Err(ParseErr::Fallback);
        }
        self.skip_ws();
        let start = self.pos;
        let Some(&c) = self.b.get(self.pos) else {
            return Err(ParseErr::Syntax);
        };
        match c {
            b'"' => self.parse_string(),
            b'-' | b'0'..=b'9' => self.parse_number(),
            b't' => {
                if self.b.get(self.pos..self.pos + 4) == Some(b"true") {
                    self.pos += 4;
                    Ok(JVal {
                        kind: JKind::Bool,
                        start,
                        end: self.pos,
                        has_escape: false,
                    })
                } else {
                    Err(ParseErr::Syntax)
                }
            }
            b'f' => {
                if self.b.get(self.pos..self.pos + 5) == Some(b"false") {
                    self.pos += 5;
                    Ok(JVal {
                        kind: JKind::Bool,
                        start,
                        end: self.pos,
                        has_escape: false,
                    })
                } else {
                    Err(ParseErr::Syntax)
                }
            }
            b'n' => {
                if self.b.get(self.pos..self.pos + 4) == Some(b"null") {
                    self.pos += 4;
                    Ok(JVal {
                        kind: JKind::Null,
                        start,
                        end: self.pos,
                        has_escape: false,
                    })
                } else {
                    Err(ParseErr::Syntax)
                }
            }
            b'N' | b'I' => Err(ParseErr::Fallback),
            b'[' => {
                self.pos += 1;
                self.skip_ws();
                if self.b.get(self.pos) == Some(&b']') {
                    self.pos += 1;
                    return Ok(JVal {
                        kind: JKind::Arr,
                        start,
                        end: self.pos,
                        has_escape: false,
                    });
                }
                loop {
                    self.parse_value(depth + 1)?;
                    self.skip_ws();
                    match self.b.get(self.pos) {
                        Some(b',') => self.pos += 1,
                        Some(b']') => {
                            self.pos += 1;
                            return Ok(JVal {
                                kind: JKind::Arr,
                                start,
                                end: self.pos,
                                has_escape: false,
                            });
                        }
                        _ => return Err(ParseErr::Syntax),
                    }
                }
            }
            b'{' => {
                self.pos += 1;
                self.skip_ws();
                if self.b.get(self.pos) == Some(&b'}') {
                    self.pos += 1;
                    return Ok(JVal {
                        kind: JKind::Obj,
                        start,
                        end: self.pos,
                        has_escape: false,
                    });
                }
                loop {
                    self.skip_ws();
                    self.parse_string()?;
                    self.skip_ws();
                    if self.b.get(self.pos) != Some(&b':') {
                        return Err(ParseErr::Syntax);
                    }
                    self.pos += 1;
                    self.parse_value(depth + 1)?;
                    self.skip_ws();
                    match self.b.get(self.pos) {
                        Some(b',') => self.pos += 1,
                        Some(b'}') => {
                            self.pos += 1;
                            return Ok(JVal {
                                kind: JKind::Obj,
                                start,
                                end: self.pos,
                                has_escape: false,
                            });
                        }
                        _ => return Err(ParseErr::Syntax),
                    }
                }
            }
            _ => Err(ParseErr::Syntax),
        }
    }
}

fn parse_hex4(bytes: &[u8]) -> Option<u16> {
    let mut val = 0u16;
    for &b in bytes {
        let d = match b {
            b'0'..=b'9' => b - b'0',
            b'a'..=b'f' => b - b'a' + 10,
            b'A'..=b'F' => b - b'A' + 10,
            _ => return None,
        };
        val = (val << 4) | d as u16;
    }
    Some(val)
}

fn decode_str_into<'a>(raw: &'a [u8], val: JVal, buf: &'a mut Vec<u8>) -> &'a str {
    let inner = &raw[val.start + 1..val.end - 1];
    if !val.has_escape {
        return unsafe { std::str::from_utf8_unchecked(inner) };
    }
    buf.clear();
    buf.reserve(inner.len());
    let mut i = 0;
    while i < inner.len() {
        let c = inner[i];
        if c != b'\\' {
            buf.push(c);
            i += 1;
            continue;
        }
        i += 1;
        match inner[i] {
            b'"' => buf.push(b'"'),
            b'\\' => buf.push(b'\\'),
            b'/' => buf.push(b'/'),
            b'b' => buf.push(0x08),
            b'f' => buf.push(0x0c),
            b'n' => buf.push(b'\n'),
            b'r' => buf.push(b'\r'),
            b't' => buf.push(b'\t'),
            b'u' => {
                let hi = parse_hex4(&inner[i + 1..i + 5]).unwrap();
                i += 5;
                let ch = if (0xD800..=0xDBFF).contains(&hi) {
                    let lo = parse_hex4(&inner[i + 2..i + 6]).unwrap();
                    i += 6;
                    let cp = 0x10000 + (((hi as u32 - 0xD800) << 10) | (lo as u32 - 0xDC00));
                    char::from_u32(cp).unwrap()
                } else {
                    char::from_u32(hi as u32).unwrap()
                };
                let mut u = [0u8; 4];
                buf.extend_from_slice(ch.encode_utf8(&mut u).as_bytes());
                continue;
            }
            _ => unreachable!(),
        }
        i += 1;
    }
    unsafe { std::str::from_utf8_unchecked(buf.as_slice()) }
}

fn str_eq(raw: &[u8], val: JVal, target: &str) -> bool {
    if val.kind != JKind::Str {
        return false;
    }
    if !val.has_escape {
        return &raw[val.start + 1..val.end - 1] == target.as_bytes();
    }
    let mut tmp = Vec::new();
    decode_str_into(raw, val, &mut tmp) == target
}

/// 遍历已验证过的 JSON 对象顶层键值。
fn for_each_member(raw: &[u8], obj: JVal, mut f: impl FnMut(JVal, JVal)) {
    let mut sc = Scanner {
        b: raw,
        pos: obj.start + 1,
    };
    sc.skip_ws();
    if sc.b.get(sc.pos) == Some(&b'}') {
        return;
    }
    loop {
        sc.skip_ws();
        let k = sc.parse_string().unwrap();
        sc.skip_ws();
        sc.pos += 1; // ':'
        let v = sc.parse_value(0).unwrap();
        f(k, v);
        sc.skip_ws();
        if sc.b.get(sc.pos) == Some(&b',') {
            sc.pos += 1;
        } else {
            break;
        }
    }
}

/// 遍历已验证过的 JSON 数组顶层元素。
fn for_each_elem(raw: &[u8], arr: JVal, mut f: impl FnMut(usize, JVal)) {
    let mut sc = Scanner {
        b: raw,
        pos: arr.start + 1,
    };
    sc.skip_ws();
    if sc.b.get(sc.pos) == Some(&b']') {
        return;
    }
    let mut idx = 0;
    loop {
        let v = sc.parse_value(0).unwrap();
        f(idx, v);
        idx += 1;
        sc.skip_ws();
        if sc.b.get(sc.pos) == Some(&b',') {
            sc.pos += 1;
        } else {
            break;
        }
    }
}

fn write_py_json_str(s: &str, out: &mut Vec<u8>) {
    out.push(b'"');
    for ch in s.chars() {
        match ch {
            '"' => out.extend_from_slice(b"\\\""),
            '\\' => out.extend_from_slice(b"\\\\"),
            '\x08' => out.extend_from_slice(b"\\b"),
            '\x0c' => out.extend_from_slice(b"\\f"),
            '\n' => out.extend_from_slice(b"\\n"),
            '\r' => out.extend_from_slice(b"\\r"),
            '\t' => out.extend_from_slice(b"\\t"),
            c if (c as u32) < 0x20 => {
                let b = c as u8;
                const HEX: &[u8; 16] = b"0123456789abcdef";
                out.extend_from_slice(&[
                    b'\\',
                    b'u',
                    b'0',
                    b'0',
                    HEX[(b >> 4) as usize],
                    HEX[(b & 0xf) as usize],
                ]);
            }
            c => {
                let mut u = [0u8; 4];
                out.extend_from_slice(c.encode_utf8(&mut u).as_bytes());
            }
        }
    }
    out.push(b'"');
}

/// 按 Python json.dumps(tool, ensure_ascii=False, separators=(',', ':')) 序列化工具定义。
/// 遇到浮点数、-0 或重复键时返回 false 交回 Python 原路径。
fn dump_canonical_json(
    raw: &[u8],
    val: JVal,
    out: &mut Vec<u8>,
    tmp: &mut Vec<u8>,
    trim_media_slot: bool,
) -> bool {
    match val.kind {
        JKind::Null | JKind::Bool => {
            out.extend_from_slice(&raw[val.start..val.end]);
            true
        }
        JKind::Num => {
            let s = &raw[val.start..val.end];
            if s == b"-0" || s.iter().any(|&c| matches!(c, b'.' | b'e' | b'E')) {
                return false;
            }
            out.extend_from_slice(s);
            true
        }
        JKind::Str => {
            let decoded = decode_str_into(raw, val, tmp);
            write_py_json_str(decoded, out);
            true
        }
        JKind::Arr => {
            out.push(b'[');
            let mut ok = true;
            let mut first = true;
            for_each_elem(raw, val, |_, elem| {
                if !ok {
                    return;
                }
                if !first {
                    out.push(b',');
                }
                first = false;
                if trim_media_slot && elem.kind == JKind::Obj {
                    let mut etype = None;
                    for_each_member(raw, elem, |k, v| {
                        if str_eq(raw, k, "type") {
                            etype = Some(v);
                        }
                    });
                    if let Some(tv) = etype {
                        if str_eq(raw, tv, "image")
                            || str_eq(raw, tv, "input_image")
                            || str_eq(raw, tv, "output_image")
                        {
                            out.extend_from_slice(b"{\"type\":");
                            let d = decode_str_into(raw, tv, tmp);
                            write_py_json_str(d, out);
                            out.push(b'}');
                            return;
                        }
                    }
                }
                if !dump_canonical_json(raw, elem, out, tmp, false) {
                    ok = false;
                }
            });
            out.push(b']');
            ok
        }
        JKind::Obj => {
            let mut members: Vec<(JVal, JVal)> = Vec::new();
            for_each_member(raw, val, |k, v| members.push((k, v)));
            for i in 0..members.len() {
                for j in i + 1..members.len() {
                    let ki = &raw[members[i].0.start..members[i].0.end];
                    let kj = &raw[members[j].0.start..members[j].0.end];
                    if ki == kj || members[i].0.has_escape || members[j].0.has_escape {
                        let mut a = Vec::new();
                        let mut b = Vec::new();
                        if decode_str_into(raw, members[i].0, &mut a)
                            == decode_str_into(raw, members[j].0, &mut b)
                        {
                            return false;
                        }
                    }
                }
            }
            out.push(b'{');
            for (idx, (k, v)) in members.into_iter().enumerate() {
                if idx > 0 {
                    out.push(b',');
                }
                let kd = decode_str_into(raw, k, tmp);
                let is_media_list = trim_media_slot && matches!(kd, "content" | "output");
                write_py_json_str(kd, out);
                out.push(b':');
                if !dump_canonical_json(raw, v, out, tmp, is_media_list) {
                    return false;
                }
            }
            out.push(b'}');
            true
        }
    }
}

fn is_truthy_json(raw: &[u8], val: Option<JVal>) -> bool {
    let Some(v) = val else { return false };
    match v.kind {
        JKind::Null => false,
        JKind::Bool => &raw[v.start..v.end] == b"true",
        JKind::Num => {
            let s = &raw[v.start..v.end];
            s.iter().any(|&c| c.is_ascii_digit() && c != b'0')
        }
        JKind::Str => v.end > v.start + 2,
        JKind::Arr | JKind::Obj => {
            let inner = &raw[v.start + 1..v.end - 1];
            inner
                .iter()
                .any(|c| !matches!(c, b' ' | b'\t' | b'\n' | b'\r'))
        }
    }
}

/// 提取单个 response_item 对象的待分词片段并压入 store.frags；若含非常规结构返回 Err(()) 回退 Python。
fn extract_item_frags(raw: &[u8], item: JVal, store: &mut RolloutStore) -> Result<(), ()> {
    if item.kind != JKind::Obj {
        return Ok(());
    }
    let mut ptype = None;
    let mut role = None;
    let mut content = None;
    let mut meta = None;
    let mut tools = None;
    let mut arguments = None;
    let mut input = None;
    let mut output = None;
    for_each_member(raw, item, |k, v| {
        if !k.has_escape {
            match &raw[k.start + 1..k.end - 1] {
                b"type" => ptype = Some(v),
                b"role" => role = Some(v),
                b"content" => content = Some(v),
                b"internal_chat_message_metadata_passthrough" => meta = Some(v),
                b"tools" => tools = Some(v),
                b"arguments" => arguments = Some(v),
                b"input" => input = Some(v),
                b"output" => output = Some(v),
                _ => {}
            }
        } else {
            let mut kb = Vec::new();
            match decode_str_into(raw, k, &mut kb) {
                "type" => ptype = Some(v),
                "role" => role = Some(v),
                "content" => content = Some(v),
                "internal_chat_message_metadata_passthrough" => meta = Some(v),
                "tools" => tools = Some(v),
                "arguments" => arguments = Some(v),
                "input" => input = Some(v),
                "output" => output = Some(v),
                _ => {}
            }
        }
    });
    let Some(pt) = ptype.filter(|v| v.kind == JKind::Str) else {
        return Ok(());
    };
    let mut pt_buf = Vec::new();
    let kind = decode_str_into(raw, pt, &mut pt_buf);
    match kind {
        "additional_tools" => {
            store.push_tools_reset();
            if let Some(tv) = tools {
                if tv.kind == JKind::Arr {
                    let mut json_buf = Vec::new();
                    let mut str_tmp = Vec::new();
                    let mut ok = true;
                    for_each_elem(raw, tv, |_, tool| {
                        if !ok || tool.kind != JKind::Obj {
                            return;
                        }
                        let mut tname = None;
                        for_each_member(raw, tool, |k, v| {
                            if str_eq(raw, k, "name") {
                                tname = Some(v);
                            }
                        });
                        let is_mcp = tname.filter(|v| v.kind == JKind::Str).is_some_and(|v| {
                            decode_str_into(raw, v, &mut str_tmp).starts_with("mcp__")
                        });
                        let cat = if is_mcp { CAT_PLUGINS } else { CAT_TOOLS };
                        json_buf.clear();
                        if !dump_canonical_json(raw, tool, &mut json_buf, &mut str_tmp, false) {
                            ok = false;
                            return;
                        }
                        store.push_frag(cat, true, true, &json_buf);
                    });
                    if !ok {
                        return Err(());
                    }
                } else if is_truthy_json(raw, Some(tv)) {
                    return Err(());
                }
            }
        }
        "message" => {
            let mut role_buf = Vec::new();
            let role_str = match role {
                Some(rv) if rv.kind == JKind::Str => decode_str_into(raw, rv, &mut role_buf),
                _ => "",
            };
            let cacheable = matches!(role_str, "developer" | "system");
            let mut tags: Vec<Option<JVal>> = Vec::new();
            if let Some(mv) = meta {
                if mv.kind == JKind::Obj {
                    let mut kinds_val = None;
                    for_each_member(raw, mv, |k, v| {
                        if str_eq(raw, k, "content_item_kinds") {
                            kinds_val = Some(v);
                        }
                    });
                    if let Some(kv) = kinds_val {
                        if kv.kind == JKind::Arr {
                            for_each_elem(raw, kv, |_, elem| {
                                tags.push(if elem.kind == JKind::Str {
                                    Some(elem)
                                } else {
                                    None
                                });
                            });
                        } else if is_truthy_json(raw, Some(kv)) {
                            return Err(());
                        }
                    }
                } else if is_truthy_json(raw, Some(mv)) {
                    return Err(());
                }
            }
            if let Some(cv) = content {
                if cv.kind == JKind::Arr {
                    let mut tag_buf = Vec::new();
                    let mut txt_buf = Vec::new();
                    for_each_elem(raw, cv, |i, part| {
                        if part.kind != JKind::Obj {
                            return;
                        }
                        let mut part_type = None;
                        let mut part_text = None;
                        for_each_member(raw, part, |k, v| {
                            if str_eq(raw, k, "type") {
                                part_type = Some(v);
                            } else if str_eq(raw, k, "text") {
                                part_text = Some(v);
                            }
                        });
                        let is_text = part_type.is_some_and(|tv| {
                            str_eq(raw, tv, "text")
                                || str_eq(raw, tv, "input_text")
                                || str_eq(raw, tv, "output_text")
                        });
                        if !is_text {
                            return;
                        }
                        if let Some(tx) = part_text.filter(|v| v.kind == JKind::Str) {
                            let text = decode_str_into(raw, tx, &mut txt_buf);
                            if !text.is_empty() {
                                let tag = tags
                                    .get(i)
                                    .and_then(|x| *x)
                                    .map_or("", |tv| decode_str_into(raw, tv, &mut tag_buf));
                                let cat = category(role_str, tag);
                                store.push_frag(cat, cacheable, false, text.as_bytes());
                            }
                        }
                    });
                } else if is_truthy_json(raw, Some(cv)) {
                    return Err(());
                }
            }
        }
        "function_call" | "custom_tool_call" => {
            let chosen = if is_truthy_json(raw, arguments) {
                arguments
            } else {
                input
            };
            if let Some(tv) = chosen.filter(|v| v.kind == JKind::Str) {
                let mut txt_buf = Vec::new();
                let text = decode_str_into(raw, tv, &mut txt_buf);
                if !text.is_empty() {
                    store.push_frag(CAT_EXCHANGE, false, false, text.as_bytes());
                }
            }
        }
        "function_call_output" | "custom_tool_call_output" => {
            if let Some(ov) = output {
                let mut txt_buf = Vec::new();
                if ov.kind == JKind::Arr {
                    for_each_elem(raw, ov, |_, part| {
                        if part.kind != JKind::Obj {
                            return;
                        }
                        let mut part_type = None;
                        let mut part_text = None;
                        for_each_member(raw, part, |k, v| {
                            if str_eq(raw, k, "type") {
                                part_type = Some(v);
                            } else if str_eq(raw, k, "text") {
                                part_text = Some(v);
                            }
                        });
                        let is_text = part_type.is_some_and(|tv| {
                            str_eq(raw, tv, "text")
                                || str_eq(raw, tv, "input_text")
                                || str_eq(raw, tv, "output_text")
                        });
                        if is_text {
                            if let Some(tx) = part_text.filter(|v| v.kind == JKind::Str) {
                                let text = decode_str_into(raw, tx, &mut txt_buf);
                                if !text.is_empty() {
                                    store.push_frag(CAT_EXCHANGE, false, false, text.as_bytes());
                                }
                            }
                        }
                    });
                } else if ov.kind == JKind::Str {
                    let text = decode_str_into(raw, ov, &mut txt_buf);
                    if !text.is_empty() {
                        store.push_frag(CAT_EXCHANGE, false, false, text.as_bytes());
                    }
                }
            }
        }
        _ => {}
    }
    Ok(())
}

fn push_opt_field(out: &mut Vec<u8>, raw: &[u8], first: &mut bool, key: &[u8], val: Option<JVal>) {
    if let Some(v) = val {
        if !*first {
            out.push(b',');
        }
        *first = false;
        out.push(b'"');
        out.extend_from_slice(key);
        out.extend_from_slice(b"\":");
        out.extend_from_slice(&raw[v.start..v.end]);
    }
}

fn push_u32(out: &mut Vec<u8>, mut n: u32) {
    let mut digits = [0u8; 10];
    let mut i = 10;
    if n == 0 {
        out.push(b'0');
        return;
    }
    while n > 0 {
        i -= 1;
        digits[i] = b'0' + (n % 10) as u8;
        n /= 10;
    }
    out.extend_from_slice(&digits[i..]);
}

fn contains_subslice(hay: &[u8], needle: &[u8]) -> bool {
    hay.windows(needle.len()).any(|w| w == needle)
}

fn head_is_interesting(head: &[u8]) -> bool {
    let any_type = contains_subslice(head, b"\"session_meta\"")
        || contains_subslice(head, b"\"event_msg\"")
        || contains_subslice(head, b"\"turn_context\"")
        || contains_subslice(head, b"\"token_usage_record\"")
        || contains_subslice(head, b"\"response_item\"")
        || contains_subslice(head, b"\"compacted\"");
    if !any_type {
        return false;
    }
    if contains_subslice(head, b"\"response_item\"")
        && !(contains_subslice(head, b"\"message\"")
            || contains_subslice(head, b"\"additional_tools\"")
            || contains_subslice(head, b"\"function_call")
            || contains_subslice(head, b"\"custom_tool_call"))
    {
        return false;
    }
    true
}

fn distill_into(store: &mut RolloutStore, raw: &[u8], track_context: bool) -> i32 {
    let head = &raw[..raw.len().min(260)];
    if !head_is_interesting(head) {
        return STATUS_SKIP;
    }
    if std::str::from_utf8(raw).is_err() {
        return STATUS_BAD_JSON;
    }
    let mut sc = Scanner::new(raw);
    let root = match sc.parse_value(0) {
        Ok(v) => v,
        Err(ParseErr::Syntax) => return STATUS_BAD_JSON,
        Err(ParseErr::Fallback) => return STATUS_PASSTHROUGH,
    };
    sc.skip_ws();
    if sc.pos != raw.len() {
        return STATUS_BAD_JSON;
    }
    if root.kind != JKind::Obj {
        return STATUS_BAD_SHAPE;
    }
    let mut ts = None;
    let mut ord = None;
    let mut typ = None;
    let mut payload = None;
    for_each_member(raw, root, |k, v| {
        if !k.has_escape {
            match &raw[k.start + 1..k.end - 1] {
                b"timestamp" => ts = Some(v),
                b"ordinal" => ord = Some(v),
                b"type" => typ = Some(v),
                b"payload" => payload = Some(v),
                _ => {}
            }
        } else {
            let mut kb = Vec::new();
            match decode_str_into(raw, k, &mut kb) {
                "timestamp" => ts = Some(v),
                "ordinal" => ord = Some(v),
                "type" => typ = Some(v),
                "payload" => payload = Some(v),
                _ => {}
            }
        }
    });
    let Some(p) = payload.filter(|v| v.kind == JKind::Obj) else {
        return STATUS_BAD_SHAPE;
    };
    let Some(tv) = typ.filter(|v| v.kind == JKind::Str) else {
        return STATUS_SKIP;
    };
    let mut typ_buf = Vec::new();
    let tname = decode_str_into(raw, tv, &mut typ_buf);
    match tname {
        "session_meta" | "token_usage_record" => STATUS_PASSTHROUGH,
        "turn_context" => {
            let mut turn_id = None;
            let mut thread_id = None;
            let mut model_provider = None;
            let mut model = None;
            let mut model_id = None;
            let mut service_tier = None;
            let mut speed = None;
            let mut effort = None;
            let mut reasoning_effort = None;
            let mut model_reasoning_effort = None;
            let mut reasoning = None;
            let mut collab = None;
            for_each_member(raw, p, |k, v| {
                let mut kb = Vec::new();
                match decode_str_into(raw, k, &mut kb) {
                    "turn_id" => turn_id = Some(v),
                    "thread_id" => thread_id = Some(v),
                    "model_provider" => model_provider = Some(v),
                    "model" => model = Some(v),
                    "model_id" => model_id = Some(v),
                    "service_tier" => service_tier = Some(v),
                    "speed" => speed = Some(v),
                    "effort" => effort = Some(v),
                    "reasoning_effort" => reasoning_effort = Some(v),
                    "model_reasoning_effort" => model_reasoning_effort = Some(v),
                    "reasoning" => reasoning = Some(v),
                    "collaboration_mode" => collab = Some(v),
                    _ => {}
                }
            });
            store.scratch.clear();
            store
                .scratch
                .extend_from_slice(b"{\"type\":\"turn_context\"");
            let mut first = false;
            push_opt_field(&mut store.scratch, raw, &mut first, b"timestamp", ts);
            push_opt_field(&mut store.scratch, raw, &mut first, b"ordinal", ord);
            store.scratch.extend_from_slice(b",\"payload\":{");
            let mut pf = true;
            push_opt_field(&mut store.scratch, raw, &mut pf, b"turn_id", turn_id);
            push_opt_field(&mut store.scratch, raw, &mut pf, b"thread_id", thread_id);
            push_opt_field(
                &mut store.scratch,
                raw,
                &mut pf,
                b"model_provider",
                model_provider,
            );
            push_opt_field(&mut store.scratch, raw, &mut pf, b"model", model);
            push_opt_field(&mut store.scratch, raw, &mut pf, b"model_id", model_id);
            push_opt_field(
                &mut store.scratch,
                raw,
                &mut pf,
                b"service_tier",
                service_tier,
            );
            push_opt_field(&mut store.scratch, raw, &mut pf, b"speed", speed);
            push_opt_field(&mut store.scratch, raw, &mut pf, b"effort", effort);
            push_opt_field(
                &mut store.scratch,
                raw,
                &mut pf,
                b"reasoning_effort",
                reasoning_effort,
            );
            push_opt_field(
                &mut store.scratch,
                raw,
                &mut pf,
                b"model_reasoning_effort",
                model_reasoning_effort,
            );
            if let Some(rv) = reasoning.filter(|v| v.kind == JKind::Obj) {
                let mut reff = None;
                for_each_member(raw, rv, |k, v| {
                    if str_eq(raw, k, "effort") {
                        reff = Some(v);
                    }
                });
                if let Some(ev) = reff {
                    if !pf {
                        store.scratch.push(b',');
                    }
                    pf = false;
                    store
                        .scratch
                        .extend_from_slice(b"\"reasoning\":{\"effort\":");
                    store.scratch.extend_from_slice(&raw[ev.start..ev.end]);
                    store.scratch.push(b'}');
                }
            }
            if let Some(cv) = collab.filter(|v| v.kind == JKind::Obj) {
                let mut settings = None;
                for_each_member(raw, cv, |k, v| {
                    if str_eq(raw, k, "settings") {
                        settings = Some(v);
                    }
                });
                if let Some(sv) = settings.filter(|v| v.kind == JKind::Obj) {
                    let (mut sm, mut st, mut se) = (None, None, None);
                    for_each_member(raw, sv, |k, v| {
                        if str_eq(raw, k, "model") {
                            sm = Some(v);
                        } else if str_eq(raw, k, "service_tier") {
                            st = Some(v);
                        } else if str_eq(raw, k, "reasoning_effort") {
                            se = Some(v);
                        }
                    });
                    if sm.is_some() || st.is_some() || se.is_some() {
                        if !pf {
                            store.scratch.push(b',');
                        }
                        store
                            .scratch
                            .extend_from_slice(b"\"collaboration_mode\":{\"settings\":{");
                        let mut sf = true;
                        push_opt_field(&mut store.scratch, raw, &mut sf, b"model", sm);
                        push_opt_field(&mut store.scratch, raw, &mut sf, b"service_tier", st);
                        push_opt_field(&mut store.scratch, raw, &mut sf, b"reasoning_effort", se);
                        store.scratch.extend_from_slice(b"}}");
                    }
                }
            }
            store.scratch.extend_from_slice(b"}}");
            STATUS_DISTILLED
        }
        "event_msg" => {
            let mut ptype = None;
            let mut turn_id = None;
            let mut thread_id = None;
            let mut started_ms = None;
            let mut completed_ms = None;
            let mut item_id = None;
            let mut item = None;
            for_each_member(raw, p, |k, v| {
                let mut kb = Vec::new();
                match decode_str_into(raw, k, &mut kb) {
                    "type" => ptype = Some(v),
                    "turn_id" => turn_id = Some(v),
                    "thread_id" => thread_id = Some(v),
                    "started_at_ms" => started_ms = Some(v),
                    "completed_at_ms" => completed_ms = Some(v),
                    "item_id" => item_id = Some(v),
                    "item" => item = Some(v),
                    _ => {}
                }
            });
            let Some(kv) = ptype.filter(|v| v.kind == JKind::Str) else {
                return STATUS_SKIP;
            };
            let mut kbuf = Vec::new();
            let kind = decode_str_into(raw, kv, &mut kbuf);
            match kind {
                "item_started" | "item_completed" => {
                    if let Some(iv) = item {
                        if iv.kind != JKind::Obj && iv.kind != JKind::Null {
                            return STATUS_PASSTHROUGH;
                        }
                    }
                    let mut itype = None;
                    let mut iid = None;
                    let mut iphase = None;
                    if let Some(iv) = item.filter(|v| v.kind == JKind::Obj) {
                        for_each_member(raw, iv, |k, v| {
                            if str_eq(raw, k, "type") {
                                itype = Some(v);
                            } else if str_eq(raw, k, "id") {
                                iid = Some(v);
                            } else if str_eq(raw, k, "phase") {
                                iphase = Some(v);
                            }
                        });
                    }
                    if kind == "item_completed" {
                        if let Some(itv) = itype.filter(|v| v.kind == JKind::Str) {
                            let mut ibuf = Vec::new();
                            let iname = decode_str_into(raw, itv, &mut ibuf);
                            if matches!(iname, "UserMessage" | "userMessage" | "user_message") {
                                return STATUS_PASSTHROUGH;
                            }
                            if iname == "AgentMessage"
                                && iphase.is_some_and(|pv| str_eq(raw, pv, "final_answer"))
                            {
                                if raw.len() <= 8192 {
                                    return STATUS_PASSTHROUGH;
                                }
                            }
                        }
                    }
                    if kind == "item_completed"
                        && itype.is_some_and(|v| str_eq(raw, v, "AgentMessage"))
                        && iphase.is_some_and(|pv| str_eq(raw, pv, "final_answer"))
                    {
                        return STATUS_PASSTHROUGH;
                    }
                    store.scratch.clear();
                    store.scratch.extend_from_slice(b"{\"type\":\"event_msg\"");
                    let mut first = false;
                    push_opt_field(&mut store.scratch, raw, &mut first, b"timestamp", ts);
                    push_opt_field(&mut store.scratch, raw, &mut first, b"ordinal", ord);
                    store.scratch.extend_from_slice(b",\"payload\":{");
                    let mut pf = true;
                    push_opt_field(&mut store.scratch, raw, &mut pf, b"type", ptype);
                    push_opt_field(&mut store.scratch, raw, &mut pf, b"turn_id", turn_id);
                    push_opt_field(&mut store.scratch, raw, &mut pf, b"thread_id", thread_id);
                    push_opt_field(
                        &mut store.scratch,
                        raw,
                        &mut pf,
                        b"started_at_ms",
                        started_ms,
                    );
                    push_opt_field(
                        &mut store.scratch,
                        raw,
                        &mut pf,
                        b"completed_at_ms",
                        completed_ms,
                    );
                    push_opt_field(&mut store.scratch, raw, &mut pf, b"item_id", item_id);
                    if item.filter(|v| v.kind == JKind::Obj).is_some() {
                        if !pf {
                            store.scratch.push(b',');
                        }
                        store.scratch.extend_from_slice(b"\"item\":{");
                        let mut inf = true;
                        push_opt_field(&mut store.scratch, raw, &mut inf, b"type", itype);
                        push_opt_field(&mut store.scratch, raw, &mut inf, b"id", iid);
                        store.scratch.push(b'}');
                    }
                    store.scratch.extend_from_slice(b"}}");
                    STATUS_DISTILLED
                }
                "user_message"
                | "thread_settings_applied"
                | "model_reroute"
                | "task_started"
                | "turn_started"
                | "task_complete"
                | "task_completed"
                | "turn_complete"
                | "turn_completed"
                | "turn_aborted"
                | "token_count" => STATUS_PASSTHROUGH,
                _ => STATUS_SKIP,
            }
        }
        "compacted" => {
            let mut thread_id = None;
            let mut history = None;
            for_each_member(raw, p, |k, v| {
                if str_eq(raw, k, "thread_id") {
                    thread_id = Some(v);
                } else if str_eq(raw, k, "replacement_history") {
                    history = Some(v);
                }
            });
            if let Some(hv) = history {
                if hv.kind != JKind::Arr && hv.kind != JKind::Null {
                    return STATUS_PASSTHROUGH;
                }
            }
            let mark = store.mark();
            let first_frag = store.frags.len() as u32;
            let mut has_tools = false;
            let mut fallback = false;
            if let Some(hv) = history.filter(|v| v.kind == JKind::Arr) {
                for_each_elem(raw, hv, |_, elem| {
                    if fallback || elem.kind != JKind::Obj {
                        return;
                    }
                    let mut etype = None;
                    for_each_member(raw, elem, |k, v| {
                        if str_eq(raw, k, "type") {
                            etype = Some(v);
                        }
                    });
                    if etype.is_some_and(|tv| str_eq(raw, tv, "additional_tools")) {
                        has_tools = true;
                    }
                    if track_context && extract_item_frags(raw, elem, store).is_err() {
                        fallback = true;
                    }
                });
            }
            if fallback {
                store.truncate(mark);
                return STATUS_PASSTHROUGH;
            }
            let compact_id = if track_context {
                let frag_count = store.frags.len() as u32 - first_frag;
                store.compacts.push(ItemSpan {
                    first_frag,
                    frag_count,
                });
                store.compacts.len() as u32
            } else {
                0
            };
            store.scratch.clear();
            store
                .scratch
                .extend_from_slice(b"{\"type\":\"compacted\",\"_compact\":");
            push_u32(&mut store.scratch, compact_id);
            store.scratch.extend_from_slice(if has_tools {
                b",\"_has_tools\":true"
            } else {
                b",\"_has_tools\":false"
            });
            let mut first = false;
            push_opt_field(&mut store.scratch, raw, &mut first, b"timestamp", ts);
            push_opt_field(&mut store.scratch, raw, &mut first, b"ordinal", ord);
            store.scratch.extend_from_slice(b",\"payload\":{");
            let mut pf = true;
            push_opt_field(&mut store.scratch, raw, &mut pf, b"thread_id", thread_id);
            store.scratch.extend_from_slice(b"}}");
            STATUS_DISTILLED
        }
        "response_item" => {
            let mut ptype = None;
            let mut role = None;
            let mut pid = None;
            let mut call_id = None;
            let mut turn_id = None;
            let mut thread_id = None;
            let mut name = None;
            let mut meta = None;
            for_each_member(raw, p, |k, v| {
                let mut kb = Vec::new();
                match decode_str_into(raw, k, &mut kb) {
                    "type" => ptype = Some(v),
                    "role" => role = Some(v),
                    "id" => pid = Some(v),
                    "call_id" => call_id = Some(v),
                    "turn_id" => turn_id = Some(v),
                    "thread_id" => thread_id = Some(v),
                    "name" => name = Some(v),
                    "internal_chat_message_metadata_passthrough" => meta = Some(v),
                    _ => {}
                }
            });
            if role.is_some_and(|rv| str_eq(raw, rv, "user")) {
                return STATUS_PASSTHROUGH;
            }
            if let Some(mv) = meta {
                if mv.kind != JKind::Obj && mv.kind != JKind::Null {
                    return STATUS_PASSTHROUGH;
                }
            }
            let is_call = ptype.is_some_and(|tv| {
                str_eq(raw, tv, "function_call")
                    || str_eq(raw, tv, "function_call_output")
                    || str_eq(raw, tv, "custom_tool_call")
                    || str_eq(raw, tv, "custom_tool_call_output")
            });
            let mark = store.mark();
            let first_frag = store.frags.len() as u32;
            if track_context && extract_item_frags(raw, p, store).is_err() {
                store.truncate(mark);
                return STATUS_PASSTHROUGH;
            }
            let frag_count = store.frags.len() as u32 - first_frag;
            let mix_id = if track_context && frag_count > 0 {
                store.items.push(ItemSpan {
                    first_frag,
                    frag_count,
                });
                store.items.len() as u32
            } else {
                0
            };
            if !is_call && mix_id == 0 {
                return STATUS_SKIP;
            }
            store.scratch.clear();
            store
                .scratch
                .extend_from_slice(b"{\"type\":\"response_item\",\"_mix\":");
            push_u32(&mut store.scratch, mix_id);
            let mut first = false;
            push_opt_field(&mut store.scratch, raw, &mut first, b"timestamp", ts);
            push_opt_field(&mut store.scratch, raw, &mut first, b"ordinal", ord);
            store.scratch.extend_from_slice(b",\"payload\":{");
            let mut pf = true;
            push_opt_field(&mut store.scratch, raw, &mut pf, b"type", ptype);
            push_opt_field(&mut store.scratch, raw, &mut pf, b"id", pid);
            push_opt_field(&mut store.scratch, raw, &mut pf, b"call_id", call_id);
            push_opt_field(&mut store.scratch, raw, &mut pf, b"thread_id", thread_id);
            if is_call {
                push_opt_field(&mut store.scratch, raw, &mut pf, b"turn_id", turn_id);
                push_opt_field(&mut store.scratch, raw, &mut pf, b"name", name);
                if let Some(mv) = meta.filter(|v| v.kind == JKind::Obj) {
                    let (mut mturn, mut mcreate) = (None, None);
                    for_each_member(raw, mv, |k, v| {
                        if str_eq(raw, k, "turn_id") {
                            mturn = Some(v);
                        } else if str_eq(raw, k, "create_time") {
                            mcreate = Some(v);
                        }
                    });
                    if mturn.is_some() || mcreate.is_some() {
                        if !pf {
                            store.scratch.push(b',');
                        }
                        store
                            .scratch
                            .extend_from_slice(b"\"internal_chat_message_metadata_passthrough\":{");
                        let mut mf = true;
                        push_opt_field(&mut store.scratch, raw, &mut mf, b"turn_id", mturn);
                        push_opt_field(&mut store.scratch, raw, &mut mf, b"create_time", mcreate);
                        store.scratch.push(b'}');
                    }
                }
            }
            store.scratch.extend_from_slice(b"}}");
            STATUS_DISTILLED
        }
        _ => STATUS_SKIP,
    }
}

#[no_mangle]
pub extern "C" fn astra_rollout_new_v1() -> *mut RolloutStore {
    std::panic::catch_unwind(|| Box::into_raw(Box::new(RolloutStore::new())))
        .unwrap_or(ptr::null_mut())
}

/// # Safety
/// `store` must be null or a valid pointer returned by `astra_rollout_new_v1` and not yet freed.
#[no_mangle]
pub unsafe extern "C" fn astra_rollout_free_v1(store: *mut RolloutStore) {
    if !store.is_null() {
        let _ = std::panic::catch_unwind(|| unsafe { drop(Box::from_raw(store)) });
    }
}

/// # Safety
/// `store` and `out_mark` must be valid non-null pointers.
#[no_mangle]
pub unsafe extern "C" fn astra_rollout_mark_v1(
    store: *const RolloutStore,
    out_mark: *mut usize,
) -> i32 {
    if store.is_null() || out_mark.is_null() {
        return 0;
    }
    let m = unsafe { (*store).mark() };
    let dst = unsafe { slice::from_raw_parts_mut(out_mark, 5) };
    dst[0] = m.chunks_len;
    dst[1] = m.last_used;
    dst[2] = m.frags_len;
    dst[3] = m.items_len;
    dst[4] = m.compacts_len;
    1
}

/// # Safety
/// `store` and `in_mark` (5 usizes) must be valid non-null pointers.
#[no_mangle]
pub unsafe extern "C" fn astra_rollout_truncate_v1(
    store: *mut RolloutStore,
    in_mark: *const usize,
) -> i32 {
    if store.is_null() || in_mark.is_null() {
        return 0;
    }
    let src = unsafe { slice::from_raw_parts(in_mark, 5) };
    let mark = ArenaMark {
        chunks_len: src[0],
        last_used: src[1],
        frags_len: src[2],
        items_len: src[3],
        compacts_len: src[4],
    };
    unsafe { (*store).truncate(mark) };
    1
}

/// 扫描并提纯单行 JSONL。
/// 返回 STATUS_DISTILLED 时将精简 JSON 写入 out_buf，实际长度写入 *out_len。
/// 返回 STATUS_BUFFER_TOO_SMALL 时将所需长度写入 *out_len，可调用 astra_rollout_scratch_v1 读取。
///
/// # Safety
/// 指针在调用期间必须有效可读/可写。
#[no_mangle]
pub unsafe extern "C" fn astra_rollout_line_v1(
    store: *mut RolloutStore,
    line: *const u8,
    len: usize,
    track_context: i32,
    out_buf: *mut u8,
    out_cap: usize,
    out_len: *mut usize,
) -> i32 {
    if store.is_null() || line.is_null() || out_len.is_null() {
        return STATUS_PASSTHROUGH;
    }
    std::panic::catch_unwind(|| {
        let st = unsafe { &mut *store };
        let raw = unsafe { slice::from_raw_parts(line, len) };
        let code = distill_into(st, raw, track_context != 0);
        if code == STATUS_DISTILLED {
            let n = st.scratch.len();
            unsafe { *out_len = n };
            if out_buf.is_null() || n > out_cap {
                return STATUS_BUFFER_TOO_SMALL;
            }
            unsafe { ptr::copy_nonoverlapping(st.scratch.as_ptr(), out_buf, n) };
        }
        code
    })
    .unwrap_or(STATUS_PASSTHROUGH)
}

/// 读取最近一次 STATUS_BUFFER_TOO_SMALL 暂存在 scratch 内的精简 JSON。
///
/// # Safety
/// `store` 与 `out_buf`（至少 `out_cap` 可写字节）必须有效。
#[no_mangle]
pub unsafe extern "C" fn astra_rollout_scratch_v1(
    store: *const RolloutStore,
    out_buf: *mut u8,
    out_cap: usize,
) -> isize {
    if store.is_null() || out_buf.is_null() {
        return -1;
    }
    let st = unsafe { &*store };
    let n = st.scratch.len();
    if n > out_cap {
        return -1;
    }
    unsafe { ptr::copy_nonoverlapping(st.scratch.as_ptr(), out_buf, n) };
    n as isize
}

/// 对已提取的单个 response_item（1-based mix_id）或 compacted（1-based compact_id）执行原生分词分类。
/// `is_compact == 0` 时读取 `items[id - 1]`；`is_compact != 0` 时读取 `compacts[id - 1]`。
/// `counts_out` 与 `tools_out` 均为 11 个 u64，返回 `has_tools_decl`（0 或 1），错误返回 -1。
///
/// # Safety
/// `store`、`counts_out`（11 × u64）与 `tools_out`（11 × u64）必须有效。
#[no_mangle]
pub unsafe extern "C" fn astra_rollout_count_v1(
    store: *const RolloutStore,
    id: u32,
    is_compact: i32,
    counts_out: *mut u64,
    tools_out: *mut u64,
) -> i32 {
    if store.is_null() || id == 0 || counts_out.is_null() || tools_out.is_null() {
        return -1;
    }
    std::panic::catch_unwind(|| {
        let st = unsafe { &*store };
        let list = if is_compact != 0 {
            &st.compacts
        } else {
            &st.items
        };
        let Some(&span) = list.get(id as usize - 1) else {
            return -1;
        };
        let mut counts = [0u64; CAT_COUNT];
        let mut tools = [0u64; CAT_COUNT];
        let mut has_tools = false;
        st.count_span(span, &mut counts, &mut tools, &mut has_tools);
        unsafe {
            ptr::copy_nonoverlapping(counts.as_ptr(), counts_out, CAT_COUNT);
            ptr::copy_nonoverlapping(tools.as_ptr(), tools_out, CAT_COUNT);
        }
        i32::from(has_tools)
    })
    .unwrap_or(-1)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sha256_matches_nist_vectors() {
        let empty = sha256(b"");
        assert_eq!(empty[..4], [0xe3, 0xb0, 0xc4, 0x42]);
        let abc = sha256(b"abc");
        assert_eq!(abc[..4], [0xba, 0x78, 0x16, 0xbf]);
    }

    #[test]
    fn distills_response_items_and_counts_categories() {
        let store = astra_rollout_new_v1();
        assert!(!store.is_null());
        let line = br#"{"timestamp":"2026-12-30T01:02:03Z","ordinal":7,"type":"response_item","payload":{"type":"function_call_output","call_id":"c1","turn_id":"t1","output":"hello world"}}"#;
        let mut buf = [0u8; 512];
        let mut out_len = 0usize;
        let code = unsafe {
            astra_rollout_line_v1(
                store,
                line.as_ptr(),
                line.len(),
                1,
                buf.as_mut_ptr(),
                buf.len(),
                &mut out_len,
            )
        };
        assert_eq!(code, STATUS_DISTILLED);
        let distilled = std::str::from_utf8(&buf[..out_len]).unwrap();
        assert!(distilled.contains("\"_mix\":1"));
        assert!(!distilled.contains("hello world"));

        let mut counts = [0u64; CAT_COUNT];
        let mut tools = [0u64; CAT_COUNT];
        let has_tools =
            unsafe { astra_rollout_count_v1(store, 1, 0, counts.as_mut_ptr(), tools.as_mut_ptr()) };
        assert_eq!(has_tools, 0);
        assert_eq!(counts[CAT_EXCHANGE as usize], 2);

        // Unhandled event_msg delta lines are skipped outright.
        let delta = br#"{"timestamp":"2026-12-30T01:02:04Z","type":"event_msg","payload":{"type":"agent_message_delta","delta":"streaming..."}}"#;
        let code2 = unsafe {
            astra_rollout_line_v1(
                store,
                delta.as_ptr(),
                delta.len(),
                1,
                buf.as_mut_ptr(),
                buf.len(),
                &mut out_len,
            )
        };
        assert_eq!(code2, STATUS_SKIP);

        // Segment mark & truncate rolls back uncommitted items cleanly.
        let mut mark = [0usize; 5];
        assert_eq!(
            unsafe { astra_rollout_mark_v1(store, mark.as_mut_ptr()) },
            1
        );
        let msg = br#"{"timestamp":"2026-12-30T01:02:05Z","type":"response_item","payload":{"type":"message","role":"assistant","content":[{"type":"output_text","text":"hello world"}]}}"#;
        assert_eq!(
            unsafe {
                astra_rollout_line_v1(
                    store,
                    msg.as_ptr(),
                    msg.len(),
                    1,
                    buf.as_mut_ptr(),
                    buf.len(),
                    &mut out_len,
                )
            },
            STATUS_DISTILLED
        );
        assert_eq!(
            unsafe { astra_rollout_truncate_v1(store, mark.as_ptr()) },
            1
        );
        assert_eq!(
            unsafe { astra_rollout_count_v1(store, 2, 0, counts.as_mut_ptr(), tools.as_mut_ptr()) },
            -1
        );

        unsafe { astra_rollout_free_v1(store) };
    }

    #[test]
    fn canonical_tool_json_matches_python_separators_and_media_trim() {
        let store = astra_rollout_new_v1();
        let line = r#"{"timestamp":"2026-12-30T01:00:00Z","type":"compacted","payload":{"thread_id":"s1","replacement_history":[{"type":"additional_tools","tools":[{"name":"mcp__demo","description":"中文\/test"}]},{"type":"message","role":"developer","internal_chat_message_metadata_passthrough":{"content_item_kinds":["agents_md.root"]},"content":[{"type":"input_text","text":"hello world"},{"type":"input_image","image_url":"bad"}]}]}}"#.as_bytes();
        let mut buf = [0u8; 512];
        let mut out_len = 0usize;
        let code = unsafe {
            astra_rollout_line_v1(
                store,
                line.as_ptr(),
                line.len(),
                1,
                buf.as_mut_ptr(),
                buf.len(),
                &mut out_len,
            )
        };
        assert_eq!(code, STATUS_DISTILLED);
        let distilled = std::str::from_utf8(&buf[..out_len]).unwrap();
        assert!(distilled.contains("\"_compact\":1"));
        assert!(distilled.contains("\"_has_tools\":true"));
        let mut counts = [0u64; CAT_COUNT];
        let mut tools = [0u64; CAT_COUNT];
        let has_tools =
            unsafe { astra_rollout_count_v1(store, 1, 1, counts.as_mut_ptr(), tools.as_mut_ptr()) };
        assert_eq!(has_tools, 1);
        assert_eq!(counts[CAT_RULES as usize], 2);
        assert!(tools[CAT_PLUGINS as usize] > 0);
        unsafe { astra_rollout_free_v1(store) };
    }
}
