from core.i18n import _
import os
import time
import base64
import threading
import pygame
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from gui.components import ProgressDialog

try:
    from core.rust_dev_bridge import bridge as _rust_bridge_fm
except Exception:  # pragma: no cover
    _rust_bridge_fm = None


def _rust_base64_encode_fm(data: bytes) -> str:
    if _rust_bridge_fm is not None and _rust_bridge_fm.available:
        enc = _rust_bridge_fm.base64_encode(data)
        if enc is not None:
            return enc
    return base64.b64encode(data).decode("utf-8")

def _safe_winfo_exists(w):
    if w is None:
        return False
    try:
        return bool(w.winfo_exists())
    except Exception:
        return False


def _pump_modal_wait(parent, is_done_fn):
    """Chờ hộp thoại con đóng trên cùng Main Thread mà vẫn bơm event Pygame để tránh cửa sổ Viewer bị Not Responding."""
    while not is_done_fn():
        if _fm_abort_event.is_set() or not _safe_winfo_exists(parent):
            break
        try:
            parent.update()
        except Exception:
            break
        try:
            if pygame.display.get_init():
                pygame.event.pump()
        except Exception:
            pass
        time.sleep(0.015)


def inline_ask_string(parent, title, prompt, initialvalue=""):
    import tkinter as tk
    from gui.themes import resolve_theme_owner_palette
    _tname, _pal, _owner = resolve_theme_owner_palette(parent)
    _card_bg = _pal["card_color"]
    _ent_bg = _pal["entry_bg"]
    _ent_fg = _pal["entry_fg"]
    _txt = _pal["text_white"]
    _sub = _pal["text_gray"]
    _bd_col = "#00EEFF" if _tname == "neon" else ("#8B5CF6" if _tname == "space" else ("#E291FA" if _tname == "cyber" else ("#45475A" if _tname == "mocha" else _pal["btn_color"])))
    _hdr_col = "#00F0FF" if _tname == "neon" else ("#D8B4FE" if _tname == "space" else ("#9FEF00" if _tname == "cyber" else ("#FAB387" if _tname == "mocha" else _pal["btn_color"])))
    _ok_bg = "#00E5FF" if _tname == "neon" else ("#6366F1" if _tname == "space" else ("#8CE60A" if _tname == "cyber" else ("#A6E3A1" if _tname == "mocha" else _pal["btn_color"])))
    _ok_fg = "#061826" if _tname == "neon" else ("#071A00" if _tname == "cyber" else ("#11111B" if _tname == "mocha" else "#FFFFFF"))
    var = tk.StringVar(parent, value="")
    result = [None]
    dlg = tk.Frame(parent, bg=_card_bg, highlightbackground=_bd_col, highlightthickness=2)
    dlg.place(relx=0.5, rely=0.5, anchor=tk.CENTER, width=400, height=160)
    dlg.lift()
    
    lbl_title = tk.Label(dlg, text=title, font=("Segoe UI", 10, "bold"), bg=_card_bg, fg=_hdr_col)
    lbl_title.pack(pady=(10, 5), padx=20, anchor=tk.W)
    
    lbl_msg = tk.Label(dlg, text=prompt, font=("Segoe UI", 9), bg=_card_bg, fg=_sub)
    lbl_msg.pack(pady=(0, 5), padx=20, anchor=tk.W)
    
    entry = tk.Entry(dlg, font=("Segoe UI", 10), width=35, bg=_ent_bg, fg=_ent_fg, insertbackground=_ent_fg,
                     relief=tk.FLAT, highlightthickness=1, highlightbackground=_pal["divider_color"], highlightcolor=_bd_col)
    entry.pack(padx=20, pady=(0, 10), fill=tk.X)
    if initialvalue:
        entry.insert(0, initialvalue)
        entry.select_range(0, tk.END)
    entry.focus_force()
    
    btn_frame = tk.Frame(dlg, bg=_card_bg)
    btn_frame.pack(fill=tk.X, padx=20, pady=(0, 12), side=tk.BOTTOM)
    
    def _ok(e=None):
        result[0] = entry.get()
        var.set("done")
        return "break"
        
    def _cancel(e=None):
        result[0] = None
        var.set("done")
        return "break"
        
    entry.bind("<Return>", _ok)
    entry.bind("<KP_Enter>", _ok)
    entry.bind("<Escape>", _cancel)
    dlg.bind("<Return>", _ok)
    dlg.bind("<KP_Enter>", _ok)
    dlg.bind("<Escape>", _cancel)
    
    btn_ok = tk.Button(btn_frame, text=_("Đồng ý"), command=_ok, width=11, font=("Segoe UI", 9, "bold"),
                       bg=_ok_bg, fg=_ok_fg, activebackground=_pal["btn_hover"], activeforeground=_ok_fg, relief=tk.FLAT, bd=0, pady=4, cursor="hand2")
    btn_ok.bind("<Return>", _ok)
    btn_ok.bind("<KP_Enter>", _ok)
    btn_ok.pack(side=tk.LEFT, padx=(0, 5))
    
    btn_cancel = tk.Button(btn_frame, text=_("Hủy"), command=_cancel, width=11, font=("Segoe UI", 9, "bold"),
                           bg=_owner.btn_cancel_bg, fg=_owner.btn_cancel_fg, relief=tk.FLAT, bd=0, pady=4, cursor="hand2")
    btn_cancel.bind("<Return>", _cancel)
    btn_cancel.bind("<KP_Enter>", _cancel)
    btn_cancel.pack(side=tk.RIGHT, padx=(5, 0))

    ask_nav = [entry, btn_ok, btn_cancel]
    for idx_w, w_item in enumerate(ask_nav):
        w_item.bind("<Down>", lambda e, i=idx_w: (ask_nav[(i + 1) % len(ask_nav)].focus_set(), "break")[1])
        w_item.bind("<Up>", lambda e, i=idx_w: (ask_nav[(i - 1) % len(ask_nav)].focus_set(), "break")[1])
    btn_ok.bind("<Right>", lambda e: (btn_cancel.focus_set(), "break")[1])
    btn_ok.bind("<Left>", lambda e: (btn_cancel.focus_set(), "break")[1])
    btn_cancel.bind("<Right>", lambda e: (btn_ok.focus_set(), "break")[1])
    btn_cancel.bind("<Left>", lambda e: (btn_ok.focus_set(), "break")[1])
    
    dlg.grab_set()
    parent.update_idletasks()
    _pump_modal_wait(parent, lambda: bool(var.get()))
    try:
        dlg.grab_release()
    except Exception:
        pass
    if _safe_winfo_exists(dlg):
        dlg.destroy()
    return result[0]


def inline_messagebox(parent, title, message, m_type="info"):
    import tkinter as tk
    from gui.themes import resolve_theme_owner_palette
    _tname, _pal, _owner = resolve_theme_owner_palette(parent)
    _card_bg = _pal["card_color"]
    _txt = _pal["text_white"]
    _bd_col = "#00EEFF" if _tname == "neon" else ("#8B5CF6" if _tname == "space" else ("#E291FA" if _tname == "cyber" else ("#45475A" if _tname == "mocha" else _pal["btn_color"])))
    _ok_bg = "#00E5FF" if _tname == "neon" else ("#6366F1" if _tname == "space" else ("#8CE60A" if _tname == "cyber" else ("#A6E3A1" if _tname == "mocha" else _pal["btn_color"])))
    _ok_fg = "#061826" if _tname == "neon" else ("#071A00" if _tname == "cyber" else ("#11111B" if _tname == "mocha" else "#FFFFFF"))
    var = tk.StringVar(parent, value="")
    result = [False]
    
    dlg = tk.Frame(parent, bg=_card_bg, highlightbackground=_bd_col, highlightthickness=2)
    dlg.place(relx=0.5, rely=0.5, anchor=tk.CENTER, width=410, height=185)
    dlg.lift()
    
    icons = {
        "info": ("ℹ", _bd_col),
        "error": ("❌", "#F38BA8" if _tname == "mocha" else "#FF4D6D"),
        "warning": ("⚠", "#FAB387" if _tname == "mocha" else "#F59E0B"),
        "askyesno": ("❓", _bd_col)
    }
    icon_char, icon_color = icons.get(m_type, ("", _txt))
    
    top_frame = tk.Frame(dlg, bg=_card_bg)
    top_frame.pack(fill=tk.BOTH, expand=True, padx=20, pady=18)
    
    lbl_icon = tk.Label(top_frame, text=icon_char, font=("Segoe UI", 32), bg=_card_bg, fg=icon_color)
    lbl_icon.pack(side=tk.LEFT, padx=(0, 15))
    
    lbl_msg = tk.Label(top_frame, text=message, font=("Segoe UI", 10), bg=_card_bg, fg=_txt, wraplength=285, justify="left")
    lbl_msg.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    
    btn_frame = tk.Frame(dlg, bg=_card_bg)
    btn_frame.pack(fill=tk.X, padx=20, pady=(0, 14), side=tk.BOTTOM)
    
    def _yes(e=None):
        result[0] = True
        var.set("done")
        return "break"
        
    def _no(e=None):
        result[0] = False
        var.set("done")
        return "break"
        
    dlg.bind("<Return>", _yes)
    dlg.bind("<KP_Enter>", _yes)
    dlg.bind("<Escape>", _no)
    
    if m_type == "askyesno":
        btn_yes = tk.Button(btn_frame, text=_("Đồng ý"), command=_yes, width=11, font=("Segoe UI", 9, "bold"),
                            bg=_ok_bg, fg=_ok_fg, relief=tk.FLAT, bd=0, pady=4, cursor="hand2")
        btn_yes.bind("<Return>", _yes)
        btn_yes.bind("<KP_Enter>", _yes)
        btn_yes.pack(side=tk.LEFT, padx=(45, 5))
        
        btn_no = tk.Button(btn_frame, text=_("Hủy"), command=_no, width=11, font=("Segoe UI", 9, "bold"),
                           bg=_owner.btn_cancel_bg, fg=_owner.btn_cancel_fg, relief=tk.FLAT, bd=0, pady=4, cursor="hand2")
        btn_no.bind("<Return>", _no)
        btn_no.bind("<KP_Enter>", _no)
        btn_no.pack(side=tk.RIGHT, padx=(5, 45))
        for b_cur, b_other in ((btn_yes, btn_no), (btn_no, btn_yes)):
            for k_seq in ("<Left>", "<Right>", "<Up>", "<Down>"):
                b_cur.bind(k_seq, lambda e, t=b_other: (t.focus_set(), "break")[1])
        btn_yes.focus_force()
    else:
        btn_ok = tk.Button(btn_frame, text=_("Đóng"), command=_yes, width=13, font=("Segoe UI", 9, "bold"),
                           bg=_ok_bg, fg=_ok_fg, relief=tk.FLAT, bd=0, pady=4, cursor="hand2")
        btn_ok.bind("<Return>", _yes)
        btn_ok.bind("<KP_Enter>", _yes)
        btn_ok.pack(side=tk.TOP)
        btn_ok.focus_force()
        
    dlg.grab_set()
    parent.update_idletasks()
    _pump_modal_wait(parent, lambda: bool(var.get()))
    try:
        dlg.grab_release()
    except Exception:
        pass
    if _safe_winfo_exists(dlg):
        dlg.destroy()
    return result[0]

class CustomMessageBox:
    @staticmethod
    def showinfo(title, message, **kwargs):
        parent = kwargs.get("parent")
        if not parent:
            from tkinter import messagebox as tk_msg
            return tk_msg.showinfo(title, message, **kwargs)
        return inline_messagebox(parent, title, message, "info")
        
    @staticmethod
    def showerror(title, message, **kwargs):
        parent = kwargs.get("parent")
        if not parent:
            from tkinter import messagebox as tk_msg
            return tk_msg.showerror(title, message, **kwargs)
        return inline_messagebox(parent, title, message, "error")
        
    @staticmethod
    def showwarning(title, message, **kwargs):
        parent = kwargs.get("parent")
        if not parent:
            from tkinter import messagebox as tk_msg
            return tk_msg.showwarning(title, message, **kwargs)
        return inline_messagebox(parent, title, message, "warning")
        
    @staticmethod
    def askyesno(title, message, **kwargs):
        parent = kwargs.get("parent")
        if not parent:
            from tkinter import messagebox as tk_msg
            return tk_msg.askyesno(title, message, **kwargs)
        return inline_messagebox(parent, title, message, "askyesno")


_fm_open_flag = False
_fm_ext_queue = None
_fm_abort_event = threading.Event()


def is_transfer_window_open():
    return bool(_fm_open_flag)


def request_restore_transfer_window():
    q = _fm_ext_queue
    if q is not None:
        try:
            q.put({"type": "restore_window"})
        except Exception:
            pass


def notify_host_disconnected():
    _fm_abort_event.set()
    q = _fm_ext_queue
    if q is not None:
        try:
            q.put({"type": "host_disconnected"})
        except Exception:
            pass


def notify_host_reconnected(computer_name="", host_hwnd=None):
    _fm_abort_event.clear()
    q = _fm_ext_queue
    if q is not None:
        try:
            q.put({"type": "host_reconnected", "computer_name": computer_name, "host_hwnd": host_hwnd})
        except Exception:
            pass


def notify_viewer_resized(host_hwnd=None):
    q = _fm_ext_queue
    if q is not None:
        try:
            q.put({"type": "viewer_resized", "host_hwnd": host_hwnd})
        except Exception:
            pass


def _virtual_screen_bounds(win):
    if os.name == "nt":
        try:
            import ctypes
            u32 = ctypes.windll.user32
            vx = u32.GetSystemMetrics(76)
            vy = u32.GetSystemMetrics(77)
            vw = u32.GetSystemMetrics(78)
            vh = u32.GetSystemMetrics(79)
            if vw > 0 and vh > 0:
                return (vx, vy, vx + vw, vy + vh)
        except Exception:
            pass
    return (0, 0, win.winfo_screenwidth(), win.winfo_screenheight())


def _embed_into_host_hwnd(win, target_hwnd, pref_w=900, pref_h=600):
    """Nhúng cửa sổ Tkinter nằm gọn bên trong cửa sổ Host Viewer (cùng 1 Main Thread nên tuyệt đối không deadlock SetParent)."""
    if target_hwnd and os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            u32 = ctypes.windll.user32
            h_parent = int(target_hwnd)
            if u32.IsWindow(h_parent):
                win.update_idletasks()
                tk_hwnd = int(win.frame(), 16)
                t_child = u32.GetWindowThreadProcessId(tk_hwnd, None)
                t_parent = u32.GetWindowThreadProcessId(h_parent, None)
                if tk_hwnd and t_child and t_child == t_parent:
                    try:
                        u32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint32]
                        u32.SetParent.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
                        u32.SetWindowPos.argtypes = [
                            ctypes.c_void_p, ctypes.c_void_p,
                            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint,
                        ]
                    except Exception:
                        pass
                    # Bật WS_CLIPCHILDREN trên cửa sổ Pygame để frame 60fps không vẽ đè nhấp nháy cửa sổ con
                    p_style = u32.GetWindowLongW(h_parent, -16)
                    if not (p_style & 0x02000000):
                        u32.SetWindowLongW(h_parent, -16, p_style | 0x02000000)

                    rect = wintypes.RECT()
                    u32.GetClientRect(h_parent, ctypes.byref(rect))
                    py_w = max(1, rect.right - rect.left)
                    py_h = max(1, rect.bottom - rect.top)
                    w = min(int(pref_w), max(320, py_w)) if py_w >= 320 else py_w
                    h = min(int(pref_h), max(240, py_h)) if py_h >= 240 else py_h
                    x = max(0, (py_w - w) // 2)
                    y = max(0, (py_h - h) // 2)

                    style = u32.GetWindowLongW(tk_hwnd, -16)
                    style = (style | 0x40000000 | 0x04000000) & ~0x80000000  # WS_CHILD | WS_CLIPSIBLINGS, bỏ WS_POPUP
                    u32.SetWindowLongW(tk_hwnd, -16, style)
                    if u32.GetParent(tk_hwnd) != h_parent:
                        u32.SetParent(tk_hwnd, h_parent)
                    win.geometry(f"{int(w)}x{int(h)}")
                    win.update_idletasks()
                    # hWndInsertAfter = 0 (HWND_TOP), SWP_FRAMECHANGED (0x0020) | SWP_SHOWWINDOW (0x0040)
                    u32.SetWindowPos(tk_hwnd, 0, int(x), int(y), int(w), int(h), 0x0020 | 0x0040)
                    try:
                        win.attributes("-alpha", 1.0)
                    except Exception:
                        pass
                    return True
        except Exception:
            pass

    # Fallback nếu chạy độc lập không có HWND hoặc khác hệ điều hành (hỗ trợ đa màn hình Virtual Screen)
    vx1, vy1, vx2, vy2 = _virtual_screen_bounds(win)
    x = vx1 + max(0, (vx2 - vx1 - pref_w) // 2)
    y = vy1 + max(0, (vy2 - vy1 - pref_h) // 2)
    if target_hwnd and os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            rc = wintypes.RECT()
            if ctypes.windll.user32.GetWindowRect(int(target_hwnd), ctypes.byref(rc)):
                vw = rc.right - rc.left
                vh = rc.bottom - rc.top
                if vw > 50 and vh > 50 and rc.left > -10000 and rc.top > -10000:
                    x = rc.left + (vw - pref_w) // 2
                    y = rc.top + (vh - pref_h) // 2
        except Exception:
            pass
    x = max(vx1 + 10, min(x, max(vx1 + 10, vx2 - pref_w - 10)))
    y = max(vy1 + 20, min(y, max(vy1 + 20, vy2 - pref_h - 50)))
    win.geometry(f"{int(pref_w)}x{int(pref_h)}+{int(x)}+{int(y)}")
    return False


def open_transfer_window(computer_name, is_android, send_event, host_hwnd=None, host_w=1920, host_h=1080, send_event_sync=None, parent_root=None):
    global _fm_open_flag, _fm_ext_queue
    try:
        import tkinter as tk
        from tkinter import ttk, filedialog, messagebox
        messagebox = CustomMessageBox
        import threading, os, time, base64
        import sys

        _fm_abort_event.clear()
        embed_hwnd_box = [host_hwnd]
        is_fm_hidden = [False]
        owns_root = parent_root is None
        top = tk.Tk() if owns_root else tk.Toplevel(parent_root)

        globals()['fm_top'] = top
        active_upload_ack_events = []
        active_upload_dialog = []
        active_upload_states = []
        silent_delete_pending = [0]

        if sys.platform == "win32":
            top.attributes('-alpha', 0.0)
        else:
            top.withdraw()
        try:
            from gui.window_icon import set_dialog_app_icon
            set_dialog_app_icon(top)
        except Exception:
            pass

        from gui.themes import resolve_theme_owner_palette, apply_ttk_theme_styles
        _fm_theme, _fm_pal, _fm_owner = resolve_theme_owner_palette(parent_root)
        top._last_applied_theme = _fm_theme
        for _k_fm, _v_fm in _fm_pal.items():
            setattr(top, _k_fm, _v_fm)
        top.btn_cancel_bg = _fm_owner.btn_cancel_bg
        top.btn_cancel_fg = _fm_owner.btn_cancel_fg
        apply_ttk_theme_styles(top, _fm_theme)

        _fm_bg = _fm_pal["bg_color"]
        _fm_card = _fm_pal["card_color"]
        _fm_ent_bg = _fm_pal["entry_bg"]
        _fm_ent_fg = _fm_pal["entry_fg"]
        _fm_txt = _fm_pal["text_white"]
        _fm_sub = _fm_pal["text_gray"]
        _fm_div = _fm_pal["divider_color"]
        _fm_hdr_l = "#FF4D99" if _fm_theme == "neon" else ("#C084FC" if _fm_theme == "space" else ("#E291FA" if _fm_theme == "cyber" else ("#FAB387" if _fm_theme == "mocha" else _fm_txt)))
        _fm_hdr_r = "#00F0FF" if _fm_theme == "neon" else ("#60A5FA" if _fm_theme == "space" else ("#9FEF00" if _fm_theme == "cyber" else ("#89DCEB" if _fm_theme == "mocha" else _fm_txt)))
        _fm_nav_btn_bg = "#241C42" if _fm_theme == "neon" else ("#1B143B" if _fm_theme == "space" else ("#290B65" if _fm_theme == "cyber" else ("#3B3D52" if _fm_theme == "mocha" else _fm_card)))
        _fm_nav_btn_fg = _fm_txt
        _fm_up_bg = "#00D4FF" if _fm_theme == "neon" else ("#4F46E5" if _fm_theme == "space" else ("#7E12EB" if _fm_theme == "cyber" else ("#89DCEB" if _fm_theme == "mocha" else "#2196F3")))
        _fm_up_fg = "#051B1E" if _fm_theme in ("neon", "mocha") else "#FFFFFF"
        _fm_dl_bg = "#12FE78" if _fm_theme == "neon" else ("#9333EA" if _fm_theme == "space" else ("#8CE60A" if _fm_theme == "cyber" else ("#A6E3A1" if _fm_theme == "mocha" else "#4CAF50")))
        _fm_dl_fg = "#051B1E" if _fm_theme in ("neon", "cyber", "mocha") else "#FFFFFF"
        if _fm_theme == "purple":
            _fm_hdr_l, _fm_hdr_r = _fm_pal["btn_color"], "#456D7F"
            _fm_nav_btn_bg = _fm_pal["btn_cancel_bg"]
            _fm_up_bg, _fm_up_fg = "#456D7F", "#FFFFFF"
            _fm_dl_bg, _fm_dl_fg = _fm_pal["btn_color"], "#FFFFFF"

        host_title = f" - {computer_name}" if computer_name else ""
        top.title(_("P2P Remote Desktop - Trình Quản Lý Tệp (File Manager){host_title}").format(host_title=host_title))
        top.geometry("900x600")
        top.configure(bg=_fm_bg)

        left_frame = tk.Frame(top, bg=_fm_card, highlightthickness=1,
                              highlightbackground="#FF3D94" if _fm_theme == "neon" else ("#B845FF" if _fm_theme == "space" else ("#E291FA" if _fm_theme == "cyber" else _fm_div)))
        left_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=6, pady=6)

        mid_frame = tk.Frame(top, width=60, bg=_fm_bg)
        mid_frame.pack(side=tk.LEFT, fill=tk.Y, padx=4, pady=6)
        
        btn_upload = tk.Button(mid_frame, text=_("Chuyển qua\n>>"), font=("Segoe UI", 10, "bold"),
                               bg=_fm_up_bg, fg=_fm_up_fg, activeforeground=_fm_up_fg, relief=tk.FLAT, bd=0, pady=6, cursor="hand2", width=10)
        btn_upload.pack(pady=(100, 10))
        btn_download = tk.Button(mid_frame, text=_("Nhận về\n<<"), font=("Segoe UI", 10, "bold"),
                                 bg=_fm_dl_bg, fg=_fm_dl_fg, activeforeground=_fm_dl_fg, relief=tk.FLAT, bd=0, pady=6, cursor="hand2", width=10)
        btn_download.pack(pady=10)

        right_frame = tk.Frame(top, bg=_fm_card, highlightthickness=1,
                               highlightbackground="#00EEFF" if _fm_theme == "neon" else ("#4F8BFF" if _fm_theme == "space" else ("#A5B4FC" if _fm_theme == "cyber" else _fm_div)))
        right_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True, padx=6, pady=6)

        # --- Left Pane (Local) ---
        tk.Label(left_frame, text=_("Máy của bạn (Local)"), font=("Segoe UI", 10, "bold"), bg=_fm_card, fg=_fm_hdr_l).pack(pady=(6, 2))
        local_nav = tk.Frame(left_frame, bg=_fm_card)
        local_nav.pack(fill=tk.X, padx=6, pady=4)

        def get_fm_config_path():
            import sys
            import os
            if getattr(sys, 'frozen', False):
                base_dir = os.path.dirname(sys.executable)
            else:
                base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            data_dir = os.path.join(base_dir, "Data")
            try:
                os.makedirs(data_dir, exist_ok=True)
            except Exception:
                pass
            return os.path.join(data_dir, "fm_config.json")

        def load_last_local_dir():
            import json
            try:
                with open(get_fm_config_path(), "r", encoding="utf-8") as f:
                    data = json.load(f)
                    return data.get("last_local_dir", "")
            except Exception:
                return ""

        def save_last_local_dir(path):
            import json
            try:
                data = {}
                cfg_path = get_fm_config_path()
                if os.path.exists(cfg_path):
                    with open(cfg_path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                data["last_local_dir"] = path
                with open(cfg_path, "w", encoding="utf-8") as f:
                    json.dump(data, f)
            except Exception:
                pass

        local_entry = tk.Entry(local_nav, bg=_fm_ent_bg, fg=_fm_ent_fg, insertbackground=_fm_ent_fg,
                               relief=tk.FLAT, highlightthickness=1, highlightbackground=_fm_div, highlightcolor=_fm_hdr_l)
        
        last_dir = load_last_local_dir()
        if not last_dir or not os.path.exists(last_dir):
            last_dir = os.path.abspath(os.path.expanduser("~"))
            
        local_entry.insert(0, last_dir)

        def format_size(s):
            if s < 1024: return f"{s} B"
            elif s < 1024*1024: return f"{s/1024:.1f} KB"
            elif s < 1024*1024*1024: return f"{s/(1024*1024):.1f} MB"
            elif s < 1024*1024*1024*1024: return f"{s/(1024*1024*1024):.2f} GB"
            else: return f"{s/(1024*1024*1024*1024):.2f} TB"

        def show_properties_dialog(name, item_type, location, size_bytes, file_count=None, folder_count=None, modified_time=None):
            """Show a properties dialog for a file or folder."""
            w, h = 400, 380
            _p_bd = "#00EEFF" if _fm_theme == "neon" else ("#8B5CF6" if _fm_theme == "space" else ("#E291FA" if _fm_theme == "cyber" else ("#45475A" if _fm_theme == "mocha" else _fm_pal["btn_color"])))
            _p_hdr_bg = "#141028" if _fm_theme == "neon" else ("#1B0F3B" if _fm_theme == "space" else ("#290B65" if _fm_theme == "cyber" else ("#FAB387" if _fm_theme == "mocha" else _fm_pal["btn_color"])))
            _p_hdr_fg = "#00F0FF" if _fm_theme == "neon" else ("#D8B4FE" if _fm_theme == "space" else ("#9FEF00" if _fm_theme == "cyber" else ("#11111B" if _fm_theme == "mocha" else "#FFFFFF")))
            dlg = tk.Frame(top, bg=_fm_card, highlightbackground=_p_bd, highlightthickness=2)
            dlg.place(relx=0.5, rely=0.5, anchor=tk.CENTER, width=w, height=h)
            dlg.lift()

            # Title bar
            title_frame = tk.Frame(dlg, bg=_p_hdr_bg, height=40)
            title_frame.pack(fill=tk.X)
            title_frame.pack_propagate(False)
            tk.Label(title_frame, text=f"  📋 {name}", font=("Segoe UI", 11, "bold"), bg=_p_hdr_bg, fg=_p_hdr_fg, anchor="w").pack(fill=tk.X, padx=5, pady=8)

            # Content
            content_frame = tk.Frame(dlg, bg=_fm_card)
            content_frame.pack(fill=tk.BOTH, expand=True, padx=15, pady=10)

            row = 0
            def add_row(label_text, value_text, bold_value=False):
                nonlocal row
                tk.Label(content_frame, text=label_text, font=("Segoe UI", 9, "bold"), bg=_fm_card, fg=_fm_sub, anchor="w").grid(row=row, column=0, sticky="w", pady=4, padx=(0, 10))
                font_style = ("Segoe UI", 9, "bold") if bold_value else ("Segoe UI", 9)
                lbl = tk.Label(content_frame, text=value_text, font=font_style, bg=_fm_card, fg=_fm_txt, anchor="w", wraplength=250, justify="left")
                lbl.grid(row=row, column=1, sticky="w", pady=4)
                row += 1
                return lbl

            add_row(_("Tên:"), name)

            # Separator
            sep1 = tk.Frame(content_frame, bg=_fm_div, height=1)
            sep1.grid(row=row, column=0, columnspan=2, sticky="ew", pady=6)
            row += 1

            add_row(_("Loại:"), item_type)
            add_row(_("Vị trí:"), location)

            sep2 = tk.Frame(content_frame, bg=_fm_div, height=1)
            sep2.grid(row=row, column=0, columnspan=2, sticky="ew", pady=6)
            row += 1

            size_label = add_row(_("Kích thước:"), format_size(size_bytes) + f"  ({size_bytes:,} bytes)" if size_bytes >= 0 else _("Đang tính..."), bold_value=True)

            if file_count is not None:
                add_row(_("Chứa:"), _("Tệp: {file_count}, Thư mục: {folder_count}").format(file_count=file_count, folder_count=folder_count))

            if modified_time:
                sep3 = tk.Frame(content_frame, bg=_fm_div, height=1)
                sep3.grid(row=row, column=0, columnspan=2, sticky="ew", pady=6)
                row += 1
                add_row(_("Sửa đổi:"), modified_time)

            # Close button
            def _close_props(e=None):
                try: dlg.grab_release()
                except: pass
                dlg.destroy()
                return "break"
            
            btn_frame = tk.Frame(dlg, bg=_fm_card)
            btn_frame.pack(fill=tk.X, padx=15, pady=(0, 10))
            btn_close_props = tk.Button(btn_frame, text=_("Đóng"), command=_close_props, width=12, font=("Segoe UI", 9, "bold"),
                                        bg=_fm_owner.btn_cancel_bg, fg=_fm_owner.btn_cancel_fg, relief=tk.FLAT, bd=0, pady=4, cursor="hand2")
            btn_close_props.pack(side=tk.RIGHT)
            btn_close_props.bind("<Return>", _close_props)
            btn_close_props.bind("<KP_Enter>", _close_props)
            btn_close_props.bind("<Escape>", _close_props)
            dlg.bind("<Return>", _close_props)
            dlg.bind("<KP_Enter>", _close_props)
            dlg.bind("<Escape>", _close_props)

            try:
                dlg.grab_set()
                btn_close_props.focus_force()
            except: pass
            
            return dlg, size_label

        def refresh_local():
            for item in local_tree.get_children():
                local_tree.delete(item)
            try:
                import sys
                path = local_entry.get()
                if path == "This PC":
                    if sys.platform != "win32":
                        local_entry.delete(0, tk.END)
                        local_entry.insert(0, "/")
                        path = "/"
                    else:
                        btn_upload.config(state=tk.DISABLED)
                        btn_download.config(state=tk.DISABLED)
                        import string
                        import ctypes
                        bitmask = ctypes.windll.kernel32.GetLogicalDrives()
                        drives = []
                        for letter in string.ascii_uppercase:
                            if bitmask & 1:
                                drives.append(f"{letter}:\\")
                            bitmask >>= 1
                        for d in drives:
                            local_tree.insert("", "end", text=d, values=("", _("Ổ đĩa"), 0))
                        return
                
                if path != "This PC":
                    btn_upload.config(state=tk.NORMAL)
                    btn_download.config(state=tk.NORMAL)

                items = os.listdir(path)
                # Folders first, then files
                dirs = []
                files = []
                for item in items:
                    full = os.path.join(path, item)
                    if os.path.isdir(full):
                        dirs.append(item)
                    else:
                        files.append(item)
                dirs.sort(key=str.lower)
                files.sort(key=str.lower)

                for d in dirs:
                    local_tree.insert("", "end", text=d, values=("", _("Thư mục")))
                for f in files:
                    full = os.path.join(path, f)
                    size = os.path.getsize(full)
                    local_tree.insert("", "end", text=f, values=(format_size(size), _("Tệp"), size))
                    
                save_last_local_dir(path)
            except Exception as e:
                pass

        def go_up_local():
            current = local_entry.get()
            if current == "This PC": return
            parent = os.path.dirname(current)
            if parent and parent == current:
                import sys
                if sys.platform == "win32":
                    parent = "This PC"
                else:
                    return

            local_entry.delete(0, tk.END)
            local_entry.insert(0, parent)
            refresh_local()

        tk.Button(local_nav, text=_("⬆ Lên"), command=go_up_local, bg=_fm_nav_btn_bg, fg=_fm_nav_btn_fg,
                  relief=tk.FLAT, bd=0, padx=8, pady=2, cursor="hand2").pack(side=tk.LEFT)
        local_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=4, ipady=2)
        local_entry.bind("<Return>", lambda e: (refresh_local(), "break")[1])
        local_entry.bind("<KP_Enter>", lambda e: (refresh_local(), "break")[1])
        tk.Button(local_nav, text=_("Đi"), command=refresh_local, bg=_fm_nav_btn_bg, fg=_fm_nav_btn_fg,
                  relief=tk.FLAT, bd=0, padx=8, pady=2, cursor="hand2").pack(side=tk.LEFT)

        local_tree_frame = tk.Frame(left_frame, bg=_fm_ent_bg, bd=0, highlightthickness=1, highlightbackground=_fm_div)
        local_tree_frame.pack(fill=tk.BOTH, expand=True, padx=6, pady=(0, 6))
        local_scrollbar = ttk.Scrollbar(local_tree_frame, orient="vertical")
        local_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        local_tree = ttk.Treeview(local_tree_frame, columns=("size", "type", "raw_size"), show="tree headings", yscrollcommand=local_scrollbar.set, style="ERD.Treeview")
        local_tree.heading("#0", text=_("Tên"))
        local_tree.heading("size", text=_("Kích thước"))
        local_tree.heading("type", text=_("Loại"))
        local_tree.column("#0", width=200)
        local_tree.column("size", width=80)
        local_tree.column("type", width=70)
        local_tree.column("raw_size", width=0, stretch=False)
        local_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        local_scrollbar.config(command=local_tree.yview)

        def local_double_click(event):
            sel = local_tree.selection()
            if sel:
                item = local_tree.item(sel[0])
                vals = item.get('values', [])
                name = item['text']
                if local_entry.get() == "This PC":
                    fpath = name
                else:
                    fpath = os.path.join(local_entry.get(), name)
                is_dir = (len(vals) > 1 and vals[1] in (_("Thư mục"), _("Ổ đĩa")))
                if not is_dir:
                    try: is_dir = os.path.isdir(fpath)
                    except: pass
                if is_dir:
                    new_path = fpath
                    local_entry.delete(0, tk.END)
                    local_entry.insert(0, new_path)
                    refresh_local()
                else:
                    local_action("view")
        def _handle_bs_local(e):
            go_up_local()
            return "break"
        local_tree.bind("<Double-1>", local_double_click)
        local_tree.bind("<Return>", lambda e: (local_double_click(e), "break")[1])
        local_tree.bind("<KP_Enter>", lambda e: (local_double_click(e), "break")[1])
        local_tree.bind("<Delete>", lambda e: (local_action("delete"), "break")[1])
        local_tree.bind("<BackSpace>", _handle_bs_local)

        local_menu = tk.Menu(top, tearoff=0, bg=_fm_card, fg=_fm_txt, activebackground=_fm_pal["btn_color"], activeforeground="#11111B" if _fm_theme == "mocha" else "#FFFFFF")
        def local_action(action):
            try:
                current_dir = local_entry.get()
                sel = local_tree.selection()
                if action == "mkdir":
                    
                    new_name = inline_ask_string(top, _("Thư mục mới"), _("Nhập tên thư mục mới:"))
                    top.focus_force()
                    if new_name:
                        try:
                            folder_path = os.path.join(current_dir, new_name)
                            if os.path.exists(folder_path):
                                messagebox.showinfo(_("Lỗi"), _('Thư mục "{new_name}" đã tồn tại trên "{current_dir}"').format(new_name=new_name, current_dir=current_dir), parent=top)
                            else:
                                os.makedirs(folder_path, exist_ok=True)
                                refresh_local()
                        except Exception as e:
                            with open("C:\\Apps\\P2P\\debug_view.txt", "a", encoding="utf-8") as f: f.write(f"Error mkdir: {str(e)}\n")
                    return
                if not sel: return

                if action == "delete":
                    if len(sel) == 1:
                        msg = _("Bạn có chắc muốn xóa '{item_name}' không?").format(item_name=local_tree.item(sel[0])['text'])
                    else:
                        msg = _("Bạn có chắc muốn xóa {count} mục đã chọn không?").format(count=len(sel))
                    confirm = messagebox.askyesno(_("Xác nhận"), msg, parent=top)
                    top.focus_force()
                    if confirm:
                        for s in sel:
                            item = local_tree.item(s)
                            name = item['text']
                            full_path = os.path.join(current_dir, name)
                            vals = item.get('values', [])
                            is_dir = (len(vals) > 1 and vals[1] == _("Thư mục"))
                            try:
                                if is_dir:
                                    import shutil
                                    shutil.rmtree(full_path)
                                else:
                                    os.remove(full_path)
                            except Exception as e:
                                messagebox.showerror(_("Lỗi"), _("Lỗi xóa {name}: {e}").format(name=name, e=e), parent=top)
                        refresh_local()
                    return

                if action == "properties":
                    # Properties for first selected item
                    item = local_tree.item(sel[0])
                    name = item['text']
                    full_path = os.path.join(current_dir, name)
                    vals = item.get('values', [])
                    is_dir = (len(vals) > 1 and vals[1] in (_("Thư mục"), _("Ổ đĩa")))

                    from datetime import datetime
                    try:
                        mtime = os.path.getmtime(full_path)
                        mod_time = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S")
                    except:
                        mod_time = _("Không xác định")

                    if is_dir:
                        # Show dialog immediately with "calculating..." then update in background
                        dlg, size_label = show_properties_dialog(
                            name, _("Thư mục"), current_dir, -1,
                            file_count=0, folder_count=0, modified_time=mod_time
                        )
                        size_label.config(text=_("Đang tính..."))

                        def calc_dir_size(fp, lbl, dialog):
                            total_size = 0
                            file_count = 0
                            folder_count = 0
                            try:
                                for dirpath, dirnames, filenames in os.walk(fp):
                                    folder_count += len(dirnames)
                                    for f in filenames:
                                        file_count += 1
                                        try:
                                            total_size += os.path.getsize(os.path.join(dirpath, f))
                                        except:
                                            pass
                            except:
                                pass
                            try:
                                fm_event_queue.put({
                                    "type": "run_ui",
                                    "fn": lambda ts=total_size, fc=file_count, dc=folder_count: _update_props_labels(lbl, dialog, ts, fc, dc),
                                })
                            except:
                                pass

                        def _update_props_labels(lbl, dialog, total_size, file_count, folder_count):
                            try:
                                if dialog.winfo_exists():
                                    lbl.config(text=format_size(total_size) + f"  ({total_size:,} bytes)")
                                    # Find and update the "Chứa" label
                                    for widget in dialog.winfo_children():
                                        for child in widget.winfo_children():
                                            try:
                                                if hasattr(child, 'cget') and child.cget('text').startswith(_("Tệp:")):
                                                    child.config(text=_("Tệp: {file_count}, Thư mục: {folder_count}").format(file_count=file_count, folder_count=folder_count))
                                            except:
                                                pass
                            except:
                                pass

                        threading.Thread(target=calc_dir_size, args=(full_path, size_label, dlg), daemon=True).start()
                    else:
                        try:
                            size = os.path.getsize(full_path)
                        except:
                            size = 0
                        show_properties_dialog(name, _("Tệp"), current_dir, size, modified_time=mod_time)
                    return

                for s in sel:
                    item = local_tree.item(s)
                    name = item['text']
                    full_path = os.path.join(current_dir, name)
                    vals = item.get('values', [])
                    is_dir = (len(vals) > 1 and vals[1] == _("Thư mục"))

                    if action == "view":
                        from datetime import datetime
                        ts = datetime.now().strftime("[%Y-%m-%d %H:%M:%S]")
                        print(f"{ts} [Local] Action 'view' started for '{name}', is_dir={is_dir}")
                        if is_dir:
                            messagebox.showwarning(_("Cảnh báo"), _("Không thể xem thư mục '{name}' bằng Notepad!").format(name=name), parent=top)
                        else:
                            if True:
                                try:
                                    print(f"{ts} [Local] Opening {full_path}...")
                                    with open(full_path, "r", encoding="utf-8", errors="replace") as f:
                                        file_content = f.read(5 * 1024 * 1024)
                                    print(f"{ts} [Local] Read successful, creating window...")
                                    np_win = tk.Toplevel(top)
                                    import sys
                                    if sys.platform == "win32":
                                        np_win.attributes('-alpha', 0.0)
                                    else:
                                        np_win.withdraw()
                                    np_win.title(_("Soạn thảo (Local) - {name}").format(name=name))
                                    if not _embed_into_host_hwnd(np_win, embed_hwnd_box[0], 800, 600):
                                        np_win.transient(top)
                                        if sys.platform == "win32":
                                            np_win.attributes('-alpha', 1.0)
                                        else:
                                            np_win.deiconify()
                                    np_win.configure(bg=_fm_card)
                                    np_win.lift()
                                    np_win.focus_force()
                                    text_area = tk.Text(np_win, wrap="word", font=("Consolas", 11), bg=_fm_ent_bg, fg=_fm_ent_fg, insertbackground=_fm_ent_fg, relief=tk.FLAT, bd=6)
                                    text_area.pack(expand=True, fill="both", padx=6, pady=(6, 0))
                                    text_area.insert("1.0", file_content)
                                    def make_save(fp, ta, win):
                                        def save_file():
                                            try:
                                                with open(fp, "w", encoding="utf-8") as fw:
                                                    fw.write(ta.get("1.0", "end-1c"))
                                                messagebox.showinfo(_("Thành công"), _("Đã lưu tệp!"), parent=win)
                                            except Exception as e:
                                                messagebox.showerror(_("Lỗi"), _("Không thể lưu: {e}").format(e=e), parent=win)
                                        return save_file
                                    _save_local_fn = make_save(full_path, text_area, np_win)
                                    tk.Button(np_win, text=_("Lưu"), command=_save_local_fn, bg=_fm_dl_bg, fg=_fm_dl_fg, relief=tk.FLAT, padx=16, pady=4, font=("Segoe UI", 10, "bold"), cursor="hand2").pack(pady=6)
                                    np_win.bind("<Escape>", lambda e, w=np_win: (w.destroy(), "break")[1])
                                    np_win.bind("<Control-s>", lambda e, fn=_save_local_fn: (fn(), "break")[1])
                                    np_win.bind("<Control-S>", lambda e, fn=_save_local_fn: (fn(), "break")[1])
                                    text_area.focus_set()
                                    print(f"{ts} [Local] Window created successfully.")
                                except Exception as ex:
                                    import traceback
                                    print(f"{ts} [Local] CRASH during view: {traceback.format_exc()}")
                                    messagebox.showerror(_("Lỗi"), str(ex), parent=top)
                    elif action == "rename":
                        
                        new_name = inline_ask_string(top, _("Đổi tên"), _("Nhập tên mới cho '{name}':").format(name=name), initialvalue=name)
                        top.focus_force()
                        if new_name and new_name != name:
                            try:
                                os.rename(full_path, os.path.join(current_dir, new_name))
                            except Exception as e:
                                messagebox.showerror(_("Lỗi"), str(e), parent=top)
                if action == "rename":
                    refresh_local()
            except Exception as outer_e:
                import traceback
                from datetime import datetime
                ts = datetime.now().strftime("[%Y-%m-%d %H:%M:%S]")
                print(f"{ts} [Local] OUTER CRASH: {traceback.format_exc()}")
                messagebox.showerror(_("Lỗi"), str(outer_e), parent=top)
        def show_local_menu(event):
            local_menu.delete(0, 'end')
            row = local_tree.identify_row(event.y)
            if not row:
                local_menu.add_command(label=_("Tạo thư mục mới"), command=lambda: local_action("mkdir"))
                local_menu.add_separator()
                local_menu.add_command(label=_("Làm mới"), command=refresh_local)
                local_menu.tk_popup(event.x_root, event.y_root)
                return

            if row not in local_tree.selection():
                local_tree.selection_set(row)

            vals = local_tree.item(row, "values")
            is_dir = (len(vals) > 1 and vals[1] == _("Thư mục"))

            if not is_dir:
                local_menu.add_command(label=_("Xem tệp"), command=lambda: local_action("view"))
            local_menu.add_command(label=_("Tạo thư mục mới"), command=lambda: local_action("mkdir"))
            local_menu.add_command(label=_("Đổi tên"), command=lambda: local_action("rename"))
            local_menu.add_separator()
            local_menu.add_command(label=_("Xóa"), command=lambda: local_action("delete"))
            local_menu.add_separator()
            local_menu.add_command(label=_("Thuộc tính"), command=lambda: local_action("properties"))

            try:
                local_menu.tk_popup(event.x_root, event.y_root)
            finally:
                local_menu.grab_release()
        local_tree.bind("<Button-3>", show_local_menu)

        def select_all_local(event):
            local_tree.selection_set(local_tree.get_children())
            return "break"
        local_tree.bind("<Control-a>", select_all_local)
        local_tree.bind("<Control-A>", select_all_local)

        # --- Right Pane (Remote) ---
        tk.Label(right_frame, text=_("Máy điều khiển (Remote Host)"), font=("Segoe UI", 10, "bold"), bg=_fm_card, fg=_fm_hdr_r).pack(pady=(6, 2))
        remote_nav = tk.Frame(right_frame, bg=_fm_card)
        remote_nav.pack(fill=tk.X, padx=6, pady=4)

        remote_entry = tk.Entry(remote_nav, bg=_fm_ent_bg, fg=_fm_ent_fg, insertbackground=_fm_ent_fg,
                                relief=tk.FLAT, highlightthickness=1, highlightbackground=_fm_div, highlightcolor=_fm_hdr_r)
        
        try:
            import core.viewer
            host_os = getattr(core.viewer, 'client_host_os_release', '10')
            is_host_win = host_os in ["7", "8", "8.1", "10", "11", "XP", "Vista"] or "Server" in host_os
        except Exception:
            is_host_win = True
            
        if is_android:
            default_path = "/sdcard/"
        elif not is_host_win:
            default_path = "/"
        else:
            default_path = "C:\\"
            
        remote_entry.insert(0, default_path)

        def request_remote_dir(path):
            # send list_dir request
            req = {"type": "request_list_dir", "path": path}
            send_event(req)

        def on_remote_dir_result(event):
            evt_type = event.get("type", "list_dir_result")
            if evt_type == "list_dir_result":
                if event.get("path") != remote_entry.get():
                    return
                if remote_entry.get() == "This PC":
                    btn_upload.config(state=tk.DISABLED)
                    btn_download.config(state=tk.DISABLED)
                elif local_entry.get() != "This PC":
                    btn_upload.config(state=tk.NORMAL)
                    btn_download.config(state=tk.NORMAL)
                for item in remote_tree.get_children():
                    remote_tree.delete(item)
                items = event.get("items", [])
                dirs = [i for i in items if i.get("is_dir")]
                files = [i for i in items if not i.get("is_dir")]
                dirs.sort(key=lambda x: str(x.get("name")).lower())
                files.sort(key=lambda x: str(x.get("name")).lower())

                for d in dirs:
                    remote_tree.insert("", "end", text=d.get("name"), values=("", _("Thư mục")))
                for f in files:
                    sz = f.get("size", 0)
                    remote_tree.insert("", "end", text=f.get("name"), values=(format_size(sz), _("Tệp"), sz))
            elif evt_type == "get_properties_result":
                success = event.get("success")
                if success:
                    name = event.get("name", "")
                    item_type = _("Thư mục") if event.get("is_dir") else _("Tệp")
                    location = event.get("location", "")
                    size_bytes = event.get("size", 0)
                    file_count = event.get("file_count")
                    folder_count = event.get("folder_count")
                    mod_time = event.get("modified_time", _("Không xác định"))
                    show_properties_dialog(name, item_type, location, size_bytes,
                                          file_count=file_count, folder_count=folder_count,
                                          modified_time=mod_time)
                else:
                    messagebox.showerror(_("Lỗi"), event.get("error", _("Không thể lấy thuộc tính")), parent=top)
            elif evt_type in ("delete_item_result", "rename_item_result", "create_folder_result", "open_file_result"):
                success = event.get("success")
                error = event.get("error")
                if evt_type == "delete_item_result" and silent_delete_pending[0] > 0:
                    silent_delete_pending[0] = max(0, silent_delete_pending[0] - 1)
                    if success:
                        request_remote_dir(remote_entry.get())
                elif not success:
                    messagebox.showerror(_("Lỗi"), error or _("Thao tác thất bại"), parent=top)
                else:
                    request_remote_dir(remote_entry.get())
            elif evt_type == "read_text_file_result":
                success = event.get("success")
                if success:
                    try:
                        from datetime import datetime
                        ts = datetime.now().strftime("[%Y-%m-%d %H:%M:%S]")
                        print(f"{ts} [Remote] Remote read success, creating Toplevel Notepad")
                        content = event.get("content", "")
                        path = event.get("path", "")
                        name = path.split("/")[-1] if "/" in path else path.split("\\")[-1]
                        np_win = tk.Toplevel(top)
                        import sys
                        if sys.platform == "win32":
                            np_win.attributes('-alpha', 0.0)
                        else:
                            np_win.withdraw()
                        np_win.title(_("Soạn thảo (Remote) - {name}").format(name=name))
                        if not _embed_into_host_hwnd(np_win, embed_hwnd_box[0], 800, 600):
                            np_win.transient(top)
                            if sys.platform == "win32":
                                np_win.attributes('-alpha', 1.0)
                            else:
                                np_win.deiconify()
                        np_win.configure(bg=_fm_card)
                        np_win.lift()
                        np_win.focus_force()
                        text_area = tk.Text(np_win, wrap="word", font=("Consolas", 11), bg=_fm_ent_bg, fg=_fm_ent_fg, insertbackground=_fm_ent_fg, relief=tk.FLAT, bd=6)
                        text_area.pack(expand=True, fill="both", padx=6, pady=(6, 0))
                        text_area.insert("1.0", content)
                    except Exception as ex:
                        messagebox.showerror(_("Lỗi Code"), _("Lỗi tạo Notepad: {ex}").format(ex=ex), parent=top)
                        return
                    def save_remote_file():
                        req = {"type": "request_write_text_file", "path": path, "content": text_area.get("1.0", "end-1c")}
                        send_event(req)
                        messagebox.showinfo(_("Thông báo"), _("Đã gửi yêu cầu lưu tệp tới thiết bị điều khiển."), parent=np_win)
                    tk.Button(np_win, text=_("Lưu"), command=save_remote_file, bg=_fm_dl_bg, fg=_fm_dl_fg, relief=tk.FLAT, padx=16, pady=4, font=("Segoe UI", 10, "bold"), cursor="hand2").pack(pady=6)
                    np_win.bind("<Escape>", lambda e, w=np_win: (w.destroy(), "break")[1])
                    np_win.bind("<Control-s>", lambda e: (save_remote_file(), "break")[1])
                    np_win.bind("<Control-S>", lambda e: (save_remote_file(), "break")[1])
                    text_area.focus_set()
                else:
                    messagebox.showerror(_("Lỗi"), event.get("error", _("Không thể đọc tệp")), parent=top)
            elif evt_type == "write_text_file_result":
                success = event.get("success")
                if not success:
                    messagebox.showerror(_("Lỗi"), event.get("error", _("Lỗi lưu tệp từ xa")), parent=top)
            elif evt_type in ("batch_start", "file_start", "file_chunk", "file_end"):
                try:
                    from core.clipboard_agent import clipboard_sync_manager as cm
                    if cm:
                        fn = getattr(cm, "process_clipboard_event", None) or getattr(cm, "handle_received_packet", None)
                        if fn: fn(event)
                except Exception:
                    pass
            elif evt_type == "upload_progress_ack":
                fm_event_queue.put({"type": "upload_progress_update", "received": event.get("received", 0)})
            elif evt_type == "upload_batch_ack":
                for ev in active_upload_ack_events:
                    ev.set()
                active_upload_ack_events.clear()
            elif evt_type == "batch_end":
                try:
                    from core.clipboard_agent import clipboard_sync_manager as cm
                    if cm:
                        fn = getattr(cm, "process_clipboard_event", None) or getattr(cm, "handle_received_packet", None)
                        if fn: fn(event)
                except Exception:
                    pass
                fm_event_queue.put({"type": "run_ui", "delay_ms": 500, "fn": refresh_local})

        import queue
        fm_event_queue = queue.Queue()
        _fm_ext_queue = fm_event_queue
        _fm_open_flag = True

        def _hide_fm_window():
            is_fm_hidden[0] = True
            try:
                if sys.platform == "win32" and embed_hwnd_box[0]:
                    import ctypes
                    tk_hwnd = int(top.frame(), 16)
                    if tk_hwnd:
                        ctypes.windll.user32.ShowWindow(tk_hwnd, 0)  # SW_HIDE (giữ nguyên WS_CHILD & SetParent)
                    if ctypes.windll.user32.IsWindow(int(embed_hwnd_box[0])):
                        ctypes.windll.user32.SetFocus(int(embed_hwnd_box[0]))
                else:
                    top.withdraw()
            except Exception:
                try:
                    top.withdraw()
                except Exception:
                    pass

        def _raise_active_transfer_dialogs():
            for d_up in list(active_upload_dialog):
                try:
                    if _safe_winfo_exists(d_up) and hasattr(d_up, "raise_above_siblings"):
                        d_up.raise_above_siblings()
                except Exception:
                    pass
            try:
                from core.clipboard_agent import clipboard_sync_manager as _cm_top
                d_dl = getattr(_cm_top, "active_dialog", None) if _cm_top else None
                if d_dl is not None and getattr(_cm_top, "active_batch", False) and _safe_winfo_exists(d_dl):
                    if hasattr(d_dl, "raise_above_siblings"):
                        d_dl.raise_above_siblings()
            except Exception:
                pass

        for _ev_seq in ("<ButtonPress>", "<ButtonRelease>", "<FocusIn>", "<Configure>"):
            top.bind(_ev_seq, lambda e: top.after(1, _raise_active_transfer_dialogs) if _safe_winfo_exists(top) else None, add="+")

        def _bring_fm_to_front():
            is_fm_hidden[0] = False
            try:
                if not _embed_into_host_hwnd(top, embed_hwnd_box[0], 900, 600):
                    top.deiconify()
                    if sys.platform == "win32":
                        top.attributes("-alpha", 1.0)
                top.lift()
                top.focus_force()
                _raise_active_transfer_dialogs()
            except Exception:
                pass

        def process_fm_queue():
            try:
                while True:
                    evt = fm_event_queue.get_nowait()
                    try:
                        etype = evt.get("type")
                        if etype == "trigger_local_refresh":
                            refresh_local()
                        elif etype == "restore_window":
                            _bring_fm_to_front()
                        elif etype == "viewer_resized":
                            if evt.get("host_hwnd"):
                                embed_hwnd_box[0] = evt.get("host_hwnd")
                            if not is_fm_hidden[0] and _safe_winfo_exists(top):
                                _embed_into_host_hwnd(top, embed_hwnd_box[0], 900, 600)
                        elif etype == "host_disconnected":
                            for st_obj in list(active_upload_states):
                                st_obj.is_cancelled = True
                            for ev in list(active_upload_ack_events):
                                ev.set()
                            for d_up in list(active_upload_dialog):
                                try:
                                    if d_up and d_up.winfo_exists():
                                        d_up.destroy()
                                except Exception:
                                    pass
                            active_upload_dialog.clear()
                            try:
                                from core.clipboard_agent import clipboard_sync_manager as _cm_disc
                                if _cm_disc and getattr(_cm_disc, "active_dialog", None):
                                    d_dl = _cm_disc.active_dialog
                                    _cm_disc.active_dialog = None
                                    _cm_disc.active_batch = False
                                    _cm_disc._allow_file_xfer = False
                                    if d_dl.winfo_exists():
                                        d_dl.destroy()
                            except Exception:
                                pass
                            _hide_fm_window()
                        elif etype == "host_reconnected":
                            if evt.get("host_hwnd"):
                                embed_hwnd_box[0] = evt.get("host_hwnd")
                            new_cname = evt.get("computer_name") or ""
                            if new_cname and _safe_winfo_exists(top):
                                h_t = f" - {new_cname}"
                                top.title(_("P2P Remote Desktop - Trình Quản Lý Tệp (File Manager){host_title}").format(host_title=h_t))
                        elif etype == "upload_progress_local":
                            dlg_ref = evt.get("dlg")
                            if dlg_ref is not None and dlg_ref.winfo_exists():
                                dlg_ref.update_progress(evt.get("sent", 0))
                        elif etype == "download_progress_local":
                            try:
                                from core.clipboard_agent import clipboard_sync_manager as _cm_dl
                                d_dl = getattr(_cm_dl, "active_dialog", None) if _cm_dl else None
                                if d_dl is not None and getattr(_cm_dl, "active_batch", False) and d_dl.winfo_exists():
                                    d_dl.update_progress(evt.get("sent", 0))
                            except Exception:
                                pass
                        elif etype == "close_dlg":
                            dlg_ref = evt.get("dlg")
                            if dlg_ref is not None:
                                try:
                                    if dlg_ref.winfo_exists():
                                        dlg_ref.destroy()
                                except Exception:
                                    pass
                        elif etype == "run_ui":
                            fn = evt.get("fn")
                            delay_ms = int(evt.get("delay_ms") or 0)
                            if callable(fn):
                                if delay_ms > 0 and top.winfo_exists():
                                    top.after(delay_ms, lambda f=fn: f() if top.winfo_exists() else None)
                                else:
                                    fn()
                        elif etype == "upload_progress_update":
                            if active_upload_dialog and active_upload_dialog[0].winfo_exists():
                                active_upload_dialog[0].update_progress(evt.get("received", 0))
                        else:
                            on_remote_dir_result(evt)
                    except Exception as e:
                        import traceback
                        print(f"Error in process_fm_queue: {e}\n{traceback.format_exc()}\n")
            except queue.Empty:
                pass
            if _safe_winfo_exists(top):
                _fm_after_id[0] = top.after(60, process_fm_queue)

        _fm_after_id = [None]

        def _on_top_destroy(event=None):
            global _fm_open_flag, _fm_ext_queue
            if event is not None and getattr(event, "widget", None) is not top:
                return
            _fm_open_flag = False
            _fm_abort_event.set()
            for st_obj in list(active_upload_states):
                st_obj.is_cancelled = True
            if _fm_after_id[0] is not None:
                try:
                    top.after_cancel(_fm_after_id[0])
                except Exception:
                    pass
                _fm_after_id[0] = None
            if _fm_ext_queue is fm_event_queue:
                _fm_ext_queue = None
            if globals().get("fm_top") is top:
                globals()["fm_top"] = None

        top.bind("<Destroy>", _on_top_destroy, add="+")
        _fm_after_id[0] = top.after(60, process_fm_queue)
        import core.viewer
        core.viewer.file_manager_callback = lambda e: fm_event_queue.put(e)

        def go_up_remote():
            p = remote_entry.get().replace("\\", "/").rstrip("/")
            if "/" in p:
                parent = p.rsplit("/", 1)[0]
                if not parent: parent = "/"
                if not is_android and len(parent) == 2 and parent.endswith(":"):
                    parent += "/"
                remote_entry.delete(0, tk.END)
                remote_entry.insert(0, parent)
                request_remote_dir(parent)

        tk.Button(remote_nav, text=_("⬆ Lên"), command=go_up_remote, bg=_fm_nav_btn_bg, fg=_fm_nav_btn_fg,
                  relief=tk.FLAT, bd=0, padx=8, pady=2, cursor="hand2").pack(side=tk.LEFT)
        remote_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=4, ipady=2)
        remote_entry.bind("<Return>", lambda e: (request_remote_dir(remote_entry.get()), "break")[1])
        remote_entry.bind("<KP_Enter>", lambda e: (request_remote_dir(remote_entry.get()), "break")[1])
        tk.Button(remote_nav, text=_("Đi"), command=lambda: request_remote_dir(remote_entry.get()), bg=_fm_nav_btn_bg, fg=_fm_nav_btn_fg,
                  relief=tk.FLAT, bd=0, padx=8, pady=2, cursor="hand2").pack(side=tk.LEFT)

        remote_tree_frame = tk.Frame(right_frame, bg=_fm_ent_bg, bd=0, highlightthickness=1, highlightbackground=_fm_div)
        remote_tree_frame.pack(fill=tk.BOTH, expand=True, padx=6, pady=(0, 6))
        remote_scrollbar = ttk.Scrollbar(remote_tree_frame, orient="vertical")
        remote_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        remote_tree = ttk.Treeview(remote_tree_frame, columns=("size", "type", "raw_size"), show="tree headings", yscrollcommand=remote_scrollbar.set, style="ERD.Treeview")
        remote_tree.heading("#0", text=_("Tên"))
        remote_tree.heading("size", text=_("Kích thước"))
        remote_tree.heading("type", text=_("Loại"))
        remote_tree.column("#0", width=200)
        remote_tree.column("size", width=80)
        remote_tree.column("type", width=70)
        remote_tree.column("raw_size", width=0, stretch=False)
        remote_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        remote_scrollbar.config(command=remote_tree.yview)

        def remote_double_click(event):
            sel = remote_tree.selection()
            if sel:
                item = remote_tree.item(sel[0])
                vals = item.get('values', [])
                is_dir = (len(vals) > 1 and vals[1] == _("Thư mục"))
                if is_dir:
                    p = remote_entry.get()
                    sep = "/" if "/" in p else ("\\" if "\\" in p else "/")
                    if not p.endswith(sep): p += sep
                    new_path = p + item['text']
                    remote_entry.delete(0, tk.END)
                    remote_entry.insert(0, new_path)
                    request_remote_dir(new_path)
                else:
                    remote_action("view")
        def _handle_bs_remote(e):
            go_up_remote()
            return "break"
        remote_tree.bind("<Double-1>", remote_double_click)
        remote_tree.bind("<Return>", lambda e: (remote_double_click(e), "break")[1])
        remote_tree.bind("<KP_Enter>", lambda e: (remote_double_click(e), "break")[1])
        remote_tree.bind("<Delete>", lambda e: (remote_action("delete"), "break")[1])
        remote_tree.bind("<BackSpace>", _handle_bs_remote)

        remote_menu = tk.Menu(top, tearoff=0, bg=_fm_card, fg=_fm_txt, activebackground=_fm_pal["btn_color"], activeforeground="#11111B" if _fm_theme == "mocha" else "#FFFFFF")
        def remote_action(action):
            current_dir = remote_entry.get()
            sep = "/" if "/" in current_dir else ("\\" if "\\" in current_dir else "/")
            if not current_dir.endswith(sep): current_dir += sep
            sel = remote_tree.selection()
            if action == "mkdir":
                
                new_name = inline_ask_string(top, _("Thư mục mới"), _("Nhập tên thư mục mới:"))
                top.focus_force()
                if new_name:
                    exists = False
                    for child in remote_tree.get_children():
                        if remote_tree.item(child, "text") == new_name:
                            exists = True
                            break
                    if exists:
                        messagebox.showinfo(_("Lỗi"), _('Thư mục "{new_name}" đã tồn tại trên "{current_dir}"').format(new_name=new_name, current_dir=current_dir), parent=top)
                    else:
                        req = {"type": "request_create_folder", "parent_path": current_dir, "folder_name": new_name}
                        send_event(req)
                return
            if not sel: return

            if action == "delete":
                if len(sel) == 1:
                    msg = _("Bạn có chắc muốn xóa '{item_name}' khỏi máy điều khiển không?").format(item_name=remote_tree.item(sel[0])['text'])
                else:
                    msg = _("Bạn có chắc muốn xóa {count} mục đã chọn khỏi máy điều khiển không?").format(count=len(sel))
                confirm = messagebox.askyesno(_("Xác nhận"), msg, parent=top)
                top.focus_force()
                if confirm:
                    for s in sel:
                        item = remote_tree.item(s)
                        name = item['text']
                        full_path = current_dir + name
                        req = {"type": "request_delete_item", "path": full_path}
                        send_event(req)
                return

            for s in sel:
                item = remote_tree.item(s)
                name = item['text']
                full_path = current_dir + name
                vals = item.get('values', [])
                is_dir = (len(vals) > 1 and vals[1] == _("Thư mục"))
                if action == "view":
                    from datetime import datetime
                    ts = datetime.now().strftime("[%Y-%m-%d %H:%M:%S]")
                    print(f"{ts} [Remote] Action 'view' on '{name}', is_dir={is_dir}")
                    if is_dir:
                        messagebox.showwarning(_("Cảnh báo"), _("Không thể xem thư mục '{name}' bằng Notepad!").format(name=name), parent=top)
                    else:
                        req = {"type": "request_read_text_file", "path": full_path}
                        try:
                            print(f"{ts} [Remote] Sending file read request: {req}")
                            send_event(req)
                        except Exception as ex:
                            messagebox.showerror(_("Lỗi"), _("Không thể gửi lệnh: {ex}").format(ex=ex), parent=top)
                elif action == "rename":
                    
                    new_name = inline_ask_string(top, _("Đổi tên"), _("Nhập tên mới cho '{name}':").format(name=name), initialvalue=name)
                    top.focus_force()
                    if new_name and new_name != name:
                        req = {"type": "request_rename_item", "old_path": full_path, "new_name": new_name}
                        send_event(req)
                elif action == "properties":
                    req = {"type": "request_get_properties", "path": full_path}
                    send_event(req)
                    return
        def show_remote_menu(event):
            remote_menu.delete(0, 'end')
            row = remote_tree.identify_row(event.y)
            if not row:
                remote_menu.add_command(label=_("Tạo thư mục mới"), command=lambda: remote_action("mkdir"))
                remote_menu.add_separator()
                remote_menu.add_command(label=_("Làm mới"), command=lambda: request_remote_dir(remote_entry.get()))
                remote_menu.tk_popup(event.x_root, event.y_root)
                return

            if row not in remote_tree.selection():
                remote_tree.selection_set(row)

            vals = remote_tree.item(row, "values")
            is_dir = (len(vals) > 1 and vals[1] == _("Thư mục"))

            if not is_dir:
                remote_menu.add_command(label=_("Xem tệp"), command=lambda: remote_action("view"))
            remote_menu.add_command(label=_("Tạo thư mục mới"), command=lambda: remote_action("mkdir"))
            remote_menu.add_command(label=_("Đổi tên"), command=lambda: remote_action("rename"))
            remote_menu.add_separator()
            remote_menu.add_command(label=_("Xóa"), command=lambda: remote_action("delete"))
            remote_menu.add_separator()
            remote_menu.add_command(label=_("Thuộc tính"), command=lambda: remote_action("properties"))
            
            try:
                remote_menu.tk_popup(event.x_root, event.y_root)
            finally:
                remote_menu.grab_release()
        remote_tree.bind("<Button-3>", show_remote_menu)

        def select_all_remote(event):
            remote_tree.selection_set(remote_tree.get_children())
            return "break"
        remote_tree.bind("<Control-a>", select_all_remote)
        remote_tree.bind("<Control-A>", select_all_remote)

        def on_tree_keypress(event, tree):
            if not event.char or not event.char.isprintable():
                return
            char = event.char.lower()
            items = tree.get_children()
            if not items: return "break"

            start_idx = 0
            current_sel = tree.selection()
            if current_sel:
                try:
                    start_idx = items.index(current_sel[0]) + 1
                except ValueError:
                    start_idx = 0

            for idx in list(range(start_idx, len(items))) + list(range(0, start_idx)):
                item = items[idx]
                text = tree.item(item, 'text').lower()
                if text.startswith(char):
                    tree.selection_set(item)
                    tree.focus(item)
                    tree.see(item)
                    return "break"
            return "break"

        local_tree.bind("<KeyPress>", lambda e: on_tree_keypress(e, local_tree))
        remote_tree.bind("<KeyPress>", lambda e: on_tree_keypress(e, remote_tree))

        local_tree.bind("<F2>", lambda e: local_action("rename"))
        remote_tree.bind("<F2>", lambda e: remote_action("rename"))

        local_tree.bind("<F5>", lambda e: refresh_local())
        remote_tree.bind("<F5>", lambda e: request_remote_dir(remote_entry.get()))

        def tree_go_home(event, tree):
            items = tree.get_children()
            if items:
                tree.selection_set(items[0])
                tree.focus(items[0])
                tree.see(items[0])
            return "break"

        def tree_go_end(event, tree):
            items = tree.get_children()
            if items:
                tree.selection_set(items[-1])
                tree.focus(items[-1])
                tree.see(items[-1])
            return "break"

        def tree_page_up(event, tree):
            items = tree.get_children()
            if not items: return "break"
            sel = tree.selection()
            new_idx = max(0, items.index(sel[0]) - 15) if sel else 0
            tree.selection_set(items[new_idx])
            tree.focus(items[new_idx])
            tree.see(items[new_idx])
            return "break"

        def tree_page_down(event, tree):
            items = tree.get_children()
            if not items: return "break"
            sel = tree.selection()
            new_idx = min(len(items) - 1, items.index(sel[-1]) + 15) if sel else len(items) - 1
            tree.selection_set(items[new_idx])
            tree.focus(items[new_idx])
            tree.see(items[new_idx])
            return "break"

        def _ensure_tree_sel(event, tr):
            if not tr.selection():
                kids = tr.get_children()
                if kids:
                    tr.selection_set(kids[0])
                    tr.focus(kids[0])
                    tr.see(kids[0])

        for t in (local_tree, remote_tree):
            t.bind("<FocusIn>", lambda e, tr=t: _ensure_tree_sel(e, tr), add="+")
            t.bind("<Home>", lambda e, tr=t: tree_go_home(e, tr))
            t.bind("<End>", lambda e, tr=t: tree_go_end(e, tr))
            t.bind("<Prior>", lambda e, tr=t: tree_page_up(e, tr))
            t.bind("<Next>", lambda e, tr=t: tree_page_down(e, tr))

        # --- Transfer Actions ---
        def get_dir_stats(path):
            total_size = 0
            file_count = 0
            folder_count = 0
            try:
                for root, dirs, files in os.walk(path):
                    folder_count += len(dirs)
                    file_count += len(files)
                    for f in files:
                        try:
                            total_size += os.path.getsize(os.path.join(root, f))
                        except:
                            pass
            except:
                pass
            return total_size, file_count, folder_count

        def resolve_conflicts(conflicts, parent, is_upload):
            results = {}
            overwrite_all = False

            for c in conflicts:
                if overwrite_all:
                    results[c['name']] = 'overwrite'
                    continue

                dlg = tk.Frame(parent, bg="#FFFFFF", highlightbackground="#0078D7", highlightthickness=2)
                dlg.place(relx=0.5, rely=0.5, anchor="center", width=650, height=380)
                dlg.lift()
                dlg.focus_force()

                try:
                    dlg.grab_set()
                except: pass

                title_bar = tk.Frame(dlg, bg="#F3F3F3", height=30)
                title_bar.pack(fill=tk.X, side=tk.TOP)
                title_bar.pack_propagate(False)
                tk.Label(title_bar, text=_("Xác nhận"), bg="#F3F3F3", fg="#333333", font=("Segoe UI", 10, "bold")).pack(side=tk.LEFT, padx=10, pady=5)

                frame = tk.Frame(dlg, bg="white")
                frame.pack(fill="both", expand=True)

                # Pack btn_frame first at the bottom so it never gets clipped
                btn_frame = tk.Frame(frame, bg="white")
                btn_frame.pack(fill="x", side="bottom", pady=20, padx=20)

                item_type = _("Thư mục") if c.get('src_is_dir') else _("Tập tin")
                lbl_title = tk.Label(frame, text=_("{item_type} với tên \"{item_name}\" đã tồn tại.").format(item_type=item_type, item_name=c['name']), font=("Segoe UI", 11, "bold"), bg="white", anchor="w")
                lbl_title.pack(fill="x", padx=20, pady=(20, 10))

                try:
                    src_sz_val = int(float(c.get('src_size', 0)))
                except:
                    src_sz_val = 0
                try:
                    dst_sz_val = int(float(c.get('dst_size', 0)))
                except:
                    dst_sz_val = 0

                src_sz = format_size(src_sz_val)
                dst_sz = format_size(dst_sz_val)

                src_path = c.get('src_path', _('Không rõ'))
                dst_path = c.get('dst_path', _('Không rõ'))
                src_mtime = c.get('src_mtime', _('Không xác định'))
                dst_mtime = c.get('dst_mtime', _('Không xác định'))

                if is_upload:
                    src_title = _("Nguồn (Máy bạn):")
                    dst_title = _("Đích (Máy từ xa):")
                else:
                    src_title = _("Nguồn (Máy từ xa):")
                    dst_title = _("Đích (Máy bạn):")

                src_fc = c.get('src_file_count')
                if src_fc is not None:
                    src_extra = _("\n- Chứa: {fc} tệp, {dc} thư mục").format(fc=src_fc, dc=c.get('src_folder_count', 0))
                elif c.get('src_is_dir'):
                    src_extra = _("\n- Chứa: Không rõ (Remote)")
                else:
                    src_extra = ""

                dst_fc = c.get('dst_file_count')
                if dst_fc is not None:
                    dst_extra = _("\n- Chứa: {fc} tệp, {dc} thư mục").format(fc=dst_fc, dc=c.get('dst_folder_count', 0))
                elif c.get('dst_is_dir'):
                    dst_extra = _("\n- Chứa: Không rõ (Remote)")
                else:
                    dst_extra = ""

                src_disp = _("""{src_title}
- Vị trí: {src_path}
- Dung lượng: {src_sz}{src_extra}
- Ngày sửa đổi: {src_mtime}""").format(src_title=src_title, src_path=src_path, src_sz=src_sz, src_extra=src_extra, src_mtime=src_mtime)
                dst_disp = _("""{dst_title}
- Vị trí: {dst_path}
- Dung lượng: {dst_sz}{dst_extra}
- Ngày sửa đổi: {dst_mtime}""").format(dst_title=dst_title, dst_path=dst_path, dst_sz=dst_sz, dst_extra=dst_extra, dst_mtime=dst_mtime)

                tk.Label(frame, text=src_disp, font=("Segoe UI", 10), bg="white", anchor="w", fg="#333333", justify="left").pack(fill="x", padx=20, pady=2)
                tk.Label(frame, text=dst_disp, font=("Segoe UI", 10), bg="white", anchor="w", fg="#333333", justify="left").pack(fill="x", padx=20, pady=(2, 10))
                tk.Label(frame, text=_("Bạn muốn làm gì?"), font=("Segoe UI", 10, "bold"), bg="white", anchor="w").pack(fill="x", padx=20, pady=(5, 15))

                decision = ["cancel"]
                def make_decision(d):
                    decision[0] = d
                    try: dlg.grab_release()
                    except: pass
                    dlg.destroy()

                btn_cancel = tk.Button(btn_frame, text=_("Hủy"), font=("Segoe UI", 10, "bold"), bg="#e0e0e0", fg="black", width=8, relief="raised", borderwidth=2, command=lambda: make_decision("cancel"))
                btn_cancel.pack(side="right", padx=5)

                btn_skip = tk.Button(btn_frame, text=_("Bỏ qua"), font=("Segoe UI", 10), bg="#e0e0e0", fg="black", width=10, relief="raised", borderwidth=2, command=lambda: make_decision("skip"))
                btn_skip.pack(side="right", padx=10)

                btn_ow = tk.Button(btn_frame, text=_("Ghi đè"), font=("Segoe UI", 10), bg="#e0e0e0", fg="black", width=10, relief="raised", borderwidth=2, command=lambda: make_decision("overwrite"))
                btn_ow.pack(side="right", padx=10)

                btn_ow_all = tk.Button(btn_frame, text=_("Ghi đè toàn bộ"), font=("Segoe UI", 10, "bold"), bg="#e0e0e0", fg="black", width=15, relief="raised", borderwidth=2, command=lambda: make_decision("overwrite_all"))
                btn_ow_all.pack(side="right", padx=10)

                cf_btns = [btn_ow_all, btn_ow, btn_skip, btn_cancel]
                for idx_b, b_cf in enumerate(cf_btns):
                    b_cf.bind("<Return>", lambda e, bt=b_cf: (bt.invoke(), "break")[1])
                    b_cf.bind("<KP_Enter>", lambda e, bt=b_cf: (bt.invoke(), "break")[1])
                    b_cf.bind("<Escape>", lambda e: (make_decision("cancel"), "break")[1])
                    for k_next in ("<Right>", "<Down>"):
                        b_cf.bind(k_next, lambda e, i=idx_b: (cf_btns[(i + 1) % len(cf_btns)].focus_set(), "break")[1])
                    for k_prev in ("<Left>", "<Up>"):
                        b_cf.bind(k_prev, lambda e, i=idx_b: (cf_btns[(i - 1) % len(cf_btns)].focus_set(), "break")[1])
                dlg.bind("<Escape>", lambda e: (make_decision("cancel"), "break")[1])
                btn_ow.focus_force()

                _pump_modal_wait(parent, lambda: not _safe_winfo_exists(dlg))
                if _safe_winfo_exists(dlg):
                    try:
                        dlg.grab_release()
                    except Exception:
                        pass
                    dlg.destroy()
                if decision[0] == "cancel": return None
                elif decision[0] == "overwrite_all":
                    overwrite_all = True
                    results[c['name']] = 'overwrite'
                else: results[c['name']] = decision[0]

            return results

        def write_transfer_log(direction, file_name, file_size, dest_dir):
            try:
                from utils.logger import ensure_utf8_bom, safe_write_log_line, get_log_filepath
                import datetime
                now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                log_line = f"[{now}] {direction} | File: {file_name} | Size: {format_size(file_size)} | To: {dest_dir}\n"
                safe_write_log_line(get_log_filepath("transfer.log"), log_line, "transfer.log")
            except Exception as e:
                print("Log error:", e)

        def do_upload():
            sel = local_tree.selection()
            if not sel: return

            target_dir = remote_entry.get()

            # Check conflicts
            remote_items = {}
            for child in remote_tree.get_children():
                txt = remote_tree.item(child, "text")
                vals = remote_tree.item(child, "values")
                is_dir = True if len(vals) > 1 and vals[1] == _("Thư mục") else False
                sz = vals[2] if len(vals) > 2 else 0
                remote_items[txt] = {"is_dir": is_dir, "size": sz}

            conflicts = []
            overwrite_remote_names = set()
            for s in sel:
                name = local_tree.item(s, "text")
                if name in remote_items:
                    fpath = os.path.join(local_entry.get(), name)
                    is_dir = os.path.isdir(fpath)
                    
                    src_file_count = None
                    src_folder_count = None
                    if is_dir:
                        sz, src_file_count, src_folder_count = get_dir_stats(fpath)
                    else:
                        sz = os.path.getsize(fpath) if os.path.isfile(fpath) else 0

                    dst_is_dir = bool(remote_items[name]["is_dir"])
                    try:
                        dst_raw_sz = int(float(remote_items[name]["size"] or 0))
                    except Exception:
                        dst_raw_sz = 0

                    # Nếu bên Host tồn tại file 0 byte rỗng (do lần chuyển trước dừng dở dang) trong khi file nguồn > 0 byte,
                    # tự động xóa đè file 0 byte bị lỗi mà không kẹt hay hỏi thừa.
                    if (not is_dir) and (not dst_is_dir) and dst_raw_sz == 0 and sz > 0:
                        overwrite_remote_names.add(name)
                        continue

                    try:
                        import datetime
                        mtime = datetime.datetime.fromtimestamp(os.path.getmtime(fpath)).strftime('%Y-%m-%d %H:%M:%S')
                    except: mtime = _("Không xác định")
                    dpath = remote_entry.get()
                    if not dpath.endswith('/'): dpath += '/'
                    dpath += name
                    conflicts.append({
                        "name": name,
                        "src_size": sz, "src_is_dir": is_dir, "src_path": fpath, "src_mtime": mtime,
                        "src_file_count": src_file_count, "src_folder_count": src_folder_count,
                        "dst_size": remote_items[name]["size"], "dst_is_dir": dst_is_dir,
                        "dst_path": dpath, "dst_mtime": _("Không xác định (Remote)"),
                        "dst_file_count": None, "dst_folder_count": None
                    })

            if conflicts:
                decisions = resolve_conflicts(conflicts, top, is_upload=True)
                if decisions is None: return
                for c_name, dec_val in decisions.items():
                    if dec_val == "overwrite":
                        overwrite_remote_names.add(c_name)
            else:
                decisions = {}

            items_to_upload = [] # List of (local_path, remote_name, size)
            total_size = 0

            for s in sel:
                item = local_tree.item(s)
                name = item['text']

                if name in decisions and decisions[name] == 'skip':
                    continue
                fpath = os.path.join(local_entry.get(), name)

                if os.path.isfile(fpath):
                    sz = os.path.getsize(fpath)
                    items_to_upload.append((fpath, name, sz, False))
                    total_size += sz
                elif os.path.isdir(fpath):
                    # Recursive walk for folders
                    base_name = name
                    for root, dirs, files in os.walk(fpath):
                        rel_path = os.path.relpath(root, os.path.dirname(fpath))
                        if not dirs and not files:
                            remote_name = rel_path.replace('\\', '/')
                            items_to_upload.append((None, remote_name, 0, True))
                        for d in dirs:
                            remote_name = os.path.join(rel_path, d).replace('\\', '/')
                        for f in files:
                            full_file = os.path.join(root, f)
                            if os.path.isfile(full_file):
                                sz = os.path.getsize(full_file)
                                remote_name = os.path.join(rel_path, f).replace('\\', '/')
                                items_to_upload.append((full_file, remote_name, sz, False))
                                total_size += sz

            if not items_to_upload: return

            display_name = items_to_upload[0][1]
            if len(items_to_upload) > 1:
                display_name += _(" và {count} mục khác").format(count=len(items_to_upload)-1)

            # Xóa cờ _fm_send_abort còn tồn đọng từ lần Hủy trước hoặc từ ClipboardSyncManager
            # (nguyên nhân khiến hộp thoại "Chuyển qua" vừa hiện lên đã tự tắt ngay ở chunk đầu tiên)
            try:
                from core.clipboard_agent import clipboard_sync_manager as _cm_init
                if _cm_init and getattr(_cm_init, "_fm_send_abort", None) is not None:
                    _cm_init._fm_send_abort.clear()
            except Exception:
                pass

            class UploadState:
                is_cancelled = False
            state = UploadState()
            active_upload_states.append(state)

            def _cancel_upload():
                state.is_cancelled = True

            cur_embed_hwnd = embed_hwnd_box[0]
            dialog = ProgressDialog(
                top,
                _("Chuyển qua"),
                display_name,
                total_size,
                on_cancel=_cancel_upload,
                host_hwnd=cur_embed_hwnd,
                embed=bool(cur_embed_hwnd),
                dest_dir=target_dir,
            )
            dialog.update_progress(0)
            
            active_upload_dialog.clear()
            active_upload_dialog.append(dialog)
            _raise_active_transfer_dialogs()

            upload_ack_event = threading.Event()
            active_upload_ack_events.append(upload_ack_event)

            def upload_batch_thread(items, t_dir, dlg, st, ack_event):
                send_fn = send_event_sync if send_event_sync else send_event
                lan = False
                try:
                    from network.socket_utils import is_lan_socket
                    from core.clipboard_agent import clipboard_sync_manager
                    lan = bool(clipboard_sync_manager and is_lan_socket(getattr(clipboard_sync_manager, "sock", None)))
                except Exception:
                    pass
                incomplete_remote_path = None
                try:
                    sent_total = 0
                    last_prog_ts = 0.0
                    for path, n, sz, is_empty_dir in items:
                        if st.is_cancelled or _fm_abort_event.is_set():
                            st.is_cancelled = True
                            break

                        if is_empty_dir:
                            final_target_dir = t_dir
                            if not final_target_dir.endswith("/"): final_target_dir += "/"

                            parts = n.strip('/').rsplit('/', 1)
                            if len(parts) == 2:
                                parent_path = final_target_dir + parts[0]
                                folder_name = parts[1]
                            else:
                                parent_path = final_target_dir
                                if parent_path.endswith("/"): parent_path = parent_path[:-1]
                                folder_name = parts[0]

                            if send_fn({"type": "request_create_folder", "parent_path": parent_path, "folder_name": folder_name}) is False:
                                st.is_cancelled = True
                                break
                            time.sleep(0.1)
                            continue

                        write_transfer_log("UPLOAD", n, sz, t_dir)

                        parts = n.split('/')
                        file_name = parts[-1]
                        sub_dir = "/".join(parts[:-1])

                        final_target_dir = t_dir
                        if not final_target_dir.endswith("/"): final_target_dir += "/"
                        if sub_dir:
                            final_target_dir += sub_dir

                        remote_full_path = (final_target_dir.rstrip("/") + "/" + file_name) if final_target_dir != "/" else ("/" + file_name)
                        # Xóa trước file cũ / file 0 byte bị lỗi trên Android để tránh lỗi Scoped Storage khi mở FileOutputStream ghi đè
                        if is_android and (n in overwrite_remote_names or file_name in overwrite_remote_names):
                            silent_delete_pending[0] += 1
                            send_fn({"type": "request_delete_item", "path": remote_full_path})
                            time.sleep(0.08)

                        incomplete_remote_path = remote_full_path
                        if send_fn({"type": "file_start", "name": file_name, "size": sz, "target_dir": final_target_dir}) is False:
                            st.is_cancelled = True
                            break
                        if not lan:
                            if _fm_abort_event.wait(0.35):
                                st.is_cancelled = True
                                break
                            if st.is_cancelled:
                                break
                        chunk_size = 64 * 1024

                        with open(path, "rb") as f:
                            while True:
                                if st.is_cancelled or _fm_abort_event.is_set():
                                    st.is_cancelled = True
                                    break

                                chunk = f.read(chunk_size)
                                if not chunk: break

                                t_send_start = time.time()
                                if send_fn({
                                    "type": "file_chunk",
                                    "name": file_name,
                                    "data": _rust_base64_encode_fm(chunk)
                                }) is False:
                                    st.is_cancelled = True
                                    break
                                send_duration = time.time() - t_send_start

                                sent_total += len(chunk)
                                now_p = time.monotonic()
                                if (now_p - last_prog_ts) >= 0.05 or sent_total >= total_size:
                                    last_prog_ts = now_p
                                    fm_event_queue.put({"type": "upload_progress_local", "dlg": dlg, "sent": sent_total})

                                if lan:
                                    continue
                                wait_time = max(0.05, send_duration * 0.5)
                                if wait_time > 2.0:
                                    wait_time = 2.0
                                sleep_end = time.time() + wait_time
                                while time.time() < sleep_end:
                                    if st.is_cancelled or _fm_abort_event.is_set():
                                        st.is_cancelled = True
                                        break
                                    time.sleep(0.05)

                        if not st.is_cancelled and not _fm_abort_event.is_set():
                            if send_fn({"type": "file_end"}) is False:
                                st.is_cancelled = True
                                break
                            incomplete_remote_path = None
                            time.sleep(0.1)
                        else:
                            break

                    if not st.is_cancelled and not _fm_abort_event.is_set():
                        # Gửi batch_end để báo host đã gửi xong
                        send_fn({"type": "batch_end"})
                        fm_event_queue.put({"type": "close_dlg", "dlg": dlg})

                        def delayed_refresh():
                            if not _fm_abort_event.wait(0.8):
                                fm_event_queue.put({"type": "run_ui", "fn": lambda td=t_dir: request_remote_dir(td)})
                        threading.Thread(target=delayed_refresh, daemon=True).start()
                    else:
                        # Đóng stream và xóa ngay file dở dang / 0 byte trên Host khi người dùng bấm Hủy giữa chừng
                        if incomplete_remote_path and not _fm_abort_event.is_set():
                            try:
                                send_fn({"type": "file_end"})
                                time.sleep(0.05)
                                silent_delete_pending[0] += 1
                                send_fn({"type": "request_delete_item", "path": incomplete_remote_path})
                            except Exception:
                                pass
                            incomplete_remote_path = None

                            def delayed_cleanup_refresh():
                                if not _fm_abort_event.wait(0.4):
                                    fm_event_queue.put({"type": "run_ui", "fn": lambda td=t_dir: request_remote_dir(td)})
                            threading.Thread(target=delayed_cleanup_refresh, daemon=True).start()
                        fm_event_queue.put({"type": "close_dlg", "dlg": dlg})
                except Exception as e:
                    print(f"Upload error: {e}")
                    if incomplete_remote_path and not _fm_abort_event.is_set():
                        try:
                            send_fn({"type": "file_end"})
                            silent_delete_pending[0] += 1
                            send_fn({"type": "request_delete_item", "path": incomplete_remote_path})
                        except Exception:
                            pass
                    fm_event_queue.put({"type": "close_dlg", "dlg": dlg})
                finally:
                    try:
                        active_upload_states.remove(st)
                    except ValueError:
                        pass

            threading.Thread(target=upload_batch_thread, args=(items_to_upload, target_dir, dialog, state, upload_ack_event), daemon=True).start()

        def do_download():
            sel = remote_tree.selection()
            if not sel: return

            target_dir = os.path.abspath(local_entry.get())

            # Check conflicts
            conflicts = []
            for s in sel:
                name = remote_tree.item(s, "text")
                vals = remote_tree.item(s, "values")
                src_is_dir = True if len(vals) > 1 and vals[1] == _("Thư mục") else False
                src_sz = vals[2] if len(vals) > 2 else 0

                fpath = os.path.join(target_dir, name)
                if os.path.exists(fpath):
                    dst_is_dir = os.path.isdir(fpath)
                    dst_file_count = None
                    dst_folder_count = None
                    if dst_is_dir:
                        dst_sz, dst_file_count, dst_folder_count = get_dir_stats(fpath)
                    else:
                        dst_sz = os.path.getsize(fpath) if not dst_is_dir else 0
                    try:
                        import datetime
                        mtime = datetime.datetime.fromtimestamp(os.path.getmtime(fpath)).strftime('%Y-%m-%d %H:%M:%S')
                    except: mtime = _("Không xác định")
                    spath = remote_entry.get()
                    sep = "/" if "/" in spath else ("\\" if "\\" in spath else "/")
                    if not spath.endswith(sep): spath += sep
                    spath += name
                    conflicts.append({
                        "name": name,
                        "src_size": src_sz, "src_is_dir": src_is_dir, "src_path": spath, "src_mtime": _("Không xác định (Remote)"),
                        "src_file_count": None, "src_folder_count": None,
                        "dst_size": dst_sz, "dst_is_dir": dst_is_dir, "dst_path": fpath, "dst_mtime": mtime,
                        "dst_file_count": dst_file_count, "dst_folder_count": dst_folder_count
                    })

            if conflicts:
                decisions = resolve_conflicts(conflicts, top, is_upload=False)
                if decisions is None: return
            else:
                decisions = {}

            try:
                from core.clipboard_agent import clipboard_sync_manager as cm
            except Exception:
                cm = None

            total_size = 0
            files_to_download = []
            display_names = []

            for s in sel:
                item = remote_tree.item(s)
                name = item['text']

                if name in decisions and decisions[name] == 'skip':
                    continue
                vals = item.get('values', [])

                src_is_dir = True if len(vals) > 1 and vals[1] == _("Thư mục") else False
                if src_is_dir:
                    os.makedirs(os.path.join(target_dir, name), exist_ok=True)

                p = remote_entry.get()
                sep = "/" if "/" in p else ("\\" if "\\" in p else "/")
                if not p.endswith(sep): p += sep
                full_remote = p + name

                size = vals[2] if len(vals) > 2 else 0
                total_size += size

                files_to_download.append(full_remote)
                display_names.append(name)

            if not files_to_download: return

            if cm:
                cm.target_save_dir = target_dir
                cm._paste_dest_dir = target_dir
                cm.batch_total_size = total_size
                cm.batch_received = 0
                cm.active_batch = True
                cm._allow_file_xfer = True
                cm._receive_cancelled = False

                # Hook cm methods so File Manager download works completely without modifying other files
                if getattr(cm, "_fm_patched", False) is not True:
                    cm._fm_patched = True
                    orig_open_dialog = getattr(cm, "open_paste_progress_dialog", None)
                    def _fm_open_dialog(*args, **kwargs):
                        if getattr(cm, "active_batch", False) and getattr(cm, "active_dialog", None):
                            return
                        if orig_open_dialog:
                            return orig_open_dialog(*args, **kwargs)
                    cm.open_paste_progress_dialog = _fm_open_dialog

                    orig_update_dialog = getattr(cm, "update_dialog", None)
                    def _fm_update_dialog(sent_bytes, job_id=None):
                        if getattr(cm, "active_batch", False) and getattr(cm, "active_dialog", None):
                            try:
                                fm_event_queue.put({"type": "download_progress_local", "sent": sent_bytes})
                            except Exception:
                                pass
                        if orig_update_dialog:
                            orig_update_dialog(sent_bytes, job_id)
                    cm.update_dialog = _fm_update_dialog

                    orig_close_dialog = getattr(cm, "close_dialog", None)
                    def _fm_close_dialog(job_id=None, reason=None):
                        if getattr(cm, "active_dialog", None):
                            dlg = cm.active_dialog
                            cm.active_dialog = None
                            cm.active_batch = False
                            cm._allow_file_xfer = False
                            try:
                                fm_event_queue.put({"type": "run_ui", "fn": lambda d=dlg: d.destroy() if d.winfo_exists() else None})
                            except Exception:
                                pass
                            try:
                                fm_event_queue.put({"type": "run_ui", "delay_ms": 300, "fn": refresh_local})
                            except Exception:
                                pass
                        if orig_close_dialog:
                            orig_close_dialog(job_id, reason)
                    cm.close_dialog = _fm_close_dialog

                    orig_paste_dest = getattr(cm, "_paste_dest_for_job", None)
                    def _fm_paste_dest_for_job(job):
                        if getattr(cm, "active_batch", False) and getattr(cm, "target_save_dir", None):
                            return cm.target_save_dir
                        if orig_paste_dest:
                            return orig_paste_dest(job)
                        return getattr(cm, "target_save_dir", None)
                    cm._paste_dest_for_job = _fm_paste_dest_for_job

                display_name = display_names[0]
                if len(display_names) > 1:
                    display_name += _(" và {count} mục khác").format(count=len(display_names)-1)

                def _cancel():
                    if cm:
                        cm.active_batch = False
                        cm._allow_file_xfer = False
                        cm.active_dialog = None
                    cm.cancel_active_transfer(remote_triggered=False)

                cur_embed_hwnd = embed_hwnd_box[0]
                dialog = ProgressDialog(
                    top,
                    _("Nhận về"),
                    display_name,
                    total_size,
                    on_cancel=_cancel,
                    host_hwnd=cur_embed_hwnd,
                    embed=bool(cur_embed_hwnd),
                    dest_dir=target_dir,
                )
                dialog.update_progress(0)
                cm.active_dialog = dialog
                _raise_active_transfer_dialogs()

            write_transfer_log("DOWNLOAD", display_names[0] + (" (batch)" if len(display_names) > 1 else ""), total_size, target_dir)
            req = {"type": "request_download_batch", "paths": files_to_download, "target_dir_local": target_dir}
            send_event(req)

        btn_upload.config(command=do_upload)
        btn_download.config(command=do_download)

        def on_close(e=None):
            try:
                if top.grab_current() not in (None, top):
                    return None
                _hide_fm_window()
            except: pass
            return "break"

        top.protocol("WM_DELETE_WINDOW", on_close)
        top.bind("<Escape>", on_close)

        # init
        refresh_local()
        request_remote_dir(remote_entry.get())

        _bring_fm_to_front()
        local_entry.focus()
        if owns_root:
            try:
                top.mainloop()
            finally:
                _on_top_destroy()
    except Exception as ex:
        import traceback
        err = traceback.format_exc()
        try:
            import sys
            if sys.platform == "win32":
                import ctypes
                ctypes.windll.user32.MessageBoxW(0, err, _("Lỗi File Manager"), 0x10)
            else:
                messagebox.showerror(_("Lỗi File Manager"), err)
        except: pass

