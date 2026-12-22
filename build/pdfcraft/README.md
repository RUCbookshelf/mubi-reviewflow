# Read-only PdfCraft worker library

The worker imports `custom_frontend/vendor/pdfcraft/pdfcraft.js`. This module loads its
own sibling WebAssembly file once. No external requests, installed fonts, PDF editor
or document scripting runtime are needed. Serve the files from the same origin,
using JavaScript module MIME types and `application/wasm` for the binary.

## Rebuild

The checked-in browser assets are ready to serve. To regenerate them, use Python
3.12+, Rust with the `wasm32-unknown-unknown` standard library, Cargo and
`wasm-bindgen-cli` 0.2.129 on PATH. The tested Rust version is 1.100.1.
From the project root, run

```sh
python -B build/pdfcraft/build.py
node --experimental-default-type=module build/pdfcraft/smoke.mjs
```

For an isolated build, pass `--out <directory>` to the builder and the same
directory as the first positional argument to the smoke test. The test creates an
in-memory six-page PDF and loads the WASM from local disk without a server.

The build verifies the SHA-256 of both source archives, prepares a temporary Cargo
workspace, redirects two Git dependencies to the pinned local craft-libs source,
and retains the renderer's Hayro, lopdf and Vello patches. The upstream Rust
sources are unchanged. `Cargo.lock` pins the registry packages. To rebuild
offline, populate the Cargo cache first, set `CARGO_NET_OFFLINE=true` and supply
`--archives <directory>` containing the following source archives.

| File | Source |
| --- | --- |
| pdfcraft.tar.gz | [PdfCraft v0.23.2](https://codeload.github.com/storytold/pdfcraft/tar.gz/1955e5635f37405e001a086eb00f06762d3296a7) |
| craft-libs.tar.gz | [craft-libs 9888a585](https://codeload.github.com/storytold/craft-libs/tar.gz/9888a585552d872ec94734daf064f96a0a25c41e) |

## Runtime contract

The reader is enabled by default. Set `REVIEWFLOW_PDFCRAFT=off` before launch
to use the legacy reader. `REVIEWFLOW_FAST_PATHS=off` also disables this path.
The app starts a dedicated worker only on opening a PDF. If the worker cannot
render a page, PDF.js uses the original authorized bytes. Search and navigation
remain in the host toolbar. The worker receives no credentials or file paths.

Only the worker response permits WebAssembly compilation. The loader checks
the same-origin binary's content type and the integrity value generated from
its bytes. Rebuild and distribute the loader, worker, bindings, binary and
notices together. The smoke test verifies the loader against the local binary.

- `await open(bytes)` takes a Uint8Array or ArrayBuffer. The document has
  `numPages`, synchronous `getPage(number)` starting at 1, and idempotent `destroy()`.
- Page width and height are displayed points after cropping, rotation and UserUnit.
  `render(scale)` returns width and height in pixels and an independently owned
  RGBA Uint8Array on an opaque white background. The scale is pixels per point.
- `text()` returns word runs in PdfCraft reading order. Each has Unicode text,
  x, y, width, height and clockwise angle in degrees. Bounding boxes use the top
  left of the displayed page. Join the strings directly to keep separators.
  A scanned page without an embedded text layer returns an empty array.
- The host owns worker timeouts and fallback. Close the document and terminate
  the worker when done. The module rejects invalid page numbers, nonpositive or
  excessive scales, and truncated results. It does not prompt for passwords.
  Missing non-embedded fonts and complex layouts may affect fidelity.

## Distribution

PdfCraft and craft-libs are available under MIT or Apache-2.0. Keep
`THIRD_PARTY_NOTICES.txt` beside the generated reader. The build gathers
dependency license texts from Cargo metadata and the bundled Foxit, Adobe CMap,
ICC and font notices from the verified archives. The optional craft-fonts bundle
is disabled.
