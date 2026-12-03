import os
import sys
import tkinter as tk

from core.config import app_dir

_patched = False
_imagetk_patched = False
_orig_toplevel_init = None
_orig_tk_init = None
_cached_hicons = {}
_cached_photo_icons = {}


def install_safe_imagetk():
    """Bọc PIL.ImageTk.PhotoImage để tự động fallback sang tk.PhotoImage(data=PNG) gốc của Tk 8.6+
    khi môi trường đóng gói Linux/PyInstaller thiếu PIL._tkinter_finder hoặc PyImagingPhoto."""
    global _imagetk_patched
    if _imagetk_patched:
        return
    try:
        from PIL import ImageTk
    except Exception:
        return
    _imagetk_patched = True
    orig_cls = ImageTk.PhotoImage
    if getattr(orig_cls, "_is_erd_safe_photo", False):
        return

    state = {"force_png": False}

    class SafePhotoImage:
        _is_erd_safe_photo = True

        def __init__(self, image=None, size=None, **kw):
            self._impl = None
            self._size = size or (getattr(image, "size", None) or (0, 0))
            if not state["force_png"]:
                try:
                    self._impl = orig_cls(image=image, size=size, **kw)
                    self.tk = self._impl.tk
                    return
                except Exception:
                    state["force_png"] = True
            import io
            import base64
            tk_kw = dict(kw)
            if image is not None and hasattr(image, "save"):
                buf = io.BytesIO()
                image.save(buf, format="PNG")
                tk_kw["data"] = base64.b64encode(buf.getvalue())
                self._size = image.size
            self._impl = tk.PhotoImage(**tk_kw)
            self.tk = self._impl.tk

        def __str__(self):
            return str(self._impl)

        def width(self):
            try:
                return self._impl.width()
            except Exception:
                return self._size[0]

        def height(self):
            try:
                return self._impl.height()
            except Exception:
                return self._size[1]

        def paste(self, im):
            if not state["force_png"] and hasattr(self._impl, "paste"):
                try:
                    self._impl.paste(im)
                    self._size = im.size
                    return
                except Exception:
                    state["force_png"] = True
            import io
            import base64
            buf = io.BytesIO()
            im.save(buf, format="PNG")
            self._impl.configure(data=base64.b64encode(buf.getvalue()))
            self._size = im.size

    ImageTk.PhotoImage = SafePhotoImage
    try:
        import customtkinter.windows.widgets.image.ctk_image as _ci
        _ci.ImageTk = ImageTk
    except Exception:
        pass


install_safe_imagetk()


def _get_shared_hicon(icon_path):
    """Tải và cache HICON dùng chung (LR_LOADFROMFILE | LR_DEFAULTSIZE | LR_SHARED) tránh rò rỉ GDI/USER handle."""
    if not icon_path or sys.platform != "win32":
        return 0
    h = _cached_hicons.get(icon_path)
    if h:
        return h
    try:
        import ctypes
        # 0x0010 = LR_LOADFROMFILE, 0x0040 = LR_DEFAULTSIZE, 0x8000 = LR_SHARED
        h = ctypes.windll.user32.LoadImageW(0, icon_path, 1, 0, 0, 0x0010 | 0x0040 | 0x8000)
        if not h:
            h = ctypes.windll.user32.LoadImageW(0, icon_path, 1, 0, 0, 0x0010)
        if h:
            _cached_hicons[icon_path] = h
            return h
    except Exception:
        pass
    return 0


def _get_cached_photo_icon(win, png):
    if not png or not os.path.exists(png):
        return None
    interp_key = id(getattr(win, "tk", win))
    cached = _cached_photo_icons.get((interp_key, png))
    if cached is not None:
        return cached
    try:
        img = tk.PhotoImage(master=win, file=png)
    except Exception:
        try:
            from PIL import Image, ImageTk
            img = ImageTk.PhotoImage(Image.open(png), master=win)
        except Exception:
            return None
    _cached_photo_icons[(interp_key, png)] = img
    return img


def _icon_file():
    ico = os.path.join(app_dir, "app_icon.ico")
    ico_alt = os.path.join(app_dir, "app.ico")
    png = os.path.join(app_dir, "app_icon.png")
    if os.path.exists(ico):
        return ico, png
    if os.path.exists(ico_alt):
        return ico_alt, png
    return "", png


def _toplevel_hwnd(win):
    """HWND khung ngoài (taskbar), không phải client HWND của Tk."""
    import ctypes
    hwnd = int(win.winfo_id())
    parent = ctypes.windll.user32.GetParent(hwnd)
    return parent or hwnd


def _set_default_icon(win):
    """Đặt icon mặc định cho cả cây Toplevel — không cần cửa sổ đang hiện.

    iconbitmap(path) trên cửa sổ withdrawn sẽ map cửa sổ (nháy lông chim).
    Dạng default= chỉ đổi class icon, không hiện cửa sổ.
    """
    icon_path, png = _icon_file()
    if sys.platform == "win32" and icon_path:
        try:
            win.iconbitmap(default=icon_path)
            return
        except Exception:
            pass
    if os.path.exists(png):
        img = _get_cached_photo_icon(win, png)
        if img is not None:
            try:
                win.iconphoto(True, img)
                win._app_icon_img_default = img
            except Exception:
                pass


def set_dialog_app_icon(win):
    """Gắn icon app lên cửa sổ Tk (thay icon lông chim Tcl trên taskbar Win11)."""
    try:
        if not win.winfo_exists():
            return
        borderless = False
        try:
            borderless = bool(win.overrideredirect())
        except Exception:
            pass
        if borderless:
            return
        _set_default_icon(win)
        mapped = False
        try:
            mapped = bool(win.winfo_ismapped())
        except Exception:
            mapped = False
        # winfo_id / iconbitmap(path) trên withdrawn sẽ mapped → nháy Tk lúc khởi động.
        if not mapped:
            return
        icon_path, png = _icon_file()
        if sys.platform == "win32" and icon_path:
            try:
                win.iconbitmap(icon_path)
            except Exception:
                pass
        elif os.path.exists(png):
            img = _get_cached_photo_icon(win, png)
            if img is not None:
                win.iconphoto(False, img)
                win._app_icon_img = img
        if sys.platform == "win32" and icon_path:
            try:
                import ctypes
                hwnd = _toplevel_hwnd(win)
                hicon = _get_shared_hicon(icon_path)
                if hicon:
                    ctypes.windll.user32.SendMessageW(hwnd, 0x0080, 0, hicon)
                    ctypes.windll.user32.SendMessageW(hwnd, 0x0080, 1, hicon)
                    win._app_hicon = hicon
            except Exception:
                pass
        if sys.platform == "win32":
            try:
                from gui.themes import apply_window_titlebar_theme
                apply_window_titlebar_theme(win)
            except Exception:
                pass
    except Exception:
        pass


def hide_tk_from_taskbar(win):
    """Ẩn cửa sổ Tk helper khỏi taskbar Win11 (icon lông chim Tcl)."""
    if sys.platform != "win32":
        return
    try:
        if not win.winfo_exists():
            return
    except Exception:
        return
    try:
        win.wm_attributes("-toolwindow", True)
    except Exception:
        pass
    try:
        if not win.winfo_ismapped():
            return
    except Exception:
        return
    try:
        import ctypes
        user32 = ctypes.windll.user32
        hwnd = _toplevel_hwnd(win)
        GWL_EXSTYLE = -20
        WS_EX_TOOLWINDOW = 0x00000080
        WS_EX_APPWINDOW = 0x00040000
        ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        ex = (ex | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex)
        flags = 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020
        user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, flags)
    except Exception:
        pass


def _apply_when_ready(win):
    """Icon mặc định ngay; WM_SETICON khi cửa sổ thực sự hiện."""
    _set_default_icon(win)
    applied = {"done": False}

    def _go(event=None):
        if applied["done"]:
            return
        try:
            if not win.winfo_exists():
                applied["done"] = True
                return
            if win.overrideredirect():
                applied["done"] = True
                return
            if not win.winfo_ismapped():
                return
        except Exception:
            return
        applied["done"] = True
        set_dialog_app_icon(win)

    try:
        win.bind("<Map>", _go, add="+")
        win.after_idle(_go)
        win.after(50, _go)
        win.after(200, _go)
    except Exception:
        pass


def install_toplevel_app_icon():
    """Mọi tk.Tk / tk.Toplevel dùng icon app thay vì lông chim Tcl."""
    global _patched, _orig_toplevel_init, _orig_tk_init
    if _patched:
        return
    _patched = True
    _orig_toplevel_init = tk.Toplevel.__init__
    _orig_tk_init = tk.Tk.__init__

    def _tl_init(self, *args, **kwargs):
        _orig_toplevel_init(self, *args, **kwargs)
        _apply_when_ready(self)

    def _tk_init(self, *args, **kwargs):
        _orig_tk_init(self, *args, **kwargs)
        try:
            self.withdraw()
        except Exception:
            pass
        _set_default_icon(self)
        _apply_when_ready(self)

    tk.Toplevel.__init__ = _tl_init
    tk.Tk.__init__ = _tk_init
