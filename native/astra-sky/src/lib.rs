//! Projection of the offline J2000 catalogue. The caller supplies the original
//! double-precision axes, clipping radius and magnitude limit for each frame.
use std::slice;

const RECORD: usize = 41;

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct Node {
    index: u64,
    x: f64,
    y: f64,
}

fn project(
    stars: &[u8],
    frame: &[f64; 13],
    dots: &mut [[f64; 4]],
    nodes: &mut [Node],
) -> Option<(usize, usize)> {
    let &[wx, wy, wz, sx, sy, sz, ux, uy, uz, cx, cy, radius, limit] = frame;
    let (mut visible, mut linked) = (0, 0);
    for (index, row) in stars.chunks_exact(RECORD).enumerate() {
        let read = |offset| f64::from_le_bytes(row[offset..offset + 8].try_into().unwrap());
        let mag = read(24);
        let is_node = row[40] != 0;
        if mag > limit && !is_node {
            continue;
        }
        let (x, y, z) = (read(0), read(8), read(16));
        let up = ux * x + uy * y + uz * z;
        if up < 0.0 {
            continue;
        }
        // Preserve Python's operation order and keep off-screen line endpoints.
        let k = radius / (1.0 + up);
        let px = cx + k * (wx * x + wy * y + wz * z);
        let py = cy + k * (sx * x + sy * y + sz * z);
        if is_node {
            *nodes.get_mut(linked)? = Node {
                index: index as u64,
                x: px,
                y: py,
            };
            linked += 1;
        }
        if (-12.0..=2.0 * cx + 12.0).contains(&px) && (-12.0..=2.0 * cy + 12.0).contains(&py) {
            *dots.get_mut(visible)? = [px, py, mag, read(32)];
            visible += 1;
        }
    }
    Some((visible, linked))
}

/// Return dot and node counts in the high and low halves, or -1 on invalid sizes.
///
/// # Safety
/// All pointers must be aligned, live, non-overlapping arrays for the call.
/// `data` has `bytes` bytes, `frame` has 13 doubles, `dots` has one four-double
/// slot per record, and `nodes` has `capacity` initialized Node slots.
#[no_mangle]
pub unsafe extern "C" fn astra_sky_project_v1(
    data: *const u8,
    bytes: usize,
    frame: *const [f64; 13],
    dots: *mut [f64; 4],
    nodes: *mut Node,
    capacity: usize,
) -> i64 {
    if data.is_null()
        || frame.is_null()
        || dots.is_null()
        || nodes.is_null()
        || bytes % RECORD != 0
        || bytes > RECORD * 1_000_000
        || capacity > bytes / RECORD
    {
        return -1;
    }
    let result = unsafe {
        project(
            slice::from_raw_parts(data, bytes),
            &*frame,
            slice::from_raw_parts_mut(dots, bytes / RECORD),
            slice::from_raw_parts_mut(nodes, capacity),
        )
    };
    result.map_or(-1, |(d, n)| ((d as i64) << 32) | n as i64)
}

#[cfg(test)]
mod tests {
    use super::*;
    const FRAME: [f64; 13] = [1., 0., 0., 0., 1., 0., 0., 0., 1., 400., 300., 500., 6.];

    fn row(x: f64, z: f64, mag: f64, linked: bool) -> [u8; RECORD] {
        let mut bytes = [0; RECORD];
        for (i, value) in [x, 0., z, mag, -0.3].iter().enumerate() {
            bytes[i * 8..i * 8 + 8].copy_from_slice(&value.to_le_bytes());
        }
        bytes[40] = linked as u8;
        bytes
    }

    #[test]
    fn clips_dots_but_keeps_dim_line_endpoints_and_order() {
        let data = [
            row(0., 1., 6., false),
            row(1., 0., 7., true),
            row(0., -1., 1., true),
            row(0., 1., 7., false),
            row(0., 1., 7., true),
        ]
        .concat();
        let mut nodes = [Node::default(); 3];
        let mut dots = [[0.; 4]; 5];
        assert_eq!(project(&data, &FRAME, &mut dots, &mut nodes), Some((2, 2)));
        assert_eq!(dots[0], [400., 300., 6., -0.3]);
        assert_eq!(dots[1], [400., 300., 7., -0.3]);
        assert_eq!((nodes[0].index, nodes[0].x, nodes[1].index), (1, 900., 4));
    }

    #[test]
    fn insufficient_node_capacity_fails_cleanly() {
        let data = row(0., 1., 5., true);
        assert_eq!(project(&data, &FRAME, &mut [[0.; 4]], &mut []), None);
    }
}
