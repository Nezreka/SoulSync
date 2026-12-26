use pyo3::prelude::*;
use pyo3::types::PyBytes;

/// Librosa peak selection in the background analysis worker. Preserve the
/// order and precision of the cumulative sum, including the f32 threshold
/// comparison used by NumPy with weak scalar promotion.
#[pyfunction]
pub fn peak_pick<'py>(
    py: Python<'py>,
    samples: &[u8],
    windows: (usize, usize, usize, usize),
    delta: f64,
    wait: usize,
    single: bool,
    weak_scalar: bool,
) -> Option<Bound<'py, PyBytes>> {
    let (pre_max, post_max, pre_avg, post_avg) = windows;
    let width = if single { 4 } else { 8 };
    if post_max == 0 || post_avg == 0 || !samples.len().is_multiple_of(width) {
        return None;
    }
    let mask = py.detach(|| {
        let values: Vec<f64> = samples
            .chunks_exact(width)
            .map(|bytes| {
                if single {
                    f32::from_ne_bytes(bytes.try_into().unwrap()) as f64
                } else {
                    f64::from_ne_bytes(bytes.try_into().unwrap())
                }
            })
            .collect();
        let n = values.len();
        if !values.iter().all(|v| v.is_finite()) {
            return None;
        }
        // 2 leaves the destination untouched during the refractory period.
        let mut mask = vec![2; n];
        let mut i: usize = 0;
        while i < n {
            let here = values[i];
            let neighborhood =
                &values[i.saturating_sub(pre_max)..n.min(i.saturating_add(post_max))];
            let mut hit = false;
            if neighborhood.iter().all(|&x| here >= x) {
                let window = &values[i.saturating_sub(pre_avg)..n.min(i.saturating_add(post_avg))];
                let sum = if single {
                    window.iter().fold(0.0f32, |s, &v| s + v as f32) as f64
                } else {
                    window.iter().fold(0.0, |s, v| s + v)
                };
                let threshold = sum / window.len() as f64 + delta;
                hit = here
                    >= if single && weak_scalar {
                        threshold as f32 as f64
                    } else {
                        threshold
                    };
            }
            mask[i] = u8::from(hit);
            i += 1;
            if hit {
                i = i.saturating_add(wait);
            }
        }
        Some(mask)
    })?;
    Some(PyBytes::new(py, &mask))
}

/// Reduce a bounded interleaved PCM16 block to bucket extrema. Summing
/// two signed samples into i32 is exact, as is scaling by 2^-16 in f32.
#[pyfunction]
pub fn stereo_peaks(
    py: Python<'_>,
    pcm: &[u8],
    first: usize,
    width: usize,
) -> Option<(Vec<f32>, Vec<f32>)> {
    if width == 0 || first == 0 || first > width || !pcm.len().is_multiple_of(4) {
        return None;
    }
    py.detach(|| {
        let (mut lo, mut hi) = (Vec::new(), Vec::new());
        let mut block = pcm;
        let mut bucket = first;
        while !block.is_empty() {
            let (head, tail) = block.split_at(bucket.min(block.len() / 4) * 4);
            let (mut least, mut greatest) = (i32::MAX, i32::MIN);
            for frame in head.chunks_exact(4) {
                let value = i16::from_ne_bytes([frame[0], frame[1]]) as i32
                    + i16::from_ne_bytes([frame[2], frame[3]]) as i32;
                least = least.min(value);
                greatest = greatest.max(value);
            }
            lo.push(least as f32 / 65536.0);
            hi.push(greatest as f32 / 65536.0);
            bucket = width;
            block = tail;
        }
        Some((lo, hi))
    })
}
