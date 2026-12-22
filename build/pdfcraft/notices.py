"""Collect the license texts for the locked WebAssembly dependency graph."""

from collections import defaultdict
import json
from pathlib import Path
import subprocess


def write_notices(package, env, target, destination):
    metadata = json.loads(subprocess.check_output(
        ["cargo", "metadata", "--offline", "--locked", "--format-version", "1",
         "--filter-platform", target], cwd=package, env=env,
    ))
    entries = {}
    licenses = defaultdict(list)
    roots = {p["name"]: Path(p["manifest_path"]).parent for p in metadata["packages"]}

    def add(label, path):
        raw = path.read_text(encoding="utf-8-sig")
        text = "\n".join(line.rstrip() for line in raw.splitlines()).strip()
        licenses[text].append(label)

    for name in ("PdfCraft", "craft-libs"):
        add(f"{name} / NOTICE", package.parent / name.lower() / "NOTICE")

    for dep in metadata["packages"]:
        name = dep["name"]
        if name == "reviewflow-pdfcraft":
            continue
        folder = Path(dep["manifest_path"]).parent
        if name.startswith(("pdfcraft-", "craft-")):
            folder = folder.parents[1]
        if name == "alloc-stdlib":
            # Both packages are from rust-alloc-no-stdlib. Their BSD text ships in the parent.
            folder = roots["alloc-no-stdlib"]
        files = sorted(p for p in folder.iterdir() if p.is_file() and
                       p.name.lower().startswith(("license", "licence", "copying", "copyright",
                                                  "unlicense", "patents")))
        if not files:
            raise ValueError(f"No license distributed with {name}")
        label = f'{name} {dep["version"]}'
        entries[label] = dep["license"]
        for path in files:
            add(f"{label} / {path.name}", path)

    for name, file in (
        ("hayro-interpret", "LICENSE_FOXIT"),
        ("hayro-interpret", "CGATS_LICENSE.txt"),
        ("hayro-cmap", "LICENSE.txt"),
    ):
        add(f"{name} / assets / {file}", roots[name] / "assets" / file)
    for font in ("Inter", "DancingScript"):
        file = f"OFL-{font}.txt"
        add(f"PdfCraft / assets / fonts / {file}", package.parent / "pdfcraft" / "assets" / "fonts" / file)

    lines = [
        "ReviewFlow PDF reader — third-party software and assets", "",
        "PdfCraft v0.23.2 (https://github.com/storytold/pdfcraft)",
        "craft-libs (https://github.com/storytold/craft-libs)",
        "This build uses the read-only rendering library and its patched PDF backend.",
        "No PdfCraft application icons, logos or UI are distributed.",
        "The following inventory includes build dependencies and optional font notices.",
        "Repeated license texts are printed once, with the packages to which they apply.", "",
        "Foxit standard-14 substitute fonts (BSD-3-Clause)",
        "Copyright 2014 PDFium Authors. All rights reserved.",
        "Original code copyright 2014 Foxit Software Inc.",
        "Adobe CMap resources (BSD-3-Clause). Copyright 1990-2023 Adobe. All rights reserved.",
        "CGATS001Compat-v2-micro.icc (CC0-1.0), Clinton Ingram.", "",
    ]
    lines.extend(f"{name}    {license}" for name, license in sorted(entries.items()))
    for text, labels in sorted(licenses.items(), key=lambda pair: sorted(pair[1])):
        lines.extend(["", "-" * 72, "", *sorted(labels), "", text])
    destination.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
