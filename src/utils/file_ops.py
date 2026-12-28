from __future__ import annotations

import ctypes
import logging
import os
from ctypes import wintypes
from pathlib import Path

logger = logging.getLogger("yt_music.file_ops")

# Windows Shell SHFileOperationW constants
_FO_DELETE = 0x0003
_FOF_SILENT = 0x0004
_FOF_NOCONFIRMATION = 0x0010
_FOF_ALLOWUNDO = 0x0040
_FOF_NOERRORUI = 0x0400


class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("wFunc", wintypes.UINT),
        ("pFrom", ctypes.c_void_p),
        ("pTo", ctypes.c_void_p),
        ("fFlags", wintypes.WORD),
        ("fAnyOperationsAborted", wintypes.BOOL),
        ("hNameMappings", wintypes.LPVOID),
        ("lpszProgressTitle", wintypes.LPCWSTR),
    ]


def send_to_recycle_bin(target: Path | str) -> None:
    """Move a file or folder to the Windows Recycle Bin using native SHFileOperationW."""
    path = Path(target).resolve()
    if not path.exists():
        return

    if os.name != "nt":
        raise OSError("Chức năng chuyển vào Thùng rác hiện chỉ hỗ trợ trên Windows.")

    # SHFileOperationW requires a double-null-terminated UTF-16 buffer.
    raw = f"{path}\0\0"
    from_buf = ctypes.create_unicode_buffer(raw, len(raw))
    op = _SHFILEOPSTRUCTW()
    op.hwnd = None
    op.wFunc = _FO_DELETE
    op.pFrom = ctypes.cast(from_buf, ctypes.c_void_p)
    op.pTo = None
    op.fFlags = _FOF_ALLOWUNDO | _FOF_NOCONFIRMATION | _FOF_SILENT | _FOF_NOERRORUI
    op.fAnyOperationsAborted = False
    op.hNameMappings = None
    op.lpszProgressTitle = None

    shell32 = ctypes.windll.shell32
    result = shell32.SHFileOperationW(ctypes.byref(op))
    if result != 0:
        raise OSError(result, f"Không thể chuyển file vào Thùng rác (mã lỗi {result}): {path.name}")
    if op.fAnyOperationsAborted:
        raise OSError(f"Thao tác chuyển vào Thùng rác đã bị hủy: {path.name}")
    logger.info("Moved to Recycle Bin: %s", path)
