use pyo3::prelude::*;
use std::fs::File;
use std::io::{BufReader, Read, Seek, SeekFrom};

/// comments, total samples, sample rate, number of pictures
type Flac = (Vec<(String, String)>, u64, u32, usize);

/// Comments are a few kilobytes. Anything larger is left to Mutagen.
const LIMIT: usize = 1 << 20;

struct Fields<'a>(&'a [u8]);

impl<'a> Fields<'a> {
    fn bytes(&mut self, len: usize) -> Option<&'a [u8]> {
        let (head, rest) = self.0.split_at_checked(len)?;
        self.0 = rest;
        Some(head)
    }
    fn sized(&mut self) -> Option<&'a [u8]> {
        let len = self.number()?;
        self.bytes(len)
    }
    fn number(&mut self) -> Option<usize> {
        let bytes = self.bytes(4)?.try_into().ok()?;
        usize::try_from(u32::from_le_bytes(bytes)).ok()
    }
}

fn comments(block: &[u8]) -> Option<Vec<(String, String)>> {
    let mut fields = Fields(block);
    fields.sized()?; // vendor
    let count = fields.number()?;
    let mut found = Vec::new();
    for _ in 0..count {
        let text = std::str::from_utf8(fields.sized()?).ok()?;
        let (key, value) = text.split_once('=')?;
        // Mutagen refuses or repairs any other key.
        if key.is_empty() || !key.bytes().all(|b| (b' '..=b'}').contains(&b)) {
            return None;
        }
        found.push((key.to_owned(), value.to_owned()));
    }
    // Mutagen goes on where the comments end, not where the block does.
    fields.0.is_empty().then_some(found)
}

/// A picture whose own lengths add up to its block. Mutagen follows those
/// lengths, so a file where they differ is read there.
fn skip_picture(file: &mut BufReader<File>, size: u32) -> std::io::Result<bool> {
    let mut number = |skip: u64| {
        let mut bytes = [0; 4];
        file.seek_relative(skip as i64)?;
        file.read_exact(&mut bytes)?;
        std::io::Result::Ok(u64::from(u32::from_be_bytes(bytes)))
    };
    let mime = number(4)?;
    if mime > u64::from(size) {
        return Ok(false);
    }
    let description = number(mime)?;
    if description > u64::from(size) {
        return Ok(false);
    }
    // width, height, depth and colors stand before the length of the data
    let data = number(description + 16)?;
    file.seek_relative(data as i64)?;
    Ok(32 + mime + description + data == u64::from(size))
}

fn read(path: &str) -> std::io::Result<Option<Flac>> {
    let mut file = BufReader::with_capacity(8192, File::open(path)?);
    let mut head = [0; 4];
    file.read_exact(&mut head)?;
    if &head != b"fLaC" {
        return Ok(None);
    }
    let (mut stream, mut tags, mut seeks, mut pictures) = (None, None, false, 0);
    loop {
        file.read_exact(&mut head)?;
        let size = u32::from_be_bytes([0, head[1], head[2], head[3]]);
        let mut block = Vec::new();
        match (head[0] & 0x7f, stream) {
            (0, None) if size == 34 => {
                block.resize(34, 0);
                file.read_exact(&mut block)?;
                let number = |at: usize| {
                    block[at..at + 4]
                        .iter()
                        .fold(0, |n, b| n << 8 | u64::from(*b))
                };
                let rate = (number(10) >> 12) as u32;
                stream = Some(((number(13) >> 24 & 15) << 32 | number(14), rate));
            }
            (4, Some(_)) if tags.is_none() && size as usize <= LIMIT => {
                block.resize(size as usize, 0);
                file.read_exact(&mut block)?;
                let Some(found) = comments(&block) else {
                    return Ok(None);
                };
                tags = Some(found);
            }
            (6, Some(_)) if skip_picture(&mut file, size)? => pictures += 1,
            (1 | 2, Some(_)) => file.seek_relative(i64::from(size))?,
            (3, Some(_)) if !seeks => {
                seeks = true;
                file.seek_relative(i64::from(size))?;
            }
            // repeated blocks, cue sheets, unknown ones: Mutagen has rules
            _ => return Ok(None),
        }
        if head[0] & 0x80 != 0 {
            break;
        }
    }
    // A block that runs past the end was only skipped, not read.
    let end = file.stream_position()?;
    if file.seek(SeekFrom::End(0))? < end {
        return Ok(None);
    }
    Ok(match (stream, tags) {
        (Some((samples, rate)), Some(tags)) if rate > 0 => Some((tags, samples, rate, pictures)),
        _ => None,
    })
}

/// The comments and stream facts of an ordinary FLAC file, without loading its
/// pictures. None for anything unusual, which Mutagen then reads or refuses.
#[pyfunction]
pub fn flac_tags(py: Python<'_>, path: &str) -> Option<Flac> {
    py.detach(|| read(path).ok().flatten())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn broken_comments_are_left_to_python() {
        let block = |items: &[&[u8]]| {
            let mut b = vec![0, 0, 0, 0];
            b.extend((items.len() as u32).to_le_bytes());
            for item in items {
                b.extend((item.len() as u32).to_le_bytes());
                b.extend(*item);
            }
            b
        };
        let good = block(&[b"TITLE=a=b", b"artist="]);
        assert_eq!(
            comments(&good),
            Some(vec![
                ("TITLE".into(), "a=b".into()),
                ("artist".into(), "".into())
            ])
        );
        for cut in 0..good.len() {
            assert_eq!(comments(&good[..cut]), None);
        }
        for bad in [&b"none"[..], b"=x", b"a~b=x", b"t=\xff", b"\xc3\xa9=x"] {
            assert_eq!(comments(&block(&[bad])), None);
        }
    }
}
