"""Build the read-only PdfCraft worker library from verified source archives."""

import argparse
import base64
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request

from notices import write_notices

HERE = Path(__file__).resolve().parent
VENDOR = HERE.parents[1] / "custom_frontend" / "vendor" / "pdfcraft"
TARGET = "wasm32-unknown-unknown"
SOURCES = {
    "pdfcraft": (
        "1955e5635f37405e001a086eb00f06762d3296a7",
        "8c0eee6f2e5f028386a68d7435f9d7110e8632faf276ca65f9c3904f1ba4bd62",
    ),
    "craft-libs": (
        "9888a585552d872ec94734daf064f96a0a25c41e",
        "b61ac71c860268cd1d0fd14254221c305e179165313460d19dfa2f9f8622fca5",
    ),
}


def unpack(root, archives):
    for project, (commit, expected) in SOURCES.items():
        archive = (archives or root) / f"{project}.tar.gz"
        if not archives:
            url = f"https://codeload.github.com/storytold/{project}/tar.gz/{commit}"
            with urllib.request.urlopen(url, timeout=120) as response, archive.open("wb") as f:
                shutil.copyfileobj(response, f)
        with archive.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != expected:
                raise ValueError(f"Incorrect source archive for {project}")
        with tarfile.open(archive) as tar:
            tar.extractall(root, filter="data")
        (root / f"{project}-{commit}").rename(root / project)

    # Redirect the two Git dependencies in the temporary workspace to the very same
    # pinned revision. Cargo otherwise fetches an additional Git checkout even offline.
    manifest = root / "pdfcraft" / "Cargo.toml"
    lines = manifest.read_text(encoding="utf-8").splitlines()
    for name in ("fonts-build", "pdf"):
        index, = [i for i, s in enumerate(lines) if s.startswith(f"craft-{name} = ")]
        revision = f', rev = "{SOURCES["craft-libs"][0]}"'
        if revision not in lines[index]:
            raise ValueError("PdfCraft uses an unexpected craft-libs revision")
        lines[index] = lines[index].replace(revision, "").replace(
            'git = "https://github.com/storytold/craft-libs"',
            f'path = "../craft-libs/crates/{name}"',
        )
    manifest.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def write_loader(dist):
    """Pair the browser loader with exactly the binary produced by this build."""
    digest = hashlib.sha256((dist / "reader_bg.wasm").read_bytes()).digest()
    integrity = "sha256-" + base64.b64encode(digest).decode("ascii")
    source = (HERE / "pdfcraft.js").read_text(encoding="utf-8")
    if source.count("__READER_INTEGRITY__") != 1:
        raise ValueError("Reader loader must specify one integrity check")
    (dist / "pdfcraft.js").write_text(source.replace("__READER_INTEGRITY__", integrity),
                                     encoding="utf-8", newline="\n")


def build(root, archives, destination):
    if subprocess.check_output(["wasm-bindgen", "--version"], text=True).strip() != "wasm-bindgen 0.2.129":
        raise RuntimeError("Install wasm-bindgen-cli 0.2.129")
    unpack(root, archives)
    package = root / "reader"
    shutil.copytree(HERE / "src", package / "src")
    for file in ("Cargo.toml", "Cargo.lock"):
        shutil.copyfile(HERE / file, package / file)
    env = os.environ.copy()
    for option in ("CRAFT_FONTS_DIR", "CRAFT_FONTS_REQUIRED", "RUSTFLAGS"):
        env.pop(option, None)
    cargo = Path(env["CARGO_HOME"]) if "CARGO_HOME" in env else Path.home() / ".cargo"
    env["CARGO_ENCODED_RUSTFLAGS"] = "\x1f".join(
        (f"--remap-path-prefix={root}=/src", f"--remap-path-prefix={cargo}=/src{os.sep}cargo")
    )
    target = Path(env.get("CARGO_TARGET_DIR", root / "target")).resolve()
    env["CARGO_TARGET_DIR"] = str(target)
    subprocess.run(
        ["cargo", "build", "--locked", "--release", "--target", TARGET, "--jobs", "2"],
        cwd=package, env=env, check=True,
    )
    dist = root / "dist"
    wasm = target / TARGET / "release" / "reviewflow_pdfcraft.wasm"
    subprocess.run(
        ["wasm-bindgen", str(wasm), "--target", "web", "--out-dir", str(dist),
         "--out-name", "reader", "--no-typescript"],
        cwd=package, env=env, check=True,
    )
    write_loader(dist)
    write_notices(package, env, TARGET, dist / "THIRD_PARTY_NOTICES.txt")
    destination.mkdir(parents=True, exist_ok=True)
    for file in sorted(dist.iterdir()):
        shutil.copyfile(file, destination / file.name)
        print(hashlib.sha256(file.read_bytes()).hexdigest(), file.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archives", type=Path, help="Local directory of pinned tar.gz files")
    parser.add_argument("--out", type=Path, default=VENDOR)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="reader-") as folder:
        build(Path(folder).resolve(), args.archives, args.out)
