//! Optional accelerators. No thread pools. Python owns scheduling.
#![forbid(unsafe_code)]

use pyo3::prelude::*;

mod audio;
mod detection;
mod matching;
mod names;
mod poll;
mod tags;
mod video;

#[pymodule]
fn soulsync_native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("API_VERSION", 1)?;
    m.add_function(wrap_pyfunction!(matching::normalize_ascii, m)?)?;
    m.add_function(wrap_pyfunction!(matching::ratio, m)?)?;
    m.add_function(wrap_pyfunction!(matching::ratios, m)?)?;
    m.add_function(wrap_pyfunction!(audio::peak_pick, m)?)?;
    m.add_function(wrap_pyfunction!(audio::stereo_peaks, m)?)?;
    m.add_function(wrap_pyfunction!(matching::normalize_batch, m)?)?;
    m.add_function(wrap_pyfunction!(matching::linear_sum_assignment, m)?)?;
    m.add_function(wrap_pyfunction!(detection::tempo_lag, m)?)?;
    m.add_function(wrap_pyfunction!(detection::key_scores, m)?)?;
    m.add_function(wrap_pyfunction!(poll::poll_directory, m)?)?;
    m.add_function(wrap_pyfunction!(video::marker_runs, m)?)?;
    m.add_function(wrap_pyfunction!(names::artist_name_key, m)?)?;
    m.add_function(wrap_pyfunction!(tags::flac_tags, m)?)?;
    Ok(())
}
