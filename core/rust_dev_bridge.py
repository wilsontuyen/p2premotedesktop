"""
ctypes bridge to erd_rs.dll (Rust native helpers for the video path).

Tier 1: binary-delta encode/decode for the dirty-region optimization,
replacing the pure-Python RLE loop in core/host.py (sender) and
core/viewer.py (receiver).

DLL lookup order (frozen .exe):
  1. <exe_dir>/erd_rs_x64.dll   (Python 64-bit on x64 machine)
  2. <exe_dir>/erd_rs_x86.dll   (Python 32-bit on x86 machine)
  3. <exe_dir>/erd_rs.dll       (fallback, any)

DLL lookup order (source / not frozen):
  1. rust.dev/target/<matching arch>/release/erd_rs.dll
  2. rust.dev/target/<other arch>/release/erd_rs.dll
  3. rust.dev/target/release/erd_rs.dll

Build (run from repo root):
    cd rust.dev && cargo build --release --target i686-pc-windows-msvc
    cd rust.dev && cargo build --release --target x86_64-pc-windows-msvc
"""

from __future__ import annotations

import ctypes
import os
import struct
import sys
from typing import Optional, Tuple

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_RUST_DEV = os.path.join(_REPO_ROOT, "rust.dev")

# Tên DLL theo kiến trúc (dùng khi đóng gói vào app.dist).
RUST_DLL_X86 = "erd_rs_x86.dll"   # 32-bit
RUST_DLL_X64 = "erd_rs_x64.dll"   # 64-bit
RUST_DLL_ANY = "erd_rs.dll"       # fallback (any)

# Kiến trúc của Python đang chạy.
_IS_64BIT = struct.calcsize("P") * 8 == 64
_RUNNING_ARCH_NAME = "x64" if _IS_64BIT else "x86"
_OTHER_ARCH_NAME = "x86" if _IS_64BIT else "x64"

# ---- Nếu đóng gói bằng Nuitka/PyInstaller, DLL nằm cùng cấp với .exe ----
if getattr(sys, "frozen", False):
    _frozen_dir = os.path.dirname(sys.executable)
    _DLL_CANDIDATES = [
        os.path.join(_frozen_dir, RUST_DLL_X64 if _IS_64BIT else RUST_DLL_X86),
        os.path.join(_frozen_dir, RUST_DLL_X86 if _IS_64BIT else RUST_DLL_X64),
        os.path.join(_frozen_dir, RUST_DLL_ANY),
    ]
else:
    # ---- Chạy từ mã nguồn: tìm trong rust.dev/target/ ----
    _target_dir_x64 = os.path.join(_RUST_DEV, "target", "x86_64-pc-windows-msvc", "release", RUST_DLL_X64)
    _target_dir_x86 = os.path.join(_RUST_DEV, "target", "i686-pc-windows-msvc", "release", RUST_DLL_X86)
    _target_dir_any = os.path.join(_RUST_DEV, "target", "release", RUST_DLL_ANY)
    if _IS_64BIT:
        _DLL_CANDIDATES = [_target_dir_x64, _target_dir_x86, _target_dir_any]
    else:
        _DLL_CANDIDATES = [_target_dir_x86, _target_dir_x64, _target_dir_any]


def _find_dll() -> Optional[str]:
    for path in _DLL_CANDIDATES:
        if os.path.exists(path):
            return path
    return None


class ErdBridge:
    """Thin ctypes wrapper around erd_rs.dll."""

    def __init__(self) -> None:
        self.dll: Optional[ctypes.CDLL] = None
        self._loaded = False
        self._load_error: Optional[str] = None

    def load(self) -> bool:
        if self._loaded:
            return self.dll is not None
        self._loaded = True
        dll_path = _find_dll()
        if dll_path is None:
            self._load_error = (
                "erd_rs DLL not found. Build it with: cd rust.dev && "
                "cargo build --release --target i686-pc-windows-msvc && "
                "cargo build --release --target x86_64-pc-windows-msvc"
            )
            return False
        try:
            self.dll = ctypes.CDLL(dll_path)
        except Exception as exc:  # noqa: BLE001
            self._load_error = f"failed to load {dll_path}: {exc}"
            self.dll = None
            return False

        erd = self.dll

        # erd_encode_delta(curr, prev, len, w, h, stride, out, out_cap, out_len) -> i32
        erd.erd_encode_delta.restype = ctypes.c_int
        erd.erd_encode_delta.argtypes = [
            ctypes.POINTER(ctypes.c_uint8),
            ctypes.POINTER(ctypes.c_uint8),
            ctypes.c_uint32,
            ctypes.c_int32,
            ctypes.c_int32,
            ctypes.c_int32,
            ctypes.POINTER(ctypes.c_uint8),
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
        ]

        # erd_decode_delta(delta, delta_len, out, out_w, out_h, out_cap) -> i32
        erd.erd_decode_delta.restype = ctypes.c_int
        erd.erd_decode_delta.argtypes = [
            ctypes.POINTER(ctypes.c_uint8),
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint8),
            ctypes.c_int32,
            ctypes.c_int32,
            ctypes.c_uint32,
        ]

        # erd_changed_ratio(curr, prev, len) -> f32
        erd.erd_changed_ratio.restype = ctypes.c_float
        erd.erd_changed_ratio.argtypes = [
            ctypes.POINTER(ctypes.c_uint8),
            ctypes.POINTER(ctypes.c_uint8),
            ctypes.c_uint32,
        ]

        # erd_version(out, cap) -> i32
        erd.erd_version.restype = ctypes.c_int
        erd.erd_version.argtypes = [ctypes.POINTER(ctypes.c_uint8), ctypes.c_uint32]

        return True

    @property
    def available(self) -> bool:
        return self.dll is not None

    def version(self) -> Optional[str]:
        if not self.available:
            return None
        buf = (ctypes.c_uint8 * 64)()
        n = self.dll.erd_version(buf, len(buf))
        if n <= 0:
            return None
        return bytes(buf[:n]).decode("ascii", errors="replace")

    # ------------------------------------------------------------------
    # Binary delta encode
    # ------------------------------------------------------------------
    def encode_delta(
        self,
        curr: bytes,
        prev: bytes,
        width: int,
        height: int,
        stride: Optional[int] = None,
    ) -> Optional[bytes]:
        """
        Encode a binary delta between two BGR frames.

        Parameters
        ----------
        curr, prev : bytes
            BGR pixel buffers, at least width*height*3 bytes each.
        width, height : int
            Frame dimensions in pixels.
        stride : int, optional
            Row stride in bytes. Defaults to width*3.

        Returns
        -------
        bytes or None
            Delta packet: [x:u32 BE][y:u32 BE][w:u32 BE][h:u32 BE][rle][pixels].
            Returns b"" (empty) if frames are identical, or None on error.
        """
        if not self.available:
            return None
        if len(curr) < width * height * 3 or len(prev) < width * height * 3:
            return None

        cap = max(1 << 20, len(curr) + 4096)  # generous upper bound
        out = (ctypes.c_uint8 * cap)()
        out_len = ctypes.c_uint32(0)

        curr_arr = (ctypes.c_uint8 * len(curr))(*curr)
        prev_arr = (ctypes.c_uint8 * len(prev))(*prev)

        rc = self.dll.erd_encode_delta(
            curr_arr,
            prev_arr,
            len(curr),
            width,
            height,
            stride if stride and stride > 0 else 0,
            out,
            cap,
            ctypes.byref(out_len),
        )
        if rc != 0:
            return None
        if out_len.value == 0:
            return b""
        return bytes(out[: out_len.value])

    # ------------------------------------------------------------------
    # Binary delta decode
    # ------------------------------------------------------------------
    def decode_delta(
        self,
        delta: bytes,
        prev_full: bytes,
        width: int,
        height: int,
    ) -> Optional[bytes]:
        """
        Decode a delta packet produced by encode_delta() into a full frame.

        Parameters
        ----------
        delta : bytes
            Delta packet from encode_delta().
        prev_full : bytes
            Previous full frame (BGR, width*height*3 bytes) to overlay onto.
        width, height : int
            Frame dimensions in pixels.

        Returns
        -------
        bytes or None
            New full frame (BGR, width*height*3 bytes), or None on error.
        """
        if not self.available:
            return None
        if len(delta) < 16:
            return None
        if len(prev_full) < width * height * 3:
            return None

        out_cap = width * height * 3
        out = (ctypes.c_uint8 * out_cap)(*prev_full)

        delta_arr = (ctypes.c_uint8 * len(delta))(*delta)

        rc = self.dll.erd_decode_delta(
            delta_arr,
            len(delta),
            out,
            width,
            height,
            out_cap,
        )
        if rc < 0:
            return None
        return bytes(out)

    # ------------------------------------------------------------------
    # Base64 encode / decode (file transfer chunks)
    # ------------------------------------------------------------------
    def base64_encode(self, data: bytes) -> Optional[str]:
        """
        Base64-encode raw bytes (RFC 4648, with '=' padding).
        Returns the ASCII string, or None on error.
        """
        if not self.available:
            return None
        cap = ((len(data) + 2) // 3) * 4 + 1
        out = (ctypes.c_uint8 * cap)()
        out_len = ctypes.c_uint32(0)
        data_arr = (ctypes.c_uint8 * len(data))(*data)

        rc = self.dll.erd_base64_encode(
            data_arr,
            len(data),
            out,
            cap,
            ctypes.byref(out_len),
        )
        if rc != 0:
            return None
        return bytes(out[: out_len.value]).decode("ascii")

    def base64_decode(self, b64: str) -> Optional[bytes]:
        """
        Base64-decode an ASCII string back to raw bytes.
        Returns the decoded bytes, or None on error.
        """
        if not self.available:
            return None
        data = b64.encode("ascii")
        cap = (len(data) // 4) * 3 + 4
        out = (ctypes.c_uint8 * cap)()
        out_len = ctypes.c_uint32(0)
        data_arr = (ctypes.c_uint8 * len(data))(*data)

        rc = self.dll.erd_base64_decode(
            data_arr,
            len(data),
            out,
            cap,
            ctypes.byref(out_len),
        )
        if rc != 0:
            return None
        return bytes(out[: out_len.value])

    # ------------------------------------------------------------------
    # Changed pixel ratio
    # ------------------------------------------------------------------
    def changed_ratio(self, curr: bytes, prev: bytes) -> Optional[float]:
        """Ratio of changed pixels between two BGR buffers (0.0–1.0)."""
        if not self.available:
            return None
        n = min(len(curr), len(prev))
        if n == 0:
            return None
        curr_arr = (ctypes.c_uint8 * n)(*curr[:n])
        prev_arr = (ctypes.c_uint8 * n)(*prev[:n])
        return float(self.dll.erd_changed_ratio(curr_arr, prev_arr, n))


# Singleton instance for convenient import.
bridge = ErdBridge()


def init() -> bool:
    """Load the DLL. Returns True on success."""
    return bridge.load()


# ----------------------------------------------------------------------
# Header helpers (parse delta packet without Rust)
# ----------------------------------------------------------------------
def parse_delta_header(delta: bytes) -> Optional[Tuple[int, int, int, int]]:
    """Return (x, y, w, h) from a delta packet header, or None if too short."""
    if len(delta) < 16:
        return None
    x = struct.unpack(">I", delta[0:4])[0]
    y = struct.unpack(">I", delta[4:8])[0]
    w = struct.unpack(">I", delta[8:12])[0]
    h = struct.unpack(">I", delta[12:16])[0]
    return (x, y, w, h)
