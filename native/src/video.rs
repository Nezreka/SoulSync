//! Match the two fingerprint formats used by the video marker service.
//! The caller owns the time limits, votes, confidence and edge refinement.
use pyo3::prelude::*;
use std::collections::HashMap;

type Run = (usize, usize, isize, usize);
const MAX_ITEMS: usize = 65536;

fn shifts(a: &[u32], b: &[u32], top: usize) -> Vec<isize> {
    let mut counts = vec![0u32; a.len() + b.len()];
    let mut positions = HashMap::with_capacity(b.len());
    for mask in [u32::MAX, 0xffffff00] {
        positions.clear();
        for (i, &x) in b.iter().enumerate() {
            let (indices, n) = positions.entry(x & mask).or_insert(([0u32; 8], 0usize));
            if *n < 8 {
                indices[*n] = i as u32;
            }
            *n += 1;
        }
        for (i, &x) in a.iter().enumerate() {
            let key = x & mask;
            if key == 0 {
                continue;
            }
            if let Some((indices, n)) = positions.get(&key) {
                // Repeated sounds are useful for validating a shift, but
                // more than eight occurrences cannot nominate one.
                if *n <= 8 {
                    for &j in &indices[..*n] {
                        counts[i + b.len() - j as usize] += 1;
                    }
                }
            }
        }
    }
    let mut ranked: Vec<_> = counts
        .into_iter()
        .enumerate()
        .filter(|&(_, n)| n >= 2)
        .map(|(i, n)| (n, i as isize - b.len() as isize))
        .collect();
    ranked.sort_unstable_by(|x, y| y.cmp(x));
    let mut out = Vec::new();
    for (_, shift) in ranked.into_iter().take(top) {
        for s in [shift, shift - 1, shift + 1] {
            if !out.contains(&s) {
                out.push(s);
            }
        }
    }
    out
}

fn scan(
    a: &[u32],
    b: &[u32],
    top: usize,
    gap: usize,
    bits: u32,
    min_span: usize,
) -> Option<Vec<Run>> {
    let mut out = Vec::new();
    for shift in shifts(a, b, top) {
        let lo = shift.max(0) as usize;
        let hi = a.len().min(b.len().saturating_add_signed(shift));
        if hi < lo + 4 {
            continue;
        }
        let (mut first, mut last, mut count) = (0, 0, 0);
        for i in lo..hi {
            let x = a[i];
            let y = b[(i as isize - shift) as usize];
            if x == 0 || y == 0 || (x ^ y).count_ones() > bits {
                continue;
            }
            if count > 0 && i - last - 1 > gap {
                if last + 1 - first >= min_span {
                    out.push((first, last, shift, count));
                }
                if out.len() >= MAX_ITEMS {
                    return None;
                }
                count = 0;
            }
            if count == 0 {
                first = i;
            }
            last = i;
            count += 1;
        }
        if count > 0 && last + 1 - first >= min_span {
            out.push((first, last, shift, count));
        }
    }
    Some(out)
}

/// Two packed native-endian uint32 arrays. Decline unusually large inputs
/// before allocating. Return runs in the reference order, including ties.
#[pyfunction]
pub fn marker_runs(
    py: Python<'_>,
    a: &[u8],
    b: &[u8],
    top: usize,
    gap: usize,
    bits: u32,
    min_span: usize,
) -> Option<Vec<Run>> {
    if top > 30
        || [a, b]
            .iter()
            .any(|x| !x.len().is_multiple_of(4) || x.len() > 4 * MAX_ITEMS)
    {
        return None;
    }
    py.detach(|| {
        let unpack = |v: &[u8]| {
            v.chunks_exact(4)
                .map(|x| u32::from_ne_bytes(x.try_into().unwrap()))
                .collect::<Vec<_>>()
        };
        scan(&unpack(a), &unpack(b), top, gap, bits, min_span)
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn gaps_and_silence() {
        let a = [1234, 6587, 0, 3412, 0, 0, 9876, 6789];
        let runs = scan(&a, &a, 1, 1, 0, 2).unwrap();
        assert_eq!(runs, [(0, 3, 0, 3), (6, 7, 0, 2)]);
        assert!(shifts(&[0; 16], &[0; 16], 8).is_empty());
        assert!(shifts(&[1234; 16], &[1234; 16], 8).is_empty());
    }
}
