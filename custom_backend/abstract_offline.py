"""Optional Argos model installation. The host application never imports native MT libraries."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

from fastapi import HTTPException

# Pinned language directions from argosopentech/argospm-index. No URLs or paths from requests.
VERSIONS = {"ar": "1_0", "zh": "1_9", "fr": "1_9", "de": "1_3", "ja": "1_1",
            "ko": "1_1", "pt": "1_9", "ru": "1_9", "es": "1_0"}
PACKS = {f"en_{lang}": version for lang, version in VERSIONS.items()}
PACKS.update({f"{lang}_en": "1_9" if lang == "es" else version for lang, version in VERSIONS.items()})
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Run only Argos' tokenizers and CPU inference. Never invoke auto-downloaders on a read.
_ENGINE = r"""
import json, re, sys
from pathlib import Path
import ctranslate2
from argostranslate.tokenizer import BPETokenizer, SentencePieceTokenizer
from lingua import LanguageDetectorBuilder
root = Path(sys.argv[1])
detect = LanguageDetectorBuilder.from_all_languages().with_low_accuracy_mode().build()
models = {}
def translate(text, pair):
    folder = root / pair
    if not folder.is_dir():
        return None
    if pair not in models:
        sp = folder / 'sentencepiece.model'
        tok = SentencePieceTokenizer(sp) if sp.exists() else BPETokenizer(folder / 'bpe.model', *pair.split('_'))
        models[pair] = tok, ctranslate2.Translator(str(folder / 'model'), device='cpu', intra_threads=2)
    tok, model = models[pair]
    chunks = []
    for sentence in re.split(r'(?<=[.!?])\s+|(?<=[。？！])|\n+', text):
        tokens = tok.encode(sentence.strip()) if sentence.strip() else []
        chunks.extend(tokens[i:i+180] for i in range(0, len(tokens), 180))
    results = model.translate_batch(chunks, beam_size=3, max_decoding_length=512)
    if not results or any(not r.hypotheses[0] or len(r.hypotheses[0]) >= 512 for r in results):
        return None
    return ' '.join(tok.decode(r.hypotheses[0]).strip() for r in results).strip()
target, texts = json.load(sys.stdin)
out = []
for text in texts:
    value = None
    lang = detect.detect_language_of(text)
    if lang:
        src = lang.iso_code_639_1.name.lower()
        if src == target:
            value = text
        elif 'en' in (src,target):
            value = translate(text, src+'_'+target)
        elif (root / ('en_'+target)).is_dir():
            middle = translate(text, src+'_en')
            if middle:
                value = translate(middle, 'en_'+target)
    out.append(value)
print(json.dumps(out))
"""


def _run(args, *, timeout, payload=None):
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "PATH", "SYSTEMROOT", "WINDIR", "USERPROFILE", "HOME", "TMP", "TEMP",
        "TMPDIR", "LOCALAPPDATA", "APPDATA", "LANG", "SYSTEMDRIVE", "COMSPEC"}}
    result = subprocess.run([str(args[0]), "-I", "-X", "utf8", *args[1:]], env=env,
                            input=payload or b"", stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            check=True, timeout=timeout, creationflags=FLAGS)
    return result.stdout


class Offline:
    def __init__(self, root, server):
        self.root = root / ".argos"
        self.server = server
        self.python = self.root / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        self.models = self.root / "models"
        self.lock = threading.Lock()
        self.progress = dict(step="idle")

    def status(self):
        return dict(**self.progress, server=self.server, available=list(PACKS),
                    installed=[p for p in PACKS if (self.models / p / "model/model.bin").is_file()
                               and (self.root / "ready").is_file()])

    def install(self, pair):
        if pair not in PACKS:
            raise HTTPException(400, "Unsupported language pair")
        if not self.lock.acquire(blocking=False):
            raise HTTPException(409, "Installation already in progress")
        self.progress = dict(step="python", pair=pair)
        threading.Thread(target=self._install, args=(pair,), daemon=True).start()

    def _install(self, pair):
        try:
            self.root.mkdir(mode=0o700, exist_ok=True)
            if not self.python.is_file():
                exe = os.getenv("REVIEWFLOW_MT_PYTHON") or (
                    (shutil.which("python3") or shutil.which("python")) if getattr(sys, "frozen", False)
                    else sys.executable)
                if not exe:
                    raise FileNotFoundError
                _run([exe, "-m", "venv", str(self.root / "venv")], timeout=180)
            if not (self.root / "ready").is_file():
                self.progress = dict(step="engine", pair=pair)
                pip = [self.python, "-m", "pip", "--isolated", "install", "--only-binary=:all:",
                       "--index-url", "https://pypi.org/simple", "--timeout", "90"]
                _run([*pip, "ctranslate2==4.9.5", "sentencepiece==0.2.3",
                      "lingua-language-detector==2.2.0", "sacremoses==0.1.1"], timeout=1800)
                _run([*pip, "--no-deps", "argostranslate==1.11.0"], timeout=300)
                _run([self.python, "-c", "import ctranslate2, argostranslate.tokenizer, lingua, sacremoses"], timeout=60)
                (self.root / "ready").touch()
            if not (self.models / pair).is_dir():
                self.progress = dict(step="download", pair=pair)
                self.models.mkdir(exist_ok=True)
                with tempfile.TemporaryDirectory(dir=self.root) as tmp:
                    archive = Path(tmp) / "pack.zip"
                    for attempt in range(3):
                        try:
                            self._download(pair, archive)
                            break
                        except OSError:
                            if attempt == 2:
                                raise
                            time.sleep(2)
                    self.progress = dict(step="verify", pair=pair)
                    self._extract(pair, archive, Path(tmp) / "stage")
            self.progress = dict(step="done", pair=pair)
        except Exception:
            self.progress = dict(step="failed", pair=pair, failed_at=self.progress["step"])
        finally:
            self.lock.release()

    def _download(self, pair, archive):
        url = f"https://argos-net.com/v1/translate-{pair}-{PACKS[pair]}.argosmodel"
        req = urllib.request.Request(url, headers={"User-Agent": "ReviewFlow/2.2.0"})
        with urllib.request.urlopen(req, timeout=90) as response, archive.open("wb") as f:
            total = int(response.headers.get("Content-Length") or 0)
            while chunk := response.read(256 * 1024):
                f.write(chunk)
                if f.tell() > 512 * 1024 ** 2:
                    raise ValueError
                self.progress = dict(step="download", pair=pair, received=f.tell(), total=total)
            if total and f.tell() != total:
                raise OSError

    def _extract(self, pair, archive, stage):
        with zipfile.ZipFile(archive) as z:
            if sum(f.file_size for f in z.infolist()) > 1024 ** 3:
                raise ValueError
            meta, = [n for n in z.namelist() if n.count("/") == 1 and n.endswith("/metadata.json")]
            data = json.loads(z.read(meta))
            if data["from_code"] + "_" + data["to_code"] != pair:
                raise ValueError
            prefix = meta.split("/")[0] + "/"
            for name in z.namelist():
                relative = name.removeprefix(prefix)
                if not name.startswith(prefix) or name.endswith("/"):
                    continue
                if relative not in {"sentencepiece.model", "bpe.model", "metadata.json"} and not relative.startswith("model/"):
                    continue
                path = stage / relative
                if not path.resolve().is_relative_to(stage.resolve()) or ":" in relative or "\\" in relative:
                    raise ValueError
                path.parent.mkdir(parents=True, exist_ok=True)
                with z.open(name) as source, path.open("xb") as dest:
                    shutil.copyfileobj(source, dest)
            if not (stage / "model/model.bin").is_file() or not any(stage.glob("*.model")):
                raise ValueError
            stage.rename(self.models / pair)

    def translate(self, target, texts):
        if not texts or not self.status()["installed"]:
            return [None] * len(texts)
        payload = json.dumps([target, texts]).encode()
        return json.loads(_run([self.python, "-c", _ENGINE, str(self.models)], timeout=240, payload=payload))
