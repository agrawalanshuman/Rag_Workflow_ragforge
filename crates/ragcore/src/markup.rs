use std::io::{Cursor, Read};

use anyhow::{bail, ensure, Context, Result};
use pulldown_cmark::{Options, Parser};
use quick_xml::events::Event;
use quick_xml::Reader;
use scraper::{Html, Node};
use zip::ZipArchive;

use super::Section;

#[derive(Default)]
struct Sections {
    body: String,
    heading: Option<String>,
    sections: Vec<Section>,
}

impl Sections {
    fn flush(&mut self) {
        if !self.body.trim().is_empty() {
            self.sections.push(Section {
                text: std::mem::take(&mut self.body),
                heading: self.heading.take(),
                page: None,
            });
        }
        self.body.clear();
    }

    fn heading(&mut self, text: &str) {
        self.flush();
        let heading = text.split_whitespace().collect::<Vec<_>>().join(" ");
        self.body.push_str(&heading);
        self.body.push(' ');
        self.heading = Some(heading).filter(|s| !s.is_empty());
    }

    fn finish(mut self) -> Vec<Section> {
        self.flush();
        self.sections
    }
}

pub(super) fn html(data: &str) -> Result<Vec<Section>> {
    let document = Html::parse_document(data);
    let mut sections = Sections::default();
    let mut title = String::new();
    let mut in_heading = false;
    let mut stack = vec![(*document.root_element(), false)];

    while let Some((node, closing)) = stack.pop() {
        match node.value() {
            Node::Text(text) => {
                if in_heading {
                    title.push_str(text);
                } else {
                    sections.body.push_str(text);
                }
            }
            Node::Element(element) => {
                let name = element.name();
                if matches!(name, "head" | "script" | "style" | "template" | "noscript")
                    || element.attr("hidden").is_some()
                {
                    continue;
                }
                if matches!(name, "h1" | "h2" | "h3" | "h4" | "h5" | "h6") {
                    in_heading = !closing;
                    if closing {
                        sections.heading(&title);
                        title.clear();
                    }
                } else if matches!(
                    name,
                    "p" | "div"
                        | "br"
                        | "li"
                        | "td"
                        | "th"
                        | "section"
                        | "pre"
                        | "hr"
                        | "article"
                        | "blockquote"
                        | "dt"
                        | "dd"
                        | "figcaption"
                ) {
                    if in_heading {
                        title.push(' ');
                    } else {
                        sections.body.push(' ');
                    }
                }
                if !closing {
                    stack.push((node, true));
                    stack.extend(node.children().rev().map(|child| (child, false)));
                }
            }
            _ => {}
        }
    }
    Ok(sections.finish())
}

pub(super) fn markdown(data: &str) -> Result<Vec<Section>> {
    let mut rendered = String::new();
    let parser = Parser::new_ext(data, Options::ENABLE_TABLES | Options::ENABLE_STRIKETHROUGH);
    pulldown_cmark::html::push_html(&mut rendered, parser);
    html(&rendered)
}

pub(super) fn docx(data: &[u8]) -> Result<Vec<Section>> {
    const MAX_XML_BYTES: u64 = 64 * 1024 * 1024;
    let mut archive = ZipArchive::new(Cursor::new(data)).context("invalid DOCX archive")?;
    let file = archive
        .by_name("word/document.xml")
        .context("DOCX is missing word/document.xml")?;
    ensure!(
        file.size() <= MAX_XML_BYTES,
        "DOCX document XML is too large"
    );
    let mut xml = Vec::new();
    file.take(MAX_XML_BYTES + 1).read_to_end(&mut xml)?;
    ensure!(
        xml.len() as u64 <= MAX_XML_BYTES,
        "DOCX document XML is too large"
    );
    docx_xml(&xml)
}

fn docx_xml(xml: &[u8]) -> Result<Vec<Section>> {
    let mut reader = Reader::from_reader(xml);
    let mut sections = Sections::default();
    let mut paragraph = String::new();
    let mut is_heading = false;
    let mut in_text = false;
    let mut closed_document = false;

    loop {
        match reader.read_event().context("invalid DOCX XML")? {
            Event::Start(tag) if tag.local_name().as_ref() == b"t" => in_text = true,
            Event::End(tag) if tag.local_name().as_ref() == b"t" => in_text = false,
            Event::Start(tag) | Event::Empty(tag) => match tag.local_name().as_ref() {
                b"tab" | b"br" | b"cr" => paragraph.push(' '),
                b"pStyle" => {
                    for attribute in tag.attributes() {
                        let attribute = attribute?;
                        if attribute.key.local_name().as_ref() == b"val" {
                            let style = attribute.decode_and_unescape_value(reader.decoder())?;
                            is_heading = style.to_ascii_lowercase().starts_with("heading");
                        }
                    }
                }
                _ => {}
            },
            Event::Text(text) if in_text => paragraph.push_str(&text.xml_content()?),
            Event::CData(text) if in_text => paragraph.push_str(&text.xml_content()?),
            Event::GeneralRef(entity) if in_text => {
                if let Some(ch) = entity.resolve_char_ref()? {
                    paragraph.push(ch);
                } else {
                    let entity = entity.decode()?;
                    let value = quick_xml::escape::resolve_predefined_entity(&entity)
                        .context("unsupported DOCX XML entity")?;
                    paragraph.push_str(value);
                }
            }
            Event::End(tag) if tag.local_name().as_ref() == b"p" => {
                if is_heading {
                    sections.heading(&paragraph);
                } else {
                    sections.body.push_str(&paragraph);
                    sections.body.push(' ');
                }
                paragraph.clear();
                is_heading = false;
            }
            Event::End(tag) if tag.local_name().as_ref() == b"document" => closed_document = true,
            Event::DocType(_) => bail!("unsupported DOCX XML document type declaration"),
            Event::Eof => break,
            _ => {}
        }
    }
    ensure!(closed_document, "incomplete DOCX XML document");
    Ok(sections.finish())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;
    use zip::write::SimpleFileOptions;

    fn clean(text: &str) -> String {
        text.split_whitespace().collect::<Vec<_>>().join(" ")
    }

    #[test]
    fn html_tracks_headings_and_ignores_hidden_elements() {
        let result = html(
            "<title>metadata</title><p>before</p><h2>First <i>point</i></h2>
             <p>The co<b>op</b>erative.</p><script>ignored()</script><span hidden>secret</span>
             <h3>Second</h3><p>after</p>",
        )
        .unwrap();
        assert_eq!(result.len(), 3);
        assert_eq!(clean(&result[0].text), "before");
        assert_eq!(result[1].heading.as_deref(), Some("First point"));
        assert_eq!(clean(&result[1].text), "First point The cooperative.");
        assert_eq!(clean(&result[2].text), "Second after");
    }

    #[test]
    fn markdown_reads_setext_headings_and_emphasis() {
        let result = markdown("Fresh **water**\n===========\n\nAlpha\n\nBeta").unwrap();
        assert_eq!(result.len(), 1);
        assert_eq!(result[0].heading.as_deref(), Some("Fresh water"));
        assert_eq!(clean(&result[0].text), "Fresh water Alpha Beta");
    }

    #[test]
    fn docx_reads_runs_entities_and_heading_styles() {
        let mut zip = zip::ZipWriter::new(Cursor::new(Vec::new()));
        zip.start_file("word/document.xml", SimpleFileOptions::default())
            .unwrap();
        zip.write_all(
            br#"<w:document xmlns:w="x"><w:body>
          <w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Guide</w:t></w:r></w:p>
          <w:p><w:r><w:t>A &amp; B</w:t></w:r><w:r><w:t>&#33;</w:t></w:r></w:p>
          </w:body></w:document>"#,
        )
        .unwrap();
        let result = docx(&zip.finish().unwrap().into_inner()).unwrap();
        assert_eq!(result.len(), 1);
        assert_eq!(result[0].heading.as_deref(), Some("Guide"));
        assert_eq!(clean(&result[0].text), "Guide A & B!");
    }

    #[test]
    fn corrupt_docx_fails() {
        assert!(docx(b"bad").is_err());
        assert!(docx_xml(b"<document><p>").is_err());
        assert!(docx_xml(b"<!DOCTYPE document><document></document>").is_err());
    }
}
