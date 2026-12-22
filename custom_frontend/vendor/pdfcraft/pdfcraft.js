// A document lives in one dedicated worker. All methods after open() are synchronous.
import init, { Reader } from './reader.js';

let initialized;

async function load() {
    const response = await fetch(new URL('reader_bg.wasm', import.meta.url), {
        credentials: 'omit', redirect: 'error', cache: 'no-cache', integrity: 'sha256-XxjmkICvLXehGOHtHlw+Nwq52C/JrHXyhlfn9J9TODk='
    });
    const type = (response.headers.get('Content-Type') || '').split(';', 1)[0].trim().toLowerCase();
    if (!response.ok || type !== 'application/wasm') throw new Error('Reader module unavailable');
    return init({module_or_path:response});
}

export async function open(bytes) {
    if (!(bytes instanceof ArrayBuffer || bytes instanceof Uint8Array) || !bytes.byteLength) {
        throw new TypeError('Expected PDF bytes');
    }
    await (initialized ??= load().catch(error => {
        initialized = undefined;
        throw error;
    }));
    let document = new Reader(bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes));
    const numPages = document.count();
    function reader() {
        if (!document) throw new Error('Document is closed');
        return document;
    }
    return {
        numPages,
        getPage(number) {
            if (!Number.isInteger(number) || number < 1 || number > numPages) {
                throw new RangeError('Invalid page number');
            }
            const index = number - 1;
            const [width, height] = reader().dimensions(index);
            return {
                width, height,
                render(scale) {
                    if (!Number.isFinite(scale) || scale <= 0) throw new RangeError('Invalid scale');
                    const bitmap = reader().render(index, scale);
                    const { width, height } = bitmap;
                    const pixels = bitmap.take();
                    const rgba = new Uint8Array(pixels.buffer, pixels.byteOffset, pixels.byteLength);
                    return { rgba, width, height };
                },
                text() {
                    return JSON.parse(reader().text(index));
                },
            };
        },
        destroy() {
            document?.free();
            document = null;
        },
    };
}
