"""Dedicated reader resources must never relax normal page or API policies."""
import importlib

import pytest


@pytest.mark.parametrize("flag,master,expected", [
    (None, "on", False), ("on", "off", False), ("off", "on", False), ("on", "on", True),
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
    with TestClient(launcher.build_app()) as client:
        for path in ["/", "/index.html", "/api/health", "/api/unknown",
                     "/vendor/pdfcraft/pdfcraft_worker.js", "/pdfcraft_worker.js.bak"]:
            r = client.get(path)
            assert "wasm-unsafe-eval" not in r.headers["content-security-policy"]
            assert r.headers["x-frame-options"] == "DENY"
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
