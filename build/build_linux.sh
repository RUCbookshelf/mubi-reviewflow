#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BUILD="$ROOT/build"
WORK="$BUILD/work-linux"
DIST="$BUILD/dist"
APPDIR="$WORK/AppDir"

# Resolve the requested AppImage architecture before taking the build lock
# or clearing the previous build. Pin the tool and its digest for each target.
APPIMAGE_ARCH="${APPIMAGE_ARCH:-x86_64}"
case "$APPIMAGE_ARCH" in
  x86_64)
    APPIMAGETOOL_URL="https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage"
    APPIMAGETOOL_SHA256="ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0"
    APPIMAGE_RUNTIME_SHA256="2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d"
    ;;
  aarch64)
    APPIMAGETOOL_URL="https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-aarch64.AppImage"
    APPIMAGETOOL_SHA256="f0837e7448a0c1e4e650a93bb3e85802546e60654ef287576f46c71c126a9158"
    APPIMAGE_RUNTIME_SHA256="00cbdfcf917cc6c0ff6d3347d59e0ca1f7f45a6df1a428a0d6d8a78664d87444"
    ;;
  *)
    echo "ERROR: unsupported APPIMAGE_ARCH '$APPIMAGE_ARCH' (supported: x86_64, aarch64)" >&2
    exit 1
    ;;
esac
APPIMAGE_RUNTIME_URL="https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-${APPIMAGE_ARCH}"

# F1-3: two builds from the same checkout share $WORK and $DIST (build_macos.sh
# writes into the same $DIST), and one instance's `rm -rf` used to delete the
# other's tree mid-build. `mkdir` is atomic on Linux and macOS alike, so it is
# the whole protocol: acquire = mkdir success, release = the owner's trap.
#
# There is deliberately NO automatic reclaim of an abandoned lock. Every
# automatic-reclaim scheme that inspects the recorded pid is racy: the winner
# has to delete and recreate the directory, and a contender that sampled the
# stale pid just before that recreation will happily "take over" the live lock
# (measured: up to 4 of 4 concurrent builds inside the section). Since mkdir is
# the only primitive that is atomic on both platforms, the correct design is to
# never touch a lock somebody else created - a crashed build leaves the
# directory behind and the next build stops with an actionable message.
# REVIEWFLOW_BUILD_LOCK_FORCE=1 clears it for the user who decided no build is
# running (that decision is exactly the thing the script cannot make safely).
LOCK="$BUILD/.build-dist.lock"
if [ "${REVIEWFLOW_BUILD_LOCK_FORCE:-0}" = "1" ] && [ -d "$LOCK" ]; then
  echo "WARNING: REVIEWFLOW_BUILD_LOCK_FORCE=1 - removing $LOCK without checking whether a build is running." >&2
  rm -rf "$LOCK"
fi
if ! mkdir "$LOCK" 2>/dev/null; then
  holder=""
  [ -f "$LOCK/pid" ] && holder="$(cat "$LOCK/pid" 2>/dev/null || true)"
  echo "ERROR: another ReviewFlow packaging build holds $LOCK${holder:+ (pid $holder)}." >&2
  echo "       Stop that build first. If it crashed or the PID is from a previous boot," >&2
  echo "       re-run with REVIEWFLOW_BUILD_LOCK_FORCE=1 once no build is running." >&2
  exit 1
fi
echo $$ >"$LOCK/pid"
trap 'rm -rf "$LOCK"' EXIT

cd "$ROOT"
rm -rf "$WORK" "$DIST"
mkdir -p "$WORK" "$DIST" "$APPDIR/usr/bin" "$APPDIR/usr/share/applications" "$APPDIR/usr/share/icons/hicolor/256x256/apps"

python3 -m venv "$WORK/venv"
PY="$WORK/venv/bin/python"
# F1-2: bound every tool this script installs directly so the same VERSION tag
# keeps resolving inside a known range (pyinstaller 6.x line, current 6.22).
# Trade-off: requirements-app.txt is NOT hash-locked here - the bounds only pin
# the packages the packaging scripts themselves install; the Windows build's
# runtime-lock.txt stays a post-install freeze, not a build constraint.
"$PY" -m pip install --upgrade "pip>=25,<27" "wheel>=0.45,<1"
"$PY" -m pip install -r "$BUILD/requirements-app.txt" "pyinstaller>=6.10,<7"

# MM9-07: a local build runs exactly the same six static validators CI runs
# (build/run_validation.py, TST-03 2.1.6) - previously they ran only in CI, so
# a locally built AppImage shipped without any of these gates. Node.js is
# required for the three JavaScript validators, the same hard requirement
# build_windows.bat already enforces. httpx (used by the three Python
# validators) goes to a throwaway --target dir, mirroring build_windows.bat's
# validator_deps handling, so it is never frozen into the application by
# PyInstaller below.
"$PY" -m pip install --no-build-isolation --prefer-binary --no-warn-script-location \
  --disable-pip-version-check --target "$WORK/validator_deps" httpx >/dev/null
REVIEWFLOW_VALIDATION_DEPENDENCIES="$WORK/validator_deps" "$PY" "$BUILD/validate_import_review.py"
REVIEWFLOW_VALIDATION_DEPENDENCIES="$WORK/validator_deps" "$PY" "$BUILD/validate_screening_rounds.py"
REVIEWFLOW_VALIDATION_DEPENDENCIES="$WORK/validator_deps" "$PY" "$BUILD/validate_team_prisma.py"
command -v node >/dev/null 2>&1 || {
  echo "ERROR: node is required to run the JavaScript static validators (install Node.js or add it to PATH)" >&2
  exit 1
}
node "$BUILD/validate_import_review_static.cjs"
node "$BUILD/validate_team_prisma_static.js"
node "$BUILD/validate_evidence_locale_static.cjs"

# Keep dynamic numerical modules and their resources while excluding test packages.
PACKAGED_DATA="$WORK/packaged-data"
"$PY" "$BUILD/stage_packaged_data.py" "$ROOT" "$PACKAGED_DATA"
"$PY" "$BUILD/pandas_collect/numerics_test_exclusions.py" > "$WORK/numerics-test-exclusions.txt"
numerics_exclude_args=()
while IFS= read -r module; do
  [ -z "$module" ] || numerics_exclude_args+=(--exclude-module "$module")
done < "$WORK/numerics-test-exclusions.txt"
# Bash 3.2 (the macOS test host default) treats an empty array as unset under
# nounset; preserve zero arguments while retaining each populated argument.
"$PY" -m PyInstaller \
  --noconfirm --clean --onedir --name ReviewFlow \
  --add-data "$PACKAGED_DATA/custom_backend:custom_backend" \
  --add-data "$PACKAGED_DATA/custom_frontend:custom_frontend" \
  --add-data "$ROOT/VERSION:." \
  --add-data "$PACKAGED_DATA/coscreen/assets:coscreen/assets" \
  --paths "$BUILD/pandas_collect" --additional-hooks-dir "$BUILD/pandas_collect" \
  --hidden-import reviewflow_numerics_collection ${numerics_exclude_args[@]+"${numerics_exclude_args[@]}"} \
  --hidden-import numpy.ma.testutils --hidden-import unittest.mock \
  --hidden-import reviewflow_pandas_collection --exclude-module pandas.tests \
  --hidden-import pandas.plotting._matplotlib --collect-data babel \
  --hidden-import custom_backend.auth_recovery \
  "$BUILD/launcher.py" --distpath "$WORK/dist" --workpath "$WORK/pyinstaller"

# Omit upstream test directories from the frozen AppImage copy.
frozen="$WORK/dist/ReviewFlow"
if [ -d "$frozen/_internal" ]; then
  "$PY" - "$frozen" "$APPDIR/usr/bin" <<'PY'
from pathlib import Path
from shutil import copytree
import sys

source, destination = map(Path, sys.argv[1:])
dependencies = {"pandas", "scipy", "sklearn", "statsmodels"}


def ignore_dependency_tests(directory, names):
    folder = Path(directory)
    parts = folder.relative_to(source).parts
    if len(parts) < 2 or parts[0] != "_internal" or parts[1] not in dependencies:
        return []
    tests = folder / "tests"
    return ["tests"] if "tests" in names and tests.is_dir() and not tests.is_symlink() else []


copytree(source, destination, symlinks=True, dirs_exist_ok=True, ignore=ignore_dependency_tests)
PY
else
  cp -a "$frozen/." "$APPDIR/usr/bin/"
fi
# PyInstaller excludes libxcb.so.1 by default. This AppImage renders PNG
# on systems without X11, where the bundled Cairo still links against it.
runtime="$APPDIR/usr/bin/_internal"
if [ -f "$runtime/libcairo.so.2" ] && [ ! -e "$runtime/libxcb.so.1" ]; then
  xcb="$(ldd "$runtime/libcairo.so.2" | awk '$1 == "libxcb.so.1" && $2 == "=>" { print $3 }')"
  if [ -n "$xcb" ]; then
    if [ ! -f "$xcb" ]; then
      echo "ERROR: bundled Cairo requires libxcb.so.1, but the build host could not resolve it." >&2
      exit 1
    fi
    cp -L "$xcb" "$runtime/libxcb.so.1"
    mkdir -p "$APPDIR/usr/share/doc/libxcb"
    xcb_notice=/usr/share/doc/libxcb1/copyright
    [ -r "$xcb_notice" ] || xcb_notice="$BUILD/libxcb.COPYING"
    cp "$xcb_notice" "$APPDIR/usr/share/doc/libxcb/copyright"
  fi
fi
cp "$ROOT/build/icon_256.png" "$APPDIR/usr/share/icons/hicolor/256x256/apps/reviewflow.png"
cp "$ROOT/build/icon_256.png" "$APPDIR/.DirIcon"
cp "$ROOT/build/icon_256.png" "$APPDIR/reviewflow.png"
cp "$ROOT/LICENSE" "$APPDIR/LICENSE"
cp "$ROOT/THIRD_PARTY_NOTICES.md" "$APPDIR/THIRD_PARTY_NOTICES.md"
cat > "$APPDIR/AppRun" <<'EOF'
#!/usr/bin/env bash
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/bin/ReviewFlow" "$@"
EOF
chmod +x "$APPDIR/AppRun"
cat > "$APPDIR/reviewflow.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=ReviewFlow
Comment=Systematic review and meta-analysis workspace
Exec=AppRun
Icon=reviewflow
Categories=Office;Science;
Terminal=false
EOF
cp "$APPDIR/reviewflow.desktop" "$APPDIR/usr/share/applications/reviewflow.desktop"

# PKG-01 (2.1.6): AppStream metainfo - software centers (GNOME Software, KDE
# Discover) read usr/share/metainfo/<id>.metainfo.xml for an installed
# application's license, project link and summary. The template
# build/reviewflow.metainfo.xml is a REQUIRED build input (ruling 2026-11-14):
# a checkout that lost it fails the build here instead of shipping a payload
# without AppStream metadata. build/tests/test_2_1_6_appstream.py keeps the
# template in step with the reviewflow.desktop entry generated above (id,
# name, summary) and with the real repo facts (LICENSE, README link).
# KNOWN SEQUENCING DEPENDENCY (Task8, resolved): the F1-1/MM9-07 behaviour
# nails (test_r7_dayfix_build_scripts.py, test_r8_fl8_build.py) run this
# script in minimal synthetic checkouts - since Task 8 their fixtures copy
# the template too, so the end-to-end nails pass through this guard.
mkdir -p "$APPDIR/usr/share/metainfo"
if [ ! -f "$BUILD/reviewflow.metainfo.xml" ]; then
  echo "ERROR: build/reviewflow.metainfo.xml is missing - refusing to build a payload without AppStream metadata (restore the template; the end-to-end packaging nail fixtures must copy it - Task8)" >&2
  exit 1
fi
cp "$BUILD/reviewflow.metainfo.xml" "$APPDIR/usr/share/metainfo/reviewflow.metainfo.xml"
# PKG-01: validate the metainfo when appstreamcli exists on the build host.
# It is deliberately NOT a hard build prerequisite (the base runner images and
# minimal local environments do not ship it; release.yml is owned elsewhere).
# Best-effort evidence, never a silent pass: an installed tool whose
# validation FAILS aborts the build via set -e; an absent tool prints the
# limitation loudly. Non-strict validate: style warnings (e.g. a non
# reverse-DNS id hint) do not abort, real errors do.
if command -v appstreamcli >/dev/null 2>&1; then
  appstreamcli validate "$APPDIR/usr/share/metainfo/reviewflow.metainfo.xml"
else
  echo "NOTE: appstreamcli is not installed - AppStream validation is delegated to build/tests/test_2_1_6_appstream.py (structural checks only; no product-level AppStream validation on this host)" >&2
fi

# F1-1: fetch appimagetool from an immutable tagged release - the AppImageKit
# "continuous" channel previously used here is marked obsolete upstream ("DO NOT
# USE") - and verify the exact sha256 (the digest GitHub publishes for this
# release asset) BEFORE executing anything. A mismatch aborts the build via
# set -e before the downloaded file is ever run.
# F1-4/F1-6: APPIMAGE_EXTRACT_AND_RUN=1 makes the Type-2 AppImage extract itself
# instead of dlopen-ing libfuse.so.2,
# so the build also works on hosts/containers without FUSE2.
APPIMAGETOOL="$WORK/appimagetool-${APPIMAGE_ARCH}.AppImage"
curl -fL --retry 3 "$APPIMAGETOOL_URL" -o "$APPIMAGETOOL"
printf '%s  %s\n' "$APPIMAGETOOL_SHA256" "$APPIMAGETOOL" | sha256sum --check --strict -
chmod +x "$APPIMAGETOOL"
# Pin the runtime as well: appimagetool otherwise fetches a moving runtime.
APPIMAGE_RUNTIME="$WORK/runtime-${APPIMAGE_ARCH}"
curl -fL --retry 3 "$APPIMAGE_RUNTIME_URL" -o "$APPIMAGE_RUNTIME"
printf '%s  %s\n' "$APPIMAGE_RUNTIME_SHA256" "$APPIMAGE_RUNTIME" | sha256sum --check --strict -
ARCH="$APPIMAGE_ARCH" APPIMAGE_EXTRACT_AND_RUN=1 "$APPIMAGETOOL" --runtime-file "$APPIMAGE_RUNTIME" "$APPDIR" "$DIST/ReviewFlow-${APPIMAGE_ARCH}.AppImage"
chmod +x "$DIST/ReviewFlow-${APPIMAGE_ARCH}.AppImage"
# F1-5: record the bare artifact name so SHA256SUMS.txt stays portable - the
# previous absolute-path entry could only be re-verified on the build machine
# (renaming/moving $DIST already broke `sha256sum -c`).
( cd "$DIST" && sha256sum "ReviewFlow-${APPIMAGE_ARCH}.AppImage" > SHA256SUMS.txt )
# MM9-07 (cont.): verify the finished payload tree against the checked-out
# sources with the same gate CI runs on the built artifact.
"$PY" "$BUILD/verify_release_payload.py" linux
