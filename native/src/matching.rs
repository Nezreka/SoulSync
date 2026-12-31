use pyo3::prelude::*;

/// Common case of MusicMatchingEngine.normalize_string. Dots can introduce
/// context-dependent abbreviations; Python also owns Unicode transliteration.
#[pyfunction]
pub fn normalize_ascii(text: &str) -> Option<String> {
    if !text.is_ascii() || text.contains('.') {
        return None;
    }
    let mut result = String::with_capacity(text.len());
    let mut space = false;
    for c in text.bytes() {
        match c {
            b'a'..=b'z' | b'A'..=b'Z' | b'0'..=b'9' | b'$' => {
                if space {
                    result.push(' ');
                    space = false;
                }
                result.push(c.to_ascii_lowercase() as char);
            }
            b'_' | b'/' | b'\\' | b'&' | b':' | b'-' | 9..=13 | 28..=32 => {
                space = !result.is_empty();
            }
            _ => {}
        }
    }
    Some(result)
}

#[pyfunction]
pub fn normalize_batch(py: Python<'_>, texts: Vec<String>) -> Vec<Option<String>> {
    py.detach(|| texts.iter().map(|s| normalize_ascii(s)).collect())
}

// At 200 characters SequenceMatcher may suppress popular elements.
// Keep those strings in Python and bound the work per comparison.
const LIMIT: usize = 200;

/// Sum the matching blocks without building the blocks or a Python index.
/// Each row holds common suffix lengths for the previous left character.
/// Traversal order breaks ties by earliest left start, then earliest right.
fn matches<T: Eq>(a: &[T], b: &[T], row: &mut [u8; LIMIT]) -> usize {
    if a.is_empty() || b.is_empty() {
        return 0;
    }
    row[..=b.len()].fill(0);
    let (mut left, mut right, mut best) = (0, 0, 0);
    for (i, x) in a.iter().enumerate() {
        let mut diagonal = 0;
        for (j, y) in b.iter().enumerate() {
            let length = if x == y { diagonal + 1 } else { 0 };
            diagonal = row[j + 1];
            row[j + 1] = length;
            if length as usize > best {
                best = length as usize;
                left = i + 1 - best;
                right = j + 1 - best;
            }
        }
    }
    if best == 0 {
        return 0;
    }
    best + matches(&a[..left], &b[..right], row)
        + matches(&a[left + best..], &b[right + best..], row)
}

fn score<T: Eq>(a: &[T], b: &[T]) -> Option<f64> {
    if a.len() >= LIMIT || b.len() >= LIMIT {
        return None;
    }
    if a == b {
        return Some(1.0);
    }
    Some(2.0 * matches(a, b, &mut [0; LIMIT]) as f64 / (a.len() + b.len()) as f64)
}

#[pyfunction]
pub fn ratio(a: &str, b: &str) -> Option<f64> {
    if a.is_ascii() && b.is_ascii() {
        return score(a.as_bytes(), b.as_bytes());
    }
    // Python compares code points, including combining characters.
    let chars = |s: &str| s.chars().take(LIMIT).collect::<Vec<_>>();
    score(&chars(a), &chars(b))
}

#[pyfunction]
pub fn ratios(py: Python<'_>, query: &str, names: Vec<String>) -> Vec<Option<f64>> {
    py.detach(|| names.iter().map(|name| ratio(query, name)).collect())
}

/// Kuhn-Munkres maximum-weight partial bipartite assignment.
/// Eligible edges must have strictly positive finite weight; missing edges are
/// treated as 0 so rows/columns may stay unmatched.
fn solve_assignment(
    num_rows: usize,
    num_cols: usize,
    edges: &[(usize, usize, f64)],
) -> Vec<(usize, usize)> {
    if num_rows == 0 || num_cols == 0 || edges.is_empty() {
        return Vec::new();
    }
    // the short side goes first: 12 songs against a folder of 1000 files is
    // 12 rounds, not 1000
    let turned = num_rows > num_cols;
    let n = num_rows.min(num_cols);
    let m = num_rows.max(num_cols);
    let mut best = vec![0.0_f64; num_rows * num_cols];
    let mut present = vec![false; num_rows * num_cols];
    let mut max_w = 0.0_f64;
    let mut any_valid = false;
    for &(r, c, w) in edges {
        if r >= num_rows || c >= num_cols || !w.is_finite() || w <= 0.0 {
            continue;
        }
        let idx = r * num_cols + c;
        if !present[idx] || w > best[idx] {
            present[idx] = true;
            best[idx] = w;
            any_valid = true;
            if w > max_w {
                max_w = w;
            }
        }
    }
    if !any_valid {
        return Vec::new();
    }

    let mut cost = vec![max_w; n * m];
    for r in 0..num_rows {
        for c in 0..num_cols {
            let idx = r * num_cols + c;
            if present[idx] {
                let at = if turned { c * m + r } else { r * m + c };
                cost[at] = max_w - best[idx];
            }
        }
    }

    let mut u = vec![0.0_f64; n + 1];
    let mut v = vec![0.0_f64; m + 1];
    let mut p = vec![0_usize; m + 1];
    let mut way = vec![0_usize; m + 1];

    for i in 1..=n {
        p[0] = i;
        let mut j0 = 0_usize;
        let mut minv = vec![f64::INFINITY; m + 1];
        let mut used = vec![false; m + 1];
        loop {
            used[j0] = true;
            let i0 = p[j0];
            let mut delta = f64::INFINITY;
            let mut j1 = 0_usize;
            let row_offset = (i0 - 1) * m;
            for j in 1..=m {
                if !used[j] {
                    let cur = cost[row_offset + (j - 1)] - u[i0] - v[j];
                    if cur < minv[j] {
                        minv[j] = cur;
                        way[j] = j0;
                    }
                    if minv[j] < delta {
                        delta = minv[j];
                        j1 = j;
                    }
                }
            }
            for j in 0..=m {
                if used[j] {
                    u[p[j]] += delta;
                    v[j] -= delta;
                } else {
                    minv[j] -= delta;
                }
            }
            j0 = j1;
            if p[j0] == 0 {
                break;
            }
        }
        loop {
            let j1 = way[j0];
            p[j0] = p[j1];
            j0 = j1;
            if j0 == 0 {
                break;
            }
        }
    }

    let mut pairs = Vec::new();
    for (j, &i) in p.iter().enumerate().skip(1) {
        if i == 0 {
            continue;
        }
        let (row, col) = if turned {
            (j - 1, i - 1)
        } else {
            (i - 1, j - 1)
        };
        if present[row * num_cols + col] {
            pairs.push((row, col));
        }
    }
    pairs.sort_unstable();
    pairs
}

#[pyfunction]
pub fn linear_sum_assignment(
    py: Python<'_>,
    num_rows: usize,
    num_cols: usize,
    edges: Vec<(usize, usize, f64)>,
) -> Vec<(usize, usize)> {
    py.detach(|| solve_assignment(num_rows, num_cols, &edges))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn order_and_limits() {
        assert_eq!(ratio("tide", "diet"), Some(0.25));
        assert_eq!(ratio("diet", "tide"), Some(0.5));
        assert_eq!(ratio("🦊a", "🦊b"), Some(0.5));
        assert_eq!(ratio("", ""), Some(1.0));
        assert_eq!(ratio("a", &"a".repeat(200)), None);
        assert_eq!(
            ratio(&"a".repeat(199), &"a".repeat(198)),
            Some(396.0 / 397.0)
        );
    }

    #[test]
    fn hungarian_beats_greedy() {
        // Greedy picks (0, 0) = 0.85 and leaves row 1 unmatched (total 0.85).
        // Optimal picks (0, 1) + (1, 0) = 0.70 + 0.75 = 1.45.
        let edges = vec![(0, 0, 0.85), (0, 1, 0.70), (1, 0, 0.75)];
        assert_eq!(solve_assignment(2, 2, &edges), vec![(0, 1), (1, 0)]);
    }

    #[test]
    fn hungarian_with_more_songs_than_files() {
        let edges = vec![(0, 0, 0.5), (1, 0, 0.9), (3, 1, 0.6)];
        assert_eq!(solve_assignment(4, 2, &edges), vec![(1, 0), (3, 1)]);
    }

    #[test]
    fn hungarian_skips_invalid_and_leaves_unmatched() {
        let edges = vec![(0, 0, 0.9), (1, 1, -1.0), (1, 2, f64::NAN)];
        assert_eq!(solve_assignment(2, 3, &edges), vec![(0, 0)]);
    }
}
