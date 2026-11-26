"""Bind coding evidence files to the member database that owns their rows."""

from contextlib import closing
from dataclasses import dataclass
import hashlib
from pathlib import Path, PurePosixPath
import re
import sqlite3

from coscreen import coding_evidence


FEATURE = "coding_images"
MEMBER_RE = re.compile(r"coding-images/[A-Za-z0-9._-]{1,100}/[1-9][0-9]{0,18}\.(?:png|jpg|webp)")
MAX_BYTES = coding_evidence.MAX_UPLOAD_BYTES
_MAX_ROWS_PER_LIBRARY = 20_000


@dataclass(frozen=True)
class ImageSource:
    member: str
    path: Path
    digest: str
    size: int


def _member(slug: str, image_id: int, extension: str) -> str:
    member = f"coding-images/{slug}/{image_id}.{extension}"
    if slug in {".", ".."} or not MEMBER_RE.fullmatch(member):
        raise ValueError("coding_image_binding_invalid")
    return member


def _check_image_table(conn: sqlite3.Connection) -> bool:
    rows = conn.execute(
        "SELECT type, sql FROM sqlite_master WHERE name = 'coding_note_images' COLLATE NOCASE"
    ).fetchall()
    if not rows:
        return False
    definition = (rows[0][1] or "").lstrip()
    if (rows[0][0] != "table" or not definition.upper().startswith("CREATE TABLE ")
            or re.search(r"\bCHECK\s*\(", definition, flags=re.IGNORECASE)):
        raise ValueError("coding_image_table_invalid")
    columns = {row[1].casefold(): row for row in conn.execute("PRAGMA table_xinfo('coding_note_images')")}
    if not {"id", "path", "sha256"} <= columns.keys() or columns["path"][-1] != 0:
        raise ValueError("coding_image_table_invalid")
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='trigger' AND tbl_name='coding_note_images' COLLATE NOCASE"
    ).fetchone():
        raise ValueError("coding_image_table_invalid")
    return True


def _read_rows(database: Path) -> list[tuple[int, str, str]]:
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.execute("PRAGMA trusted_schema=OFF")
        if not _check_image_table(conn):
            return []
        rows = conn.execute(
            "SELECT id, path, sha256 FROM coding_note_images ORDER BY id LIMIT ?",
            (_MAX_ROWS_PER_LIBRARY + 1,),
        ).fetchall()
    if len(rows) > _MAX_ROWS_PER_LIBRARY:
        raise ValueError("too_many_coding_images")
    seen: set[int] = set()
    for image_id, path, digest in rows:
        if (type(image_id) is not int or image_id < 1 or image_id in seen
                or not isinstance(path, str) or not isinstance(digest, str)):
            raise ValueError("coding_image_binding_invalid")
        seen.add(image_id)
    return rows


def rebind_image_paths(database: Path, paths: list[tuple[str, int]]) -> None:
    if not paths:
        return
    with closing(sqlite3.connect(database)) as conn, conn:
        conn.execute("PRAGMA trusted_schema=OFF")
        conn.execute("PRAGMA secure_delete=ON")
        if not _check_image_table(conn):
            raise ValueError("coding_image_binding_invalid")
        changed = conn.executemany("UPDATE coding_note_images SET path=? WHERE id=?", paths)
        if changed.rowcount != len(paths):
            raise ValueError("coding_image_binding_invalid")


def collect_images(snapshot: Path, live_db: Path) -> tuple[list[ImageSource], int]:
    """Make the exported snapshot refer to package members instead of local paths."""
    rows = _read_rows(snapshot)
    if not rows:
        return [], 0
    task_root = live_db.parent.resolve()
    allowed = {coding_evidence.assets_dir(live_db), task_root / "coding_assets"}
    paths: list[tuple[str, int]] = []
    sources: list[ImageSource] = []
    missing = 0
    for image_id, path, digest in rows:
        image = Path(path).absolute()
        # Check the stored parent lexically before touching it, even on Windows
        # where resolving an external UNC path can perform network I/O.
        if not path or image.parent not in allowed or image.is_symlink():
            missing += 1
            paths.append(("", image_id))
            continue
        resolved = image.resolve()
        if resolved.parent != image.parent:
            raise ValueError("coding_image_path_invalid")
        try:
            with resolved.open("rb") as source:
                data = source.read(MAX_BYTES + 1)
        except FileNotFoundError:
            missing += 1
            paths.append(("", image_id))
            continue
        try:
            ext = coding_evidence.validate_image(data)
        except ValueError as exc:
            raise ValueError("coding_image_content_invalid") from exc
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("coding_image_checksum_mismatch")
        member = _member(live_db.stem, image_id, ext)
        sources.append(ImageSource(member, resolved, digest, len(data)))
        paths.append((member, image_id))
    rebind_image_paths(snapshot, paths)
    return sources, missing


def image_bindings(database: Path, source_slug: str, expected: dict) -> tuple[list[tuple[int, str]], int]:
    """Check that every live reference belongs to this library and its ZIP member."""
    bindings: list[tuple[int, str]] = []
    missing = 0
    for image_id, member, digest in _read_rows(database):
        if not member:
            missing += 1
            continue
        ext = PurePosixPath(member).suffix.lstrip(".")
        declared = expected.get(member)
        if (member != _member(source_slug, image_id, ext) or not declared
                or declared["sha256"] != digest or declared["size"] > MAX_BYTES):
            raise ValueError("coding_image_binding_invalid")
        bindings.append((image_id, member))
    return bindings, missing


def validate_member_content(data: bytes, member: str) -> None:
    try:
        extension = coding_evidence.validate_image(data)
    except ValueError as exc:
        raise ValueError("coding_image_content_invalid") from exc
    if PurePosixPath(member).suffix != "." + extension:
        raise ValueError("coding_image_content_invalid")
