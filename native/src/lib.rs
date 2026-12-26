//! Optional accelerators. No file I/O or thread pools. Python owns scheduling.
#![forbid(unsafe_code)]

use pyo3::prelude::*;

mod audio;
mod matching;

#[pymodule]
fn soulsync_native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("API_VERSION", 1)?;
    m.add_function(wrap_pyfunction!(matching::normalize_ascii, m)?)?;
    m.add_function(wrap_pyfunction!(matching::ratio, m)?)?;
    m.add_function(wrap_pyfunction!(matching::ratios, m)?)?;
    m.add_function(wrap_pyfunction!(audio::peak_pick, m)?)?;
    m.add_function(wrap_pyfunction!(audio::stereo_peaks, m)?)?;
    Ok(())
}
