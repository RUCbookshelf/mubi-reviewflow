"""Dedicated reader resources must never relax normal page or API policies."""
import importlib

import pytest


@pytest.mark.parametrize("flag,master,expected", [
    (None, "on", True), (None, "off", False), ("on", "off", False), ("off", "on", False), ("on", "on", True),
])
def test_reader_explicit_opt_in(flag, master, expected):
    from coscreen import runtime_switches
    try:
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("REVIEWFLOW_FAST_PATHS", master)
            if flag is None:
                mp.delenv("REVIEWFLOW_PDFCRAFT", raising=False)
            else:
                mp.setenv("REVIEWFLOW_PDFCRAFT", flag)
            assert importlib.reload(runtime_switches).PDFCRAFT is expected
    finally:
        importlib.reload(runtime_switches)


def test_offline_assets_with_exact_worker_policy(monkeypatch, tmp_path):
    import mimetypes
    from fastapi.testclient import TestClient
    from build import launcher
    from coscreen import runtime_switches
    from custom_backend import main

    monkeypatch.setattr(runtime_switches, "PDFCRAFT", True)
    # Avoid leaving a mount or modifying another test's launcher state.
    monkeypatch.setattr(main.app.router, "routes", [
        route for route in main.app.routes if getattr(route, "name", None) != "static"
    ])
    frontend = tmp_path / "custom_frontend"
    vendor = frontend / "vendor" / "pdfcraft"
    vendor.mkdir(parents=True)
    monkeypatch.setattr(launcher, "APP_DIR", tmp_path)
    (frontend / "index.html").write_text("Reader", encoding="utf-8")
    (frontend / "pdfcraft_worker.js").write_text("void 0", encoding="utf-8")
    (vendor / "pdfcraft_worker.js").write_text("void 0", encoding="utf-8")
    (vendor / "module.wasm").write_bytes(b"\0asm")
    (frontend / "pdfjs").mkdir()
    (frontend / "pdfjs" / "pdf.min.mjs").write_text("export {}", encoding="utf-8")
    mimetypes.guess_type("pdf.min.mjs")  # Initialize the platform map first.
    monkeypatch.setitem(mimetypes.types_map, ".mjs", "application/octet-stream")
    with TestClient(launcher.build_app()) as client:
        for path in ["/", "/index.html", "/api/health", "/api/unknown",
                     "/vendor/pdfcraft/pdfcraft_worker.js", "/pdfcraft_worker.js.bak"]:
            r = client.get(path)
            assert "wasm-unsafe-eval" not in r.headers["content-security-policy"]
            assert r.headers["x-frame-options"] == "DENY"
        module = client.get("/pdfjs/pdf.min.mjs")
        assert module.status_code == 200
        assert module.headers["content-type"].split(";")[0] == "text/javascript"
        assert "wasm-unsafe-eval" not in module.headers["content-security-policy"]
        worker = client.get("/pdfcraft_worker.js?v=1")
        assert worker.status_code == 200
        policy = worker.headers["content-security-policy"]
        assert "'wasm-unsafe-eval'" in policy and "'unsafe-eval'" not in policy
        assert worker.headers["cache-control"] == "no-cache"
        assert worker.headers["x-frame-options"] == "DENY"
        payload = client.get("/vendor/pdfcraft/module.wasm")
        assert payload.headers["content-type"] == "application/wasm"
        assert payload.headers["cache-control"] == "no-cache"
        assert payload.content == b"\0asm"
        assert client.get("/api/runtime").json()["pdfcraft"] is True
        monkeypatch.setattr(runtime_switches, "PDFCRAFT", False)
        assert "pdfcraft" not in client.get("/api/runtime").json()
        assert "wasm-unsafe-eval" not in client.get("/pdfcraft_worker.js").headers["content-security-policy"]


def test_reader_distribution_integrity_and_credit():
    """The shipped reader must have every pinned resource, including notices."""
    import base64
    import hashlib
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    dist = root / "custom_frontend" / "vendor" / "pdfcraft"
    assert {p.name for p in dist.iterdir()} == {
        "reader.js", "reader_bg.wasm", "pdfcraft.js", "THIRD_PARTY_NOTICES.txt"}
    binary = (dist / "reader_bg.wasm").read_bytes()
    assert binary.startswith(b"\x00asm\x01\x00\x00\x00")
    loader = (dist / "pdfcraft.js").read_text(encoding="utf-8")
    expected = "sha256-" + base64.b64encode(hashlib.sha256(binary).digest()).decode("ascii")
    assert expected in loader
    wrapper = (root / "build" / "pdfcraft" / "pdfcraft.js").read_text(encoding="utf-8")
    assert loader == wrapper.replace("__READER_INTEGRITY__", expected)


def test_reader_preserves_the_upstream_notices():
    from hashlib import sha256
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    source = (root / "custom_frontend/vendor/pdfcraft/THIRD_PARTY_NOTICES.txt").read_text(encoding="utf-8")
    notices = dict([
        ("PdfCraft", "e3ecf483af73c7ef1831852a3466391f8304e359830e67112d914672503425f5"),
        ("craft-libs", "710f92d25d20cfe0e9ba517963d7852cd37800ed84471cf024b5ae406022c481"),
    ])
    for name, digest in notices.items():
        section = source.split(f"{name} / NOTICE\n\n")
        assert len(section) == 2
        raw = section[1].split("\n\n" + "-" * 72 + "\n\n", 1)[0].strip()
        assert sha256(raw.encode("utf-8")).hexdigest() == digest
        assert f"Copyright (c) 2026 ArtCraft Team and the {name} contributors" in source
    assert "Permission is hereby granted, free of charge" in source
