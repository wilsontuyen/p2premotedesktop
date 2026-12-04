import tkinter as tk
import sys
from core.i18n import _, get_available_languages, get_language_name
from gui.components import ToolTip, bind_flat_button_keyboard, setup_panel_keyboard_nav


def E(text):
    # Host build is Windows-only; keep Win7/8 emoji fallbacks.
    import platform
    if sys.platform != "win32" or platform.release() in ["7", "8", "8.1"]:
        mapping = {
            "📋": "▣", "📁": "≡", "📡": "⌂", "🔧": "¤",
            "🔄": "↻", "🔍": "⌕", "➕": "+", "❌": "✕"
        }
        for k, v in mapping.items():
            text = text.replace(k, v)
    return text


def setup_host_ui(self):
    """Minimal TeamViewer-Host / QuickSupport-style UI: ID, password, incoming session only."""
    is_qs = bool(getattr(self, "is_quicksupport", False))
    APP_FONT_NAME = "Segoe UI" if sys.platform == "win32" else ("Helvetica" if sys.platform == "darwin" else "DejaVu Sans")
    EMOJI_FONT_10 = (APP_FONT_NAME, 10)
    EMOJI_FONT_BOLD = (APP_FONT_NAME, 9, "bold")

    def create_flat_button(parent, **kwargs):
        cmd = kwargs.pop("command", None)
        active_bg = kwargs.pop("activebackground", kwargs.get("bg"))
        kwargs.pop("relief", None)
        kwargs.pop("bd", None)
        kwargs.pop("highlightthickness", None)
        kwargs.pop("highlightbackground", None)
        if "cursor" not in kwargs:
            kwargs["cursor"] = "hand2"
        pady = kwargs.pop("pady", 5)
        padx = kwargs.pop("padx", 5)

        text = kwargs.get("text", "")
        if text and len(text) > 2 and text[0] in [
            "📋", "📁", "📡", "🔧", "🔄", "🔍", "➕", "❌", "❐", "≡", "⌂", "¤", "↻", "⌕"
        ]:
            icon_char = text[0]
            label_text = text[1:].strip()
            kwargs.pop("text")

            frame = tk.Frame(parent, bg=kwargs.get("bg"), cursor=kwargs.get("cursor"))
            inner = tk.Frame(frame, bg=kwargs.get("bg"), cursor=kwargs.get("cursor"))
            inner.pack(expand=True, pady=pady)

            font = kwargs.get("font")
            fg = kwargs.get("fg")
            bg = kwargs.get("bg")

            lbl_icon = tk.Label(inner, text=icon_char, font=font, fg=fg, bg=bg)
            lbl_text = tk.Label(inner, text=label_text, font=font, fg=fg, bg=bg)
            lbl_icon.pack(side=tk.LEFT, padx=(padx, 2), pady=(0, 4), anchor=tk.CENTER)
            lbl_text.pack(side=tk.LEFT, padx=(0, padx), anchor=tk.CENTER)

            def on_enter(e):
                frame.config(bg=active_bg)
                inner.config(bg=active_bg)
                lbl_icon.config(bg=active_bg)
                lbl_text.config(bg=active_bg)

            def on_leave(e):
                try:
                    if self.focus_get() is frame:
                        return
                except Exception:
                    pass
                frame.config(bg=bg)
                inner.config(bg=bg)
                lbl_icon.config(bg=bg)
                lbl_text.config(bg=bg)

            for w in (frame, inner, lbl_icon, lbl_text):
                w.bind("<Enter>", on_enter)
                w.bind("<Leave>", on_leave)
                if cmd:
                    w.bind("<Button-1>", lambda e: cmd())
            bind_flat_button_keyboard(frame, (frame, inner, lbl_icon, lbl_text), bg, active_bg, cmd, parent_bg=parent["bg"])
            return frame

        orig_bg = kwargs.get("bg")
        lbl = tk.Label(parent, pady=pady, padx=padx, **kwargs)
        lbl.bind("<Enter>", lambda e, l=lbl, c=active_bg: l.config(bg=c))
        def _lbl_leave(e, l=lbl, c=orig_bg):
            try:
                if self.focus_get() is l:
                    return
            except Exception:
                pass
            l.config(bg=c)
        lbl.bind("<Leave>", _lbl_leave)
        if cmd:
            lbl.bind("<Button-1>", lambda e, c=cmd: c())
        bind_flat_button_keyboard(lbl, (lbl,), orig_bg, active_bg, cmd, parent_bg=parent["bg"])
        return lbl

    menubar = tk.Menu(self)

    file_menu = tk.Menu(menubar, tearoff=0)
    file_menu.add_command(
        label=_("Thoát (Exit)"),
        command=self.on_close_window if is_qs and hasattr(self, "on_close_window") else self.destroy,
    )
    menubar.add_cascade(label=_("File"), menu=file_menu)

    options_menu = tk.Menu(menubar, tearoff=0)
    password_menu = tk.Menu(options_menu, tearoff=0)
    password_menu.add_radiobutton(
        label=_("4 chữ số"),
        variable=self.pass_type_var, value=_("4 chữ số"),
        command=self.refresh_password,
    )
    password_menu.add_radiobutton(
        label=_("5 chữ số"),
        variable=self.pass_type_var, value=_("5 chữ số"),
        command=self.refresh_password,
    )
    password_menu.add_radiobutton(
        label=_("8 ký tự (chữ + số)"),
        variable=self.pass_type_var, value=_("8 ký tự (chữ + số)"),
        command=self.refresh_password,
    )
    if not is_qs:
        password_menu.add_separator()
        password_menu.add_command(
            label=_("Cài mật khẩu cố định..."),
            command=self.open_set_fixed_password_dialog,
        )
    options_menu.add_cascade(label=_("Mật khẩu (Password)"), menu=password_menu)
    options_menu.add_separator()
    if not is_qs:
        options_menu.add_checkbutton(
            label=_("Chạy khi mở máy (Run on Startup)"),
            variable=self.startup_var,
            command=self.toggle_startup,
        )
        options_menu.add_command(
            label=_("Cài Zalo / Điện thoại"),
            command=self.open_set_zalo_phone_dialog,
        )
        options_menu.add_separator()
    options_menu.add_command(
        label=_("Cài đặt máy chủ..."),
        command=self.show_server_settings_dialog,
    )
    options_menu.add_separator()

    # Submenu: Logs
    logs_menu = tk.Menu(options_menu, tearoff=0)
    logs_menu.add_command(label=_("Mở thư mục Logs"), command=self.open_logs_folder)
    logs_menu.add_command(label=_("Xóa Logs..."), command=self.clear_logs_action)
    logs_menu.add_command(label=_("Xóa tệp tạm..."), command=self.clear_temp_action)
    options_menu.add_cascade(label=_("Nhật ký (Logs)"), menu=logs_menu)
    options_menu.add_separator()

    lang_menu = tk.Menu(options_menu, tearoff=0)
    langs = get_available_languages()
    for l in langs:
        lang_menu.add_radiobutton(
            label=get_language_name(l),
            variable=self.current_lang,
            value=l,
            command=self.change_language,
        )
    lang_menu.add_separator()
    lang_menu.add_command(label=_("Xuất tệp ngôn ngữ mẫu..."), command=self.export_lang_template)
    lang_menu.add_command(label=_("Ngôn ngữ riêng của bạn"), command=self.import_custom_language)
    options_menu.add_cascade(label=_("Ngôn ngữ (Language)"), menu=lang_menu)
    options_menu.add_separator()

    theme_menu = tk.Menu(options_menu, tearoff=0)
    theme_menu.add_radiobutton(label=_("Sáng"), variable=self.current_theme, value="light", command=self.change_theme)
    theme_menu.add_radiobutton(label=_("Tối"), variable=self.current_theme, value="dark", command=self.change_theme)
    theme_menu.add_radiobutton(label=_("Xám"), variable=self.current_theme, value="gray", command=self.change_theme)
    theme_menu.add_radiobutton(label=_("Hồng"), variable=self.current_theme, value="pink", command=self.change_theme)
    theme_menu.add_radiobutton(label=_("Tím"), variable=self.current_theme, value="purple", command=self.change_theme)
    theme_menu.add_radiobutton(label=_("Pha lê"), variable=self.current_theme, value="crystal", command=self.change_theme)
    theme_menu.add_radiobutton(label=_("Cam"), variable=self.current_theme, value="orange", command=self.change_theme)
    theme_menu.add_radiobutton(label=_("Đỏ"), variable=self.current_theme, value="red", command=self.change_theme)
    theme_menu.add_radiobutton(label=_("Neon"), variable=self.current_theme, value="neon", command=self.change_theme)
    theme_menu.add_radiobutton(label=_("Space"), variable=self.current_theme, value="space", command=self.change_theme)
    theme_menu.add_radiobutton(label=_("Cyber"), variable=self.current_theme, value="cyber", command=self.change_theme)
    theme_menu.add_radiobutton(label=_("Mocha"), variable=self.current_theme, value="mocha", command=self.change_theme)
    theme_menu.add_separator()
    theme_menu.add_radiobutton(label=_("Tùy chỉnh"), variable=self.current_theme, value="custom", command=self.change_theme)
    options_menu.add_cascade(label=_("Giao diện"), menu=theme_menu)
    menubar.add_cascade(label=_("Options"), menu=options_menu)

    help_menu = tk.Menu(menubar, tearoff=0)
    help_menu.add_command(label=_("Zalo"), command=self.open_zalo)
    help_menu.add_command(label=_("Điện thoại"), command=self.open_phone_dialog)
    help_menu.add_command(label=_("About"), command=self.show_about_dialog)
    menubar.add_cascade(label=_("Help"), menu=help_menu)
    self.config(menu=menubar)

    try:
        from gui.ctk_ui import CTK_AVAILABLE, build_host_window_ctk
    except Exception:
        CTK_AVAILABLE = False
    if CTK_AVAILABLE:
        _before = set(self.winfo_children())
        try:
            if build_host_window_ctk(self, E, APP_FONT_NAME):
                return
        except Exception as _ctk_err:
            print(f"[Host UI] CustomTkinter lỗi, dùng giao diện cũ: {type(_ctk_err).__name__}: {_ctk_err}")
            for _w in set(self.winfo_children()) - _before:
                try:
                    _w.destroy()
                except Exception:
                    pass

    status_bar = tk.Frame(self, bg=self.entry_bg, height=28)
    status_bar.pack(side=tk.BOTTOM, fill=tk.X)
    status_bar.pack_propagate(False)
    self.lbl_status_dot = tk.Label(
        status_bar, text="●",
        font=(APP_FONT_NAME, 10, "bold"), fg="#F39C12", bg=self.entry_bg,
    )
    self.lbl_status_dot.pack(side=tk.LEFT, padx=(10, 4), pady=2)
    self.lbl_status = tk.Label(
        status_bar, textvariable=self.status_var,
        font=(APP_FONT_NAME, 8, "italic"), fg="#8A8A9A", bg=self.entry_bg, anchor=tk.W,
    )
    self.lbl_status.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 10), pady=2)

    header_text = _("EASY QUICKSUPPORT") if is_qs else _("P2P REMOTE HOST")
    header = tk.Label(
        self, text=header_text,
        font=(APP_FONT_NAME, 16, "bold"), fg=self.btn_color, bg=self.bg_color,
    )
    header.pack(fill=tk.X, padx=18, pady=(14, 2 if is_qs else 12))
    self.header_label = header

    if is_qs:
        sub_header = tk.Label(
            self,
            text=_("Hỗ trợ từ xa tức thì — Đóng cửa sổ để kết thúc phiên"),
            font=(APP_FONT_NAME, 8, "italic"),
            fg=self.text_gray,
            bg=self.bg_color,
        )
        sub_header.pack(fill=tk.X, padx=18, pady=(0, 10))

    panel = tk.Frame(self, bg=self.card_color, bd=0, relief=tk.FLAT)
    self._left_panel = panel
    panel.pack(fill=tk.X, expand=False, padx=18, pady=(0, 8))

    lbl_allow = tk.Label(
        panel, text=_("CHO PHÉP ĐIỀU KHIỂN"),
        font=(APP_FONT_NAME, 11, "bold"), fg=self.btn_color, bg=self.card_color,
    )
    lbl_allow.pack(fill=tk.X, pady=(14, 10))

    tk.Label(
        panel, text=_("ID của bạn:") if is_qs else _("Mã ID của bạn:"),
        font=(APP_FONT_NAME, 9), fg=self.text_gray, bg=self.card_color,
    ).pack(fill=tk.X, anchor=tk.W, padx=18)

    id_frame = tk.Frame(panel, bg=self.card_color)
    self._id_frame = id_frame
    id_frame.pack(fill=tk.X, padx=18, pady=(5, 12))

    self.my_id_label = tk.Label(
        id_frame, text=self.my_id_formatted,
        font=(APP_FONT_NAME, 16, "bold"), fg=self.text_white, bg=self.entry_bg, bd=0, height=1,
    )
    self.my_id_label.pack(side=tk.LEFT, fill=tk.X, expand=True)

    copy_id_btn = create_flat_button(
        id_frame, text=E("📋"), font=EMOJI_FONT_10, fg=self.text_white,
        bg=self.btn_color, activebackground=self.btn_hover, padx=2, pady=1, width=3,
        command=lambda: self.copy_to_clipboard(self.my_id_formatted),
    )
    copy_id_btn.pack(side=tk.RIGHT, padx=(5, 0))
    ToolTip(copy_id_btn, _("Sao chép"))

    tk.Label(
        panel, text=_("Mật khẩu tạm thời:") if is_qs else _("Mật khẩu kết nối:"),
        font=(APP_FONT_NAME, 9), fg=self.text_gray, bg=self.card_color,
    ).pack(fill=tk.X, anchor=tk.W, padx=18)

    pass_frame = tk.Frame(panel, bg=self.card_color)
    self._pass_frame = pass_frame
    pass_frame.pack(fill=tk.X, padx=18, pady=(5, 8 if is_qs else 5))

    self.my_pass_label = tk.Label(
        pass_frame, text=self.my_password,
        font=(APP_FONT_NAME, 16, "bold"), fg=self.text_white, bg=self.entry_bg, bd=0,
    )
    self.my_pass_label.pack(side=tk.LEFT, fill=tk.X, expand=True)

    copy_pass_btn = create_flat_button(
        pass_frame, text=E("📋"), font=EMOJI_FONT_10, fg=self.text_white,
        bg=self.btn_color, activebackground=self.btn_hover, padx=2, pady=1, width=3,
        command=lambda: self.copy_to_clipboard(self.my_password),
    )
    copy_pass_btn.pack(side=tk.RIGHT, padx=(5, 0))
    ToolTip(copy_pass_btn, _("Sao chép"))

    refresh_btn = create_flat_button(
        pass_frame, text="↻", font=(APP_FONT_NAME, 10, "bold"), fg=self.text_white,
        bg=self.btn_color, activebackground=self.btn_hover, padx=2, pady=1, width=3,
        command=self.refresh_password,
    )
    refresh_btn.pack(side=tk.RIGHT, padx=(5, 0))
    ToolTip(refresh_btn, _("Đổi mật khẩu"))

    self.fixed_pass_indicator = tk.Label(
        panel, text="", font=(APP_FONT_NAME, 8, "italic"), fg="#2ECC71", bg=self.card_color,
    )
    if not is_qs:
        self.fixed_pass_indicator.pack(fill=tk.X, anchor=tk.W, padx=18, pady=0)
        self.update_fixed_password_indicator()

    copy_all_btn = create_flat_button(
        panel, text=E(_("📋 Sao chép cả ID & Mật khẩu")), font=EMOJI_FONT_BOLD,
        fg=self.text_white, bg=self.btn_color, activebackground=self.btn_hover,
        command=self.copy_id_and_password,
    )
    copy_all_btn.pack(side=tk.TOP, padx=18, fill=tk.X, pady=(4, 14 if is_qs else 6))

    nav_widgets = [copy_all_btn]
    if not is_qs:
        fixed_btn = create_flat_button(
            panel, text=_("Cài mật khẩu cố định..."), font=EMOJI_FONT_BOLD,
            fg=self.text_white, bg="#5B2C8E", activebackground="#7B3FA8",
            command=self.open_set_fixed_password_dialog,
        )
        fixed_btn.pack(side=tk.TOP, padx=18, fill=tk.X, pady=(0, 8))

        startup_chk = tk.Checkbutton(
            panel,
            text=_("Chạy khi mở máy (Run on Startup)"),
            variable=self.startup_var,
            command=self.toggle_startup,
            font=(APP_FONT_NAME, 9),
            fg=self.text_white,
            bg=self.card_color,
            selectcolor=self.entry_bg,
            activebackground=self.card_color,
            activeforeground=self.text_white,
            highlightthickness=0,
            bd=0,
            anchor=tk.W,
        )
        startup_chk.pack(fill=tk.X, anchor=tk.W, padx=16, pady=(0, 8))
        nav_widgets.extend([fixed_btn, startup_chk])

    nav_widgets.extend([copy_id_btn, refresh_btn, copy_pass_btn])
    setup_panel_keyboard_nav(
        self,
        nav_widgets,
        default_focus=copy_all_btn,
    )

    # Khung hiển thị phiên đang điều khiển trực tiếp kiểu TeamViewer QuickSupport
    self._qs_session_frame = tk.Frame(self, bg=self.card_color, bd=1, relief=tk.SOLID, highlightthickness=1, highlightbackground="#2ECC71")
    self._qs_session_lbl = tk.Label(
        self._qs_session_frame,
        text="",
        font=(APP_FONT_NAME, 9, "bold"),
        fg="#2ECC71",
        bg=self.card_color,
        wraplength=320,
        justify=tk.CENTER,
    )
    self._qs_session_lbl.pack(fill=tk.X, padx=12, pady=(10, 6))
    self._qs_disconnect_btn = create_flat_button(
        self._qs_session_frame,
        text=E(_("❌ Kết thúc phiên hỗ trợ")),
        font=EMOJI_FONT_BOLD,
        fg="#FFFFFF",
        bg="#D9534F",
        activebackground="#C9302C",
        command=lambda: self.disconnect_all_active_clients(rotate_password=True) if hasattr(self, "disconnect_all_active_clients") else None,
    )
    self._qs_disconnect_btn.pack(fill=tk.X, padx=18, pady=(0, 10))

    # Stubs only — real Tk Entry/Button steal OLE clipboard and break remote paste.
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

        def _on_host_ui_expose(e=None):
            if hasattr(self, "apply_anti_white_box_styles"):
                self.apply_anti_white_box_styles()
            if hasattr(self, "force_repaint"):
                self.force_repaint()

        try:
            self.bind("<FocusIn>", _on_host_ui_expose, add="+")
            self.bind("<Visibility>", _on_host_ui_expose, add="+")
            self.bind("<Map>", _on_host_ui_expose, add="+")
            panel.bind("<Enter>", _on_host_ui_expose, add="+")
        except Exception:
            pass

        def _periodic_host_refresh():
            try:
                if self.state() != "withdrawn" and self.state() != "iconic":
                    if hasattr(self, "apply_anti_white_box_styles"):
                        self.apply_anti_white_box_styles()
                    if hasattr(self, "force_repaint"):
                        self.force_repaint()
            except Exception:
                pass
            try:
                self.after(2000, _periodic_host_refresh)
            except Exception:
                pass

        self.after(300, _periodic_host_refresh)
