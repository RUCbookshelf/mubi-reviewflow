"""确定性 ZIP 打包器（复算包专用，独立于 ``audit_response``）。

为什么不复用既有导出：``custom_backend/analysis_audit_report.py`` 的
``audit_response`` 是全仓 CRITICAL 符号（34 个直接调用方、12 条执行流程），
且在内存里一次性构建无上限的字节流。复算包需要**字节稳定**与**自带字节
上限**，两者都必须独立实现。

字节稳定性来自三处固定：

- 条目按路径字典序写入；
- ``ZipInfo.date_time`` 固定为 1980-01-01（ZIP 纪元）；
- ``compress_type=ZIP_STORED``——不做 deflate，避免不同 zlib 版本改变字节。

同输入 → 同字节；唯一会变的只有调用方放进文件内容里的 ``generated_at``。
"""

from __future__ import annotations

import hashlib
import io
import zipfile

__all__ = ["MAX_BUNDLE_BYTES", "BundleTooLarge", "build_bundle", "bundle_sha256"]

#: 单包字节上限（8 MiB）。超过即拒绝，不做截断。
MAX_BUNDLE_BYTES = 8 * 1024 * 1024

#: ZIP 纪元（``ZipInfo`` 能表示的最早时间）。
_FIXED_DATE = (1980, 1, 1, 0, 0, 0)
#: 文件权限位：仅属主可读写（0600）。
_EXTERNAL_ATTR = 0o600 << 16


class BundleTooLarge(ValueError):
    """打包后的字节数超过上限。"""

    def __init__(self, total_bytes: int, limit_bytes: int) -> None:
        super().__init__(
            f"reproduction bundle is {total_bytes} bytes, above the {limit_bytes}-byte limit")
        self.total_bytes = total_bytes
        self.limit_bytes = limit_bytes


def build_bundle(files: dict[str, bytes], *, limit_bytes: int = MAX_BUNDLE_BYTES) -> bytes:
    """把内存文件字典打成确定性 ZIP 字节串。

    ``files`` 的键是包内相对路径（调用方负责只使用常量文件名）；值是该文件
    的完整字节。超限抛 :class:`BundleTooLarge`，不做静默截断。
    """
    if not files:
        raise ValueError("a reproduction bundle needs at least one file")
    for path, payload in files.items():
        if not isinstance(path, str) or not path or path != path.strip():
            raise ValueError("bundle entry paths must be non-empty strings")
        normalized = path.replace("\\", "/")
        if (path.startswith(("/", "\\")) or ".." in normalized.split("/")
                or ":" in path):
            # ``:`` 同时拦住 Windows 驱动器号（``C:/x``）与 NTFS 数据流
            # （``README.md:x``）；文件名在当前代码里全是常量，这条守卫是纵深防御。
            raise ValueError(f"bundle entry path escapes the archive root: {path!r}")
        if not isinstance(payload, (bytes, bytearray)):
            raise TypeError(f"bundle entry {path!r} must hold bytes")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED,
                         allowZip64=False) as archive:
        for path in sorted(files):
            info = zipfile.ZipInfo(filename=path, date_time=_FIXED_DATE)
            info.compress_type = zipfile.ZIP_STORED
            info.external_attr = _EXTERNAL_ATTR
            info.create_system = 0  # MS-DOS 属性，避免平台差异写进条目头
            archive.writestr(info, bytes(files[path]))
    payload = buffer.getvalue()
    if len(payload) > limit_bytes:
        raise BundleTooLarge(len(payload), limit_bytes)
    return payload


def bundle_sha256(payload: bytes) -> str:
    """最终 ZIP 字节的摘要（写进响应头，不写进包内）。"""
    return hashlib.sha256(payload).hexdigest()
