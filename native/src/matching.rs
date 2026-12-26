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
}
