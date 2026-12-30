use pyo3::prelude::*;

/// core.text.normalize._NAME_FOLD: every spelling of one mark.
fn fold(c: char) -> char {
    match c {
        '\u{ba}' | '\u{2da}' => '\u{b0}',
        '\u{2010}'..='\u{2013}' | '\u{2212}' | '\u{fe63}' | '\u{ff0d}' => '-',
        '\u{2018}' | '\u{2019}' | '\u{201b}' | '\u{2bc}' | '\u{2032}' | '\u{ff07}' => '\'',
        '\u{201c}' | '\u{201d}' | '\u{201f}' | '\u{2033}' | '\u{ff02}' => '"',
        c => c,
    }
}

/// artist_name_key for names that are ASCII once their marks are folded.
/// Python owns the case folding and whitespace rules of every other letter.
#[pyfunction]
pub fn artist_name_key(name: &str) -> Option<String> {
    let mut key = String::with_capacity(name.len());
    let mut gap = false;
    for c in name.chars().map(fold) {
        match c {
            '\t'..='\r' | '\x1c'..=' ' => gap = true,
            ',' => {
                if key.ends_with(',') {
                    key.push(' ');
                }
                key.push(',');
                gap = true;
            }
            c if c.is_ascii() => {
                if gap && !key.is_empty() {
                    key.push(' ');
                }
                gap = false;
                key.push(c.to_ascii_lowercase());
            }
            _ => return None,
        }
    }
    Some(key)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn names() {
        let key = |s| artist_name_key(s);
        assert_eq!(
            key(" Tyler ,The  Creator "),
            Some("tyler, the creator".into())
        );
        assert_eq!(key("alt\u{2010}J"), Some("alt-j".into()));
        assert_eq!(key(",,a , ,"), Some(", , a, ,".into()));
        assert_eq!(key("Bj\u{f6}rk"), None);
        assert_eq!(key("98\u{ba}"), None);
        assert_eq!(key(""), Some(String::new()));
    }
}
