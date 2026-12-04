import sys
import os
if sys.platform == "darwin":
    APP_FONT_NAME = "Helvetica"
elif sys.platform == "win32":
    APP_FONT_NAME = "Segoe UI"
else:
    APP_FONT_NAME = "DejaVu Sans"


def _preload_linux_ctk_fonts():
    """Cài đặt sẵn CustomTkinter_shapes_font.otf vào fontconfig TRƯỚC KHI nạp tkinter trên Linux.
    Nếu không nạp trước khi khởi tạo Tk/Xft, CustomTkinter vẽ chữ 'B'/'C' ở 4 góc bo tròn."""
    if not sys.platform.startswith("linux"):
        return
    if "--headless" in sys.argv or "--clipboard-agent" in sys.argv:
        return
    try:
        import shutil
        import subprocess
        candidates = []
        if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
            candidates.append(os.path.join(sys._MEIPASS, "customtkinter", "assets", "fonts"))
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        candidates.append(os.path.join(exe_dir, "app_internal", "customtkinter", "assets", "fonts"))
        try:
            import importlib.util
            spec = importlib.util.find_spec("customtkinter")
            if spec and spec.origin:
                candidates.append(os.path.join(os.path.dirname(spec.origin), "assets", "fonts"))
        except Exception:
            pass

        src_dir = next((d for d in candidates if os.path.isdir(d)), None)
        if not src_dir:
            return

        font_files = [
            os.path.join(src_dir, "CustomTkinter_shapes_font.otf"),
            os.path.join(src_dir, "Roboto", "Roboto-Regular.ttf"),
            os.path.join(src_dir, "Roboto", "Roboto-Medium.ttf"),
        ]
        home = os.path.expanduser("~")
        target_dirs = [
            os.path.join(home, ".local", "share", "fonts"),
            os.path.join(home, ".fonts"),
        ]
        copied_any = False
        for tdir in target_dirs:
            try:
                os.makedirs(tdir, exist_ok=True)
                for fp in font_files:
                    if not os.path.isfile(fp):
                        continue
                    dst = os.path.join(tdir, os.path.basename(fp))
                    if (not os.path.isfile(dst)) or (os.path.getsize(dst) != os.path.getsize(fp)):
                        shutil.copy2(fp, dst)
                        copied_any = True
            except Exception:
                pass

        marker = os.path.join(target_dirs[0], ".erd_ctk_fonts_cached_v1")
        if copied_any or not os.path.isfile(marker):
            try:
                subprocess.run(
                    ["fc-cache", "-f", target_dirs[0], target_dirs[1]],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=8,
                )
                with open(marker, "w", encoding="utf-8") as mf:
                    mf.write("ok\n")
            except Exception:
                pass
    except Exception:
        pass


_preload_linux_ctk_fonts()

import traceback
try:
    from utils.logger import get_log_filepath, migrate_legacy_logs, ensure_utf8_bom, install_crash_handlers, open_timestamped_log
    migrate_legacy_logs()
    crash_log_path = get_log_filepath("early_crash.log")
    _f = open_timestamped_log(crash_log_path)
    sys.stderr = _f
    sys.stdout = _f
    _raw_cmdline = " ".join(str(a) for a in sys.argv)
    if sys.platform == "win32":
        try:
            import ctypes as _ct_early
            _ct_early.windll.kernel32.GetCommandLineW.restype = _ct_early.c_wchar_p
            _raw_cmdline += " " + (_ct_early.windll.kernel32.GetCommandLineW() or "")
        except Exception:
            pass
    _early_role = (
        "Broker" if "--broker" in _raw_cmdline else
        "ClipboardAgent" if "--clipboard-agent" in _raw_cmdline else
        "CaptureWorker" if "--capture-worker" in _raw_cmdline else
        "HeadlessAgent" if "--headless" in _raw_cmdline else
        "ViewerChild" if "multiprocessing" in _raw_cmdline else
        "GUI"
    )
    install_crash_handlers(_early_role)
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S') if 'time' in globals() else 'Startup'}] Bắt đầu khởi chạy tiến trình ({_early_role}, PID={os.getpid()})...")
except:
    pass

from core.config import *

import platform

_is_old_win = platform.release() in ["7", "8", "8.1"]
EMOJI_FONT = (APP_FONT_NAME, 9)
EMOJI_FONT_BOLD = (APP_FONT_NAME, 9, "bold")
EMOJI_FONT_LARGE = (APP_FONT_NAME, 12, "bold")
EMOJI_FONT_10 = (APP_FONT_NAME, 10)
EMOJI_FONT_8_BOLD = (APP_FONT_NAME, 8, "bold")


def E(text):
    import sys
    if sys.platform == "darwin":
        return text
    if sys.platform != "win32" or platform.release() in ["7", "8", "8.1"]:
        mapping = {
            "📋": "▣", "📁": "≡", "📡": "⌂", "🔧": "¤",
            "🔄": "↻", "🔍": "⌕", "➕": "+", "❌": "✕"
        }
        for k, v in mapping.items():
            text = text.replace(k, v)
    return text

from core.i18n import _, load_language, get_available_languages, export_template, get_language_name

import socket
import logging

print("==== RUNNING APP VERSION: MAC_DEBUG_101 ====")

import threading
import queue
import json
import struct
import time
import mss
# pyrefly: ignore [missing-import]
from PIL import Image, ImageDraw, ImageTk
try:
    if sys.platform == "darwin":
        raise Exception("Disabled on macOS to prevent Tkinter runloop crash")
    # pyrefly: ignore [missing-import]
    import pystray
    # pyrefly: ignore [missing-import]
    from pystray import MenuItem as item
except Exception as e:
    print(f"Warning: pystray could not be loaded: {e}")
    pystray = None
    item = None

import random
import subprocess
import base64
import ctypes
if sys.platform == "win32":
    from ctypes import wintypes
import hashlib
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
import urllib.request
import urllib.parse

_is_child = False
if "--headless" in sys.argv or "--clipboard-agent" in sys.argv:
    _is_child = True
else:
    for arg in sys.argv:
        if "multiprocessing" in arg or arg == "-c":
            _is_child = True
            break
if _is_child and sys.platform == "darwin":
    try:
        import ctypes
        objc = ctypes.cdll.LoadLibrary('/usr/lib/libobjc.A.dylib')
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.sel_registerName.restype = ctypes.c_void_p
        msgSend = objc.objc_msgSend
        msgSend.restype = ctypes.c_void_p
        msgSend.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        NSApplication = objc.objc_getClass(b'NSApplication')
        sharedApplication = objc.sel_registerName(b'sharedApplication')
        app = msgSend(NSApplication, sharedApplication)
        setActivationPolicy = objc.sel_registerName(b'setActivationPolicy:')
        msgSend_policy = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int)(msgSend)
        msgSend_policy(app, setActivationPolicy, 2)
    except Exception:
        pass

import tkinter as tk
import sys
if sys.platform == 'darwin':
    try:
        from tkmacosx import Button as MacButton
        class CustomMacButton(MacButton):
            def __init__(self, master=None, cnf={}, **kw):
                if 'borderless' not in kw:
                    kw['borderless'] = 1
                if 'pady' in kw:
                    kw.pop('pady')
                if 'padx' in kw:
                    kw.pop('padx')
                if 'width' in kw:
                    try:
                        w = int(kw['width'])
                        if w < 100:
                            kw['width'] = w * 9
                    except:
                        pass
                if 'height' in kw:
                    try:
                        h = int(kw['height'])
                        if h < 10:
                            kw['height'] = h * 20
                    except:
                        pass
                super().__init__(master, cnf, **kw)
        tk.Button = CustomMacButton
    except ImportError:
        pass
from tkinter import messagebox, ttk
import sys

from core.clipboard_agent import ClipboardSyncManager, clipboard_sync_manager, run_clipboard_agent_mode
from core.host import encrypt_text, decrypt_text
try:
    from host_build_flag import HOST_ONLY_BUILD, QUICKSUPPORT_BUILD
except Exception:
    HOST_ONLY_BUILD = False
    QUICKSUPPORT_BUILD = False
if HOST_ONLY_BUILD or QUICKSUPPORT_BUILD:
    run_client_viewer_loop = None
else:
    from core.viewer import run_client_viewer_loop

# Monkey-patch tk.Toplevel.geometry de tu dong ty le kich thuoc theo DPI Scale
_orig_toplevel_geometry = tk.Toplevel.geometry
def _scaled_toplevel_geometry(self, newGeometry=None):
    if newGeometry is None:
        return _orig_toplevel_geometry(self)
    try:
        import re
        m = re.match(r'^(\d+)x(\d+)(?:\+([+-]?\d+)\+([+-]?\d+))?$', newGeometry)
        if m:
            w = int(m.group(1))
            h = int(m.group(2))
            x = m.group(3)
            y = m.group(4)
            scale = self.winfo_fpixels('1i') / 96.0
            sw = int(w * scale)
            sh = int(h * scale)
            if x is not None and y is not None:
                adj_x = int(x) - (sw - w) // 2
                adj_y = int(y) - (sh - h) // 2
                newGeometry = f"{sw}x{sh}+{adj_x}+{adj_y}"
            else:
                newGeometry = f"{sw}x{sh}"
    except Exception as e:
        pass
    return _orig_toplevel_geometry(self, newGeometry)

tk.Toplevel.geometry = _scaled_toplevel_geometry

from gui.window_icon import install_toplevel_app_icon, set_dialog_app_icon
install_toplevel_app_icon()


if HOST_ONLY_BUILD or QUICKSUPPORT_BUILD:
    pygame = None
else:
    import pygame
import sys
import os
import traceback

if sys.stdout is None:
    sys.stdout = open(os.devnull, 'w')
if sys.stderr is None:
    sys.stderr = open(os.devnull, 'w')

if sys.stdout is not None and hasattr(sys.stdout, 'reconfigure'):
    try: sys.stdout.reconfigure(encoding='utf-8', errors='backslashreplace')
    except: pass
if sys.stderr is not None and hasattr(sys.stderr, 'reconfigure'):
    try: sys.stderr.reconfigure(encoding='utf-8', errors='backslashreplace')
    except: pass

def handle_exception(exc_type, exc_value, exc_traceback):
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc_value, exc_traceback)
        return
    # In ra stderr (để hiển thị trên terminal hoặc gui.log)
    try:
        sys.__excepthook__(exc_type, exc_value, exc_traceback)
    except Exception:
        pass
    # Ghi vào Logs/crash.log và Logs/system_crash.log với UTF-8 BOM
    try:
        from utils.logger import log_system_crash
        tb_str = "".join(traceback.format_exception(exc_type, exc_value, exc_traceback))
        log_system_crash(
            title=f"Uncaught Exception in App Main Thread ({exc_type.__name__}: {exc_value})",
            role="AppMain",
            pid=os.getpid(),
            details=tb_str,
        )
    except Exception:
        pass

sys.excepthook = handle_exception

import builtins
import re
_orig_print = builtins.print
_TIMESTAMP_REGEX = re.compile(r"^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\]")

def print_with_timestamp(*args, **kwargs):
    """
    In với tiền tố [YYYY-MM-DD HH:MM:SS] ở đầu mỗi dòng log.
    Đảm bảo UTF-8 không bao giờ bị lỗi font (không dùng backslashreplace).
    Flush ngay lập tức để log hiển thị unbuffered trong file.
    """
    target_file = kwargs.get('file', sys.stdout)
    sep = kwargs.get('sep', ' ')
    end = kwargs.get('end', '\n')
    now_str = time.strftime("[%Y-%m-%d %H:%M:%S]")
    
    if args:
        raw_msg = sep.join(str(a) for a in args)
    else:
        raw_msg = ""
        
    lines = raw_msg.split('\n')
    formatted_lines = []
    for line in lines:
        if line.strip():
            if _TIMESTAMP_REGEX.match(line.strip()):
                formatted_lines.append(line)
            else:
                formatted_lines.append(f"{now_str} {line}")
        else:
            formatted_lines.append(line)
    final_msg = '\n'.join(formatted_lines)
    
    try:
        _orig_print(final_msg, **kwargs)
    except UnicodeEncodeError:
        try:
            if hasattr(target_file, 'buffer') and target_file.buffer:
                target_file.buffer.write((final_msg + end).encode('utf-8', errors='replace'))
            else:
                _orig_print(final_msg.encode('utf-8', errors='replace').decode('utf-8', errors='ignore'), **kwargs)
        except Exception:
            pass
    except Exception:
        pass
        
    try:
        if target_file and hasattr(target_file, 'flush'):
            target_file.flush()
    except Exception:
        pass

builtins.print = print_with_timestamp
print = print_with_timestamp

# Chuyển thư mục làm việc về thư mục chứa file thực thi (.exe hoặc .py) để tránh lỗi đọc/ghi file cấu hình khi khởi động cùng Windows
if sys.platform != "win32":
    try:
        import os
        os.umask(0) # Đảm bảo file cấu hình tạo bởi root (systemd) có quyền rw-rw-rw-
    except:
        pass
if getattr(sys, 'frozen', False) or hasattr(sys, '__compiled__') or ("__compiled__" in globals()):
    app_dir = os.path.dirname(os.path.abspath(sys.executable))
else:
    app_dir = os.path.dirname(os.path.abspath(__file__))
os.chdir(app_dir)

is_compiled = getattr(sys, 'frozen', False) or hasattr(sys, '__compiled__') or ("__compiled__" in globals())

# Hỗ trợ DPI High-Scaling trên Windows 10/11 để tránh chữ mờ và co giãn sai tỉ lệ cửa sổ
if sys.platform == "win32":
    try:
        import ctypes
        # Dùng PROCESS_SYSTEM_DPI_AWARE (1) thay vì (2) để tránh lỗi trắng khối giao diện
        # (white box glitch) do driver Intel UHD (UHD 730 trên Windows Server) gây ra với Tkinter/GDI
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except:
            pass

from utils.logger import get_log_filepath, log_file_transfer, log_debug, log_activity

# Pygame CE drop-in compatibility
# In pygame-ce, it is still imported as pygame.

# Remote Desktop Ports (Avoid 80/443 to prevent Router Web UI collision)

# LAN Discovery (UDP Broadcast) - Cho phép các máy trong cùng mạng LAN tự phát hiện nhau
LAN_BEACON_INTERVAL = 5  # Gửi beacon mỗi 5 giây
LAN_OFFLINE_TIMEOUT = 15  # Coi là offline nếu không nhận beacon trong 15 giây

# Host Controllers

# Button mapping for mouse clicks


from utils.input_simulator import send_input_keyboard_event, send_input_mouse_click, send_input_mouse_scroll, send_input_mouse_move

from network.crypto import get_crypto_key, encrypt_payload, decrypt_payload
from network.socket_utils import socket_passwords, APP_KEY, force_close_socket, send_msg, recv_msg, recv_exact

from gui.themes import get_theme_palette
from utils.hwid import get_hwid, get_local_ip, get_public_ip, get_public_ipv6

from network.upnp import attempt_upnp_forward            
# Get Public IPv6 address

# Get Public IP address


from utils.clipboard_api import (ENABLE_CLIPBOARD_SYNC, set_clipboard_dword_format, setup_clipboard_exclusions, 
                                get_clipboard_files, set_clipboard_files, get_clipboard_text, set_clipboard_text)

from gui.components import PremiumProgressBar, get_file_icon_as_image, ClassicCopyDialog, ProgressDialog, ConfirmDialog, ToolTip, InfoDialog, setup_dialog_keyboard
from core.clipboard_agent import ClipboardSyncManager, clipboard_sync_manager, run_clipboard_agent_mode, run_clipboard_agent_mode

from core.host import HostMixin, check_desktop_change
from core.network_manager import NetworkMixin
from pclist import SavedListMixin, get_computers_xml_path, get_app_data_dir, get_app_base_dir, _XML_FILE_LOCK, _atomic_write_xml

_ACTIVE_UI_APP = None
_ORIG_TK_MISC_AFTER = tk.Misc.after
_ORIG_TK_MISC_AFTER_CANCEL = tk.Misc.after_cancel


def _threadsafe_tk_misc_after(widget_self, ms, func=None, *args):
    """Bọc thread-safe toàn cục cho mọi tk.Tk / tk.Toplevel / tk.Widget:
    Ngăn luồng phụ gọi thẳng vào tcl86t.dll / _tkinter.pyd qua dialog.after() hay widget.after()."""
    app = _ACTIVE_UI_APP
    if app is not None:
        main_th = getattr(app, "_main_thread", None)
        if main_th is not None and threading.current_thread() is not main_th:
            if func is None:
                time.sleep(max(0.0, float(ms) / 1000.0))
                return None
            q = getattr(app, "_ui_call_queue", None)
            if q is not None:
                q.put((widget_self, ms, func, args))
                return "bg_queued"
    try:
        return _ORIG_TK_MISC_AFTER(widget_self, ms, func, *args)
    except Exception:
        if func is not None and app is not None:
            q = getattr(app, "_ui_call_queue", None)
            if q is not None:
                q.put((widget_self, ms, func, args))
        return "bg_queued"


def _threadsafe_tk_misc_after_cancel(widget_self, id):
    if not id or id == "bg_queued":
        return
    app = _ACTIVE_UI_APP
    if app is not None:
        main_th = getattr(app, "_main_thread", None)
        if main_th is not None and threading.current_thread() is not main_th:
            q = getattr(app, "_ui_call_queue", None)
            if q is not None:
                q.put((widget_self, 0, lambda w=widget_self, i=id: _threadsafe_tk_misc_after_cancel(w, i), ()))
                return
    try:
        _ORIG_TK_MISC_AFTER_CANCEL(widget_self, id)
    except Exception:
        pass


tk.Misc.after = _threadsafe_tk_misc_after
tk.Misc.after_cancel = _threadsafe_tk_misc_after_cancel


class UnifiedApp(tk.Tk, HostMixin, NetworkMixin, SavedListMixin):
    def after(self, ms, func=None, *args):
        """
        Thread-safe wrapper cho tk.Tk.after:
        Khi một background thread gọi self.after(ms, func, *args), tuyệt đối KHÔNG gọi trực tiếp
        self.tk.createcommand trên luồng phụ (vì tcl86t.dll không thread-safe, dễ gây lỗi
        'RuntimeError: main thread is not in main loop' hoặc sập C-level 0xC0000005 / 0xC0000409 Tcl_AsyncDelete).
        Thay vào đó, đẩy vào hàng đợi _ui_call_queue để luồng chính (Main Thread) thực thi an toàn.
        """
        return _threadsafe_tk_misc_after(self, ms, func, *args)

    def after_cancel(self, id):
        _threadsafe_tk_misc_after_cancel(self, id)

    def _drain_ui_call_queue(self):
        q = getattr(self, "_ui_call_queue", None)
        if q is not None:
            processed = 0
            while processed < 64:
                try:
                    item = q.get_nowait()
                except queue.Empty:
                    break
                processed += 1
                try:
                    if len(item) == 4:
                        target_w, ms, func, args = item
                    else:
                        target_w = self
                        ms, func, args = item
                    if target_w is not None and target_w is not self:
                        try:
                            if not target_w.winfo_exists():
                                continue
                        except Exception:
                            continue
                    sched_w = target_w if target_w is not None else self
                    if not ms or int(ms) <= 0:
                        func(*args)
                    else:
                        _ORIG_TK_MISC_AFTER(sched_w, int(ms), func, *args)
                except Exception as cb_err:
                    try:
                        from utils.logger import log_system_crash
                        log_system_crash(
                            title=f"Exception in Background-Queued UI Callback ({type(cb_err).__name__}: {cb_err})",
                            role="GUI_Queue",
                            pid=os.getpid(),
                            details=traceback.format_exc(),
                        )
                    except Exception:
                        pass
        try:
            _ORIG_TK_MISC_AFTER(self, 20, self._drain_ui_call_queue)
        except Exception:
            pass

    def __init__(self):
        global _ACTIVE_UI_APP
        self._main_thread = threading.current_thread()
        self._ui_call_queue = queue.Queue()
        _ACTIVE_UI_APP = self
        super().__init__()
        try:
            _ORIG_TK_MISC_AFTER(self, 20, self._drain_ui_call_queue)
        except Exception:
            pass
        
        # Đảm bảo reset trạng thái BlockInput và màn hình che phủ khi app mới khởi động
        try:
            import ctypes
            ctypes.windll.user32.BlockInput(False)
            print("[App] Reset BlockInput to False on startup.")
        except:
            pass
        
        # Check headless flag (run in Session 0 / background service mode)
        # Capture-worker (broker architecture): chay nhu headless nhung KHONG mo
        # mang phia viewer; thay vao do noi toi broker qua IPC noi bo.
        self.is_capture_worker = "--capture-worker" in sys.argv
        self.is_headless = ("--headless" in sys.argv) or self.is_capture_worker
        self.is_quicksupport = is_quicksupport_mode()
        self.is_host_only = is_host_only_mode() or self.is_quicksupport
        
        # Tạm ẩn cửa sổ trắng trong lúc khởi tạo giao diện
        self.withdraw()
            
        try:
            from utils.logger import ensure_utf8_bom, get_log_filepath, install_tkinter_exception_hook, open_timestamped_log
            log_filename = "agent.log" if self.is_headless else "gui.log"
            log_path = get_log_filepath(log_filename)
            sys.stdout = open_timestamped_log(log_path)
            sys.stderr = sys.stdout
        except Exception:
            pass

        try:
            mode_name = "headless" if self.is_headless else ("quicksupport" if self.is_quicksupport else ("host" if self.is_host_only else "GUI"))
            try:
                from utils.logger import install_tkinter_exception_hook
                install_tkinter_exception_hook(self, role_name=mode_name)
            except Exception:
                pass
            print(f"\n--- App started in {mode_name} mode at {time.strftime('%Y-%m-%d %H:%M:%S')} (PID: {os.getpid()}) ---")
            
            # Run diagnostics check for both GUI and Headless clients
            try:
                import getpass
                username = getpass.getuser()
                print(f"[Diagnostics] Process running under user: {username}")
                
                if sys.platform == "win32":
                    import win32con
                    import win32api, win32security, winreg
                    
                    h_token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
                    sid_info = win32security.GetTokenInformation(h_token, win32security.TokenIntegrityLevel)
                    sid = sid_info[0] if sid_info else None
                    il_name = "Unknown"
                    il = 0
                    if sid:
                        try:
                            il = sid.GetSubAuthority(0)
                            if il == 0x0000: il_name = "Untrusted"
                            elif il == 0x1000: il_name = "Low"
                            elif il == 0x2000: il_name = "Medium"
                            elif il == 0x3000: il_name = "High"
                            elif il >= 0x4000: il_name = "System"
                        except Exception as e_sub:
                            print(f"[Diagnostics] GetSubAuthority failed: {e_sub}")
                    print(f"[Diagnostics] Integrity Level: {il_name} ({hex(il) if sid else 'N/A'})")
                    
                    # Token UIAccess Status
                    try:
                        import ctypes
                        from ctypes import wintypes
                        ADVAPI32 = ctypes.WinDLL('advapi32', use_last_error=True)
                        GetTokenInformation = ADVAPI32.GetTokenInformation
                        GetTokenInformation.argtypes = [
                            wintypes.HANDLE,
                            ctypes.c_int,
                            ctypes.c_void_p,
                            wintypes.DWORD,
                            ctypes.POINTER(wintypes.DWORD)
                        ]
                        GetTokenInformation.restype = wintypes.BOOL
                        
                        uia_val = ctypes.c_ulong(0)
                        ret_len = wintypes.DWORD(0)
                        res = GetTokenInformation(
                            int(h_token),
                            26, # TokenUIAccess
                            ctypes.byref(uia_val),
                            ctypes.sizeof(uia_val),
                            ctypes.byref(ret_len)
                        )
                        if res:
                            print(f"[Diagnostics] Token UIAccess Status: {'Enabled' if uia_val.value else 'Disabled'}")
                        else:
                            print(f"[Diagnostics] GetTokenInformation for UIAccess failed: {ctypes.get_last_error()}")
                    except Exception as uia_err:
                        print(f"[Diagnostics] UIAccess check error: {uia_err}")
                    
                    reg_path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System"
                    try:
                        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, reg_path, 0, winreg.KEY_READ)
                        posd, reg_t = winreg.QueryValueEx(key, "PromptOnSecureDesktop")
                        ssas, reg_t = winreg.QueryValueEx(key, "SoftwareSASGeneration")
                        winreg.CloseKey(key)
                        print(f"[Diagnostics] Registry: PromptOnSecureDesktop = {posd}, SoftwareSASGeneration = {ssas}")
                    except Exception as ree:
                        print(f"[Diagnostics] Registry read failed: {ree}")
                    
                    # Query Windows SCM Service status directly via Win32 API (fast, no schtasks/shell spawn)
                    def _diag_scm_service():
                        try:
                            import ctypes
                            from ctypes import wintypes
                            advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
                            advapi32.OpenSCManagerW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
                            advapi32.OpenSCManagerW.restype = wintypes.HANDLE
                            advapi32.OpenServiceW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD]
                            advapi32.OpenServiceW.restype = wintypes.HANDLE
                            advapi32.QueryServiceStatus.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD * 7)]
                            advapi32.QueryServiceStatus.restype = wintypes.BOOL
                            advapi32.CloseServiceHandle.argtypes = [wintypes.HANDLE]
                            advapi32.CloseServiceHandle.restype = wintypes.BOOL

                            svc_name = "EasyRemoteDesktopHostService" if getattr(self, "is_host_only", False) else "EasyRemoteDesktopService"
                            h_scm = advapi32.OpenSCManagerW(None, None, 0x0001)  # SC_MANAGER_CONNECT
                            if h_scm:
                                try:
                                    h_svc = advapi32.OpenServiceW(h_scm, svc_name, 0x0004)  # SERVICE_QUERY_STATUS
                                    if h_svc:
                                        try:
                                            st = (wintypes.DWORD * 7)()
                                            if advapi32.QueryServiceStatus(h_svc, ctypes.byref(st)):
                                                print(f"[Diagnostics] Windows Service {svc_name}: CurrentState={st[1]}")
                                        finally:
                                            advapi32.CloseServiceHandle(h_svc)
                                    else:
                                        print(f"[Diagnostics] Windows Service {svc_name}: not installed (err={ctypes.get_last_error()})")
                                finally:
                                    advapi32.CloseServiceHandle(h_scm)
                        except Exception as te:
                            print(f"[Diagnostics] Failed to query SCM service: {te}")
                    if not getattr(self, "is_quicksupport", False):
                        threading.Thread(target=_diag_scm_service, name="DiagSCMService", daemon=True).start()
            except Exception as de:
                print(f"[Diagnostics] Diagnostics gathering failed: {de}")
        except Exception as e:
            pass

        if self.is_capture_worker:
            # Fast path: bo UI/diagnostics de worker Winlogon kip man Signing out.
            # Khong sinh/ghi de session_pass.txt — neu worker ghi de, GUI hien mat khau A
            # con broker doc mat khau B → handshake "khong giai ma duoc".
            self.my_password = ""
            pass_path = os.path.join(get_app_data_dir(), "session_pass.txt")
            try:
                if os.path.exists(pass_path):
                    with open(pass_path, "r", encoding="utf-8-sig") as f:
                        self.my_password = f.read().strip()
            except Exception:
                pass
            self.fixed_password = ""
            try:
                self.fixed_password = self.load_fixed_password_from_xml() or ""
            except Exception:
                pass
            self.running_server = True
            self.active_clients = {}
            self.active_viewers = []
            self.server_socket = None
            self._capture_origin = (0, 0)
            print("[Worker] Fast-start: skip UI, connect broker now")
            if clipboard_sync_manager:
                try:
                    clipboard_sync_manager.register_app(self)
                    print("[Worker] Clipboard UpPipe/cancel listener da bat (fast-start).")
                except Exception as e:
                    print(f"[Worker] Clipboard register_app: {e}")
            import core.broker
            threading.Thread(target=core.broker.run_capture_worker, args=(self,), daemon=True).start()
            return
        
        # Thiết lập icon cho cửa sổ chính
        try:
            if sys.platform == "win32":
                import ctypes
                myappid = 'easy.remotedesktop.p2p.1.0'
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(myappid)
                
            icon_ico_path = os.path.join(app_dir, "app_icon.ico")
            icon_ico_path_alt = os.path.join(app_dir, "app.ico")
            icon_png_path = os.path.join(app_dir, "app_icon.png")
            
            if sys.platform == "win32" and os.path.exists(icon_ico_path):
                self.iconbitmap(icon_ico_path)
            elif sys.platform == "win32" and os.path.exists(icon_ico_path_alt):
                self.iconbitmap(icon_ico_path_alt)
            elif os.path.exists(icon_png_path):
                try:
                    icon_img = tk.PhotoImage(file=icon_png_path)
                except Exception:
                    icon_img = ImageTk.PhotoImage(Image.open(icon_png_path))
                self.iconphoto(True, icon_img)
                self._app_icon_img = icon_img  # Giữ reference tránh GC
        except Exception as e:
            print(f"[App] Lỗi thiết lập icon cửa sổ: {e}")
        
        # Register app instance to ClipboardSyncManager
        if clipboard_sync_manager:
            clipboard_sync_manager.register_app(self)
        
        # Window attributes
        if getattr(self, "is_quicksupport", False):
            title_text = "Easy QuickSupport"
        elif getattr(self, "is_host_only", False):
            title_text = "Easy Remote Desktop Host"
        else:
            title_text = "Easy Remote Desktop"
        # Host never runs as Android client; skip Android title decoration.
        if not (HOST_ONLY_BUILD or getattr(self, "is_host_only", False)):
            try:
                is_android = 'ANDROID_ARGUMENT' in os.environ or 'ANDROID_BOOTLOGO' in os.environ
                try:
                    if hasattr(sys, 'getandroidapilevel'):
                        is_android = True
                except: pass
                
                if is_android:
                    serial = ""
                    try:
                        with open("/sys/block/mmcblk0/device/serial", "r") as f:
                            serial = f.read().strip()
                            if serial.startswith("0x"):
                                serial = serial[2:]
                    except Exception:
                        pass
                    if serial:
                        title_text += f" - MC-Android {serial}"
            except Exception:
                pass
        self.title(title_text)
        self.resizable(False, False)
        
        # Shutdown listener for closing client cleanly
        if sys.platform == "win32":
            try:
                import win32gui, win32con, win32api

                def WndProc(hwnd, msg, wparam, lparam):
                    if msg == win32con.WM_QUERYENDSESSION:
                        # 0x80000000 is ENDSESSION_LOGOFF (Signing Out giu viewer)
                        if not (lparam & 0x80000000):
                            print("[Host] System Shutdown/Restart query detected (WM_QUERYENDSESSION)!")
                            try:
                                from core.broker import notify_broker_power_event
                                notify_broker_power_event("shutdown")
                            except Exception:
                                pass
                            if not getattr(self, "is_service_active", False):
                                try:
                                    from network.socket_utils import socket_passwords, send_msg
                                    from core.clipboard_agent import clipboard_sync_manager
                                    import json
                                    if clipboard_sync_manager:
                                        clipboard_sync_manager.clear_local_and_notify_peers()
                                    msg_bytes = json.dumps({"type": "host_shutdown"}).encode('utf-8')
                                    for conn in list(socket_passwords.keys()):
                                        try:
                                            send_msg(conn, msg_bytes, socket_passwords[conn])
                                        except Exception:
                                            pass
                                except Exception:
                                    pass
                        # Luôn trả về 1 (TRUE) để Windows tiến hành Restart/Shutdown trơn tru, không bị kẹt ở màn hình BSDR
                        return 1

                    elif msg == win32con.WM_ENDSESSION:
                        if not (lparam & 0x80000000):
                            if wparam:
                                print("[Host] WM_ENDSESSION: System confirmed shutdown/restart. Cleaning up...")
                                try:
                                    from core.broker import notify_broker_power_event
                                    notify_broker_power_event("shutdown")
                                except Exception:
                                    pass
                                if not getattr(self, "is_service_active", False):
                                    try:
                                        from network.socket_utils import socket_passwords, send_msg
                                        import json
                                        msg_bytes = json.dumps({"type": "host_shutdown"}).encode('utf-8')
                                        for conn in list(socket_passwords.keys()):
                                            try:
                                                send_msg(conn, msg_bytes, socket_passwords[conn])
                                            except Exception:
                                                pass
                                    except Exception:
                                        pass
                        return 0
                    return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)

                self._shutdown_wnd_proc = WndProc
                wc = win32gui.WNDCLASS()
                wc.lpfnWndProc = WndProc
                wc.lpszClassName = "AntigravityShutdownListener"
                wc.hInstance = win32api.GetModuleHandle(None)
                try: win32gui.RegisterClass(wc)
                except: pass
                self.shutdown_hwnd = win32gui.CreateWindow(
                    wc.lpszClassName, title_text, 0, 0, 0, 0, 0, 0, 0, wc.hInstance, None
                )
            except Exception as e:
                print(f"[Host] Failed to setup shutdown listener: {e}")
        elif sys.platform.startswith("linux") or sys.platform == "darwin":
            try:
                import signal
                def handle_sigterm(signum, frame):
                    print(f"[Host] System Shutdown/Restart detected (signal {signum})!")
                    try:
                        from network.socket_utils import socket_passwords, send_msg
                        from core.clipboard_agent import clipboard_sync_manager
                        import json
                        if clipboard_sync_manager:
                            clipboard_sync_manager.clear_local_and_notify_peers()
                        for conn in list(socket_passwords.keys()):
                            try:
                                send_msg(conn, json.dumps({"type": "host_shutdown"}).encode('utf-8'), socket_passwords[conn])
                            except: pass
                    except: pass
                    import time
                    time.sleep(1)
                    sys.exit(0)
                signal.signal(signal.SIGTERM, handle_sigterm)
                signal.signal(signal.SIGHUP, handle_sigterm)
            except Exception as e:
                print(f"[Host] Failed to setup Linux shutdown listener: {e}")
        
        # Cờ trạng thái chống mở nhiều cửa sổ điều khiển cùng lúc
        self.is_client_connected = False
        
        # Load saved window position or center it
        self.config_file = os.path.join(get_app_data_dir(), "window_config.json")
        self.last_normal_geometry = None
        self.bind("<Configure>", self.on_window_configure)
        self.load_window_position()
        # Load language setting
        self.current_lang = tk.StringVar(value="vi")
        try:
            if os.path.exists(self.config_file):
                with open(self.config_file, "r") as f:
                    cfg = json.load(f)
                    saved_lang = cfg.get("language", "vi")
                    self.current_lang.set(saved_lang)
                    load_language(saved_lang)
        except:
            pass

        # Load quality mode setting (quality = Chất lượng 4K, speed = Tốc độ)
        self.quality_mode = tk.StringVar(value="quality")
        self.disclaimer_accepted = False
        try:
            if os.path.exists(self.config_file):
                with open(self.config_file, "r") as f:
                    cfg = json.load(f)
                    self.quality_mode.set(cfg.get("quality_mode", "quality"))
                    self.disclaimer_accepted = bool(cfg.get("disclaimer_accepted", False))
        except:
            pass
        
        # Migrate old JSON list (in app main dir only) to new encrypted XML format
        old_json_file = os.path.join(get_app_base_dir(), "saved_computers.json")
        new_xml_file = get_computers_xml_path()
        if os.path.exists(old_json_file) and not os.path.exists(new_xml_file):
            try:
                with open(old_json_file, "r", encoding="utf-8") as f:
                    old_data = json.load(f)
                
                import xml.etree.ElementTree as ET
                root = ET.Element("computers")
                for comp in old_data:
                    comp_node = ET.SubElement(root, "computer")
                    
                    name_node = ET.SubElement(comp_node, "name")
                    name_node.text = encrypt_text(comp.get("name", ""))
                    
                    id_node = ET.SubElement(comp_node, "id")
                    id_node.text = encrypt_text(comp.get("id", ""))
                    
                    pass_node = ET.SubElement(comp_node, "password")
                    pass_node.text = encrypt_text(comp.get("password", ""))
                
                tree = ET.ElementTree(root)
                with _XML_FILE_LOCK:
                    _atomic_write_xml(tree, new_xml_file)
                os.remove(old_json_file)
                print("[Migration] Đã chuyển đổi thành công danh sách máy tính sang XML mã hóa!")
            except Exception as e:
                print(f"[Migration] Lỗi chuyển đổi: {e}")
        
        from gui.themes import setup_app_theme
        setup_app_theme(self, self.config_file)
        
        self.my_id_clean, self.my_id_formatted, self.my_macs = get_hwid()
        try:
            from utils.hwid import save_hwid
            save_hwid(self.my_id_clean)
        except Exception:
            pass
        
        # Check if background host (broker / scheduled task) is actually running.
        # Installed copies must NOT assume this — otherwise GUI skips TCP 12345,
        # registers {HWID}_12346, and never appears online.
        self.is_service_active = False
        if not self.is_headless:
            exe_path = sys.argv[0] if (sys.argv and sys.argv[0]) else sys.executable
            exe_path_abs = os.path.abspath(exe_path).lower()
            if sys.platform != "win32":
                if "/opt/p2p_remote" in exe_path_abs:
                    self.is_service_active = True
            elif sys.platform == "win32":
                if not getattr(self, "is_quicksupport", False):
                    self.ensure_host_background_agent()
                self.is_service_active = self.check_if_service_active()
                print(f"[Host GUI] Background host running: {self.is_service_active}")

        # Load or generate password
        if self.is_headless:
            self.my_password = str(random.randint(1000, 9999))
            try:
                pass_path = os.path.join(get_app_data_dir(), "session_pass.txt")
                with open(pass_path, "w", encoding="utf-8") as f:
                    f.write(self.my_password)
                print(f"[Host Service] Generated and saved session password to {pass_path}")
            except Exception as e:
                print(f"[Host Service] Failed to save session password: {e}")
        else:
            if getattr(self, "is_service_active", False):
                global BOUND_PORT
                BOUND_PORT = 12346 # Prevent using port 12345 to avoid conflicting with the service
                import core.config; core.config.BOUND_PORT = 12346
                import core.network_manager; core.network_manager.BOUND_PORT = 12346
                import core.host; core.host.BOUND_PORT = 12346
            # Mỗi lần mở GUI: mật khẩu kết nối mới. Broker đọc lại session_pass.txt lúc handshake.
            self.my_password = str(random.randint(1000, 9999))
            try:
                pass_path = os.path.join(get_app_data_dir(), "session_pass.txt")
                with open(pass_path, "w", encoding="utf-8") as f:
                    f.write(self.my_password)
                print(f"[Host GUI] New session password saved to {pass_path}")
            except Exception as e:
                print(f"[Host GUI] Failed to save session password: {e}")
        # Migrate old fixed_password.txt (in app main dir only) to XML if it exists
        self.fixed_password = ""
        if not getattr(self, "is_quicksupport", False):
            old_fp_file = os.path.join(get_app_base_dir(), "fixed_password.txt")
            if os.path.exists(old_fp_file):
                try:
                    with open(old_fp_file, "r", encoding="utf-8") as f:
                        encrypted = f.read().strip()
                        if encrypted:
                            self.fixed_password = decrypt_text(encrypted)
                    if self.fixed_password:
                        self.save_fixed_password_to_xml(self.fixed_password)
                    os.remove(old_fp_file)
                    print("[Migration] Đã di trú mật khẩu cố định sang saved_computers.xml và xóa tệp cũ!")
                except Exception as e:
                    print(f"[Config] Lỗi di trú mật khẩu cố định: {e}")
            else:
                self.fixed_password = self.load_fixed_password_from_xml()

        # Đồng bộ tức thời mật khẩu phiên & mật khẩu cố định xuống RAM của Broker (Session 0) khi mở GUI (KHÔNG ghi đè saved_computers.xml)
        if not self.is_headless and sys.platform == "win32":
            _is_qs_init = getattr(self, "is_quicksupport", False)
            def _sync_broker_init_pw(sp=self.my_password, fp=None if _is_qs_init else (self.fixed_password or "")):
                try:
                    from core.broker import notify_broker_password_update
                    notify_broker_password_update(session_password=sp, fixed_password=fp, persist_disk=False)
                except Exception:
                    pass
            threading.Thread(target=_sync_broker_init_pw, daemon=True).start()

        self.pass_type_var = tk.StringVar(value=_("4 chữ số"))
        self.server_socket = None
        self.running_server = True
        self.active_clients = {}
        self.active_viewers = []
        self.current_ip = _("Đang lấy IP...")
        self.local_ip = "127.0.0.1"
        self.ipv6 = None
        self.client_viewer_w = 1280
        self.client_viewer_h = 720
        
        # Signaling State
        self.signaling_socket = None
        self.signaling_lock = threading.Lock()
        self._reconnecting_signaling = False
        self.pending_connection_info = None
        self._init_saved_list_state()
        self.tray_icon = None
        self.last_signaling_response = time.time()
        self.received_first_pong = False
        
        # Form variables
        self.status_var = tk.StringVar(value=_("Đang kết nối tới mạng đăng ký..."))
        self.partner_id_var = tk.StringVar()
        self.partner_pass_var = tk.StringVar()
        self._partner_pass_autofilled = False
        self._setting_autofill_pass = False
        self._last_autofill_partner_id = ""

        def _on_partner_pass_changed(*_args):
            if not getattr(self, "_setting_autofill_pass", False):
                self._partner_pass_autofilled = False

        self.partner_pass_var.trace_add("write", _on_partner_pass_changed)
        self.force_relay_var = tk.BooleanVar(value=False)
        self.startup_var = tk.BooleanVar(value=self.is_startup_enabled())
        
        # LAN Discovery State - Lưu trữ các máy phát hiện được trong mạng LAN
        # Key: hwid, Value: {computer_name, local_ip, port, last_seen, macs}
        self.lan_peers = self.load_lan_peers()
        self.lan_peers_lock = threading.Lock()
        
        # Register Trace for Auto-Formatting Partner ID
        self.id_trace_id = self.partner_id_var.trace_add("write", self.format_partner_id)
        
        # Intercept close window button ("X")
        self.protocol("WM_DELETE_WINDOW", self.on_close_window)
        
        # Setup UI
        try:
            self.setup_ui()
            if getattr(self, "is_host_only", False):
                self.adjust_host_window_size()
            
            # Hiển thị lại cửa sổ chính sau khi UI đã được khởi tạo xong
            if not self.is_headless:
                # Dựng xong layout/vẽ toàn bộ widget khi cửa sổ còn ẩn → không còn nháy nền đen lúc mở app.
                try:
                    self.update_idletasks()
                except Exception:
                    pass
                _target_alpha = 0.88 if getattr(self, "_last_applied_theme", "") == "crystal" else None
                if _target_alpha is not None:
                    # Giao diện Pha lê (cửa sổ layered trong suốt): giữ alpha=0 cho tới khi vẽ xong rồi mới hiện.
                    try:
                        self.attributes("-alpha", 0.0)
                    except Exception:
                        _target_alpha = None
                self.deiconify()
                if _target_alpha is not None:
                    try:
                        self.update()
                        self.attributes("-alpha", _target_alpha)
                    except Exception:
                        pass
                self.apply_anti_white_box_styles()
                self.force_repaint()
                self.after(250, self.maybe_show_disclaimer)
                if not getattr(self, "is_host_only", False):
                    self.after(1000, self._start_saved_status_bg)
                
        except Exception as e:
            import traceback
            try:
                from utils.logger import log_system_crash
                log_system_crash(
                    title=f"Exception in setup_ui ({type(e).__name__}: {e})",
                    role="GUI_Setup",
                    pid=os.getpid(),
                    details=traceback.format_exc(),
                )
            except:
                pass
            print(f"CRASH IN SETUP_UI: {e}")
        
        # Start background services
        if getattr(self, "is_capture_worker", False):
            # Broker architecture: worker chi capture/input, noi toi broker qua IPC.
            import core.broker
            threading.Thread(target=core.broker.run_capture_worker, args=(self,), daemon=True).start()
        else:
            threading.Thread(target=self.init_network_services, daemon=True).start()
        
        # Bắt đầu polling Signaling status trên main thread (độ tin cậy cao hơn self.after từ background thread)
        self.after(3000, self._poll_signaling_status)
        
        # Restore Event Listener for waking the GUI
        if not self.is_headless:
            self._session_ui_redraw_queue = []
            self._was_unmapped = False
            self._session_surface_dirty = False
            if sys.platform == "win32":
                try:
                    import ctypes
                    _u = ctypes.windll.user32
                    self._last_display_session_sig = (bool(_u.GetSystemMetrics(4096)), int(_u.GetSystemMetrics(0)), int(_u.GetSystemMetrics(1)))
                except Exception:
                    self._last_display_session_sig = None
            self.bind("<Unmap>", self._on_root_window_unmapped, add="+")
            self.bind("<Map>", self._on_root_window_mapped, add="+")
            threading.Thread(target=self.restore_event_listener_thread, daemon=True).start()
            threading.Thread(target=self.screen_cover_event_listener_thread, daemon=True).start()
            if sys.platform == "win32":
                threading.Thread(target=self.gui_session_display_listener_thread, daemon=True).start()
                self.after(600, self._poll_session_ui_events)
    def screen_cover_event_listener_thread(self):
        if sys.platform != "win32":
            return
        import win32event, win32security, ctypes
        
        try:
            active_session_id = ctypes.windll.kernel32.WTSGetActiveConsoleSessionId()
        except:
            active_session_id = 1
            
        cover_event_name = f"Global\\AntigravityP2PRemoteDesktopScreenCoverEvent_{active_session_id}_default"
        
        sa = win32security.SECURITY_ATTRIBUTES()
        sa.bInheritHandle = 1
        sd = win32security.SECURITY_DESCRIPTOR()
        sd.Initialize()
        sd.SetSecurityDescriptorDacl(True, None, False)
        sa.SECURITY_DESCRIPTOR = sd
        
        try:
            h_event_toggle = win32event.CreateEvent(sa, False, False, cover_event_name)
            h_event_disable = win32event.CreateEvent(sa, False, False, cover_event_name + "_disable")
        except Exception as e:
            print(f"[Event] Failed to create screen cover event: {e}")
            return
            
        print(f"[Event] Listening for screen cover event: {cover_event_name}")
        while True:
            res = win32event.WaitForMultipleObjects([h_event_toggle, h_event_disable], False, win32event.INFINITE)
            if res == win32event.WAIT_OBJECT_0:
                print("[Event] Received screen cover toggle signal.")
                self.after(0, self.toggle_screen_cover_gui)
            elif res == win32event.WAIT_OBJECT_0 + 1:
                print("[Event] Received screen cover disable signal.")
                self.after(0, self.disable_screen_cover_gui)
            else:
                time.sleep(0.5)
                break

    def restore_event_listener_thread(self):
        if sys.platform != "win32":
            return
        import win32event, win32security
        from os_utils.windows_system import get_session_id, get_desktop_name
        session_id = get_session_id()
        desktop_name = get_desktop_name()
        restore_event_name = f"Global\\AntigravityP2PRemoteDesktopRestoreEvent_{session_id}_{desktop_name}"
        
        sa = win32security.SECURITY_ATTRIBUTES()
        sa.bInheritHandle = 1
        sd = win32security.SECURITY_DESCRIPTOR()
        sd.Initialize()
        sd.SetSecurityDescriptorDacl(True, None, False)
        sa.SECURITY_DESCRIPTOR = sd
        
        try:
            h_event = win32event.CreateEvent(sa, False, False, restore_event_name)
        except Exception as e:
            print(f"[Event] Failed to create restore event: {e}")
            return
            
        print(f"[Event] Listening for restore event: {restore_event_name}")
        while True:
            rc = win32event.WaitForSingleObject(h_event, win32event.INFINITE)
            if rc == win32event.WAIT_OBJECT_0:
                print("[Event] Received restore signal. Restoring window.")
                self.after(0, self._restore_window)
            else:
                time.sleep(0.5)
                break

    def _on_root_window_unmapped(self, event=None):
        """Ghi nhận cửa sổ chính thực sự bị thu nhỏ / ẩn xuống khay hệ thống (tránh nhầm với sự kiện Map lúc mới mở app)."""
        if event is not None and getattr(event, "widget", None) is not self:
            return
        self._was_unmapped = True

    def _on_root_window_mapped(self, event=None):
        """Chỉ vẽ lại khi cửa sổ thực sự được mở lại sau khi thu nhỏ / ẩn, KHÔNG chạy lặp lúc khởi động ban đầu."""
        if event is not None and getattr(event, "widget", None) is not self:
            return
        if not getattr(self, "_was_unmapped", False):
            return
        self._was_unmapped = False
        if getattr(self, "_session_surface_dirty", False):
            self._session_surface_dirty = False
            self.force_repaint(deep=True, flush_images=True)
        else:
            self.force_repaint(deep=False)

    def schedule_session_ui_redraw(self, reason=""):
        """Chỉ kích hoạt khi có sự kiện chuyển đổi phiên RDP <-> Console hoặc đổi độ phân giải màn hình."""
        if getattr(self, "is_headless", False):
            return
        self._session_surface_dirty = True
        prev_ids = getattr(self, "_ui_redraw_after_ids", None)
        if prev_ids:
            for aid in prev_ids:
                try:
                    self.after_cancel(aid)
                except Exception:
                    pass
        self._ui_redraw_after_ids = []

        def _attempt_redraw(attempt=0, flush_img=True):
            ok = self.force_repaint(deep=True, flush_images=flush_img)
            if ok:
                self._session_surface_dirty = False
                # Thêm duy nhất 1 nhịp kiểm tra êm sau 800ms (không xóa cache ảnh -> không nháy) phòng tscon hoàn tất trễ sau WTS_REMOTE_DISCONNECT
                if flush_img:
                    try:
                        aid_follow = self.after(800, lambda: self.force_repaint(deep=True, flush_images=False))
                        self._ui_redraw_after_ids = [aid_follow]
                    except Exception:
                        pass
            elif attempt < 10:
                try:
                    aid_retry = self.after(300, lambda: _attempt_redraw(attempt + 1, True))
                    self._ui_redraw_after_ids = [aid_retry]
                except Exception:
                    pass

        try:
            aid_first = self.after(120, lambda: _attempt_redraw(0, True))
            self._ui_redraw_after_ids = [aid_first]
        except Exception:
            pass

    def gui_session_display_listener_thread(self):
        """Lắng nghe trực tiếp WM_WTSSESSION_CHANGE và WM_DISPLAYCHANGE trên tiến trình GUI Windows
        để tự động vẽ lại toàn bộ canvas CustomTkinter ngay khi ngắt MS RDP / chuyển về Console."""
        if sys.platform != "win32":
            return
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            wtsapi32 = ctypes.windll.wtsapi32

            LRESULT = ctypes.c_ssize_t
            WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

            class WNDCLASSW(ctypes.Structure):
                _fields_ = [
                    ("style", wintypes.UINT),
                    ("lpfnWndProc", WNDPROC),
                    ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int),
                    ("hInstance", wintypes.HINSTANCE),
                    ("hIcon", wintypes.HANDLE),
                    ("hCursor", wintypes.HANDLE),
                    ("hbrBackground", wintypes.HANDLE),
                    ("lpszMenuName", wintypes.LPCWSTR),
                    ("lpszClassName", wintypes.LPCWSTR),
                ]

            WM_WTSSESSION_CHANGE = 0x02B1
            WM_DISPLAYCHANGE = 0x007E

            def _push_redraw(reason_tag):
                q = getattr(self, "_session_ui_redraw_queue", None)
                if q is not None and len(q) < 32:
                    q.append(reason_tag)

            def _wndproc(hwnd, msg, wparam, lparam):
                try:
                    if msg == WM_WTSSESSION_CHANGE:
                        code = int(wparam)
                        # 1: console_connect, 2: console_disconnect, 3: remote_connect, 4: remote_disconnect, 5: logon, 8: unlock
                        if code in (1, 2, 3, 4, 5, 8):
                            print(f"[GUI] WM_WTSSESSION_CHANGE code={code} -> queueing deep UI redraw")
                            _push_redraw(f"wts_{code}")
                        return 0
                    if msg == WM_DISPLAYCHANGE:
                        _push_redraw(f"wm_{int(msg):#x}")
                except Exception:
                    pass
                return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

            self._gui_wts_wndproc_ref = WNDPROC(_wndproc)
            cls_name = f"EasyRDGuiSessionWatch_{os.getpid()}"
            wc = WNDCLASSW()
            wc.lpfnWndProc = self._gui_wts_wndproc_ref
            wc.hInstance = kernel32.GetModuleHandleW(None)
            wc.lpszClassName = cls_name
            user32.RegisterClassW(ctypes.byref(wc))
            hwnd = user32.CreateWindowExW(
                0, cls_name, cls_name, 0, 0, 0, 0, 0, None, None, wc.hInstance, None
            )
            if not hwnd:
                return
            # NOTIFY_FOR_THIS_SESSION = 0 (không yêu cầu quyền SYSTEM)
            wtsapi32.WTSRegisterSessionNotification(hwnd, 0)
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception as e:
            print(f"[GUI] Session/Display watcher stopped: {e}")

    def _poll_session_ui_events(self):
        """Main-thread poller (tuân thủ thread-safety của Tkinter): nhận sự kiện chuyển phiên RDP/Console
        từ luồng Win32 và theo dõi trực tiếp SM_REMOTESESSION + độ phân giải màn hình."""
        if getattr(self, "is_headless", False):
            return
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        triggered_reasons = []
        q = getattr(self, "_session_ui_redraw_queue", None)
        if q:
            while q:
                try:
                    triggered_reasons.append(q.pop(0))
                except Exception:
                    break
        if sys.platform == "win32":
            try:
                import ctypes
                u32 = ctypes.windll.user32
                cur_sig = (bool(u32.GetSystemMetrics(4096)), int(u32.GetSystemMetrics(0)), int(u32.GetSystemMetrics(1)))
                prev_sig = getattr(self, "_last_display_session_sig", None)
                self._last_display_session_sig = cur_sig
                if prev_sig is not None and cur_sig != prev_sig:
                    triggered_reasons.append(f"metrics_{prev_sig}->{cur_sig}")
            except Exception:
                pass
        if triggered_reasons:
            self.schedule_session_ui_redraw(",".join(triggered_reasons))
        try:
            self.after(350, self._poll_session_ui_events)
        except Exception:
            pass
        
    def change_theme(self):
        from gui.themes import change_app_theme
        change_app_theme(self)

    
    def export_lang_template(self):
        try:
            # Đọc template từ file lang_template.json (được tạo bởi gen_lang_template.py)
            from core.i18n import get_lang_dir
            template_file = os.path.join(get_lang_dir(), "lang_template.json")
            if os.path.exists(template_file):
                with open(template_file, "r", encoding="utf-8") as f:
                    template = json.load(f)
            else:
                template = {}
            template_path = export_template(template)
            if template_path:
                messagebox.showinfo(_("Lưu lại"), _("Tệp ngôn ngữ mẫu đã được lưu tại:") + f"\n{template_path}\n" + _("Bạn có thể sao chép và đổi tên thành 'yourown.json' để dịch.\nGợi ý: dùng ChatGPT để dịch tự động là 1 lựa chọn\nThank you!"))
        except Exception as e:
            messagebox.showerror("Error", str(e))

    def import_custom_language(self):
        from tkinter import filedialog
        import shutil
        from core.i18n import get_lang_dir
        
        file_path = filedialog.askopenfilename(
            title=_("Chọn tệp ngôn ngữ riêng của bạn"),
            filetypes=[("JSON Files", "*.json")]
        )
        if file_path:
            try:
                filename = os.path.basename(file_path)
                if filename in ["lang_template.json", "vi.json"]:
                    messagebox.showerror(_("Lỗi"), _("Không thể ghi đè tệp ngôn ngữ mặc định!"))
                    return
                
                dest_path = os.path.join(get_lang_dir(), filename)
                try:
                    shutil.copy2(file_path, dest_path)
                except shutil.SameFileError:
                    pass # Bỏ qua nếu người dùng chọn chính tệp trong thư mục lang
                
                lang_code = filename[:-5]
                self.current_lang.set(lang_code)
                self.change_language()
            except Exception as e:
                messagebox.showerror(_("Lỗi"), str(e))

    def change_language(self, *args):
        new_lang = self.current_lang.get()
        import core.i18n
        old_lang = core.i18n._current_lang
        
        if new_lang == old_lang:
            return
            
        # Nạp ngôn ngữ mới trước để hộp thoại xác nhận hiện bằng ngôn ngữ đích
        load_language(new_lang)
            
        if sys.platform == "darwin":
            self.save_window_position()
            # Giữ nguyên process để không bị rớt mạng, chỉ load lại UI
            self.config(menu="")
            if hasattr(self, 'status_dots_widgets'):
                self.status_dots_widgets.clear()
            for widget in self.winfo_children():
                widget.destroy()
            if hasattr(self, 'setup_ui'):
                self.setup_ui()
            return

        def _do_restart():
            self.save_window_position()
            import subprocess
            import os
            if getattr(sys, 'frozen', False) or is_compiled:
                launch_exe = get_outer_executable()
                new_p = subprocess.Popen([launch_exe] + sys.argv[1:])
                try:
                    self._restart_pids = (new_p.pid,)
                except Exception:
                    pass
                os._exit(0)
            else:
                subprocess.Popen([sys.executable] + sys.argv)
                os._exit(0)
            
        def _do_cancel():
            # Nếu huỷ, nạp lại ngôn ngữ cũ và trả lại UI
            load_language(old_lang)
            self.current_lang.set(old_lang)
            
        InfoDialog(self, _("Thay đổi ngôn ngữ"), _("Vui lòng khởi động lại ứng dụng để áp dụng ngôn ngữ mới."), show_cancel=True, on_ok=_do_restart, on_cancel=_do_cancel)


        
    def setup_ui(self):
        import sys
        # Host app: Windows incoming-only UI (no Mac/Linux connect client UI).
        if HOST_ONLY_BUILD or getattr(self, "is_host_only", False):
            from gui.windows_ui import setup_windows_ui
            setup_windows_ui(self)
            return
        if sys.platform == "darwin":
            from gui.mac_ui import setup_mac_ui
            setup_mac_ui(self)
        elif sys.platform.startswith("linux"):
            from gui.linux_ui import setup_linux_ui
            setup_linux_ui(self)
        else:
            from gui.windows_ui import setup_windows_ui
            setup_windows_ui(self)
        
    # Auto formatting spaces inside ID: "123 456 789 012"
    def format_partner_id(self, *args):
        if getattr(self, "is_host_only", False):
            return
        # Defer formatting to after the current key event is fully processed
        # This prevents cursor position conflicts when typing rapidly
        if hasattr(self, '_format_after_id') and self._format_after_id:
            try:
                self.after_cancel(self._format_after_id)
            except Exception:
                pass
        self._format_after_id = self.after_idle(self._do_format_partner_id)

    def _do_format_partner_id(self):
        self._format_after_id = None
        
        # Save cursor position (now stable since key event is fully processed)
        try:
            cursor_pos = self.entry_p_id.index(tk.INSERT)
        except Exception:
            cursor_pos = None
        
        current_val = self.partner_id_var.get()
        raw_val = current_val.replace(" ", "")
        clean_val = "".join([c for c in raw_val if c.isdigit()])[:12]
        
        formatted = ""
        if len(clean_val) > 9:
            formatted = f"{clean_val[:3]} {clean_val[3:6]} {clean_val[6:9]} {clean_val[9:]}"
        elif len(clean_val) > 6:
            formatted = f"{clean_val[:3]} {clean_val[3:6]} {clean_val[6:]}"
        elif len(clean_val) > 3:
            formatted = f"{clean_val[:3]} {clean_val[3:]}"
        else:
            formatted = clean_val
        
        # Tự động điền mật khẩu CHỈ khi chuỗi số ID thực sự thay đổi:
        # - Ưu tiên bản ghi mới nhất (reversed) nếu file có bản sao ID.
        # - Nếu đổi sang ID khác chưa có trong danh sách thì xóa sạch mật khẩu autofill cũ để không bị chèn nối đuôi.
        def _try_autofill_saved_password(cid):
            prev_cid = getattr(self, "_last_autofill_partner_id", "")
            if cid == prev_cid:
                return
            self._last_autofill_partner_id = cid
            if len(cid) in (9, 12) and hasattr(self, 'partner_pass_var') and hasattr(self, 'load_saved_computers'):
                try:
                    saved = self.load_saved_computers()
                    matched = next(
                        (
                            c for c in reversed(saved)
                            if ("".join(ch for ch in c.get('id', '') if ch.isdigit()) == cid or c.get('id', '').replace(' ', '') == cid)
                            and c.get('password')
                        ),
                        None,
                    )
                    if matched and matched.get('password'):
                        self._set_autofill_partner_pass(matched['password'])
                        return
                except Exception:
                    pass
            if getattr(self, "_partner_pass_autofilled", False):
                self._set_autofill_partner_pass("")

        # Only update if the value actually changed
        if current_val == formatted:
            _try_autofill_saved_password(clean_val)
            return
        
        # Count digits before cursor in the current (unformatted) string
        new_cursor = None
        if cursor_pos is not None:
            digits_before = sum(1 for c in current_val[:cursor_pos] if c.isdigit())
            # Find position in formatted string after the same number of digits
            count = 0
            new_cursor = len(formatted)
            for i, ch in enumerate(formatted):
                if ch.isdigit():
                    count += 1
                    if count == digits_before:
                        new_cursor = i + 1
                        break
        
        self.partner_id_var.trace_remove("write", self.id_trace_id)
        self.partner_id_var.set(formatted)
        self.id_trace_id = self.partner_id_var.trace_add("write", self.format_partner_id)
        _try_autofill_saved_password(clean_val)
        
        # Restore cursor position
        if new_cursor is not None:
            try:
                self.entry_p_id.icursor(new_cursor)
            except Exception:
                pass
        
    def on_window_configure(self, event):
        try:
            # Chỉ ghi lại tọa độ khi cửa sổ ở trạng thái hiển thị bình thường và đang được vẽ
            if self.wm_state() == "normal" and self.winfo_ismapped():
                geom = self.geometry()
                # Kiểm tra tọa độ có hợp lệ không (tránh lưu tọa độ ảo khi Windows thu nhỏ)
                if "+" in geom:
                    parts = geom.split("+")
                    if len(parts) >= 3:
                        x = int(parts[1])
                        y = int(parts[2])
                        # Tránh lưu tọa độ ảo âm quá lớn
                        if x > -1000 and y > -1000:
                            self.last_normal_geometry = geom
        except Exception:
            pass


    def fix_mac_permissions(self):
        if HOST_ONLY_BUILD or getattr(self, "is_host_only", False) or sys.platform != "darwin":
            return
            
        import subprocess
        import os
        import plistlib
        
        # Default bundle ID if running from terminal
        bundle_id = "com.apple.Terminal"
        
        # Try to detect if we are running inside a macOS .app bundle
        try:
            exe_path = sys.executable
            if "/Contents/MacOS/" in exe_path:
                plist_path = exe_path.split("/Contents/MacOS/")[0] + "/Contents/Info.plist"
                if os.path.exists(plist_path):
                    with open(plist_path, 'rb') as f:
                        plist = plistlib.load(f)
                        if "CFBundleIdentifier" in plist:
                            bundle_id = plist["CFBundleIdentifier"]
        except Exception as e:
            print("Could not read Info.plist:", e)
            
        try:
            subprocess.run(["tccutil", "reset", "Accessibility", bundle_id], capture_output=True)
            subprocess.run(["tccutil", "reset", "ScreenCapture", bundle_id], capture_output=True)
            
            # Open macOS System Settings directly to Privacy > Accessibility
            subprocess.run(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"])
            
            from tkinter import messagebox
            messagebox.showinfo(_("Thành công"), _("Đã tự động reset lại quyền bảo mật cho ứng dụng!\n\nVui lòng tích xanh (kích hoạt) lại quyền trên cửa sổ cài đặt vừa mở, sau đó KHỞI ĐỘNG LẠI phần mềm này để có tác dụng."))
            
        except Exception as e:
            from tkinter import messagebox
            messagebox.showerror(_("Lỗi"), _("Không thể reset quyền tự động: ") + str(e))

    def adjust_host_window_size(self):
        """Tự động điều chỉnh kích thước cửa sổ Host vừa khít nội dung thực tế (không dư thừa khoảng trống)."""
        try:
            self.update_idletasks()
            scale = self.winfo_fpixels('1i') / 96.0
            req_w = self.winfo_reqwidth()
            req_h = self.winfo_reqheight()
            if req_h <= 100:
                return
            w = max(int(380 * scale), req_w)
            h = req_h
            self.minsize(w, h)
            self.maxsize(w, h)

            cur_geom = self.geometry()
            pos = ""
            if "+" in cur_geom:
                pos = "+" + "+".join(cur_geom.split("+")[1:])
            else:
                screen_w = self.winfo_screenwidth()
                screen_h = self.winfo_screenheight()
                x = max(0, (screen_w - w) // 2)
                y = max(0, (screen_h - h) // 2)
                pos = f"+{x}+{y}"

            new_geom = f"{w}x{h}{pos}"
            self.geometry(new_geom)
            self.last_normal_geometry = new_geom
            self.update_idletasks()
            self.apply_anti_white_box_styles()
            self.force_repaint()
        except Exception as e:
            print(f"[Host] adjust_host_window_size error: {e}")

    def apply_anti_white_box_styles(self):
        """Thiết lập WS_CLIPCHILDREN, WS_CLIPSIBLINGS và Class Brush màu tối cho HWND.
        Ngăn chặn Windows GDI xóa nền trắng (white box glitch) trên Windows Server / Intel UHD / RDP."""
        if sys.platform != "win32":
            return
        try:
            import ctypes
            user32 = ctypes.windll.user32
            gdi32 = ctypes.windll.gdi32

            GWL_STYLE = -16
            WS_CLIPCHILDREN = 0x02000000
            WS_CLIPSIBLINGS = 0x04000000
            GCLP_HBRBACKGROUND = -10

            hwnds = []
            try:
                hwnds.append(self.winfo_id())
            except Exception:
                pass
            try:
                fh = int(self.frame(), 16)
                if fh and fh not in hwnds:
                    hwnds.append(fh)
            except Exception:
                pass

            # Thu thập đệ quy HWND của toàn bộ cây widget (bao gồm CTkFrame._canvas sâu nhiều tầng & hộp thoại con)
            seen_hwnds = set(hwnds)
            widget_stack = [self]
            visited_widgets = set()
            while widget_stack:
                w_item = widget_stack.pop()
                wid_py = id(w_item)
                if wid_py in visited_widgets:
                    continue
                visited_widgets.add(wid_py)
                try:
                    if not w_item.winfo_exists():
                        continue
                except Exception:
                    continue
                try:
                    cid = w_item.winfo_id()
                    if cid and cid not in seen_hwnds:
                        seen_hwnds.add(cid)
                        hwnds.append(cid)
                except Exception:
                    pass
                if isinstance(w_item, (tk.Tk, tk.Toplevel)):
                    try:
                        tfh = int(w_item.frame(), 16)
                        if tfh and tfh not in seen_hwnds:
                            seen_hwnds.add(tfh)
                            hwnds.append(tfh)
                    except Exception:
                        pass
                try:
                    w_children = w_item.winfo_children()
                    if w_children:
                        widget_stack.extend(w_children)
                except Exception:
                    pass

            hex_bg = getattr(self, "bg_color", "#1E1E24").lstrip("#")
            if getattr(self, "_anti_white_bg_hex", None) != hex_bg or not getattr(self, "_anti_white_bg_brush", None):
                old_brush = getattr(self, "_anti_white_bg_brush", None)
                if old_brush:
                    try:
                        gdi32.DeleteObject(ctypes.c_void_p(old_brush))
                    except Exception:
                        pass
                if len(hex_bg) == 6:
                    r = int(hex_bg[0:2], 16)
                    g = int(hex_bg[2:4], 16)
                    b = int(hex_bg[4:6], 16)
                    self._anti_white_bg_brush = gdi32.CreateSolidBrush(r | (g << 8) | (b << 16))
                else:
                    self._anti_white_bg_brush = gdi32.CreateSolidBrush(0x00241E1E)
                self._anti_white_bg_hex = hex_bg
            bg_brush = self._anti_white_bg_brush

            for h in hwnds:
                try:
                    cur_style = user32.GetWindowLongW(ctypes.c_void_p(h), GWL_STYLE)
                    new_style = cur_style | WS_CLIPCHILDREN | WS_CLIPSIBLINGS
                    if new_style != cur_style:
                        user32.SetWindowLongW(ctypes.c_void_p(h), GWL_STYLE, new_style)

                    # Đổi class brush sang màu tối để nếu có WM_ERASEBKGND cũng không bao giờ bị màu trắng
                    if hasattr(user32, "SetClassLongPtrW"):
                        user32.SetClassLongPtrW(ctypes.c_void_p(h), GCLP_HBRBACKGROUND, ctypes.c_void_p(bg_brush))
                    else:
                        user32.SetClassLongW(ctypes.c_void_p(h), GCLP_HBRBACKGROUND, ctypes.c_void_p(bg_brush))
                except Exception:
                    pass
        except Exception as e:
            pass

    def force_repaint(self, deep=False, flush_images=False):
        """Ép Tkinter / CustomTkinter và Windows GDI vẽ lại toàn bộ cửa sổ (không dùng RDW_ERASE)."""
        try:
            if not self.winfo_exists():
                return False
        except Exception:
            return False
        try:
            if sys.platform == "win32":
                import ctypes
                user32 = ctypes.windll.user32
                # Nếu phiên đang ở khoảng trống WTSDisconnected (chưa gắn xong vào Console), không ép Tk vẽ vào DC rỗng
                hdc_screen = user32.GetDC(0)
                if not hdc_screen:
                    return False
                user32.ReleaseDC(0, hdc_screen)

            if deep:
                try:
                    from gui.ctk_ui import redraw_ctk_widget_tree
                    redraw_ctk_widget_tree(self, flush_image_cache=flush_images)
                except Exception:
                    pass
                try:
                    from gui.themes import apply_window_titlebar_theme
                    apply_window_titlebar_theme(self, getattr(self, "_last_applied_theme", None))
                    for child_w in self.winfo_children():
                        if isinstance(child_w, tk.Toplevel) and child_w.winfo_exists():
                            apply_window_titlebar_theme(child_w, getattr(self, "_last_applied_theme", None))
                except Exception:
                    pass
                self.apply_anti_white_box_styles()

            self.update_idletasks()
            if sys.platform == "win32":
                import ctypes
                user32 = ctypes.windll.user32
                # TUYỆT ĐỐI KHÔNG DÙNG RDW_ERASE (0x0004) vì sẽ xóa nền bằng White Brush gây ra mảng trắng!
                # RDW_INVALIDATE (0x0001) | RDW_ALLCHILDREN (0x0080) | RDW_UPDATENOW (0x0100) | RDW_FRAME (0x0400) = 0x0581
                RDW_FLAGS = 0x0581
                top_windows = [self]
                border_wins = set(getattr(self, "host_border_wins", None) or ())
                try:
                    for child_w in self.winfo_children():
                        if child_w in border_wins:
                            continue
                        if isinstance(child_w, tk.Toplevel) and child_w.winfo_exists() and child_w.state() != "withdrawn":
                            top_windows.append(child_w)
                except Exception:
                    pass
                for win_obj in top_windows:
                    try:
                        wh = win_obj.winfo_id()
                        if wh:
                            user32.InvalidateRect(ctypes.c_void_p(wh), None, False)
                            user32.RedrawWindow(ctypes.c_void_p(wh), None, None, RDW_FLAGS)
                    except Exception:
                        pass
                    try:
                        fh = int(win_obj.frame(), 16)
                        if fh:
                            user32.InvalidateRect(ctypes.c_void_p(fh), None, False)
                            user32.RedrawWindow(ctypes.c_void_p(fh), None, None, RDW_FLAGS)
                    except Exception:
                        pass
            return True
        except Exception:
            return False

    def load_window_position(self):
        # Force Tkinter to calculate proper font/widget scales based on physical DPI
        try:
            dpi = self.winfo_fpixels('1i')
            # The default scaling is usually dpi/72.0 for points, but Tkinter on Windows defaults to 96
            self.tk.call('tk', 'scaling', dpi / 72.0)
        except Exception:
            pass

        scale = self.winfo_fpixels('1i') / 96.0
        if getattr(self, "is_host_only", False):
            min_w = int(380 * scale)
            min_h = int(280 + 128 * scale)
        else:
            min_w = int(680 * scale)
            min_h = int(470 * scale) # Chiều cao vừa khít, không để lại khoảng trống thừa
        default_geometry = f"{min_w}x{min_h}"
        self.minsize(min_w, min_h)
        if os.path.exists(self.config_file):
            try:
                with open(self.config_file, "r") as f:
                    config = json.load(f)
                    geom = config.get("geometry")
                    if geom:
                        # Bảo đảm kích thước luôn chính xác theo scale màn hình
                        if "x" in geom:
                            parts = geom.split("+")[0].split("x")
                            if len(parts) == 2:
                                gw = min_w
                                gh = min_h
                                pos = "+".join(geom.split("+")[1:])
                                geom = f"{gw}x{gh}"
                                if pos:
                                    geom += f"+{pos}"
                        self.geometry(geom)
                        self.last_normal_geometry = geom
                        return
            except Exception as e:
                print(f"[Config] Error loading window config: {e}")
                
        # Center the window if no config or config is invalid
        self.geometry(default_geometry)
        self.update_idletasks()
        w = min_w
        h = min_h
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        x = (screen_w - w) // 2
        y = (screen_h - h) // 2
        geom = f"{w}x{h}+{x}+{y}"
        self.geometry(geom)
        self.last_normal_geometry = geom



    def save_window_position(self):
        try:
            # Ưu tiên lấy tọa độ hoạt động bình thường cuối cùng được ghi nhận
            geom = getattr(self, 'last_normal_geometry', None)
            if not geom:
                geom = self.geometry()
                
            # Tránh lưu tọa độ ảo/thu nhỏ lỗi
            if "+" in geom:
                parts = geom.split("+")
                if len(parts) >= 3:
                    x = int(parts[1])
                    y = int(parts[2])
                    if x <= -30000 or y <= -30000:
                        print(f"[Config] Skip saving minimized geometry: {geom}")
                        return
                        
            config_data = {"geometry": geom}
            if hasattr(self, 'current_theme'):
                config_data["theme"] = self.current_theme.get()
            if hasattr(self, 'current_lang'):
                config_data["language"] = self.current_lang.get()
            if hasattr(self, 'quality_mode'):
                config_data["quality_mode"] = self.quality_mode.get()
            config_data["disclaimer_accepted"] = bool(getattr(self, "disclaimer_accepted", False))
            with open(self.config_file, "w", encoding="utf-8") as f:
                json.dump(config_data, f)
            print(f"[Config] Saved window position & theme & language: {geom}")
        except Exception as e:
            print(f"[Config] Error saving window config: {e}")


    def copy_id_and_password(self):
        text = f'ID: {self.my_id_formatted}, mật khẩu: {self.my_password}'
        import sys
        if sys.platform == 'darwin':
            import subprocess
            try:
                process = subprocess.Popen(['pbcopy'], stdin=subprocess.PIPE)
                process.communicate(text.encode('utf-8'))
            except Exception:
                self.clipboard_clear()
                self.clipboard_append(text)
        else:
            self.clipboard_clear()
            self.clipboard_append(text)
        self.update_status(_("Đã sao chép cả ID & Mật khẩu!"), is_success=True)


    def paste_id_and_password(self):
        text = ""
        try:
            text = self.clipboard_get()
        except Exception:
            text = ""
        if not text:
            import sys
            if sys.platform == 'win32':
                try:
                    import win32clipboard
                    win32clipboard.OpenClipboard()
                    try:
                        if win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_UNICODETEXT):
                            text = win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT)
                    finally:
                        win32clipboard.CloseClipboard()
                except Exception:
                    pass
        if not text:
            self.update_status(_("Bộ nhớ tạm trống!"), is_error=True)
            return

        import re
        t = text.strip()
        p_id = None
        p_pass = None

        # Pattern 1: Explicit labels 'ID: ...' and 'mật khẩu: ...'
        m = re.search(r'(?:ID|id|Id)\s*[:=]\s*([0-9\s]{9,24}?)(?:[,;\n\-|]|\s{2,}|\s+)\s*(?:mật\s*khẩu|mat\s*khau|password|pass|mk)\s*[:=]\s*([^\s,;\n]+)', t, re.IGNORECASE)
        if m:
            c_id = re.sub(r'\D', '', m.group(1))
            if len(c_id) in (9, 10, 11, 12):
                p_id = c_id
                p_pass = m.group(2).strip()

        # Pattern 2: Independent search for ID and Password
        if not p_id:
            m_id = re.search(r'(?:ID|id|Id)\s*[:=]?\s*([0-9\s]{9,24})', t, re.IGNORECASE)
            m_pass = re.search(r'(?:mật\s*khẩu|mat\s*khau|password|pass|mk)\s*[:=]?\s*([^\s,;\n]+)', t, re.IGNORECASE)
            if m_id:
                c_id = re.sub(r'\D', '', m_id.group(1))
                if len(c_id) in (9, 10, 11, 12):
                    p_id = c_id
                    p_pass = m_pass.group(1).strip() if m_pass else None

        # Pattern 3: Standard 3-3-3 or 3-3-3-3 spaced groups, optionally followed by password
        if not p_id:
            m_spaced = re.search(r'\b(\d{3}\s+\d{3}\s+\d{3}(?:\s+\d{3})?)\b(?:\s*[,;\n\-:]\s*|\s+)(?:(?:mật\s*khẩu|mat\s*khau|password|pass|mk)\s*[:=]?\s*)?([^\s,;\n]+)?', t, re.IGNORECASE)
            if m_spaced:
                c_id = re.sub(r'\D', '', m_spaced.group(1))
                if len(c_id) in (9, 10, 11, 12):
                    p_id = c_id
                    p_pass = m_spaced.group(2).strip() if m_spaced.group(2) else None

        # Pattern 4: Multiline where first line is ID and second is password
        if not p_id:
            lines = [l.strip() for l in t.splitlines() if l.strip()]
            if len(lines) >= 2:
                c_id = re.sub(r'\D', '', lines[0])
                if len(c_id) in (9, 10, 11, 12):
                    p_id = c_id
                    p_pass = lines[1].split(':')[-1].strip()

        if p_id:
            clean_pid = re.sub(r'\D', '', p_id)[:12]
            if p_pass:
                self._last_autofill_partner_id = clean_pid
                self.partner_id_var.set(p_id)
                self._setting_autofill_pass = False
                self._partner_pass_autofilled = False
                self.partner_pass_var.set(p_pass)
                self.update_status(_("Đã dán cả ID & Mật khẩu!"), is_success=True)
            else:
                # Xóa mật khẩu máy cũ trước rồi mới gán ID mới để chỉ autofill nếu ID mới có lưu
                self._set_autofill_partner_pass("")
                self._last_autofill_partner_id = ""
                self.partner_id_var.set(p_id)
                self.update_status(_("Đã dán ID đối tác!"), is_success=True)
        else:
            self.update_status(_("Không tìm thấy ID & Mật khẩu hợp lệ trong bộ nhớ tạm!"), is_error=True)


    def _set_autofill_partner_pass(self, pw):
        self._setting_autofill_pass = True
        try:
            self.partner_pass_var.set(pw or "")
            self._partner_pass_autofilled = bool(pw)
        finally:
            self._setting_autofill_pass = False


    def copy_to_clipboard(self, text):
        import sys
        if sys.platform == 'darwin':
            import subprocess
            try:
                process = subprocess.Popen(['pbcopy'], stdin=subprocess.PIPE)
                process.communicate(text.strip().encode('utf-8'))
            except Exception:
                self.clipboard_clear()
                self.clipboard_append(text.strip())
        else:
            self.clipboard_clear()
            self.clipboard_append(text.strip())
        self.update_status(_("Đã sao chép vào bộ nhớ tạm: ") + text.strip(), is_success=True)


    def make_context_menu(self, entry, replace_on_paste=False):
        def _do_paste():
            try:
                entry.focus_set()
                if replace_on_paste and not entry.selection_present():
                    entry.delete(0, tk.END)
            except Exception:
                pass
            entry.event_generate("<<Paste>>")

        menu = tk.Menu(entry, tearoff=0)
        menu.add_command(label=_("Cắt (Cut)"), command=lambda: entry.event_generate("<<Cut>>"))
        menu.add_command(label=_("Sao chép (Copy)"), command=lambda: entry.event_generate("<<Copy>>"))
        menu.add_command(label=_("Dán (Paste)"), command=_do_paste)
        menu.add_command(label=_("Chọn tất cả (Select All)"), command=lambda: entry.event_generate("<<SelectAll>>"))
        
        # Giữ tham chiếu mạnh (Strong Reference) tránh rác hệ thống làm mất menu
        entry.menu = menu

        def _popup_menu(e):
            try:
                entry.focus_set()
            except Exception:
                pass
            entry.menu.post(e.x_root, e.y_root)

        # Bắt chuột phải trên cả Windows (Button-3) và một số Touchpad/Mac (Button-2)
        entry.bind("<Button-3>", _popup_menu)
        entry.bind("<Button-2>", _popup_menu)


    def refresh_password(self):
        import string
        old_password = self.my_password
        ptype = self.pass_type_var.get()
        if ptype == _("5 chữ số"):
            self.my_password = str(random.randint(10000, 99999))
        elif ptype == _("8 ký tự (chữ + số)"):
            chars = string.ascii_letters + string.digits
            self.my_password = ''.join(random.choices(chars, k=8))
        else:  # Mặc định: 4 chữ số
            self.my_password = str(random.randint(1000, 9999))

        wrote_file = False
        try:
            pass_path = os.path.join(get_app_data_dir(), "session_pass.txt")
            with open(pass_path, "w", encoding="utf-8") as f:
                f.write(self.my_password)
            wrote_file = True
            print(f"[Host] Saved refreshed session password to {pass_path}")
        except Exception as e:
            print(f"[Host] Failed to save refreshed session password to file: {e}")

        notified_broker = False
        if sys.platform == "win32":
            try:
                from core.broker import notify_broker_password_update
                notified_broker = notify_broker_password_update(session_password=self.my_password)
            except Exception as e:
                print(f"[Host] Failed to notify broker of refreshed password: {e}")

        if not wrote_file and not notified_broker and (self.is_headless or getattr(self, "is_service_active", False)):
            self.my_password = old_password
            self.show_custom_error(_("Lỗi"), _("Không thể cập nhật mật khẩu. Vui lòng chạy ứng dụng bằng quyền Administrator!"))

        self.my_pass_label.config(text=self.my_password)
        


    def load_lan_peers(self):
        from utils.vpn_discovery import get_lan_peers_json_path, deduplicate_lan_peers, merge_peers, get_last_seen_epoch
        combined = {}
        fpath = get_lan_peers_json_path()
        if fpath and os.path.exists(fpath):
            try:
                with open(fpath, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    for k, v in data.items():
                        if not isinstance(v, dict):
                            continue
                        if k in combined:
                            if get_last_seen_epoch(v.get("last_seen", 0)) >= get_last_seen_epoch(combined[k].get("last_seen", 0)):
                                combined[k] = merge_peers(v, combined[k])
                            else:
                                combined[k] = merge_peers(combined[k], v)
                        else:
                            combined[k] = dict(v)
            except Exception:
                pass
        return deduplicate_lan_peers(combined) if combined else {}


    def save_lan_peers(self, allow_shrink=False):
        from utils.vpn_discovery import (
            get_lan_peers_json_path,
            deduplicate_lan_peers, match_saved_computer, _is_exact_saved_match,
            are_same_machine, merge_peers, get_last_seen_epoch
        )
        lan_file = get_lan_peers_json_path()
        try:
            from datetime import datetime
            import hashlib
            with self.lan_peers_lock:
                # Nếu không phải thao tác xóa chủ động của người dùng (allow_shrink=False),
                # hợp nhất thêm dữ liệu đang có trên đĩa để TUYỆT ĐỐI không bao giờ tự động làm mất máy
                if not allow_shrink and lan_file and os.path.exists(lan_file):
                    try:
                        with open(lan_file, 'r', encoding='utf-8') as rf:
                            disk_data = json.load(rf)
                        if isinstance(disk_data, dict):
                            for dk, dv in disk_data.items():
                                if not isinstance(dv, dict):
                                    continue
                                already_present = False
                                for mk, mv in list(self.lan_peers.items()):
                                    if mk == dk or are_same_machine(mk, mv, dk, dv):
                                        if get_last_seen_epoch(mv.get("last_seen", 0)) >= get_last_seen_epoch(dv.get("last_seen", 0)):
                                            self.lan_peers[mk] = merge_peers(mv, dv)
                                        else:
                                            self.lan_peers[mk] = merge_peers(dv, mv)
                                        already_present = True
                                        break
                                if not already_present:
                                    self.lan_peers[dk] = dict(dv)
                    except Exception:
                        pass

                self.lan_peers = deduplicate_lan_peers(self.lan_peers)
                dump_data = {}

                my_hostname = socket.gethostname().strip().lower()
                my_hwid = getattr(self, "my_id_clean", "") or ""
                if not my_hwid:
                    try:
                        from utils.hwid import get_hwid
                        my_hwid = get_hwid()[0]
                    except Exception:
                        my_hwid = ""
                clean_my_hwid = ''.join(ch for ch in str(my_hwid) if ch.isdigit())

                for k, v in self.lan_peers.items():
                    v_copy = {ck: cv for ck, cv in v.items() if not str(ck).startswith("_")}
                    k_clean = ''.join(ch for ch in str(k) if ch.isdigit())
                    h_clean = ''.join(ch for ch in str(v_copy.get("hwid") or "") if ch.isdigit())
                    canonical_k = k_clean if len(k_clean) == 12 else (h_clean if len(h_clean) == 12 else k)
                    v_copy["hwid"] = canonical_k

                    # Nhận diện máy tính hiện tại (self): chỉ bỏ qua nếu trùng HWID của mình,
                    # hoặc trùng tên máy khi peer CHƯA có HWID 12 số xác thực khác mình
                    p_name = str(v_copy.get("computer_name") or "").strip().lower()
                    peer_has_distinct_verified_hwid = (
                        bool(v_copy.get("hwid_verified"))
                        and len(str(canonical_k)) == 12 and str(canonical_k).isdigit()
                        and len(clean_my_hwid) == 12
                        and canonical_k != clean_my_hwid
                    )
                    if clean_my_hwid and canonical_k == clean_my_hwid:
                        continue
                    if not peer_has_distinct_verified_hwid and clean_my_hwid and p_name and p_name == my_hostname and p_name not in ("unknown", "không rõ", "localhost"):
                        continue

                    # 1. Format last_seen sang chuỗi ngày giờ full YYYY-MM-DD HH:MM:SS
                    ls = v_copy.get("last_seen")
                    if isinstance(ls, (int, float)):
                        v_copy["last_seen"] = datetime.fromtimestamp(ls).strftime("%Y-%m-%d %H:%M:%S")
                    elif not isinstance(ls, str) or "-" not in str(ls) or ":" not in str(ls):
                        v_copy["last_seen"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

                    # 2. Tự động đồng bộ saved_password và MAC từ saved_computers.xml nếu chưa có (chỉ khi khớp chính xác ID 12 số hoặc tên máy)
                    spw = str(v_copy.get("saved_password") or "").strip()
                    matched = match_saved_computer(v_copy.get("computer_name"), canonical_k, v_copy.get("saved_id"))
                    exact_matched = matched if _is_exact_saved_match(matched, v_copy.get("computer_name"), canonical_k) else None
                    if not spw and exact_matched and exact_matched.get("password"):
                        spw = str(exact_matched["password"]).strip()
                    if not v_copy.get("macs") and exact_matched and exact_matched.get("mac"):
                        v_copy["macs"] = str(exact_matched["mac"]).strip()
                        v["macs"] = v_copy["macs"]

                    # 3. Đảm bảo saved_id chỉ lấy từ matched khi khớp CHÍNH XÁC tên máy hoặc ID (tránh gán nhầm làm gộp mất máy!)
                    if len(str(canonical_k)) == 12 and str(canonical_k).isdigit():
                        v_copy["saved_id"] = canonical_k
                    elif exact_matched and exact_matched.get("id"):
                        m_clean = ''.join(ch for ch in str(exact_matched["id"]) if ch.isdigit())
                        if len(m_clean) == 12:
                            v_copy["saved_id"] = m_clean
                            v_copy["hwid"] = m_clean
                            canonical_k = m_clean
                    elif not v_copy.get("saved_id"):
                        v_copy["saved_id"] = canonical_k

                    # Mã hóa MD5 cho saved_password, tuyệt đối không để plaintext
                    if spw:
                        if not (len(spw) == 32 and all(c in "0123456789abcdefABCDEF" for c in spw)):
                            v_copy["saved_password"] = hashlib.md5(spw.encode('utf-8')).hexdigest()
                        else:
                            v_copy["saved_password"] = spw
                        v["saved_password"] = v_copy["saved_password"]
                    else:
                        v_copy["saved_password"] = ""

                    v["saved_id"] = v_copy["saved_id"]
                    v["hwid"] = v_copy["hwid"]
                    dump_data[canonical_k] = v_copy

            def _atomic_write_json(target_path, payload):
                t_dir = os.path.dirname(os.path.abspath(target_path))
                os.makedirs(t_dir, exist_ok=True)
                tmp_path = f"{target_path}.{os.getpid()}.tmp"
                with open(tmp_path, 'w', encoding='utf-8') as wf:
                    json.dump(payload, wf, ensure_ascii=False, indent=4)
                os.replace(tmp_path, target_path)

            _atomic_write_json(lan_file, dump_data)
        except Exception:
            pass



    def load_fixed_password_from_xml(self):
        computers_file = get_computers_xml_path()
        if os.path.exists(computers_file):
            try:
                import xml.etree.ElementTree as ET
                tree = ET.parse(computers_file)
                root = tree.getroot()
                fixed_node = root.find("fixed_password")
                if fixed_node is not None and fixed_node.text:
                    return decrypt_text(fixed_node.text)
            except Exception as e:
                print(f"[Config] Lỗi đọc mật khẩu cố định từ XML: {e}")
        return ""


    def save_fixed_password_to_xml(self, password):
        computers_file = get_computers_xml_path()
        import xml.etree.ElementTree as ET
        try:
            with _XML_FILE_LOCK:
                if os.path.exists(computers_file):
                    tree = ET.parse(computers_file)
                    root = tree.getroot()
                else:
                    if not password:
                        return
                    root = ET.Element("computers")
                    tree = ET.ElementTree(root)

                old_fp = root.find("fixed_password")
                if old_fp is not None:
                    root.remove(old_fp)
                if password:
                    fixed_node = ET.Element("fixed_password")
                    fixed_node.text = encrypt_text(password)
                    root.insert(0, fixed_node)

                if hasattr(ET, "indent"):
                    ET.indent(root, space="  ")

                _atomic_write_xml(tree, computers_file)
        except Exception as e:
            print(f"[Config] Lỗi lưu XML: {e}")


    def save_fixed_password(self, password):
        self.fixed_password = password
        self.save_fixed_password_to_xml(password)
        if sys.platform == "win32":
            try:
                from core.broker import notify_broker_password_update
                notify_broker_password_update(fixed_password=password or "")
            except Exception as e:
                print(f"[Config] Lỗi báo Broker cập nhật mật khẩu cố định: {e}")


    def load_zalo_phone_from_xml(self):
        computers_file = get_computers_xml_path()
        if os.path.exists(computers_file):
            try:
                import xml.etree.ElementTree as ET
                tree = ET.parse(computers_file)
                root = tree.getroot()
                zalo_node = root.find("zalo_phone")
                if zalo_node is not None and zalo_node.text:
                    return zalo_node.text
            except Exception as e:
                print(f"[Config] Lỗi đọc Zalo/Điện thoại từ XML: {e}")
        return ""


    def save_zalo_phone_to_xml(self, value):
        computers_file = get_computers_xml_path()
        import xml.etree.ElementTree as ET
        try:
            with _XML_FILE_LOCK:
                if os.path.exists(computers_file):
                    tree = ET.parse(computers_file)
                    root = tree.getroot()
                else:
                    if not value:
                        return
                    root = ET.Element("computers")
                    tree = ET.ElementTree(root)

                old_zalo = root.find("zalo_phone")
                if old_zalo is not None:
                    root.remove(old_zalo)
                if value:
                    zalo_node = ET.Element("zalo_phone")
                    zalo_node.text = value
                    insert_idx = 1 if root.find("fixed_password") is not None else 0
                    root.insert(insert_idx, zalo_node)

                if hasattr(ET, "indent"):
                    ET.indent(root, space="  ")

                _atomic_write_xml(tree, computers_file)
        except Exception as e:
            print(f"[Config] Lỗi lưu Zalo/Điện thoại vào XML: {e}")


    def open_set_zalo_phone_dialog(self):
        from gui.ctk_ui import make_ctk_card, make_ctk_label, make_ctk_entry, make_ctk_button, make_ctk_dialog_header, center_toplevel_96dpi
        dialog = tk.Toplevel(self)
        dialog.withdraw()
        dialog.title(_("Cài Zalo / Điện thoại"))
        dialog.resizable(False, False)
        dialog.configure(bg=self.bg_color)
        dialog.transient(self)
        dialog.grab_set()

        card = make_ctk_card(dialog, app=self, corner_radius=14)
        card.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

        make_ctk_dialog_header(card, _("CÀI ĐẶT ZALO / ĐIỆN THOẠI"), app=self, variant="sky", font_size=15, pady=(14, 6))

        desc_text = _("Nhập số điện thoại hoặc liên kết Zalo của bạn. Client điều khiển máy bạn có thể click Help -> Zalo để trực tiếp nhắn tin cho bạn.")
        make_ctk_label(card, text=desc_text, app=self, fg=self.text_gray, font_size=12, italic=True,
                       justify=tk.CENTER, wraplength=310).pack(pady=(0, 10), padx=16)

        entry_box, entry_val = make_ctk_entry(card, app=self, height=38, font_size=14)
        entry_box.pack(fill=tk.X, padx=20, pady=(0, 14))
        if hasattr(self, "make_context_menu"):
            self.make_context_menu(entry_val)

        current_val = self.load_zalo_phone_from_xml()
        if current_val:
            entry_val.insert(0, current_val)
        entry_val.focus()

        def save_val():
            new_val = entry_val.get().strip()
            self.save_zalo_phone_to_xml(new_val)
            self.show_custom_info(_("Thành công"), _("Đã lưu thông tin liên hệ Zalo / Điện thoại thành công!"), parent=dialog)
            dialog.destroy()

        btn_frame = make_ctk_card(card, app=self, fg_color="transparent", corner_radius=0)
        btn_frame.pack(fill=tk.X, padx=20, pady=(0, 14))

        btn_save = make_ctk_button(btn_frame, _("Lưu lại"), save_val, app=self, height=34)
        btn_save.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))

        btn_cancel = make_ctk_button(btn_frame, _("Hủy bỏ"), dialog.destroy, app=self,
                                     fg=self.btn_cancel_bg, hover="#4B5563", text_color=self.btn_cancel_fg, height=34)
        btn_cancel.pack(side=tk.RIGHT, fill=tk.X, expand=True, padx=(4, 0))

        center_toplevel_96dpi(dialog, self, 370, 235)
        dialog.deiconify()

        setup_dialog_keyboard(
            dialog,
            on_enter=save_val,
            on_escape=dialog.destroy,
            default_focus=entry_val,
            parent=self,
            nav_widgets=[entry_val, btn_save, btn_cancel],
            accent_color=self.btn_color,
        )


    def show_server_settings_dialog(self):
        from gui.ctk_ui import make_ctk_card, make_ctk_label, make_ctk_entry, make_ctk_button, make_ctk_dialog_header, center_toplevel_96dpi
        dialog = tk.Toplevel(self)
        dialog.withdraw()
        dialog.title(_("Cài đặt Máy chủ (Signaling Server)"))
        dialog.resizable(False, False)
        dialog.configure(bg=self.bg_color)
        dialog.transient(self)
        dialog.grab_set()

        card = make_ctk_card(dialog, app=self, corner_radius=14)
        card.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

        make_ctk_dialog_header(card, _("CẤU HÌNH MÁY CHỦ SIGNALING"), app=self, variant="mauve", font_size=15, pady=(14, 6))

        desc_text = _("Nhập danh sách tên miền hoặc IP máy chủ (Cách nhau bằng dấu phẩy để dự phòng)")
        make_ctk_label(card, text=desc_text, app=self, fg=self.text_gray, font_size=12, italic=True,
                       justify=tk.CENTER, wraplength=340).pack(pady=(0, 10), padx=16)

        form_frame = make_ctk_card(card, app=self, fg_color="transparent", corner_radius=0)
        form_frame.pack(fill=tk.BOTH, expand=True, padx=20)

        make_ctk_label(form_frame, text=_("Danh sách Máy chủ:"), app=self, fg=self.text_gray,
                       font_size=12, anchor="w").pack(anchor=tk.W)
        hosts_box, entry_hosts = make_ctk_entry(form_frame, app=self, height=36, font_size=13)
        hosts_box.pack(fill=tk.X, pady=(3, 10))

        make_ctk_label(form_frame, text=_("Cổng kết nối (Port):"), app=self, fg=self.text_gray,
                       font_size=12, anchor="w").pack(anchor=tk.W)
        port_box, entry_port = make_ctk_entry(form_frame, app=self, height=36, font_size=13)
        port_box.pack(fill=tk.X, pady=(3, 12))

        if hasattr(self, "make_context_menu"):
            self.make_context_menu(entry_hosts)
            self.make_context_menu(entry_port)

        import core.config as _sig_cfg
        current_hosts = ", ".join(_sig_cfg.SIGNALING_SERVER_HOSTS)
        entry_hosts.insert(0, current_hosts)
        entry_port.insert(0, str(_sig_cfg.SIGNALING_SERVER_PORT))
        entry_hosts.focus()

        def save_config():
            new_hosts_str = entry_hosts.get().strip()
            new_port_str = entry_port.get().strip()
            
            if not new_hosts_str or not new_port_str:
                self.show_custom_error(_("Lỗi"), _("Vui lòng nhập đầy đủ thông tin!"), parent=dialog)
                return

            new_hosts_list = [h.strip() for h in new_hosts_str.split(',') if h.strip()]
            if not new_hosts_list:
                self.show_custom_error(_("Lỗi"), _("Vui lòng nhập đầy đủ thông tin!"), parent=dialog)
                return
                
            try:
                new_port = int(new_port_str)
                if not (1 <= new_port <= 65535):
                    raise ValueError("Port out of range")
            except ValueError:
                self.show_custom_error(_("Lỗi"), _("Cổng kết nối (Port) phải là số!"), parent=dialog)
                return
                
            global SIGNALING_SERVER_HOSTS, SIGNALING_SERVER_PORT
            SIGNALING_SERVER_HOSTS = list(new_hosts_list)
            SIGNALING_SERVER_PORT = new_port
            _sig_cfg.update_signaling_config(new_hosts_list, new_port)
            
            try:
                import configparser
                read_ini = _sig_cfg.get_server_ini_path(for_write=False)
                ini_file = _sig_cfg.get_server_ini_path(for_write=True)
                config = configparser.ConfigParser()
                if os.path.exists(read_ini):
                    config.read(read_ini, encoding='utf-8')
                if 'server' not in config:
                    config.add_section('server')
                config['server']['host'] = ", ".join(new_hosts_list)
                config['server']['port'] = str(new_port)
                with open(ini_file, 'w', encoding='utf-8') as f:
                    config.write(f)

                dialog.destroy()

                # Khởi động lại quá trình retry kết nối tới Signaling Server ngay lập tức từ đầu danh sách mới
                if hasattr(self, "restart_signaling_connection"):
                    self.restart_signaling_connection()

                # Đồng bộ cấu hình mới xuống Broker nền (Session 0) nếu đang chạy trên Windows
                if sys.platform == "win32":
                    def _sync_broker_sig(h_list=list(new_hosts_list), p_val=new_port):
                        try:
                            from core.broker import notify_broker_signaling_update
                            notify_broker_signaling_update(hosts=h_list, port=p_val)
                        except Exception:
                            pass
                    threading.Thread(target=_sync_broker_sig, daemon=True).start()

                self.show_custom_info(
                    _("Thành công"),
                    _("Đã cập nhật máy chủ thành công!\nĐang kết nối lại tới máy chủ Signaling mới..."),
                    parent=self,
                )
            except Exception as e:
                self.show_custom_error(_("Lỗi"), _("Không thể lưu file server.ini: ") + str(e), parent=dialog)

        btn_frame = make_ctk_card(card, app=self, fg_color="transparent", corner_radius=0)
        btn_frame.pack(fill=tk.X, padx=20, pady=(2, 14))
        
        btn_save = make_ctk_button(btn_frame, _("Lưu lại"), save_config, app=self, height=34)
        btn_save.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        
        btn_cancel = make_ctk_button(btn_frame, _("Hủy bỏ"), dialog.destroy, app=self,
                                     fg=self.btn_cancel_bg, hover="#4B5563", text_color=self.btn_cancel_fg, height=34)
        btn_cancel.pack(side=tk.RIGHT, fill=tk.X, expand=True, padx=(4, 0))

        center_toplevel_96dpi(dialog, self, 390, 325)
        dialog.deiconify()

        setup_dialog_keyboard(
            dialog,
            on_enter=save_config,
            on_escape=dialog.destroy,
            default_focus=entry_hosts,
            parent=self,
            nav_widgets=[entry_hosts, entry_port, btn_save, btn_cancel],
            accent_color=self.btn_color,
        )


    def update_fixed_password_indicator(self):
        if hasattr(self, 'fixed_pass_indicator'):
            if self.fixed_password:
                self.fixed_pass_indicator.config(text=_("● Mật khẩu cố định: Đang hoạt động"))
            else:
                self.fixed_pass_indicator.config(text="")


    def open_set_fixed_password_dialog(self):
        from gui.ctk_ui import make_ctk_card, make_ctk_label, make_ctk_entry, make_ctk_button, make_ctk_checkbox, make_ctk_dialog_header, center_toplevel_96dpi
        dialog = tk.Toplevel(self)
        dialog.withdraw()
        dialog.title(_("Mật khẩu cố định"))
        dialog.resizable(False, False)
        dialog.configure(bg=self.bg_color)
        dialog.transient(self)
        dialog.grab_set()

        card = make_ctk_card(dialog, app=self, corner_radius=14)
        card.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

        make_ctk_dialog_header(card, _("CÀI ĐẶT MẬT KHẨU CỐ ĐỊNH"), app=self, variant="peach", font_size=15, pady=(14, 6))

        desc_text = _("Đặt mật khẩu cố định giúp đối tác kết nối vào máy của bạn mà không cần hỏi mật khẩu ngẫu nhiên. (Để trống để tắt tính năng này)")
        make_ctk_label(card, text=desc_text, app=self, fg=self.text_gray, font_size=12, italic=True,
                       justify=tk.CENTER, wraplength=330).pack(pady=(0, 10), padx=16)

        show_pass = tk.BooleanVar(value=False)
        pass_box, entry_pass = make_ctk_entry(card, app=self, height=38, show="*", font_size=14)
        pass_box.pack(fill=tk.X, padx=20, pady=(0, 8))
        if hasattr(self, "make_context_menu"):
            self.make_context_menu(entry_pass, replace_on_paste=True)
        if self.fixed_password:
            entry_pass.insert(0, self.fixed_password)

        def toggle_password():
            if show_pass.get():
                entry_pass.config(show="")
            else:
                entry_pass.config(show="*")

        chk_show = make_ctk_checkbox(card, text=_("Hiển thị mật khẩu"), variable=show_pass,
                                     command=toggle_password, app=self, font_size=12)
        chk_show.pack(anchor=tk.W, padx=22, pady=(0, 14))

        def save_password():
            new_pass = entry_pass.get().strip()
            self.save_fixed_password(new_pass)
            self.update_fixed_password_indicator()
            
            if new_pass:
                self.show_custom_info(_("Thành công"), _("Đã lưu mật khẩu cố định thành công!"), parent=dialog)
            else:
                self.show_custom_info(_("Thành công"), _("Đã tắt mật khẩu cố định thành công!"), parent=dialog)
            dialog.destroy()

        btn_frame = make_ctk_card(card, app=self, fg_color="transparent", corner_radius=0)
        btn_frame.pack(fill=tk.X, padx=20, pady=(0, 14))

        btn_save = make_ctk_button(btn_frame, _("Lưu lại"), save_password, app=self, height=34)
        btn_save.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))

        btn_cancel = make_ctk_button(btn_frame, _("Hủy bỏ"), dialog.destroy, app=self,
                                     fg=self.btn_cancel_bg, hover="#4B5563", text_color=self.btn_cancel_fg, height=34)
        btn_cancel.pack(side=tk.RIGHT, fill=tk.X, expand=True, padx=(4, 0))

        center_toplevel_96dpi(dialog, self, 380, 265)
        dialog.deiconify()

        setup_dialog_keyboard(
            dialog,
            on_enter=save_password,
            on_escape=dialog.destroy,
            default_focus=entry_pass,
            parent=self,
            nav_widgets=[entry_pass, chk_show, btn_save, btn_cancel],
            accent_color=self.btn_color,
        )


    def _startup_run_key_name(self):
        return "RemoteDesktopHost" if getattr(self, "is_host_only", False) else "RemoteDesktopP2P"

    def is_startup_enabled(self):
        if sys.platform != "win32":
            import os
            desktop_name = "RemoteDesktopHost.desktop" if getattr(self, "is_host_only", False) else "RemoteDesktopP2P.desktop"
            autostart_path = os.path.expanduser(f"~/.config/autostart/{desktop_name}")
            return os.path.exists(autostart_path)
        import winreg
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        key_name = self._startup_run_key_name()
        approved_key_path = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ)
            try:
                value, _type = winreg.QueryValueEx(key, key_name)
                winreg.CloseKey(key)
            except FileNotFoundError:
                winreg.CloseKey(key)
                return False
            
            # Check if StartupApproved has disabled it (Windows 11)
            try:
                approved_key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, approved_key_path, 0, winreg.KEY_READ)
                approved_val, _type = winreg.QueryValueEx(approved_key, key_name)
                winreg.CloseKey(approved_key)
                # First byte: 02=enabled, 03/06=disabled
                if isinstance(approved_val, bytes) and len(approved_val) >= 1 and approved_val[0] != 0x02:
                    return False
            except FileNotFoundError:
                pass  # No approved entry = not blocked
            except Exception:
                pass
            
            return True
        except Exception:
            return False


    def toggle_startup(self):
        import sys
        import os
        
        enabled = self.startup_var.get()

        if sys.platform != "win32":
            autostart_dir = os.path.expanduser("~/.config/autostart")
            desktop_name = "RemoteDesktopHost.desktop" if getattr(self, "is_host_only", False) else "RemoteDesktopP2P.desktop"
            autostart_path = os.path.join(autostart_dir, desktop_name)
            if enabled:
                try:
                    os.makedirs(autostart_dir, exist_ok=True)
                    if getattr(sys, 'frozen', False):
                        exe_path = sys.executable
                    else:
                        exe_path = f'{sys.executable} "{os.path.abspath(sys.argv[0])}"'
                    
                    app_name = "Easy Remote Desktop Host" if getattr(self, "is_host_only", False) else "Easy Remote Desktop"
                    desktop_entry = f"""[Desktop Entry]
Type=Application
Exec={exe_path}
Hidden=false
NoDisplay=false
X-GNOME-Autostart-enabled=true
Name={app_name}
Comment=Remote Desktop P2P AutoStart
"""
                    with open(autostart_path, "w") as f:
                        f.write(desktop_entry)
                    os.chmod(autostart_path, 0o755)
                    self.show_custom_info(_("Thành công"), _("Đã bật tính năng chạy khi mở máy thành công!"))
                except Exception as e:
                    print(f"[Startup] Failed to create autostart entry: {e}")
                    self.show_custom_error(_("Thất bại"), _("Không thể thay đổi cài đặt autostart: ") + str(e))
                    self.startup_var.set(False)
            else:
                try:
                    if os.path.exists(autostart_path):
                        os.remove(autostart_path)
                    self.show_custom_info(_("Thành công"), _("Đã tắt tính năng chạy khi mở máy thành công!"))
                except Exception as e:
                    print(f"[Startup] Failed to remove autostart entry: {e}")
                    self.show_custom_error(_("Thất bại"), _("Không thể thay đổi cài đặt autostart: ") + str(e))
                    self.startup_var.set(True)
            return

        import winreg
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        key_name = self._startup_run_key_name()
        approved_key_path = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
        
        if getattr(sys, 'frozen', False):
            exe_path = sys.executable
        else:
            exe_path = f'"{sys.executable}" "{os.path.abspath(sys.argv[0])}"'
            
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_ALL_ACCESS)
            if enabled:
                winreg.SetValueEx(key, key_name, 0, winreg.REG_SZ, exe_path)
                # Mark as Enabled in StartupApproved (required for Windows 11)
                try:
                    approved_key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, approved_key_path)
                    # 12 bytes: first byte 02 = enabled
                    enabled_value = b'\x02\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00'
                    winreg.SetValueEx(approved_key, key_name, 0, winreg.REG_BINARY, enabled_value)
                    winreg.CloseKey(approved_key)
                    print("[Startup] Set StartupApproved = Enabled for Windows 11")
                except Exception as e:
                    print(f"[Startup] Warning: Could not set StartupApproved: {e}")
                print(f"[Startup] Enabled run on startup: {exe_path}")
                if getattr(self, "is_host_only", False):
                    self.ensure_host_background_agent()
                    self.show_custom_info(
                        _("Thành công"),
                        _("Đã bật chạy khi mở máy.\nDịch vụ nền vẫn luôn chạy để điều khiển màn hình khóa / đăng nhập."),
                    )
                else:
                    self.show_custom_info(_("Thành công"), _("Đã bật tính năng chạy khi mở máy thành công!"))
            else:
                try:
                    winreg.DeleteValue(key, key_name)
                except FileNotFoundError:
                    pass
                # Also remove from StartupApproved
                try:
                    approved_key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, approved_key_path, 0, winreg.KEY_ALL_ACCESS)
                    winreg.DeleteValue(approved_key, key_name)
                    winreg.CloseKey(approved_key)
                except Exception:
                    pass
                self.show_custom_info(_("Thành công"), _("Đã tắt tính năng chạy khi mở máy thành công!"))
            winreg.CloseKey(key)
        except Exception as e:
            print(f"[Startup] Failed to modify registry: {e}")
            self.show_custom_error(_("Thất bại"), _("Không thể thay đổi cài đặt Registry: ") + str(e))
            self.startup_var.set(not enabled)



    def open_zalo(self):
        import webbrowser
        
        # Clean up dead viewer processes
        from core.network_manager import _is_process_alive
        self.active_viewers = [v for v in self.active_viewers if _is_process_alive(v.get("process"))]
        
        phone_val = ""
        comp_name = ""
        
        if len(self.active_viewers) == 1:
            phone_val = self.active_viewers[0]["zalo_phone"]
            comp_name = self.active_viewers[0]["computer_name"]
        elif len(self.active_viewers) > 1:
            from gui.ctk_ui import make_ctk_card, make_ctk_label, make_ctk_button, make_ctk_dialog_header, center_toplevel_96dpi
            dialog = tk.Toplevel(self)
            dialog.withdraw()
            dialog.title(_("Liên hệ Zalo"))
            dialog.resizable(False, False)
            dialog.configure(bg=self.bg_color)
            dialog.transient(self)
            dialog.grab_set()

            card = make_ctk_card(dialog, app=self, corner_radius=14)
            card.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

            make_ctk_dialog_header(card, _("CHỌN ĐỐI TÁC ĐỂ LIÊN HỆ ZALO"), app=self, variant="sky", font_size=14, pady=(12, 10), padx=14)

            zalo_btns = []
            for v in self.active_viewers:
                c_name = v["computer_name"] or _("Không rõ")
                p_val = v["zalo_phone"]
                display_text = f"{c_name} ({p_val if p_val else _('Không có số')})"

                def contact(val=p_val, name=c_name):
                    dialog.destroy()
                    if val:
                        webbrowser.open(f"https://zalo.me/{val}")
                    else:
                        self.show_zalo_error_popup(name)

                btn = make_ctk_button(card, display_text, contact, app=self, fg=self.entry_bg,
                                      hover=self.btn_hover, text_color=self.text_white, height=34, bold=False)
                btn.pack(fill=tk.X, padx=20, pady=4)
                zalo_btns.append(btn)

            center_toplevel_96dpi(dialog, self, 360, 95 + len(self.active_viewers) * 44)
            dialog.deiconify()
            setup_dialog_keyboard(
                dialog,
                on_enter=lambda: zalo_btns[0].invoke() if zalo_btns else dialog.destroy(),
                on_escape=dialog.destroy,
                default_focus=zalo_btns[0] if zalo_btns else None,
                parent=self,
                nav_widgets=zalo_btns,
                accent_color=self.btn_color,
            )
            return
        else:
            phone_val = self.load_zalo_phone_from_xml()
            comp_name = ""
            
        if phone_val:
            webbrowser.open(f"https://zalo.me/{phone_val}")
        else:
            self.show_zalo_error_popup(comp_name)


    def show_zalo_error_popup(self, comp_name=""):
        from gui.ctk_ui import make_ctk_card, make_ctk_label, make_ctk_button, make_ctk_dialog_header, center_toplevel_96dpi
        dialog = tk.Toplevel(self)
        dialog.withdraw()
        dialog.title(_("Liên hệ Zalo"))
        dialog.resizable(False, False)
        dialog.configure(bg=self.bg_color)
        dialog.transient(self)
        dialog.grab_set()

        card = make_ctk_card(dialog, app=self, corner_radius=14)
        card.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

        title_text = _("LIÊN HỆ ZALO")
        if comp_name:
            title_text = _("ZALO:") + f" {comp_name.upper()}"

        make_ctk_dialog_header(card, title_text, app=self, variant="sky", font_size=14, pady=(14, 8))

        val_box = make_ctk_card(card, app=self, fg_color=self.entry_bg, corner_radius=10, height=40)
        val_box.pack(fill=tk.X, padx=24, pady=(0, 14))
        make_ctk_label(val_box, text=_("Chưa có liên lạc"), app=self, fg="#2ECC71", bg_fallback=self.entry_bg,
                       font_size=18, bold=True).pack(pady=6)

        btn_ok = make_ctk_button(card, _("Đóng"), dialog.destroy, app=self, width=120, height=34)
        btn_ok.pack(pady=(0, 14))

        center_toplevel_96dpi(dialog, self, 350, 185)
        dialog.deiconify()
        setup_dialog_keyboard(
            dialog,
            on_enter=dialog.destroy,
            on_escape=dialog.destroy,
            default_focus=btn_ok,
            parent=self,
            nav_widgets=[btn_ok],
            accent_color=self.btn_color,
        )


    def open_phone_dialog(self):
        from core.network_manager import _is_process_alive
        self.active_viewers = [v for v in self.active_viewers if _is_process_alive(v.get("process"))]
        
        phone_val = ""
        comp_name = ""
        
        if len(self.active_viewers) == 1:
            phone_val = self.active_viewers[0]["zalo_phone"]
            comp_name = self.active_viewers[0]["computer_name"]
        elif len(self.active_viewers) > 1:
            from gui.ctk_ui import make_ctk_card, make_ctk_label, make_ctk_button, make_ctk_dialog_header, center_toplevel_96dpi
            dialog = tk.Toplevel(self)
            dialog.withdraw()
            dialog.title(_("Chọn đối tác"))
            dialog.resizable(False, False)
            dialog.configure(bg=self.bg_color)
            dialog.transient(self)
            dialog.grab_set()

            card = make_ctk_card(dialog, app=self, corner_radius=14)
            card.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

            make_ctk_dialog_header(card, _("CHỌN ĐỐI TÁC XEM ĐIỆN THOẠI"), app=self, variant="peach", font_size=14, pady=(12, 10), padx=14)

            phone_btns = []
            for v in self.active_viewers:
                c_name = v["computer_name"] or _("Không rõ")
                p_val = v["zalo_phone"]
                display_text = f"{c_name} ({p_val if p_val else _('Không có số')})"

                def show_phone(val=p_val, name=c_name):
                    dialog.destroy()
                    self.show_phone_number_popup(val, name)

                btn = make_ctk_button(card, display_text, show_phone, app=self, fg=self.entry_bg,
                                      hover=self.btn_hover, text_color=self.text_white, height=34, bold=False)
                btn.pack(fill=tk.X, padx=20, pady=4)
                phone_btns.append(btn)

            center_toplevel_96dpi(dialog, self, 360, 95 + len(self.active_viewers) * 44)
            dialog.deiconify()
            setup_dialog_keyboard(
                dialog,
                on_enter=lambda: phone_btns[0].invoke() if phone_btns else dialog.destroy(),
                on_escape=dialog.destroy,
                default_focus=phone_btns[0] if phone_btns else None,
                parent=self,
                nav_widgets=phone_btns,
                accent_color=self.btn_color,
            )
            return
        else:
            phone_val = self.load_zalo_phone_from_xml()
            comp_name = ""
            
        self.show_phone_number_popup(phone_val, comp_name)


    def show_phone_number_popup(self, phone_val, comp_name=""):
        from gui.ctk_ui import make_ctk_card, make_ctk_label, make_ctk_button, make_ctk_dialog_header, center_toplevel_96dpi
        dialog = tk.Toplevel(self)
        dialog.withdraw()
        dialog.title(_("Điện thoại liên hệ"))
        dialog.resizable(False, False)
        dialog.configure(bg=self.bg_color)
        dialog.transient(self)
        dialog.grab_set()

        card = make_ctk_card(dialog, app=self, corner_radius=14)
        card.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

        title_text = _("SỐ ĐIỆN THOẠI LIÊN HỆ")
        if comp_name:
            title_text = _("ĐIỆN THOẠI:") + f" {comp_name.upper()}"

        make_ctk_dialog_header(card, title_text, app=self, variant="peach", font_size=14, pady=(14, 8))

        display_text = phone_val if phone_val else _("Chưa có liên lạc")
        val_box = make_ctk_card(card, app=self, fg_color=self.entry_bg, corner_radius=10, height=40)
        val_box.pack(fill=tk.X, padx=24, pady=(0, 14))
        make_ctk_label(val_box, text=display_text, app=self, fg="#2ECC71", bg_fallback=self.entry_bg,
                       font_size=18, bold=True).pack(pady=6)

        btn_ok = make_ctk_button(card, _("Đóng"), dialog.destroy, app=self, width=120, height=34)
        btn_ok.pack(pady=(0, 14))

        center_toplevel_96dpi(dialog, self, 350, 185)
        dialog.deiconify()
        setup_dialog_keyboard(
            dialog,
            on_enter=dialog.destroy,
            on_escape=dialog.destroy,
            default_focus=btn_ok,
            parent=self,
            nav_widgets=[btn_ok],
            accent_color=self.btn_color,
        )


    def maybe_show_disclaimer(self):
        if self.is_headless or getattr(self, "disclaimer_accepted", False):
            return
        self.show_disclaimer_dialog(require_accept=True)

    def show_disclaimer_dialog(self, require_accept=False):
        from core.disclaimer import load_disclaimer_text
        from tkinter import ttk
        from gui.ctk_ui import make_ctk_card, make_ctk_label, make_ctk_button, make_ctk_dialog_header
        from gui.themes import apply_ttk_theme_styles
        body = load_disclaimer_text(self.current_lang.get() if hasattr(self, "current_lang") else "vi")
        if not body:
            body = load_disclaimer_text("vi")

        dlg = tk.Toplevel(self)
        dlg.withdraw()
        dlg.title(_("Tuyên bố miễn trừ trách nhiệm"))
        dlg.configure(bg=self.bg_color)
        dlg.transient(self)
        dlg.resizable(True, True)
        apply_ttk_theme_styles(dlg)
        set_dialog_app_icon(dlg)
        try:
            dlg.grab_set()
        except Exception:
            pass

        body_fg = getattr(self, "entry_fg", getattr(self, "text_white", "#1A2332"))
        body_bg = getattr(self, "entry_bg", "#FFFFFF")

        outer = make_ctk_card(dlg, app=self, corner_radius=16)
        outer.pack(fill=tk.BOTH, expand=True, padx=14, pady=14)

        make_ctk_dialog_header(
            outer,
            _("Tuyên bố miễn trừ trách nhiệm"),
            app=self,
            variant="mauve",
            font_size=16,
            pady=(14, 8),
            padx=16,
        )

        btns = make_ctk_card(outer, app=self, fg_color="transparent", corner_radius=0)
        btns.pack(side=tk.BOTTOM, pady=(4, 14))

        def accept():
            self.disclaimer_accepted = True
            try:
                self.save_window_position()
            except Exception:
                pass
            dlg.destroy()

        def decline():
            try:
                dlg.destroy()
            except Exception:
                pass
            try:
                self.destroy()
            except Exception:
                pass
            os._exit(0)

        if require_accept:
            make_ctk_label(
                outer,
                text=_("Bạn phải đồng ý để tiếp tục sử dụng phần mềm."),
                app=self,
                fg=getattr(self, "text_gray", "#A0A0A0"),
                font_size=11,
                italic=True,
            ).pack(side=tk.BOTTOM, pady=(0, 6))
            btn_accept = make_ctk_button(btns, _("Tôi đã đọc và đồng ý"), accept, app=self, width=185, height=36)
            btn_accept.pack(side=tk.LEFT, padx=6)
            btn_decline = make_ctk_button(btns, _("Không đồng ý — Thoát"), decline, app=self,
                                          fg="#E05252", hover="#C04242", text_color="#FFFFFF", width=185, height=36)
            btn_decline.pack(side=tk.LEFT, padx=6)
            dlg.protocol("WM_DELETE_WINDOW", decline)
            disc_nav = [btn_accept, btn_decline]
            disc_default = btn_accept
        else:
            btn_close_disc = make_ctk_button(btns, _("Đóng"), dlg.destroy, app=self,
                                             fg="#E05252", hover="#C04242", text_color="#FFFFFF", width=130, height=36)
            btn_close_disc.pack()
            dlg.protocol("WM_DELETE_WINDOW", dlg.destroy)
            disc_nav = [btn_close_disc]
            disc_default = btn_close_disc

        wrap = make_ctk_card(outer, app=self, fg_color=body_bg, corner_radius=10)
        wrap.pack(fill=tk.BOTH, expand=True, padx=16, pady=(0, 8))
        scroll = ttk.Scrollbar(wrap, orient=tk.VERTICAL)
        scroll.pack(side=tk.RIGHT, fill=tk.Y, padx=(0, 4), pady=6)
        txt = tk.Text(
            wrap,
            wrap=tk.WORD,
            font=(APP_FONT_NAME, 9),
            fg=body_fg,
            bg=body_bg,
            insertbackground=body_fg,
            relief=tk.FLAT,
            bd=8,
            yscrollcommand=scroll.set,
            highlightthickness=0,
        )
        txt.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(4, 0), pady=4)
        scroll.config(command=txt.yview)
        txt.insert("1.0", body)
        txt.tag_add("body", "1.0", "end")
        txt.tag_configure("body", foreground=body_fg, background=body_bg)
        txt.configure(fg=body_fg, bg=body_bg, insertbackground=body_bg, takefocus=0)
        txt.bind("<Key>", lambda e: "break")
        txt.bind("<<Paste>>", lambda e: "break")
        txt.bind("<<Cut>>", lambda e: "break")

        setup_dialog_keyboard(
            dlg,
            on_enter=accept if require_accept else dlg.destroy,
            on_escape=decline if require_accept else dlg.destroy,
            default_focus=disc_default,
            parent=self,
            nav_widgets=disc_nav,
            accent_color=self.btn_color,
            enable_up_down=False,
        )
        dlg.bind("<Up>", lambda e: (txt.yview_scroll(-2, "units"), "break")[1])
        dlg.bind("<Down>", lambda e: (txt.yview_scroll(2, "units"), "break")[1])
        dlg.bind("<Prior>", lambda e: (txt.yview_scroll(-1, "pages"), "break")[1])
        dlg.bind("<Next>", lambda e: (txt.yview_scroll(1, "pages"), "break")[1])

        dlg.update_idletasks()
        dw, dh = 580, 490
        try:
            self.update_idletasks()
            ax = int(self.winfo_rootx())
            ay = int(self.winfo_rooty())
            aw = int(self.winfo_width())
            ah = int(self.winfo_height())
            if aw < 80 or ah < 80:
                import re
                geo = getattr(self, "last_normal_geometry", None) or self.geometry()
                m = re.match(r"(\d+)x(\d+)([+-]\d+)([+-]\d+)", str(geo))
                if m:
                    aw, ah = int(m.group(1)), int(m.group(2))
                    ax, ay = int(m.group(3)), int(m.group(4))
            x = ax + (aw - dw) // 2
            y = ay + (ah - dh) // 2
        except Exception:
            x, y = 80, 80
        dlg.geometry(f"{dw}x{dh}+{x}+{y}")
        set_dialog_app_icon(dlg)
        dlg.deiconify()
        dlg.lift()
        try:
            dlg.focus_force()
        except Exception:
            pass
        if require_accept:
            self.wait_window(dlg)

    def show_about_dialog(self):
        from gui.ctk_ui import make_ctk_card, make_ctk_label, make_ctk_button, make_ctk_dialog_header, center_toplevel_96dpi
        about = tk.Toplevel(self)
        about.withdraw()
        about.title(_("About"))
        about.resizable(False, False)
        about.configure(bg=self.bg_color)
        about.transient(self)
        about.grab_set()

        card = make_ctk_card(about, app=self, corner_radius=16)
        card.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

        about_title_str = (
            "Easy QuickSupport"
            if getattr(self, "is_quicksupport", False)
            else ("Easy Remote Desktop Host" if getattr(self, "is_host_only", False) else "Easy Remote Desktop")
        )
        make_ctk_dialog_header(card, about_title_str, app=self, variant="mauve", font_size=17, pady=(16, 2))
        make_ctk_label(card, text=_("AI Pro Version"), app=self, fg=self.btn_color, font_size=13, bold=True).pack(pady=(4, 8))
        make_ctk_label(card, text=_("Liên hệ: Mr. Tuyến - 0941 261 771"), app=self, fg=self.text_gray, font_size=13).pack(pady=(0, 12))

        disc_btn = make_ctk_button(
            card,
            _("Tuyên bố miễn trừ trách nhiệm"),
            lambda: (about.grab_release(), about.destroy(), self.show_disclaimer_dialog(require_accept=False)),
            app=self,
            fg=self.entry_bg,
            hover=self.btn_hover,
            text_color=self.btn_color,
            height=30,
            font_size=12,
        )
        disc_btn.pack(padx=28, fill=tk.X, pady=(0, 10))

        close_btn = make_ctk_button(card, _("Đóng"), about.destroy, app=self,
                                    fg="#E05252", hover="#C04242", text_color="#FFFFFF", width=130, height=34)
        close_btn.pack(pady=(0, 16))

        center_toplevel_96dpi(about, self, 360, 235)
        about.deiconify()
        setup_dialog_keyboard(
            about,
            on_enter=about.destroy,
            on_escape=about.destroy,
            default_focus=close_btn,
            parent=self,
            nav_widgets=[disc_btn, close_btn],
            accent_color=self.btn_color,
        )
        self.wait_window(about)


    def show_custom_info(self, title, message, parent=None, auto_close_sec=None):
        if getattr(self, 'is_headless', False):
            print(f"[Info] {title}: {message}")
            return
        from gui.ctk_ui import make_ctk_card, make_ctk_label, make_ctk_button, center_toplevel_96dpi
        p = parent if parent else self

        dialog = tk.Toplevel(p)
        dialog.withdraw()
        dialog.title(title)
        dialog.resizable(False, False)
        dialog.configure(bg=self.bg_color)
        dialog.attributes("-topmost", True)
        dialog.transient(p)
        dialog.grab_set()

        card = make_ctk_card(dialog, app=self, corner_radius=14)
        card.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

        content_frame = make_ctk_card(card, app=self, fg_color="transparent", corner_radius=0)
        content_frame.pack(fill=tk.BOTH, expand=True, padx=18, pady=(18, 12))

        badge = make_ctk_card(content_frame, app=self, fg_color=self.entry_bg, corner_radius=20, width=40, height=40)
        badge.pack(side=tk.LEFT, anchor=tk.N, padx=(0, 14))
        badge.pack_propagate(False)
        make_ctk_label(badge, text="ℹ", app=self, fg=self.btn_color, bg_fallback=self.entry_bg,
                       font_size=20, bold=True).pack(expand=True)

        make_ctk_label(content_frame, text=message, app=self, fg=self.text_white, font_size=13,
                       wraplength=315, justify=tk.LEFT, anchor="w").pack(side=tk.LEFT, fill=tk.BOTH, expand=True, anchor=tk.N)

        btn_frame = make_ctk_card(card, app=self, fg_color="transparent", corner_radius=0)
        btn_frame.pack(fill=tk.X, padx=18, pady=(0, 14))

        btn_ok = make_ctk_button(btn_frame, _("OK"), dialog.destroy, app=self, width=110, height=34)
        btn_ok.pack(side=tk.RIGHT)

        if auto_close_sec is not None:
            def update_countdown(remaining):
                if not dialog.winfo_exists():
                    return
                if remaining > 0:
                    btn_ok.config(text=f"{_('OK')} ({remaining}s)")
                    btn_ok.config(bg=self.btn_hover if remaining % 2 == 0 else self.btn_color)
                    dialog.after(1000, update_countdown, remaining - 1)
                else:
                    dialog.destroy()
            update_countdown(auto_close_sec)

        center_toplevel_96dpi(dialog, p, 430, 185)
        dialog.deiconify()

        setup_dialog_keyboard(
            dialog,
            on_enter=dialog.destroy,
            on_escape=dialog.destroy,
            default_focus=btn_ok,
            parent=p,
            nav_widgets=[btn_ok],
            accent_color=self.btn_color,
        )
        self.wait_window(dialog)
        self.force_repaint()


    def show_custom_error(self, title, message, parent=None):
        if getattr(self, 'is_headless', False):
            print(f"[Error] {title}: {message}", file=sys.stderr)
            return
        from gui.ctk_ui import make_ctk_card, make_ctk_label, make_ctk_button, center_toplevel_96dpi
        p = parent if parent else self

        dialog = tk.Toplevel(p)
        dialog.withdraw()
        dialog.title(title)
        dialog.resizable(False, False)
        dialog.configure(bg=self.bg_color)
        dialog.attributes("-topmost", True)
        dialog.transient(p)
        dialog.grab_set()

        card = make_ctk_card(dialog, app=self, corner_radius=14)
        card.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

        content_frame = make_ctk_card(card, app=self, fg_color="transparent", corner_radius=0)
        content_frame.pack(fill=tk.BOTH, expand=True, padx=18, pady=(18, 12))

        badge = make_ctk_card(content_frame, app=self, fg_color=self.entry_bg, corner_radius=20, width=40, height=40)
        badge.pack(side=tk.LEFT, anchor=tk.N, padx=(0, 14))
        badge.pack_propagate(False)
        make_ctk_label(badge, text="⚠", app=self, fg="#E05252", bg_fallback=self.entry_bg,
                       font_size=20, bold=True).pack(expand=True)

        make_ctk_label(content_frame, text=message, app=self, fg=self.text_white, font_size=13,
                       wraplength=315, justify=tk.LEFT, anchor="w").pack(side=tk.LEFT, fill=tk.BOTH, expand=True, anchor=tk.N)

        btn_frame = make_ctk_card(card, app=self, fg_color="transparent", corner_radius=0)
        btn_frame.pack(fill=tk.X, padx=18, pady=(0, 14))

        btn_ok = make_ctk_button(btn_frame, _("OK"), dialog.destroy, app=self,
                                 fg="#E05252", hover="#C0392B", text_color="#FFFFFF", width=100, height=34)
        btn_ok.pack(side=tk.RIGHT)

        center_toplevel_96dpi(dialog, p, 430, 185)
        dialog.deiconify()

        setup_dialog_keyboard(
            dialog,
            on_enter=dialog.destroy,
            on_escape=dialog.destroy,
            default_focus=btn_ok,
            parent=p,
            nav_widgets=[btn_ok],
            accent_color="#E05252",
        )
        self.wait_window(dialog)


    def _show_lan_error_dialog(self, public_ip=""):
        if getattr(self, 'is_headless', False):
            print("[LAN Error] Kết nối LAN thất bại - Firewall có thể đang chặn kết nối.")
            return
        from gui.ctk_ui import make_ctk_card, make_ctk_label, make_ctk_button, center_toplevel_96dpi

        dialog = tk.Toplevel(self)
        dialog.withdraw()
        dialog.title(_("Lỗi kết nối mạng LAN"))
        dialog.resizable(False, False)
        dialog.configure(bg=self.bg_color)
        dialog.attributes("-topmost", True)
        dialog.transient(self)
        dialog.grab_set()

        card = make_ctk_card(dialog, app=self, corner_radius=16, border_width=2, border_color="#E05252")
        card.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

        title_frame = make_ctk_card(card, app=self, fg_color="transparent", corner_radius=0)
        title_frame.pack(fill=tk.X, padx=18, pady=(14, 0))

        make_ctk_label(title_frame, text="⚠", app=self, fg="#E05252", font_size=26, bold=True).pack(side=tk.LEFT, padx=(0, 10))
        title_col = make_ctk_card(title_frame, app=self, fg_color="transparent", corner_radius=0)
        title_col.pack(side=tk.LEFT, fill=tk.BOTH)
        make_ctk_label(title_col, text=_("Kết nối mạng LAN thất bại"), app=self, fg="#E05252",
                       font_size=16, bold=True, anchor="w").pack(anchor="w")
        make_ctk_label(title_col, text=_("Cả hai máy cùng mạng nội bộ nhưng không kết nối được trực tiếp"),
                       app=self, fg=self.text_gray, font_size=11, anchor="w").pack(anchor="w")

        info_frame = make_ctk_card(card, app=self, fg_color=self.entry_bg, corner_radius=12)
        info_frame.pack(fill=tk.X, padx=18, pady=(12, 0))

        make_ctk_label(info_frame, text=E(_("📋  Thông tin kỹ thuật")), app=self, fg=self.btn_color,
                       bg_fallback=self.entry_bg, font_size=12, bold=True, anchor="w").pack(fill=tk.X, padx=12, pady=(8, 4))

        rows = [
            (_("Public IP phát hiện"), public_ip if public_ip else "N/A"),
            (_("Trạng thái"),          _("Cùng Public IP → cùng Router/Mạng nội bộ")),
            (_("Phương thức thử"),     _("Kết nối TCP trực tiếp qua Local IP (LAN)")),
            (_("Kết quả"),             _("❌  Tất cả địa chỉ LAN đều không phản hồi")),
        ]
        for label, value in rows:
            row = make_ctk_card(info_frame, app=self, fg_color="transparent", corner_radius=0)
            row.pack(fill=tk.X, padx=12, pady=2)
            make_ctk_label(row, text=f"{label}:", app=self, fg=self.text_gray, bg_fallback=self.entry_bg,
                           font_size=11, width=145, anchor="w").pack(side=tk.LEFT)
            make_ctk_label(row, text=value, app=self, fg=self.text_white, bg_fallback=self.entry_bg,
                           font_size=11, bold=True, anchor="w", wraplength=255, justify=tk.LEFT).pack(side=tk.LEFT, fill=tk.X)
        make_ctk_card(info_frame, app=self, fg_color="transparent", height=6).pack()

        make_ctk_label(card, text=E(_("🔧  Cách khắc phục")), app=self, fg="#F39C12",
                       font_size=13, bold=True, anchor="w").pack(fill=tk.X, padx=18, pady=(12, 4))

        steps = [
            ("1", _("Kiểm tra Tường lửa Windows"),
             _("Vào Windows Defender Firewall → Allow an app → đảm bảo RemoteDesktopP2P.exe được phép trên Private & Public network.")),
            ("2", _("Kiểm tra phần mềm diệt virus / VPN"),
             _("Tắt tạm thời các phần mềm Antivirus hoặc VPN có thể đang chặn kết nối nội bộ.")),
            ("3", _("Kiểm tra cổng mạng đang dùng"),
             _("Ứng dụng dùng cổng") + f" {BOUND_PORT}. " + _("Đảm bảo cổng này chưa bị chiếm hoặc bị chặn bởi Firewall.")),
        ]
        for num, title_step, desc in steps:
            sf = make_ctk_card(card, app=self, fg_color="transparent", corner_radius=0)
            sf.pack(fill=tk.X, padx=18, pady=3)
            badge = make_ctk_card(sf, app=self, fg_color=self.btn_color, corner_radius=12, width=24, height=24)
            badge.pack(side=tk.LEFT, anchor="n", padx=(0, 8), pady=2)
            badge.pack_propagate(False)
            make_ctk_label(badge, text=num, app=self, fg="#FFFFFF", bg_fallback=self.btn_color,
                           font_size=11, bold=True).pack(expand=True)
            txt_col = make_ctk_card(sf, app=self, fg_color="transparent", corner_radius=0)
            txt_col.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
            make_ctk_label(txt_col, text=title_step, app=self, fg=self.text_white, font_size=12,
                           bold=True, anchor="w").pack(anchor="w")
            make_ctk_label(txt_col, text=desc, app=self, fg=self.text_gray, font_size=11,
                           anchor="w", wraplength=375, justify=tk.LEFT).pack(anchor="w")

        btn_frame = make_ctk_card(card, app=self, fg_color="transparent", corner_radius=0)
        btn_frame.pack(fill=tk.X, padx=18, pady=(10, 14))
        btn_understood = make_ctk_button(btn_frame, _("Đã hiểu"), dialog.destroy, app=self,
                                         fg="#E05252", hover="#C0392B", text_color="#FFFFFF", width=115, height=34)
        btn_understood.pack(side=tk.RIGHT)

        center_toplevel_96dpi(dialog, self, 480, 440)
        dialog.deiconify()

        setup_dialog_keyboard(
            dialog,
            on_enter=dialog.destroy,
            on_escape=dialog.destroy,
            default_focus=btn_understood,
            parent=self,
            nav_widgets=[btn_understood],
            accent_color="#E05252",
        )
        self.wait_window(dialog)


    def show_custom_question(self, title, message, parent=None):
        if getattr(self, 'is_headless', False):
            print(f"[Question] {title}: {message} -> Auto-confirmed (Yes)")
            return True

        from gui.ctk_ui import make_ctk_card, make_ctk_label, make_ctk_button, center_toplevel_96dpi
        p = parent if parent else self

        dialog = tk.Toplevel(p)
        dialog.withdraw()
        dialog.title(title)
        dialog.resizable(False, False)
        dialog.configure(bg=self.bg_color)
        dialog.attributes("-topmost", True)
        dialog.transient(p)
        dialog.grab_set()

        card = make_ctk_card(dialog, app=self, corner_radius=14)
        card.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

        content_frame = make_ctk_card(card, app=self, fg_color="transparent", corner_radius=0)
        content_frame.pack(fill=tk.BOTH, expand=True, padx=18, pady=(18, 12))

        badge = make_ctk_card(content_frame, app=self, fg_color=self.entry_bg, corner_radius=20, width=40, height=40)
        badge.pack(side=tk.LEFT, anchor=tk.N, padx=(0, 14))
        badge.pack_propagate(False)
        make_ctk_label(badge, text="❓", app=self, fg="#F39C12", bg_fallback=self.entry_bg,
                       font_size=20, bold=True).pack(expand=True)

        make_ctk_label(content_frame, text=message, app=self, fg=self.text_white, font_size=13,
                       wraplength=315, justify=tk.LEFT, anchor="w").pack(side=tk.LEFT, fill=tk.BOTH, expand=True, anchor=tk.N)

        result = [False]

        def on_yes():
            result[0] = True
            dialog.destroy()

        def on_no():
            result[0] = False
            dialog.destroy()

        btn_frame = make_ctk_card(card, app=self, fg_color="transparent", corner_radius=0)
        btn_frame.pack(fill=tk.X, padx=18, pady=(0, 14))

        btn_no = make_ctk_button(btn_frame, _("Không"), on_no, app=self,
                                 fg=self.btn_cancel_bg, hover="#4B5563", text_color=self.btn_cancel_fg,
                                 width=95, height=34)
        btn_no.pack(side=tk.RIGHT, padx=(6, 0))

        btn_yes = make_ctk_button(btn_frame, _("Có"), on_yes, app=self, width=95, height=34)
        btn_yes.pack(side=tk.RIGHT)

        dialog.protocol("WM_DELETE_WINDOW", on_no)
        center_toplevel_96dpi(dialog, p, 430, 185)
        dialog.deiconify()

        setup_dialog_keyboard(
            dialog,
            on_enter=on_yes,
            on_escape=on_no,
            default_focus=btn_yes,
            parent=p,
            nav_widgets=[btn_yes, btn_no],
            accent_color=self.btn_color,
        )
        self.wait_window(dialog)
        return result[0]


    def update_status(self, text, is_error=False, blink=False, is_success=False):
        def _do_update():
            if getattr(self, "is_quicksupport", False) and (is_success or _("thành công") in text.lower() or _("sẵn sàng") in text.lower()) and not is_error and not blink:
                self.status_var.set(_("Sẵn sàng kết nối (Kết nối an toàn)"))
            else:
                self.status_var.set(_("Trạng thái:") + f" {text}")
            
            if not hasattr(self, 'lbl_status'):
                return
                
            if hasattr(self, '_blink_job') and self._blink_job:
                self.after_cancel(self._blink_job)
                self._blink_job = None
                
            dot_w = getattr(self, "lbl_status_dot", None)
            if blink:
                self.lbl_status.config(fg="#FF4D4D")
                if dot_w is not None:
                    dot_w.config(fg="#FF4D4D")
                self._blink_status()
            elif is_error:
                self.lbl_status.config(fg="#FF4D4D")
                if dot_w is not None:
                    dot_w.config(fg="#FF4D4D")
            elif is_success or _("thành công") in text.lower() or _("sẵn sàng") in text.lower() or _("đang dùng máy chủ") in text.lower() or _("đang bị điều khiển") in text.lower():
                ok_col = getattr(self, "status_ok_color", "#2ECC71")
                self.lbl_status.config(fg=ok_col)
                if dot_w is not None:
                    dot_w.config(fg=ok_col)
            else:
                self.lbl_status.config(fg="#8A8A9A")
                if dot_w is not None:
                    dot_w.config(fg="#F39C12")
        
        self.after(0, _do_update)


    def check_if_service_active(self):
        """True only if a background host (service/broker/headless agent) is running — not this GUI."""
        if getattr(self, 'is_headless', False):
            return False
        # 1. Probe Session 0 broker IPC port (12400)
        try:
            import socket
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(0.3)
            res = s.connect_ex(('127.0.0.1', 12400))
            s.close()
            if res == 0:
                return True
        except Exception:
            pass

        # 2. Process check
        my_pid = os.getpid()
        try:
            import psutil
            for proc in psutil.process_iter(['name', 'pid']):
                try:
                    pid = proc.info.get('pid')
                    if pid == my_pid:
                        continue
                    name = (proc.info.get('name') or '').lower()
                    if name in ("remotedesktopservice.exe", "remotedesktophostservice.exe"):
                        return True
                    if name in ("remotedesktopp2p.exe", "remotedesktophost.exe"):
                        try:
                            cmd = proc.cmdline() or []
                            joined = " ".join(str(x) for x in cmd).lower()
                            if "--capture-worker" in joined:
                                continue
                            if "--broker" in joined or "--headless" in joined:
                                return True
                        except (psutil.AccessDenied, psutil.NoSuchProcess):
                            # In Session 0 (SYSTEM), unprivileged user gets AccessDenied reading cmdline
                            return True
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
        except Exception:
            pass
        return False

    def ensure_host_background_agent(self):
        """Ensure SYSTEM Host Windows Service is registered and running (no schtasks/LoLBin spawn)."""
        if sys.platform != "win32":
            return False
        if self.check_if_service_active():
            return True
        try:
            import ctypes
            from ctypes import wintypes
            import subprocess
            is_host = getattr(self, "is_host_only", False)
            service_exe_name = "RemoteDesktopHostService.exe" if is_host else "RemoteDesktopService.exe"
            svc_name = "EasyRemoteDesktopHostService" if is_host else "EasyRemoteDesktopService"

            # 1. Try starting existing Windows SCM Service directly via Win32 API
            try:
                advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
                advapi32.OpenSCManagerW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
                advapi32.OpenSCManagerW.restype = wintypes.HANDLE
                advapi32.OpenServiceW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD]
                advapi32.OpenServiceW.restype = wintypes.HANDLE
                advapi32.StartServiceW.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p]
                advapi32.StartServiceW.restype = wintypes.BOOL
                advapi32.CloseServiceHandle.argtypes = [wintypes.HANDLE]
                advapi32.CloseServiceHandle.restype = wintypes.BOOL

                h_scm = advapi32.OpenSCManagerW(None, None, 0x0001)  # SC_MANAGER_CONNECT
                if h_scm:
                    try:
                        h_svc = advapi32.OpenServiceW(h_scm, svc_name, 0x0010 | 0x0004)  # SERVICE_START | SERVICE_QUERY_STATUS
                        if h_svc:
                            try:
                                advapi32.StartServiceW(h_svc, 0, None)
                            finally:
                                advapi32.CloseServiceHandle(h_svc)
                    finally:
                        advapi32.CloseServiceHandle(h_scm)
            except Exception:
                pass

            for _ in range(8):
                if self.check_if_service_active():
                    print(f"[Host] Background service ({svc_name}) is running.")
                    return True
                time.sleep(0.2)

            # 2. Fallback (if running elevated and service not yet installed): register via our own binary
            service_exe = os.path.join(app_dir, service_exe_name)
            if not os.path.exists(service_exe):
                for sub in (
                    "dist_nuitka_host_service\\windows_service_loop.dist",
                    "dist_nuitka_host_service",
                    "dist_nuitka_service\\windows_service_loop.dist",
                    "dist_nuitka_service",
                    "dist"
                ):
                    cand = os.path.join(app_dir, sub, service_exe_name)
                    if os.path.exists(cand):
                        service_exe = cand
                        break
            if not os.path.exists(service_exe):
                return False
            subprocess.run(
                [service_exe, "--install-service"],
                shell=False,
                creationflags=0x08000000,
                capture_output=True,
                text=True,
                timeout=15,
            )
            for _ in range(12):
                if self.check_if_service_active():
                    print(f"[Host] Background service ({svc_name}) installed and running.")
                    return True
                time.sleep(0.25)
        except Exception as e:
            print(f"[Host] ensure_host_background_agent: {e}")
        return False

    def _poll_signaling_status(self):
        """Polling loop chạy trên main Tkinter thread - kiểm tra Signaling mỗi 3s và cập nhật status UI đáng tin cậy."""
        if not getattr(self, 'running_server', True):
            return

        if not getattr(self, 'is_headless', False) and sys.platform == "win32":
            try:
                import ctypes
                u32 = ctypes.windll.user32
                cur_sig = (bool(u32.GetSystemMetrics(4096)), int(u32.GetSystemMetrics(0)), int(u32.GetSystemMetrics(1)))
                prev_sig = getattr(self, "_last_display_session_sig", None)
                self._last_display_session_sig = cur_sig
                if prev_sig is not None and cur_sig != prev_sig:
                    print(f"[GUI] Display/RDP session metrics changed {prev_sig} -> {cur_sig}, triggering deep UI redraw")
                    self.schedule_session_ui_redraw("poll_metrics")
            except Exception:
                pass
            
        # Check if service became active (skip in QuickSupport mode)
        if not getattr(self, 'is_headless', False) and not getattr(self, 'is_service_active', False) and not getattr(self, 'is_quicksupport', False):
            # Nếu đang có client điều khiển qua GUI, KHÔNG ngắt kết nối giữa chừng!
            if getattr(self, 'active_clients', None):
                return
            if self.check_if_service_active():
                print("[Host GUI] Service has started in background. Switching to service-compatible mode...")
                self.is_service_active = True
                global BOUND_PORT
                BOUND_PORT = 12346
                import core.config; core.config.BOUND_PORT = 12346
                import core.network_manager; core.network_manager.BOUND_PORT = 12346
                import core.host; core.host.BOUND_PORT = 12346
                
                if getattr(self, 'server_socket', None):
                    try:
                        self.server_socket.close()
                        self.server_socket = None
                    except:
                        pass
                
                if hasattr(self, 'restart_signaling_connection'):
                    self.restart_signaling_connection(suppress_disconnect_log=True)
                elif hasattr(self, 'signaling_sockets'):
                    sockets_to_close = list(self.signaling_sockets.values())
                    self.signaling_sockets.clear()
                    for sock in sockets_to_close:
                        try:
                            sock.close()
                        except:
                            pass
                            
        try:
            current_status = self.status_var.get()
            # Chỉ update nếu status đang ở các trạng thái chưa kết nối/đang thử
            is_pending = any(kw in current_status for kw in [
                _("Không thể kết nối Signaling"),
                _("Chưa kết nối Signaling"),
                _("Đang kết nối Signaling"),
                _("Đang thử kết nối tới signaling server"),
                _("Thử kết nối lại trong vòng"),
                _("Đang thử lại"),
                _("chế độ nền"),
                _("Sẵn sàng kết nối"),  # cũng update nếu đang sẵn sàng mà Signaling chưa confirm
            ])
            if is_pending and getattr(self, 'signaling_sockets', {}):
                self.update_status(_("Kết nối Signaling thành công! Sẵn sàng kết nối."), is_success=True)
        except Exception:
            pass
        self.after(3000, self._poll_signaling_status)


    def _blink_status(self):
        if not hasattr(self, 'lbl_status'): return
        current_color = self.lbl_status.cget("fg")
        next_color = self.entry_bg if current_color == "#FF4D4D" else "#FF4D4D"
        self.lbl_status.config(fg=next_color)
        self._blink_job = self.after(500, self._blink_status)
        
    # Background Network Initialization

    def add_firewall_rule_for_app(self):
        # COM native thay cho `netsh` qua shell=True (tránh spawn cmd.exe -> lỗi 0xc0000142
        # khi user vừa login đã Shutdown/Restart).
        if sys.platform != "win32":
            return
        try:
            exe_path = sys.executable if getattr(sys, 'frozen', False) else os.path.abspath(sys.argv[0])
            from os_utils.windows_system import ensure_firewall_rule_native
            ensure_firewall_rule_native("EasyRemoteDesktop_P2P", exe_path)
        except Exception:
            pass


    def configure_uac_registry(self):
        if sys.platform != "win32":
            return
        from utils.windows_uac import apply_remote_uac_desktop_policy
        ok, err = apply_remote_uac_desktop_policy()
        if ok:
            print("[Host] Successfully configured registry (PromptOnSecureDesktop=0, SoftwareSASGeneration=3).")
        elif isinstance(err, PermissionError) or (err and "Access is denied" in str(err)):
            print("[Host] WARNING: No Admin rights → PromptOnSecureDesktop cannot be set. UAC prompts may freeze screen.")
        elif err:
            print(f"[Host] Failed to configure registry for UAC: {err}")




    # ==================== LAN DISCOVERY (UDP Broadcast) ====================

    def refresh_quicksupport_session_banner(self):
        """Hiển thị/ẩn khung phiên hỗ trợ trực tiếp ngay trên cửa sổ Host / QuickSupport."""
        frame = getattr(self, "_qs_session_frame", None)
        lbl = getattr(self, "_qs_session_lbl", None)
        if frame is None or lbl is None:
            return
        try:
            clients = list((getattr(self, "active_clients", None) or {}).items())
            if clients:
                peers = []
                for addr, cs in clients:
                    comp = (cs or {}).get("computer_name") or ""
                    cid = (cs or {}).get("client_id") or ""
                    if comp and comp != _("Không rõ"):
                        peers.append(comp)
                    elif cid and cid != _("Không rõ"):
                        peers.append(cid)
                    else:
                        peers.append(str(addr[0]))
                peers_str = ", ".join(peers)
                lbl.config(text=_("🟢 Đang được hỗ trợ bởi: {peers}").format(peers=peers_str))
                if not frame.winfo_ismapped():
                    frame.pack(fill=tk.X, expand=False, padx=18, pady=(0, 10))
            else:
                if frame.winfo_ismapped():
                    frame.pack_forget()
            if getattr(self, "is_host_only", False) and hasattr(self, "adjust_host_window_size"):
                self.adjust_host_window_size()
        except Exception as e:
            print(f"[QuickSupport] refresh_quicksupport_session_banner error: {e}")

    def disconnect_all_active_clients(self, rotate_password=False):
        """Ngắt ngay toàn bộ kết nối điều khiển đang hoạt động (nút Kết thúc phiên trên QuickSupport)."""
        try:
            clients_snapshot = list((getattr(self, "active_clients", None) or {}).items())
            shutdown_pkt = json.dumps({"type": "host_shutdown"}).encode("utf-8")
            for _addr, cs in clients_snapshot:
                if not isinstance(cs, dict):
                    continue
                cs["running"] = False
                conn = cs.get("conn")
                cpass = cs.get("pass") or socket_passwords.get(conn)
                if conn:
                    if cpass:
                        try:
                            send_msg(conn, shutdown_pkt, cpass)
                        except Exception:
                            pass
                    try:
                        force_close_socket(conn)
                    except Exception:
                        pass
            try:
                self.hide_host_connection_border()
            except Exception:
                pass
            if rotate_password and hasattr(self, "refresh_password"):
                self.refresh_password()
            self.after(150, self.refresh_quicksupport_session_banner)
        except Exception as e:
            print(f"[QuickSupport] disconnect_all_active_clients error: {e}")

    def on_close_window(self):
        # Lưu tọa độ hiện tại trước khi ẩn/đóng cửa sổ
        self.save_window_position()

        # QuickSupport: bấm X là đóng thoát hoàn toàn (KHÔNG thu nhỏ xuống System Tray)
        if getattr(self, "is_quicksupport", False):
            if getattr(self, "active_clients", None):
                confirm_exit = messagebox.askyesno(
                    _("Kết thúc phiên hỗ trợ"),
                    _("Đang có kỹ thuật viên kết nối hỗ trợ máy của bạn.\nBạn có muốn ngắt kết nối và đóng Easy QuickSupport không?"),
                    parent=self,
                )
                if not confirm_exit:
                    return
                self.disconnect_all_active_clients(rotate_password=False)
            self.destroy()
            return
        
        # Host: luôn thu nhỏ xuống tray — service SYSTEM vẫn bắt màn hình đăng nhập.
        if getattr(self, "is_host_only", False):
            self.withdraw()
            print("[Tray] Host minimized to system tray.")
            return

        # Nếu tùy chọn "Chạy khi mở máy" được bật thì thu nhỏ xuống system tray
        if getattr(self, 'startup_var', None) and self.startup_var.get():
            self.withdraw()
            print("[Tray] App minimized to system tray.")
        else:
            # Nếu không, đóng hoàn toàn ứng dụng
            self.destroy()


    def setup_tray_icon(self):
        if hasattr(self, 'tray_icon') and self.tray_icon:
            return
            
        if pystray is None:
            print("[Tray] pystray is not available, skipping tray icon setup.")
            return
            
        try:
            # Tải icon từ file png nếu tồn tại, ngược lại vẽ icon mặc định
            icon_path = os.path.join(app_dir, "app_icon.png")
            image = None
            if os.path.exists(icon_path):
                try:
                    image = Image.open(icon_path)
                except Exception as e:
                    print(f"[Tray] Không thể mở file app_icon.png: {e}")
            
            if image is None:
                image = Image.new('RGBA', (64, 64), (0, 0, 0, 0))
                dc = ImageDraw.Draw(image)
                dc.ellipse((4, 4, 60, 60), fill="#1E2022", outline="#00ADB5", width=3)
                dc.ellipse((16, 16, 48, 48), fill="#00ADB5")
            
            menu = pystray.Menu(
                item(_('Hiện (Show)'), self.show_gui_from_tray, default=True),
                item(_('Thoát (Exit)'), self.exit_from_tray)
            )
            
            tray_title = "Easy Remote Desktop Host" if getattr(self, "is_host_only", False) else "Easy Remote Desktop"
            self.tray_icon = pystray.Icon("EasyRemoteDesktop", image, tray_title, menu)
            threading.Thread(target=self.tray_icon.run, daemon=True).start()
            print("[Tray] System tray icon started successfully.")
        except Exception as e:
            print(f"[Tray] Failed to initialize system tray icon: {e}")




    def open_logs_folder(self, icon=None, item=None):
        from utils.logger import get_logs_dir
        import subprocess
        logs_dir = get_logs_dir()
        try:
            if sys.platform == "win32":
                os.startfile(logs_dir)
            elif sys.platform == "darwin":
                subprocess.run(["open", logs_dir])
            else:
                subprocess.run(["xdg-open", logs_dir])
        except Exception as e:
            print(f"Error opening logs folder: {e}")

    def clear_logs_action(self):
        from tkinter import messagebox
        from core.i18n import _
        from utils.logger import clear_all_logs

        confirm = messagebox.askyesno(
            _("Xác nhận"),
            _("Bạn có chắc chắn muốn xóa toàn bộ các file nhật ký (*.log, *.txt) trong thư mục Logs không?"),
            parent=self
        )
        if not confirm:
            return

        try:
            cleaned = clear_all_logs()
            msg = _("Đã xóa thành công các file nhật ký ({count} mục).").replace("{count}", str(cleaned))
            messagebox.showinfo(_("Thông báo"), msg, parent=self)
        except Exception as e:
            messagebox.showerror(_("Lỗi"), f"{_('Không thể xóa logs:')} {e}", parent=self)

    def clear_temp_action(self):
        from tkinter import messagebox
        from core.i18n import _
        from utils.logger import clear_temp_files

        confirm = messagebox.askyesno(
            _("Xác nhận"),
            _("Bạn có chắc chắn muốn xóa các tệp tạm (*.tmp) trong thư mục Logs không?"),
            parent=self
        )
        if not confirm:
            return

        try:
            cleaned = clear_temp_files()
            msg = _("Đã xóa thành công các tệp tạm ({count} mục).").replace("{count}", str(cleaned))
            messagebox.showinfo(_("Thông báo"), msg, parent=self)
        except Exception as e:
            messagebox.showerror(_("Lỗi"), f"{_('Không thể xóa tệp tạm:')} {e}", parent=self)

    def show_gui_from_tray(self, icon=None, item=None):
        self.after(0, self._restore_window)
        

    def _restore_window(self):
        try:
            self.deiconify()
            self.state("normal")
        except Exception:
            pass
        had_layered_cleared = False
        if getattr(self, "_last_applied_theme", "") == "crystal":
            try:
                self.attributes("-alpha", 0.88)
            except Exception:
                pass
        else:
            try:
                if sys.platform == "win32":
                    import ctypes
                    user32 = ctypes.windll.user32
                    GWL_EXSTYLE = -20
                    WS_EX_LAYERED = 0x00080000
                    check_hwnds = [self.winfo_id()]
                    try:
                        fh = int(self.frame(), 16)
                        if fh and fh not in check_hwnds:
                            check_hwnds.append(fh)
                    except Exception:
                        pass
                    for h in check_hwnds:
                        if h:
                            style = user32.GetWindowLongW(ctypes.c_void_p(h), GWL_EXSTYLE)
                            if style & WS_EX_LAYERED:
                                user32.SetWindowLongW(ctypes.c_void_p(h), GWL_EXSTYLE, style & ~WS_EX_LAYERED)
                                had_layered_cleared = True
            except Exception:
                pass
        try:
            self.lift()
            self.attributes("-topmost", True)
            self.after(400, lambda: self.attributes("-topmost", False))
            self.focus_force()
        except Exception:
            pass
        try:
            for w in self.winfo_children():
                if isinstance(w, tk.Toplevel) and w.winfo_exists():
                    try:
                        w.deiconify()
                        w.lift()
                    except Exception:
                        pass
        except Exception:
            pass
        need_deep = had_layered_cleared or getattr(self, "_session_surface_dirty", False)
        if need_deep:
            self._session_surface_dirty = False
            self.force_repaint(deep=True, flush_images=True)
        else:
            self.force_repaint(deep=False)
        print("[Tray] Main window restored.")
        

    def exit_from_tray(self, icon=None, item=None):
        if hasattr(self, 'tray_icon') and self.tray_icon:
            try:
                self.tray_icon.visible = False
                self.tray_icon.stop()
            except:
                pass
        self.after(0, self.destroy)


    def destroy(self):
        # Force terminate in a background thread to prevent any hanging issues on Windows 11
        # Force terminate in a background thread to prevent any hanging issues on Windows 11
        def force_terminate():
            import time
            time.sleep(1.0)
            # Kill tiến trình con bằng psutil, KHÔNG spawn `cmd.exe /c taskkill`:
            # khi Windows đang Shutdown/Restart, cmd.exe mới sẽ lỗi 0xc0000142.
            try:
                if sys.platform == "win32":
                    from os_utils.windows_system import kill_process_tree_native
                    # Không giết tiến trình GUI mới vừa được khởi động lại (đổi giao diện / ngôn ngữ)
                    kill_process_tree_native(exclude_pids=getattr(self, "_restart_pids", ()))
            except:
                pass
            try:
                import os
                os._exit(0)
            except:
                pass
                
        import threading
        threading.Thread(target=force_terminate, daemon=True).start()

        # Graceful exit on closing window
        if hasattr(self, 'tray_icon') and self.tray_icon:
            try:
                self.tray_icon.visible = False
                self.tray_icon.stop()
            except:
                pass
        self.save_window_position()
        self.running_server = False
        if not getattr(self, "is_service_active", False):
            try:
                shutdown_bytes = json.dumps({"type": "host_shutdown"}).encode("utf-8")
                for conn in list(socket_passwords.keys()):
                    try:
                        send_msg(conn, shutdown_bytes, socket_passwords[conn])
                    except Exception:
                        pass
            except Exception:
                pass
        try:
            if clipboard_sync_manager:
                clipboard_sync_manager.clear_local_and_notify_peers()
                time.sleep(0.25)
        except Exception:
            pass
        if getattr(self, 'server_socket', None):
            try: self.server_socket.close()
            except: pass
        
        if getattr(self, "_signaling_cancel_event", None) is not None:
            try:
                self._signaling_cancel_event.set()
            except Exception:
                pass
        if hasattr(self, 'signaling_sockets'):
            for sock in list(self.signaling_sockets.values()):
                try: force_close_socket(sock)
                except: pass
                
        # Terminate any running child processes (viewers)
        if hasattr(self, 'active_viewers'):
            for viewer in self.active_viewers:
                try:
                    p = viewer.get("process")
                    if p and p.is_alive():
                        p.terminate()
                        p.join(timeout=0.5)
                except:
                    pass
                
        try:
            super().destroy()
        except:
            pass
            
        try:
            import os
            os._exit(0)
        except:
            pass


if __name__ == '__main__':
    import multiprocessing as mp
    mp.freeze_support()
    try:
        mp.set_start_method("spawn")
    except RuntimeError:
        pass
    
    import sys
    import os
    if sys.platform == "darwin":
        try:
            exe_path = sys.executable
            if "/Contents/MacOS/" in exe_path:
                app_path = exe_path.split("/Contents/MacOS/")[0]
                import subprocess
                subprocess.Popen(["xattr", "-cr", app_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass
            
    import ctypes
    import time
    

    is_headless = ("--headless" in sys.argv) or ("--capture-worker" in sys.argv)
    is_clipboard_agent = "--clipboard-agent" in sys.argv

    # Chế độ QuickSupport: yêu cầu quyền Administrator (UAC) ngay khi mở để điều khiển được mọi cửa sổ hệ thống
    if sys.platform == "win32" and not is_headless and not is_clipboard_agent and is_quicksupport_mode():
        if "--no-elevate" not in sys.argv:
            try:
                if not ctypes.windll.shell32.IsUserAnAdmin():
                    is_comp = getattr(sys, "frozen", False) or ("__compiled__" in globals()) or hasattr(sys, "__compiled__")
                    target_exe = get_outer_executable() if is_comp else sys.executable
                    raw_args = sys.argv[1:] if is_comp else sys.argv
                    quoted_args = " ".join(f'"{a}"' if (" " in a and not a.startswith('"')) else a for a in (list(raw_args) + ["--no-elevate"]))
                    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", target_exe, quoted_args, None, 1)
                    if int(rc) > 32:
                        sys.exit(0)
            except Exception as elev_err:
                print(f"[QuickSupport] UAC elevation skipped/failed: {elev_err}")

    if "--set-uac-desktop" in sys.argv:
        from utils.windows_uac import apply_remote_uac_desktop_policy
        ok, err = apply_remote_uac_desktop_policy()
        if ok:
            print("[UAC] PromptOnSecureDesktop=0 OK")
            sys.exit(0)
        print(f"[UAC] Failed: {err}")
        sys.exit(1)
    
    # --- Chế độ Clipboard Agent: Chỉ lắng nghe Pipe và nạp Clipboard, thoát sớm ---
    if is_clipboard_agent:
        if sys.platform == "win32":
            import win32event, win32api, winerror
            
            # Mutex riêng cho Clipboard Agent (index 3) để tránh chạy trùng
            try:
                sid = ctypes.c_ulong()
                ctypes.windll.kernel32.ProcessIdToSessionId(
                    ctypes.windll.kernel32.GetCurrentProcessId(), ctypes.byref(sid)
                )
                session_id = sid.value
            except:
                session_id = 1
                
            mutex_name = f"Global\\AntigravityP2PClipboardAgentMutex_{session_id}"
            try:
                mutex = win32event.CreateMutex(None, False, mutex_name)
            except Exception as e:
                # Fallback to Local namespace if Global access is denied (common for non-admin users)
                mutex_name = f"Local\\AntigravityP2PClipboardAgentMutex_{session_id}"
                try:
                    mutex = win32event.CreateMutex(None, False, mutex_name)
                except Exception as ex:
                    # If even Local fails, print warning but proceed
                    print(f"[ClipboardAgent] Error creating Local mutex: {ex}", flush=True)
                    mutex = None
            
            if mutex and win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
                sys.exit(0)
        
        # Redirect stdout/stderr cho clipboard agent mode
        try:
            from utils.logger import ensure_utf8_bom, get_log_filepath, open_timestamped_log
            log_path = get_log_filepath("clipboard_agent.log")
            sys.stdout = open_timestamped_log(log_path)
            sys.stderr = sys.stdout
        except:
            pass
        
        try:
            from core.i18n import load_language
            cfg_path = os.path.join(get_app_data_dir(), "window_config.json")
            lang = "vi"
            if os.path.exists(cfg_path):
                with open(cfg_path, "r", encoding="utf-8") as f:
                    lang = json.load(f).get("language", "vi") or "vi"
            load_language(lang)
        except Exception:
            pass
        run_clipboard_agent_mode()  # Vòng lặp vô tận, không return
        sys.exit(0)

    # --- Chế độ Broker (Session 0, không Tk): giữ kết nối viewer, proxy tới worker ---
    if "--broker" in sys.argv:
        try:
            from utils.logger import ensure_utf8_bom, get_log_filepath, open_timestamped_log
            log_path = get_log_filepath("broker.log")
            sys.stdout = open_timestamped_log(log_path)
            sys.stderr = sys.stdout
        except Exception:
            pass
        if sys.platform == "win32":
            try:
                import win32event, win32api, winerror
                _bm = win32event.CreateMutex(None, False, "Global\\AntigravityP2PBrokerMutex")
                if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
                    sys.exit(0)
            except Exception:
                pass
        import core.broker
        core.broker.run_broker()
        sys.exit(0)
    

    if sys.platform == "win32":
        import win32event, win32api, winerror, win32security
        
        def get_session_id():
            try:
                sid = ctypes.c_ulong()
                if ctypes.windll.kernel32.ProcessIdToSessionId(ctypes.windll.kernel32.GetCurrentProcessId(), ctypes.byref(sid)):
                    return sid.value
            except:
                pass
            return 1
            
        def get_desktop_name():
            try:
                h_desk = ctypes.windll.user32.GetThreadDesktop(ctypes.windll.kernel32.GetCurrentThreadId())
                name = ctypes.create_unicode_buffer(256)
                size = ctypes.c_ulong(256)
                if ctypes.windll.user32.GetUserObjectInformationW(h_desk, 2, name, size, None):
                    return name.value.lower()
            except:
                pass
            return "default"
            
        session_id = get_session_id()
        desktop_name = get_desktop_name()
        
        if is_headless:
            # Enable SYSTEM privileges (SeTcbPrivilege, SeDebugPrivilege, SeImpersonatePrivilege, etc.)
            # for the headless agent process to switch desktops and control UAC.
            try:
                import win32con
                h_process = win32api.GetCurrentProcess()
                h_token = win32security.OpenProcessToken(
                    h_process, win32con.TOKEN_ADJUST_PRIVILEGES | win32con.TOKEN_QUERY
                )
                privs = []
                for priv_name in [
                    win32security.SE_DEBUG_NAME, 
                    win32security.SE_TCB_NAME, 
                    win32security.SE_ASSIGNPRIMARYTOKEN_NAME, 
                    win32security.SE_INCREASE_QUOTA_NAME,
                    win32security.SE_IMPERSONATE_NAME
                ]:
                    try:
                        luid = win32security.LookupPrivilegeValue(None, priv_name)
                        privs.append((luid, win32security.SE_PRIVILEGE_ENABLED))
                    except:
                        pass
                if privs:
                    win32security.AdjustTokenPrivileges(h_token, False, privs)
                win32api.CloseHandle(h_token)
                print("[Headless] All SYSTEM privileges successfully enabled for the agent process.")
            except Exception as e:
                print(f"[Headless] Failed to enable SYSTEM privileges: {e}")

            try:
                from os_utils.windows_system import attach_process_window_station
                if attach_process_window_station("WinSta0"):
                    print("[Headless] SetProcessWindowStation(WinSta0) OK")
            except Exception as e:
                print(f"[Headless] WinSta0 attach: {e}")

            # Service headless helper uses mutex index 1
            mutex_name = f"Global\\AntigravityP2PRemoteDesktopAppMutex_1_{session_id}_{desktop_name}"
            # Create mutex with NULL DACL so standard user processes can open/query it
            try:
                import win32security
                sd = win32security.SECURITY_DESCRIPTOR()
                sd.Initialize()
                sd.SetSecurityDescriptorDacl(True, None, False)
                sa = win32security.SECURITY_ATTRIBUTES()
                sa.bInheritHandle = 1
                sa.SECURITY_DESCRIPTOR = sd
                mutex = win32event.CreateMutex(sa, False, mutex_name)
            except Exception as e:
                print(f"[Headless] Security descriptor creation failed: {e}")
                mutex = win32event.CreateMutex(None, False, mutex_name)
            if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
                sys.exit(0)
        else:
            # GUI client uses mutex index 2
            mutex_name = f"Global\\AntigravityP2PRemoteDesktopAppMutex_2_{session_id}_{desktop_name}"
            
            is_delay = "--delay-startup" in sys.argv
            wait_time = 0
            while True:
                mutex = win32event.CreateMutex(None, False, mutex_name)
                if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
                    if is_delay and wait_time < 100:
                        win32api.CloseHandle(mutex)
                        time.sleep(0.1)
                        wait_time += 1
                        continue
                    else:
                        restore_event_name = f"Global\\AntigravityP2PRemoteDesktopRestoreEvent_{session_id}_{desktop_name}"
                        try:
                            h_event = win32event.OpenEvent(win32event.EVENT_MODIFY_STATE, False, restore_event_name)
                            if h_event:
                                win32event.SetEvent(h_event)
                                win32api.CloseHandle(h_event)
                        except Exception as e:
                            print(f"Failed to signal restore event: {e}")
                        visible = False
                        try:
                            user32 = ctypes.windll.user32
                            hwnd = user32.FindWindowW(None, "Easy QuickSupport")
                            if not hwnd:
                                hwnd = user32.FindWindowW(None, "Easy Remote Desktop Host")
                            if not hwnd:
                                hwnd = user32.FindWindowW(None, "Easy Remote Desktop")
                            if hwnd:
                                user32.ShowWindow(hwnd, 9)
                                user32.ShowWindow(hwnd, 5)
                                user32.SetForegroundWindow(hwnd)
                                time.sleep(0.35)
                                visible = bool(user32.IsWindowVisible(hwnd))
                        except Exception as e:
                            print(f"Failed to FindWindow restore: {e}")
                        if not visible:
                            msg_text = _("Ứng dụng đang chạy nhưng cửa sổ bị ẩn. Mở Task Manager, tắt RemoteDesktopP2P.exe, rồi mở lại shortcut.")
                            msg_title = _("Thông báo")
                            ctypes.windll.user32.MessageBoxW(0, msg_text, msg_title, 0x00040040)
                        sys.exit(0)
                else:
                    break
    if sys.platform == "win32":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except:
            try: ctypes.windll.user32.SetProcessDPIAware()
            except: pass
            
    try:
        app = UnifiedApp()
        
        if sys.platform != "win32":
            import signal
            def graceful_shutdown(signum, frame):
                print(f"[App] Caught signal {signum}, notifying clients and shutting down...")
                try:
                    with open("/tmp/p2p_shutdown.log", "a", encoding="utf-8-sig") as f:
                        f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] Caught signal {signum}, notifying clients and shutting down...\n")
                except: pass
                try:
                    from network.socket_utils import socket_passwords, send_msg
                    from core.clipboard_agent import clipboard_sync_manager
                    import json
                    if clipboard_sync_manager:
                        clipboard_sync_manager.clear_local_and_notify_peers()
                    pkt = json.dumps({"type": "host_shutdown"}).encode('utf-8')
                    for conn in list(socket_passwords.keys()):
                        try:
                            send_msg(conn, pkt, socket_passwords[conn])
                            with open("/tmp/p2p_shutdown.log", "a", encoding="utf-8-sig") as f:
                                f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}]   -> Sent host_shutdown to {conn.getpeername() if hasattr(conn, 'getpeername') else conn}\n")
                        except Exception as e:
                            with open("/tmp/p2p_shutdown.log", "a", encoding="utf-8-sig") as f:
                                f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}]   -> Failed to send to {conn}: {e}\n")
                except: pass
                time.sleep(1)
                sys.exit(0)
            try:
                signal.signal(signal.SIGTERM, graceful_shutdown)
                signal.signal(signal.SIGINT, graceful_shutdown)
                signal.signal(signal.SIGHUP, graceful_shutdown)
            except: pass

        def check_signals():
            app.after(500, check_signals)
        app.after(500, check_signals)

        app.mainloop()
        try:
            print("[DEBUG] Exited mainloop cleanly!")
        except:
            pass
        # Keep the process alive just in case
        if "--headless" in sys.argv:
            import time
            while True:
                time.sleep(1)
    except BaseException as e:
        if not isinstance(e, (SystemExit, KeyboardInterrupt)):
            import traceback
            try:
                from utils.logger import log_system_crash
                log_system_crash(
                    title=f"Fatal Exception in App Entrypoint ({type(e).__name__}: {e})",
                    role="AppEntry",
                    pid=os.getpid(),
                    details=traceback.format_exc(),
                )
            except:
                pass
        raise
