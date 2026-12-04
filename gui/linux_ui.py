import tkinter as tk
import sys
from core.i18n import _, get_available_languages, get_language_name
from gui.components import ToolTip, bind_flat_button_keyboard, setup_panel_keyboard_nav

def E(text):
    if sys.platform == "darwin":
        return text
    import platform
    if sys.platform != "win32" or platform.release() in ["7", "8", "8.1"]:
        mapping = {
            "📋": "▣", "📁": "≡", "📡": "⌂", "🔧": "¤",
            "🔄": "↻", "🔍": "⌕", "➕": "+", "❌": "✕"
        }
        for k, v in mapping.items():
            text = text.replace(k, v)
    return text

def setup_linux_ui(self):
    if getattr(self, "is_host_only", False):
        from gui.host_ui import setup_host_ui
        setup_host_ui(self)
        return
    APP_FONT_NAME = "Segoe UI" if sys.platform == "win32" else ("Helvetica" if sys.platform == "darwin" else "DejaVu Sans")
    EMOJI_FONT_10 = (APP_FONT_NAME, 10)
    EMOJI_FONT_BOLD = (APP_FONT_NAME, 9, "bold")
    EMOJI_FONT = (APP_FONT_NAME, 9)
    EMOJI_FONT_LARGE = (APP_FONT_NAME, 12, "bold")

    def setup_ui(self):
        def create_flat_button(parent, **kwargs):
            cmd = kwargs.pop('command', None)
            active_bg = kwargs.pop('activebackground', kwargs.get('bg'))
            kwargs.pop('relief', None)
            kwargs.pop('bd', None)
            kwargs.pop('highlightthickness', None)
            kwargs.pop('highlightbackground', None)
            if 'cursor' not in kwargs:
                kwargs['cursor'] = 'hand2'
            pady = kwargs.pop('pady', 5)
            padx = kwargs.pop('padx', 5)
            
            text = kwargs.get('text', '')
            if text and len(text) > 2 and text[0] in ['📋', '📁', '📡', '🔧', '🔄', '🔍', '➕', '❌', '❐', '≡', '⌂', '¤', '↻', '⌕']:
                icon_char = text[0]
                label_text = text[1:].strip()
                kwargs.pop('text')
                
                frame = tk.Frame(parent, bg=kwargs.get('bg'), cursor=kwargs.get('cursor'))
                inner = tk.Frame(frame, bg=kwargs.get('bg'), cursor=kwargs.get('cursor'))
                inner.pack(expand=True, pady=pady)
                
                font = kwargs.get('font')
                fg = kwargs.get('fg')
                bg = kwargs.get('bg')
                
                lbl_icon = tk.Label(inner, text=icon_char, font=font, fg=fg, bg=bg)
                lbl_text = tk.Label(inner, text=label_text, font=font, fg=fg, bg=bg)
                
                if icon_char in ['📁', '≡']:
                    icon_pady = (0, 2)
                elif icon_char in ['📡', '⌂']:
                    icon_pady = (0, 0)
                else:
                    icon_pady = (2, 0)
                lbl_icon.pack(side=tk.LEFT, padx=(padx, 2), pady=icon_pady, anchor=tk.CENTER)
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
                    
                frame.bind("<Enter>", on_enter)
                inner.bind("<Enter>", on_enter)
                lbl_icon.bind("<Enter>", on_enter)
                lbl_text.bind("<Enter>", on_enter)
                frame.bind("<Leave>", on_leave)
                inner.bind("<Leave>", on_leave)
                lbl_icon.bind("<Leave>", on_leave)
                lbl_text.bind("<Leave>", on_leave)
                
                if cmd:
                    frame.bind("<Button-1>", lambda e: cmd())
                    inner.bind("<Button-1>", lambda e: cmd())
                    lbl_icon.bind("<Button-1>", lambda e: cmd())
                    lbl_text.bind("<Button-1>", lambda e: cmd())
                bind_flat_button_keyboard(frame, (frame, inner, lbl_icon, lbl_text), bg, active_bg, cmd, parent_bg=parent["bg"])
                return frame

            orig_bg = kwargs.get('bg')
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

        # Setup Window Menu Bar (themed to match dark/light app palette on Linux)
        def _style_linux_menu(m):
            try:
                c = str(self.btn_color or "#00ADB5").lstrip("#")
                lum = (0.299 * int(c[0:2], 16) + 0.587 * int(c[2:4], 16) + 0.114 * int(c[4:6], 16)) if len(c) == 6 else 100
                act_fg = "#0F172A" if lum > 160 else "#FFFFFF"
                m.configure(
                    bg=self.card_color,
                    fg=self.text_white,
                    activebackground=self.btn_color,
                    activeforeground=act_fg,
                    selectcolor=self.btn_color,
                    bd=0,
                    relief=tk.FLAT,
                    activeborderwidth=0,
                    font=(APP_FONT_NAME, 10),
                )
            except Exception:
                pass
            return m

        menubar = _style_linux_menu(tk.Menu(self, bd=0, relief=tk.FLAT))
        
        # 1. File Menu
        file_menu = _style_linux_menu(tk.Menu(menubar, tearoff=0))
        file_menu.add_command(label=_("Danh sách (Saved Computers)"), command=self.show_saved_computers_dialog)
        file_menu.add_command(label=E(_("Máy tính mạng LAN & VPN")), command=self.show_lan_computers_dialog)
        file_menu.add_separator()
        # Submenu: Nhập khẩu
        import_menu = _style_linux_menu(tk.Menu(file_menu, tearoff=0))
        import_menu.add_command(label=_("Danh sách máy tính chính"), command=self.import_saved_computers)
        import_menu.add_command(label=_("Máy tính mạng LAN & VPN"), command=self.import_lan_computers)
        file_menu.add_cascade(label=_("Nhập khẩu (Import)"), menu=import_menu)

        # Submenu: Xuất khẩu
        export_menu = _style_linux_menu(tk.Menu(file_menu, tearoff=0))
        export_menu.add_command(label=_("Danh sách máy tính chính"), command=self.export_saved_computers)
        export_menu.add_command(label=_("Máy tính mạng LAN & VPN"), command=self.export_lan_computers)
        file_menu.add_cascade(label=_("Xuất khẩu (Export)"), menu=export_menu)
        file_menu.add_separator()
        file_menu.add_command(label=_("Thoát (Exit)"), command=self.destroy)
        menubar.add_cascade(label=_("File"), menu=file_menu)
        
        # 2. Options Menu
        options_menu = _style_linux_menu(tk.Menu(menubar, tearoff=0))

        # Submenu: Password type
        password_menu = _style_linux_menu(tk.Menu(options_menu, tearoff=0))
        password_menu.add_radiobutton(
            label=_("4 chữ số"),
            variable=self.pass_type_var, value=_("4 chữ số"),
            command=self.refresh_password
        )
        password_menu.add_radiobutton(
            label=_("5 chữ số"),
            variable=self.pass_type_var, value=_("5 chữ số"),
            command=self.refresh_password
        )
        password_menu.add_radiobutton(
            label=_("8 ký tự (chữ + số)"),
            variable=self.pass_type_var, value=_("8 ký tự (chữ + số)"),
            command=self.refresh_password
        )
        password_menu.add_separator()
        password_menu.add_command(
            label=_("Cài mật khẩu cố định..."),
            command=self.open_set_fixed_password_dialog
        )
        options_menu.add_cascade(label=_("Mật khẩu (Password)"), menu=password_menu)
        options_menu.add_separator()
        options_menu.add_checkbutton(
            label=_("Chạy khi mở máy (Run on Startup)"),
            variable=self.startup_var,
            command=self.toggle_startup
        )
        options_menu.add_command(
            label=_("Cài Zalo / Điện thoại"),
            command=self.open_set_zalo_phone_dialog
        )
        options_menu.add_separator()
        options_menu.add_command(
            label=_("Cài đặt máy chủ..."),
            command=self.show_server_settings_dialog
        )
        if sys.platform == "darwin":
            options_menu.add_separator()
            options_menu.add_command(
                label=_("Sửa lỗi quyền macOS..."),
                command=self.fix_mac_permissions
            )
        options_menu.add_separator()
        
        # Submenu: Logs
        logs_menu = _style_linux_menu(tk.Menu(options_menu, tearoff=0))
        logs_menu.add_command(label=_("Mở thư mục Logs"), command=self.open_logs_folder)
        logs_menu.add_command(label=_("Xóa Logs..."), command=self.clear_logs_action)
        logs_menu.add_command(label=_("Xóa tệp tạm..."), command=self.clear_temp_action)
        options_menu.add_cascade(label=_("Nhật ký (Logs)"), menu=logs_menu)
        options_menu.add_separator()
        
        
        # Submenu: Language
        lang_menu = _style_linux_menu(tk.Menu(options_menu, tearoff=0))
        langs = get_available_languages()
        for l in langs:
            lang_menu.add_radiobutton(label=get_language_name(l), variable=self.current_lang, value=l, command=self.change_language)
        
        # Export template
        lang_menu.add_separator()
        lang_menu.add_command(label=_("Xuất tệp ngôn ngữ mẫu..."), command=self.export_lang_template)
        lang_menu.add_command(label=_("Ngôn ngữ riêng của bạn"), command=self.import_custom_language)
        options_menu.add_cascade(label=_("Ngôn ngữ (Language)"), menu=lang_menu) # Tạm thay thế
        options_menu.add_separator()

        # Submenu: Image Quality Mode
        quality_menu = _style_linux_menu(tk.Menu(options_menu, tearoff=0))
        quality_menu.add_radiobutton(label=_("Chất lượng 4K"), variable=self.quality_mode, value="quality", command=self.save_window_position)
        quality_menu.add_radiobutton(label=_("Tốc độ"), variable=self.quality_mode, value="speed", command=self.save_window_position)
        options_menu.add_cascade(label=_("Chất lượng hình ảnh"), menu=quality_menu)
        options_menu.add_separator()

        # Submenu: Theme
        theme_menu = _style_linux_menu(tk.Menu(options_menu, tearoff=0))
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
        
        # 3. Help Menu
        help_menu = _style_linux_menu(tk.Menu(menubar, tearoff=0))
        help_menu.add_command(label=_("Zalo"), command=self.open_zalo)
        help_menu.add_command(label=_("Điện thoại"), command=self.open_phone_dialog)
        help_menu.add_command(label=_("About"), command=self.show_about_dialog)
        menubar.add_cascade(label=_("Help"), menu=help_menu)
        
        self.config(menu=menubar)

        try:
            from gui.ctk_ui import CTK_AVAILABLE, build_main_window_ctk
        except Exception:
            CTK_AVAILABLE = False
        if CTK_AVAILABLE:
            _before = set(self.winfo_children())
            try:
                if build_main_window_ctk(self, E, APP_FONT_NAME):
                    return
            except Exception as _ctk_err:
                print(f"[Linux UI] CustomTkinter lỗi, dùng giao diện cũ: {type(_ctk_err).__name__}: {_ctk_err}")
                for _w in set(self.winfo_children()) - _before:
                    try:
                        _w.destroy()
                    except Exception:
                        pass
        

        # Header Label
        header = tk.Label(self, text=_("P2P REMOTE DESKTOP"), font=(APP_FONT_NAME, 16, "bold"), fg=self.btn_color, bg=self.bg_color)
        header.pack(pady=(15, 5))
        
        # Sub-header
        subheader = tk.Label(self, text=_("Điều khiển trực tuyến máy tính bằng HWID"), font=(APP_FONT_NAME, 9, "italic"), fg=self.text_gray, bg=self.bg_color)
        subheader.pack(pady=(0, 15))
        
        # Main Panels Container
        container = tk.Frame(self, bg=self.bg_color)
        self._main_container = container
        container.pack(fill=tk.BOTH, expand=True, padx=20)
        
        # LEFT PANEL: Allow Remote Control
        left_panel = tk.Frame(container, bg=self.card_color, bd=0, relief=tk.FLAT)
        self._left_panel = left_panel
        left_panel.place(relx=0.0, rely=0.0, relwidth=0.47, relheight=1.0)
        
        lbl_allow = tk.Label(left_panel, text=_("CHO PHÉP ĐIỀU KHIỂN"), font=(APP_FONT_NAME, 11, "bold"), fg=self.btn_color, bg=self.card_color)
        lbl_allow.pack(pady=(15, 10))
        
        lbl_id = tk.Label(left_panel, text=_("Mã ID của bạn:"), font=(APP_FONT_NAME, 9), fg=self.text_gray, bg=self.card_color)
        lbl_id.pack(anchor=tk.W, padx=20)
        
        id_frame = tk.Frame(left_panel, bg=self.card_color)
        self._id_frame = id_frame
        id_frame.pack(fill=tk.X, padx=20, pady=(5, 12))
        
        id_lbl_bg = tk.Frame(id_frame, bg=self.entry_bg)
        id_lbl_bg.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.my_id_label = tk.Label(id_lbl_bg, text=self.my_id_formatted, font=(APP_FONT_NAME, 16, "bold"), fg=self.text_white, bg=self.entry_bg, bd=0)
        self.my_id_label.pack(side=tk.LEFT, fill=tk.X, expand=True, pady=(8, 0))
        
        copy_id_btn = create_flat_button(id_frame, text=E("📋"), font=EMOJI_FONT_10, fg=self.text_white, bg=self.btn_color, activebackground=self.btn_hover, padx=2, pady=5, width=3, command=lambda: self.copy_to_clipboard(self.my_id_formatted))
        copy_id_btn.pack(side=tk.RIGHT, padx=(5, 0))
        ToolTip(copy_id_btn, _("Sao chép"))
        
        lbl_pass = tk.Label(left_panel, text=_("Mật khẩu kết nối:"), font=(APP_FONT_NAME, 9), fg=self.text_gray, bg=self.card_color)
        lbl_pass.pack(anchor=tk.W, padx=20)
        
        pass_frame = tk.Frame(left_panel, bg=self.card_color)
        self._pass_frame = pass_frame
        pass_frame.pack(fill=tk.X, padx=20, pady=(5, 5))
        
        pass_lbl_bg = tk.Frame(pass_frame, bg=self.entry_bg)
        pass_lbl_bg.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.my_pass_label = tk.Label(pass_lbl_bg, text=self.my_password, font=(APP_FONT_NAME, 16, "bold"), fg=self.text_white, bg=self.entry_bg, bd=0)
        self.my_pass_label.pack(side=tk.LEFT, fill=tk.X, expand=True, pady=(8, 0))
        
        copy_pass_btn = create_flat_button(pass_frame, text=E("📋"), font=EMOJI_FONT_10, fg=self.text_white, bg=self.btn_color, activebackground=self.btn_hover, padx=2, pady=5, width=3, command=lambda: self.copy_to_clipboard(self.my_password))
        copy_pass_btn.pack(side=tk.RIGHT, padx=(5, 0))
        ToolTip(copy_pass_btn, _("Sao chép"))
        
        refresh_btn = create_flat_button(pass_frame, text="↻", font=(APP_FONT_NAME, 10, "bold"), fg=self.text_white, bg=self.btn_color, activebackground=self.btn_hover, padx=2, pady=5, width=3, command=self.refresh_password)
        refresh_btn.pack(side=tk.RIGHT, padx=(5, 0))
        ToolTip(refresh_btn, _("Đổi mật khẩu"))

        # Button to Copy both ID & Password at once
        copy_all_btn = create_flat_button(left_panel, text=E(_("📋 Sao chép cả ID & Mật khẩu")), font=EMOJI_FONT_BOLD, fg=self.text_white, bg=self.btn_color, activebackground=self.btn_hover, command=self.copy_id_and_password)
        copy_all_btn.pack(side=tk.TOP, padx=20, fill=tk.X, pady=(6, 0))

        # Nhãn hiển thị trạng thái mật khẩu cố định (nằm dưới nút Sao chép cả ID & Mật khẩu)
        self.fixed_pass_indicator = tk.Label(left_panel, text="", font=(APP_FONT_NAME, 8, "italic"), fg="#2ECC71", bg=self.card_color)
        self.fixed_pass_indicator.pack(side=tk.TOP, anchor=tk.W, padx=20, pady=(4, 4))
        self.update_fixed_password_indicator()

        # Nút gọi Danh sách máy tính đã lưu
        saved_list_btn = create_flat_button(left_panel, text=E(_("📁 Danh sách máy tính đã lưu")), font=EMOJI_FONT_BOLD, fg="#FFFFFF", bg="#5B2C8E", activebackground="#7B3FA8", pady=3, command=self.show_saved_computers_dialog)
        saved_list_btn.pack(side=tk.TOP, padx=20, fill=tk.X, pady=(0, 10))
        
        # RIGHT PANEL: Control Remote Computer
        right_panel = tk.Frame(container, bg=self.card_color, bd=0, relief=tk.FLAT)
        self._right_panel = right_panel
        right_panel.place(relx=0.53, rely=0.0, relwidth=0.47, relheight=1.0)
        
        lbl_control = tk.Label(right_panel, text=_("ĐIỀU KHIỂN ĐỐI TÁC"), font=(APP_FONT_NAME, 11, "bold"), fg=self.btn_color, bg=self.card_color)
        lbl_control.pack(pady=(15, 10))
        
        lbl_p_id = tk.Label(right_panel, text=_("Nhập ID đối tác:"), font=(APP_FONT_NAME, 9), fg=self.text_gray, bg=self.card_color)
        lbl_p_id.pack(anchor=tk.W, padx=20)
        
        p_id_bg = tk.Frame(right_panel, bg=self.entry_bg)
        p_id_bg.pack(pady=(5, 12), padx=20, fill=tk.X)
        self.entry_p_id = tk.Entry(p_id_bg, textvariable=self.partner_id_var, font=(APP_FONT_NAME, 13), fg=self.entry_fg, bg=self.entry_bg, insertbackground=self.text_white, relief=tk.FLAT, bd=0, highlightthickness=0)
        self.entry_p_id.pack(pady=(8, 0), padx=5, fill=tk.X)
        
        lbl_p_pass = tk.Label(right_panel, text=_("Nhập Mật khẩu đối tác:"), font=(APP_FONT_NAME, 9), fg=self.text_gray, bg=self.card_color)
        lbl_p_pass.pack(anchor=tk.W, padx=20)
        
        p_pass_bg = tk.Frame(right_panel, bg=self.entry_bg)
        p_pass_bg.pack(pady=(5, 27), padx=20, fill=tk.X)
        self.entry_p_pass = tk.Entry(p_pass_bg, textvariable=self.partner_pass_var, font=(APP_FONT_NAME, 13), fg=self.entry_fg, bg=self.entry_bg, insertbackground=self.text_white, show="*", relief=tk.FLAT, bd=0, highlightthickness=0)
        self.entry_p_pass.pack(pady=(8, 0), padx=5, fill=tk.X)
        
        # Bind Enter keys to trigger Connection immediately
        self.entry_p_id.bind("<Return>", lambda event: self.click_connect())
        self.entry_p_id.bind("<KP_Enter>", lambda event: self.click_connect())
        self.entry_p_pass.bind("<Return>", lambda event: self.click_connect())
        self.entry_p_pass.bind("<KP_Enter>", lambda event: self.click_connect())
        
        # Container to hold CONNECT & ADD (+) buttons
        btn_container = tk.Frame(right_panel, bg=self.card_color)
        btn_container.pack(padx=20, fill=tk.X,pady=(4, 0))
        
        self.connect_btn = create_flat_button(btn_container, text=_("KẾT NỐI (CONNECT)"), font=(APP_FONT_NAME, 11, "bold"), fg=self.text_white, bg=self.btn_color, activebackground=self.btn_hover, padx=10, pady=6, command=self.click_connect)
        self.connect_btn.pack(side=tk.LEFT, fill=tk.X, anchor=tk.CENTER, expand=True)
        
        # Add button with a blue "+"
        self.add_partner_btn = create_flat_button(btn_container, text=E("➕"), font=EMOJI_FONT_LARGE, fg=self.text_white, bg="#007ACC", activebackground="#005A9E", width=4, command=self.add_current_partner_to_saved)
        self.add_partner_btn.pack(side=tk.RIGHT, padx=(8, 0))
        ToolTip(self.add_partner_btn, _("Thêm máy tính"))

        # LAN / VPN Computers button - Danh sách & dò tìm máy trong mạng nội bộ và VPN
        lan_btn = create_flat_button(right_panel, text=E(_("📡 Máy tính mạng LAN & VPN")), font=EMOJI_FONT_BOLD, fg="#FFFFFF", bg="#5B2C8E", activebackground="#7B3FA8", command=self.show_lan_computers_dialog)
        lan_btn.pack(side=tk.TOP, padx=20, fill=tk.X, pady=(5, 10))

        # Attach Context Menus for Copy & Paste
        _p_pass_focus = {"had": False}
        def _on_p_pass_focus_in(_e):
            if not _p_pass_focus["had"]:
                _p_pass_focus["had"] = True
                try:
                    self.entry_p_pass.after(1, lambda: self.entry_p_pass.select_range(0, tk.END) if self.entry_p_pass.winfo_exists() else None)
                except Exception:
                    pass
        def _on_p_pass_focus_out(_e):
            _p_pass_focus["had"] = False
        self.entry_p_pass.bind("<FocusIn>", _on_p_pass_focus_in, add="+")
        self.entry_p_pass.bind("<FocusOut>", _on_p_pass_focus_out, add="+")
        self.make_context_menu(self.entry_p_id)
        self.make_context_menu(self.entry_p_pass, replace_on_paste=True)
        setup_panel_keyboard_nav(
            self,
            [
                self.entry_p_id,
                self.entry_p_pass,
                self.connect_btn,
                self.add_partner_btn,
                lan_btn,
                copy_id_btn,
                refresh_btn,
                copy_pass_btn,
                copy_all_btn,
                saved_list_btn,
            ],
            default_focus=self.entry_p_id,
        )
        
        # BOTTOM STATUS BAR
        status_bar = tk.Frame(self, bg=self.entry_bg, height=25)
        status_bar.pack(side=tk.BOTTOM, fill=tk.X)
        
        self.lbl_status = tk.Label(status_bar, textvariable=self.status_var, font=(APP_FONT_NAME, 8, "italic"), fg="#8A8A9A", bg=self.entry_bg, anchor=tk.W)
        self.lbl_status.pack(fill=tk.BOTH, padx=10, pady=2)
        
        # Khởi chạy icon khay hệ thống ngay khi bật ứng dụng
        if not self.is_headless:
            self.setup_tray_icon()
            
        # Tự động gọt bỏ phần khoảng trống thừa bên dưới (chỉ áp dụng cho Linux)
        scale = self.winfo_fpixels('1i') / 96.0
        min_w = int(680 * scale)
        min_h = int(410 * scale)
        self.minsize(min_w, min_h)
        current_geom = self.geometry()
        if "+" in current_geom:
            pos = "+" + "+".join(current_geom.split("+")[1:])
            self.geometry(f"{min_w}x{min_h}{pos}")
        else:
            self.geometry(f"{min_w}x{min_h}")
    setup_ui(self)
        
    # Auto formatting spaces inside ID: "123 456 789 012"
