"""生成用于验证全流程的测试文件（含各类边界情况）。

用法：
    python make_samples.py D:\\FileOrganizerTest
"""

from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes
from datetime import datetime, timezone
from pathlib import Path


def set_creation_time(path: Path, dt: datetime) -> None:
    """设置 Windows 文件创建时间；os.utime 只能改访问/修改时间。"""
    if os.name != "nt":
        os.utime(path, (dt.timestamp(), dt.timestamp()))
        return

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    kernel32.SetFileTime.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME), ctypes.POINTER(wintypes.FILETIME),
    ]
    handle = kernel32.CreateFileW(str(path), 0x40000000, 0, None, 3, 0x80, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        epoch = datetime(1601, 1, 1, tzinfo=timezone.utc)
        utc_dt = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        microseconds = int((utc_dt.astimezone(timezone.utc) - epoch).total_seconds() * 10_000_000)
        if microseconds < 0:
            raise ValueError("Windows 文件创建时间不能早于 1601-01-01 UTC")
        filetime = wintypes.FILETIME(microseconds & 0xFFFFFFFF, microseconds >> 32)
        if not kernel32.SetFileTime(handle, ctypes.byref(filetime), None, None):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel32.CloseHandle(handle)


SAMPLE_CASES = [
    ("photo_01.jpg", datetime(2025, 6, 12, 10, 0), b"JPEG" * 64),
    ("IMG_20250612.JPG", datetime(2025, 6, 20, 9, 0), b"JPEG" * 32),
    ("video_01.mp4", datetime(2025, 7, 3, 15, 0), b"MP4" * 128),
    ("合同.pdf", datetime(2024, 11, 5, 11, 0), b"%PDF" * 40),
    ("归档.tar.gz", datetime(2025, 6, 30, 8, 0), b"GZ" * 50),
    ("README", datetime(2023, 2, 1, 14, 0), b"readme"),
    ("notes.txt", datetime(1970, 1, 1, 0, 0, tzinfo=timezone.utc), b"legacy"),
    ("素材.con", datetime(2025, 7, 2, 16, 0), b"reserved-name-case"),
]


def make_samples(root: Path) -> Path:
    """在 root 下生成测试样本，并返回 root。"""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    for name, dt, data in SAMPLE_CASES:
        path = root / name
        path.write_bytes(data)
        set_creation_time(path, dt)

    # 同名目录 + 同名文件冲突样例：既有 jpg/ 内已有 photo_01.jpg
    conflict_dir = root / "jpg"
    conflict_dir.mkdir(exist_ok=True)
    (conflict_dir / "photo_01.jpg").write_bytes(b"EXISTING" * 16)
    (conflict_dir / "existing.jpg").write_bytes(b"KEEP" * 8)
    return root


def main() -> None:
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(r"D:\FileOrganizerTest")
    root = make_samples(target)
    print(f"已生成 {len(SAMPLE_CASES)} 个顶层测试文件及同名目录冲突样例：{root}")


if __name__ == "__main__":
    main()
