"""Hệ thống widget & bố cục giao diện CustomTkinter dùng chung cho toàn bộ ứng dụng.

Chạy bên trong cửa sổ tk.Tk / tk.Toplevel hiện có của ứng dụng để giữ nguyên
hệ thống theme/palette, menu, tray icon, DPI geometry và các luồng nền.
Nếu môi trường thiếu customtkinter (hoặc đặt ERD_LEGACY_UI=1), tự động rơi về giao diện Tkinter gốc.
"""
import os
import re
import sys
import tkinter as tk

from core.i18n import _
try:
    from gui.window_icon import install_safe_imagetk
    install_safe_imagetk()
except Exception:
    pass

try:
    if os.environ.get("ERD_LEGACY_UI") == "1":
        raise ImportError("legacy UI forced")
    import customtkinter as ctk
    CTK_AVAILABLE = True
except Exception:
    ctk = None
    CTK_AVAILABLE = False

_DPI_DEACTIVATED = False
_LINUX_SHAPES_VERIFIED = False
_ICON_CACHE = {}
_PURPLE_BUTTON_STOPS = ("#9659B4", "#8447A3", "#71368F")
_LINUX_BUTTON_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0E\uFE0F\u200D\u20E3]")
_LINUX_BUTTON_SYMBOLS = str.maketrans({
    "🔄": "↻", "📋": "▣", "📁": "≡", "📡": "⌂", "➕": "+", "❌": "x",
})


def _safe_linux_button_text(text):
    """Avoid Tk/Xft colour-emoji font fallback, including when icon loading fails.

    This must run before the native Tk call: a font renderer segfault cannot be
    recovered by catching a Python exception. Keep translated caption text.
    """
    if not sys.platform.startswith("linux") or not isinstance(text, str):
        return text
    safe = _LINUX_BUTTON_EMOJI.sub("", text.translate(_LINUX_BUTTON_SYMBOLS))
    return safe.strip() if safe != text else text


def _hex_to_rgb_tuple(color, fallback=(0, 173, 181)):
    try:
        c = str(color or "").lstrip("#")
        if len(c) == 6:
            return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
    except Exception:
        pass
    return fallback


def _brighten_rgb(rgb, amount=0.14):
    r, g, b = rgb
    return (
        min(255, int(round(r + (255 - r) * amount))),
        min(255, int(round(g + (255 - g) * amount))),
        min(255, int(round(b + (255 - b) * amount))),
    )


class GradientPillButton(tk.Canvas):
    """Nút bo tròn chuyển sắc (gradient ngang mượt 2x supersampling) tương thích điều hướng bàn phím."""

    def __init__(
        self,
        master,
        text="",
        command=None,
        stops=("#10E8FF", "#8E5AE8", "#F018E4"),
        text_color="#FFFFFF",
        parent_bg="#141026",
        width=0,
        height=34,
        corner_radius=10,
        font=None,
        focus_border="#FFFFFF",
        border_color=None,
    ):
        b_scale = 1.0
        if CTK_AVAILABLE:
            try:
                b_scale = float(ctk.ScalingTracker.get_widget_scaling(master))
            except Exception:
                b_scale = 1.0
        self._b_scale = max(1.0, b_scale)
        req_h = max(22, int(round(height * self._b_scale)))
        req_w = max(24, int(round(width * self._b_scale))) if width else 120
        super().__init__(
            master,
            width=req_w,
            height=req_h,
            bg=parent_bg,
            bd=0,
            highlightthickness=0,
            relief=tk.FLAT,
            cursor="hand2",
            takefocus=1,
        )
        self._text = _safe_linux_button_text(text)
        self._kb_cmd = command
        self._stops = tuple(stops)
        self._text_color = text_color
        self._parent_bg = parent_bg
        self._corner_radius = corner_radius
        self._font = font or ctk_font(13, "bold")
        self._focus_border = focus_border
        self._border_color = border_color
        self._state = "normal"
        self._hovered = False
        self._focused = False
        self._photo_ref = None
        self._img_item_id = None
        self._txt_item_id = None
        self._local_cache = {}
        self._is_kb_focusable = True

        self.bind("<Configure>", self._redraw)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)
        self.bind("<FocusIn>", self._on_focus_in)
        self.bind("<FocusOut>", self._on_focus_out)
        for seq in ("<Return>", "<KP_Enter>", "<space>"):
            self.bind(seq, self._kb_invoke)

    def _on_enter(self, _e=None):
        if self._state != "disabled" and not self._hovered:
            self._hovered = True
            self._redraw()

    def _on_leave(self, _e=None):
        if self._hovered:
            self._hovered = False
            self._redraw()

    def _on_focus_in(self, _e=None):
        if self._state != "disabled":
            self._focused = True
            self._redraw()

    def _on_focus_out(self, _e=None):
        self._focused = False
        self._redraw()

    def _on_click(self, _e=None):
        if self._state != "disabled":
            self._kb_invoke()

    def invoke(self):
        return self._kb_invoke()

    def _kb_invoke(self, _e=None):
        if callable(self._kb_cmd) and self._state != "disabled":
            self._kb_cmd()
        return "break"

    def configure(self, cnf=None, **kw):
        if cnf:
            kw.update(cnf)
        need_draw = False
        if "state" in kw:
            self._state = str(kw.pop("state"))
            need_draw = True
        if "text" in kw:
            self._text = _safe_linux_button_text(kw.pop("text"))
            need_draw = True
        if "command" in kw:
            self._kb_cmd = kw.pop("command")
        if "fg" in kw or "fg_color" in kw:
            col = kw.pop("fg", kw.pop("fg_color", None))
            if col:
                self._stops = (col, col)
                need_draw = True
        if "fg" in kw or "text_color" in kw:
            tc = kw.pop("text_color", None)
            if tc:
                self._text_color = tc
                need_draw = True
        for k in ("hover_color", "activebackground", "activeforeground", "relief", "bd", "padx", "pady"):
            kw.pop(k, None)
        if kw:
            super().configure(**kw)
        if need_draw:
            self._redraw()

    config = configure

    def cget(self, key):
        if key == "state":
            return self._state
        if key in ("fg", "foreground", "text_color"):
            return self._text_color
        if key in ("bg", "background", "fg_color"):
            return self._stops[0]
        if key == "text":
            return self._text
        return super().cget(key)

    def _redraw(self, _e=None):
        w = self.winfo_width()
        h = self.winfo_height()
        if w <= 4 or h <= 4:
            return
        try:
            from PIL import Image, ImageDraw, ImageTk
            rgb_stops = [_hex_to_rgb_tuple(c) for c in self._stops]
            if self._hovered and self._state != "disabled":
                rgb_stops = [_brighten_rgb(c, 0.16) for c in rgb_stops]
            key = (w, h, tuple(rgb_stops), self._parent_bg, self._corner_radius, self._focused, self._focus_border, self._border_color)
            photo = self._local_cache.get(key)
            if photo is None:
                if len(self._local_cache) > 12:
                    self._local_cache.clear()
                sw, sh = w * 2, h * 2
                grad_w = 256
                strip = Image.new("RGB", (grad_w, 1))
                n_seg = max(1, len(rgb_stops) - 1)
                px = []
                for x in range(grad_w):
                    pos = (x / float(grad_w - 1)) * n_seg
                    idx = min(n_seg - 1, int(pos))
                    frac = pos - idx
                    c1, c2 = rgb_stops[idx], rgb_stops[idx + 1]
                    px.append((
                        int(round(c1[0] + (c2[0] - c1[0]) * frac)),
                        int(round(c1[1] + (c2[1] - c1[1]) * frac)),
                        int(round(c1[2] + (c2[2] - c1[2]) * frac)),
                    ))
                strip.putdata(px)
                resampling = getattr(Image, "Resampling", Image)
                bilinear = getattr(resampling, "BILINEAR", getattr(Image, "BICUBIC", 2))
                lanczos = getattr(resampling, "LANCZOS", getattr(Image, "BICUBIC", 1))
                grad_img = strip.resize((sw, sh), bilinear)
                rad = min(sh // 2, int(round(self._corner_radius * 2 * self._b_scale)))
                mask = Image.new("L", (sw, sh), 0)
                ImageDraw.Draw(mask).rounded_rectangle((0, 0, sw - 1, sh - 1), radius=rad, fill=255)
                bg_img = Image.new("RGB", (sw, sh), _hex_to_rgb_tuple(self._parent_bg, (18, 22, 46)))
                comp = Image.composite(grad_img, bg_img, mask)
                draw_c = ImageDraw.Draw(comp)
                if self._focused:
                    draw_c.rounded_rectangle(
                        (2, 2, sw - 3, sh - 3),
                        radius=max(2, rad - 2),
                        outline=_hex_to_rgb_tuple(self._focus_border, (255, 255, 255)),
                        width=4,
                    )
                elif self._border_color:
                    draw_c.rounded_rectangle(
                        (1, 1, sw - 2, sh - 2),
                        radius=max(2, rad - 1),
                        outline=_hex_to_rgb_tuple(self._border_color, (255, 255, 255)),
                        width=2,
                    )
                out = comp.resize((w, h), lanczos)
                photo = ImageTk.PhotoImage(out, master=self)
                self._local_cache[key] = photo
            self._photo_ref = photo
            t_col = "#9CA3AF" if self._state == "disabled" else self._text_color
            if self._img_item_id is not None and self._txt_item_id is not None:
                try:
                    self.itemconfigure(self._img_item_id, image=photo)
                    self.coords(self._txt_item_id, w // 2, h // 2)
                    self.itemconfigure(self._txt_item_id, text=self._text, fill=t_col, font=self._font)
                    return
                except Exception:
                    pass
            self.delete("all")
            self._img_item_id = self.create_image(0, 0, anchor="nw", image=photo)
            self._txt_item_id = self.create_text(w // 2, h // 2, text=self._text, fill=t_col, font=self._font)
        except Exception:
            self._img_item_id = None
            self._txt_item_id = None
            self.delete("all")
            self.configure(bg=self._stops[0])
            self.create_text(w // 2, h // 2, text=self._text, fill=self._text_color, font=self._font)


def redraw_ctk_widget_tree(root_widget, flush_image_cache=False):
    """Ép vẽ lại mượt (không nháy) toàn bộ cây widget CustomTkinter, GradientPillButton và tk.Canvas
    sau khi chuyển đổi phiên RDP -> Console (tscon / WM_DISPLAYCHANGE)."""
    if root_widget is None:
        return
    try:
        if not root_widget.winfo_exists():
            return
    except Exception:
        return

    stack = [root_widget]
    visited = set()
    while stack:
        w = stack.pop()
        wid = id(w)
        if wid in visited:
            continue
        visited.add(wid)
        try:
            if not w.winfo_exists():
                continue
        except Exception:
            continue

        try:
            if isinstance(w, GradientPillButton):
                if flush_image_cache:
                    w._local_cache.clear()
                w._redraw()
                cw = max(1, int(w.winfo_width() or 1))
                ch = max(1, int(w.winfo_height() or 1))
                try:
                    w.event_generate("<Expose>", x=0, y=0, width=cw, height=ch)
                except Exception:
                    pass
            elif CTK_AVAILABLE and isinstance(w, ctk.CTkBaseClass):
                try:
                    tk.Frame.configure(w, bg=w._apply_appearance_mode(w._bg_color))
                except Exception:
                    pass
                try:
                    w._draw(no_color_updates=False)
                except Exception:
                    pass
                cnv = getattr(w, "_canvas", None)
                if cnv is not None:
                    try:
                        if cnv.winfo_exists():
                            cw = max(1, int(cnv.winfo_width() or 1))
                            ch = max(1, int(cnv.winfo_height() or 1))
                            cnv.event_generate("<Expose>", x=0, y=0, width=cw, height=ch)
                    except Exception:
                        pass
            elif isinstance(w, (tk.Canvas, tk.Label, tk.Button, tk.Entry, tk.Checkbutton, tk.Frame)):
                try:
                    cw = max(1, int(w.winfo_width() or 1))
                    ch = max(1, int(w.winfo_height() or 1))
                    w.event_generate("<Expose>", x=0, y=0, width=cw, height=ch)
                except Exception:
                    pass
        except Exception:
            pass

        try:
            children = w.winfo_children()
            if children:
                stack.extend(reversed(children))
        except Exception:
            pass


def default_ui_font_family():
    if sys.platform == "win32":
        return "Segoe UI"
    if sys.platform == "darwin":
        return "Helvetica"
    return "DejaVu Sans"


def _normalize_font_family(family=None):
    if not family:
        return default_ui_font_family()
    if sys.platform.startswith("linux") and family in ("Helvetica", "Segoe UI", "Arial"):
        return "DejaVu Sans"
    return family


def _get_ctk_vector_icon(kind, hex_color="#FFFFFF", size=16):
    """Vẽ icon vector sắc nét (4x supersampling LANCZOS) cho nút CustomTkinter trên Linux/macOS."""
    if not CTK_AVAILABLE:
        return None
    key = (kind, str(hex_color).upper(), int(size))
    cached = _ICON_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        from PIL import Image, ImageDraw
        c = str(hex_color or "#FFFFFF").lstrip("#")
        rgb = (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), 255) if len(c) == 6 else (255, 255, 255, 255)
        S = int(size) * 4
        img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        w = max(5, S // 10)

        if kind == "copy":
            # 2 tờ giấy chồng lên nhau (Copy)
            d.rounded_rectangle((S * 0.14, S * 0.10, S * 0.66, S * 0.68), radius=S * 0.08, outline=rgb, width=w)
            d.rounded_rectangle((S * 0.32, S * 0.28, S * 0.86, S * 0.90), radius=S * 0.08, fill=(0, 0, 0, 0), outline=rgb, width=w)
            # Xóa phần nét chồng bên trong tờ trước để nhìn tách lớp sạch sẽ
            inner_clear = (int(S * 0.32 + w * 0.6), int(S * 0.28 + w * 0.6), int(S * 0.86 - w * 0.6), int(S * 0.90 - w * 0.6))
            img.paste((0, 0, 0, 0), inner_clear)
            d.rounded_rectangle((S * 0.32, S * 0.28, S * 0.86, S * 0.90), radius=S * 0.08, outline=rgb, width=w)
        elif kind == "paste":
            # Bảng kẹp Clipboard (Paste)
            d.rounded_rectangle((S * 0.20, S * 0.20, S * 0.80, S * 0.90), radius=S * 0.09, outline=rgb, width=w)
            d.rounded_rectangle((S * 0.35, S * 0.09, S * 0.65, S * 0.27), radius=S * 0.06, fill=rgb)
            d.line((S * 0.34, S * 0.48, S * 0.66, S * 0.48), fill=rgb, width=max(4, w - 1))
            d.line((S * 0.34, S * 0.66, S * 0.60, S * 0.66), fill=rgb, width=max(4, w - 1))
        elif kind == "refresh":
            # Mũi tên xoay tròn (Refresh)
            pad = S * 0.16
            d.arc((pad, pad, S - pad, S - pad), start=35, end=315, fill=rgb, width=w + 1)
            # Đầu mũi tên tại góc ~315 độ (góc trên bên phải)
            ax, ay = S * 0.78, S * 0.24
            d.polygon([
                (ax + S * 0.07, ay + S * 0.14),
                (ax - S * 0.15, ay + S * 0.09),
                (ax + S * 0.03, ay - S * 0.12),
            ], fill=rgb)
        elif kind == "folder":
            # Thư mục / Danh sách máy đã lưu
            d.polygon([
                (S * 0.12, S * 0.24),
                (S * 0.40, S * 0.24),
                (S * 0.48, S * 0.34),
                (S * 0.88, S * 0.34),
                (S * 0.88, S * 0.82),
                (S * 0.12, S * 0.82),
            ], outline=rgb, width=w)
            d.line((S * 0.12, S * 0.42, S * 0.88, S * 0.42), fill=rgb, width=max(4, w - 1))
        elif kind == "lan":
            # Sóng / Mạng LAN (3 node kết nối)
            r = S * 0.09
            top = (S * 0.50, S * 0.22)
            bl = (S * 0.22, S * 0.76)
            br = (S * 0.78, S * 0.76)
            mid_y = S * 0.50
            d.line((top[0], top[1] + r, top[0], mid_y), fill=rgb, width=w)
            d.line((bl[0], mid_y, br[0], mid_y), fill=rgb, width=w)
            d.line((bl[0], mid_y, bl[0], bl[1] - r), fill=rgb, width=w)
            d.line((br[0], mid_y, br[0], br[1] - r), fill=rgb, width=w)
            for cx, cy in (top, bl, br):
                d.rounded_rectangle((cx - r * 1.3, cy - r, cx + r * 1.3, cy + r), radius=S * 0.04, fill=rgb)
        elif kind == "plus":
            d.line((S * 0.50, S * 0.20, S * 0.50, S * 0.80), fill=rgb, width=w + 2)
            d.line((S * 0.20, S * 0.50, S * 0.80, S * 0.50), fill=rgb, width=w + 2)
        elif kind == "close":
            d.line((S * 0.24, S * 0.24, S * 0.76, S * 0.76), fill=rgb, width=w + 1)
            d.line((S * 0.76, S * 0.24, S * 0.24, S * 0.76), fill=rgb, width=w + 1)
        else:
            return None

        resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.BICUBIC)
        out = img.resize((int(size), int(size)), resample)
        ctk_img = ctk.CTkImage(light_image=out, dark_image=out, size=(int(size), int(size)))
        _ICON_CACHE[key] = ctk_img
        return ctk_img
    except Exception:
        return None


def _extract_linux_button_icon(text, text_color="#FFFFFF"):
    """Trên Linux: tách ký tự emoji/ký hiệu đầu nút và đổi sang CTkImage vector sắc nét."""
    fallback_text = _safe_linux_button_text(text)
    if sys.platform == "win32" or not text or not isinstance(text, str):
        return fallback_text, None
    s = text.strip()
    if not s:
        return fallback_text, None
    solo_map = {
        "📋": ("copy", 16), "❐": ("copy", 16), "▣": ("copy", 16),
        "🔄": ("refresh", 16), "↻": ("refresh", 16),
        "➕": ("plus", 16), "+": ("plus", 16),
        "❌": ("close", 14), "✕": ("close", 14),
    }
    if s in solo_map:
        kind, sz = solo_map[s]
        ic = _get_ctk_vector_icon(kind, text_color, sz)
        if ic is not None:
            return "", ic

    first = s[0]
    rest = s[1:].lstrip()
    if not rest:
        return fallback_text, None

    kind = None
    if first in ("📋", "❐", "▣"):
        low = rest.lower()
        kind = "paste" if ("dán" in low or "paste" in low) else "copy"
    elif first in ("📁", "≡"):
        kind = "folder"
    elif first in ("📡", "⌂"):
        kind = "lan"
    elif first in ("🔄", "↻"):
        kind = "refresh"
    elif first in ("➕",):
        kind = "plus"
    elif first in ("❌", "✕"):
        kind = "close"

    if kind:
        ic = _get_ctk_vector_icon(kind, text_color, 16)
        if ic is not None:
            return " " + _safe_linux_button_text(rest).lstrip(), ic
    return fallback_text, None


def _is_light(color):
    try:
        c = str(color or "").lstrip("#")
        if len(c) != 6:
            return False
        r, g, b = int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
        return (0.299 * r + 0.587 * g + 0.114 * b) > 150
    except Exception:
        return False


def sync_ctk_appearance(color_or_app="#1E1E24"):
    """Đồng bộ chế độ sáng/tối của CustomTkinter theo bảng màu hiện tại và tắt auto-DPI thừa."""
    global _DPI_DEACTIVATED, _LINUX_SHAPES_VERIFIED
    if not CTK_AVAILABLE:
        return
    if not _DPI_DEACTIVATED:
        try:
            ctk.deactivate_automatic_dpi_awareness()
        except Exception:
            pass
        _DPI_DEACTIVATED = True
    if not _LINUX_SHAPES_VERIFIED and sys.platform.startswith("linux"):
        try:
            import tkinter.font as tkfont
            from customtkinter.windows.widgets.core_rendering import DrawEngine
            if tk._default_root is not None:
                _LINUX_SHAPES_VERIFIED = True
                f_test = tkfont.Font(family="CustomTkinter_shapes_font", size=-40)
                actual_fam = (f_test.actual("family") or "").lower().replace(" ", "").replace("_", "").replace("-", "")
                w_a = f_test.measure("A")
                w_i = f_test.measure("I")
                shapes_ok = ("customtkintershapesfont" in actual_fam) and (w_a > 0) and (w_i >= w_a * 0.8)
                if not shapes_ok:
                    DrawEngine.preferred_drawing_method = "circle_shapes"
        except Exception:
            try:
                from customtkinter.windows.widgets.core_rendering import DrawEngine
                DrawEngine.preferred_drawing_method = "circle_shapes"
            except Exception:
                pass
    col = color_or_app
    if not isinstance(col, str):
        col = getattr(color_or_app, "card_color", getattr(color_or_app, "bg_color", "#1E1E24"))
    try:
        ctk.set_appearance_mode("light" if _is_light(col) else "dark")
    except Exception:
        pass


def unwrap_focus_widget(w):
    """Nếu widget đang nhận focus là canvas/entry con của CTk widget, trả về widget CTk cha."""
    if w is None:
        return None
    return getattr(w, "_kb_owner", w)


if CTK_AVAILABLE:

    class CLabel(ctk.CTkLabel):
        """CTkLabel tương thích .config(fg=...) / .cget('fg') như tk.Label."""

        def __init__(self, master, **kw):
            if "fg" in kw:
                kw["text_color"] = kw.pop("fg")
            if "foreground" in kw:
                kw["text_color"] = kw.pop("foreground")
            kw.pop("bg", None)
            kw.pop("background", None)
            kw.pop("bd", None)
            kw.pop("relief", None)
            if "fg_color" not in kw:
                kw["fg_color"] = "transparent"
            if sys.platform != "win32":
                f_obj = kw.get("font")
                f_sz = 13
                try:
                    if hasattr(f_obj, "cget"):
                        f_sz = abs(int(f_obj.cget("size")))
                    elif isinstance(f_obj, (tuple, list)) and len(f_obj) >= 2:
                        f_sz = abs(int(f_obj[1]))
                except Exception:
                    pass
                kw.setdefault("pady", 2 if f_sz <= 12 else 5)
                if "height" in kw:
                    try:
                        kw["height"] = int(kw["height"]) + (3 if f_sz <= 12 else 6)
                    except Exception:
                        pass
            super().__init__(master, **kw)

        def configure(self, require_redraw=False, **kw):
            if "fg" in kw:
                kw["text_color"] = kw.pop("fg")
            if "foreground" in kw:
                kw["text_color"] = kw.pop("foreground")
            kw.pop("bg", None)
            kw.pop("background", None)
            kw.pop("bd", None)
            kw.pop("relief", None)
            super().configure(require_redraw=require_redraw, **kw)

        config = configure

        def cget(self, attribute_name):
            if attribute_name in ("fg", "foreground"):
                attribute_name = "text_color"
            return super().cget(attribute_name)

    class CFrame(ctk.CTkFrame):
        """CTkFrame tương thích .config(bg=..., highlightbackground=...) như tk.Frame."""

        def __init__(self, master, **kw):
            if "bg" in kw:
                kw["fg_color"] = kw.pop("bg")
            if "background" in kw:
                kw["fg_color"] = kw.pop("background")
            ht = kw.pop("highlightthickness", None)
            hb = kw.pop("highlightbackground", None)
            kw.pop("highlightcolor", None)
            kw.pop("bd", None)
            kw.pop("relief", None)
            if hb and "border_color" not in kw:
                kw["border_color"] = hb
            if ht and "border_width" not in kw:
                try:
                    if int(ht) > 0:
                        kw["border_width"] = int(ht)
                except Exception:
                    pass
            super().__init__(master, **kw)

        def configure(self, require_redraw=False, **kw):
            if "bg" in kw:
                kw["fg_color"] = kw.pop("bg")
            if "background" in kw:
                kw["fg_color"] = kw.pop("background")
            hb = kw.pop("highlightbackground", None)
            kw.pop("highlightthickness", None)
            kw.pop("highlightcolor", None)
            kw.pop("bd", None)
            kw.pop("relief", None)
            if hb is not None:
                kw["border_color"] = hb
            super().configure(require_redraw=require_redraw, **kw)

        config = configure

        def cget(self, attribute_name):
            if attribute_name in ("bg", "background"):
                attribute_name = "fg_color"
            return super().cget(attribute_name)

    class KbButton(ctk.CTkButton):
        """CTkButton nhận Tab/mũi tên, bấm bằng Enter/Space/.invoke(), viền focus & tương thích .config(bg=/fg=)."""

        def __init__(self, master, focus_border="#FFFFFF", **kw):
            self._map_legacy_kw(kw, is_init=True)
            self._kb_cmd = kw.get("command")
            self._focus_border = focus_border
            self._normal_bw = kw.get("border_width", 0)
            self._normal_bc = kw.get("border_color", None)
            if "text_color_disabled" not in kw:
                kw["text_color_disabled"] = "#9CA3AF"
            orig_text = kw.get("text", "")
            if "text" in kw:
                kw["text"] = _safe_linux_button_text(orig_text)
            had_auto_ic = False
            if "image" not in kw and "text" in kw:
                new_txt, auto_ic = _extract_linux_button_icon(orig_text, kw.get("text_color", "#FFFFFF"))
                if auto_ic is not None:
                    kw["text"] = new_txt
                    kw["image"] = auto_ic
                    had_auto_ic = True
                    if new_txt:
                        kw.setdefault("compound", "left")
            try:
                super().__init__(master, **kw)
            except Exception:
                if had_auto_ic:
                    kw.pop("image", None)
                    kw.pop("compound", None)
                    kw["text"] = _safe_linux_button_text(orig_text)
                    super().__init__(master, **kw)
                else:
                    raise
            try:
                self._canvas.configure(takefocus=1, highlightthickness=0)
                self._canvas._kb_owner = self
                if getattr(self, "_text_label", None) is not None:
                    self._text_label._kb_owner = self
                    if sys.platform != "win32":
                        self._text_label.configure(pady=4)
            except Exception:
                pass
            self._is_kb_focusable = True
            for seq in ("<Return>", "<KP_Enter>", "<space>"):
                self.bind(seq, self._kb_invoke)
                try:
                    self._canvas.bind(seq, self._kb_invoke)
                except Exception:
                    pass
            self.bind("<FocusIn>", self._on_focus_in)
            self.bind("<FocusOut>", self._on_focus_out)
            try:
                self._canvas.bind("<FocusIn>", self._on_focus_in)
                self._canvas.bind("<FocusOut>", self._on_focus_out)
            except Exception:
                pass

        @staticmethod
        def _map_legacy_kw(kw, is_init=False):
            if "bg" in kw:
                kw["fg_color"] = kw.pop("bg")
            if "background" in kw:
                kw["fg_color"] = kw.pop("background")
            if "fg" in kw:
                kw["text_color"] = kw.pop("fg")
            if "foreground" in kw:
                kw["text_color"] = kw.pop("foreground")
            if "activebackground" in kw:
                kw["hover_color"] = kw.pop("activebackground")
            for k in ("activeforeground", "relief", "bd", "padx", "pady", "highlightthickness", "highlightbackground"):
                kw.pop(k, None)

        def configure(self, require_redraw=False, **kw):
            self._map_legacy_kw(kw, is_init=False)
            if "text" in kw:
                kw["text"] = _safe_linux_button_text(kw["text"])
            if "command" in kw:
                self._kb_cmd = kw["command"]
            cursor_val = kw.pop("cursor", None)
            if cursor_val is not None:
                try:
                    tk.Frame.configure(self, cursor=cursor_val)
                    self._canvas.configure(cursor=cursor_val)
                except Exception:
                    pass
            if kw:
                super().configure(require_redraw=require_redraw, **kw)

        config = configure

        def cget(self, attribute_name):
            if attribute_name in ("bg", "background"):
                attribute_name = "fg_color"
            elif attribute_name in ("fg", "foreground"):
                attribute_name = "text_color"
            return super().cget(attribute_name)

        def focus_set(self):
            try:
                self._canvas.focus_set()
            except Exception:
                super().focus_set()

        focus = focus_set

        def invoke(self):
            return self._kb_invoke()

        def _kb_invoke(self, _event=None):
            if callable(self._kb_cmd) and str(self.cget("state")) != "disabled":
                self._kb_cmd()
            return "break"

        def _on_focus_in(self, _e=None):
            try:
                if str(self.cget("state")) == "disabled":
                    return
                super().configure(border_width=2, border_color=self._focus_border)
            except Exception:
                pass

        def _on_focus_out(self, _e=None):
            try:
                if self._normal_bw:
                    super().configure(border_width=self._normal_bw, border_color=self._normal_bc)
                else:
                    super().configure(border_width=0)
            except Exception:
                pass

    class CCheckBox(ctk.CTkCheckBox):
        """CTkCheckBox hiện đại hỗ trợ điều hướng phím Tab/Mũi tên và Space."""

        def __init__(self, master, focus_border="#00ADB5", **kw):
            self._focus_border = focus_border
            self._normal_bc = kw.get("border_color", "#6B7280")
            kw.setdefault("checkbox_width", 18)
            kw.setdefault("checkbox_height", 18)
            kw.setdefault("corner_radius", 5)
            kw.setdefault("border_width", 2)
            super().__init__(master, **kw)
            try:
                self._canvas.configure(takefocus=1, highlightthickness=0)
                self._canvas._kb_owner = self
                if getattr(self, "_text_label", None) is not None:
                    self._text_label._kb_owner = self
                    if sys.platform != "win32":
                        self._text_label.configure(pady=4)
            except Exception:
                pass
            self._is_kb_focusable = True
            for seq in ("<space>",):
                self.bind(seq, self._kb_toggle)
                try:
                    self._canvas.bind(seq, self._kb_toggle)
                except Exception:
                    pass
            try:
                self._canvas.bind("<FocusIn>", lambda _e: super(CCheckBox, self).configure(border_color=self._focus_border))
                self._canvas.bind("<FocusOut>", lambda _e: super(CCheckBox, self).configure(border_color=self._normal_bc))
            except Exception:
                pass

        def focus_set(self):
            try:
                self._canvas.focus_set()
            except Exception:
                super().focus_set()

        focus = focus_set

        def _kb_toggle(self, _e=None):
            if str(self.cget("state")) != "disabled":
                self.toggle()
            return "break"


class _SafeToolTip:
    """Tooltip nhỏ không phụ thuộc widget.bbox (không có trên CTkButton)."""

    def __init__(self, widget, text):
        self.widget = widget
        self.text = text
        self.tw = None
        widget.bind("<Enter>", self._enter)
        widget.bind("<Leave>", self._close)
        widget.bind("<ButtonPress>", self._close)

    def _enter(self, _e=None):
        self._close()
        try:
            x = self.widget.winfo_rootx() + 20
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
            self.tw = tk.Toplevel(self.widget)
            self.tw.wm_overrideredirect(True)
            self.tw.wm_geometry("+%d+%d" % (x, y))
            tk.Label(self.tw, text=self.text, background="#ffffe0", foreground="#111111", relief="solid",
                     borderwidth=1, padx=5, pady=2,
                     font=(default_ui_font_family(), 9)).pack()
        except Exception:
            self.tw = None

    def _close(self, _e=None):
        if self.tw is not None:
            try:
                self.tw.destroy()
            except Exception:
                pass
            self.tw = None


def ctk_font(size=13, weight="normal", slant="roman", family=None):
    fam = _normalize_font_family(family)
    if CTK_AVAILABLE:
        return ctk.CTkFont(family=fam, size=size, weight=weight, slant=slant)
    style = []
    if weight == "bold":
        style.append("bold")
    if slant == "italic":
        style.append("italic")
    return (fam, max(8, int(size * 0.75)), *style) if style else (fam, max(8, int(size * 0.75)))


def _resolve_ctk_theme(app, widget=None):
    from gui.themes import resolve_theme_owner_palette
    return resolve_theme_owner_palette(app if app is not None else widget)


def _resolve_solid_parent_bg(widget, fallback="#131129"):
    cur = widget
    visited = 0
    while cur is not None and visited < 10:
        visited += 1
        for attr in ("fg_color", "bg", "background"):
            try:
                val = cur.cget(attr)
                if isinstance(val, (tuple, list)) and val:
                    val = val[-1]
                if isinstance(val, str) and val.startswith("#") and len(val) == 7:
                    return val
            except Exception:
                pass
        cur = getattr(cur, "master", None)
    return fallback


def make_ctk_card(parent, app=None, fg_color=None, corner_radius=14, border_width=0, border_color=None, **kw):
    """Tạo khung card bo góc CustomTkinter (tự động rơi về tk.Frame nếu thiếu CTk)."""
    tname, _pal, owner = _resolve_ctk_theme(app, parent)
    is_auto_card = (fg_color is None)
    col = fg_color if fg_color is not None else getattr(owner, "card_color", getattr(owner, "bg_color", "#2A2A35"))
    if is_auto_card and col != "transparent" and border_width == 0 and border_color is None:
        if tname == "neon":
            col = "#131129"
            border_width = 2
            border_color = "#00EEFF"
        elif tname == "space":
            col = "#0F0B29"
            border_width = 2
            border_color = "#8B5CF6"
        elif tname == "cyber":
            col = "#050B2E"
            border_width = 2
            border_color = "#D946EF"
        elif tname == "mocha":
            col = "#181825"
            border_width = 1
            border_color = "#45475A"
        elif tname == "purple":
            border_width = 1
            border_color = _pal["divider_color"]
    if not CTK_AVAILABLE:
        tk_bg = getattr(owner, "bg_color", "#1E1E24") if col == "transparent" else col
        tk_kw = {"bg": tk_bg, "bd": 0, "relief": tk.FLAT}
        if border_width and border_color:
            tk_kw["highlightthickness"] = border_width
            tk_kw["highlightbackground"] = border_color
        if "height" in kw:
            tk_kw["height"] = kw["height"]
        if "width" in kw:
            tk_kw["width"] = kw["width"]
        return tk.Frame(parent, **tk_kw)
    if col != "transparent":
        sync_ctk_appearance(col)
    c_kw = {"fg_color": col, "corner_radius": corner_radius, "border_width": border_width}
    if border_color is not None:
        c_kw["border_color"] = border_color
    c_kw.update(kw)
    return CFrame(parent, **c_kw)


def make_ctk_label(parent, text="", app=None, fg=None, bg_fallback=None, font_size=13,
                   bold=False, italic=False, **kw):
    """Tạo nhãn chữ sắc nét CustomTkinter (tự động rơi về tk.Label nếu thiếu CTk)."""
    _tname, _pal, owner = _resolve_ctk_theme(app, parent)
    col = fg if fg is not None else getattr(owner, "text_white", "#FFFFFF")
    fnt = ctk_font(font_size, "bold" if bold else "normal", "italic" if italic else "roman")
    if not CTK_AVAILABLE:
        bg_c = bg_fallback or getattr(owner, "card_color", getattr(owner, "bg_color", "#1E1E24"))
        tk_kw = {"text": text, "font": fnt, "fg": col, "bg": bg_c}
        for k in ("wraplength", "justify", "anchor", "textvariable", "cursor"):
            if k in kw:
                tk_kw[k] = kw[k]
        return tk.Label(parent, **tk_kw)
    return CLabel(parent, text=text, font=fnt, text_color=col, **kw)


def center_toplevel_96dpi(dialog, parent, base_w, min_base_h):
    """Đặt kích thước & căn giữa dialog theo đơn vị chuẩn 96-DPI (tránh nhân đôi DPI với _scaled_toplevel_geometry)."""
    try:
        dialog.update_idletasks()
        scale = max(1.0, float(dialog.winfo_fpixels("1i")) / 96.0)
        req_base_h = int(round(dialog.winfo_reqheight() / scale)) + 6
    except Exception:
        req_base_h = min_base_h
    h = max(int(min_base_h), req_base_h)
    w = int(base_w)
    if parent is not None:
        try:
            px = parent.winfo_x() + (parent.winfo_width() - w) // 2
            py = parent.winfo_y() + (parent.winfo_height() - h) // 2
            dialog.geometry(f"{w}x{h}+{px}+{py}")
            return
        except Exception:
            pass
    dialog.geometry(f"{w}x{h}")


def make_ctk_button(parent, text, command=None, app=None, fg=None, hover=None, text_color=None,
                    width=0, height=34, corner_radius=10, font_size=13, bold=True, gradient_stops=None, **kw):
    """Tạo nút bo tròn CustomTkinter (hỗ trợ tự động chuyển sắc Neon & pastel Mocha cho mọi dialog)."""
    tname, _pal, owner = _resolve_ctk_theme(app, parent)
    card_col = getattr(owner, "card_color", getattr(owner, "bg_color", "#1E1E24"))
    canc_bg_ref = getattr(owner, "btn_cancel_bg", "#3A3A4A")
    focus_border = "#0F172A" if _is_light(card_col) else "#FFFFFF"
    fnt = ctk_font(font_size, "bold" if bold else "normal")

    if CTK_AVAILABLE and (
        gradient_stops is not None
        or (tname in ("neon", "space", "cyber", "purple") and (fg is None or fg == getattr(owner, "btn_color", None)))
    ):
        if gradient_stops is not None:
            stops = gradient_stops
        elif tname == "purple":
            stops = _PURPLE_BUTTON_STOPS
        elif tname == "space":
            stops = ("#38BDF8", "#4F46E5", "#A855F7")
        elif tname == "cyber":
            stops = ("#B8F814", "#8CE60A", "#56C800")
        else:
            stops = ("#12FE78", "#09F9BD", "#00F2FE")
        t_col = text_color or ("#071A00" if stops[0] in ("#B8F814", "#9FEF00") else ("#051B1E" if stops[0] in ("#12FE78", "#0CFE74") else "#FFFFFF"))
        p_bg = _resolve_solid_parent_bg(parent, "#050B2E" if tname == "cyber" else ("#0F0B29" if tname == "space" else "#131129"))
        return GradientPillButton(
            parent, text=text, command=command, stops=stops, text_color=t_col,
            parent_bg=p_bg, width=width, height=height, corner_radius=corner_radius,
            font=fnt, focus_border=focus_border,
        )

    if tname == "neon":
        if fg == canc_bg_ref:
            fg = "#28184A"
            hover = "#3D2470"
            text_color = "#FFFFFF"
            kw.setdefault("border_width", 1)
            kw.setdefault("border_color", "#9D4EDD")
        elif fg in ("#E05252", "#D9534F"):
            fg = "#59123B"
            hover = "#7A1851"
            text_color = "#FFFFFF"
            kw.setdefault("border_width", 1)
            kw.setdefault("border_color", "#FF3D94")
    elif tname == "space":
        if fg == canc_bg_ref:
            fg = "#1B143B"
            hover = "#2B205C"
            text_color = "#F3E8FF"
            kw.setdefault("border_width", 1)
            kw.setdefault("border_color", "#818CF8")
        elif fg in ("#E05252", "#D9534F"):
            fg = "#4A1038"
            hover = "#691750"
            text_color = "#FFFFFF"
            kw.setdefault("border_width", 1)
            kw.setdefault("border_color", "#EC4899")
    elif tname == "cyber":
        if fg == canc_bg_ref:
            fg = "#220C57"
            hover = "#351382"
            text_color = "#FFFFFF"
            kw.setdefault("border_width", 1)
            kw.setdefault("border_color", "#C084FC")
        elif fg in ("#E05252", "#D9534F"):
            fg = "#520D3A"
            hover = "#751254"
            text_color = "#FFFFFF"
            kw.setdefault("border_width", 1)
            kw.setdefault("border_color", "#FB7185")
    elif tname == "mocha":
        if fg is None or fg == getattr(owner, "btn_color", None):
            fg = "#A6E3A1"
            hover = "#8BD885"
            text_color = "#11111B"
        elif fg == canc_bg_ref:
            fg = "#3B3D52"
            hover = "#4E516B"
            text_color = "#CDD6F4"
            kw.setdefault("border_width", 1)
            kw.setdefault("border_color", "#585B70")
        elif fg in ("#E05252", "#D9534F"):
            fg = "#F38BA8"
            hover = "#EB6F92"
            text_color = "#11111B"

    accent = fg or getattr(owner, "btn_color", "#00ADB5")
    accent_h = hover or (getattr(owner, "btn_hover", "#008B90") if fg is None else accent)
    if text_color is None:
        text_color = "#FFFFFF" if not _is_light(accent) else "#11111B"
    if not CTK_AVAILABLE:
        return tk.Button(
            parent, text=_safe_linux_button_text(text), command=command,
            font=fnt,
            fg=text_color, bg=accent, activebackground=accent_h, activeforeground=text_color,
            relief=tk.FLAT, bd=0, padx=12, pady=5, cursor="hand2",
        )
    sync_ctk_appearance(card_col)
    return KbButton(
        parent, text=text, command=command, width=width, height=height,
        corner_radius=corner_radius, fg_color=accent, hover_color=accent_h,
        text_color=text_color, font=fnt, focus_border=focus_border, **kw,
    )


def make_ctk_entry(parent, app=None, textvariable=None, width=0, height=36, show=None,
                   font_size=13, corner_radius=10, border_color=None, focus_color=None, fg_color=None):
    """Tạo ô nhập bo góc CustomTkinter. Trả về (outer_widget, inner_tk_entry) để tương thích 100%."""
    tname, _pal, owner = _resolve_ctk_theme(app, parent)
    if tname == "neon":
        ent_bg = fg_color or "#080B1A"
        div_col = border_color or "#7B2CBF"
        accent = focus_color or "#00F0FF"
    elif tname == "space":
        ent_bg = fg_color or "#050716"
        div_col = border_color or "#4C1D95"
        accent = focus_color or "#60A5FA"
    elif tname == "cyber":
        ent_bg = fg_color or "#03071F"
        div_col = border_color or "#6D28D9"
        accent = focus_color or "#9FEF00"
    elif tname == "mocha":
        ent_bg = fg_color or "#2A293B"
        div_col = border_color or "#45475A"
        accent = focus_color or "#89DCEB"
    else:
        ent_bg = fg_color or getattr(owner, "entry_bg", "#15151B")
        div_col = border_color or getattr(owner, "divider_color", ent_bg)
        accent = focus_color or getattr(owner, "btn_color", "#00ADB5")
    ent_fg = getattr(owner, "entry_fg", "#FFFFFF")
    if not CTK_AVAILABLE:
        kw_tk = {"font": ctk_font(font_size), "fg": ent_fg, "bg": ent_bg,
                 "relief": tk.FLAT, "bd": 3, "insertbackground": ent_fg}
        if textvariable is not None:
            kw_tk["textvariable"] = textvariable
        if show:
            kw_tk["show"] = show
        if width:
            kw_tk["width"] = max(8, int(width // 8))
        e_tk = tk.Entry(parent, **kw_tk)
        return e_tk, e_tk

    sync_ctk_appearance(owner or ent_bg)
    kw = {
        "height": height,
        "corner_radius": corner_radius,
        "border_width": 2,
        "border_color": div_col,
        "fg_color": ent_bg,
        "text_color": ent_fg,
        "font": ctk_font(font_size),
    }
    if width:
        kw["width"] = width
    if textvariable is not None:
        kw["textvariable"] = textvariable
    if show is not None:
        kw["show"] = show
    outer = ctk.CTkEntry(parent, **kw)
    inner = outer._entry
    inner._ctk_box = outer

    # LƯU Ý: KHÔNG ghi đè inner.configure — CTkEntry._draw()/configure() tự gọi _entry.configure(),
    # hook ngược sang outer.configure() sẽ tạo vòng đệ quy ~500 lần vẽ lại mỗi lần hiển thị (gây lag).
    border_state = {"cur": div_col}

    def _set_border(col):
        if border_state["cur"] == col:
            return
        border_state["cur"] = col
        try:
            if outer.winfo_exists():
                outer.configure(border_color=col)
        except Exception:
            pass

    inner.bind("<FocusIn>", lambda _e: _set_border(accent), add="+")
    inner.bind("<FocusOut>", lambda _e: _set_border(div_col), add="+")
    return outer, inner


def make_ctk_checkbox(parent, text, variable=None, command=None, app=None, font_size=12):
    """Tạo checkbox bo góc hiện đại CustomTkinter."""
    tname, _pal, owner = _resolve_ctk_theme(app, parent)
    accent = "#00F0FF" if tname == "neon" else ("#8B5CF6" if tname == "space" else ("#9FEF00" if tname == "cyber" else ("#A6E3A1" if tname == "mocha" else getattr(owner, "btn_color", "#00ADB5"))))
    accent_h = "#42F0FF" if tname == "neon" else ("#A78BFA" if tname == "space" else ("#B8F814" if tname == "cyber" else ("#8BD885" if tname == "mocha" else getattr(owner, "btn_hover", "#008B90"))))
    txt_col = getattr(owner, "text_white", "#FFFFFF")
    bg_col = getattr(owner, "card_color", getattr(owner, "bg_color", "#1E1E24"))
    if not CTK_AVAILABLE:
        return tk.Checkbutton(
            parent, text=text, variable=variable, command=command,
            font=ctk_font(font_size), fg=txt_col, bg=bg_col,
            activebackground=bg_col, activeforeground=txt_col,
            selectcolor=bg_col, bd=0, highlightthickness=0, cursor="hand2",
        )
    sync_ctk_appearance(bg_col)
    return CCheckBox(
        parent, text=text, variable=variable, command=command,
        font=ctk_font(font_size), text_color=txt_col,
        fg_color=accent, hover_color=accent_h,
        border_color="#7B2CBF" if tname == "neon" else ("#4F46E5" if tname == "space" else ("#A855F7" if tname == "cyber" else getattr(owner, "text_gray", "#6B7280"))),
        checkmark_color="#11111B" if _is_light(accent) else "#FFFFFF",
        focus_border=accent,
    )


def _make_top_banner_header(card_frame, text, banner_bg, text_col, font_obj, height=42, corner_radius=14, floral=False):
    """Dải tiêu đề phủ kín đầu card (bo 2 góc trên, phẳng cạnh dưới) theo phong cách Mocha."""
    banner = CFrame(card_frame, fg_color=banner_bg, corner_radius=corner_radius, height=height, border_width=0)
    banner.pack(fill=tk.X, padx=2, pady=(2, 6))
    banner.pack_propagate(False)
    flat_bottom = CFrame(banner, fg_color=banner_bg, corner_radius=0, height=max(12, corner_radius), border_width=0)
    flat_bottom.place(relx=0.0, rely=1.0, anchor="sw", relwidth=1.0)
    lbl = CLabel(banner, text=text, font=font_obj, text_color=text_col, fg_color=banner_bg)
    lbl.pack(expand=True, fill=tk.BOTH, padx=36 if floral else 8)
    lbl.lift()
    if floral:
        # Draw petals as shapes, avoiding Linux's native colour-emoji fonts.
        scale = ctk.ScalingTracker.get_widget_scaling(banner)
        size = int(round(24 * scale))
        flower = tk.Canvas(banner, width=size, height=size, bg=banner_bg,
                           bd=0, highlightthickness=0, takefocus=0)
        flower.place(x=int(round(10 * scale)), rely=0.5, anchor="w")
        for x, y in ((12, 5), (19, 10), (16, 18), (7, 18), (4, 10)):
            flower.create_oval((x - 4) * scale, (y - 4) * scale,
                               (x + 4) * scale, (y + 4) * scale,
                               fill="#CDA4E0", outline="")
        flower.create_oval(9 * scale, 9 * scale, 15 * scale, 15 * scale,
                           fill="#FFF0C4", outline="")
    return banner


def make_ctk_dialog_header(card_frame, text, app=None, variant="peach", font_size=15, pady=(14, 6), padx=16):
    """Tiêu đề hộp thoại đồng bộ giao diện: dải màu Pastel phủ đầu thẻ cho Mocha, chữ Neon rực rỡ cho Neon."""
    tname, _pal, owner = _resolve_ctk_theme(app, card_frame)
    if CTK_AVAILABLE and tname == "purple":
        banner_map = {
            "peach": "#E8D4EE", "sky": "#DCEAF0", "mauve": "#DFC6EC",
            "danger": "#F3D8E2", "green": "#DCECE5",
        }
        return _make_top_banner_header(
            card_frame, text, banner_map.get(variant, "#DFC6EC"), _pal["text_white"],
            ctk_font(font_size, "bold"), height=40, corner_radius=13, floral=True,
        )
    if CTK_AVAILABLE and tname == "mocha":
        banner_map = {
            "peach": "#FAB387",
            "sky": "#89DCEB",
            "mauve": "#CBA6F7",
            "danger": "#F38BA8",
            "green": "#A6E3A1",
        }
        b_col = banner_map.get(variant, "#FAB387")
        return _make_top_banner_header(card_frame, text, b_col, "#11111B", ctk_font(font_size, "bold"), height=40, corner_radius=13)
    if tname == "neon":
        neon_map = {
            "peach": "#FF4D99",
            "sky": "#00F0FF",
            "mauve": "#D946EF",
            "danger": "#FF3D71",
            "green": "#39FF6A",
        }
        fg_col = neon_map.get(variant, "#00F0FF")
    elif tname == "space":
        space_map = {
            "peach": "#C084FC",
            "sky": "#60A5FA",
            "mauve": "#D8B4FE",
            "danger": "#F472B6",
            "green": "#67E8F9",
        }
        fg_col = space_map.get(variant, "#D8B4FE")
    elif tname == "cyber":
        cyber_map = {
            "peach": "#E291FA",
            "sky": "#A5B4FC",
            "mauve": "#FFFFFF",
            "danger": "#FB7185",
            "green": "#9FEF00",
        }
        fg_col = cyber_map.get(variant, "#FFFFFF")
    else:
        fg_col = "#E05252" if variant == "danger" else getattr(owner, "btn_color", "#00ADB5")
    lbl = make_ctk_label(card_frame, text=text, app=owner, fg=fg_col, font_size=font_size, bold=True)
    lbl.pack(pady=pady, padx=padx)
    return lbl


def build_main_window_ctk(self, E, app_font, menu_ready=True):
    """Dựng header + 2 card + status bar bằng CustomTkinter. Trả về True nếu thành công."""
    if not CTK_AVAILABLE:
        return False

    sync_ctk_appearance(self)
    app_font = _normalize_font_family(app_font)
    F = lambda size, weight="normal", slant="roman": ctk.CTkFont(family=app_font, size=size, weight=weight, slant=slant)

    theme_name = getattr(self, "_last_applied_theme", "")
    is_neon = (theme_name == "neon")
    is_space = (theme_name == "space")
    is_cyber = (theme_name == "cyber")
    is_mocha = (theme_name == "mocha")
    is_purple = (theme_name == "purple")

    card = self.card_color
    div_col = getattr(self, "divider_color", "#3A3A4A")
    accent, accent_h = self.btn_color, self.btn_hover
    txt, txt_gray = self.text_white, self.text_gray
    ent_bg = self.entry_bg
    focus_border = "#0F172A" if _is_light(card) else "#FFFFFF"
    purple, purple_h = "#5B2C8E", "#7B3FA8"

    def btn(parent, text, command, fg=None, hover=None, text_color=None, width=0, height=34, font=None, **kw):
        use_fg = fg or accent
        use_hover = hover or (accent_h if use_fg == accent else use_fg)
        if is_purple and fg == purple:
            use_fg, use_hover, text_color = "#E7D8EF", "#DAC3E6", txt
            kw.setdefault("border_width", 1)
            kw.setdefault("border_color", div_col)
        elif is_purple and fg == "#007ACC":
            use_fg, use_hover = "#456D7F", "#355A6A"
        if text_color is None:
            text_color = "#11111B" if _is_light(use_fg) else "#FFFFFF"
        if is_purple and (fg is None or fg == accent):
            return GradientPillButton(
                parent, text=text, command=command, stops=_PURPLE_BUTTON_STOPS,
                text_color=text_color, parent_bg=_resolve_solid_parent_bg(parent, card),
                width=width, height=height, corner_radius=10,
                font=font or F(13, "bold"), focus_border=focus_border,
            )
        return KbButton(
            parent, text=text, command=command, width=width, height=height,
            corner_radius=10, fg_color=use_fg, hover_color=use_hover,
            text_color=text_color, font=font or F(13, "bold"), focus_border=focus_border, **kw)

    # ---- Header ----
    hdr_col = "#00F0FF" if is_neon else ("#D8B4FE" if is_space else ("#FFFFFF" if is_cyber else ("#CBA6F7" if is_mocha else accent)))
    sub_col = "#FF5593" if is_neon else ("#818CF8" if is_space else ("#9FEF00" if is_cyber else ("#F5B895" if is_mocha else txt_gray)))
    header = CLabel(self, text=_("P2P REMOTE DESKTOP"), font=F(24, "bold"), text_color=hdr_col)
    header.pack(pady=(14, 0))
    subheader = CLabel(self, text=_("Điều khiển trực tuyến máy tính bằng HWID"),
                       font=F(12, slant="italic"), text_color=sub_col)
    subheader.pack(pady=(0, 10))

    # ---- Status bar (pack trước để luôn nằm dưới cùng) ----
    status_bg = "#050B18" if is_neon else ("#040511" if is_space else ("#090221" if is_cyber else ("#14141F" if is_mocha else ent_bg)))
    status_bar = CFrame(self, fg_color=status_bg, corner_radius=0, height=28)
    status_bar.pack(side=tk.BOTTOM, fill=tk.X)
    self.lbl_status = CLabel(status_bar, textvariable=self.status_var, font=F(11, slant="italic"),
                             text_color=txt_gray if is_purple else "#8A8A9A", anchor="w")
    self.lbl_status.pack(fill=tk.X, padx=14, pady=3)

    # ---- Container 2 card ----
    container = CFrame(self, fg_color="transparent", corner_radius=0)
    self._main_container = container
    container.pack(fill=tk.BOTH, expand=True, padx=18, pady=(0, 12))
    container.grid_columnconfigure(0, weight=1, uniform="cards")
    container.grid_columnconfigure(1, weight=1, uniform="cards")
    container.grid_rowconfigure(0, weight=1)

    if is_neon:
        left_card_bg = "#151026"
        right_card_bg = "#0B152B"
        left_halo = CFrame(container, fg_color="#3B1033", corner_radius=12, border_width=1, border_color="#8A1E5E")
        right_halo = CFrame(container, fg_color="#072C42", corner_radius=12, border_width=1, border_color="#0A6E8A")
        left_halo.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        right_halo.grid(row=0, column=1, sticky="nsew", padx=(7, 0))
        left = CFrame(left_halo, fg_color=left_card_bg, corner_radius=10, border_width=2, border_color="#FF3D94")
        right = CFrame(right_halo, fg_color=right_card_bg, corner_radius=10, border_width=2, border_color="#00EEFF")
        left.pack(fill=tk.BOTH, expand=True, padx=3, pady=3)
        right.pack(fill=tk.BOTH, expand=True, padx=3, pady=3)
    elif is_space:
        left_card_bg = "#100B29"
        right_card_bg = "#080E2B"
        left_halo = CFrame(container, fg_color="#261047", corner_radius=12, border_width=1, border_color="#7E22CE")
        right_halo = CFrame(container, fg_color="#0D1D52", corner_radius=12, border_width=1, border_color="#2563EB")
        left_halo.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        right_halo.grid(row=0, column=1, sticky="nsew", padx=(7, 0))
        left = CFrame(left_halo, fg_color=left_card_bg, corner_radius=10, border_width=2, border_color="#B845FF")
        right = CFrame(right_halo, fg_color=right_card_bg, corner_radius=10, border_width=2, border_color="#4F8BFF")
        left.pack(fill=tk.BOTH, expand=True, padx=3, pady=3)
        right.pack(fill=tk.BOTH, expand=True, padx=3, pady=3)
    elif is_cyber:
        left_card_bg = "#06092B"
        right_card_bg = "#030826"
        left_halo = CFrame(container, fg_color="#3B078A", corner_radius=12, border_width=1, border_color="#9333EA")
        right_halo = CFrame(container, fg_color="#1D0B5E", corner_radius=12, border_width=1, border_color="#6366F1")
        left_halo.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        right_halo.grid(row=0, column=1, sticky="nsew", padx=(7, 0))
        left = CFrame(left_halo, fg_color=left_card_bg, corner_radius=10, border_width=2, border_color="#E291FA")
        right = CFrame(right_halo, fg_color=right_card_bg, corner_radius=10, border_width=2, border_color="#A5B4FC")
        left.pack(fill=tk.BOTH, expand=True, padx=3, pady=3)
        right.pack(fill=tk.BOTH, expand=True, padx=3, pady=3)
    else:
        left_card_bg = card
        right_card_bg = card
        card_border = "#45475A" if is_mocha else div_col
        left = CFrame(container, fg_color=card, corner_radius=16, border_width=1, border_color=card_border)
        right = CFrame(container, fg_color=card, corner_radius=16, border_width=1, border_color=card_border)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        right.grid(row=0, column=1, sticky="nsew", padx=(7, 0))
    self._left_panel, self._right_panel = left, right

    def caption(parent, text):
        if is_neon:
            cap_col = "#A9A2C6" if parent is left else "#95B0CF"
        elif is_space:
            cap_col = "#B3A8D9" if parent is left else "#9EB2E2"
        elif is_cyber:
            cap_col = "#DDD6FE" if parent is left else "#C7D2FE"
        else:
            cap_col = txt_gray
        CLabel(parent, text=text, font=F(12), text_color=cap_col,
               anchor="w", height=22).pack(anchor=tk.W, padx=18, pady=(4, 0))

    def value_row(parent, row_border=None, row_bw=1, row_bg=None):
        row = CFrame(parent, fg_color=row_bg or ent_bg, corner_radius=10, height=40,
                     border_width=row_bw, border_color=row_border or div_col)
        row.pack(fill=tk.X, padx=18, pady=(2, 4))
        row.pack_propagate(False)
        return row

    def small_btn(row, text, cmd, tip, fg=None, hover=None, text_color=None):
        b = btn(row, text, cmd, fg=fg, hover=hover, text_color=text_color, width=36, height=30, font=F(14, "bold"))
        b.pack(side=tk.RIGHT, padx=(0, 5), pady=5)
        _SafeToolTip(b, tip)
        return b

    # ======== LEFT: CHO PHÉP ĐIỀU KHIỂN ========
    if is_purple:
        _make_top_banner_header(left, _("CHO PHÉP ĐIỀU KHIỂN"), "#E5D0EF", txt, F(15, "bold"), height=42, corner_radius=14, floral=True)
    elif is_mocha:
        _make_top_banner_header(left, _("CHO PHÉP ĐIỀU KHIỂN"), "#FAB387", "#11111B", F(15, "bold"), height=42, corner_radius=14)
    elif is_neon:
        CLabel(left, text=_("CHO PHÉP ĐIỀU KHIỂN"), font=F(15, "bold"), text_color="#FF4D99",
               height=32, pady=6).pack(padx=16, pady=(10, 3))
    elif is_space:
        CLabel(left, text=_("CHO PHÉP ĐIỀU KHIỂN"), font=F(15, "bold"), text_color="#C084FC",
               height=32, pady=6).pack(padx=16, pady=(10, 3))
    elif is_cyber:
        CLabel(left, text=_("CHO PHÉP ĐIỀU KHIỂN"), font=F(15, "bold"), text_color="#E291FA",
               height=32, pady=6).pack(padx=16, pady=(10, 3))
    else:
        CLabel(left, text=_("CHO PHÉP ĐIỀU KHIỂN"), font=F(15, "bold"), text_color=accent,
               height=32, pady=6).pack(padx=16, pady=(14, 4))

    caption(left, _("Mã ID của bạn:"))
    if is_neon:
        id_row = value_row(left, row_border="#00E5FF", row_bw=2, row_bg="#061226")
        copy_id_btn = small_btn(id_row, E("📋"), lambda: self.copy_to_clipboard(self.my_id_formatted), _("Sao chép"),
                                fg="#00E5FF", hover="#42F0FF", text_color="#061826")
    elif is_space:
        id_row = value_row(left, row_border="#6366F1", row_bw=2, row_bg="#06081B")
        copy_id_btn = small_btn(id_row, E("📋"), lambda: self.copy_to_clipboard(self.my_id_formatted), _("Sao chép"),
                                fg="#4F46E5", hover="#6366F1", text_color="#FFFFFF")
    elif is_cyber:
        id_row = value_row(left, row_border="#A855F7", row_bw=2, row_bg="#03061D")
        copy_id_btn = small_btn(id_row, E("📋"), lambda: self.copy_to_clipboard(self.my_id_formatted), _("Sao chép"),
                                fg="#7E12EB", hover="#9832FF", text_color="#FFFFFF")
    elif is_mocha:
        id_row = value_row(left, row_border="#45475A", row_bw=1, row_bg="#2A293B")
        copy_id_btn = small_btn(id_row, E("📋"), lambda: self.copy_to_clipboard(self.my_id_formatted), _("Sao chép"),
                                fg="#3E4055", hover="#525570", text_color="#94B2FF")
    else:
        id_row = value_row(left)
        copy_id_btn = small_btn(id_row, E("📋"), lambda: self.copy_to_clipboard(self.my_id_formatted), _("Sao chép"))
    self._id_frame = id_row
    self.my_id_label = CLabel(id_row, text=self.my_id_formatted, font=F(20, "bold"), text_color=txt)
    self.my_id_label.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(12, 0))

    caption(left, _("Mật khẩu kết nối:"))
    if is_neon:
        pass_row = value_row(left, row_border="#242952", row_bw=1, row_bg="#061226")
        copy_pass_btn = small_btn(pass_row, E("📋"), lambda: self.copy_to_clipboard(self.my_password), _("Sao chép"),
                                  fg="#FF4D8D", hover="#FF75A8", text_color="#FFFFFF")
        refresh_btn = small_btn(pass_row, "↻", self.refresh_password, _("Đổi mật khẩu"),
                                fg="#00D4FF", hover="#3CE0FF", text_color="#FFFFFF")
    elif is_space:
        pass_row = value_row(left, row_border="#2A2059", row_bw=1, row_bg="#06081B")
        copy_pass_btn = small_btn(pass_row, E("📋"), lambda: self.copy_to_clipboard(self.my_password), _("Sao chép"),
                                  fg="#9333EA", hover="#A855F7", text_color="#FFFFFF")
        refresh_btn = small_btn(pass_row, "↻", self.refresh_password, _("Đổi mật khẩu"),
                                fg="#2563EB", hover="#3B82F6", text_color="#FFFFFF")
    elif is_cyber:
        pass_row = value_row(left, row_border="#4C1D95", row_bw=1, row_bg="#03061D")
        copy_pass_btn = small_btn(pass_row, E("📋"), lambda: self.copy_to_clipboard(self.my_password), _("Sao chép"),
                                  fg="#8CE60A", hover="#A8F52C", text_color="#071A00")
        refresh_btn = small_btn(pass_row, "↻", self.refresh_password, _("Đổi mật khẩu"),
                                fg="#5B0ECA", hover="#7E12EB", text_color="#FFFFFF")
    elif is_mocha:
        pass_row = value_row(left, row_border="#45475A", row_bw=1, row_bg="#2A293B")
        copy_pass_btn = small_btn(pass_row, E("📋"), lambda: self.copy_to_clipboard(self.my_password), _("Sao chép"),
                                  fg="#3E4055", hover="#525570", text_color="#94B2FF")
        refresh_btn = small_btn(pass_row, "↻", self.refresh_password, _("Đổi mật khẩu"),
                                fg="#3E4055", hover="#525570", text_color="#94B2FF")
    else:
        pass_row = value_row(left)
        copy_pass_btn = small_btn(pass_row, E("📋"), lambda: self.copy_to_clipboard(self.my_password), _("Sao chép"))
        refresh_btn = small_btn(pass_row, "↻", self.refresh_password, _("Đổi mật khẩu"))
    self._pass_frame = pass_row
    self.my_pass_label = CLabel(pass_row, text=self.my_password, font=F(20, "bold"), text_color=txt)
    self.my_pass_label.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(12, 0))

    if is_neon:
        saved_list_btn = btn(left, E(_("📁 Danh sách máy tính đã lưu")), self.show_saved_computers_dialog,
                             fg="#371566", hover="#4D1E8C", text_color="#FFFFFF", height=34,
                             border_width=2, border_color="#9D4EDD")
        saved_list_btn.pack(side=tk.BOTTOM, padx=18, fill=tk.X, pady=(0, 10))
        copy_all_btn = GradientPillButton(
            left, text=E(_("📋 Sao chép cả ID & Mật khẩu")), command=self.copy_id_and_password,
            stops=("#0FE8FF", "#8E5AE8", "#F218E5"), text_color="#FFFFFF",
            parent_bg=left_card_bg, height=34, corner_radius=12, font=F(13, "bold"), focus_border="#FFFFFF",
        )
        copy_all_btn.pack(side=tk.TOP, padx=18, fill=tk.X, pady=(4, 0))
    elif is_space:
        saved_list_btn = btn(left, E(_("📁 Danh sách máy tính đã lưu")), self.show_saved_computers_dialog,
                             fg="#1B0F3B", hover="#2B195C", text_color="#F3E8FF", height=34,
                             border_width=2, border_color="#A855F7")
        saved_list_btn.pack(side=tk.BOTTOM, padx=18, fill=tk.X, pady=(0, 10))
        copy_all_btn = GradientPillButton(
            left, text=E(_("📋 Sao chép cả ID & Mật khẩu")), command=self.copy_id_and_password,
            stops=("#2563EB", "#6D28D9", "#C026D3"), text_color="#FFFFFF",
            parent_bg=left_card_bg, height=34, corner_radius=12, font=F(13, "bold"), focus_border="#FFFFFF",
        )
        copy_all_btn.pack(side=tk.TOP, padx=18, fill=tk.X, pady=(4, 0))
    elif is_cyber:
        saved_list_btn = btn(left, E(_("📁 Danh sách máy tính đã lưu")), self.show_saved_computers_dialog,
                             fg="#290B65", hover="#3E1291", text_color="#FFFFFF", height=34,
                             border_width=2, border_color="#E291FA")
        saved_list_btn.pack(side=tk.BOTTOM, padx=18, fill=tk.X, pady=(0, 10))
        copy_all_btn = GradientPillButton(
            left, text=E(_("📋 Sao chép cả ID & Mật khẩu")), command=self.copy_id_and_password,
            stops=("#4C06A8", "#7E12EB", "#C837FF"), text_color="#FFFFFF",
            parent_bg=left_card_bg, height=34, corner_radius=12, font=F(13, "bold"), focus_border="#FFFFFF",
        )
        copy_all_btn.pack(side=tk.TOP, padx=18, fill=tk.X, pady=(4, 0))
    elif is_mocha:
        saved_list_btn = btn(left, E(_("📁 Danh sách máy tính đã lưu")), self.show_saved_computers_dialog,
                             fg="#CBA6F7", hover="#B78CF2", text_color="#11111B", height=34)
        saved_list_btn.pack(side=tk.BOTTOM, padx=18, fill=tk.X, pady=(0, 12))
        copy_all_btn = btn(left, E(_("📋 Sao chép cả ID & Mật khẩu")), self.copy_id_and_password,
                           fg="#B4BEFE", hover="#9BA8FC", text_color="#11111B", height=34)
        copy_all_btn.pack(side=tk.TOP, padx=18, fill=tk.X, pady=(4, 0))
    else:
        saved_list_btn = btn(left, E(_("📁 Danh sách máy tính đã lưu")), self.show_saved_computers_dialog,
                             fg=purple, hover=purple_h, height=34)
        saved_list_btn.pack(side=tk.BOTTOM, padx=18, fill=tk.X, pady=(0, 12))
        copy_all_btn = btn(left, E(_("📋 Sao chép cả ID & Mật khẩu")), self.copy_id_and_password, height=34)
        copy_all_btn.pack(side=tk.TOP, padx=18, fill=tk.X, pady=(4, 0))

    fp_col = "#39FF6A" if is_neon else ("#67E8F9" if is_space else ("#9FEF00" if is_cyber else ("#A6E3A1" if is_mocha else "#2ECC71")))
    if is_purple:
        fp_col = "#397061"
    self.fixed_pass_indicator = CLabel(left, text="", font=F(11, slant="italic"), text_color=fp_col,
                                       anchor="w", height=38)
    self.fixed_pass_indicator.pack(side=tk.TOP, anchor=tk.W, padx=20, pady=(8, 0))
    self.update_fixed_password_indicator()

    # ======== RIGHT: ĐIỀU KHIỂN ĐỐI TÁC ========
    if is_purple:
        _make_top_banner_header(right, _("ĐIỀU KHIỂN ĐỐI TÁC"), "#DCEAF0", txt, F(15, "bold"), height=42, corner_radius=14, floral=True)
    elif is_mocha:
        _make_top_banner_header(right, _("ĐIỀU KHIỂN ĐỐI TÁC"), "#89DCEB", "#11111B", F(15, "bold"), height=42, corner_radius=14)
    elif is_neon:
        CLabel(right, text=_("ĐIỀU KHIỂN ĐỐI TÁC"), font=F(15, "bold"), text_color="#00F0FF",
               height=32, pady=6).pack(padx=16, pady=(10, 3))
    elif is_space:
        CLabel(right, text=_("ĐIỀU KHIỂN ĐỐI TÁC"), font=F(15, "bold"), text_color="#60A5FA",
               height=32, pady=6).pack(padx=16, pady=(10, 3))
    elif is_cyber:
        CLabel(right, text=_("ĐIỀU KHIỂN ĐỐI TÁC"), font=F(15, "bold"), text_color="#A3F014",
               height=32, pady=6).pack(padx=16, pady=(10, 3))
    else:
        CLabel(right, text=_("ĐIỀU KHIỂN ĐỐI TÁC"), font=F(15, "bold"), text_color=accent,
               height=32, pady=6).pack(padx=16, pady=(14, 4))

    ent_border_r = "#7B2CBF" if is_neon else ("#4C1D95" if is_space else ("#5B21B6" if is_cyber else ("#45475A" if is_mocha else div_col)))
    ent_focus_r = "#00F0FF" if is_neon else ("#60A5FA" if is_space else ("#9FEF00" if is_cyber else ("#89DCEB" if is_mocha else accent)))
    ent_bg_r = "#080B1A" if is_neon else ("#050716" if is_space else ("#02061B" if is_cyber else ("#2A293B" if is_mocha else None)))

    def entry(parent, var, show=None):
        e, inner = make_ctk_entry(parent, app=self, textvariable=var, height=40, show=show,
                                  font_size=20, corner_radius=10, border_color=ent_border_r,
                                  focus_color=ent_focus_r, fg_color=ent_bg_r)
        e.pack(fill=tk.X, padx=18, pady=(2, 4))
        return e, inner

    caption(right, _("Nhập ID đối tác:"))
    self._entry_p_id_ctk, self.entry_p_id = entry(right, self.partner_id_var)
    caption(right, _("Nhập Mật khẩu đối tác:"))
    self._entry_p_pass_ctk, self.entry_p_pass = entry(right, self.partner_pass_var, show="*")

    # Focus lần đầu vào ô mật khẩu → bôi đen toàn bộ để gõ/dán thay thế
    _focus = {"had": False}

    def _p_pass_in(_e):
        if not _focus["had"]:
            _focus["had"] = True
            try:
                self.entry_p_pass.after(1, lambda: self.entry_p_pass.select_range(0, tk.END)
                                        if self.entry_p_pass.winfo_exists() else None)
            except Exception:
                pass

    self.entry_p_pass.bind("<FocusIn>", _p_pass_in, add="+")
    self.entry_p_pass.bind("<FocusOut>", lambda _e: _focus.update(had=False), add="+")
    for e in (self.entry_p_id, self.entry_p_pass):
        e.bind("<Return>", lambda event: self.click_connect())
        e.bind("<KP_Enter>", lambda event: self.click_connect())

    if is_neon:
        lan_btn = btn(right, E(_("📡 Máy tính mạng LAN & VPN")), self.show_lan_computers_dialog,
                      fg="#58116A", hover="#75178C", text_color="#FFFFFF", height=34,
                      border_width=2, border_color="#E040FB")
        lan_btn.pack(side=tk.BOTTOM, padx=18, fill=tk.X, pady=(0, 10))
        paste_all_btn = GradientPillButton(
            right, text=E(_("📋 Dán cả ID & Mật khẩu")), command=self.paste_id_and_password,
            stops=("#0FE8FF", "#8E5AE8", "#F218E5"), text_color="#FFFFFF",
            parent_bg=right_card_bg, height=34, corner_radius=12, font=F(13, "bold"), focus_border="#FFFFFF",
        )
        paste_all_btn.pack(side=tk.TOP, padx=18, fill=tk.X, pady=(4, 0))
    elif is_space:
        lan_btn = btn(right, E(_("📡 Máy tính mạng LAN & VPN")), self.show_lan_computers_dialog,
                      fg="#181242", hover="#261D66", text_color="#EEF2FF", height=34,
                      border_width=2, border_color="#818CF8")
        lan_btn.pack(side=tk.BOTTOM, padx=18, fill=tk.X, pady=(0, 10))
        paste_all_btn = GradientPillButton(
            right, text=E(_("📋 Dán cả ID & Mật khẩu")), command=self.paste_id_and_password,
            stops=("#2563EB", "#6D28D9", "#C026D3"), text_color="#FFFFFF",
            parent_bg=right_card_bg, height=34, corner_radius=12, font=F(13, "bold"), focus_border="#FFFFFF",
        )
        paste_all_btn.pack(side=tk.TOP, padx=18, fill=tk.X, pady=(4, 0))
    elif is_cyber:
        lan_btn = btn(right, E(_("📡 Máy tính mạng LAN & VPN")), self.show_lan_computers_dialog,
                      fg="#290B65", hover="#3E1291", text_color="#FFFFFF", height=34,
                      border_width=2, border_color="#E291FA")
        lan_btn.pack(side=tk.BOTTOM, padx=18, fill=tk.X, pady=(0, 10))
        paste_all_btn = GradientPillButton(
            right, text=E(_("📋 Dán cả ID & Mật khẩu")), command=self.paste_id_and_password,
            stops=("#4C06A8", "#7E12EB", "#C837FF"), text_color="#FFFFFF",
            parent_bg=right_card_bg, height=34, corner_radius=12, font=F(13, "bold"), focus_border="#FFFFFF",
        )
        paste_all_btn.pack(side=tk.TOP, padx=18, fill=tk.X, pady=(4, 0))
    elif is_mocha:
        lan_btn = btn(right, E(_("📡 Máy tính mạng LAN & VPN")), self.show_lan_computers_dialog,
                      fg="#CBA6F7", hover="#B78CF2", text_color="#11111B", height=34)
        lan_btn.pack(side=tk.BOTTOM, padx=18, fill=tk.X, pady=(0, 12))
        paste_all_btn = btn(right, E(_("📋 Dán cả ID & Mật khẩu")), self.paste_id_and_password,
                            fg="#3B3D52", hover="#4E516B", text_color="#E2E8F0", height=34,
                            border_width=1, border_color="#585B70")
        paste_all_btn.pack(side=tk.TOP, padx=18, fill=tk.X, pady=(4, 0))
    else:
        lan_btn = btn(right, E(_("📡 Máy tính mạng LAN & VPN")), self.show_lan_computers_dialog,
                      fg=purple, hover=purple_h, height=34)
        lan_btn.pack(side=tk.BOTTOM, padx=18, fill=tk.X, pady=(0, 12))
        paste_all_btn = btn(right, E(_("📋 Dán cả ID & Mật khẩu")), self.paste_id_and_password, height=34)
        paste_all_btn.pack(side=tk.TOP, padx=18, fill=tk.X, pady=(4, 0))

    btn_container = CFrame(right, fg_color="transparent", corner_radius=0)
    btn_container.pack(side=tk.TOP, fill=tk.X, padx=18,
                       pady=(4, 4) if sys.platform.startswith("linux") else (8, 0))
    if is_neon:
        self.connect_btn = GradientPillButton(
            btn_container, text=_("KẾT NỐI (CONNECT)"), command=self.click_connect,
            stops=("#12FE78", "#09F9BD", "#00F2FE"), text_color="#051B1E",
            parent_bg=right_card_bg, height=38, corner_radius=10, font=F(14, "bold"), focus_border="#FFFFFF",
        )
        self.add_partner_btn = btn(
            btn_container, E("➕"), self.add_current_partner_to_saved,
            fg="#0A3A75", hover="#12509E", text_color="#FFFFFF",
            width=52, height=38, font=F(16, "bold"), border_width=2, border_color="#00B4FF",
        )
    elif is_space:
        self.connect_btn = GradientPillButton(
            btn_container, text=_("KẾT NỐI (CONNECT)"), command=self.click_connect,
            stops=("#38BDF8", "#4F46E5", "#A855F7"), text_color="#FFFFFF",
            parent_bg=right_card_bg, height=38, corner_radius=10, font=F(14, "bold"), focus_border="#FFFFFF",
        )
        self.add_partner_btn = btn(
            btn_container, E("➕"), self.add_current_partner_to_saved,
            fg="#0F1F52", hover="#1B3480", text_color="#FFFFFF",
            width=52, height=38, font=F(16, "bold"), border_width=2, border_color="#60A5FA",
        )
    elif is_cyber:
        self.connect_btn = GradientPillButton(
            btn_container, text=_("KẾT NỐI (CONNECT)"), command=self.click_connect,
            stops=("#B8F814", "#8CE60A", "#56C800"), text_color="#071A00",
            parent_bg=right_card_bg, height=38, corner_radius=10, font=F(14, "bold"), focus_border="#FFFFFF",
        )
        self.add_partner_btn = btn(
            btn_container, E("➕"), self.add_current_partner_to_saved,
            fg="#3B078A", hover="#580EC9", text_color="#FFFFFF",
            width=52, height=38, font=F(16, "bold"), border_width=2, border_color="#E291FA",
        )
    elif is_mocha:
        self.connect_btn = btn(
            btn_container, _("KẾT NỐI (CONNECT)"), self.click_connect,
            fg="#A6E3A1", hover="#8BD885", text_color="#11111B", height=38, font=F(14, "bold"),
        )
        self.add_partner_btn = btn(
            btn_container, E("➕"), self.add_current_partner_to_saved,
            fg="#74C7EC", hover="#5AB8E3", text_color="#11111B", width=52, height=38, font=F(16, "bold"),
        )
    else:
        self.connect_btn = btn(btn_container, _("KẾT NỐI (CONNECT)"), self.click_connect, height=38,
                               font=F(14, "bold"))
        self.add_partner_btn = btn(btn_container, E("➕"), self.add_current_partner_to_saved,
                                   fg="#007ACC", hover="#005A9E", width=52, height=38, font=F(16, "bold"))
    self.add_partner_btn.pack(side=tk.RIGHT, padx=(8, 0))
    self.connect_btn.pack(side=tk.LEFT, fill=tk.X, expand=True)
    _SafeToolTip(self.add_partner_btn, _("Thêm máy tính"))

    self.make_context_menu(self.entry_p_id)
    self.make_context_menu(self.entry_p_pass, replace_on_paste=True)

    from gui.components import setup_panel_keyboard_nav
    setup_panel_keyboard_nav(
        self,
        [self.entry_p_id, self.entry_p_pass, paste_all_btn, self.connect_btn, self.add_partner_btn,
         lan_btn, copy_id_btn, refresh_btn, copy_pass_btn, copy_all_btn, saved_list_btn],
        default_focus=self.entry_p_id,
    )

    if not self.is_headless:
        self.setup_tray_icon()
    return True


def build_host_window_ctk(self, E, app_font):
    """Dựng giao diện Host-Only / QuickSupport bằng CustomTkinter (bo góc, gọn đẹp)."""
    if not CTK_AVAILABLE:
        return False

    sync_ctk_appearance(self)
    is_qs = bool(getattr(self, "is_quicksupport", False))
    app_font = _normalize_font_family(app_font)
    F = lambda size, weight="normal", slant="roman": ctk.CTkFont(family=app_font, size=size, weight=weight, slant=slant)

    theme_name = getattr(self, "_last_applied_theme", "")
    is_neon = (theme_name == "neon")
    is_space = (theme_name == "space")
    is_cyber = (theme_name == "cyber")
    is_mocha = (theme_name == "mocha")
    is_purple = (theme_name == "purple")

    card = self.card_color
    div_col = getattr(self, "divider_color", "#3A3A4A")
    accent, accent_h = self.btn_color, self.btn_hover
    txt, txt_gray = self.text_white, self.text_gray
    ent_bg = self.entry_bg
    focus_border = "#0F172A" if _is_light(card) else "#FFFFFF"
    purple, purple_h = "#5B2C8E", "#7B3FA8"

    def btn(parent, text, command, fg=None, hover=None, text_color=None, width=0, height=34, font=None, **kw):
        use_fg = fg or accent
        use_hover = hover or (accent_h if use_fg == accent else use_fg)
        if is_purple and fg == purple:
            use_fg, use_hover, text_color = "#E7D8EF", "#DAC3E6", txt
            kw.setdefault("border_width", 1)
            kw.setdefault("border_color", div_col)
        elif is_purple and fg == "#007ACC":
            use_fg, use_hover = "#456D7F", "#355A6A"
        if text_color is None:
            text_color = "#11111B" if _is_light(use_fg) else "#FFFFFF"
        if is_purple and (fg is None or fg == accent):
            return GradientPillButton(
                parent, text=text, command=command, stops=_PURPLE_BUTTON_STOPS,
                text_color=text_color, parent_bg=_resolve_solid_parent_bg(parent, card),
                width=width, height=height, corner_radius=10,
                font=font or F(13, "bold"), focus_border=focus_border,
            )
        return KbButton(
            parent, text=text, command=command, width=width, height=height,
            corner_radius=10, fg_color=use_fg, hover_color=use_hover,
            text_color=text_color, font=font or F(13, "bold"), focus_border=focus_border, **kw)

    # ---- Status bar ----
    status_bg = "#050B18" if is_neon else ("#040511" if is_space else ("#090221" if is_cyber else ("#14141F" if is_mocha else ent_bg)))
    status_bar = CFrame(self, fg_color=status_bg, corner_radius=0, height=28)
    status_bar.pack(side=tk.BOTTOM, fill=tk.X)
    status_bar.pack_propagate(False)
    self.lbl_status_dot = CLabel(status_bar, text="●", font=F(13, "bold"), text_color="#F39C12")
    self.lbl_status_dot.pack(side=tk.LEFT, padx=(12, 5), pady=2)
    self.lbl_status = CLabel(status_bar, textvariable=self.status_var, font=F(11, slant="italic"),
                             text_color=txt_gray if is_purple else "#8A8A9A", anchor="w")
    self.lbl_status.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 12), pady=2)

    # ---- Header ----
    hdr_col = "#00F0FF" if is_neon else ("#D8B4FE" if is_space else ("#FFFFFF" if is_cyber else ("#CBA6F7" if is_mocha else accent)))
    sub_col = "#FF5593" if is_neon else ("#818CF8" if is_space else ("#9FEF00" if is_cyber else ("#F5B895" if is_mocha else txt_gray)))
    header_text = _("EASY QUICKSUPPORT") if is_qs else _("P2P REMOTE HOST")
    header = CLabel(self, text=header_text, font=F(22, "bold"), text_color=hdr_col)
    header.pack(fill=tk.X, padx=18, pady=(12, 2 if is_qs else 10))
    self.header_label = header

    if is_qs:
        CLabel(
            self,
            text=_("Hỗ trợ từ xa tức thì — Đóng cửa sổ để kết thúc phiên"),
            font=F(11, slant="italic"),
            text_color=sub_col,
        ).pack(fill=tk.X, padx=18, pady=(0, 8))

    # ---- Card chính ----
    if is_neon:
        panel_bg = "#151026"
        halo = CFrame(self, fg_color="#3B1033", corner_radius=12, border_width=1, border_color="#8A1E5E")
        halo.pack(fill=tk.X, expand=False, padx=18, pady=(0, 10))
        panel = CFrame(halo, fg_color=panel_bg, corner_radius=10, border_width=2, border_color="#FF3D94")
        panel.pack(fill=tk.X, expand=True, padx=3, pady=3)
    elif is_space:
        panel_bg = "#100B29"
        halo = CFrame(self, fg_color="#261047", corner_radius=12, border_width=1, border_color="#7E22CE")
        halo.pack(fill=tk.X, expand=False, padx=18, pady=(0, 10))
        panel = CFrame(halo, fg_color=panel_bg, corner_radius=10, border_width=2, border_color="#B845FF")
        panel.pack(fill=tk.X, expand=True, padx=3, pady=3)
    elif is_cyber:
        panel_bg = "#06092B"
        halo = CFrame(self, fg_color="#3B078A", corner_radius=12, border_width=1, border_color="#9333EA")
        halo.pack(fill=tk.X, expand=False, padx=18, pady=(0, 10))
        panel = CFrame(halo, fg_color=panel_bg, corner_radius=10, border_width=2, border_color="#E291FA")
        panel.pack(fill=tk.X, expand=True, padx=3, pady=3)
    elif is_mocha or is_purple:
        panel_bg = card
        panel = CFrame(self, fg_color=card, corner_radius=16, border_width=1,
                       border_color=div_col if is_purple else "#45475A")
        panel.pack(fill=tk.X, expand=False, padx=18, pady=(0, 10))
    else:
        panel_bg = card
        panel = CFrame(self, fg_color=card, corner_radius=16)
        panel.pack(fill=tk.X, expand=False, padx=18, pady=(0, 10))
    self._left_panel = panel

    if is_purple:
        _make_top_banner_header(panel, _("CHO PHÉP ĐIỀU KHIỂN"), "#E5D0EF", txt, F(15, "bold"), height=42, corner_radius=14, floral=True)
    elif is_mocha:
        _make_top_banner_header(panel, _("CHO PHÉP ĐIỀU KHIỂN"), "#FAB387", "#11111B", F(15, "bold"), height=42, corner_radius=14)
    elif is_neon:
        CLabel(panel, text=_("CHO PHÉP ĐIỀU KHIỂN"), font=F(15, "bold"), text_color="#FF4D99",
               height=32, pady=6).pack(padx=18, pady=(12, 6))
    elif is_space:
        CLabel(panel, text=_("CHO PHÉP ĐIỀU KHIỂN"), font=F(15, "bold"), text_color="#C084FC",
               height=32, pady=6).pack(padx=18, pady=(12, 6))
    elif is_cyber:
        CLabel(panel, text=_("CHO PHÉP ĐIỀU KHIỂN"), font=F(15, "bold"), text_color="#E291FA",
               height=32, pady=6).pack(padx=18, pady=(12, 6))
    else:
        CLabel(panel, text=_("CHO PHÉP ĐIỀU KHIỂN"), font=F(15, "bold"), text_color=accent,
               height=32, pady=6).pack(padx=18, pady=(14, 6))

    def caption(text):
        CLabel(panel, text=text, font=F(12), text_color=txt_gray,
               anchor="w", height=18).pack(fill=tk.X, anchor=tk.W, padx=18, pady=(4, 0))

    def value_row(row_border=None, row_bw=0, row_bg=None):
        r = CFrame(panel, fg_color=row_bg or ent_bg, corner_radius=10, height=40,
                   border_width=row_bw, border_color=row_border or div_col)
        r.pack(fill=tk.X, padx=18, pady=(2, 6))
        r.pack_propagate(False)
        return r

    def small_btn(row, text, cmd, tip, fg=None, hover=None, text_color=None):
        b = btn(row, text, cmd, fg=fg, hover=hover, text_color=text_color, width=36, height=30, font=F(14, "bold"))
        b.pack(side=tk.RIGHT, padx=(0, 5), pady=5)
        _SafeToolTip(b, tip)
        return b

    caption(_("ID của bạn:") if is_qs else _("Mã ID của bạn:"))
    if is_neon:
        id_frame = value_row(row_border="#00E5FF", row_bw=2, row_bg="#061226")
        copy_id_btn = small_btn(id_frame, E("📋"), lambda: self.copy_to_clipboard(self.my_id_formatted), _("Sao chép"),
                                fg="#00E5FF", hover="#42F0FF", text_color="#061826")
    elif is_space:
        id_frame = value_row(row_border="#6366F1", row_bw=2, row_bg="#06081B")
        copy_id_btn = small_btn(id_frame, E("📋"), lambda: self.copy_to_clipboard(self.my_id_formatted), _("Sao chép"),
                                fg="#4F46E5", hover="#6366F1", text_color="#FFFFFF")
    elif is_cyber:
        id_frame = value_row(row_border="#A855F7", row_bw=2, row_bg="#03061D")
        copy_id_btn = small_btn(id_frame, E("📋"), lambda: self.copy_to_clipboard(self.my_id_formatted), _("Sao chép"),
                                fg="#7E12EB", hover="#9832FF", text_color="#FFFFFF")
    elif is_mocha:
        id_frame = value_row(row_border="#45475A", row_bw=1, row_bg="#2A293B")
        copy_id_btn = small_btn(id_frame, E("📋"), lambda: self.copy_to_clipboard(self.my_id_formatted), _("Sao chép"),
                                fg="#3E4055", hover="#525570", text_color="#94B2FF")
    else:
        id_frame = value_row()
        copy_id_btn = small_btn(id_frame, E("📋"), lambda: self.copy_to_clipboard(self.my_id_formatted), _("Sao chép"))
    self._id_frame = id_frame
    self.my_id_label = CLabel(id_frame, text=self.my_id_formatted, font=F(20, "bold"), text_color=txt)
    self.my_id_label.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(12, 0))

    caption(_("Mật khẩu tạm thời:") if is_qs else _("Mật khẩu kết nối:"))
    if is_neon:
        pass_frame = value_row(row_border="#242952", row_bw=1, row_bg="#061226")
        copy_pass_btn = small_btn(pass_frame, E("📋"), lambda: self.copy_to_clipboard(self.my_password), _("Sao chép"),
                                  fg="#FF4D8D", hover="#FF75A8", text_color="#FFFFFF")
        refresh_btn = small_btn(pass_frame, "↻", self.refresh_password, _("Đổi mật khẩu"),
                                fg="#00D4FF", hover="#3CE0FF", text_color="#FFFFFF")
    elif is_space:
        pass_frame = value_row(row_border="#2A2059", row_bw=1, row_bg="#06081B")
        copy_pass_btn = small_btn(pass_frame, E("📋"), lambda: self.copy_to_clipboard(self.my_password), _("Sao chép"),
                                  fg="#9333EA", hover="#A855F7", text_color="#FFFFFF")
        refresh_btn = small_btn(pass_frame, "↻", self.refresh_password, _("Đổi mật khẩu"),
                                fg="#2563EB", hover="#3B82F6", text_color="#FFFFFF")
    elif is_cyber:
        pass_frame = value_row(row_border="#4C1D95", row_bw=1, row_bg="#03061D")
        copy_pass_btn = small_btn(pass_frame, E("📋"), lambda: self.copy_to_clipboard(self.my_password), _("Sao chép"),
                                  fg="#8CE60A", hover="#A8F52C", text_color="#071A00")
        refresh_btn = small_btn(pass_frame, "↻", self.refresh_password, _("Đổi mật khẩu"),
                                fg="#5B0ECA", hover="#7E12EB", text_color="#FFFFFF")
    elif is_mocha:
        pass_frame = value_row(row_border="#45475A", row_bw=1, row_bg="#2A293B")
        copy_pass_btn = small_btn(pass_frame, E("📋"), lambda: self.copy_to_clipboard(self.my_password), _("Sao chép"),
                                  fg="#3E4055", hover="#525570", text_color="#94B2FF")
        refresh_btn = small_btn(pass_frame, "↻", self.refresh_password, _("Đổi mật khẩu"),
                                fg="#3E4055", hover="#525570", text_color="#94B2FF")
    else:
        pass_frame = value_row()
        copy_pass_btn = small_btn(pass_frame, E("📋"), lambda: self.copy_to_clipboard(self.my_password), _("Sao chép"))
        refresh_btn = small_btn(pass_frame, "↻", self.refresh_password, _("Đổi mật khẩu"))
    self._pass_frame = pass_frame
    self.my_pass_label = CLabel(pass_frame, text=self.my_password, font=F(20, "bold"), text_color=txt)
    self.my_pass_label.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(12, 0))

    fp_col = "#39FF6A" if is_neon else ("#67E8F9" if is_space else ("#9FEF00" if is_cyber else ("#A6E3A1" if is_mocha else "#2ECC71")))
    if is_purple:
        fp_col = "#397061"
    self.fixed_pass_indicator = CLabel(panel, text="", font=F(11, slant="italic"), text_color=fp_col, anchor="w")
    if not is_qs:
        self.fixed_pass_indicator.pack(fill=tk.X, anchor=tk.W, padx=18, pady=(0, 2))
        self.update_fixed_password_indicator()

    if is_neon:
        copy_all_btn = GradientPillButton(
            panel, text=E(_("📋 Sao chép cả ID & Mật khẩu")), command=self.copy_id_and_password,
            stops=("#0FE8FF", "#8E5AE8", "#F218E5"), text_color="#FFFFFF",
            parent_bg=panel_bg, height=36, corner_radius=12, font=F(13, "bold"), focus_border="#FFFFFF",
        )
    elif is_space:
        copy_all_btn = GradientPillButton(
            panel, text=E(_("📋 Sao chép cả ID & Mật khẩu")), command=self.copy_id_and_password,
            stops=("#2563EB", "#6D28D9", "#C026D3"), text_color="#FFFFFF",
            parent_bg=panel_bg, height=36, corner_radius=12, font=F(13, "bold"), focus_border="#FFFFFF",
        )
    elif is_cyber:
        copy_all_btn = GradientPillButton(
            panel, text=E(_("📋 Sao chép cả ID & Mật khẩu")), command=self.copy_id_and_password,
            stops=("#4C06A8", "#7E12EB", "#C837FF"), text_color="#FFFFFF",
            parent_bg=panel_bg, height=36, corner_radius=12, font=F(13, "bold"), focus_border="#FFFFFF",
        )
    elif is_mocha:
        copy_all_btn = btn(panel, E(_("📋 Sao chép cả ID & Mật khẩu")), self.copy_id_and_password,
                           fg="#B4BEFE", hover="#9BA8FC", text_color="#11111B", height=36)
    else:
        copy_all_btn = btn(panel, E(_("📋 Sao chép cả ID & Mật khẩu")), self.copy_id_and_password, height=36)
    copy_all_btn.pack(side=tk.TOP, padx=18, fill=tk.X, pady=(4, 14 if is_qs else 8))

    nav_widgets = [copy_all_btn]
    if not is_qs:
        if is_neon:
            fixed_btn = btn(panel, _("Cài mật khẩu cố định..."), self.open_set_fixed_password_dialog,
                            fg="#371566", hover="#4D1E8C", text_color="#FFFFFF", height=34,
                            border_width=2, border_color="#9D4EDD")
        elif is_space:
            fixed_btn = btn(panel, _("Cài mật khẩu cố định..."), self.open_set_fixed_password_dialog,
                            fg="#1B0F3B", hover="#2B195C", text_color="#F3E8FF", height=34,
                            border_width=2, border_color="#A855F7")
        elif is_cyber:
            fixed_btn = btn(panel, _("Cài mật khẩu cố định..."), self.open_set_fixed_password_dialog,
                            fg="#290B65", hover="#3E1291", text_color="#FFFFFF", height=34,
                            border_width=2, border_color="#E291FA")
        elif is_mocha:
            fixed_btn = btn(panel, _("Cài mật khẩu cố định..."), self.open_set_fixed_password_dialog,
                            fg="#CBA6F7", hover="#B78CF2", text_color="#11111B", height=34)
        else:
            fixed_btn = btn(panel, _("Cài mật khẩu cố định..."), self.open_set_fixed_password_dialog,
                            fg=purple, hover=purple_h, height=34)
        fixed_btn.pack(side=tk.TOP, padx=18, fill=tk.X, pady=(0, 10))

        startup_chk = make_ctk_checkbox(
            panel, text=_("Chạy khi mở máy (Run on Startup)"),
            variable=self.startup_var, command=self.toggle_startup,
            app=self, font_size=12,
        )
        startup_chk.pack(fill=tk.X, anchor=tk.W, padx=18, pady=(0, 14))
        nav_widgets.extend([fixed_btn, startup_chk])

    nav_widgets.extend([copy_id_btn, refresh_btn, copy_pass_btn])
    from gui.components import setup_panel_keyboard_nav
    setup_panel_keyboard_nav(self, nav_widgets, default_focus=copy_all_btn)

    # Khung hiển thị phiên đang điều khiển trực tiếp (ẩn cho đến khi có client kết nối)
    self._qs_session_frame = CFrame(self, fg_color=card, corner_radius=14, border_width=2, border_color="#2ECC71")
    self._qs_session_lbl = CLabel(
        self._qs_session_frame, text="", font=F(12, "bold"),
        text_color="#2ECC71", wraplength=320, justify=tk.CENTER,
    )
    self._qs_session_lbl.pack(fill=tk.X, padx=14, pady=(10, 6))
    self._qs_disconnect_btn = btn(
        self._qs_session_frame, E(_("❌ Kết thúc phiên hỗ trợ")),
        lambda: self.disconnect_all_active_clients(rotate_password=True) if hasattr(self, "disconnect_all_active_clients") else None,
        fg="#D9534F", hover="#C9302C", height=34,
    )
    self._qs_disconnect_btn.pack(fill=tk.X, padx=18, pady=(0, 12))

    class _HostUiStub:
        def config(self, **kwargs):
            return None
        def index(self, *args, **kwargs):
            return 0
        def icursor(self, *args, **kwargs):
            return None
        def bind(self, *args, **kwargs):
            return None
        def pack(self, *args, **kwargs):
            return None

    _stub = _HostUiStub()
    self.entry_p_id = _stub
    self.entry_p_pass = _stub
    self.connect_btn = _stub
    self.add_partner_btn = _stub
    self._right_panel = None

    if not self.is_headless:
        if not is_qs:
            self.setup_tray_icon()
        if hasattr(self, "adjust_host_window_size"):
            self.adjust_host_window_size()
    return True
