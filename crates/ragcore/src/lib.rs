//! File decoding and pure, metadata-preserving chunking.
use anyhow::{bail, ensure, Context, Result};
#[cfg(feature = "extension-module")]
use pyo3::{exceptions::PyValueError, prelude::*};
use std::str;
#[cfg(feature = "extension-module")]
use std::{fs, panic::catch_unwind};
use unicode_normalization::UnicodeNormalization;

mod markup;

struct Section {
    text: String,
    page: Option<usize>,
    heading: Option<String>,
}

type Chunk = (String, Option<usize>, Option<String>);
type Extraction = (usize, Vec<Chunk>);

fn normalize(input: &str) -> String {
    let mut out = String::new();
    let mut space = false;
    for c in input.trim_start_matches('\u{feff}').nfkc() {
        if c.is_whitespace() || c.is_control() {
            space = !out.is_empty();
        } else {
            if space {
                out.push(' ');
                space = false;
            }
            out.push(c);
        }
    }
    out
}

// A token is up to four consecutive non-space Unicode scalars in a normalized word.
fn token_spans(text: &str) -> impl Iterator<Item = (usize, usize)> + '_ {
    let mut chars = text.char_indices().peekable();
    std::iter::from_fn(move || {
        let (start, first) = chars.find(|(_, c)| !c.is_whitespace())?;
        let mut end = start + first.len_utf8();
        for _ in 1..4 {
            if let Some((i, c)) = chars.next_if(|(_, c)| !c.is_whitespace()) {
                end = i + c.len_utf8();
            } else {
                break;
            }
        }
        Some((start, end))
    })
}

fn chunk(text: &str, max_tokens: usize, overlap: usize) -> Result<Vec<&str>> {
    ensure!(
        overlap < max_tokens,
        "overlap must be smaller than a positive chunk size"
    );
    let spans: Vec<_> = token_spans(text).collect();
    let mut chunks = Vec::new();
    let mut start = 0;
    while start < spans.len() {
        let end = start.saturating_add(max_tokens).min(spans.len());
        chunks.push(&text[spans[start].0..spans[end - 1].1]);
        if end == spans.len() {
            break;
        }
        start = end - overlap;
    }
    Ok(chunks)
}

fn parse_pdf(data: &[u8]) -> Result<(usize, Vec<Section>)> {
    let doc = lopdf::Document::load_mem(data).context("invalid PDF")?;
    ensure!(!doc.is_encrypted(), "encrypted PDF not supported");
    let mut sections = Vec::new();
    for page in doc.get_pages().into_keys() {
        sections.push(Section {
            text: doc
                .extract_text(&[page])
                .with_context(|| format!("cannot extract PDF page {page}"))?,
            page: Some(page as usize),
            heading: None,
        });
    }
    Ok((sections.len(), sections))
}

pub fn extract(data: &[u8], ext: &str, max_tokens: usize, overlap: usize) -> Result<Extraction> {
    let ext = ext.trim_start_matches('.').to_ascii_lowercase();
    let (pages, sections) = match ext.as_str() {
        "pdf" => parse_pdf(data)?,
        "docx" => (1, markup::docx(data)?),
        "txt" | "csv" | "html" | "md" => {
            let text = str::from_utf8(data).context("expected UTF-8 text")?;
            let sections = match ext.as_str() {
                "html" => markup::html(text)?,
                "md" => markup::markdown(text)?,
                _ => vec![Section {
                    text: text.into(),
                    page: None,
                    heading: None,
                }],
            };
            (1, sections)
        }
        _ => bail!("unsupported file type"),
    };
    let mut chunks = Vec::new();
    for section in sections {
        let heading = section
            .heading
            .as_deref()
            .map(normalize)
            .filter(|s| !s.is_empty());
        let text = normalize(&section.text);
        for piece in chunk(&text, max_tokens, overlap)? {
            chunks.push((piece.to_owned(), section.page, heading.clone()));
        }
    }
    if chunks.is_empty() {
        if ext == "pdf" {
            bail!("no extractable text; OCR not supported");
        }
        bail!("no extractable text");
    }
    Ok((pages, chunks))
}

#[cfg(feature = "extension-module")]
#[pyfunction]
fn process_file(
    py: Python<'_>,
    path: String,
    extension: String,
    max_tokens: usize,
    overlap: usize,
) -> PyResult<Extraction> {
    py.allow_threads(move || {
        catch_unwind(|| {
            let data = fs::read(path).context("cannot read document")?;
            extract(&data, &extension, max_tokens, overlap)
        })
        .map_err(|_| PyValueError::new_err("document parser encountered malformed input"))?
        .map_err(|error| PyValueError::new_err(format!("{error:#}")))
    })
}

#[cfg(feature = "extension-module")]
#[pymodule]
fn ragcore(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(process_file, module)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use lopdf::{dictionary, Document, Object, Stream};
    use proptest::prelude::*;

    fn pdf(pages: &[&str]) -> Vec<u8> {
        let mut doc = Document::with_version("1.5");
        let pages_id = doc.new_object_id();
        let font = doc.add_object(dictionary! {
            "Type" => "Font", "Subtype" => "Type1", "BaseFont" => "Helvetica",
        });
        let resources = doc.add_object(dictionary! { "Font" => dictionary! { "F1" => font } });
        let mut kids = Vec::new();
        for content in pages {
            let id = doc.add_object(Stream::new(dictionary! {}, content.as_bytes().to_vec()));
            let page = doc.add_object(dictionary! {
                "Type" => "Page", "Parent" => pages_id, "Contents" => id,
                "Resources" => resources, "MediaBox" => vec![0.into(), 0.into(), 100.into(), 100.into()],
            });
            kids.push(Object::Reference(page));
        }
        doc.objects.insert(
            pages_id,
            dictionary! {
                "Type" => "Pages", "Kids" => kids, "Count" => pages.len() as i64,
            }
            .into(),
        );
        let catalog = doc.add_object(dictionary! { "Type" => "Catalog", "Pages" => pages_id });
        doc.trailer.set("Root", catalog);
        let mut bytes = Vec::new();
        doc.save_to(&mut bytes).unwrap();
        bytes
    }

    #[test]
    fn pdf_preserves_real_page_numbers() {
        let data = pdf(&["", "BT /F1 12 Tf (Northern marsh) Tj ET"]);
        let (n, chunks) = extract(&data, ".PDF", 512, 64).unwrap();
        assert_eq!(n, 2);
        assert_eq!(chunks, vec![("Northern marsh".into(), Some(2), None)]);
    }

    #[test]
    fn scanned_and_invalid_pdfs_report_failures() {
        let scanned = extract(&pdf(&[""]), "pdf", 32, 0).unwrap_err();
        assert_eq!(
            scanned.to_string(),
            "no extractable text; OCR not supported"
        );
        assert!(extract(b"oops", "pdf", 32, 0).is_err());
    }

    #[test]
    fn handles_fullwidth_characters_controls_and_utf8_errors() {
        assert_eq!(normalize("  \u{feff}"), "\u{feff}");
        let data = "\u{feff}Ｒe\u{301}sumé\n\tworks\0well";
        assert_eq!(
            extract(data.as_bytes(), "txt", 512, 0).unwrap().1[0].0,
            "Résumé works well"
        );
        assert!(extract(&[0xff], "txt", 5, 0).is_err());
        assert_eq!(
            extract(b"a,b\r\n1,2", "csv", 5, 0).unwrap().1[0].0,
            "a,b 1,2"
        );
    }

    #[test]
    fn validates_window_and_exact_end() {
        assert!(chunk("", 0, 0).is_err());
        assert!(chunk("x", 1, 1).is_err());
        assert!(chunk("", 1, 0).unwrap().is_empty());
        assert_eq!(chunk("a b c d", 3, 2).unwrap(), ["a b c", "b c d"]);
    }

    proptest! {
        #[test]
        fn windows_bound_size_overlap_and_cover_source(
            input in "[a-zA-Z é🦉森\\t\\n]{1,700}", max in 1usize..40, seed in 0usize..80
        ) {
            let overlap = seed % max;
            let text = normalize(&input);
            let full: Vec<&str> = token_spans(&text).map(|(s,e)| &text[s..e]).collect();
            let pieces = chunk(&text, max, overlap).unwrap();
            let mut rebuilt = Vec::new();
            for (i, piece) in pieces.into_iter().enumerate() {
                let tokens: Vec<&str> = token_spans(piece).map(|(s,e)| &piece[s..e]).collect();
                prop_assert!(!tokens.is_empty() && tokens.len() <= max);
                if i == 0 {
                    rebuilt.extend(tokens);
                } else {
                    prop_assert_eq!(&rebuilt[rebuilt.len()-overlap..], &tokens[..overlap]);
                    rebuilt.extend_from_slice(&tokens[overlap..]);
                }
            }
            prop_assert_eq!(rebuilt, full);
        }
    }
}
