use pyo3::prelude::*;
use std::fmt::Write;
use std::fs;
use std::time::UNIX_EPOCH;

/// Gather one folder's input for DirectoryPoller's existing CRCs. Python owns
/// recursion, exclusions, scheduling and the decision to mark a folder gone.
/// On unusual paths and failed reads, discard the whole partial observation.
#[pyfunction]
pub fn poll_directory(
    py: Python<'_>,
    folder: &str,
    extensions: Vec<String>,
    with_stats: bool,
) -> Option<(Vec<String>, String, Option<String>)> {
    py.detach(|| {
        let mut dirs = Vec::new();
        let mut files = Vec::new();
        for (i, item) in fs::read_dir(folder).ok()?.enumerate() {
            // Bound the native working set even for a flat import folder.
            if i >= 4096 {
                return None;
            }
            let item = item.ok()?;
            #[cfg(windows)]
            {
                use std::os::windows::fs::MetadataExt;
                // Leave reparse points (including junctions) to scandir.
                if item.metadata().ok()?.file_attributes() & 0x400 != 0 {
                    return None;
                }
            }
            let kind = item.file_type().ok()?;
            let name = item.file_name().into_string().ok()?;
            if kind.is_dir() {
                dirs.push(name);
                continue;
            }
            if !kind.is_file() {
                return None;
            }
            if name.starts_with('.') || name.starts_with("~$") {
                continue;
            }
            let Some(dot) = name.rfind('.') else {
                continue;
            };
            let ext = &name[dot..];
            if !ext.is_ascii() {
                return None;
            }
            if !extensions.iter().any(|x| x.eq_ignore_ascii_case(ext)) {
                continue;
            }
            let metadata = if with_stats {
                let stat = item.metadata().ok()?;
                let ns = stat
                    .modified()
                    .ok()?
                    .duration_since(UNIX_EPOCH)
                    .ok()?
                    .as_nanos();
                Some((stat.len(), ns))
            } else {
                None
            };
            files.push((name, metadata));
        }
        files.sort_unstable_by(|a, b| a.0.cmp(&b.0));
        let mut names = String::new();
        let mut stats = (with_stats && !files.is_empty()).then(String::new);
        for (name, metadata) in files {
            if !names.is_empty() {
                names.push('\0');
            }
            names.push_str(&name);
            if let (Some(s), Some((size, ns))) = (&mut stats, metadata) {
                if !s.is_empty() {
                    s.push('\n');
                }
                write!(s, "{name}\0{size}\0{ns}").ok()?;
            }
        }
        Some((dirs, names, stats))
    })
}
