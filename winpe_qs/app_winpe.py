# -*- coding: utf-8 -*-
"""
winpe_qs/app_winpe.py
Phiên bản Portable QuickSupport độc lập chuyên chạy trong môi trường cứu hộ WinPE (Anhdv Boot, NHV Boot, Win10PE/11PE/8PE):
  - Độc lập 100% với bản EasyQuickSupport.exe của Windows thường (không đụng chạm cấu hình hay file build của QS).
  - Không phụ thuộc OpenCV (MFPlat.dll), DirectX 11 (dxcam), NumPy/OpenBLAS, PowerShell hay WMI.
  - Tự động nhận diện DPI cao trên màn hình Laptop 1080p/2K khi boot Win10PE/Win11PE.
  - Định danh ID 12 số duy nhất theo phần cứng thật (SMBIOS Motherboard UUID + Physical MAC + CPU) —
    khắc phục triệt để lỗi trùng MachineGuid khi nhiều máy cùng boot chung 1 USB Anhdv WinPE.
  - Hỗ trợ đầy đủ: Điều khiển màn hình GDI/Pillow nhẹ mượt, File Manager 2 chiều (C:, D:, X:, USB...),
    Copy/Paste văn bản & file trực tiếp, tự cập nhật IP LAN khi vừa kết nối Wi-Fi qua PENetwork.
  - Đóng cửa sổ [X] là ngắt kết nối và thoát sạch tiến trình.
"""

import ctypes
from ctypes import wintypes
import hashlib
import io
import json
import os
import platform
import random
import socket
import sys
import tempfile
import threading
import time

# BẮT BUỘC thực thi TRƯỚC KHI import tkinter / PIL / Cryptodome:
# Trên Win7 PE (chưa có KB2533623/KB3063858), Win8 PE và XP, cần đặt PATH + SetDllDirectoryW,
# nạp sẵn (preload) ucrtbase.dll + vcruntime140.dll + api-ms-win-crt-*.dll vào bộ nhớ tiến trình,
# và trỏ TCL_LIBRARY / TK_LIBRARY về thư mục đi kèm để Tkinter & PIL luôn nạp thành công 100%.
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_ROOT_DIR = os.path.dirname(_THIS_DIR)
if getattr(sys, "frozen", False) or ("__compiled__" in globals()):
    _RUNTIME_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    _RUNTIME_DIR = _THIS_DIR
    if _ROOT_DIR not in sys.path:
        sys.path.insert(0, _ROOT_DIR)

if sys.platform == "win32":
    _lib_dir = os.path.join(_RUNTIME_DIR, "lib")
    _pil_dir = os.path.join(_lib_dir, "PIL")
    if getattr(sys, "frozen", False):
        try:
            os.chdir(_RUNTIME_DIR)
        except Exception:
            pass
    _cur_path = os.environ.get("PATH", "")
    _extra_dirs = [d for d in (_RUNTIME_DIR, _lib_dir, _pil_dir) if os.path.isdir(d)]
    if _extra_dirs:
        _new_path = os.pathsep.join(_extra_dirs + ([_cur_path] if _cur_path else []))
        os.environ["PATH"] = _new_path
        try:
            ctypes.windll.kernel32.SetEnvironmentVariableW(
                ctypes.c_wchar_p("PATH"), ctypes.c_wchar_p(_new_path)
            )
        except Exception:
            pass
    try:
        ctypes.windll.kernel32.SetDllDirectoryW(ctypes.c_wchar_p(_RUNTIME_DIR))
    except Exception:
        pass
    for _core_dll in ("ucrtbase.dll", "vcruntime140.dll"):
        _core_p = os.path.join(_RUNTIME_DIR, _core_dll)
        if os.path.isfile(_core_p):
            try:
                ctypes.WinDLL(_core_p)
            except Exception:
                pass
    try:
        for _fn in sorted(os.listdir(_RUNTIME_DIR)):
            _fl = _fn.lower()
            if _fl.startswith("api-ms-win-crt-") and _fl.endswith(".dll"):
                try:
                    ctypes.WinDLL(os.path.join(_RUNTIME_DIR, _fn))
                except Exception:
                    pass
    except Exception:
        pass
    for _tcl_root in (_RUNTIME_DIR, _lib_dir, os.path.join(_RUNTIME_DIR, "tcl")):
        _tcl_cand = os.path.join(_tcl_root, "tcl8.6")
        _tk_cand = os.path.join(_tcl_root, "tk8.6")
        if os.path.isdir(_tcl_cand) and "TCL_LIBRARY" not in os.environ:
            os.environ["TCL_LIBRARY"] = _tcl_cand
        if os.path.isdir(_tk_cand) and "TK_LIBRARY" not in os.environ:
            os.environ["TK_LIBRARY"] = _tk_cand

    # Bật DPI Awareness để chụp đủ 100% khung hình & chuẩn tọa độ chuột trên Win10PE/11PE (bỏ qua êm trên XP/Win7PE nếu thiếu shcore)
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

import tkinter as tk
from tkinter import messagebox

from xp_host.xp_config import (
    DEFAULT_SIGNALING_HOSTS,
    DEFAULT_SIGNALING_PORT,
    generate_session_password,
    load_signaling_config,
    load_ui_prefs,
    save_session_password,
    save_signaling_config,
    save_ui_prefs,
    xp_log,
)
from xp_host.xp_host_engine import XPHostEngine
from xp_host.xp_hwid import _enum_xp_adapters, format_hwid_display, get_local_ip, save_hwid
from xp_host.xp_signaling import XPNetworkCoordinator
from xp_host.xp_socket import force_close_socket, send_msg

WINPE_THEMES = {
    "dark": {
        "bg": "#181A20",
        "card": "#22252E",
        "entry_bg": "#12141A",
        "fg": "#F2F4F8",
        "sub": "#9AA0B2",
        "accent": "#00ADB5",
        "accent_hover": "#00C4CE",
        "status_bg": "#12141A",
        "border": "#2F3442",
    },
    "light": {
        "bg": "#F2F5F9",
        "card": "#FFFFFF",
        "entry_bg": "#E9EEF5",
        "fg": "#1B2430",
        "sub": "#5B6577",
        "accent": "#0078D7",
        "accent_hover": "#106EBE",
        "status_bg": "#E3E9F2",
        "border": "#D0D8E5",
    },
}


def is_winpe_environment():
    """Kiểm tra có đang chạy bên trong môi trường WinPE (MiniNT / ổ hệ thống X:) hay không."""
    if sys.platform != "win32":
        return False
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\MiniNT",
            0,
            winreg.KEY_READ,
        ):
            return True
    except Exception:
        pass
    sys_root = (os.environ.get("SystemRoot") or os.environ.get("WINDIR") or "").upper()
    return sys_root.startswith("X:")


def get_winpe_storage_dir():
    """
    Thư mục lưu cấu hình tạm & log gọn nhẹ (<1 MB) trong %TEMP%\\EasyRemoteWinPE_Data:
    - Không ghi file rác lên USB cứu hộ của kỹ thuật viên.
    - Hoạt động tốt kể cả khi chạy trực tiếp từ file ISO chỉ đọc (Read-Only).
    """
    tmp_root = os.environ.get("TEMP") or os.environ.get("TMP") or tempfile.gettempdir()
    st_dir = os.path.join(tmp_root, "EasyRemoteWinPE_Data")
    try:
        os.makedirs(os.path.join(st_dir, "Data"), exist_ok=True)
        os.makedirs(os.path.join(st_dir, "Logs"), exist_ok=True)
    except Exception:
        pass
    return st_dir


def _read_smbios_hardware_fingerprint():
    """
    Đọc bảng SMBIOS thô trực tiếp từ BIOS/UEFI qua kernel32.GetSystemFirmwareTable('RSMB').
    Hoạt động trên mọi bản WinPE (Vista/7/8/10/11 PE) KHÔNG cần WMI hay PowerShell,
    đảm bảo mỗi bo mạch chủ có mã định danh riêng biệt dù dùng chung 1 USB Anhdv Boot.
    """
    if sys.platform != "win32":
        return b""
    try:
        k32 = ctypes.windll.kernel32
        get_fw = getattr(k32, "GetSystemFirmwareTable", None)
        if not get_fw:
            return b""
        get_fw.argtypes = [wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        get_fw.restype = wintypes.DWORD
        # 'RSMB' in big-endian DWORD = 0x52534D42
        RSMB = 0x52534D42
        needed = get_fw(RSMB, 0, None, 0)
        if not needed or needed > 262144:
            return b""
        buf = ctypes.create_string_buffer(needed)
        written = get_fw(RSMB, 0, buf, needed)
        if written and written <= needed:
            raw = buf.raw[:written]
            # Lọc bỏ các chuỗi toàn 0x00 hoặc 0xFF vô nghĩa
            if raw.strip(b"\x00\xff"):
                return hashlib.sha256(raw).digest()
    except Exception:
        pass
    return b""


def _read_cpu_registry_string():
    if sys.platform != "win32":
        return ""
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
            0,
            winreg.KEY_READ,
        ) as k:
            parts = []
            for vname in ("VendorIdentifier", "Identifier", "ProcessorNameString"):
                try:
                    val = str(winreg.QueryValueEx(k, vname)[0] or "").strip()
                    if val:
                        parts.append(val)
                except Exception:
                    pass
            return "|".join(parts)
    except Exception:
        return ""


def compute_and_seed_winpe_hwid(storage_dir):
    """
    Tạo mã ID 12 số duy nhất theo phần cứng vật lý thực của máy đang boot WinPE:
    Kết hợp SMBIOS Firmware Table + Địa chỉ MAC vật lý (LAN/Wi-Fi) + Thông tin CPU.
    Tuyệt đối KHÔNG dùng MachineGuid của Registry WinPE vì mọi máy boot cùng 1 USB đều giống nhau.
    """
    hwid_file = os.path.join(storage_dir, "Data", "host_hwid.txt")
    if os.path.isfile(hwid_file):
        try:
            with open(hwid_file, "r", encoding="utf-8-sig") as f:
                existing = (f.read() or "").strip().split()[0]
            if existing.isdigit() and len(existing) == 12:
                eth_m, wifi_m, _ = _enum_xp_adapters()
                macs = ",".join(dict.fromkeys([m for m in (eth_m + wifi_m) if m]))
                return existing, format_hwid_display(existing), macs
        except Exception:
            pass

    smbios_hash = _read_smbios_hardware_fingerprint()
    eth_macs, wifi_macs, _ = _enum_xp_adapters()
    all_macs = list(dict.fromkeys([m for m in (eth_macs + wifi_macs) if m]))
    cpu_str = _read_cpu_registry_string()

    if smbios_hash or all_macs:
        seed_material = (
            b"WINPE_HW_V1|"
            + (smbios_hash or b"NO_SMBIOS")
            + b"|"
            + ",".join(all_macs).encode("utf-8")
            + b"|"
            + cpu_str.encode("utf-8")
        )
    else:
        # Trường hợp máy ảo chưa gắn card mạng và ẩn SMBIOS: sinh ngẫu nhiên cho phiên cứu hộ này
        seed_material = f"WINPE_RANDOM_{time.time()}_{os.getpid()}_{random.randint(100000, 999999)}".encode("utf-8")

    digest = hashlib.sha256(seed_material).hexdigest()
    twelve_digit_val = (int(digest[:12], 16) % 900000000000) + 100000000000
    hwid_str = str(twelve_digit_val)
    save_hwid(hwid_str, base_dir=storage_dir)
    return hwid_str, format_hwid_display(hwid_str), ",".join(all_macs)


def _ensure_winpe_firewall_open():
    """Mở tường lửa cho tiến trình nếu bản WinPE đang bật dịch vụ MpsSvc / Windows Firewall."""
    if sys.platform != "win32":
        return
    try:
        exe_path = os.path.abspath(sys.executable)
        import subprocess
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0
        netsh = os.path.join(os.environ.get("SystemRoot", r"X:\Windows"), "System32", "netsh.exe")
        if os.path.isfile(netsh):
            subprocess.run(
                [
                    netsh, "advfirewall", "firewall", "add", "rule",
                    "name=EasyRemoteWinPE", "dir=in", "action=allow",
                    f"program={exe_path}", "enable=yes",
                ],
                startupinfo=si,
                capture_output=True,
                timeout=4,
            )
    except Exception:
        pass


def _find_bundled_resource(filename):
    candidates = [
        os.path.join(os.path.dirname(os.path.abspath(sys.executable)), filename),
        os.path.join(_THIS_DIR, filename),
        os.path.join(_ROOT_DIR, filename),
    ]
    for p in candidates:
        if os.path.isfile(p):
            return p
    return ""


_HICON_CACHE = {}
_WIN_ICON_PATCHED = False


def _apply_win32_hwnd_icon(win, ico_path):
    """Ép icon ứng dụng chính lên cả Titlebar (ICON_SMALL) và Taskbar/Alt+Tab (ICON_BIG) qua Win32 WM_SETICON."""
    if sys.platform != "win32" or not ico_path or not os.path.isfile(ico_path):
        return
    try:
        if not win.winfo_exists():
            return
        try:
            win.iconbitmap(default=ico_path)
        except Exception:
            pass
        if not win.winfo_ismapped():
            return
        try:
            win.iconbitmap(ico_path)
        except Exception:
            pass
        user32 = ctypes.windll.user32
        hwnd = int(win.winfo_id())
        parent_hwnd = user32.GetParent(hwnd)
        top_hwnd = parent_hwnd or hwnd

        hicon_big = _HICON_CACHE.get((ico_path, "big"))
        hicon_small = _HICON_CACHE.get((ico_path, "small"))
        if not hicon_big:
            # IMAGE_ICON=1, LR_LOADFROMFILE=0x0010, LR_SHARED=0x8000
            hicon_big = user32.LoadImageW(0, ctypes.c_wchar_p(ico_path), 1, 32, 32, 0x0010)
            if not hicon_big:
                hicon_big = user32.LoadImageW(0, ctypes.c_wchar_p(ico_path), 1, 0, 0, 0x0010 | 0x0040)
            if hicon_big:
                _HICON_CACHE[(ico_path, "big")] = hicon_big
        if not hicon_small:
            hicon_small = user32.LoadImageW(0, ctypes.c_wchar_p(ico_path), 1, 16, 16, 0x0010)
            if not hicon_small:
                hicon_small = hicon_big
            if hicon_small:
                _HICON_CACHE[(ico_path, "small")] = hicon_small

        # WM_SETICON = 0x0080 (0 = ICON_SMALL, 1 = ICON_BIG)
        if hicon_small:
            user32.SendMessageW(top_hwnd, 0x0080, 0, hicon_small)
        if hicon_big:
            user32.SendMessageW(top_hwnd, 0x0080, 1, hicon_big)
        win._winpe_hicons = (hicon_small, hicon_big)
    except Exception:
        pass


def _install_global_app_icon_hook(ico_path):
    """Tự động gắn icon chính cho mọi cửa sổ tk.Tk và tk.Toplevel (kể cả hộp thoại con, truyền file)."""
    global _WIN_ICON_PATCHED
    if _WIN_ICON_PATCHED or not ico_path:
        return
    _WIN_ICON_PATCHED = True
    orig_tl_init = tk.Toplevel.__init__

    def _patched_tl_init(self, *args, **kwargs):
        orig_tl_init(self, *args, **kwargs)
        try:
            self.iconbitmap(default=ico_path)
            self.bind("<Map>", lambda _e, w=self: _apply_win32_hwnd_icon(w, ico_path), add="+")
            self.after(40, lambda w=self: _apply_win32_hwnd_icon(w, ico_path))
            self.after(180, lambda w=self: _apply_win32_hwnd_icon(w, ico_path))
        except Exception:
            pass

    tk.Toplevel.__init__ = _patched_tl_init


def _render_app_logo_photo(root, png_path, target_h, bg_hex, crop_top_monitor_only=False):
    """
    Render app_icon.png sắc nét khử răng cưa LANCZOS hoà trộn alpha trực tiếp lên màu nền bg_hex
    và nạp vào tk.PhotoImage qua định dạng PPM nhị phân (không cần _imagingtk, nét mịn 100% trên mọi WinPE).
    """
    if not png_path or not os.path.isfile(png_path):
        return None
    try:
        from PIL import Image
        img = Image.open(png_path).convert("RGBA")
        if crop_top_monitor_only:
            # Cắt gọn phần biểu tượng màn hình 3D phía trên (bỏ dòng chữ nhỏ bên dưới khi hiển thị cỡ nhỏ trên Header)
            w0, h0 = img.size
            img = img.crop((0, 0, w0, int(h0 * 0.76)))
            bbox = img.getbbox()
            if bbox:
                img = img.crop(bbox)
        else:
            bbox = img.getbbox()
            if bbox:
                img = img.crop(bbox)

        w0, h0 = img.size
        if w0 <= 0 or h0 <= 0:
            return None
        target_h = max(16, int(target_h))
        target_w = max(16, int(round(target_h * (float(w0) / float(h0)))))
        resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS", getattr(Image, "ANTIALIAS", 1))
        resized = img.resize((target_w, target_h), resample)

        hx = bg_hex.lstrip("#")
        rgb_bg = (int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16), 255)
        bg_layer = Image.new("RGBA", (target_w, target_h), rgb_bg)
        composited = Image.alpha_composite(bg_layer, resized).convert("RGB")

        buf = io.BytesIO()
        composited.save(buf, format="PPM")
        return tk.PhotoImage(master=root, data=buf.getvalue())
    except Exception:
        return None


def _choose_ui_font(root):
    """Chọn Segoe UI nếu WinPE có sẵn, tự động hạ về Tahoma / Arial nếu là WinPE siêu rút gọn."""
    try:
        import tkinter.font as tkfont
        fams = {f.lower() for f in tkfont.families(root)}
        for preferred in ("Segoe UI", "Tahoma", "Arial", "MS Sans Serif"):
            if preferred.lower() in fams:
                return preferred
    except Exception:
        pass
    return "Tahoma"


def run_winpe_quicksupport():
    storage_dir = get_winpe_storage_dir()

    # Copy server.ini đóng gói sẵn sang storage_dir lần đầu nếu chưa có cấu hình riêng
    user_ini = os.path.join(storage_dir, "server.ini")
    if not os.path.isfile(user_ini):
        bundled_ini = _find_bundled_resource("server.ini")
        if bundled_ini:
            try:
                import shutil
                shutil.copy2(bundled_ini, user_ini)
            except Exception:
                pass

    # Đảm bảo mã ID phần cứng 12 số duy nhất trên WinPE
    hwid_clean, hwid_disp, _macs = compute_and_seed_winpe_hwid(storage_dir)

    # Mỗi lần mở ứng dụng luôn tạo mật khẩu tạm thời mới (không dùng mật khẩu cố định)
    prefs = load_ui_prefs(storage_dir)
    pw_mode = prefs.get("pass_mode", "4digits")
    init_pw = generate_session_password(pw_mode)
    save_session_password(init_pw, base_dir=storage_dir)

    threading.Thread(target=_ensure_winpe_firewall_open, daemon=True, name="WinPEFw").start()

    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("easy.remotedesktop.winpe.1.0")
        except Exception:
            pass

    ico_path = _find_bundled_resource("app_icon_xp.ico") or _find_bundled_resource("app_icon.ico")
    png_path = _find_bundled_resource("app_icon.png")
    _install_global_app_icon_hook(ico_path)

    root = tk.Tk()
    root.withdraw()
    font_name = _choose_ui_font(root)
    env_tag = "WinPE" if is_winpe_environment() else "Portable"
    root.title(f"Easy QuickSupport ({env_tag})")
    root.resizable(False, False)

    if ico_path and sys.platform == "win32":
        try:
            root.iconbitmap(default=ico_path)
            root.bind("<Map>", lambda _e: _apply_win32_hwnd_icon(root, ico_path), add="+")
        except Exception:
            pass

    theme_name = prefs.get("theme", "dark")
    if theme_name not in WINPE_THEMES:
        theme_name = "dark"
    theme_var = tk.StringVar(value=theme_name)
    pass_mode_var = tk.StringVar(value=pw_mode)
    id_var = tk.StringVar(value=hwid_disp)
    pw_var = tk.StringVar(value=init_pw)
    lan_ip_var = tk.StringVar(value=get_local_ip())
    status_var = tk.StringVar(value="Đang kết nối tới máy chủ Signaling...")
    session_banner_var = tk.StringVar(value="")

    ui_refs = {
        "dot": None,
        "status_lbl": None,
        "session_frame": None,
        "engine": None,
        "coord": None,
    }

    def adjust_window_size(center_first=False):
        try:
            root.update_idletasks()
            scale = root.winfo_fpixels("1i") / 96.0
            req_w = max(int(380 * scale), root.winfo_reqwidth())
            req_h = max(int(260 * scale), root.winfo_reqheight())
            if center_first or "+" not in root.geometry():
                sw = root.winfo_screenwidth()
                sh = root.winfo_screenheight()
                x = max(0, (sw - req_w) // 2)
                y = max(0, (sh - req_h) // 2)
                root.geometry(f"{req_w}x{req_h}+{x}+{y}")
            else:
                pos = "+" + "+".join(root.geometry().split("+")[1:])
                root.geometry(f"{req_w}x{req_h}{pos}")
        except Exception:
            pass

    def update_status_ui(text):
        def _apply():
            low = (text or "").lower()
            is_err = any(k in low for k in ("lỗi", "không thể", "mất kết nối", "thất bại"))
            is_ok = any(k in low for k in ("thành công", "sẵn sàng", "đang được điều khiển", "đang có"))
            if is_ok and not is_err and "điều khiển" not in low:
                status_var.set("Sẵn sàng kết nối (Kết nối an toàn)")
            else:
                status_var.set(text)
            dot = ui_refs.get("dot")
            slbl = ui_refs.get("status_lbl")
            pal = WINPE_THEMES.get(theme_var.get(), WINPE_THEMES["dark"])
            if is_err:
                col = "#FF5252"
                tcol = "#FF6B6B"
            elif is_ok:
                col = "#2ECC71"
                tcol = "#2ECC71"
            else:
                col = "#F39C12"
                tcol = pal["sub"]
            if dot is not None and dot.winfo_exists():
                dot.config(fg=col)
            if slbl is not None and slbl.winfo_exists():
                slbl.config(fg=tcol)

        root.after(0, _apply)

    def refresh_session_banner():
        eng = ui_refs.get("engine")
        sframe = ui_refs.get("session_frame")
        if eng is None or sframe is None or not sframe.winfo_exists():
            return
        with eng.clients_lock:
            count = len(eng.active_clients)
            addrs = [str(a[0]) for a in eng.active_clients.keys()]
        if count > 0:
            peers_txt = ", ".join(addrs)
            session_banner_var.set(f"Đang có phiên cứu hộ kết nối ({peers_txt})")
            if not sframe.winfo_ismapped():
                sframe.pack(fill=tk.X, padx=18, pady=(0, 10))
                adjust_window_size(center_first=False)
        else:
            if sframe.winfo_ismapped():
                sframe.pack_forget()
                adjust_window_size(center_first=False)

    def on_engine_session_event(msg):
        update_status_ui(msg)
        root.after(50, refresh_session_banner)

    engine = XPHostEngine(base_dir=storage_dir, tk_root=root, on_session_status=on_engine_session_event)
    engine.fixed_password = ""  # Bản QuickSupport WinPE chỉ dùng mật khẩu phiên tạm thời
    coord = XPNetworkCoordinator(
        on_client_socket=engine.handle_client_connection,
        on_status_change=update_status_ui,
        base_dir=storage_dir,
    )
    ui_refs["engine"] = engine
    ui_refs["coord"] = coord

    def copy_text(val, notice):
        try:
            root.clipboard_clear()
            root.clipboard_append(val)
            root.update_idletasks()
            status_var.set(notice)
        except Exception:
            pass

    def regen_password():
        mode = pass_mode_var.get()
        prefs["pass_mode"] = mode
        save_ui_prefs(prefs, storage_dir)
        new_pw = generate_session_password(mode)
        save_session_password(new_pw, base_dir=storage_dir)
        engine.session_password = new_pw
        pw_var.set(new_pw)
        status_var.set("Đã tạo mật khẩu tạm thời mới.")

    def disconnect_active_sessions(rotate_pw=True):
        pkt = json.dumps({"type": "host_shutdown", "kind": "shutdown"}).encode("utf-8")
        with engine.clients_lock:
            items = list(engine.active_clients.values())
        for cs in items:
            cs["running"] = False
            conn = cs.get("conn")
            cpw = cs.get("password")
            if conn:
                if cpw:
                    try:
                        send_msg(conn, pkt, cpw)
                    except Exception:
                        pass
                force_close_socket(conn)
        if rotate_pw:
            regen_password()
        root.after(150, refresh_session_banner)

    def open_server_settings_dialog():
        pal = WINPE_THEMES.get(theme_var.get(), WINPE_THEMES["dark"])
        hosts_cur, port_cur = load_signaling_config(storage_dir)

        dlg = tk.Toplevel(root)
        dlg.title("Cài đặt Máy chủ Signaling")
        dlg.resizable(False, False)
        dlg.configure(bg=pal["bg"])
        dlg.transient(root)
        dlg.grab_set()

        tk.Label(
            dlg, text="CẤU HÌNH MÁY CHỦ SIGNALING",
            font=(font_name, 10, "bold"), fg=pal["accent"], bg=pal["bg"],
        ).pack(padx=20, pady=(14, 8))

        frm = tk.Frame(dlg, bg=pal["bg"])
        frm.pack(fill=tk.BOTH, expand=True, padx=20)

        tk.Label(frm, text="Danh sách máy chủ (phân cách dấu phẩy):", font=(font_name, 9), fg=pal["sub"], bg=pal["bg"]).pack(anchor=tk.W)
        e_hosts = tk.Entry(frm, font=(font_name, 10), fg=pal["fg"], bg=pal["entry_bg"], insertbackground=pal["fg"], relief=tk.FLAT, bd=4, width=34)
        e_hosts.pack(fill=tk.X, pady=(3, 10))
        e_hosts.insert(0, ", ".join(hosts_cur or DEFAULT_SIGNALING_HOSTS))

        tk.Label(frm, text="Cổng kết nối (Port):", font=(font_name, 9), fg=pal["sub"], bg=pal["bg"]).pack(anchor=tk.W)
        e_port = tk.Entry(frm, font=(font_name, 10), fg=pal["fg"], bg=pal["entry_bg"], insertbackground=pal["fg"], relief=tk.FLAT, bd=4)
        e_port.pack(fill=tk.X, pady=(3, 12))
        e_port.insert(0, str(port_cur or DEFAULT_SIGNALING_PORT))

        def _save():
            raw_h = [x.strip() for x in e_hosts.get().split(",") if x.strip()]
            if not raw_h:
                messagebox.showerror("Lỗi", "Vui lòng nhập ít nhất 1 máy chủ!", parent=dlg)
                return
            try:
                p_val = int(e_port.get().strip())
                if not (1 <= p_val <= 65535):
                    raise ValueError()
            except ValueError:
                messagebox.showerror("Lỗi", "Cổng kết nối phải là số từ 1 đến 65535!", parent=dlg)
                return
            save_signaling_config(raw_h, p_val, base_dir=storage_dir)
            dlg.destroy()
            coord.restart_signaling()
            update_status_ui("Đang kết nối lại tới máy chủ Signaling mới...")

        btn_row = tk.Frame(dlg, bg=pal["bg"])
        btn_row.pack(fill=tk.X, padx=20, pady=(0, 14))
        tk.Button(
            btn_row, text="Lưu & Kết nối lại", font=(font_name, 9, "bold"),
            fg="#FFFFFF", bg=pal["accent"], activebackground=pal["accent_hover"],
            relief=tk.FLAT, bd=0, padx=14, pady=6, cursor="hand2", command=_save,
        ).pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0, 6))
        tk.Button(
            btn_row, text="Hủy", font=(font_name, 9),
            fg=pal["fg"], bg=pal["card"], relief=tk.FLAT, bd=0, padx=14, pady=6,
            cursor="hand2", command=dlg.destroy,
        ).pack(side=tk.RIGHT)

        dlg.update_idletasks()
        rx = root.winfo_rootx() + max(0, (root.winfo_width() - dlg.winfo_reqwidth()) // 2)
        ry = root.winfo_rooty() + max(0, (root.winfo_height() - dlg.winfo_reqheight()) // 2)
        dlg.geometry(f"+{rx}+{ry}")

    def show_about_dialog():
        pal = WINPE_THEMES.get(theme_var.get(), WINPE_THEMES["dark"])
        dlg = tk.Toplevel(root)
        dlg.title("About")
        dlg.resizable(False, False)
        dlg.configure(bg=pal["bg"])
        dlg.transient(root)
        dlg.grab_set()

        scale = root.winfo_fpixels("1i") / 96.0
        about_logo = _render_app_logo_photo(dlg, png_path, int(92 * scale), pal["bg"], crop_top_monitor_only=False)
        if about_logo is not None:
            dlg._about_logo_ref = about_logo
            tk.Label(dlg, image=about_logo, bg=pal["bg"], bd=0).pack(padx=24, pady=(16, 6))
            top_pad = 2
        else:
            top_pad = 16

        tk.Label(dlg, text="Easy QuickSupport (WinPE Edition)", font=(font_name, 11, "bold"), fg=pal["fg"], bg=pal["bg"]).pack(padx=24, pady=(top_pad, 4))
        tk.Label(dlg, text="Phiên bản Portable siêu nhẹ chuyên dụng cho USB cứu hộ WinPE", font=(font_name, 8, "italic"), fg=pal["accent"], bg=pal["bg"]).pack(padx=24, pady=(0, 8))
        tk.Label(dlg, text="Liên hệ: Mr. Tuyến - 0941 261 771", font=(font_name, 9), fg=pal["sub"], bg=pal["bg"]).pack(padx=24, pady=(0, 14))
        tk.Button(
            dlg, text="Đóng", font=(font_name, 9, "bold"),
            fg="#FFFFFF", bg=pal["accent"], relief=tk.FLAT, bd=0, padx=24, pady=5,
            cursor="hand2", command=dlg.destroy,
        ).pack(pady=(0, 14))
        dlg.update_idletasks()
        rx = root.winfo_rootx() + max(0, (root.winfo_width() - dlg.winfo_reqwidth()) // 2)
        ry = root.winfo_rooty() + max(0, (root.winfo_height() - dlg.winfo_reqheight()) // 2)
        dlg.geometry(f"+{rx}+{ry}")
        _apply_win32_hwnd_icon(dlg, ico_path)

    def open_logs_folder():
        logs_p = os.path.join(storage_dir, "Logs")
        try:
            os.makedirs(logs_p, exist_ok=True)
            os.startfile(logs_p)
        except Exception:
            messagebox.showinfo("Thư mục Logs", f"Đường dẫn Logs:\n{logs_p}", parent=root)

    def on_close_app():
        with engine.clients_lock:
            has_active = len(engine.active_clients) > 0
        if has_active:
            ok = messagebox.askyesno(
                "Kết thúc phiên cứu hộ",
                "Đang có kỹ thuật viên kết nối hỗ trợ máy này.\nBạn có muốn ngắt kết nối và đóng ứng dụng không?",
                parent=root,
            )
            if not ok:
                return
        disconnect_active_sessions(rotate_pw=False)
        try:
            coord.stop()
        except Exception:
            pass
        try:
            root.destroy()
        except Exception:
            pass
        os._exit(0)

    def rebuild_ui():
        pal = WINPE_THEMES.get(theme_var.get(), WINPE_THEMES["dark"])
        prefs["theme"] = theme_var.get()
        save_ui_prefs(prefs, storage_dir)
        root.configure(bg=pal["bg"])

        for w in list(root.winfo_children()):
            if not isinstance(w, tk.Menu):
                w.destroy()

        # Thanh trạng thái dưới cùng (kiểu TeamViewer QS)
        sbar = tk.Frame(root, bg=pal["status_bg"], height=28)
        sbar.pack(side=tk.BOTTOM, fill=tk.X)
        sbar.pack_propagate(False)
        dot = tk.Label(sbar, text="●", font=(font_name, 10, "bold"), fg="#2ECC71" if coord.signaling_online else "#F39C12", bg=pal["status_bg"])
        dot.pack(side=tk.LEFT, padx=(10, 4))
        slbl = tk.Label(sbar, textvariable=status_var, font=(font_name, 8, "italic"), fg="#2ECC71" if coord.signaling_online else pal["sub"], bg=pal["status_bg"], anchor=tk.W)
        slbl.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 10))
        ui_refs["dot"] = dot
        ui_refs["status_lbl"] = slbl

        # Cụm Header chuyên nghiệp kèm Logo 3D của ứng dụng chính
        hdr_frame = tk.Frame(root, bg=pal["bg"])
        hdr_frame.pack(fill=tk.X, padx=18, pady=(12, 10))
        scale = root.winfo_fpixels("1i") / 96.0
        hdr_logo = _render_app_logo_photo(root, png_path, int(46 * scale), pal["bg"], crop_top_monitor_only=True)
        if hdr_logo is not None:
            root._hdr_logo_ref = hdr_logo
            tk.Label(hdr_frame, image=hdr_logo, bg=pal["bg"], bd=0).pack(side=tk.LEFT, padx=(0, 10))
            txt_anchor = tk.W
            txt_justify = tk.LEFT
        else:
            txt_anchor = tk.CENTER
            txt_justify = tk.CENTER

        hdr_text_col = tk.Frame(hdr_frame, bg=pal["bg"])
        hdr_text_col.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(
            hdr_text_col, text="EASY QUICKSUPPORT",
            font=(font_name, 14, "bold"), fg=pal["accent"], bg=pal["bg"], anchor=txt_anchor,
        ).pack(fill=tk.X)
        tk.Label(
            hdr_text_col, text="Bản cứu hộ chạy ngay trên WinPE — Đóng để kết thúc",
            font=(font_name, 8, "italic"), fg=pal["sub"], bg=pal["bg"], anchor=txt_anchor, justify=txt_justify,
        ).pack(fill=tk.X, pady=(1, 0))

        # Khung thông tin kết nối
        card = tk.Frame(root, bg=pal["card"], highlightbackground=pal["border"], highlightthickness=1)
        card.pack(fill=tk.X, padx=18, pady=(0, 10))

        tk.Label(
            card, text="CHO PHÉP ĐIỀU KHIỂN CỨU HỘ",
            font=(font_name, 10, "bold"), fg=pal["accent"], bg=pal["card"],
        ).pack(fill=tk.X, pady=(12, 8))

        tk.Label(card, text="ID của bạn:", font=(font_name, 9), fg=pal["sub"], bg=pal["card"]).pack(fill=tk.X, anchor=tk.W, padx=16)
        id_row = tk.Frame(card, bg=pal["card"])
        id_row.pack(fill=tk.X, padx=16, pady=(4, 10))
        tk.Label(
            id_row, textvariable=id_var,
            font=(font_name, 15, "bold"), fg=pal["fg"], bg=pal["entry_bg"], pady=4,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Button(
            id_row, text="Sao chép", font=(font_name, 8, "bold"),
            fg="#FFFFFF", bg=pal["accent"], activebackground=pal["accent_hover"],
            relief=tk.FLAT, bd=0, padx=10, pady=6, cursor="hand2",
            command=lambda: copy_text(id_var.get(), "Đã sao chép mã ID vào Clipboard!"),
        ).pack(side=tk.RIGHT, padx=(6, 0))

        tk.Label(card, text="Mật khẩu tạm thời:", font=(font_name, 9), fg=pal["sub"], bg=pal["card"]).pack(fill=tk.X, anchor=tk.W, padx=16)
        pw_row = tk.Frame(card, bg=pal["card"])
        pw_row.pack(fill=tk.X, padx=16, pady=(4, 8))
        tk.Label(
            pw_row, textvariable=pw_var,
            font=(font_name, 15, "bold"), fg=pal["fg"], bg=pal["entry_bg"], pady=4,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Button(
            pw_row, text="Sao chép", font=(font_name, 8, "bold"),
            fg="#FFFFFF", bg=pal["accent"], activebackground=pal["accent_hover"],
            relief=tk.FLAT, bd=0, padx=10, pady=6, cursor="hand2",
            command=lambda: copy_text(pw_var.get(), "Đã sao chép mật khẩu vào Clipboard!"),
        ).pack(side=tk.RIGHT, padx=(6, 0))
        tk.Button(
            pw_row, text="↻", font=(font_name, 10, "bold"),
            fg="#FFFFFF", bg=pal["accent"], activebackground=pal["accent_hover"],
            relief=tk.FLAT, bd=0, padx=9, pady=4, cursor="hand2",
            command=regen_password,
        ).pack(side=tk.RIGHT, padx=(6, 0))

        # Hiển thị IP LAN trực tiếp (hữu ích khi cứu hộ cùng mạng LAN/Wi-Fi trong WinPE)
        lan_row = tk.Frame(card, bg=pal["card"])
        lan_row.pack(fill=tk.X, padx=16, pady=(0, 8))
        tk.Label(lan_row, text="IP LAN:", font=(font_name, 8, "bold"), fg=pal["sub"], bg=pal["card"]).pack(side=tk.LEFT)
        tk.Label(lan_row, textvariable=lan_ip_var, font=(font_name, 8), fg=pal["fg"], bg=pal["card"]).pack(side=tk.LEFT, padx=(6, 0))

        tk.Button(
            card,
            text="Sao chép cả ID & Mật khẩu",
            font=(font_name, 9, "bold"),
            fg="#FFFFFF",
            bg=pal["accent"],
            activebackground=pal["accent_hover"],
            relief=tk.FLAT,
            bd=0,
            pady=7,
            cursor="hand2",
            command=lambda: copy_text(
                f"ID: {id_var.get()} | Pass: {pw_var.get()}",
                "Đã sao chép cả ID & Mật khẩu!",
            ),
        ).pack(fill=tk.X, padx=16, pady=(2, 14))

        # Khung phiên đang điều khiển trực tiếp
        sframe = tk.Frame(root, bg=pal["card"], highlightbackground="#2ECC71", highlightthickness=1)
        tk.Label(
            sframe, textvariable=session_banner_var,
            font=(font_name, 9, "bold"), fg="#2ECC71", bg=pal["card"], wraplength=320, justify=tk.CENTER,
        ).pack(fill=tk.X, padx=12, pady=(8, 6))
        tk.Button(
            sframe, text="Kết thúc phiên hỗ trợ",
            font=(font_name, 9, "bold"), fg="#FFFFFF", bg="#D9534F", activebackground="#C9302C",
            relief=tk.FLAT, bd=0, pady=6, cursor="hand2",
            command=lambda: disconnect_active_sessions(rotate_pw=True),
        ).pack(fill=tk.X, padx=16, pady=(0, 10))
        ui_refs["session_frame"] = sframe

        refresh_session_banner()
        adjust_window_size(center_first=False)

    # Menu tối giản
    menubar = tk.Menu(root)
    m_file = tk.Menu(menubar, tearoff=0)
    m_file.add_command(label="Thoát (Exit)", command=on_close_app)
    menubar.add_cascade(label="File", menu=m_file)

    m_opt = tk.Menu(menubar, tearoff=0)
    m_pw = tk.Menu(m_opt, tearoff=0)
    m_pw.add_radiobutton(label="4 chữ số", variable=pass_mode_var, value="4digits", command=regen_password)
    m_pw.add_radiobutton(label="5 chữ số", variable=pass_mode_var, value="5digits", command=regen_password)
    m_pw.add_radiobutton(label="8 ký tự (chữ + số)", variable=pass_mode_var, value="8alnum", command=regen_password)
    m_opt.add_cascade(label="Độ dài mật khẩu", menu=m_pw)
    m_opt.add_separator()
    m_opt.add_command(label="Cài đặt máy chủ Signaling...", command=open_server_settings_dialog)
    m_opt.add_command(label="Làm mới kết nối mạng (khi vừa bật Wi-Fi WinPE)", command=lambda: coord.restart_signaling())
    m_opt.add_command(label="Mở thư mục Nhật ký (Logs)", command=open_logs_folder)
    m_opt.add_separator()

    m_theme = tk.Menu(m_opt, tearoff=0)
    m_theme.add_radiobutton(label="Giao diện Tối (Dark)", variable=theme_var, value="dark", command=rebuild_ui)
    m_theme.add_radiobutton(label="Giao diện Sáng (Light)", variable=theme_var, value="light", command=rebuild_ui)
    m_opt.add_cascade(label="Giao diện", menu=m_theme)
    menubar.add_cascade(label="Options", menu=m_opt)

    m_help = tk.Menu(menubar, tearoff=0)
    m_help.add_command(label="About", command=show_about_dialog)
    menubar.add_cascade(label="Help", menu=m_help)
    root.config(menu=menubar)

    root.protocol("WM_DELETE_WINDOW", on_close_app)
    rebuild_ui()
    adjust_window_size(center_first=True)
    root.deiconify()
    _apply_win32_hwnd_icon(root, ico_path)
    root.after(60, lambda: _apply_win32_hwnd_icon(root, ico_path))
    root.after(250, lambda: _apply_win32_hwnd_icon(root, ico_path))

    # Khởi chạy mạng nền
    threading.Thread(target=coord.start, daemon=True, name="WinPENetStart").start()

    # Vòng lặp cập nhật hàng đợi Clipboard GUI & tự phát hiện khi WinPE vừa nhận IP Wi-Fi/LAN mới
    last_seen_ip = [lan_ip_var.get()]

    def _periodic_winpe_tick():
        try:
            engine.clipboard_mgr.process_gui_queue()
        except Exception:
            pass
        try:
            cur_ip = get_local_ip()
            if cur_ip != last_seen_ip[0]:
                prev_ip = last_seen_ip[0]
                last_seen_ip[0] = cur_ip
                lan_ip_var.set(cur_ip)
                # Nếu lúc mới mở trên WinPE chưa có mạng (127.0.0.1) rồi khách mới kết nối PENetwork Wi-Fi -> tự kết nối Signaling ngay!
                if prev_ip == "127.0.0.1" and cur_ip != "127.0.0.1":
                    xp_log(f"[WinPE] Phát hiện mạng mới ({cur_ip}), tự động kết nối lại Signaling!", base_dir=storage_dir)
                    coord.restart_signaling()
        except Exception:
            pass
        root.after(400, _periodic_winpe_tick)

    root.after(400, _periodic_winpe_tick)
    root.mainloop()


def _selftest():
    """Chế độ tự kiểm thử nhanh sau khi đóng gói .exe."""
    from xp_host import xp_capture, xp_crypto
    st_dir = get_winpe_storage_dir()
    hw, hw_fmt, _ = compute_and_seed_winpe_hwid(st_dir)
    assert len(hw) == 12 and hw.isdigit(), f"Invalid HWID: {hw}"
    raw_frame = xp_capture._RawBGRXFrame(64, 48, b"\x20\x60\xa0\x00" * (64 * 48))
    jpg = xp_capture.encode_pil_jpeg(raw_frame, quality=80, quality_mode="quality")
    assert jpg.startswith(b"\xff\xd8") and jpg.endswith(b"\xff\xd9"), "JPEG encode failed"
    enc = xp_crypto.encrypt_payload(b"winpe_ok", "1234")
    dec = xp_crypto.decrypt_payload(enc, "1234")
    assert dec == b"winpe_ok", "Crypto selftest failed"
    ico_ok = bool(_find_bundled_resource("app_icon.ico"))
    png_ok = bool(_find_bundled_resource("app_icon.png"))
    assert ico_ok and png_ok, f"Missing bundled icon files: ico={ico_ok}, png={png_ok}"
    print(f"WINPE_SELFTEST_OK hwid={hw_fmt} crypto={xp_crypto.get_crypto_backend()} icons=ok")
    sys.exit(0)


def main():
    if "--selftest" in [a.lower() for a in sys.argv[1:]]:
        _selftest()
    # Nếu chạy trên Windows thường (không phải WinPE) và chưa có quyền Admin, thử nâng quyền nhẹ nhàng
    # (trên WinPE thì mọi tiến trình đã mặc định là SYSTEM/Admin và không cần dịch vụ Appinfo UAC)
    if sys.platform == "win32" and not is_winpe_environment() and "--no-elevate" not in sys.argv:
        try:
            if not ctypes.windll.shell32.IsUserAnAdmin():
                is_comp = getattr(sys, "frozen", False) or ("__compiled__" in globals()) or hasattr(sys, "__compiled__")
                outer = (
                    os.environ.get("EASY_WINPE_OUTER_EXE")
                    or os.environ.get("NUITKA_ONEFILE_BINARY")
                    or (sys.argv[0] if is_comp else sys.executable)
                )
                outer = os.path.abspath(outer)
                raw_args = (sys.argv[1:] if is_comp else sys.argv) + ["--no-elevate"]
                q_args = " ".join(f'"{a}"' if (" " in a and not a.startswith('"')) else a for a in raw_args)
                rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", outer, q_args, None, 1)
                if int(rc) > 32:
                    sys.exit(0)
        except Exception:
            pass

    # Chống mở trùng nhiều cửa sổ trên cùng máy WinPE
    if sys.platform == "win32":
        h_mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\EasyRemoteWinPEQuickSupportMutex")
        if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            user32 = ctypes.windll.user32
            for title in ("Easy QuickSupport (WinPE)", "Easy QuickSupport (Portable)"):
                hwnd = user32.FindWindowW(None, title)
                if hwnd:
                    user32.ShowWindow(hwnd, 9)
                    user32.SetForegroundWindow(hwnd)
                    break
            if h_mutex:
                ctypes.windll.kernel32.CloseHandle(h_mutex)
            sys.exit(0)

    run_winpe_quicksupport()


if __name__ == "__main__":
    main()
