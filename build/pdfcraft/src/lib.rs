//! Read-only bridge for a dedicated worker. No PDF scripts, editing, or file access.

use pdfcraft_render::{
    PageRenderer, PageText, RenderConfig, RenderRequest, RenderWarning, RequestKind,
};
use serde::Serialize;
use std::sync::Arc;
use wasm_bindgen::prelude::*;

#[wasm_bindgen]
pub struct Reader {
    renderer: PageRenderer,
    sizes: Vec<(f32, f32)>,
}

#[wasm_bindgen]
pub struct Bitmap {
    pub width: u32,
    pub height: u32,
    words: Vec<u32>,
}

#[wasm_bindgen]
impl Bitmap {
    // wasm-bindgen copies the words into a JS-owned buffer and releases the Rust allocation.
    pub fn take(self) -> Vec<u32> {
        self.words
    }
}

#[wasm_bindgen]
impl Reader {
    #[wasm_bindgen(constructor)]
    pub fn new(data: Vec<u8>) -> Result<Reader, JsError> {
        let bytes = Arc::new(data);
        // PageRenderer does not expose dimensions. Ask the same parser it uses, then
        // release that parser before opening the renderer. Both use the same PDF bytes.
        let pdf = craft_pdf::open(bytes.clone(), None)?;
        let sizes: Vec<_> = pdf.pages().iter().map(|p| p.render_dimensions()).collect();
        drop(pdf);
        let config = RenderConfig {
            reject_oversize: true,
            ..Default::default()
        };
        let renderer = PageRenderer::new(bytes, config);
        if sizes.is_empty() || sizes.len() != renderer.page_count() {
            return Err(JsError::new("Cannot read the PDF page tree"));
        }
        Ok(Reader { renderer, sizes })
    }

    pub fn count(&self) -> usize {
        self.sizes.len()
    }

    pub fn dimensions(&self, page: usize) -> Result<Vec<f32>, JsError> {
        let &(width, height) = self.sizes.get(page).ok_or_else(|| JsError::new("Invalid page"))?;
        if !width.is_finite() || !height.is_finite() || width < 0.5 || height < 0.5 {
            return Err(JsError::new("Invalid PDF page dimensions"));
        }
        Ok(vec![width, height])
    }

    pub fn render(&mut self, page: usize, scale: f32) -> Result<Bitmap, JsError> {
        let result = self.renderer.render(RenderRequest {
            page,
            scale,
            ..Default::default()
        });
        if let Some(error) = result.error {
            return Err(JsError::new(&error));
        }
        if result.warnings.contains(&RenderWarning::ContentTruncated) {
            return Err(JsError::new("Incomplete PDF page"));
        }
        Ok(Bitmap {
            width: result.width,
            height: result.height,
            words: result.rgba.into_words(),
        })
    }

    pub fn text(&mut self, page: usize) -> Result<String, JsError> {
        let result = self.renderer.render(RenderRequest {
            page,
            kind: RequestKind::Text,
            ..Default::default()
        });
        if let Some(error) = result.error {
            return Err(JsError::new(&error));
        }
        let layer = result.text.ok_or_else(|| JsError::new("Unavailable PDF text"))?;
        if layer.truncated {
            return Err(JsError::new("Incomplete PDF text"));
        }
        Ok(serde_json::to_string(&words(&layer))?)
    }
}

#[derive(Serialize)]
struct Word {
    text: String,
    x: f32,
    y: f32,
    width: f32,
    height: f32,
    angle: f32,
}

// Preserve the renderer's reading order, Unicode ligatures and reconstructed separators.
// Word rectangles and writing directions already include the CropBox and page rotation.
fn words(layer: &PageText) -> Vec<Word> {
    let mut output = Vec::new();
    let mut start = 0;
    while start < layer.glyphs.len() {
        let first = &layer.glyphs[start];
        let [dx, dy] = first.direction;
        let [mut x, mut y, mut right, mut bottom] = first.rect;
        let mut text = first.text.clone();
        let mut end = start + 1;
        while let Some(glyph) = layer.glyphs.get(end) {
            if layer.line_of[end] != layer.line_of[start] {
                text.push('\n');
                break;
            }
            if layer.space_before[end] {
                text.push(' ');
                break;
            }
            if text.ends_with(char::is_whitespace)
                || dx * glyph.direction[0] + dy * glyph.direction[1] < 0.99
            {
                break;
            }
            text.push_str(&glyph.text);
            x = x.min(glyph.rect[0]);
            y = y.min(glyph.rect[1]);
            right = right.max(glyph.rect[2]);
            bottom = bottom.max(glyph.rect[3]);
            end += 1;
        }
        output.push(Word {
            text,
            x,
            y,
            width: right - x,
            height: bottom - y,
            angle: dy.atan2(dx).to_degrees(),
        });
        start = end;
    }
    output
}
