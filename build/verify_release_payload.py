"""Check the WHOLE release payload tree against the exact checked-out sources.

MM7-01: the previous version compared only 11 hardcoded files while the Windows
payload ships 354 application source files (coverage 3.1%). This version walks
the payload tree and compares every file of custom_backend/, custom_frontend/
and coscreen/ by sha256, in both directions (missing, extra and tampered files
all fail).

MM9-02: the Windows staging root additionally receives the application entry
points verbatim from the repo (launcher.py, windows_start.py,
requirements-app.txt, repair_reviewflow.bat, windows_smoke.py, icon.ico,
icon_256.png from build/ and THIRD_PARTY_NOTICES.md from the root -
build_windows.bat copies each of them to the staging root). They are now
compared file-by-file like the trees; tampering with launcher.py previously
left this gate green. Still OUTSIDE the comparison set, deliberately:
runtime/ (the downloaded embedded Python + pip-installed site-packages),
runtime-lock.txt, wheelhouse/ and third_party_sources/ are build-time
generated/downloaded content, not checkout sources - there is no source tree
to compare them against. The staging windows_smoke.py run in build_windows.bat
[5/6] remains the functional backstop for a broken runtime.

Platform notes / trade-offs:
- windows: the staging tree copies all three application directories as loose
  files (robocopy), so a full three-directory comparison is possible.
- macos/linux: PyInstaller freezes the 149 coscreen/*.py sources into the
  executable's embedded archive and only copies coscreen/assets as loose data.
  A per-file comparison of frozen sources is not possible from the payload, so
  this gate does what mm9_verify_g1 §2.3 prescribes instead of pretending:
  * the loose coscreen/assets subtree is compared in both directions;
  * ANY other loose file under a payload coscreen/ directory is compared
    against the source tree when present and rejected when absent from the
    source (a source file missing from the payload is NOT a problem - frozen
    modules legitimately have no loose copy);
  * the frozen entry-point executable itself must exist and its WHOLE sha256
    is recorded in the emitted manifest ('frozen' section), pinning the one
    artifact that carries the frozen sources;
  * the frozen sources' digests are likewise recorded in the 'frozen' section
    from the source tree, so the published manifest covers them for audit
    while 'files' stays exactly what was actually compared.
- When no payload tree exists (local runs on a clean checkout) the verifier
  degrades to a full self-consistency pass over the source tree and emits the
  complete sha256 manifest as an auditable baseline. In CI (CI=true) a missing
  payload tree is a hard failure instead - the gate must never silently degrade.

MM9-12: digests are computed over CRLF→LF-normalized bytes for text files (no
NUL byte) so the same blob yields the same digest on every platform regardless
of the checkout's autocrlf setting; binaries are hashed raw.
"""
import hashlib
import json
import os
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]

PAYLOAD_ROOTS = {
    'windows': 'build/staging/ReviewFlow',
    'macos': 'build/dist/ReviewFlow.app',
    'linux': 'build/work-linux/AppDir',
}
# (source subtree, payload directory name, payload prefix inside that directory,
#  required, skip_prefixes) - with required=False the mapping only rejects
# payload files that differ from or are absent in the source tree; source files
# missing from the payload are NOT problems (the frozen platforms compile them
# away) but are recorded in the 'frozen' manifest section instead. skip_prefixes
# keeps a mapping off a subtree that another mapping already owns (without it a
# tampered coscreen/assets file was reported once per mapping).
PAYLOAD_TREES = {
    'windows': (
        ('custom_backend', 'custom_backend', None, True, ()),
        ('custom_frontend', 'custom_frontend', None, True, ()),
        ('coscreen', 'coscreen', None, True, ()),
    ),
    'macos': (
        ('custom_backend', 'custom_backend', None, True, ()),
        ('custom_frontend', 'custom_frontend', None, True, ()),
        ('coscreen/assets', 'coscreen', 'assets', True, ()),
        ('coscreen', 'coscreen', None, False, ('assets/',)),
    ),
    'linux': (
        ('custom_backend', 'custom_backend', None, True, ()),
        ('custom_frontend', 'custom_frontend', None, True, ()),
        ('coscreen/assets', 'coscreen', 'assets', True, ()),
        ('coscreen', 'coscreen', None, False, ('assets/',)),
    ),
}
# MM9-02: (source file, staging-root relative payload path) shipping entries
# build_windows.bat copies verbatim to the Windows staging root (lines with
# `copy /y ... %STAGING%\<name>`). Empty on the frozen platforms, whose entry
# points live inside the PyInstaller executable.
PAYLOAD_FILES = {
    'windows': (
        ('build/launcher.py', 'launcher.py'),
        ('build/windows_start.py', 'windows_start.py'),
        ('build/requirements-app.txt', 'requirements-app.txt'),
        ('build/repair_reviewflow.bat', 'repair_reviewflow.bat'),
        ('build/windows_smoke.py', 'windows_smoke.py'),
        ('build/icon.ico', 'icon.ico'),
        ('build/icon_256.png', 'icon_256.png'),
        ('THIRD_PARTY_NOTICES.md', 'THIRD_PARTY_NOTICES.md'),
    ),
    'macos': (),
    'linux': (),
}
# MM9-02 (macos/linux): the frozen PyInstaller entry-point executable that
# carries the frozen coscreen/*.py sources. It must exist in the payload and
# its whole sha256 is recorded in the 'frozen' manifest section.
FROZEN_ENTRY_NAMES = {'macos': 'ReviewFlow', 'linux': 'ReviewFlow'}
# Exclude workspace metadata from the source manifest and check its absence
# separately in the payload. Other copy exclusions remain symmetric.
LOCAL_METADATA_DIR = '.mimosa'
EXCLUDE_DIRS = {'__pycache__', '.pytest_cache', LOCAL_METADATA_DIR}
EXCLUDE_FILES = {'SPEC.md'}
EXCLUDE_SUFFIXES = ('Zone.Identifier',)
# F1-83: the VERSION check used to accept a matching copy ANYWHERE under the
# payload (payload_root.rglob('VERSION')), so a stale or missing shipped
# VERSION passed as soon as some nested duplicate - runtime/embedded/VERSION, a
# wheelhouse copy - happened to carry the same bytes.
#
# A fixed list of exact paths would be wrong in the other direction: PyInstaller
# puts --add-data output in _internal/ on 6.x (AppDir/usr/bin/_internal/VERSION,
# ReviewFlow.app/Contents/Frameworks/_internal/VERSION), and pinning only one
# spelling would reject a legitimate payload - the same class of over-strict
# gate this wave is fixing. The rule stays "any matching copy passes", but the
# copies that may vouch are restricted to ones the package actually ships:
# build-time generated/downloaded trees (runtime/, wheelhouse/,
# third_party_sources/ - already documented above as not source content) can no
# longer stand in for a VERSION the payload really ships.
VERSION_GENERATED_DIRS = {'runtime', 'wheelhouse', 'third_party_sources'}


def _version_candidates(payload_root: Path):
    """Payload VERSION files that may vouch for the shipped version."""
    found = []
    for path in Path(payload_root).rglob('VERSION'):
        if not path.is_file():
            continue
        relative = path.relative_to(Path(payload_root))
        if any(part in VERSION_GENERATED_DIRS for part in relative.parts[:-1]):
            continue
        found.append((relative.as_posix(), path))
    return sorted(found)


def read_version(path: Path) -> str:
    """Read VERSION as UTF-8 regardless of the host's default encoding (F1-88).

    The writer in main() uses encoding='utf-8' while this read used
    Path.read_text() with the process default codec. On a cp936 host the manifest
    recorded '2.1.4-尾' for a UTF-8 '2.1.4-β' (the UTF-8 bytes decoded as GBK),
    and a BOM raised UnicodeDecodeError: 'gbk' codec after the release had been
    verified. Both sides now agree on UTF-8, a BOM is tolerated (utf-8-sig), and
    undecodable bytes fail with the path instead of a codec traceback."""
    try:
        return path.read_bytes().decode('utf-8-sig')
    except UnicodeDecodeError as error:
        raise SystemExit(f'VERSION is not valid UTF-8: {path} ({error})') from error


def sha256_file(path: Path) -> str:
    """sha256 over CRLF→LF-normalized bytes for text files (MM9-12).

    Worktree bytes of a text file depend on the checkout configuration
    (core.autocrlf=true on Windows, LF elsewhere), so raw-byte digests of the
    same blob differed across the three CI platforms and the emitted manifests
    were mutually incomparable. Text files (no NUL byte) are hashed with CRLF
    folded to LF - a local normalization that leaves the repo-wide line-ending
    policy untouched; files containing NUL bytes (icons, images) are hashed
    raw, because there \r\n is content, not a line ending."""
    data = path.read_bytes()
    if b'\x00' in data:
        return hashlib.sha256(data).hexdigest()
    return hashlib.sha256(data.replace(b'\r\n', b'\n')).hexdigest()


def collect_tree(base: Path) -> dict:
    """Map every non-excluded file under base to its sha256, keyed by posix relpath."""
    files = {}
    for path in sorted(base.rglob('*')):
        if not path.is_file():
            continue
        relative = path.relative_to(base)
        parts = relative.parts
        if any(part in EXCLUDE_DIRS for part in parts[:-1]):
            continue
        name = parts[-1]
        if name in EXCLUDE_FILES or name.endswith(EXCLUDE_SUFFIXES):
            continue
        files[relative.as_posix()] = sha256_file(path)
    return files


def find_payload_dirs(payload_root: Path, name: str) -> list:
    return sorted(path for path in payload_root.rglob(name) if path.is_dir())


def _compare_mapping(source_root, payload_root, source_rel, payload_name,
                     payload_prefix, problems, files, required=True,
                     skip_prefixes=(), frozen=None):
    source_dir = source_root / source_rel
    if not source_dir.is_dir():
        problems.append(f'source tree is missing directory: {source_rel}/')
        return

    def owned(tree):
        """Drop subtrees another mapping already owns (duplicate-report guard)."""
        if not skip_prefixes:
            return tree
        return {rel: digest for rel, digest in tree.items()
                if not rel.startswith(skip_prefixes)}

    source_files = owned(collect_tree(source_dir))
    payload_dirs = find_payload_dirs(payload_root, payload_name)
    if not payload_dirs:
        if required:
            problems.append(f'payload tree is missing directory {payload_name}/ (from {source_rel}/)')
    payload_files = {}
    for directory in payload_dirs:
        walk_root = directory / payload_prefix if payload_prefix else directory
        if not walk_root.is_dir():
            if required:
                problems.append(f'payload tree is missing {payload_name}/{payload_prefix}/')
            continue
        if any(path.is_dir() for path in walk_root.rglob(LOCAL_METADATA_DIR)):
            problems.append(f'payload includes local {LOCAL_METADATA_DIR} metadata in {source_rel}/')
        # Keys are relative to walk_root, which already corresponds to source_dir,
        # so payload keys line up with source keys without any further prefixing.
        for rel, digest in owned(collect_tree(walk_root)).items():
            if rel in payload_files and payload_files[rel] != digest:
                problems.append(f'payload has conflicting copies of {source_rel}/{rel}')
            payload_files[rel] = digest
    if required:
        for rel in sorted(set(source_files) - set(payload_files)):
            problems.append(f'payload is missing file: {source_rel}/{rel}')
    elif frozen is not None:
        # Non-required mapping (frozen platforms): sources with no loose payload
        # copy are recorded for audit instead of being silently forgotten.
        for rel, digest in source_files.items():
            if rel not in payload_files:
                frozen[f'{source_rel}/{rel}'] = digest
    for rel in sorted(set(payload_files) - set(source_files)):
        problems.append(f'payload has a file absent from the source tree: {source_rel}/{rel}')
    for rel in sorted(set(source_files) & set(payload_files)):
        if source_files[rel] != payload_files[rel]:
            problems.append(f'payload differs from source: {source_rel}/{rel}')
    compared = set(source_files) if required else set(payload_files)
    for rel, digest in source_files.items():
        if rel in compared:
            files[f'{source_rel}/{rel}'] = digest


def _verify_frozen_entries(payload_root, platform, problems, frozen):
    """MM9-02 (macos/linux): require the frozen PyInstaller entry-point
    executable and record its whole sha256 (mm9_verify_g1 §2.3) - it is the one
    artifact that carries the frozen coscreen/*.py sources, and a payload
    without it previously passed every check."""
    name = FROZEN_ENTRY_NAMES[platform]
    executables = sorted(p for p in Path(payload_root).rglob(name) if p.is_file())
    if not executables:
        problems.append(f'payload tree is missing the frozen entry point: {name}')
    for executable in executables:
        relative = executable.relative_to(payload_root).as_posix()
        frozen[relative] = sha256_file(executable)


def _compare_root_files(source_root, payload_root, platform, problems, files):
    """MM9-02: compare the staging-root shipping entries (windows) file-by-file."""
    for source_rel, payload_rel in PAYLOAD_FILES[platform]:
        source_path = source_root / source_rel
        if not source_path.is_file():
            problems.append(f'source tree is missing shipping entry: {source_rel}')
            continue
        digest = sha256_file(source_path)
        files[source_rel] = digest
        if payload_root is None:
            continue
        payload_path = Path(payload_root) / payload_rel
        if not payload_path.is_file():
            problems.append(f'payload is missing file: {payload_rel} (from {source_rel})')
        elif sha256_file(payload_path) != digest:
            problems.append(f'payload differs from source: {source_rel} ({payload_rel})')


def _verify_version(source_root, payload_root, platform, problems, files):
    source_version = source_root / 'VERSION'
    if not source_version.is_file():
        problems.append('source tree is missing VERSION')
        return
    expected = sha256_file(source_version)
    files['VERSION'] = expected
    if payload_root is None:
        return
    candidates = _version_candidates(Path(payload_root))
    if not any(sha256_file(path) == expected for _relative, path in candidates):
        problems.append('payload VERSION is missing or differs from the source VERSION '
                        'outside the generated trees (runtime/, wheelhouse/, '
                        'third_party_sources/)')


#: Fonts the exported figures are drawn with, shipped in this folder of the
#: source tree as TrueType files with the licence text next to each family.
FIGURE_FONT_FOLDER = 'coscreen/assets/figure-fonts'


def figure_fonts(source_root) -> dict:
    """Figure fonts a source tree ships: {path relative to the source root:
    licence file that has to sit next to them}.

    The list is read from the tree, never demanded from it: a checkout that
    ships no such fonts (an older tree, a small test tree) gives an empty dict
    and the payload check stays as it was.
    """
    folder = Path(source_root) / FIGURE_FONT_FOLDER
    fonts = {}
    if folder.is_dir():
        licences = sorted(path.name for path in folder.glob('*.txt'))
        for path in sorted(folder.iterdir()):
            if path.suffix.lower() in ('.ttf', '.otf'):
                family = path.stem.split('-')[0]
                fonts[f'{FIGURE_FONT_FOLDER}/{path.name}'] = next(
                    (name for name in licences if name.startswith(family + '-')), None)
    return fonts


def verify_payload(source_root, payload_root, platform, require_payload=False):
    """Compare the payload tree against the source tree.

    Returns {'ok', 'mode', 'problems', 'files', 'frozen', 'figure_fonts',
    'platform', 'payload'}. With payload_root=None (or a missing tree) and
    require_payload=False this degrades to a self-consistency check over the
    source tree and still returns the complete manifest for auditing. 'files'
    holds exactly what was compared against the payload; 'frozen' holds the
    frozen-platform records (entry-point executable whole digest + source
    digests of the coscreen modules frozen into it) that a per-file comparison
    cannot reach; 'figure_fonts' lists the figure fonts the tree ships.
    """
    problems, files, frozen = [], {}, {}
    if payload_root is not None and Path(payload_root).is_dir():
        mode = 'payload-compare'
        for source_rel, payload_name, payload_prefix, required, skip in PAYLOAD_TREES[platform]:
            _compare_mapping(source_root, Path(payload_root), source_rel, payload_name,
                             payload_prefix, problems, files, required=required,
                             skip_prefixes=skip, frozen=frozen)
        if platform in FROZEN_ENTRY_NAMES:
            _verify_frozen_entries(Path(payload_root), platform, problems, frozen)
        _compare_root_files(source_root, Path(payload_root), platform, problems, files)
        _verify_version(source_root, Path(payload_root), platform, problems, files)
    elif require_payload:
        mode = 'payload-compare'
        problems.append(f'payload tree not found: {payload_root} (CI must not degrade)')
    else:
        mode = 'source-manifest'
        for source_rel, _payload_name, _prefix, _required, _skip in PAYLOAD_TREES[platform]:
            source_dir = source_root / source_rel
            if not source_dir.is_dir():
                problems.append(f'source tree is missing directory: {source_rel}/')
                continue
            for rel, digest in collect_tree(source_dir).items():
                files[f'{source_rel}/{rel}'] = digest
        _compare_root_files(source_root, None, platform, problems, files)
        _verify_version(source_root, None, platform, problems, files)
    # Figure fonts: named here so that a missing font or licence says what it
    # is. Trees that ship none are not asked for any.
    fonts = figure_fonts(source_root)
    for font, licence in fonts.items():
        licence_path = f'{FIGURE_FONT_FOLDER}/{licence}' if licence else None
        if licence_path is None or not (Path(source_root) / licence_path).is_file():
            problems.append(f'source tree ships figure font {font} without a licence text '
                            'next to it')
    if mode == 'payload-compare' and Path(payload_root).is_dir():
        # 'files' lists what was compared, missing copies included, so the
        # payload is asked directly. One licence text may serve two fonts
        # and is then named once.
        asked = []
        for font, licence in fonts.items():
            asked.append((font, 'the shipped figure font'))
            if licence:
                asked.append((f'{FIGURE_FONT_FOLDER}/{licence}', 'the licence of a shipped figure font'))
        problems.extend(dict.fromkeys(
            f'payload is missing {what}: {relative}'
            for relative, what in asked if not _payload_has(payload_root, relative)))
    return {'ok': not problems, 'mode': mode, 'problems': problems, 'files': files,
            'frozen': frozen, 'figure_fonts': sorted(fonts), 'platform': platform,
            'payload': str(payload_root) if payload_root else None}


def _payload_has(payload_root, relative: str) -> bool:
    """Whether a payload carries the file ``relative`` of the source tree.

    A payload may hold the application tree more than once or lower down
    (PyInstaller keeps it under ``_internal``), so every copy is looked at.
    """
    folder, name = relative.split('/', 1)
    return any((directory / name).is_file()
               for directory in find_payload_dirs(Path(payload_root), folder))


def resolve_commit(environ=None):
    """Resolve the commit the manifest pins, fail-closed (F1-87).

    The manifest used to record os.environ.get('GITHUB_SHA') verbatim, so a run
    without that variable published a manifest with "commit": null and still
    exited 0 - the one field that ties the published hashes to a revision
    silently became meaningless. CI sets GITHUB_SHA; a local build has a git
    checkout, so fall back to `git rev-parse HEAD`. Only when neither exists
    (an extracted source tree outside git, no CI) does the manifest say so
    explicitly instead of writing null as if nothing happened.
    """
    environ = os.environ if environ is None else environ
    sha = (environ.get('GITHUB_SHA') or '').strip()
    if sha:
        return sha
    try:
        import subprocess
        resolved = subprocess.run(
            ['git', 'rev-parse', 'HEAD'], cwd=root, capture_output=True,
            text=True, timeout=30, check=False,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        resolved = ''
    return resolved or 'unversioned-worktree'


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in PAYLOAD_ROOTS:
        raise SystemExit(f'usage: {sys.argv[0]} <{"|".join(PAYLOAD_ROOTS)}>')
    platform = sys.argv[1]
    payload = root / PAYLOAD_ROOTS[platform]
    # CI must never silently degrade to the source-manifest mode.
    require_payload = os.environ.get('CI') == 'true'
    result = verify_payload(root, payload, platform, require_payload=require_payload)
    output = root / 'release-assets'
    output.mkdir(exist_ok=True)
    (output / f'build-manifest-{platform}.json').write_text(json.dumps({
        # F1-88: read with the same UTF-8 codec the writer uses (see read_version).
        'version': read_version(root / 'VERSION').strip(), 'platform': platform,
        # F1-87: never null - CI's GITHUB_SHA, else the checked-out HEAD.
        'commit': resolve_commit(), 'mode': result['mode'],
        'file_count': len(result['files']), 'files': result['files'],
        # MM9-02: entries the per-file comparison cannot reach on the frozen
        # platforms - the PyInstaller entry point's whole digest and the source
        # digests of the modules frozen inside it ('files' stays compared-only).
        'frozen': result['frozen'],
        # Figure fonts the tree ships with their digests among 'files'.
        'figure_fonts': result['figure_fonts'],
    }, indent=2) + '\n', encoding='utf-8')
    if result['problems']:
        for problem in result['problems']:
            print(f'payload mismatch: {problem}', file=sys.stderr)
        raise SystemExit(f'{len(result["problems"])} payload problem(s) for {platform}; '
                         f'see stderr and release-assets/build-manifest-{platform}.json')
    if result['mode'] == 'payload-compare':
        print(f'Verified all {len(result["files"])} application payload files '
              f'for {platform} (full tree comparison).')
        if result['frozen']:
            print(f'Recorded {len(result["frozen"])} frozen entries for {platform} '
                  f'(entry-point whole digest + frozen source digests, not file-compared).')
    else:
        print(f'No payload tree for {platform}; emitted a self-consistent source '
              f'manifest of {len(result["files"])} files '
              f'(release-assets/build-manifest-{platform}.json).')


if __name__ == '__main__':
    main()
