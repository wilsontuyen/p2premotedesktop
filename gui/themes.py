def _parse_hex_rgb(color, fallback=(42, 42, 53)):
    try:
        if isinstance(color, str) and color.startswith("#") and len(color) == 7:
            return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)
    except Exception:
        pass
    return fallback


def _rgb_to_hex(r, g, b):
    return f"#{max(0, min(255, int(round(r)))):02X}{max(0, min(255, int(round(g)))):02X}{max(0, min(255, int(round(b)))):02X}"


def compute_open_group_colors(card_color, btn_color):
    """Tính cặp màu (group_open_bg, group_open_fg) highlight cho nhóm đang mở từ bảng màu bất kỳ."""
    cr, cg, cb = _parse_hex_rgb(card_color, (42, 42, 53))
    ar, ag, ab = _parse_hex_rgb(btn_color, (0, 173, 181))
    lum = 0.299 * cr + 0.587 * cg + 0.114 * cb
    if lum < 165:
        mr = cr + (ar - cr) * 0.35
        mg = cg + (ag - cg) * 0.35
        mb = cb + (ab - cb) * 0.35
        rr = mr + (255 - mr) * 0.16
        rg = mg + (255 - mg) * 0.16
        rb = mb + (255 - mb) * 0.16
        res_lum = 0.299 * rr + 0.587 * rg + 0.114 * rb
        fg = "#1C1C21" if res_lum > 175 else "#FFFFFF"
        return _rgb_to_hex(rr, rg, rb), fg
    rr = cr + (ar - cr) * 0.28
    rg = cg + (ag - cg) * 0.28
    rb = cb + (ab - cb) * 0.28
    fg = _rgb_to_hex(ar * 0.42, ag * 0.42, ab * 0.42)
    return _rgb_to_hex(rr, rg, rb), fg


SUPPORTED_THEMES = (
    "light",
    "dark",
    "gray",
    "pink",
    "crystal",
    "orange",
    "red",
    "neon",
    "mocha",
    "custom",
)


def apply_window_titlebar_theme(win, theme_name):
    """Đồng bộ màu thanh tiêu đề cửa sổ Windows 10/11 (DWM) cho giao diện tối đặc biệt."""
    import sys
    if sys.platform != "win32" or win is None:
        return
    if theme_name not in ("neon", "mocha"):
        return
    try:
        import ctypes
        hwnd = int(win.frame(), 16) if hasattr(win, "frame") else int(win.winfo_id())
        if not hwnd:
            return
        dwmapi = ctypes.windll.dwmapi
        dark_mode = ctypes.c_int(1)
        # DWMWA_USE_IMMERSIVE_DARK_MODE (20 trên Win10 20H1+ / Win11, fallback 19)
        if dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 20, ctypes.byref(dark_mode), ctypes.sizeof(dark_mode)) != 0:
            dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 19, ctypes.byref(dark_mode), ctypes.sizeof(dark_mode))
        # DWMWA_CAPTION_COLOR (35) & DWMWA_TEXT_COLOR (36) trên Windows 11 (COLORREF = 0x00BBGGRR)
        if theme_name == "neon":
            cap_col = ctypes.c_uint32(0x00281317)  # #171328
            txt_col = ctypes.c_uint32(0x00FFF000)  # #00F0FF
        else:
            cap_col = ctypes.c_uint32(0x00251818)  # #181825
            txt_col = ctypes.c_uint32(0x00F4D6CD)  # #CDD6F4
        dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 35, ctypes.byref(cap_col), ctypes.sizeof(cap_col))
        dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 36, ctypes.byref(txt_col), ctypes.sizeof(txt_col))
    except Exception:
        pass


def get_theme_palette(theme_name):
    if theme_name == "light":
        return {
            "bg_color": "#F0F2F5",
            "card_color": "#FFFFFF",
            "text_white": "#1C1C21",
            "text_gray": "#606070",
            "btn_color": "#00ADB5",
            "btn_hover": "#008B90",
            "entry_bg": "#EAECEF",
            "entry_fg": "#1C1C22",
            "divider_color": "#D1D5DB",
            "btn_cancel_bg": "#3A3A4A",
            "btn_cancel_fg": "#FFFFFC",
            "group_open_bg": "#CCF2F5",
            "group_open_fg": "#005A60",
        }
    elif theme_name == "gray":
        return {
            "bg_color": "#525962",
            "card_color": "#636A73",
            "text_white": "#FFFFFF",
            "text_gray": "#C5CBD1",
            "btn_color": "#00ADB5",
            "btn_hover": "#008B90",
            "entry_bg": "#42474E",
            "entry_fg": "#FFFFFE",
            "divider_color": "#7D848C",
            "btn_cancel_bg": "#3A3A4A",
            "btn_cancel_fg": "#FFFFFD",
            "group_open_bg": "#3B9AA6",
            "group_open_fg": "#FFFFFF",
        }
    elif theme_name == "pink":
        return {
            "bg_color": "#FFF0F5",
            "card_color": "#FFFFFF",
            "text_white": "#3B2F36",
            "text_gray": "#8C7A86",
            "btn_color": "#FF69B4",
            "btn_hover": "#FF1493",
            "entry_bg": "#FFE4E1",
            "entry_fg": "#3B2F37",
            "divider_color": "#FFC0CB",
            "btn_cancel_bg": "#3A3A4A",
            "btn_cancel_fg": "#FF69B4",
            "group_open_bg": "#FFCCE6",
            "group_open_fg": "#880E4F",
        }
    elif theme_name == "crystal":
        return {
            "bg_color": "#E0F7FA",
            "card_color": "#B2EBF2",
            "text_white": "#006064",
            "text_gray": "#00838F",
            "btn_color": "#00BCD4",
            "btn_hover": "#26C6DA",
            "entry_bg": "#E0F7FA",
            "entry_fg": "#006064",
            "divider_color": "#80DEEA",
            "btn_cancel_bg": "#80DEEA",
            "btn_cancel_fg": "#006064",
            "group_open_bg": "#7CE8F8",
            "group_open_fg": "#004D56",
        }
    elif theme_name == "orange":
        return {
            "bg_color": "#FFF3E0",
            "card_color": "#FFE0B2",
            "text_white": "#4E342E",
            "text_gray": "#5D4037",
            "btn_color": "#FF9800",
            "btn_hover": "#F57C00",
            "entry_bg": "#FFF3E0",
            "entry_fg": "#3E2723",
            "divider_color": "#FFB74D",
            "btn_cancel_bg": "#FFB74D",
            "btn_cancel_fg": "#4E342E",
            "group_open_bg": "#FFC46B",
            "group_open_fg": "#4A2500",
        }
    elif theme_name == "red":
        return {
            "bg_color": "#FFEBEE",
            "card_color": "#FFCDD2",
            "text_white": "#B71C1C",
            "text_gray": "#D32F2F",
            "btn_color": "#F44336",
            "btn_hover": "#E53935",
            "entry_bg": "#FFEBEE",
            "entry_fg": "#B71C1C",
            "divider_color": "#EF9A9A",
            "btn_cancel_bg": "#EF9A9A",
            "btn_cancel_fg": "#B71C1C",
            "group_open_bg": "#FF9AA2",
            "group_open_fg": "#7F0000",
        }
    elif theme_name == "neon":
        return {
            "bg_color": "#080E21",
            "card_color": "#12162E",
            "text_white": "#FFFFFF",
            "text_gray": "#9EA8C7",
            "btn_color": "#00E5FF",
            "btn_hover": "#00B8D4",
            "entry_bg": "#060D1F",
            "entry_fg": "#FFFFFF",
            "divider_color": "#3B2D6E",
            "btn_cancel_bg": "#241C42",
            "btn_cancel_fg": "#E2E8F0",
            "group_open_bg": "#153856",
            "group_open_fg": "#00F0FF",
            "status_ok_fg": "#5CFF5C",
        }
    elif theme_name == "mocha":
        return {
            "bg_color": "#1E1E2E",
            "card_color": "#181825",
            "text_white": "#CDD6F4",
            "text_gray": "#A6ADC8",
            "btn_color": "#CBA6F7",
            "btn_hover": "#B48EF0",
            "entry_bg": "#2A293B",
            "entry_fg": "#CDD6F4",
            "divider_color": "#45475A",
            "btn_cancel_bg": "#313244",
            "btn_cancel_fg": "#CDD6F4",
            "group_open_bg": "#3B3354",
            "group_open_fg": "#F5E0DC",
            "status_ok_fg": "#A6E3A1",
        }

    elif theme_name == "custom":
        custom_pal = {
            "bg_color": "#1E1E24",
            "card_color": "#2A2A35",
            "text_white": "#FFFFFF",
            "text_gray": "#A0A0B0",
            "btn_color": "#00ADB5",
            "btn_hover": "#008B90",
            "entry_bg": "#15151B",
            "entry_fg": "#FFFFFE",
            "divider_color": "#3A3A4A",
            "btn_cancel_bg": "#3A3A4B",
            "btn_cancel_fg": "#FFFFFD",
            "group_open_bg": "#346B78",
            "group_open_fg": "#FFFFFF",
        }
        try:
            import configparser, os
            ini_path = "color.ini"
            if not os.path.exists(ini_path):
                config = configparser.ConfigParser()
                config['COLORS'] = custom_pal
                with open(ini_path, 'w', encoding="utf-8") as configfile:
                    config.write(configfile)
            else:
                config = configparser.ConfigParser()
                config.read(ini_path, encoding="utf-8")
                if 'COLORS' in config:
                    sec = config['COLORS']
                    for k in custom_pal:
                        if k in sec:
                            custom_pal[k] = sec[k]
                    auto_bg, auto_fg = compute_open_group_colors(custom_pal["card_color"], custom_pal["btn_color"])
                    if "group_open_bg" not in sec:
                        custom_pal["group_open_bg"] = auto_bg
                    if "group_open_fg" not in sec:
                        custom_pal["group_open_fg"] = auto_fg
        except:
            pass
        return custom_pal
    else:
        return {
            "bg_color": "#1E1E24",
            "card_color": "#2A2A35",
            "text_white": "#FFFFFF",
            "text_gray": "#A0A0B0",
            "btn_color": "#00ADB5",
            "btn_hover": "#008B90",
            "entry_bg": "#15151B",
            "entry_fg": "#FFFFFE",
            "divider_color": "#3A3A4A",
            "btn_cancel_bg": "#3A3A4B",
            "btn_cancel_fg": "#FFFFFD",
            "group_open_bg": "#346B78",
            "group_open_fg": "#FFFFFF",
        }


def setup_app_theme(app, config_file):
    import os, json, sys
    import tkinter as tk
    
    app.current_theme = tk.StringVar(value="dark")
    if os.path.exists(config_file):
        try:
            with open(config_file, "r", encoding="utf-8") as f:
                config = json.load(f)
                saved_theme = config.get("theme")
                if saved_theme in SUPPORTED_THEMES:
                    app.current_theme.set(saved_theme)
        except Exception:
            pass
            

    app._last_applied_theme = app.current_theme.get()
    pal = get_theme_palette(app._last_applied_theme)
    app.bg_color = pal["bg_color"]
    app.card_color = pal["card_color"]
    app.text_white = pal["text_white"]
    app.text_gray = pal["text_gray"]
    app.btn_color = pal["btn_color"]
    app.btn_hover = pal["btn_hover"]
    app.entry_bg = pal["entry_bg"]
    app.entry_fg = pal["entry_fg"]
    app.divider_color = pal["divider_color"]
    app.btn_cancel_bg = pal.get("btn_cancel_bg", "#3A3A4A")
    app.btn_cancel_fg = pal.get("btn_cancel_fg", "#FFFFFF")
    auto_open_bg, auto_open_fg = compute_open_group_colors(app.card_color, app.btn_color)
    app.group_open_bg = pal.get("group_open_bg", auto_open_bg)
    app.group_open_fg = pal.get("group_open_fg", auto_open_fg)
    app.status_ok_color = pal.get("status_ok_fg", "#2ECC71")

    app.config(bg=app.bg_color)

    if app._last_applied_theme in ("neon", "mocha"):
        try:
            app.after(10, lambda: apply_window_titlebar_theme(app, app._last_applied_theme))
            app.bind("<Map>", lambda _e: apply_window_titlebar_theme(app, app._last_applied_theme), add="+")
        except Exception:
            pass
    
    if app._last_applied_theme == "crystal":
        try:
            app.attributes("-alpha", 0.88)
        except:
            pass

def change_app_theme(app):
    new_theme = app.current_theme.get()
    if new_theme == getattr(app, '_last_applied_theme', None):
        return
        
    app._last_applied_theme = new_theme
    
    # Save position & theme to config file immediately
    if hasattr(app, 'save_window_position'):
        app.save_window_position()
    
    # We restart the application to apply the theme cleanly without glitches
    import sys, subprocess, os
    
    # Clean existing delay arguments
    # Nuitka không đặt sys.frozen -> phải nhận diện thêm __compiled__ (nếu không exe bị truyền thừa chính nó làm đối số)
    is_compiled_app = getattr(sys, 'frozen', False) or ("__compiled__" in globals()) or hasattr(sys, '__compiled__')
    if not is_compiled_app:
        try:
            main_mod = sys.modules.get("__main__")
            is_compiled_app = hasattr(main_mod, "__compiled__")
        except Exception:
            pass
    args = sys.argv[1:] if is_compiled_app else sys.argv
    clean_args = []
    i = 0
    while i < len(args):
        if args[i] == "--delay-startup":
            i += 2
        else:
            clean_args.append(args[i])
            i += 1
            
    # Launch new instance with 2 seconds delay via internal argument
    popen_kwargs = {}
    if sys.platform == "win32":
        popen_kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP

    launch_exe = sys.executable
    if is_compiled_app:
        try:
            from core.config import get_outer_executable
            launch_exe = get_outer_executable()
        except Exception:
            pass

    new_proc = subprocess.Popen([launch_exe] + clean_args + ["--delay-startup", "2.0"], **popen_kwargs)
    try:
        # destroy() có luồng dọn dẹp kill toàn bộ tiến trình con -> loại trừ tiến trình mới khỏi danh sách kill
        app._restart_pids = (new_proc.pid,)
    except Exception:
        pass
        
    # Close current instance gracefully
    try:
        if hasattr(app, 'signal_socket') and app.signal_socket:
            app.signal_socket.close()
    except:
        pass
        
    try:
        if hasattr(app, 'tray_icon') and app.tray_icon:
            app.tray_icon.visible = False
            app.tray_icon.stop()
    except:
        pass
        
    try:
        app.destroy()
    except:
        pass
        
    os._exit(0)


# ---------------------------------------------------------------------------
# Nút / nhãn có NỀN ĐỎ luôn dùng chữ TRẮNG (mọi giao diện, kể cả giao diện "Đỏ")
# ---------------------------------------------------------------------------
def _is_red_color(color):
    """True nếu màu hex #RRGGBB là màu đỏ đậm/tươi (nền nút đỏ)."""
    try:
        if not isinstance(color, str) or not color.startswith("#") or len(color) != 7:
            return False
        r, g, b = int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)
        return r >= 170 and g <= 120 and b <= 120 and (r - g) >= 80 and (r - b) >= 80
    except Exception:
        return False


def install_red_button_white_text():
    """Vá tk.Button / tk.Label: khi nền là màu đỏ thì tự đặt chữ trắng (kể cả khi hover đổi màu nền)."""
    import tkinter as tk
    if getattr(tk, "_red_white_text_installed", False):
        return
    tk._red_white_text_installed = True

    def _fix_kw(widget, kw):
        bg = kw.get("bg", kw.get("background"))
        if bg is None and ("fg" in kw or "foreground" in kw):
            try:
                bg = widget.cget("bg")
            except Exception:
                bg = None
        if _is_red_color(bg):
            kw.pop("foreground", None)
            kw["fg"] = "#FFFFFF"
            if isinstance(widget, tk.Button):
                kw["activeforeground"] = "#FFFFFF"
        return kw

    for cls in (tk.Button, tk.Label):
        orig_init = cls.__init__
        orig_conf = cls.configure

        def make_init(orig):
            def __init__(self, master=None, cnf={}, **kw):
                _fix_kw(self, kw) if ("bg" in kw or "background" in kw) else None
                orig(self, master, cnf, **kw)
            return __init__

        def make_conf(orig):
            def configure(self, cnf=None, **kw):
                if kw:
                    _fix_kw(self, kw)
                return orig(self, cnf, **kw)
            return configure

        cls.__init__ = make_init(orig_init)
        cls.configure = make_conf(orig_conf)
        cls.config = cls.configure


install_red_button_white_text()
