use pyo3::prelude::*;

/// Rank the normalized autocorrelation just as features.tempo does.
/// Keep interpolation, octave checks and rounding in the source NumPy dtype.
#[pyfunction]
pub fn tempo_lag(ac: Vec<f64>, fps: f64) -> Option<usize> {
    if !fps.is_finite() || fps <= 0. || ac.is_empty() || !ac.iter().all(|x| x.is_finite()) {
        return None;
    }
    let (mut first, mut second, mut lag) = (f64::NEG_INFINITY, f64::NEG_INFINITY, 0);
    for (i, &value) in ac.iter().enumerate().skip(1) {
        let bpm = 60. * fps / i as f64;
        if !(50.0..=220.0).contains(&bpm) {
            continue;
        }
        let z = (bpm / 120.).log2();
        let score = value * (-0.5 * z * z).exp();
        if score > first {
            second = first;
            first = score;
            lag = i;
        } else {
            second = second.max(score);
        }
    }
    // Let NumPy break ties, including any in the last bits of libm.
    (first > 0. && first - second > 1e-12 * first.abs().max(1.)).then_some(lag)
}

fn center(mut v: [f64; 12]) -> Option<[f64; 12]> {
    let mean = v.iter().sum::<f64>() / 12.;
    let mut sq = 0.;
    for x in &mut v {
        *x -= mean;
        sq += *x * *x;
    }
    let norm = sq.sqrt();
    if !norm.is_finite() || norm <= 1e-5 * mean.abs().max(1.) {
        return None;
    }
    for x in &mut v {
        *x /= norm;
    }
    Some(v)
}

/// Pearson correlations over all twelve rotations. Profiles alternate major
/// and minor. Studio uses one pair, background analysis averages two pairs.
#[pyfunction]
pub fn key_scores(chroma: [f64; 12], profiles: Vec<[f64; 12]>) -> Option<(usize, f64, f64)> {
    if !matches!(profiles.len(), 2 | 4) {
        return None;
    }
    let chroma = center(chroma)?;
    let profiles = profiles
        .into_iter()
        .map(center)
        .collect::<Option<Vec<_>>>()?;
    let (mut best, mut next, mut index) = (-2., -2.0_f64, 0);
    for i in 0..24 {
        let mut score = 0.;
        for p in profiles.iter().skip(i % 2).step_by(2) {
            let correlation = (0..12)
                .map(|k| p[k] * chroma[(k + i / 2) % 12])
                .sum::<f64>();
            score += correlation.clamp(-1., 1.);
        }
        score /= (profiles.len() / 2) as f64;
        if score > best {
            next = best;
            best = score;
            index = i;
        } else {
            next = next.max(score);
        }
    }
    // A tie is ordered differently in the two callers. Preserve both.
    (best - next > 1e-9).then_some((index, best, next))
}
