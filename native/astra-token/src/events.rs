//! 在调用方提供的索引上排序。日志、分词任务和 Python 对象始终由调用方持有。
use std::{mem, slice};

#[repr(C)]
#[derive(Clone, Copy)]
struct Entry {
    at: f64,
    ordinal: i64,
    sequence: u64,
    start: u32,
    end: u32,
}

const _: () = assert!(mem::size_of::<Entry>() == 32);

fn time_key(at: f64) -> f64 {
    // 对齐 Python 的 at or 0。保留原字段，缺失值用 NaN 标记。
    if at.is_nan() {
        0.0
    } else {
        at
    }
}

/// Sort little-endian `<dqQII` rows by time, ordinal and original input order.
/// Returns zero without touching the buffer if its layout is unsupported.
///
/// # Safety
/// The caller must provide exclusive access to `size` initialized writable bytes
/// for the duration of this call. The buffer is never retained.
#[no_mangle]
pub unsafe extern "C" fn astra_order_v1(data: *mut u8, size: usize) -> i32 {
    if size == 0 {
        return 1;
    }
    if !cfg!(target_endian = "little")
        || data.is_null()
        || size > isize::MAX as usize
        || size % mem::size_of::<Entry>() != 0
        || !data.cast::<Entry>().is_aligned()
    {
        return 0;
    }
    let rows =
        unsafe { slice::from_raw_parts_mut(data.cast::<Entry>(), size / mem::size_of::<Entry>()) };
    // 序号唯一。即便时间和 ordinal 相同，也保留跨分段的原始顺序，无需稳定排序的临时缓冲。
    rows.sort_unstable_by(|a, b| {
        time_key(a.at)
            .partial_cmp(&time_key(b.at))
            .unwrap()
            .then(a.ordinal.cmp(&b.ordinal))
            .then(a.sequence.cmp(&b.sequence))
    });
    1
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn order_preserves_boundaries_and_missing_times() {
        let mut rows: Vec<_> = [
            (2.0, i64::MIN),
            (f64::NAN, 3),
            (-0.0, 3),
            (0.0, -1),
            (-1.0, i64::MAX),
            (2.0, i64::MIN),
        ]
        .into_iter()
        .enumerate()
        .map(|(i, (at, ordinal))| Entry {
            at,
            ordinal,
            sequence: i as u64,
            start: i as u32,
            end: i as u32 + 10,
        })
        .collect();
        let size = mem::size_of_val(rows.as_slice());
        let ptr = rows.as_mut_ptr().cast::<u8>();
        assert_eq!(unsafe { astra_order_v1(ptr, size) }, 1);
        assert_eq!(
            rows.iter().map(|r| r.sequence).collect::<Vec<_>>(),
            [4, 3, 1, 2, 0, 5]
        );
        assert!(rows[2].at.is_nan());
        assert!(rows
            .iter()
            .all(|r| r.start as u64 == r.sequence && r.end == r.start + 10));
    }

    #[test]
    fn invalid_buffers_are_not_modified() {
        let mut bytes = [7u8; 33];
        let p = bytes.as_mut_ptr();
        let misaligned = if p.cast::<Entry>().is_aligned() {
            unsafe { p.add(1) }
        } else {
            p
        };
        assert_eq!(unsafe { astra_order_v1(p, 31) }, 0);
        assert_eq!(unsafe { astra_order_v1(misaligned, 32) }, 0);
        assert_eq!(unsafe { astra_order_v1(std::ptr::null_mut(), 0) }, 1);
        assert_eq!(bytes, [7; 33]);
    }
}
