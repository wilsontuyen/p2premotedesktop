import os

from utils.logger import log_debug
try:
    from PIL import Image, ImageTk
except ImportError:
    pass

import base64
import io


def get_file_icon_as_image(file_name, size="large"):
    try:
        import win32ui
        import win32gui
        import win32con
        import win32api
        from win32com.shell import shell, shellcon
        from PIL import Image

        flags = shellcon.SHGFI_ICON | shellcon.SHGFI_USEFILEATTRIBUTES
        if size == "small":
            flags |= shellcon.SHGFI_SMALLICON
        else:
            flags |= shellcon.SHGFI_LARGEICON

        ret, info = shell.SHGetFileInfo(file_name, 0x80, flags)
        hIcon, iIcon, dwAttr, name, typeName = info

        ico_x = win32api.GetSystemMetrics(win32con.SM_CXICON if size != "small" else win32con.SM_CXSMICON)

        hdc = win32ui.CreateDCFromHandle(win32gui.GetDC(0))
        hbmp = win32ui.CreateBitmap()
        hbmp.CreateCompatibleBitmap(hdc, ico_x, ico_x)

        mem_dc = hdc.CreateCompatibleDC()
        mem_dc.SelectObject(hbmp)

        mem_dc.DrawIcon((0, 0), hIcon)
        win32gui.DestroyIcon(hIcon)

        bmpstr = hbmp.GetBitmapBits(True)
        img = Image.frombuffer("RGBA", (ico_x, ico_x), bmpstr, "raw", "BGRA", 0, 1)

        mem_dc.DeleteDC()
        win32gui.ReleaseDC(0, hdc.GetSafeHdc())
        return img
    except Exception as e:
        log_debug(f"[get_file_icon_as_image] Lỗi trích xuất icon: {e}")
        return None


def get_file_icon_base64(file_name, size="large"):
    """Lấy icon của file trên máy hiện tại, trả về chuỗi base64 (PNG) hoặc None."""
    if not file_name or not os.path.exists(file_name):
        return None
    try:
        img = get_file_icon_as_image(file_name, size=size)
        if img is None:
            return None
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception as e:
        log_debug(f"[get_file_icon_base64] Lỗi: {e}")
        return None
