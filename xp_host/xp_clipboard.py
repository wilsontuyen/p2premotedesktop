# -*- coding: utf-8 -*-
"""
xp_host/xp_clipboard.py
Đồng bộ Clipboard Văn bản & Copy-Paste File 2 chiều (Win 10/11 Client <-> Windows XP Host)
tương thích 100% giao thức gói tin của os_utils/windows_clipboard.py nhưng thiết kế riêng cho nhân XP:

1. Lắng nghe Clipboard bằng SetClipboardViewer (WM_DRAWCLIPBOARD / WM_CHANGECBCHAIN)
   tự động bám theo chuyển đổi Desktop (Winlogon <-> Default) trên XP Interactive Service.
2. KHÔNG dùng Delayed Rendering SetClipboardData(CF_HDROP, NULL) vì giữ khóa Clipboard chờ mạng
   trên XP sẽ làm treo cứng toàn bộ Taskbar & Desktop của explorer.exe.
   Thay vào đó, khi nhận files_copied_meta từ Client:
     - Tạo file mồi 0 byte tên ngắn (~erd_paste_<id>.tmp) trong thư mục chung cấp quyền Everyone
       (Data\\Transfers\\_xp_offer_stub) và đặt CF_HDROP thật qua OpenClipboard(0) để nút 'Paste'
       chuột phải trên Explorer XP sáng lên ngay lập tức mà không bao giờ khóa Explorer.
     - Kết hợp 3 tầng bắt sự kiện Paste chính xác 100%:
       + Tầng 1 (ReadDirectoryChangesW kernel trap trên mọi ổ đĩa): ngay khi explorer.exe chép file mồi
         ~erd_paste_<id>.tmp vào bất kỳ thư mục nào (kể cả khi ẩn thanh địa chỉ, ẩn đường dẫn tiêu đề,
         hoặc click chuột phải trực tiếp lên biểu tượng thư mục con chọn Paste), bắt được ngay đường dẫn
         thư mục đích chính xác tuyệt đối trong vài mili-giây, xóa sạch file mồi và tải file thật về!
       + Tầng 2 (Hook trực tiếp luồng phím/chuột từ xa từ xp_host_engine): bắt 100% Ctrl+V, Shift+Insert
         và cú click trái vào mục Paste trên menu #32768 mà không bao giờ hụt nhịp polling 30ms.
       + Tầng 3 (Dò đường dẫn Explorer XP nâng cao): dùng token thật của explorer.exe (CreateToolhelp32Snapshot
         + OpenProcessToken + SHGetFolderPathW) để luôn lấy đúng Desktop / My Documents của người dùng đang
         đăng nhập kể cả khi chạy dưới quyền NT AUTHORITY\\SYSTEM.
"""

import base64
import ctypes
from ctypes import wintypes
import json
import os
import queue
import shutil
import sys
import tempfile
import threading
import time

from .xp_capture import attach_thread_to_active_desktop, get_input_desktop_name
from .xp_config import get_data_dir, xp_log
from .xp_socket import is_lan_socket, send_msg, socket_passwords, tune_socket_for_xp_lan

CLIPBOARD_PKT_TYPES = (
    "batch_start", "file_start", "file_chunk", "file_end", "batch_end",
    "files_copied_meta", "request_files", "cancel_transfer", "cancel_ack",
    "clipboard_text", "clipboard_image", "clear_clipboard",
    "resume_query", "resume_state",
    "paste_conflict_query", "paste_conflict_reply",
    "upload_progress_ack",
)

CF_TEXT = 1
CF_UNICODETEXT = 13
CF_HDROP = 15
GHND = 0x0042

WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_QUIT = 0x0012
WM_DRAWCLIPBOARD = 0x0308
WM_CHANGECBCHAIN = 0x030D
WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E
MN_GETHMENU = 0x01E1

CSIDL_PERSONAL = 0x0005          # My Documents
CSIDL_MYMUSIC = 0x000D           # My Music
CSIDL_DESKTOPDIRECTORY = 0x0010  # User Desktop
CSIDL_MYPICTURES = 0x0027        # My Pictures
CSIDL_PROFILE = 0x0028           # User Profile (C:\Documents and Settings\<User>)
CSIDL_COMMON_DESKTOPDIRECTORY = 0x0019
CSIDL_COMMON_DOCUMENTS = 0x002E  # Shared Documents on XP

SHCNE_CREATE = 0x00000002
SHCNE_DELETE = 0x00000004
SHCNE_MKDIR = 0x00000008
SHCNE_UPDATEDIR = 0x00001000
SHCNF_PATHW = 0x0005
SHCNF_FLUSH = 0x1000
SHCNF_FLUSHNOWAIT = 0x2000

TH32CS_SNAPPROCESS = 0x00000002
PROCESS_QUERY_INFORMATION = 0x0400
TOKEN_QUERY = 0x0008
TOKEN_DUPLICATE = 0x0002
DACL_SECURITY_INFORMATION = 0x00000004
SDDL_REVISION_1 = 1

FILE_LIST_DIRECTORY = 0x0001
FILE_SHARE_ALL = 0x0001 | 0x0002 | 0x0004
OPEN_EXISTING = 3
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
FILE_FLAG_OVERLAPPED = 0x40000000
FILE_NOTIFY_CHANGE_FILE_NAME = 0x00000001
FILE_ACTION_ADDED = 0x00000001
FILE_ACTION_RENAMED_NEW_NAME = 0x00000005

STUB_PREFIX = "~erd_paste_"
LEGACY_STUB_PREFIX = ".erd_fetching_"
STUB_SUFFIX = ".tmp"


class DROPFILES(ctypes.Structure):
    _fields_ = [
        ("pFiles", wintypes.DWORD),
        ("pt", wintypes.POINT),
        ("fNC", wintypes.BOOL),
        ("fWide", wintypes.BOOL),
    ]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


class OVERLAPPED(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_void_p),
        ("InternalHigh", ctypes.c_void_p),
        ("Offset", wintypes.DWORD),
        ("OffsetHigh", wintypes.DWORD),
        ("hEvent", wintypes.HANDLE),
    ]


WPARAM_T = ctypes.c_size_t
LPARAM_T = ctypes.c_ssize_t
LRESULT_T = ctypes.c_ssize_t

if sys.platform == "win32":
    WNDPROCTYPE = ctypes.WINFUNCTYPE(LRESULT_T, wintypes.HWND, wintypes.UINT, WPARAM_T, LPARAM_T)

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT),
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROCTYPE),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
            ("hIconSm", wintypes.HICON),
        ]

    _k32 = ctypes.WinDLL("kernel32.dll")
    _u32 = ctypes.WinDLL("user32.dll")
    _s32 = ctypes.WinDLL("shell32.dll")
    _adv32 = ctypes.WinDLL("advapi32.dll")

    # kernel32 signatures
    _k32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    _k32.GlobalAlloc.restype = wintypes.HGLOBAL
    _k32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    _k32.GlobalLock.restype = ctypes.c_void_p
    _k32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    _k32.GlobalUnlock.restype = wintypes.BOOL
    _k32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    _k32.GlobalFree.restype = wintypes.HGLOBAL
    _k32.LocalFree.argtypes = [ctypes.c_void_p]
    _k32.LocalFree.restype = ctypes.c_void_p
    _k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    _k32.GetModuleHandleW.restype = wintypes.HMODULE
    _k32.SetFileAttributesW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
    _k32.SetFileAttributesW.restype = wintypes.BOOL
    _k32.GetFileAttributesW.argtypes = [wintypes.LPCWSTR]
    _k32.GetFileAttributesW.restype = wintypes.DWORD
    _k32.GetLogicalDrives.argtypes = []
    _k32.GetLogicalDrives.restype = wintypes.DWORD
    _k32.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
    _k32.GetDriveTypeW.restype = wintypes.UINT
    _k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    _k32.Process32FirstW.restype = wintypes.BOOL
    _k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    _k32.Process32NextW.restype = wintypes.BOOL
    _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.CloseHandle.restype = wintypes.BOOL
    _k32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    _k32.CreateFileW.restype = wintypes.HANDLE
    _k32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    _k32.CreateEventW.restype = wintypes.HANDLE
    _k32.ResetEvent.argtypes = [wintypes.HANDLE]
    _k32.ResetEvent.restype = wintypes.BOOL
    _k32.SetEvent.argtypes = [wintypes.HANDLE]
    _k32.SetEvent.restype = wintypes.BOOL
    _k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _k32.WaitForSingleObject.restype = wintypes.DWORD
    _k32.ReadDirectoryChangesW.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, wintypes.BOOL,
        wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(OVERLAPPED), ctypes.c_void_p,
    ]
    _k32.ReadDirectoryChangesW.restype = wintypes.BOOL
    _k32.GetOverlappedResult.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(OVERLAPPED), ctypes.POINTER(wintypes.DWORD), wintypes.BOOL,
    ]
    _k32.GetOverlappedResult.restype = wintypes.BOOL
    _k32.CancelIo.argtypes = [wintypes.HANDLE]
    _k32.CancelIo.restype = wintypes.BOOL

    # advapi32 signatures (100% có sẵn từ Windows 2000 / XP RTM)
    _adv32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    _adv32.OpenProcessToken.restype = wintypes.BOOL
    _adv32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.ULONG),
    ]
    _adv32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
    _adv32.SetFileSecurityW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
    _adv32.SetFileSecurityW.restype = wintypes.BOOL

    # user32 signatures
    _u32.OpenClipboard.argtypes = [wintypes.HWND]
    _u32.OpenClipboard.restype = wintypes.BOOL
    _u32.CloseClipboard.argtypes = []
    _u32.CloseClipboard.restype = wintypes.BOOL
    _u32.EmptyClipboard.argtypes = []
    _u32.EmptyClipboard.restype = wintypes.BOOL
    _u32.GetClipboardData.argtypes = [wintypes.UINT]
    _u32.GetClipboardData.restype = wintypes.HANDLE
    _u32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    _u32.SetClipboardData.restype = wintypes.HANDLE
    _u32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    _u32.IsClipboardFormatAvailable.restype = wintypes.BOOL
    _u32.GetClipboardSequenceNumber.argtypes = []
    _u32.GetClipboardSequenceNumber.restype = wintypes.DWORD
    _u32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
    _u32.RegisterClipboardFormatW.restype = wintypes.UINT
    _u32.SetClipboardViewer.argtypes = [wintypes.HWND]
    _u32.SetClipboardViewer.restype = wintypes.HWND
    _u32.ChangeClipboardChain.argtypes = [wintypes.HWND, wintypes.HWND]
    _u32.ChangeClipboardChain.restype = wintypes.BOOL
    _u32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM_T, LPARAM_T]
    _u32.DefWindowProcW.restype = LRESULT_T
    _u32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM_T, LPARAM_T]
    _u32.SendMessageW.restype = LRESULT_T
    _u32.SendMessageTimeoutW.argtypes = [
        wintypes.HWND, wintypes.UINT, WPARAM_T, LPARAM_T,
        wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t),
    ]
    _u32.SendMessageTimeoutW.restype = LRESULT_T
    _u32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM_T, LPARAM_T]
    _u32.PostMessageW.restype = wintypes.BOOL
    _u32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
    _u32.RegisterClassExW.restype = wintypes.ATOM
    _u32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p,
    ]
    _u32.CreateWindowExW.restype = wintypes.HWND
    _u32.DestroyWindow.argtypes = [wintypes.HWND]
    _u32.DestroyWindow.restype = wintypes.BOOL
    _u32.PeekMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT,
    ]
    _u32.PeekMessageW.restype = wintypes.BOOL
    _u32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _u32.TranslateMessage.restype = wintypes.BOOL
    _u32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _u32.DispatchMessageW.restype = LRESULT_T
    _u32.GetForegroundWindow.argtypes = []
    _u32.GetForegroundWindow.restype = wintypes.HWND
    _u32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    _u32.GetAncestor.restype = wintypes.HWND
    _u32.GetParent.argtypes = [wintypes.HWND]
    _u32.GetParent.restype = wintypes.HWND
    _u32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    _u32.FindWindowW.restype = wintypes.HWND
    _u32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
    _u32.FindWindowExW.restype = wintypes.HWND
    _u32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _u32.GetClassNameW.restype = ctypes.c_int
    _u32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _u32.GetWindowTextW.restype = ctypes.c_int
    _u32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    _u32.GetCursorPos.restype = wintypes.BOOL
    _u32.WindowFromPoint.argtypes = [wintypes.POINT]
    _u32.WindowFromPoint.restype = wintypes.HWND
    _u32.MenuItemFromPoint.argtypes = [wintypes.HWND, wintypes.HMENU, wintypes.POINT]
    _u32.MenuItemFromPoint.restype = ctypes.c_int
    _u32.GetMenuStringW.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.LPWSTR, ctypes.c_int, wintypes.UINT]
    _u32.GetMenuStringW.restype = ctypes.c_int
    _u32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    _u32.GetAsyncKeyState.restype = ctypes.c_short
    _u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _u32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _u32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.c_void_p]
    _u32.GetGUIThreadInfo.restype = wintypes.BOOL

    # shell32 signatures
    _s32.DragQueryFileW.argtypes = [ctypes.c_void_p, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
    _s32.DragQueryFileW.restype = wintypes.UINT
    _s32.SHGetFolderPathW.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR]
    _s32.SHGetFolderPathW.restype = ctypes.c_long
    _s32.SHChangeNotify.argtypes = [ctypes.c_long, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p]
    _s32.SHChangeNotify.restype = None
else:  # pragma: no cover
    _k32 = _u32 = _s32 = _adv32 = None


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND),
        ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND),
        ("hwndCaret", wintypes.HWND),
        ("rcCaret", wintypes.RECT),
    ]


def grant_xp_everyone_access(path):
    """
    Cấp quyền Everyone Full Control (D:(A;OICI;GA;;;WD)) bằng Win32 advapi32 thuần.
    Đảm bảo file mồi & file tải về do XP Service (SYSTEM) tạo ra luôn cho phép tài khoản
    User / explorer.exe trên Windows XP đọc, copy, mở, sửa và xóa bình thường.
    """
    if not _adv32 or not _k32 or not path or not os.path.exists(path):
        return False
    psd = ctypes.c_void_p(0)
    try:
        if _adv32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            "D:(A;OICI;GA;;;WD)", SDDL_REVISION_1, ctypes.byref(psd), None
        ):
            return bool(_adv32.SetFileSecurityW(str(path), DACL_SECURITY_INFORMATION, psd))
    except Exception:
        pass
    finally:
        if psd.value:
            _k32.LocalFree(psd)
    return False


_CACHED_STAGING_BASE = None


def _get_staging_base():
    """
    Ưu tiên đặt thư mục trung gian tại <AppDir>\\Data\\Transfers hoặc All Users Application Data
    thay vì %TEMP% của SYSTEM (C:\\WINDOWS\\TEMP — nơi explorer.exe của User thường bị chặn đọc).
    """
    global _CACHED_STAGING_BASE
    if _CACHED_STAGING_BASE and os.path.isdir(_CACHED_STAGING_BASE):
        return _CACHED_STAGING_BASE

    candidates = []
    try:
        candidates.append(os.path.join(get_data_dir(), "Transfers"))
    except Exception:
        pass
    all_users = os.environ.get("ALLUSERSPROFILE") or r"C:\Documents and Settings\All Users"
    if all_users:
        candidates.append(os.path.join(all_users, "Application Data", "EasyRemoteDesktop", "Transfers"))
    tmp = os.environ.get("TEMP") or os.environ.get("TMP") or tempfile.gettempdir()
    candidates.append(os.path.join(tmp, "RemoteDesktopTransfers"))

    for d in candidates:
        try:
            os.makedirs(d, exist_ok=True)
            grant_xp_everyone_access(d)
            probe = os.path.join(d, ".rw_check")
            with open(probe, "wb") as f:
                f.write(b"1")
            os.remove(probe)
            _CACHED_STAGING_BASE = d
            return d
        except Exception:
            continue
    return candidates[-1]


def _get_stub_dir():
    d = os.path.join(_get_staging_base(), "_xp_offer_stub")
    try:
        os.makedirs(d, exist_ok=True)
        grant_xp_everyone_access(d)
    except Exception:
        pass
    return d


def is_stub_filename(name):
    bn = os.path.basename(str(name or "")).lower()
    return bn.endswith(STUB_SUFFIX) and (bn.startswith(STUB_PREFIX) or bn.startswith(LEGACY_STUB_PREFIX))


def get_clipboard_seq():
    if not _u32:
        return 0
    try:
        return int(_u32.GetClipboardSequenceNumber())
    except Exception:
        return 0


# ==============================================================================
# Win32 Clipboard Read / Write Helpers (OpenClipboard(0) + CloseClipboard guaranteed)
# ==============================================================================
def _open_clipboard_retry(retries=10, delay=0.025):
    if not _u32:
        return False
    attach_thread_to_active_desktop()
    for _ in range(retries):
        # Luôn truyền 0 (NULL) thay vì HWND của thread khác/desktop khác để không bao giờ
        # gặp lỗi ERROR_INVALID_WINDOW_HANDLE khi XP Service chuyển từ Winlogon sang Default!
        if _u32.OpenClipboard(0):
            return True
        time.sleep(delay)
    return False


def xp_get_clipboard_text():
    if not _u32:
        return ""
    attach_thread_to_active_desktop()
    if not _u32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return ""
    if not _open_clipboard_retry(6, 0.02):
        return ""
    try:
        h_data = _u32.GetClipboardData(CF_UNICODETEXT)
        if not h_data:
            return ""
        ptr = _k32.GlobalLock(h_data)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            _k32.GlobalUnlock(h_data)
    except Exception:
        return ""
    finally:
        _u32.CloseClipboard()


def xp_set_clipboard_text(text, hwnd=0):
    if not _u32 or text is None:
        return False
    raw = (str(text) + "\x00").encode("utf-16-le")
    if not _open_clipboard_retry(10, 0.025):
        xp_log("[XPClipboard] xp_set_clipboard_text: OpenClipboard(0) failed after retries")
        return False
    try:
        _u32.EmptyClipboard()
        h_mem = _k32.GlobalAlloc(GHND, len(raw))
        if not h_mem:
            return False
        ptr = _k32.GlobalLock(h_mem)
        if not ptr:
            _k32.GlobalFree(h_mem)
            return False
        ctypes.memmove(ptr, raw, len(raw))
        _k32.GlobalUnlock(h_mem)
        if not _u32.SetClipboardData(CF_UNICODETEXT, h_mem):
            _k32.GlobalFree(h_mem)
            return False
        return True
    finally:
        _u32.CloseClipboard()


def xp_get_clipboard_files():
    if not _u32:
        return []
    attach_thread_to_active_desktop()
    if not _u32.IsClipboardFormatAvailable(CF_HDROP):
        return []
    if not _open_clipboard_retry(6, 0.02):
        return []
    files = []
    try:
        h_drop = _u32.GetClipboardData(CF_HDROP)
        if not h_drop:
            return []
        ptr = _k32.GlobalLock(h_drop)
        if not ptr:
            return []
        try:
            count = _s32.DragQueryFileW(ptr, 0xFFFFFFFF, None, 0)
            for i in range(count):
                length = _s32.DragQueryFileW(ptr, i, None, 0)
                if length > 0:
                    buf = ctypes.create_unicode_buffer(length + 2)
                    _s32.DragQueryFileW(ptr, i, buf, length + 2)
                    if buf.value:
                        files.append(buf.value)
        finally:
            _k32.GlobalUnlock(h_drop)
    except Exception:
        pass
    finally:
        _u32.CloseClipboard()
    return files


def xp_set_clipboard_files(paths, hwnd=0):
    """Đặt CF_HDROP thật kèm Preferred DropEffect = DROPEFFECT_COPY (1) qua OpenClipboard(0)."""
    if not _u32 or not paths:
        return False
    valid_paths = [os.path.abspath(p) for p in paths if p]
    if not valid_paths:
        return False

    joined = "\x00".join(valid_paths) + "\x00\x00"
    str_bytes = joined.encode("utf-16-le")
    df_size = ctypes.sizeof(DROPFILES)
    total_bytes = df_size + len(str_bytes)

    if not _open_clipboard_retry(10, 0.025):
        xp_log("[XPClipboard] xp_set_clipboard_files: OpenClipboard(0) failed after retries")
        return False
    try:
        _u32.EmptyClipboard()
        h_mem = _k32.GlobalAlloc(GHND, total_bytes)
        if not h_mem:
            return False
        ptr = _k32.GlobalLock(h_mem)
        if not ptr:
            _k32.GlobalFree(h_mem)
            return False
        df = DROPFILES()
        df.pFiles = df_size
        df.fWide = 1
        ctypes.memmove(ptr, ctypes.byref(df), df_size)
        ctypes.memmove(ptr + df_size, str_bytes, len(str_bytes))
        _k32.GlobalUnlock(h_mem)
        if not _u32.SetClipboardData(CF_HDROP, h_mem):
            _k32.GlobalFree(h_mem)
            xp_log("[XPClipboard] SetClipboardData(CF_HDROP) failed")
            return False

        # Thiết lập Preferred DropEffect = DROPEFFECT_COPY (1)
        cf_effect = _u32.RegisterClipboardFormatW("Preferred DropEffect")
        if cf_effect:
            h_eff = _k32.GlobalAlloc(GHND, 4)
            if h_eff:
                p_eff = _k32.GlobalLock(h_eff)
                if p_eff:
                    ctypes.memmove(p_eff, ctypes.byref(wintypes.DWORD(1)), 4)
                    _k32.GlobalUnlock(h_eff)
                    if not _u32.SetClipboardData(cf_effect, h_eff):
                        _k32.GlobalFree(h_eff)
                else:
                    _k32.GlobalFree(h_eff)
        return True
    finally:
        _u32.CloseClipboard()


def xp_clear_clipboard(hwnd=0):
    if not _u32:
        return
    if _open_clipboard_retry(6, 0.02):
        try:
            _u32.EmptyClipboard()
        finally:
            _u32.CloseClipboard()


# ==============================================================================
# Logged-in XP User Profile & Explorer Active Folder Detection (SYSTEM-safe!)
# ==============================================================================
def _open_logged_in_explorer_token():
    """
    Lấy Access Token của tiến trình explorer.exe đang chạy để khi Service chạy dưới quyền
    NT AUTHORITY\\SYSTEM gọi SHGetFolderPathW sẽ luôn trả về đúng Desktop / My Documents của
    người dùng thật (C:\\Documents and Settings\\<User>\\Desktop) thay vì systemprofile!
    """
    if not _k32 or not _adv32:
        return 0
    snap = _k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == wintypes.HANDLE(-1).value:
        return 0
    exp_pids = []
    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if _k32.Process32FirstW(snap, ctypes.byref(pe)):
            while True:
                if (pe.szExeFile or "").lower() == "explorer.exe" and pe.th32ProcessID:
                    exp_pids.append(int(pe.th32ProcessID))
                if not _k32.Process32NextW(snap, ctypes.byref(pe)):
                    break
    except Exception:
        pass
    finally:
        _k32.CloseHandle(snap)

    for pid in reversed(exp_pids):
        h_proc = _k32.OpenProcess(PROCESS_QUERY_INFORMATION, False, pid)
        if not h_proc:
            continue
        try:
            h_tok = wintypes.HANDLE(0)
            if _adv32.OpenProcessToken(h_proc, TOKEN_QUERY | TOKEN_DUPLICATE, ctypes.byref(h_tok)) and h_tok.value:
                return h_tok.value
        finally:
            _k32.CloseHandle(h_proc)
    return 0


def _is_system_profile_path(p):
    if not p:
        return True
    low = os.path.normcase(os.path.abspath(p))
    return (
        "\\systemprofile" in low
        or "\\localservice" in low
        or "\\networkservice" in low
        or "\\default user" in low
    )


def get_xp_special_folder(csidl=CSIDL_DESKTOPDIRECTORY):
    """Lấy đường dẫn thư mục đặc biệt (Desktop, My Documents, Shared Documents...) của User đang đăng nhập."""
    if _s32:
        # 1. Ưu tiên truy vấn với hToken của explorer.exe (chính xác 100% kể cả từ SYSTEM Service)
        h_tok = _open_logged_in_explorer_token()
        if h_tok:
            try:
                buf = ctypes.create_unicode_buffer(520)
                if _s32.SHGetFolderPathW(0, csidl, h_tok, 0, buf) == 0 and buf.value:
                    cand = os.path.normpath(buf.value)
                    if os.path.isdir(cand) and not _is_system_profile_path(cand):
                        return cand
            finally:
                _k32.CloseHandle(h_tok)

        # 2. Thử truy vấn trực tiếp token hiện tại (khi chạy ở chế độ Portable User GUI)
        buf2 = ctypes.create_unicode_buffer(520)
        if _s32.SHGetFolderPathW(0, csidl, 0, 0, buf2) == 0 and buf2.value:
            cand2 = os.path.normpath(buf2.value)
            if os.path.isdir(cand2) and (
                csidl in (CSIDL_COMMON_DOCUMENTS, CSIDL_COMMON_DESKTOPDIRECTORY)
                or not _is_system_profile_path(cand2)
            ):
                return cand2

    # 3. Fallback quét C:\Documents and Settings\<User>\Desktop trên Windows XP
    sub_name = "My Documents" if csidl == CSIDL_PERSONAL else "Desktop"
    user_prof = os.environ.get("USERPROFILE") or ""
    if user_prof and not _is_system_profile_path(user_prof):
        cand3 = os.path.join(user_prof, sub_name)
        if os.path.isdir(cand3):
            return os.path.normpath(cand3)

    docs_root = os.path.join(os.path.splitdrive(os.environ.get("SystemRoot", r"C:\WINDOWS"))[0] or "C:", "\\Documents and Settings")
    if os.path.isdir(docs_root):
        skip_users = {"all users", "default user", "localservice", "networkservice"}
        best_dir = None
        best_mtime = -1.0
        try:
            for uname in os.listdir(docs_root):
                if uname.lower() in skip_users:
                    continue
                sub_p = os.path.join(docs_root, uname, sub_name)
                if os.path.isdir(sub_p):
                    mt = os.path.getmtime(os.path.join(docs_root, uname))
                    if mt > best_mtime:
                        best_mtime = mt
                        best_dir = sub_p
        except Exception:
            pass
        if best_dir:
            return os.path.normpath(best_dir)

    return _get_staging_base()


def _hwnd_class(hwnd):
    if not _u32 or not hwnd:
        return ""
    buf = ctypes.create_unicode_buffer(128)
    _u32.GetClassNameW(hwnd, buf, 128)
    return buf.value or ""


def _hwnd_text(hwnd):
    if not _u32 or not hwnd:
        return ""
    res = ctypes.c_size_t(0)
    if _u32.SendMessageTimeoutW(hwnd, WM_GETTEXTLENGTH, 0, 0, 0x0002, 150, ctypes.byref(res)):
        ln = int(res.value)
        if 0 < ln < 2048:
            buf = ctypes.create_unicode_buffer(ln + 2)
            _u32.SendMessageTimeoutW(hwnd, WM_GETTEXT, ln + 2, ctypes.addressof(buf), 0x0002, 150, ctypes.byref(res))
            if buf.value:
                return buf.value.strip()
    buf2 = ctypes.create_unicode_buffer(520)
    _u32.GetWindowTextW(hwnd, buf2, 520)
    return (buf2.value or "").strip()


def _resolve_special_folder_label(label):
    """Ánh xạ tên thư mục đặc biệt trên thanh địa chỉ / tiêu đề XP khi XP tắt 'Display full path'."""
    if not label:
        return None
    low = label.strip().lower()
    mapping = {
        "desktop": CSIDL_DESKTOPDIRECTORY,
        "màn hình nền": CSIDL_DESKTOPDIRECTORY,
        "my documents": CSIDL_PERSONAL,
        "documents": CSIDL_PERSONAL,
        "tài liệu": CSIDL_PERSONAL,
        "tài liệu của tôi": CSIDL_PERSONAL,
        "shared documents": CSIDL_COMMON_DOCUMENTS,
        "my pictures": CSIDL_MYPICTURES,
        "my music": CSIDL_MYMUSIC,
    }
    csidl = mapping.get(low)
    if csidl is not None:
        p = get_xp_special_folder(csidl)
        if p and os.path.isdir(p):
            return p
    # Kiểm tra nếu là thư mục con trực tiếp trên Desktop hoặc My Documents
    for base_csidl in (CSIDL_DESKTOPDIRECTORY, CSIDL_PERSONAL, CSIDL_PROFILE):
        base_dir = get_xp_special_folder(base_csidl)
        if base_dir and os.path.isdir(base_dir):
            cand = os.path.join(base_dir, label.strip())
            if os.path.isdir(cand):
                return os.path.normpath(cand)
    # Kiểm tra nhãn ổ đĩa trên XP, ví dụ: "Local Disk (D:)" hoặc "DATA (E:)"
    if label.endswith(")") and len(label) >= 4 and label[-3:-1].endswith(":"):
        drv = label[-3] + ":\\"
        if os.path.isdir(drv):
            return drv
    return None


def is_explorer_paste_context_active():
    """
    Kiểm tra khi người dùng bấm Ctrl+V / Shift+Insert có đang đứng ở Explorer / Desktop XP
    hay không (tránh kích hoạt tải file nhầm khi người dùng đang gõ chữ Ctrl+V trong Notepad/Edit!).
    """
    if not _u32:
        return True
    attach_thread_to_active_desktop()
    fg = _u32.GetForegroundWindow()
    if not fg:
        return True
    root = _u32.GetAncestor(fg, 2) or fg
    r_cls = _hwnd_class(root)
    if r_cls not in ("CabinetWClass", "ExploreWClass", "Progman", "WorkerW", "#32768"):
        return False

    # Kiểm tra nếu focus đang nằm trong ô Edit (ví dụ đang đổi tên file F2 hoặc đang gõ trên thanh Address)
    tid = _u32.GetWindowThreadProcessId(fg, None)
    if tid:
        gti = GUITHREADINFO()
        gti.cbSize = ctypes.sizeof(GUITHREADINFO)
        if _u32.GetGUIThreadInfo(tid, ctypes.byref(gti)) and gti.hwndFocus:
            f_cls = _hwnd_class(gti.hwndFocus).lower()
            if "edit" in f_cls:
                return False
    return True


def query_xp_explorer_folder_path(at_point=None, fallback_hwnd=0):
    """
    Xác định thư mục Explorer / Desktop tại vị trí chuột hoặc cửa sổ đang active trên Windows XP.
    """
    if not _u32:
        return get_xp_special_folder(CSIDL_DESKTOPDIRECTORY)
    attach_thread_to_active_desktop()

    root = 0
    if at_point is not None:
        pt = wintypes.POINT(int(at_point[0]), int(at_point[1]))
        under = _u32.WindowFromPoint(pt)
        if under:
            u_root = _u32.GetAncestor(under, 2) or under
            if _hwnd_class(u_root) != "#32768":
                root = u_root

    if not root and fallback_hwnd:
        f_root = _u32.GetAncestor(fallback_hwnd, 2) or fallback_hwnd
        if _hwnd_class(f_root) != "#32768":
            root = f_root

    if not root:
        fg = _u32.GetForegroundWindow()
        if fg:
            root = _u32.GetAncestor(fg, 2) or fg

    if not root:
        return get_xp_special_folder(CSIDL_DESKTOPDIRECTORY)

    r_cls = _hwnd_class(root)

    # Nếu cửa sổ foreground hiện tại là menu chuột phải #32768, tìm cửa sổ Explorer/Progman đang mở
    if r_cls == "#32768":
        tid = _u32.GetWindowThreadProcessId(root, None)
        if tid:
            gti = GUITHREADINFO()
            gti.cbSize = ctypes.sizeof(GUITHREADINFO)
            if _u32.GetGUIThreadInfo(tid, ctypes.byref(gti)) and gti.hwndMenuOwner:
                mo_root = _u32.GetAncestor(gti.hwndMenuOwner, 2) or gti.hwndMenuOwner
                mo_cls = _hwnd_class(mo_root)
                if mo_cls in ("CabinetWClass", "ExploreWClass", "Progman", "WorkerW"):
                    root = mo_root
                    r_cls = mo_cls

    if r_cls == "Progman":
        return get_xp_special_folder(CSIDL_DESKTOPDIRECTORY)
    if r_cls == "WorkerW":
        if _u32.FindWindowExW(root, 0, "SHELLDLL_DefView", None):
            return get_xp_special_folder(CSIDL_DESKTOPDIRECTORY)

    if r_cls in ("CabinetWClass", "ExploreWClass"):
        # Đọc thanh địa chỉ ComboBoxEx32 -> ComboBox -> Edit bằng Win32 thuần
        found_paths = []
        found_labels = []
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, LPARAM_T)

        def _enum_child(ch, _lp):
            cls = _hwnd_class(ch)
            if cls in ("Edit", "ComboBox", "ComboBoxEx32"):
                txt = _hwnd_text(ch)
                if txt:
                    if (len(txt) >= 3 and txt[1:3] in (":\\", ":/")) or txt.startswith("\\\\"):
                        if os.path.isdir(txt):
                            found_paths.append(os.path.normpath(txt))
                            return False
                    else:
                        found_labels.append(txt)
            return True

        try:
            _u32.EnumChildWindows(root, WNDENUMPROC(_enum_child), 0)
        except Exception:
            pass

        if found_paths:
            return found_paths[0]

        for lbl in found_labels:
            resolved = _resolve_special_folder_label(lbl)
            if resolved:
                return resolved

        # Kiểm tra tiêu đề cửa sổ Explorer XP
        title = _hwnd_text(root)
        if title:
            if (len(title) >= 3 and title[1:3] in (":\\", ":/")) or title.startswith("\\\\"):
                if os.path.isdir(title):
                    return os.path.normpath(title)
            resolved_t = _resolve_special_folder_label(title)
            if resolved_t:
                return resolved_t

    return get_xp_special_folder(CSIDL_DESKTOPDIRECTORY)


def _check_xp_menu_item_is_paste(pt_x, pt_y):
    """Kiểm tra tọa độ (pt_x, pt_y) trên menu ngữ cảnh #32768 của XP có phải mục Paste / Dán không."""
    if not _u32:
        return False
    attach_thread_to_active_desktop()
    pt = wintypes.POINT(int(pt_x), int(pt_y))
    hwnd = _u32.WindowFromPoint(pt)
    if not hwnd:
        return False
    cls = _hwnd_class(hwnd)
    if cls != "#32768":
        parent = _u32.GetParent(hwnd)
        if not parent or _hwnd_class(parent) != "#32768":
            return False
        hwnd = parent

    hmenu = _u32.SendMessageW(hwnd, MN_GETHMENU, 0, 0)
    if not hmenu:
        return False
    idx = _u32.MenuItemFromPoint(0, wintypes.HMENU(hmenu), pt)
    if idx < 0:
        return False
    buf = ctypes.create_unicode_buffer(128)
    MF_BYPOSITION = 0x0400
    _u32.GetMenuStringW(wintypes.HMENU(hmenu), idx, buf, 128, MF_BYPOSITION)
    label = (buf.value or "").replace("&", "").strip().lower()
    if not label:
        return False
    if "shortcut" in label or "special" in label or "lối tắt" in label:
        return False
    paste_words = ("paste", "dán", "dan", "coller", "einfügen", "pegar", "вставить", "粘贴", "貼上", "貼り付け")
    return any(label == w or label.startswith(w + "\t") or label.startswith(w + " ") for w in paste_words)


def notify_xp_shell_created(paths, dest_dir=None):
    """Làm tươi ngay lập tức biểu tượng file & thư mục vừa dán trên Desktop / Explorer Windows XP."""
    if not _s32:
        return
    parent_dirs = set()
    if dest_dir and os.path.isdir(dest_dir):
        parent_dirs.add(os.path.abspath(dest_dir))
    for p in paths or []:
        if not p:
            continue
        ap = os.path.abspath(p)
        evt = SHCNE_MKDIR if os.path.isdir(ap) else SHCNE_CREATE
        try:
            _s32.SHChangeNotify(evt, SHCNF_PATHW | SHCNF_FLUSHNOWAIT, ctypes.c_wchar_p(ap), None)
        except Exception:
            pass
        par = os.path.dirname(ap)
        if par:
            parent_dirs.add(par)
            if dest_dir:
                # Nếu dán cả cây thư mục con vào Desktop, thông báo luôn thư mục cấp 1 trên Desktop
                try:
                    rel = os.path.relpath(ap, os.path.abspath(dest_dir))
                    top = rel.replace("\\", "/").split("/")[0]
                    if top and top not in (".", ".."):
                        top_full = os.path.join(os.path.abspath(dest_dir), top)
                        if os.path.isdir(top_full):
                            _s32.SHChangeNotify(SHCNE_MKDIR, SHCNF_PATHW | SHCNF_FLUSHNOWAIT, ctypes.c_wchar_p(top_full), None)
                except Exception:
                    pass
    for par in parent_dirs:
        try:
            _s32.SHChangeNotify(SHCNE_UPDATEDIR, SHCNF_PATHW | SHCNF_FLUSH, ctypes.c_wchar_p(par), None)
        except Exception:
            pass


# ==============================================================================
# Thread-safe Tkinter Transfer Progress Window for XP (Tahoma Classic Style)
# ==============================================================================
class XPProgressWindow:
    def __init__(self, root_tk, title, display_name, total_size, dest_dir, on_cancel):
        import tkinter as tk
        self.on_cancel = on_cancel
        self.total_size = max(1, int(total_size or 1))
        self.win = tk.Toplevel(root_tk)
        self.win.title(title)
        self.win.geometry("380x135")
        self.win.resizable(False, False)
        self.win.configure(bg="#ECE9D8")  # Màu nền chuẩn Luna Classic của Windows XP
        try:
            self.win.attributes("-topmost", True)
        except Exception:
            pass
        self.win.protocol("WM_DELETE_WINDOW", self._cancel_clicked)

        lbl_font = ("Tahoma", 8)
        bold_font = ("Tahoma", 8, "bold")

        tk.Label(self.win, text=f"Đang tải: {display_name}", font=bold_font, bg="#ECE9D8", fg="#000000", anchor="w").pack(
            fill="x", padx=12, pady=(10, 2)
        )
        short_dest = dest_dir if len(str(dest_dir)) <= 48 else ("..." + str(dest_dir)[-45:])
        tk.Label(self.win, text=f"Thư mục đích: {short_dest}", font=lbl_font, bg="#ECE9D8", fg="#333333", anchor="w").pack(
            fill="x", padx=12, pady=(0, 6)
        )

        bar_frame = tk.Frame(self.win, bg="#FFFFFF", bd=1, relief="sunken", height=18)
        bar_frame.pack(fill="x", padx=12, pady=2)
        bar_frame.pack_propagate(False)
        self.bar_fill = tk.Frame(bar_frame, bg="#316AC5", width=0, height=16)
        self.bar_fill.pack(side="left", fill="y")
        self._bar_max_w = 352

        bottom = tk.Frame(self.win, bg="#ECE9D8")
        bottom.pack(fill="x", padx=12, pady=(8, 6))
        self.pct_lbl = tk.Label(bottom, text="0%", font=lbl_font, bg="#ECE9D8", fg="#000000")
        self.pct_lbl.pack(side="left")
        tk.Button(
            bottom, text="Hủy (Cancel)", font=lbl_font, width=12, bg="#ECE9D8", command=self._cancel_clicked
        ).pack(side="right")

    def _cancel_clicked(self):
        if callable(self.on_cancel):
            try:
                self.on_cancel()
            except Exception:
                pass
        self.close()

    def update_bytes(self, received_bytes, total_size=None):
        try:
            if total_size and int(total_size) > 0:
                self.total_size = int(total_size)
            ratio = max(0.0, min(1.0, float(received_bytes) / float(self.total_size)))
            w = int(self._bar_max_w * ratio)
            self.bar_fill.configure(width=w)
            mb_cur = received_bytes / (1024.0 * 1024.0)
            mb_tot = self.total_size / (1024.0 * 1024.0)
            self.pct_lbl.configure(text=f"{int(ratio * 100)}% ({mb_cur:.1f} / {mb_tot:.1f} MB)")
        except Exception:
            pass

    def close(self):
        try:
            self.win.destroy()
        except Exception:
            pass


# ==============================================================================
# Kernel Filesystem Stub Trap (ReadDirectoryChangesW across XP drives)
# ==============================================================================
class XPStubDirectoryTrap:
    """
    Theo dõi sự kiện explorer.exe dán file mồi ~erd_paste_<id>.tmp trên mọi ổ đĩa cục bộ / USB
    bằng ReadDirectoryChangesW (0% CPU khi nghỉ, tương thích NTFS & FAT32 trên Windows XP SP2/SP3).
    Trả về chính xác 100% thư mục đích mà người dùng vừa Paste, kể cả khi ẩn thanh địa chỉ!
    """

    def __init__(self, on_stub_pasted):
        self.on_stub_pasted = on_stub_pasted
        self.running = True
        self._watched_drives = {}
        self._lock = threading.Lock()

    def start(self):
        if sys.platform != "win32" or not _k32:
            return
        threading.Thread(target=self._drive_manager_loop, daemon=True, name="XPStubDriveMgr").start()

    def stop(self):
        self.running = False
        with self._lock:
            entries = list(self._watched_drives.values())
            self._watched_drives.clear()
        for ev_stop, h_ev in entries:
            ev_stop.set()
            if h_ev:
                try:
                    _k32.SetEvent(h_ev)
                except Exception:
                    pass

    def _drive_manager_loop(self):
        DRIVE_REMOVABLE = 2
        DRIVE_FIXED = 3
        DRIVE_RAMDISK = 6
        while self.running:
            try:
                mask = int(_k32.GetLogicalDrives())
                current = set()
                for i in range(26):
                    if mask & (1 << i):
                        drv = f"{chr(65 + i)}:\\"
                        dtype = int(_k32.GetDriveTypeW(drv))
                        if dtype in (DRIVE_FIXED, DRIVE_REMOVABLE, DRIVE_RAMDISK):
                            # Bỏ qua ổ đĩa mềm A:\ và B:\ trên máy XP để không gây tiếng kêu ổ đĩa mềm
                            if i not in (0, 1):
                                current.add(drv)
                with self._lock:
                    for drv in current:
                        if drv not in self._watched_drives:
                            ev_stop = threading.Event()
                            h_ev = _k32.CreateEventW(None, True, False, None)
                            self._watched_drives[drv] = (ev_stop, h_ev)
                            threading.Thread(
                                target=self._watch_single_drive,
                                args=(drv, ev_stop, h_ev),
                                daemon=True,
                                name=f"XPStubWatch_{drv[0]}",
                            ).start()
                    for old_drv in list(self._watched_drives.keys()):
                        if old_drv not in current:
                            ev_stop, h_ev = self._watched_drives.pop(old_drv)
                            ev_stop.set()
                            if h_ev:
                                _k32.SetEvent(h_ev)
            except Exception:
                pass
            for _ in range(10):
                if not self.running:
                    return
                time.sleep(0.5)

    def _watch_single_drive(self, drive_root, ev_stop, h_ev):
        if not h_ev:
            return
        h_dir = _k32.CreateFileW(
            drive_root,
            FILE_LIST_DIRECTORY,
            FILE_SHARE_ALL,
            None,
            OPEN_EXISTING,
            FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OVERLAPPED,
            0,
        )
        if not h_dir or h_dir == wintypes.HANDLE(-1).value:
            _k32.CloseHandle(h_ev)
            with self._lock:
                self._watched_drives.pop(drive_root, None)
            return

        buf = ctypes.create_string_buffer(32768)
        ov = OVERLAPPED()
        ov.hEvent = h_ev
        ret_bytes = wintypes.DWORD(0)
        stub_dir_norm = os.path.normcase(os.path.abspath(_get_stub_dir()))

        try:
            while self.running and not ev_stop.is_set():
                _k32.ResetEvent(h_ev)
                ov.Offset = 0
                ov.OffsetHigh = 0
                ok = _k32.ReadDirectoryChangesW(
                    h_dir,
                    buf,
                    len(buf),
                    True,
                    FILE_NOTIFY_CHANGE_FILE_NAME,
                    ctypes.byref(ret_bytes),
                    ctypes.byref(ov),
                    None,
                )
                if not ok and ctypes.GetLastError() != 997:  # ERROR_IO_PENDING = 997
                    break

                while self.running and not ev_stop.is_set():
                    w = _k32.WaitForSingleObject(h_ev, 500)
                    if w == 0:  # WAIT_OBJECT_0
                        break
                    if w != 0x00000102:  # WAIT_TIMEOUT
                        return

                if not self.running or ev_stop.is_set():
                    break

                transferred = wintypes.DWORD(0)
                if not _k32.GetOverlappedResult(h_dir, ctypes.byref(ov), ctypes.byref(transferred), False):
                    continue
                nbytes = int(transferred.value)
                if nbytes <= 0:
                    continue

                raw = buf.raw[:nbytes]
                off = 0
                while off + 12 <= nbytes:
                    nxt = ctypes.c_uint32.from_buffer_copy(raw, off).value
                    act = ctypes.c_uint32.from_buffer_copy(raw, off + 4).value
                    fn_len = ctypes.c_uint32.from_buffer_copy(raw, off + 8).value
                    if act in (FILE_ACTION_ADDED, FILE_ACTION_RENAMED_NEW_NAME) and 0 < fn_len <= (nbytes - off - 12):
                        rel_path = raw[off + 12 : off + 12 + fn_len].decode("utf-16-le", errors="ignore")
                        if is_stub_filename(rel_path):
                            full_p = os.path.normpath(os.path.join(drive_root, rel_path))
                            par_norm = os.path.normcase(os.path.dirname(os.path.abspath(full_p)))
                            par_parts = [pt.lower() for pt in par_norm.replace("/", "\\").split("\\") if pt]
                            if (
                                "_xp_offer_stub" not in par_parts
                                and not any(pt.startswith(".rdxfer_") for pt in par_parts)
                                and par_norm != stub_dir_norm
                                and not par_norm.startswith(stub_dir_norm + os.sep)
                            ):
                                try:
                                    self.on_stub_pasted(full_p)
                                except Exception:
                                    pass
                    if nxt == 0:
                        break
                    off += nxt
        except Exception:
            pass
        finally:
            try:
                _k32.CancelIo(h_dir)
            except Exception:
                pass
            _k32.CloseHandle(h_dir)
            _k32.CloseHandle(h_ev)
            with self._lock:
                self._watched_drives.pop(drive_root, None)


# ==============================================================================
# Main XP Clipboard & 2-Way File Copy-Paste Manager
# ==============================================================================
class XPClipboardSyncManager:
    def __init__(self, tk_root=None):
        self.tk_root = tk_root
        self.lock = threading.Lock()
        self.active_sockets = set()
        self._socket_order = []
        self.sock = None

        self._last_own_seq = 0
        self._last_seen_seq = 0
        self._last_sent_text = None
        self._last_received_text = ""
        self._text_sync_seq = 0
        self._clip_offer_id = 0
        self._copied_files_map = {}

        # Remote file offer state (Client Win10/11 -> Host XP)
        self.pending_remote_files = []
        self.pending_offer_id = 0
        self._stub_paths = []
        self._paste_seq = int(time.time() * 1000) % 800000000 + 100000000
        self._last_paste_ts = 0.0

        # Remote input state tracking (hooked directly from xp_host_engine)
        self._remote_mods = set()
        self._last_rmb_ts = 0.0
        self._last_rmb_pt = None
        self._last_rmb_hwnd = 0
        self._last_rmb_dest = None

        # Active incoming / outgoing transfer tracking
        self._xfer_jobs = {}
        self.incoming_transfers = {}
        self._cancelled_paste_ids = set()
        self._send_xfer_seq = 0
        self._pkt_queue = queue.Queue()
        self.gui_queue = queue.Queue()
        self._dialogs = {}

        self.running = True
        self._hwnd = 0
        self._next_viewer = 0
        self._wndproc_ref = None
        self._stub_trap = XPStubDirectoryTrap(self._on_filesystem_stub_pasted)

        threading.Thread(target=self._packet_worker_loop, daemon=True, name="XPClipPktWorker").start()
        if sys.platform == "win32":
            self._stub_trap.start()
            threading.Thread(target=self._win32_viewer_chain_loop, daemon=True, name="XPClipViewerChain").start()
            threading.Thread(target=self._xp_gesture_and_poll_loop, daemon=True, name="XPPasteGestureWatch").start()

    def bind_tk_root(self, tk_root):
        self.tk_root = tk_root

    def get_ipc_sync_state(self):
        """Trả về trạng thái Clipboard Offer & Tiến trình tải file cho giao diện Tray/GUI qua 127.0.0.1:12405."""
        with self.lock:
            transfers = []
            seen_pids = set()
            for job in self._xfer_jobs.values():
                if not isinstance(job, dict):
                    continue
                pid = int(job.get("paste_id") or job.get("xfer_id") or 0)
                if not pid or pid in seen_pids:
                    continue
                seen_pids.add(pid)
                transfers.append({
                    "paste_id": pid,
                    "display_name": job.get("display_name") or "Files",
                    "total": int(job.get("total") or 1),
                    "received": int(job.get("received") or 0),
                    "dest_dir": job.get("dest_dir") or "",
                })
            return {
                "offer_id": int(self.pending_offer_id or 0) if self.pending_remote_files else 0,
                "stub_paths": list(self._stub_paths) if self.pending_remote_files else [],
                "text_seq": int(self._text_sync_seq),
                "last_text": self._last_received_text,
                "active_transfers": transfers,
            }

    def process_gui_queue(self):
        """Được gọi định kỳ từ root.after() của giao diện chính Tkinter (đảm bảo thread-safe 100%)."""
        if not self.tk_root:
            # Nếu chạy trong Service không có Tk, xả bớt hàng đợi để không tích tụ RAM
            while not self.gui_queue.empty():
                try:
                    self.gui_queue.get_nowait()
                except queue.Empty:
                    break
            return
        while True:
            try:
                cmd, payload = self.gui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                if cmd == "open_dlg":
                    job_id, name, total, dest_dir = payload
                    if job_id not in self._dialogs:
                        self._dialogs[job_id] = XPProgressWindow(
                            self.tk_root,
                            "Truyền tệp từ xa (EasyRemoteDesktop XP)",
                            name,
                            total,
                            dest_dir,
                            on_cancel=lambda j=job_id: self.cancel_transfer(paste_id=j),
                        )
                    else:
                        self._dialogs[job_id].update_bytes(0, total)
                elif cmd == "upd_dlg":
                    job_id, rec = payload
                    dlg = self._dialogs.get(job_id)
                    if dlg:
                        dlg.update_bytes(rec)
                elif cmd == "close_dlg":
                    dlg = self._dialogs.pop(payload, None)
                    if dlg:
                        dlg.close()
            except Exception:
                pass

    # ---------- Socket management ----------
    def add_socket(self, sock):
        if not sock:
            return
        with self.lock:
            self.active_sockets.add(sock)
            self._socket_order = [s for s in self._socket_order if s is not sock and s in self.active_sockets]
            self._socket_order.append(sock)
            self.sock = sock

    def remove_socket(self, sock):
        with self.lock:
            self.active_sockets.discard(sock)
            self._socket_order = [s for s in self._socket_order if s is not sock and s in self.active_sockets]
            self.sock = self._socket_order[-1] if self._socket_order else None

    def _broadcast_json(self, obj):
        raw = json.dumps(obj).encode("utf-8")
        with self.lock:
            socks = list(self.active_sockets)
        dead = []
        sent_any = False
        for s in socks:
            pw = socket_passwords.get(s)
            if send_msg(s, raw, pw):
                sent_any = True
            else:
                dead.append(s)
        for d in dead:
            self.remove_socket(d)
        return sent_any

    # ---------- Direct Hooks from xp_host_engine (100% Zero-Miss Remote Input) ----------
    def reset_remote_modifiers(self):
        self._remote_mods.clear()

    def on_remote_mouse_click(self, button, pressed, x, y):
        """Được gọi TRƯỚC khi SendInput tiêm cú click chuột vào Windows XP."""
        if not self.pending_remote_files or x is None or y is None:
            return
        btn = str(button or "left").lower()
        now = time.time()
        try:
            if btn == "right" and pressed:
                self._last_rmb_ts = now
                self._last_rmb_pt = (int(x), int(y))
                attach_thread_to_active_desktop()
                under = _u32.WindowFromPoint(wintypes.POINT(int(x), int(y))) if _u32 else 0
                self._last_rmb_hwnd = (_u32.GetAncestor(under, 2) or under) if (under and _u32) else 0
                self._last_rmb_dest = query_xp_explorer_folder_path(
                    at_point=(int(x), int(y)), fallback_hwnd=self._last_rmb_hwnd
                )
            elif btn == "left" and pressed:
                if (now - self._last_rmb_ts) < 25.0 and _check_xp_menu_item_is_paste(x, y):
                    dest = self._last_rmb_dest or query_xp_explorer_folder_path(fallback_hwnd=self._last_rmb_hwnd)
                    self._schedule_fallback_paste(dest, "remote_context_menu", delay=0.14)
        except Exception as e:
            xp_log(f"[XPClipboard] on_remote_mouse_click error: {e}")

    def on_remote_key_event(self, key_name, pressed):
        """Được gọi trực tiếp khi Client gửi key_event sang XP Host."""
        k = str(key_name or "").lower()
        if not k:
            return
        if k in ("ctrl", "left ctrl", "right ctrl"):
            if pressed:
                self._remote_mods.add("ctrl")
            else:
                self._remote_mods.discard("ctrl")
            return
        if k in ("shift", "left shift", "right shift"):
            if pressed:
                self._remote_mods.add("shift")
            else:
                self._remote_mods.discard("shift")
            return
        if k in ("alt", "left alt", "right alt"):
            if pressed:
                self._remote_mods.add("alt")
            else:
                self._remote_mods.discard("alt")
            return

        if not pressed or not self.pending_remote_files:
            return

        ctrl_down = ("ctrl" in self._remote_mods) or bool(_u32 and (_u32.GetAsyncKeyState(0x11) & 0x8000))
        shift_down = ("shift" in self._remote_mods) or bool(_u32 and (_u32.GetAsyncKeyState(0x10) & 0x8000))
        alt_down = ("alt" in self._remote_mods) or bool(_u32 and (_u32.GetAsyncKeyState(0x12) & 0x8000))

        is_ctrl_v = (k == "v" and ctrl_down and not alt_down)
        is_shift_ins = (k == "insert" and shift_down and not ctrl_down and not alt_down)
        if is_ctrl_v or is_shift_ins:
            if is_explorer_paste_context_active():
                dest = query_xp_explorer_folder_path()
                reason = "remote_ctrl_v" if is_ctrl_v else "remote_shift_ins"
                self._schedule_fallback_paste(dest, reason, delay=0.14)

    def _schedule_fallback_paste(self, dest_dir, reason, delay=0.14):
        """
        Đợi ngắn 140ms để Tầng 1 (ReadDirectoryChangesW bắt file mồi ~erd_paste_*.tmp) ưu tiên
        lấy đường dẫn đích chính xác tuyệt đối; nếu Tầng 1 chưa chạy (ví dụ dán vào ổ mạng UNC
        \\\\Server\\Share), Tầng 2 kích hoạt tải file ngay lập tức!
        """
        snap_ts = self._last_paste_ts

        def _deferred():
            if not self.pending_remote_files:
                return
            if self._last_paste_ts != snap_ts or (time.time() - self._last_paste_ts) < 0.75:
                return
            self.trigger_remote_file_paste(dest_dir, reason=reason)

        t = threading.Timer(delay, _deferred)
        t.daemon = True
        t.start()

    def _on_filesystem_stub_pasted(self, full_stub_path):
        """Tầng 1: explorer.exe vừa chép file mồi ~erd_paste_<id>.tmp vào thư mục đích thực tế!"""
        dest_dir = os.path.dirname(os.path.abspath(full_stub_path))

        def _clean_and_paste():
            # Đợi 25ms để SHFileOperation của explorer.exe đóng xong handle file 0-byte mà không báo lỗi
            time.sleep(0.025)
            self._remove_single_stub_quietly(full_stub_path)
            self._scrub_stub_in_dest(dest_dir)
            if self.pending_remote_files:
                self.trigger_remote_file_paste(dest_dir, reason="stub_fs_trap")

        threading.Thread(target=_clean_and_paste, daemon=True, name="XPStubPasteExec").start()

    def _remove_single_stub_quietly(self, fp):
        for _ in range(8):
            if not os.path.exists(fp):
                break
            try:
                if _k32:
                    _k32.SetFileAttributesW(fp, 0x80)
                os.remove(fp)
                if _s32:
                    _s32.SHChangeNotify(SHCNE_DELETE, SHCNF_PATHW | SHCNF_FLUSHNOWAIT, ctypes.c_wchar_p(fp), None)
                break
            except Exception:
                time.sleep(0.03)

    # ---------- Win32 SetClipboardViewer Chain (Desktop-Switch Aware) ----------
    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_CHANGECBCHAIN:
            if wparam == self._next_viewer:
                self._next_viewer = lparam
            elif self._next_viewer:
                _u32.SendMessageW(self._next_viewer, msg, wparam, lparam)
            return 0
        if msg == WM_DRAWCLIPBOARD:
            if self._next_viewer:
                try:
                    _u32.SendMessageW(self._next_viewer, msg, wparam, lparam)
                except Exception:
                    pass
            seq = get_clipboard_seq()
            if seq and seq != self._last_own_seq and seq != self._last_seen_seq:
                self._last_seen_seq = seq
                threading.Thread(target=self._handle_local_clipboard_change, daemon=True).start()
            return 0
        if msg == WM_DESTROY:
            if self._next_viewer:
                try:
                    _u32.ChangeClipboardChain(hwnd, self._next_viewer)
                except Exception:
                    pass
                self._next_viewer = 0
            return 0
        return _u32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _run_viewer_on_current_desktop(self, target_desk, stop_desk_ev):
        hwnd = 0
        try:
            attach_thread_to_active_desktop()
            h_inst = _k32.GetModuleHandleW(None)
            self._wndproc_ref = WNDPROCTYPE(self._wndproc)
            cls_name = f"ERD_XPClipViewer_{os.getpid()}_{int(time.time() * 1000) & 0xFFFF}"
            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.lpfnWndProc = self._wndproc_ref
            wc.hInstance = h_inst
            wc.lpszClassName = cls_name
            _u32.RegisterClassExW(ctypes.byref(wc))

            hwnd = _u32.CreateWindowExW(0, cls_name, "ERD_XPClip", 0, 0, 0, 0, 0, 0, 0, h_inst, None)
            self._hwnd = hwnd
            if hwnd:
                self._last_own_seq = get_clipboard_seq()
                self._next_viewer = _u32.SetClipboardViewer(hwnd)
                xp_log(f"[XPClipboard] SetClipboardViewer registered hwnd={hwnd} desktop={target_desk}")
                msg = wintypes.MSG()
                PM_REMOVE = 0x0001
                while self.running and not stop_desk_ev.is_set():
                    while _u32.PeekMessageW(ctypes.byref(msg), 0, 0, 0, PM_REMOVE):
                        if msg.message == WM_QUIT:
                            return
                        _u32.TranslateMessage(ctypes.byref(msg))
                        _u32.DispatchMessageW(ctypes.byref(msg))
                    time.sleep(0.05)
        except Exception as e:
            xp_log(f"[XPClipboard] Viewer thread ({target_desk}) error: {e}")
        finally:
            if hwnd:
                try:
                    _u32.DestroyWindow(hwnd)
                except Exception:
                    pass
            if self._hwnd == hwnd:
                self._hwnd = 0

    def _win32_viewer_chain_loop(self):
        """Tự động khởi tạo lại cửa sổ lắng nghe Clipboard trên thread mới khi XP chuyển Winlogon <-> Default."""
        cur_desk = None
        stop_ev = None
        worker = None
        while self.running:
            inp_desk = get_input_desktop_name()
            if inp_desk != cur_desk or (worker is not None and not worker.is_alive()):
                if stop_ev is not None:
                    stop_ev.set()
                if worker is not None:
                    worker.join(timeout=1.0)
                cur_desk = inp_desk
                stop_ev = threading.Event()
                worker = threading.Thread(
                    target=self._run_viewer_on_current_desktop,
                    args=(cur_desk, stop_ev),
                    daemon=True,
                    name=f"XPViewer_{cur_desk}",
                )
                worker.start()
                # Nếu đang có file chờ dán từ Client, đặt lại ngay khi vừa đăng nhập vào Default desktop
                if cur_desk == "default" and self.pending_remote_files and self._stub_paths:
                    if xp_set_clipboard_files(self._stub_paths):
                        self._last_own_seq = get_clipboard_seq()
                        self._last_seen_seq = self._last_own_seq
            time.sleep(1.0)

    # ---------- Local Gesture & Backup Poll Loop (Physical XP Keyboard / Mouse) ----------
    def _xp_gesture_and_poll_loop(self):
        ctrl_v_held = False
        shift_ins_held = False
        lmb_held = False
        last_rmb_time = 0.0
        last_rmb_dest = None
        last_poll_ts = 0.0

        while self.running:
            try:
                now = time.time()
                if not self.active_sockets:
                    time.sleep(0.3)
                    continue

                # BẮT BUỘC gắn thread vào active desktop (Default) để GetAsyncKeyState / GetCursorPos hoạt động từ Service!
                attach_thread_to_active_desktop()

                if now - last_poll_ts >= 0.5:
                    last_poll_ts = now
                    seq = get_clipboard_seq()
                    if seq and seq != self._last_own_seq and seq != self._last_seen_seq:
                        self._last_seen_seq = seq
                        threading.Thread(target=self._handle_local_clipboard_change, daemon=True).start()

                if not self.pending_remote_files:
                    time.sleep(0.08)
                    continue

                if _u32.GetAsyncKeyState(0x02) & 0x8000:
                    if (now - last_rmb_time) > 0.25:
                        pt_r = wintypes.POINT()
                        if _u32.GetCursorPos(ctypes.byref(pt_r)):
                            last_rmb_dest = query_xp_explorer_folder_path(at_point=(pt_r.x, pt_r.y))
                    last_rmb_time = now

                if _u32.GetAsyncKeyState(0x01) & 0x8000:
                    if not lmb_held:
                        lmb_held = True
                        if (now - last_rmb_time) < 20.0:
                            pt = wintypes.POINT()
                            if _u32.GetCursorPos(ctypes.byref(pt)) and _check_xp_menu_item_is_paste(pt.x, pt.y):
                                dest = last_rmb_dest or query_xp_explorer_folder_path()
                                self._schedule_fallback_paste(dest, "local_xp_context_menu", delay=0.14)
                else:
                    lmb_held = False

                is_ctrl_v = bool((_u32.GetAsyncKeyState(0x11) & 0x8000) and (_u32.GetAsyncKeyState(0x56) & 0x8000))
                if is_ctrl_v:
                    if not ctrl_v_held:
                        ctrl_v_held = True
                        if is_explorer_paste_context_active():
                            dest = query_xp_explorer_folder_path()
                            self._schedule_fallback_paste(dest, "local_ctrl_v", delay=0.14)
                else:
                    ctrl_v_held = False

                is_shift_ins = bool((_u32.GetAsyncKeyState(0x10) & 0x8000) and (_u32.GetAsyncKeyState(0x2D) & 0x8000))
                if is_shift_ins:
                    if not shift_ins_held:
                        shift_ins_held = True
                        if is_explorer_paste_context_active():
                            dest = query_xp_explorer_folder_path()
                            self._schedule_fallback_paste(dest, "local_shift_ins", delay=0.14)
                else:
                    shift_ins_held = False

            except Exception:
                pass
            time.sleep(0.03)

    # ---------- Local Copy on XP -> Send to Win10/11 Client ----------
    def _is_our_stub_files(self, paths):
        stub_dir = os.path.normcase(os.path.abspath(_get_stub_dir()))
        for p in paths:
            try:
                if is_stub_filename(p):
                    return True
                if os.path.normcase(os.path.abspath(p)).startswith(stub_dir):
                    return True
            except Exception:
                pass
        return False

    def _handle_local_clipboard_change(self):
        if not self.active_sockets:
            return
        files = xp_get_clipboard_files()
        if files:
            if self._is_our_stub_files(files):
                return
            # Người dùng vừa Copy file thật trên máy XP -> hủy offer cũ từ Client và gửi metadata sang Client
            self.pending_remote_files = []
            self.pending_offer_id = 0
            metadata = self._scan_local_files_for_meta(files)
            if metadata:
                self._clip_offer_id += 1
                self._last_sent_text = None
                self._broadcast_json({
                    "type": "files_copied_meta",
                    "files": metadata,
                    "offer_id": self._clip_offer_id,
                })
                xp_log(f"[XPClipboard] Sent files_copied_meta ({len(metadata)} items) to Client")
            return

        txt = xp_get_clipboard_text()
        if txt and txt != self._last_sent_text:
            self.pending_remote_files = []
            self.pending_offer_id = 0
            self._last_sent_text = txt
            self._broadcast_json({"type": "clipboard_text", "text": txt})

    def _scan_local_files_for_meta(self, paths):
        metadata = []
        name_map = {}
        for f in paths:
            if not f or not os.path.exists(f):
                continue
            try:
                if os.path.isfile(f):
                    sz = os.path.getsize(f)
                    mt = os.path.getmtime(f)
                    bn = os.path.basename(f)
                    entry = {"path": f, "name": bn, "size": sz, "mtime": mt}
                    metadata.append(entry)
                    name_map[bn] = f
                    name_map[os.path.normcase(bn)] = f
                elif os.path.isdir(f):
                    base_parent = os.path.dirname(os.path.abspath(f))
                    for root, _dirs, fnames in os.walk(f):
                        for fn in fnames:
                            full = os.path.join(root, fn)
                            if os.path.isfile(full):
                                rel = os.path.relpath(full, base_parent).replace("\\", "/")
                                sz = os.path.getsize(full)
                                mt = os.path.getmtime(full)
                                metadata.append({"path": full, "name": rel, "size": sz, "mtime": mt})
                                name_map[rel] = full
                                name_map[os.path.normcase(rel)] = full
            except Exception:
                continue
        if name_map:
            self._copied_files_map.update(name_map)
        return metadata

    # ---------- Remote Offer Arm & Paste Trigger (Win10/11 Client -> XP) ----------
    def _arm_remote_file_offer(self, files, offer_id):
        if not files:
            return
        oid = int(offer_id or (int(time.time() * 1000) % 1000000) or 1)
        with self.lock:
            self.pending_remote_files = list(files)
            self.pending_offer_id = oid

        stub_dir = _get_stub_dir()
        try:
            for old_name in os.listdir(stub_dir):
                old_p = os.path.join(stub_dir, old_name)
                try:
                    if _k32:
                        _k32.SetFileAttributesW(old_p, 0x80)
                    if os.path.isdir(old_p):
                        shutil.rmtree(old_p, ignore_errors=True)
                    else:
                        os.remove(old_p)
                except Exception:
                    pass
        except Exception:
            pass

        # Chỉ dùng 1 file mồi tên ngắn (~erd_paste_<id>.tmp) để không bao giờ vượt MAX_PATH (260 ký tự) trên XP!
        sp = os.path.join(stub_dir, f"{STUB_PREFIX}{oid}{STUB_SUFFIX}")
        stub_paths = []
        try:
            with open(sp, "wb"):
                pass
            grant_xp_everyone_access(sp)
            if _k32:
                _k32.SetFileAttributesW(sp, 0x02)  # FILE_ATTRIBUTE_HIDDEN
            stub_paths.append(sp)
        except Exception as e:
            xp_log(f"[XPClipboard] Failed creating stub {sp}: {e}")

        if stub_paths:
            with self.lock:
                self._stub_paths = stub_paths
            if xp_set_clipboard_files(stub_paths):
                self._last_own_seq = get_clipboard_seq()
                self._last_seen_seq = self._last_own_seq
                xp_log(f"[XPClipboard] Armed remote offer_id={oid} ({len(files)} files) -> CF_HDROP stub ready")
            else:
                xp_log(f"[XPClipboard] Offer {oid} stored (waiting for User Tray / Desktop clipboard mirror)")

    def _scrub_stub_in_dest(self, dest_dir):
        if not dest_dir or not os.path.isdir(dest_dir):
            return
        try:
            for fn in os.listdir(dest_dir):
                if is_stub_filename(fn):
                    self._remove_single_stub_quietly(os.path.join(dest_dir, fn))
        except Exception:
            pass

    def trigger_remote_file_paste(self, dest_dir, reason="ctrl_v"):
        now = time.time()
        with self.lock:
            if not self.pending_remote_files or (now - self._last_paste_ts) < 0.75:
                return
            self._last_paste_ts = now
            self._paste_seq += 1
            paste_id = self._paste_seq
            req_files = list(self.pending_remote_files)
            sock = self._live_socket_unlocked()

        if not sock:
            xp_log(f"[XPClipboard] Cannot paste (paste_id={paste_id}): no active client socket")
            return
        if not dest_dir or not os.path.isdir(dest_dir) or _is_system_profile_path(dest_dir):
            dest_dir = get_xp_special_folder(CSIDL_DESKTOPDIRECTORY)

        threading.Timer(0.20, lambda d=dest_dir: self._scrub_stub_in_dest(d)).start()
        threading.Timer(0.90, lambda d=dest_dir: self._scrub_stub_in_dest(d)).start()

        total_sz = sum(int(f.get("size") or 0) for f in req_files if isinstance(f, dict))
        first_name = str((req_files[0].get("name") if isinstance(req_files[0], dict) else req_files[0]) or "Files")
        top_first = first_name.replace("\\", "/").split("/")[0]
        disp = top_first if len(req_files) == 1 else f"{len(req_files)} tệp ({top_first}...)"

        with self.lock:
            self._xfer_jobs[paste_id] = {
                "paste_id": paste_id,
                "dest_dir": dest_dir,
                "staging_dir": os.path.join(_get_staging_base(), f".rdxfer_p{paste_id}"),
                "total": total_sz,
                "received": 0,
                "display_name": disp,
                "paths": [],
            }

        self.gui_queue.put(("open_dlg", (paste_id, disp, total_sz, dest_dir)))
        pw = socket_passwords.get(sock)
        pkt = json.dumps({
            "type": "request_files",
            "files": req_files,
            "paste_id": paste_id,
        }).encode("utf-8")
        if send_msg(sock, pkt, pw):
            xp_log(f"[XPClipboard] Requested {len(req_files)} files -> dest={dest_dir} (paste_id={paste_id}, via={reason})")
        else:
            xp_log(f"[XPClipboard] Failed sending request_files (paste_id={paste_id})")
            with self.lock:
                self._xfer_jobs.pop(paste_id, None)
            self.gui_queue.put(("close_dlg", paste_id))

    def _live_socket_unlocked(self):
        if self.sock and self.sock in self.active_sockets and getattr(self.sock, "fileno", lambda: -1)() >= 0:
            return self.sock
        for s in reversed(self._socket_order):
            if s in self.active_sockets and getattr(s, "fileno", lambda: -1)() >= 0:
                self.sock = s
                return s
        for s in list(self.active_sockets):
            if getattr(s, "fileno", lambda: -1)() >= 0:
                self.sock = s
                return s
        return None

    def cancel_transfer(self, paste_id=None, remote_triggered=False):
        target_pid = int(paste_id) if paste_id is not None else None
        with self.lock:
            if target_pid is not None:
                self._cancelled_paste_ids.add(target_pid)
                self._xfer_jobs.pop(target_pid, None)
                for k in [k for k, v in self._xfer_jobs.items() if isinstance(v, dict) and v.get("paste_id") == target_pid]:
                    self._xfer_jobs.pop(k, None)
            else:
                for v in self._xfer_jobs.values():
                    if isinstance(v, dict) and v.get("paste_id"):
                        self._cancelled_paste_ids.add(int(v["paste_id"]))
                self._xfer_jobs.clear()

        if target_pid is not None:
            self.gui_queue.put(("close_dlg", target_pid))

        for k, tr in list(self.incoming_transfers.items()):
            if target_pid is not None and int(tr.get("paste_id") or 0) not in (0, target_pid):
                continue
            try:
                if tr.get("handle"):
                    tr["handle"].close()
                if tr.get("path") and os.path.exists(tr["path"]):
                    os.remove(tr["path"])
            except Exception:
                pass
            self.incoming_transfers.pop(k, None)

        if not remote_triggered:
            self._broadcast_json({"type": "cancel_transfer", "paste_id": target_pid})

    # ---------- Packet Queue & Incoming / Outgoing Streaming ----------
    def enqueue_packet(self, packet):
        self._pkt_queue.put(packet)

    def _packet_worker_loop(self):
        while self.running:
            try:
                pkt = self._pkt_queue.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self._handle_packet(pkt)
            except Exception as e:
                xp_log(f"[XPClipboard] Packet error: {e}")

    def _safe_rel_path(self, raw_name):
        """Chống Path Traversal tuyệt đối khi nhận file từ mạng."""
        clean = str(raw_name or "").replace("\\", "/").lstrip("/")
        parts = [p for p in clean.split("/") if p and p not in (".", "..") and ":" not in p]
        return os.path.join(*parts) if parts else ""

    def _handle_packet(self, packet):
        peer_sock = packet.pop("_peer_sock", None) if isinstance(packet, dict) else None
        if peer_sock is not None:
            self.add_socket(peer_sock)

        ptype = packet.get("type")
        if ptype == "clipboard_text":
            txt = packet.get("text", "")
            if txt:
                with self.lock:
                    self._last_sent_text = txt
                    self._last_received_text = txt
                    self._text_sync_seq += 1
                    self.pending_remote_files = []
                    self.pending_offer_id = 0
                if xp_set_clipboard_text(txt):
                    self._last_own_seq = get_clipboard_seq()
                    self._last_seen_seq = self._last_own_seq
            return

        if ptype == "clear_clipboard":
            with self.lock:
                self.pending_remote_files = []
                self.pending_offer_id = 0
            xp_clear_clipboard()
            self._last_own_seq = get_clipboard_seq()
            return

        if ptype == "files_copied_meta":
            self._arm_remote_file_offer(packet.get("files") or [], packet.get("offer_id"))
            return

        if ptype == "cancel_transfer":
            pid = packet.get("paste_id")
            self.cancel_transfer(paste_id=pid, remote_triggered=True)
            self._broadcast_json({"type": "cancel_ack", "paste_id": pid})
            return

        if ptype == "cancel_ack":
            pid = packet.get("paste_id")
            if pid is not None:
                self._cancelled_paste_ids.add(int(pid))
            return

        if ptype == "resume_query":
            xid = packet.get("xfer_id")
            with self.lock:
                job = self._xfer_jobs.get(f"x_{xid}")
            files_snap = {}
            for (kx, kname), tr in list(self.incoming_transfers.items()):
                if kx == xid and kname and tr.get("path") and os.path.exists(tr["path"]):
                    try:
                        tr["handle"].flush()
                        files_snap[str(kname)] = os.path.getsize(tr["path"])
                    except Exception:
                        pass
            reply_sock = peer_sock or self.sock
            if reply_sock:
                pw = socket_passwords.get(reply_sock)
                send_msg(
                    reply_sock,
                    json.dumps({
                        "type": "resume_state",
                        "xfer_id": xid,
                        "has_job": job is not None,
                        "files": files_snap,
                        "received": int((job or {}).get("received") or 0),
                    }).encode("utf-8"),
                    pw,
                )
            return

        if ptype == "request_files":
            tok = int(packet.get("paste_id") or 0)
            if tok and tok in self._cancelled_paste_ids:
                return
            files_req = packet.get("files") or []
            target_sock = peer_sock or self.sock
            if target_sock and files_req:
                self._send_xfer_seq += 1
                my_xid = self._send_xfer_seq
                threading.Thread(
                    target=self._send_files_worker,
                    args=(target_sock, files_req, my_xid, tok),
                    daemon=True,
                    name=f"XPSendFiles_{my_xid}",
                ).start()
            return

        if ptype == "batch_start":
            xid = packet.get("xfer_id")
            paste_id = int(packet.get("paste_id") or 0)
            if paste_id and paste_id in self._cancelled_paste_ids:
                return
            with self.lock:
                job = self._xfer_jobs.get(paste_id) or (self._xfer_jobs.get(f"x_{xid}") if xid is not None else None)
            dest_dir = (job or {}).get("dest_dir")
            if not dest_dir or not os.path.isdir(dest_dir) or _is_system_profile_path(dest_dir):
                dest_dir = get_xp_special_folder(CSIDL_DESKTOPDIRECTORY)
            total_sz = int(packet.get("total_size") or (job or {}).get("total") or 0)
            disp = packet.get("display_name") or (job or {}).get("display_name") or "Files"
            stg = os.path.join(_get_staging_base(), f".rdxfer_{xid or paste_id or int(time.time())}")
            os.makedirs(stg, exist_ok=True)
            grant_xp_everyone_access(stg)
            rec_job = {
                "xfer_id": xid,
                "paste_id": paste_id,
                "dest_dir": dest_dir,
                "staging_dir": stg,
                "display_name": disp,
                "total": total_sz,
                "received": int((job or {}).get("received") or 0),
                "paths": list((job or {}).get("paths") or []),
            }
            with self.lock:
                if xid is not None:
                    self._xfer_jobs[f"x_{xid}"] = rec_job
                if paste_id:
                    self._xfer_jobs[paste_id] = rec_job
            dlg_id = paste_id or xid
            if dlg_id:
                self.gui_queue.put(("open_dlg", (dlg_id, disp, total_sz, dest_dir)))
            xp_log(f"[XPClipboard] Receiving batch '{disp}' ({total_sz} bytes) -> {dest_dir}")
            return

        if ptype == "file_start":
            xid = packet.get("xfer_id")
            paste_id = int(packet.get("paste_id") or 0)
            if paste_id and paste_id in self._cancelled_paste_ids:
                return
            rel_name = self._safe_rel_path(packet.get("name"))
            if not rel_name:
                return
            with self.lock:
                job = (self._xfer_jobs.get(f"x_{xid}") if xid is not None else None) or self._xfer_jobs.get(paste_id)
            pkt_target_dir = packet.get("target_dir")
            if job:
                base_save = job["staging_dir"]
            elif pkt_target_dir:
                os.makedirs(pkt_target_dir, exist_ok=True)
                base_save = pkt_target_dir
            else:
                base_save = _get_staging_base()

            full_target = os.path.join(base_save, rel_name)
            os.makedirs(os.path.dirname(full_target), exist_ok=True)
            offset = int(packet.get("offset") or 0)
            mode = "r+b" if (offset > 0 and os.path.exists(full_target)) else "wb"
            fh = open(full_target, mode)
            if offset > 0:
                fh.seek(offset)
            key = (xid, packet.get("name"))
            self.incoming_transfers[key] = {
                "handle": fh,
                "path": full_target,
                "rel_name": rel_name,
                "job": job,
                "paste_id": paste_id,
                "pkt_target_dir": pkt_target_dir,
            }
            return

        if ptype == "file_chunk":
            xid = packet.get("xfer_id")
            key = (xid, packet.get("name"))
            tr = self.incoming_transfers.get(key)
            if not tr:
                # Fallback nếu bên gửi không đính kèm xfer_id
                tr = next((v for (kx, kn), v in self.incoming_transfers.items() if kx == xid and kn == packet.get("name")), None)
            if not tr or not tr.get("handle"):
                return
            raw = base64.b64decode(packet.get("data") or "")
            if raw:
                if "offset" in packet and packet.get("offset") is not None:
                    try:
                        tr["handle"].seek(int(packet["offset"]))
                    except Exception:
                        pass
                tr["handle"].write(raw)
                job = tr.get("job")
                if job is not None:
                    job["received"] = int(job.get("received") or 0) + len(raw)
                    dlg_id = job.get("paste_id") or xid
                    if dlg_id:
                        self.gui_queue.put(("upd_dlg", (dlg_id, job["received"])))
            return

        if ptype == "file_end":
            xid = packet.get("xfer_id")
            fname = packet.get("name")
            key = (xid, fname)
            tr = self.incoming_transfers.pop(key, None)
            if not tr and fname is None:
                # Tương thích với File Manager Upload (gửi {"type": "file_end"} không kèm "name")
                for cand_k in list(self.incoming_transfers.keys()):
                    if cand_k[0] == xid:
                        tr = self.incoming_transfers.pop(cand_k, None)
                        break
            if not tr:
                return
            try:
                tr["handle"].flush()
                tr["handle"].close()
            except Exception:
                pass
            job = tr.get("job")
            if job is not None:
                dest_dir = job["dest_dir"]
                final_dst = os.path.join(dest_dir, tr["rel_name"])
                par_dst = os.path.dirname(final_dst)
                os.makedirs(par_dst, exist_ok=True)
                try:
                    if os.path.exists(final_dst):
                        if _k32:
                            _k32.SetFileAttributesW(final_dst, 0x80)
                        if os.path.isdir(final_dst):
                            shutil.rmtree(final_dst, ignore_errors=True)
                        else:
                            os.remove(final_dst)
                    shutil.move(tr["path"], final_dst)
                    if _k32:
                        _k32.SetFileAttributesW(final_dst, 0x80)
                    grant_xp_everyone_access(final_dst)
                    if os.path.normcase(par_dst) != os.path.normcase(dest_dir):
                        grant_xp_everyone_access(par_dst)
                    job["paths"].append(final_dst)
                except Exception as e:
                    xp_log(f"[XPClipboard] Move {tr['path']} -> {final_dst} failed: {e}")
            else:
                grant_xp_everyone_access(tr["path"])
                notify_xp_shell_created([tr["path"]], dest_dir=tr.get("pkt_target_dir"))
            return

        if ptype == "batch_end":
            xid = packet.get("xfer_id")
            paste_id = int(packet.get("paste_id") or 0)
            with self.lock:
                job_x = self._xfer_jobs.pop(f"x_{xid}", None) if xid is not None else None
                job_p = self._xfer_jobs.pop(paste_id, None) if paste_id else None
            job = job_x or job_p
            dlg_id = paste_id or xid
            if dlg_id:
                self.gui_queue.put(("close_dlg", dlg_id))
            if job:
                dest_dir = job["dest_dir"]
                self._scrub_stub_in_dest(dest_dir)
                saved_paths = job.get("paths") or []
                notify_xp_shell_created(saved_paths, dest_dir=dest_dir)
                xp_log(f"[XPClipboard] Completed paste ({len(saved_paths)} files) -> {dest_dir}")
                try:
                    shutil.rmtree(job["staging_dir"], ignore_errors=True)
                except Exception:
                    pass
                # Cài lại file mồi vào Clipboard XP để người dùng có thể bấm Ctrl+V dán tiếp sang thư mục khác!
                if self.pending_remote_files and self._stub_paths:
                    if xp_set_clipboard_files(self._stub_paths):
                        self._last_own_seq = get_clipboard_seq()
                        self._last_seen_seq = self._last_own_seq
            return

    def _send_files_worker(self, sock, files, xfer_id, paste_id):
        pw = socket_passwords.get(sock)
        if is_lan_socket(sock):
            tune_socket_for_xp_lan(sock)
            chunk_sz = 131072
        else:
            chunk_sz = 65536

        resolved = []
        total_size = 0
        for item in files:
            if isinstance(item, dict):
                fp = item.get("path") or ""
                fn = item.get("name") or os.path.basename(fp)
            else:
                fp = str(item)
                fn = os.path.basename(fp)
            if (not fp or not os.path.isfile(fp)) and fn:
                fp = self._copied_files_map.get(fn) or self._copied_files_map.get(os.path.normcase(fn)) or ""
            if fp and os.path.isfile(fp):
                sz = os.path.getsize(fp)
                resolved.append((fp, fn, sz))
                total_size += sz

        if not resolved:
            send_msg(sock, json.dumps({"type": "batch_end", "xfer_id": xfer_id, "paste_id": paste_id}).encode("utf-8"), pw)
            return

        disp = resolved[0][1].split("/")[0]
        batch_pkt = {
            "type": "batch_start",
            "count": len(resolved),
            "total_size": total_size,
            "display_name": disp,
            "item_kind": "folder" if ("/" in resolved[0][1] or len(resolved) > 1) else "file",
            "xfer_id": xfer_id,
            "paste_id": paste_id,
        }
        if not send_msg(sock, json.dumps(batch_pkt).encode("utf-8"), pw):
            return

        for fp, fn, sz in resolved:
            if paste_id and paste_id in self._cancelled_paste_ids:
                return
            if not send_msg(
                sock,
                json.dumps({
                    "type": "file_start",
                    "name": fn,
                    "size": sz,
                    "offset": 0,
                    "xfer_id": xfer_id,
                    "paste_id": paste_id,
                }).encode("utf-8"),
                pw,
            ):
                return
            sent_off = 0
            try:
                with open(fp, "rb") as fh:
                    while True:
                        if paste_id and paste_id in self._cancelled_paste_ids:
                            return
                        chunk = fh.read(chunk_sz)
                        if not chunk:
                            break
                        b64 = base64.b64encode(chunk).decode("ascii")
                        ok = send_msg(
                            sock,
                            json.dumps({
                                "type": "file_chunk",
                                "name": fn,
                                "data": b64,
                                "offset": sent_off,
                                "xfer_id": xfer_id,
                                "paste_id": paste_id,
                            }).encode("utf-8"),
                            pw,
                        )
                        if not ok:
                            return
                        sent_off += len(chunk)
            except Exception as e:
                xp_log(f"[XPClipboard] Send file {fn} error: {e}")
                return

            if not send_msg(
                sock,
                json.dumps({"type": "file_end", "name": fn, "xfer_id": xfer_id, "paste_id": paste_id}).encode("utf-8"),
                pw,
            ):
                return

        send_msg(
            sock,
            json.dumps({"type": "batch_end", "xfer_id": xfer_id, "paste_id": paste_id}).encode("utf-8"),
            pw,
        )
