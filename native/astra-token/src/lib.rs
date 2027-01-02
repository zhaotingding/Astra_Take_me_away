use std::cmp::Reverse;
use std::collections::BinaryHeap;

mod events;
mod rollout;

const TABLE: &[u8] = include_bytes!(concat!(env!("OUT_DIR"), "/table"));
const OFFSETS: &[u8] = include_bytes!(concat!(env!("OUT_DIR"), "/offsets"));
const TOKENS: &[u8] = include_bytes!(concat!(env!("OUT_DIR"), "/tokens"));

// 固定词表的三段只读数据直接映射自 DLL，不再构造正反两套散列表。
fn word(data: &[u8], i: usize) -> usize {
    u32::from_le_bytes(data[i * 4..i * 4 + 4].try_into().unwrap()) as usize
}
fn rank(s: &[u8]) -> Option<u32> {
    if s.len() > 128 {
        return None;
    }
    // 哈希只定位候选，必须逐字节比较，碰撞不改变 Token ID。
    let mut h = 2166136261u32;
    for &x in s {
        h = (h ^ x as u32).wrapping_mul(16777619);
    }
    let mask = TABLE.len() / 4 - 1;
    let mut i = h as usize & mask;
    loop {
        let r = word(TABLE, i).checked_sub(1)?;
        let start = word(OFFSETS, r);
        if s == &TOKENS[start..word(OFFSETS, r + 1)] {
            return Some(r as u32);
        }
        i = (i + 1) & mask;
    }
}
fn piece(s: &[u8], emit: &mut impl FnMut(u32)) {
    if let Some(v) = rank(s) {
        emit(v);
        return;
    }
    let n = s.len();
    // 短片段在栈上合并。相同优先级始终选靠左的边。
    if n < 64 {
        let mut edges = [0usize; 65];
        let mut ranks = [u32::MAX; 64];
        for (i, edge) in edges[..=n].iter_mut().enumerate() {
            *edge = i;
        }
        for i in 0..n - 1 {
            ranks[i] = rank(&s[i..i + 2]).unwrap_or(u32::MAX);
        }
        let mut len = n;
        loop {
            let mut pos = 0;
            for i in 1..len - 1 {
                if ranks[i] < ranks[pos] {
                    pos = i;
                }
            }
            if ranks[pos] == u32::MAX {
                break;
            }
            edges.copy_within(pos + 2..=len, pos + 1);
            ranks.copy_within(pos + 1..len, pos);
            len -= 1;
            if pos > 0 {
                ranks[pos - 1] = rank(&s[edges[pos - 1]..edges[pos + 1]]).unwrap_or(u32::MAX);
            }
            if pos + 1 < len {
                ranks[pos] = rank(&s[edges[pos]..edges[pos + 2]]).unwrap_or(u32::MAX);
            }
        }
        for p in edges[..=len].windows(2) {
            emit(rank(&s[p[0]..p[1]]).unwrap());
        }
        return;
    }
    // 长片段用相邻索引和优先队列，跳过已经合并的过期边。
    let mut prev: Vec<usize> = (0..=n).map(|i| i.saturating_sub(1)).collect();
    let mut next: Vec<usize> = (1..=n + 1).collect();
    let mut q = BinaryHeap::new();
    for i in 0..n - 1 {
        if let Some(r) = rank(&s[i..i + 2]) {
            q.push(Reverse((r, i, i + 1, i + 2)));
        }
    }
    while let Some(Reverse((_, a, b, c))) = q.pop() {
        if next[a] != b || next[b] != c {
            continue;
        }
        next[a] = c;
        next[b] = 0;
        prev[c] = a;
        if a != 0 {
            let p = prev[a];
            if let Some(r) = rank(&s[p..c]) {
                q.push(Reverse((r, p, a, c)));
            }
        }
        if c != n {
            let d = next[c];
            if let Some(r) = rank(&s[a..d]) {
                q.push(Reverse((r, a, c, d)));
            }
        }
    }
    let mut i = 0;
    while i < n {
        emit(rank(&s[i..next[i]]).unwrap());
        i = next[i];
    }
}
// 顺序对应 build.rs 中的五个 Unicode 类。
const LETTER: u8 = 1;
const NUMBER: u8 = 2;
const SPACE: u8 = 4;
const UPPER: u8 = 8;
const LOWER: u8 = 16;
const CLASSES: &[u8] = include_bytes!(concat!(env!("OUT_DIR"), "/classes"));

fn in_class(c: char, mask: u8) -> bool {
    CLASSES[c as usize] & mask != 0
}

fn suffix(s: &str) -> usize {
    let Some(rest) = s.strip_prefix('\'') else {
        return 0;
    };
    if rest.starts_with('ſ') {
        return 3;
    }
    let b = rest.as_bytes();
    match b.first().map(u8::to_ascii_lowercase) {
        Some(b's' | b't' | b'm' | b'd') => 2,
        Some(b'r' | b'v') if b.get(1).is_some_and(|v| v.eq_ignore_ascii_case(&b'e')) => 3,
        Some(b'l') if b.get(1).is_some_and(|v| v.eq_ignore_ascii_case(&b'l')) => 3,
        _ => 0,
    }
}

// 优先尝试大写类* + 小写类+，再尝试大写类+ + 小写类*。
// 两类共享修饰字母、无大小写字母和组合符，需保留第一个分支的回退位置。
fn letters(s: &str) -> (usize, bool) {
    let mut end = 0;
    let mut both = 0;
    for c in s.chars() {
        if !in_class(c, UPPER) {
            break;
        }
        end += c.len_utf8();
        if in_class(c, LOWER) {
            both = end;
        }
    }
    let upper_end = end;
    for c in s[end..].chars() {
        if !in_class(c, LOWER) {
            break;
        }
        end += c.len_utf8();
    }
    if end > upper_end {
        (end, true)
    } else if both > 0 {
        (both, true)
    } else {
        (end, false)
    }
}

fn split_at(s: &str) -> usize {
    let first = s.chars().next().unwrap();
    if in_class(first, NUMBER) {
        return s
            .chars()
            .take(3)
            .take_while(|&c| in_class(c, NUMBER))
            .map(char::len_utf8)
            .sum();
    }
    let prefix = if !in_class(first, LETTER) && !matches!(first, '\r' | '\n') {
        first.len_utf8()
    } else {
        0
    };
    let (len, lower) = letters(&s[prefix..]);
    let word = if prefix > 0 && !lower && in_class(first, UPPER | LOWER) {
        letters(s).0
    } else if len > 0 {
        prefix + len
    } else {
        0
    };
    if word != 0 {
        return word + suffix(&s[word..]);
    }
    let offset = usize::from(first == ' ');
    let mut end = offset;
    for c in s[offset..].chars() {
        if in_class(c, LETTER | NUMBER | SPACE) {
            break;
        }
        end += c.len_utf8();
    }
    if end > offset {
        while matches!(s.as_bytes().get(end), Some(b'\r' | b'\n' | b'/')) {
            end += 1;
        }
        return end;
    }
    // 一串空白优先取到最后一个换行；非末尾空白应给下一段保留最后一个字符。
    let (mut end, mut newline, mut last) = (0, 0, 0);
    for c in s.chars() {
        if !in_class(c, SPACE) {
            break;
        }
        last = end;
        end += c.len_utf8();
        if matches!(c, '\n' | '\r') {
            newline = end;
        }
    }
    if newline > 0 {
        newline
    } else if end < s.len() && last > 0 {
        last
    } else {
        end
    }
}

fn encode(mut text: &str, emit: &mut impl FnMut(u32)) {
    while !text.is_empty() {
        let n = split_at(text);
        assert!(n > 0);
        piece(&text.as_bytes()[..n], emit);
        text = &text[n..];
    }
}
/// 传入 UTF-8。输出为空指针时仅计数，否则输出普通 Token ID。错误返回 -1。
///
/// # Safety
/// data 在调用期间必须可读 len 字节，非空 out 必须有 len 个 u32 的独立可写空间。
#[no_mangle]
pub unsafe extern "C" fn astra_tokens_v1(data: *const u8, len: usize, out: *mut u32) -> isize {
    if data.is_null() || len > isize::MAX as usize {
        return -1;
    }
    std::panic::catch_unwind(|| {
        let Ok(text) = std::str::from_utf8(std::slice::from_raw_parts(data, len)) else {
            return -1;
        };
        let mut n = 0;
        encode(text, &mut |v| {
            if !out.is_null() {
                assert!(n < len);
                *out.add(n) = v;
            }
            n += 1;
        });
        n as isize
    })
    .unwrap_or(-1)
}
#[cfg(test)]
mod tests {
    use super::*;
    fn collect(text: &str) -> Vec<u32> {
        let mut ids = Vec::new();
        encode(text, &mut |v| ids.push(v));
        ids
    }
    #[test]
    fn exact_vocabulary() {
        for i in 0..OFFSETS.len() / 4 - 1 {
            let bytes = &TOKENS[word(OFFSETS, i)..word(OFFSETS, i + 1)];
            assert_eq!(rank(bytes), Some(i as u32));
        }
    }
    #[test]
    fn ordinary_and_unicode() {
        for s in [
            "",
            "hello world",
            "中文测试",
            "😊",
            "  a\r\n\n  b",
            "<|endoftext|>",
        ] {
            let ids = collect(s);
            let mut output = vec![0; s.len()];
            unsafe {
                assert_eq!(
                    astra_tokens_v1(s.as_ptr(), s.len(), std::ptr::null_mut()),
                    ids.len() as isize
                );
                let len = astra_tokens_v1(s.as_ptr(), s.len(), output.as_mut_ptr());
                assert_eq!(len, ids.len() as isize);
            }
            assert_eq!(ids, output[..ids.len()]);
        }
        assert_eq!(collect("hello world"), vec![24912, 2375]);
    }
    #[test]
    fn long_runs_round_trip() {
        for size in [63, 64, 65, 256, 4096] {
            let text = "a".repeat(size);
            let bytes: Vec<_> = collect(&text)
                .into_iter()
                .flat_map(|id| {
                    let i = id as usize;
                    TOKENS[word(OFFSETS, i)..word(OFFSETS, i + 1)]
                        .iter()
                        .copied()
                })
                .collect();
            assert_eq!(bytes, text.as_bytes());
        }
    }
}
