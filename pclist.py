"""Saved computers list: XML I/O, dialog UI, and online-status scan workers."""
import os
import sys
import json
import shutil
import time
import queue
import threading
import xml.etree.ElementTree as ET
import tkinter as tk
from tkinter import ttk, messagebox

from core.i18n import _
from core.host import encrypt_text, decrypt_text
from gui.components import (
    InfoDialog,
    _blend_hex,
    apply_group_header_style,
    attach_focus_ring,
    enhance_dialog_controls,
    ensure_canvas_widget_visible,
    ensure_expanded_group_visible,
    resolve_open_group_colors,
    set_row_selected,
    setup_dialog_keyboard,
)
from network.socket_utils import APP_KEY, send_msg

if sys.platform == "darwin":
    APP_FONT_NAME = "Helvetica"
elif sys.platform == "win32":
    APP_FONT_NAME = "Segoe UI"
else:
    APP_FONT_NAME = "DejaVu Sans"

EMOJI_FONT = (APP_FONT_NAME, 9)
EMOJI_FONT_BOLD = (APP_FONT_NAME, 9, "bold")


def E(text):
    if sys.platform == "darwin":
        return text
    import platform
    if sys.platform != "win32" or platform.release() in ["7", "8", "8.1"]:
        mapping = {
            "📋": "▣", "📁": "≡", "📡": "⌂", "🔧": "¤",
            "🔄": "↻", "🔍": "⌕", "➕": "+", "❌": "✕",
        }
        for k, v in mapping.items():
            text = text.replace(k, v)
    return text


_DATA_DIR_MIGRATED = False
_XML_FILE_LOCK = threading.RLock()
_CONFIG_FILENAMES = (
    "lan_peers.json",
    "saved_computers.xml",
    "window_config.json",
    "custom_ip_range.json",
    "session_pass.txt",
    "host_hwid.txt",
    "fm_config.json",
)


def get_app_base_dir():
    """Trả về thư mục chính của ứng dụng đang chạy (riêng QuickSupport dùng %LOCALAPPDATA%\\EasyQuickSupport)."""
    try:
        from core.config import is_quicksupport_mode, get_quicksupport_storage_dir
        if is_quicksupport_mode():
            return get_quicksupport_storage_dir()
    except Exception:
        pass
    if getattr(sys, "frozen", False) or getattr(sys, "__compiled__", False) or ("__compiled__" in globals()):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    else:
        exe_dir = os.path.dirname(os.path.abspath(__file__))

    if sys.platform != "win32" and os.path.exists("/opt/p2p_remote"):
        return "/opt/p2p_remote"
    return exe_dir


def _atomic_write_xml(tree, target_path):
    """Ghi tệp XML an toàn qua tệp tạm trong cùng thư mục để tránh hỏng/mất dữ liệu."""
    target_abs = os.path.abspath(target_path)
    parent_dir = os.path.dirname(target_abs)
    os.makedirs(parent_dir, exist_ok=True)
    tmp_path = f"{target_abs}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        tree.write(tmp_path, encoding="utf-8", xml_declaration=True)
        os.replace(tmp_path, target_abs)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass


def _bind_password_entry_ux(app_self, entry):
    """Đảm bảo khi focus lần đầu hoặc chuột phải Dán trên ô mật khẩu sẽ thay thế thay vì nối vào mật khẩu cũ."""
    state = {"had_focus": False}

    def _on_focus_in(_e):
        if not state["had_focus"]:
            state["had_focus"] = True
            try:
                entry.after(1, lambda: entry.select_range(0, tk.END) if entry.winfo_exists() else None)
            except Exception:
                pass

    def _on_focus_out(_e):
        state["had_focus"] = False

    entry.bind("<FocusIn>", _on_focus_in, add="+")
    entry.bind("<FocusOut>", _on_focus_out, add="+")
    if hasattr(app_self, "make_context_menu"):
        try:
            app_self.make_context_menu(entry, replace_on_paste=True)
        except TypeError:
            app_self.make_context_menu(entry)


def get_app_data_dir():
    """Thư mục lưu trữ toàn bộ cấu hình của ứng dụng: luôn là <app_dir>/Data thuộc thư mục chính của app."""
    global _DATA_DIR_MIGRATED
    base_dir = get_app_base_dir()
    data_dir = os.path.join(base_dir, "Data")
    try:
        os.makedirs(data_dir, exist_ok=True)
        if sys.platform != "win32":
            os.chmod(data_dir, 0o777)
    except Exception:
        pass

    if not _DATA_DIR_MIGRATED:
        _DATA_DIR_MIGRATED = True
        # Chỉ di trú từ ngay thư mục chính base_dir vào base_dir/Data (TUYỆT ĐỐI không kéo file cũ từ APPDATA)
        if base_dir and os.path.isdir(base_dir) and os.path.abspath(base_dir) != os.path.abspath(data_dir):
            for fname in _CONFIG_FILENAMES:
                old_file = os.path.join(base_dir, fname)
                if not os.path.isfile(old_file):
                    continue
                new_file = os.path.join(data_dir, fname)
                try:
                    if not os.path.exists(new_file):
                        shutil.copy2(old_file, new_file)
                        os.remove(old_file)
                    elif fname == "saved_computers.xml":
                        # Nếu Data/saved_computers.xml chỉ mới có fixed_password/zalo_phone (0 computer)
                        # còn <app_dir>/saved_computers.xml có danh sách máy tính thì gộp sang Data rồi mới xóa bản gốc
                        try:
                            old_tree = ET.parse(old_file)
                            old_root = old_tree.getroot()
                            new_tree = ET.parse(new_file)
                            new_root = new_tree.getroot()
                            if len(new_root.findall("computer")) == 0 and len(old_root.findall("computer")) > 0:
                                fp_node = new_root.find("fixed_password")
                                zp_node = new_root.find("zalo_phone")
                                if fp_node is not None and old_root.find("fixed_password") is None:
                                    old_root.insert(0, fp_node)
                                if zp_node is not None and old_root.find("zalo_phone") is None:
                                    old_root.insert(0, zp_node)
                                _atomic_write_xml(old_tree, new_file)
                            os.remove(old_file)
                        except Exception:
                            pass
                    else:
                        os.remove(old_file)
                except Exception:
                    pass

    return data_dir


def get_computers_xml_path():
    """Trả về đường dẫn duy nhất của saved_computers.xml trong thư mục chính của app (<app_dir>/Data/saved_computers.xml)."""
    return os.path.join(get_app_data_dir(), "saved_computers.xml")


def get_export_computers_xml_path():
    """Chỉ lấy file danh sách máy tính chính nằm trong thư mục chính của app (<app_dir>/Data hoặc <app_dir>)."""
    base_dir = get_app_base_dir()
    data_xml = os.path.join(base_dir, "Data", "saved_computers.xml")
    if os.path.isfile(data_xml):
        return data_xml
    root_xml = os.path.join(base_dir, "saved_computers.xml")
    if os.path.isfile(root_xml):
        return root_xml
    return data_xml


class SavedListMixin:
    """Mixin: danh sách máy đã lưu (UI + XML + quét trạng thái)."""

    def _init_saved_list_state(self):
        self.status_dots_widgets = {}
        self._saved_computers_cache = None
        self._saved_computers_mtime = None
        self._saved_list_reorder_job = None
        self._status_query_worker_started = False
        self._status_scanned = set()
        self._status_online = {}
        self._status_offline_strikes = {}
        self._saved_id_groups = {}
        self._status_fg_focus_group = None
        self._status_fg_scan_ids = None
        self._status_fg_scan_idx = 0
        self._status_ui_q = queue.Queue()
        self._saved_list_open_flag = False
        self._saved_collapsed_snapshot = set()
        self._status_ui_pump_started = False
        self._status_wake = threading.Event()

    def import_saved_computers(self):
        from tkinter import filedialog
        filepath = filedialog.askopenfilename(
            parent=self,
            title=_("Nhập khẩu danh sách máy tính chính"),
            filetypes=[("XML files", "*.xml"), ("All files", "*.*")]
        )
        if filepath:
            try:
                with _XML_FILE_LOCK:
                    imp_tree = ET.parse(filepath)
                    imp_root = imp_tree.getroot()
                    if imp_root is None or imp_root.tag != "computers":
                        raise ValueError(_("Định dạng tệp XML danh sách máy tính không hợp lệ."))

                    dest = get_computers_xml_path()
                    if os.path.abspath(filepath) != os.path.abspath(dest):
                        # Giữ lại fixed_password và zalo_phone cục bộ của máy hiện tại (nếu đã cài đặt)
                        local_fp = None
                        local_zp = None
                        if os.path.isfile(dest):
                            try:
                                cur_root = ET.parse(dest).getroot()
                                local_fp = cur_root.find("fixed_password")
                                local_zp = cur_root.find("zalo_phone")
                            except Exception:
                                pass
                        if local_fp is not None and local_fp.text:
                            old_fp = imp_root.find("fixed_password")
                            if old_fp is not None:
                                imp_root.remove(old_fp)
                            imp_root.insert(0, local_fp)
                        if local_zp is not None and local_zp.text:
                            old_zp = imp_root.find("zalo_phone")
                            if old_zp is not None:
                                imp_root.remove(old_zp)
                            idx = 1 if imp_root.find("fixed_password") is not None else 0
                            imp_root.insert(idx, local_zp)
                        if hasattr(ET, "indent"):
                            ET.indent(imp_root, space="  ")
                        _atomic_write_xml(imp_tree, dest)

                    self._saved_computers_cache = None
                    self._saved_computers_mtime = None
                    if hasattr(self, "collapsed_groups_loaded"):
                        delattr(self, "collapsed_groups_loaded")

                # Đồng bộ lại mật khẩu từ danh sách vừa nhập khẩu sang lan_peers (tránh mật khẩu cũ trong LAN đè ngược)
                self._sync_all_saved_passwords_to_lan_peers()

                if hasattr(self, 'saved_computers_dialog') and self.saved_computers_dialog and self.saved_computers_dialog.winfo_exists():
                    if hasattr(self.saved_computers_dialog, 'refresh_list_func'):
                        try:
                            self.saved_computers_dialog.refresh_list_func(force=True)
                        except Exception:
                            pass
                msg = f"{_('Đã nhập khẩu danh sách máy tính thành công!')}\n\n{_('Tệp')}: {os.path.basename(filepath)}\n{_('Đường dẫn')}: {filepath}"
                InfoDialog(self, _("Thành công"), msg, auto_close_sec=5)
            except Exception as e:
                messagebox.showerror(_("Lỗi"), f"Không thể nhập khẩu: {e}")

    def export_saved_computers(self):
        from tkinter import filedialog
        filepath = filedialog.asksaveasfilename(
            parent=self,
            title=_("Xuất khẩu danh sách máy tính chính"),
            defaultextension=".xml",
            filetypes=[("XML files", "*.xml"), ("All files", "*.*")],
            initialfile="saved_computers.xml"
        )
        if filepath:
            try:
                with _XML_FILE_LOCK:
                    # CHỈ lấy file danh sách máy tính chính nằm trong thư mục chính của app (<app_dir>/Data/saved_computers.xml)
                    src = get_export_computers_xml_path()
                    if os.path.isfile(src):
                        if os.path.abspath(src) != os.path.abspath(filepath):
                            dest_abs = os.path.abspath(filepath)
                            os.makedirs(os.path.dirname(dest_abs), exist_ok=True)
                            tmp_export = f"{dest_abs}.{os.getpid()}.tmp"
                            try:
                                shutil.copy2(src, tmp_export)
                                os.replace(tmp_export, dest_abs)
                            finally:
                                if os.path.exists(tmp_export):
                                    try:
                                        os.remove(tmp_export)
                                    except Exception:
                                        pass
                        msg = f"{_('Đã xuất khẩu danh sách máy tính thành công!')}\n\n{_('Tệp')}: {os.path.basename(filepath)}\n{_('Đường dẫn')}: {filepath}"
                        InfoDialog(self, _("Thành công"), msg, auto_close_sec=5)
                    else:
                        InfoDialog(self, _("Cảnh báo"), _("Không tìm thấy danh sách máy tính để xuất khẩu."), auto_close_sec=5)
            except Exception as e:
                messagebox.showerror(_("Lỗi"), f"Không thể xuất khẩu: {e}")

    def _sync_saved_entry_to_lan_peers(self, clean_id, password, mac=None):
        """Đồng bộ mật khẩu mới từ Danh sách máy tính chính sang lan_peers (chỉ khớp đúng ID 12 số) để tránh mật khẩu LAN cũ đè ngược."""
        if not clean_id or len(clean_id) != 12 or not password:
            return
        if not hasattr(self, "lan_peers"):
            return
        try:
            from utils.vpn_discovery import hash_password_md5
            pw_md5 = hash_password_md5(password)
            pw_enc = encrypt_text(password)
            changed = False
            lock = getattr(self, "lan_peers_lock", None)
            if lock:
                lock.acquire()
            try:
                for k, v in list(self.lan_peers.items()):
                    k_digits = "".join(ch for ch in str(k) if ch.isdigit())
                    h_digits = "".join(ch for ch in str(v.get("hwid") or "") if ch.isdigit())
                    if k_digits == clean_id or h_digits == clean_id:
                        if v.get("saved_password") != pw_md5 or v.get("lan_password_enc") != pw_enc:
                            v["saved_password"] = pw_md5
                            v["lan_password_enc"] = pw_enc
                            changed = True
                        if mac and not v.get("macs"):
                            v["macs"] = mac
                            changed = True
            finally:
                if lock:
                    lock.release()
            if changed and hasattr(self, "save_lan_peers"):
                self.save_lan_peers()
        except Exception:
            pass

    def _sync_all_saved_passwords_to_lan_peers(self):
        try:
            if not hasattr(self, "lan_peers") or not self.lan_peers:
                return
            comps = self.load_saved_computers()
            by_id = {}
            for c in comps:
                cid = "".join(ch for ch in str(c.get("id") or "") if ch.isdigit())
                if len(cid) == 12 and c.get("password"):
                    by_id[cid] = c
            if not by_id:
                return
            from utils.vpn_discovery import hash_password_md5
            changed = False
            lock = getattr(self, "lan_peers_lock", None)
            if lock:
                lock.acquire()
            try:
                for k, v in list(self.lan_peers.items()):
                    k_digits = "".join(ch for ch in str(k) if ch.isdigit())
                    h_digits = "".join(ch for ch in str(v.get("hwid") or "") if ch.isdigit())
                    sc = by_id.get(h_digits) or by_id.get(k_digits)
                    if sc:
                        pw = sc["password"]
                        pw_md5 = hash_password_md5(pw)
                        pw_enc = encrypt_text(pw)
                        if v.get("saved_password") != pw_md5 or v.get("lan_password_enc") != pw_enc:
                            v["saved_password"] = pw_md5
                            v["lan_password_enc"] = pw_enc
                            changed = True
            finally:
                if lock:
                    lock.release()
            if changed and hasattr(self, "save_lan_peers"):
                self.save_lan_peers()
        except Exception:
            pass

    def import_lan_computers(self):
        from tkinter import filedialog
        filepath = filedialog.askopenfilename(
            parent=self,
            title=_("Nhập khẩu máy tính mạng LAN & VPN"),
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")]
        )
        if filepath:
            try:
                import json
                with open(filepath, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                if not isinstance(data, dict):
                    raise ValueError(_("Định dạng tệp không hợp lệ. Tệp phải chứa dữ liệu JSON."))
                
                from utils.vpn_discovery import get_lan_peers_json_path, deduplicate_lan_peers
                dest = get_lan_peers_json_path()
                import shutil
                shutil.copy2(filepath, dest)
                
                if hasattr(self, 'lan_peers_lock') and hasattr(self, 'lan_peers'):
                    with self.lan_peers_lock:
                        self.lan_peers = deduplicate_lan_peers(dict(data))
                elif hasattr(self, 'lan_peers'):
                    self.lan_peers = deduplicate_lan_peers(dict(data))

                if hasattr(self, 'save_lan_peers'):
                    try:
                        self.save_lan_peers()
                    except Exception:
                        pass

                if hasattr(self, 'lan_computers_dialog') and self.lan_computers_dialog and self.lan_computers_dialog.winfo_exists():
                    if hasattr(self, '_lan_refresh_list_func') and self._lan_refresh_list_func:
                        try:
                            self._lan_refresh_list_func()
                        except Exception:
                            pass

                msg = f"{_('Đã nhập khẩu danh sách máy tính LAN & VPN thành công!')}\n\n{_('Tệp')}: {os.path.basename(filepath)}\n{_('Đường dẫn')}: {filepath}"
                InfoDialog(self, _("Thành công"), msg, auto_close_sec=5)
            except Exception as e:
                messagebox.showerror(_("Lỗi"), f"Không thể nhập khẩu: {e}")

    def export_lan_computers(self):
        from tkinter import filedialog
        filepath = filedialog.asksaveasfilename(
            parent=self,
            title=_("Xuất khẩu máy tính mạng LAN & VPN"),
            defaultextension=".json",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
            initialfile="lan_peers.json"
        )
        if filepath:
            try:
                if hasattr(self, 'save_lan_peers'):
                    try:
                        self.save_lan_peers()
                    except Exception:
                        pass
                from utils.vpn_discovery import get_lan_peers_json_path
                src = get_lan_peers_json_path()
                if os.path.exists(src):
                    import shutil
                    shutil.copy2(src, filepath)
                    msg = f"{_('Đã xuất khẩu danh sách máy tính LAN & VPN thành công!')}\n\n{_('Tệp')}: {os.path.basename(filepath)}\n{_('Đường dẫn')}: {filepath}"
                    InfoDialog(self, _("Thành công"), msg, auto_close_sec=5)
                elif hasattr(self, 'lan_peers') and self.lan_peers:
                    import json
                    with open(filepath, 'w', encoding='utf-8') as f:
                        json.dump(self.lan_peers, f, indent=2, ensure_ascii=False)
                    msg = f"{_('Đã xuất khẩu danh sách máy tính LAN & VPN thành công!')}\n\n{_('Tệp')}: {os.path.basename(filepath)}\n{_('Đường dẫn')}: {filepath}"
                    InfoDialog(self, _("Thành công"), msg, auto_close_sec=5)
                else:
                    InfoDialog(self, _("Cảnh báo"), _("Không tìm thấy dữ liệu máy tính LAN & VPN để xuất khẩu."), auto_close_sec=5)
            except Exception as e:
                messagebox.showerror(_("Lỗi"), f"Không thể xuất khẩu: {e}")


    def show_saved_computers_dialog(self):
        if not hasattr(self, 'collapsed_groups'):
            self.collapsed_groups = set()
        self.drag_card_id = None
        
        if hasattr(self, 'saved_computers_dialog') and self.saved_computers_dialog.winfo_exists():
            if self.saved_computers_dialog.state() == 'withdrawn':
                if hasattr(self.saved_computers_dialog, 'refresh_list_func'):
                    self.saved_computers_dialog.refresh_list_func()
                # Re-bind mousewheel khi mở lại dialog
                if hasattr(self.saved_computers_dialog, '_bind_mousewheel'):
                    self.saved_computers_dialog._bind_mousewheel()
                self.saved_computers_dialog.attributes("-alpha", 0.0)
                self.saved_computers_dialog.deiconify()
                def _show_reopen():
                    if self.saved_computers_dialog.winfo_exists():
                        self.saved_computers_dialog.attributes("-alpha", 1.0)
                        self.saved_computers_dialog.lift()
                        self.saved_computers_dialog.focus_force()
                        if hasattr(self.saved_computers_dialog, "_focus_list_initial"):
                            self.saved_computers_dialog._focus_list_initial()
                    self._sync_saved_status_ui_flags()
                self.after(50, _show_reopen)
                self._sync_saved_status_ui_flags()
                self._wake_saved_status_workers()
                return
            self.saved_computers_dialog.lift()
            self.saved_computers_dialog.focus_force()
            if hasattr(self.saved_computers_dialog, "_focus_list_initial"):
                self.saved_computers_dialog._focus_list_initial()
            self._sync_saved_status_ui_flags()
            self._wake_saved_status_workers()
            return
            
        from gui.ctk_ui import make_ctk_card, make_ctk_label, make_ctk_button, make_ctk_entry, make_ctk_dialog_header, center_toplevel_96dpi
        from gui.themes import apply_ttk_theme_styles
        _cur_theme = getattr(self, "_last_applied_theme", "")
        _is_neon = (_cur_theme == "neon")
        _is_space = (_cur_theme == "space")
        _is_cyber = (_cur_theme == "cyber")
        _is_mocha = (_cur_theme == "mocha")
        dialog = tk.Toplevel(self)
        dialog.withdraw()  # Ẩn ngay khi khởi tạo để tránh bị nháy ở góc trên bên trái màn hình
        self.saved_computers_dialog = dialog
        dialog.title(_("Danh sách Máy tính"))
        dialog.resizable(True, True)
        dialog.configure(bg=self.bg_color)
        dialog.transient(self)
        apply_ttk_theme_styles(dialog, _cur_theme)

        # Center dialog
        dialog.update_idletasks()
        w = 500
        h = 440
        x = self.winfo_x() + (self.winfo_width() - w) // 2
        y = self.winfo_y() + (self.winfo_height() - h) // 2
        dialog.geometry(f"{w}x{h}+{x}+{y}")
        dialog.minsize(440, 380)

        # Top title
        _saved_title_col = "#00F0FF" if _is_neon else ("#D8B4FE" if _is_space else ("#FFFFFF" if _is_cyber else ("#CBA6F7" if _is_mocha else self.btn_color)))
        lbl_title = make_ctk_label(dialog, text=_("DANH SÁCH MÁY TÍNH ĐÃ LƯU"), app=self, fg=_saved_title_col,
                                   bg_fallback=self.bg_color, font_size=17, bold=True)
        lbl_title.pack(pady=(14, 8))

        # Thanh Tìm kiếm bo góc
        search_frame = make_ctk_card(dialog, app=self, fg_color="transparent", corner_radius=0)
        search_frame.pack(fill=tk.X, padx=18, pady=(0, 8))

        _search_bg = "#080B1A" if _is_neon else ("#050716" if _is_space else ("#03071F" if _is_cyber else ("#2A293B" if _is_mocha else self.entry_bg)))
        _search_bd = "#7B2CBF" if _is_neon else ("#4C1D95" if _is_space else ("#7E12EB" if _is_cyber else ("#45475A" if _is_mocha else self.divider_color)))
        _search_focus = "#00F0FF" if _is_neon else ("#60A5FA" if _is_space else ("#9FEF00" if _is_cyber else ("#89DCEB" if _is_mocha else self.btn_color)))
        search_inner = make_ctk_card(search_frame, app=self, fg_color=_search_bg, corner_radius=12,
                                     border_width=2, border_color=_search_bd, height=38)
        search_inner.pack(fill=tk.X)
        search_inner.pack_propagate(False)

        lbl_search_icon = make_ctk_label(search_inner, text=E("🔍"), app=self, fg=self.text_gray,
                                         bg_fallback=_search_bg, font_size=14)
        lbl_search_icon.pack(side=tk.LEFT, padx=(12, 6))

        search_var = tk.StringVar()
        entry_search = tk.Entry(
            search_inner, textvariable=search_var, font=(APP_FONT_NAME, 10),
            fg=self.entry_fg, bg=_search_bg, bd=0, highlightthickness=0, insertbackground=self.entry_fg
        )
        entry_search.pack(side=tk.LEFT, fill=tk.X, expand=True, pady=6, padx=(0, 12))

        # Thiết lập Placeholder chuyên nghiệp
        entry_search.insert(0, _("Tìm kiếm theo tên hoặc ID..."))
        entry_search.configure(fg=self.text_gray)

        def on_focus_in(event):
            search_inner.configure(highlightbackground=_search_focus)
            if entry_search.get() == _("Tìm kiếm theo tên hoặc ID..."):
                entry_search.delete(0, tk.END)
                entry_search.configure(fg=self.entry_fg)

        def on_focus_out(event):
            search_inner.configure(highlightbackground=_search_bd)
            if entry_search.get() == "":
                entry_search.insert(0, _("Tìm kiếm theo tên hoặc ID..."))
                entry_search.configure(fg=self.text_gray)

        entry_search.bind("<FocusIn>", on_focus_in)
        entry_search.bind("<FocusOut>", on_focus_out)

        def on_search_change(*args):
            val = search_var.get()
            if val == _("Tìm kiếm theo tên hoặc ID..."):
                return
            job = getattr(dialog, "_search_job", None)
            if job:
                try:
                    dialog.after_cancel(job)
                except Exception:
                    pass
            dialog._search_job = dialog.after(180, refresh_list)

        search_var.trace_add("write", on_search_change)

        def load_computers():
            return self.load_saved_computers()

        def save_computers(lst):
            self.save_saved_computers(lst)

        # Container bo góc cho danh sách (pack ở cuối sau bottom_frame để không bị đè)
        _list_bd = "#FF3D94" if _is_neon else ("#B845FF" if _is_space else ("#E291FA" if _is_cyber else ("#45475A" if _is_mocha else self.divider_color)))
        list_container = make_ctk_card(
            dialog, app=self, fg_color=self.card_color, corner_radius=14,
            border_width=2 if (_is_neon or _is_space or _is_cyber) else 1, border_color=_list_bd
        )

        # Canvas & Scrollbar for scrollable area
        canvas = tk.Canvas(list_container, bg=self.card_color, highlightthickness=0, takefocus=1)
        scrollbar = ttk.Scrollbar(list_container, orient=tk.VERTICAL, command=canvas.yview, takefocus=0)
        scrollable_frame = tk.Frame(canvas, bg=self.card_color)
        dialog._kb_selected = None
        dialog._default_kb_focus = canvas

        canvas.bind("<FocusIn>", lambda e: list_container.config(highlightbackground=_search_focus) if e.widget is canvas else None)
        canvas.bind("<FocusOut>", lambda e: list_container.config(highlightbackground=_list_bd) if e.widget is canvas else None)

        scrollable_frame.bind(
            "<Configure>",
            lambda e: None if getattr(dialog, "_building_list", False) else canvas.configure(
                scrollregion=(0, 0, max(1, canvas.winfo_width()), max(scrollable_frame.winfo_reqheight(), canvas.winfo_height()))
            )
        )

        canvas_frame = canvas.create_window((0, 0), window=scrollable_frame, anchor=tk.NW)
        canvas.bind(
            "<Configure>",
            lambda e: canvas.itemconfig(canvas_frame, width=e.width)
        )
        canvas.configure(yscrollcommand=scrollbar.set)

        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(10, 0), pady=8)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y, padx=(0, 6), pady=8)

        # Mouse wheel support
        def _on_mousewheel(event):
            try:
                if not dialog.winfo_exists() or not canvas.winfo_exists():
                    return
                # Chỉ scroll khi con trỏ chuột nằm trong dialog
                mx, my = dialog.winfo_pointerxy()
                dx = dialog.winfo_rootx()
                dy = dialog.winfo_rooty()
                dw = dialog.winfo_width()
                dh = dialog.winfo_height()
                if dx <= mx <= dx + dw and dy <= my <= dy + dh:
                    if getattr(event, "num", None) == 4:
                        canvas.yview_scroll(-1, "units")
                    elif getattr(event, "num", None) == 5:
                        canvas.yview_scroll(1, "units")
                    elif getattr(event, "delta", 0):
                        step = -1 if sys.platform == "darwin" and event.delta > 0 else (1 if sys.platform == "darwin" else int(-1 * (event.delta / 120)))
                        canvas.yview_scroll(step, "units")
            except Exception:
                pass

        def _bind_mousewheel():
            """Gắn mousewheel binding."""
            try:
                if canvas.winfo_exists():
                    canvas.bind_all("<MouseWheel>", _on_mousewheel)
                    if sys.platform.startswith("linux"):
                        canvas.bind_all("<Button-4>", _on_mousewheel)
                        canvas.bind_all("<Button-5>", _on_mousewheel)
            except Exception:
                pass

        def _unbind_mousewheel():
            """Gỡ mousewheel binding khi dialog đóng."""
            try:
                canvas.unbind_all("<MouseWheel>")
                if sys.platform.startswith("linux"):
                    canvas.unbind_all("<Button-4>")
                    canvas.unbind_all("<Button-5>")
            except Exception:
                pass

        # Gắn lên dialog object để có thể gọi lại khi reopen
        dialog._bind_mousewheel = _bind_mousewheel
        dialog._unbind_mousewheel = _unbind_mousewheel

        # Kích hoạt scroll ngay lập tức
        _bind_mousewheel()

        def on_dialog_destroy():
            _unbind_mousewheel()
            dialog.withdraw()
            self._status_fg_focus_group = None
            self._saved_list_open_flag = False
            try:
                dialog.update_idletasks()
            except Exception:
                pass
            self._sync_saved_status_ui_flags()
            self._wake_saved_status_workers()
            try:
                if self.winfo_exists() and self.state() != "withdrawn":
                    self.lift()
                    def _ret_focus():
                        if self.winfo_exists() and self.state() != "withdrawn":
                            cand = getattr(self, "_default_kb_focus", None)
                            if cand is not None and cand.winfo_exists():
                                cand.focus_set()
                            else:
                                self.focus_force()
                    self.after(20, _ret_focus)
            except Exception:
                pass
            
        dialog.protocol("WM_DELETE_WINDOW", on_dialog_destroy)

        def connect_computer(item):
            try:
                dialog._kb_selected = ("comp", str(item.get("id") or "").replace(" ", ""), str(item.get("name") or ""))
                if hasattr(dialog, "_sync_saved_selection"):
                    dialog._sync_saved_selection(ensure_visible=False)
                if canvas.winfo_exists():
                    canvas.focus_set()
            except Exception:
                pass
            now = time.time()
            if getattr(self, '_last_saved_connect_time', 0) > now - 0.8:
                return
            self._last_saved_connect_time = now
            print(f"[PCLIST] connect_computer: {item.get('name')} ({item.get('id')})")
            self._last_autofill_partner_id = "".join(ch for ch in str(item.get("id") or "") if ch.isdigit())[:12]
            if hasattr(self, "_set_autofill_partner_pass"):
                self._set_autofill_partner_pass(item.get("password", ""))
            self.partner_id_var.set(item["id"])
            if hasattr(self, "_set_autofill_partner_pass"):
                self._set_autofill_partner_pass(item.get("password", ""))
            else:
                self.partner_pass_var.set(item["password"])
            # Giữ cửa sổ Danh sách Máy tính tiếp tục hiển thị theo yêu cầu người dùng
            # Trigger connection immediately
            self.click_connect()

        def delete_computer(item):
            if self.show_custom_question(_("Xóa máy tính"), _("Bạn có chắc muốn xóa") + f" '{item['name']}' " + _("khỏi danh sách?"), parent=dialog):
                try:
                    vis = _get_visible_list_items()
                    del_clean = item["id"].replace(" ", "")
                    del_idx = next(
                        (i for i, w in enumerate(vis) if hasattr(w, "comp_id") and w.comp_id == del_clean and getattr(w, "comp_name", "") == item["name"]),
                        None,
                    )
                    if del_idx is not None and len(vis) > 1:
                        nxt_w = vis[del_idx + 1] if del_idx + 1 < len(vis) else vis[del_idx - 1]
                        dialog._kb_selected = _item_key(nxt_w)
                except Exception:
                    pass
                dialog._pending_focus_selected = True
                computers = load_computers()
                computers = [c for c in computers if not (c["id"] == item["id"] and c["name"] == item["name"])]
                save_computers(computers)
                refresh_list()

        self.auto_scroll_job = None

        def check_auto_scroll():
            drag_id = getattr(self, 'drag_card_id', None)
            if not drag_id:
                self.auto_scroll_job = None
                return

            try:
                x, y = canvas.winfo_pointerxy()
                cy = canvas.winfo_rooty()
                ch = canvas.winfo_height()
                rel_y = y - cy
                
                if rel_y < 40:
                    canvas.yview_scroll(-1, "units")
                elif rel_y > ch - 40:
                    canvas.yview_scroll(1, "units")
                    
                self.auto_scroll_job = dialog.after(50, check_auto_scroll)
            except Exception:
                self.auto_scroll_job = None

        def on_drag_motion(event):
            drag_id = getattr(self, 'drag_card_id', None)
            if not drag_id:
                return

            # Check threshold (6px) to distinguish single click/mouse jitter from actual dragging
            start_x = getattr(self, '_drag_start_x', event.x_root)
            start_y = getattr(self, '_drag_start_y', event.y_root)
            if not getattr(self, '_is_dragging', False):
                if abs(event.x_root - start_x) < 6 and abs(event.y_root - start_y) < 6:
                    return
                self._is_dragging = True

            if not getattr(self, 'auto_scroll_job', None):
                check_auto_scroll()
            
            try:
                x, y = event.x_root, event.y_root
                target_widget = dialog.winfo_containing(x, y)
                target_group = None
                if target_widget:
                    w = target_widget
                    while w:
                        if getattr(w, 'is_group_header', False):
                            target_group = w.group_name
                            break
                        if hasattr(w, 'comp_group'):
                            target_group = w.comp_group
                            break
                        if str(w) == str(dialog):
                            break
                        parent_str = w.winfo_parent()
                        if not parent_str: break
                        w = w._nametowidget(parent_str)
                
                if scrollable_frame.winfo_exists():
                    for c in scrollable_frame.winfo_children():
                        if getattr(c, 'is_group_header', False):
                            base_h_bg = getattr(c, "_base_hdr_bg", self.card_color)
                            base_h_fg = getattr(c, "_base_hdr_fg", self.text_gray)
                            if target_group is not None and c.group_name == target_group:
                                if getattr(c, "_group_expanded", False):
                                    c.config(bg=_blend_hex(c, base_h_bg, self.btn_color, 0.25), fg=base_h_fg)
                                else:
                                    c.config(bg=_blend_hex(c, base_h_bg, self.btn_color, 0.18), fg=self.btn_color)
                            else:
                                c.config(bg=base_h_bg, fg=base_h_fg)
            except Exception:
                pass

        def on_drop(event):
            if getattr(self, 'auto_scroll_job', None):
                try:
                    dialog.after_cancel(self.auto_scroll_job)
                except Exception:
                    pass
                self.auto_scroll_job = None
                
            was_dragging = getattr(self, '_is_dragging', False)
            if was_dragging:
                try:
                    if scrollable_frame.winfo_exists():
                        open_bg, open_fg = resolve_open_group_colors(self, self.card_color, self.btn_color)
                        for c in scrollable_frame.winfo_children():
                            if getattr(c, 'is_group_header', False):
                                apply_group_header_style(
                                    c,
                                    c.group_name not in self.collapsed_groups,
                                    collapsed_bg=self.card_color,
                                    collapsed_fg=self.text_gray,
                                    open_bg=open_bg,
                                    open_fg=open_fg,
                                    accent_color=self.btn_color,
                                )
                        _sync_selection_highlight(ensure_visible=False)
                except Exception:
                    pass
            self._is_dragging = False
            drag_id = getattr(self, 'drag_card_id', None)
            comp_data = getattr(self, 'drag_comp_data', None)
            self.drag_card_id = None
            self.drag_comp_data = None
            self._drag_start_x = None
            self._drag_start_y = None
            if not drag_id: return
            
            # If user clicked without dragging, immediately connect to the computer!
            if not was_dragging:
                if comp_data:
                    connect_computer(comp_data)
                return
            
            x, y = event.x_root, event.y_root
            target_widget = dialog.winfo_containing(x, y)
            if not target_widget: return
            
            target_group = None
            w = target_widget
            while w:
                if getattr(w, 'is_group_header', False):
                    target_group = w.group_name
                    break
                if hasattr(w, 'comp_group'):
                    target_group = w.comp_group
                    break
                if str(w) == str(dialog):
                    break
                parent_str = w.winfo_parent()
                if not parent_str: break
                w = w._nametowidget(parent_str)
                
            if target_group is not None:
                comps = load_computers()
                updated = False
                for c in comps:
                    if c["id"].replace(" ", "") == drag_id:
                        if c.get("group", "").strip() != target_group:
                            c["group"] = target_group
                            updated = True
                        break
                if updated:
                    if target_group in getattr(self, "collapsed_groups", set()):
                        self.collapsed_groups.discard(target_group)
                        self.save_group_states_only()
                    dialog._kb_selected = ("comp", drag_id)
                    dialog._pending_focus_selected = True
                    save_computers(comps)
                    refresh_list()

        def rename_group_dialog(old_group_name):
            rn_win = tk.Toplevel(dialog)
            rn_win.withdraw()
            rn_win.title(_("Đổi tên nhóm"))
            rn_win.resizable(False, False)
            rn_win.configure(bg=self.bg_color)
            rn_win.transient(dialog)
            rn_win.grab_set()

            card_rn = make_ctk_card(rn_win, app=self, corner_radius=14)
            card_rn.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

            make_ctk_dialog_header(card_rn, _("ĐỔI TÊN NHÓM"), app=self, variant="mauve", font_size=14, pady=(12, 4))
            display_group = old_group_name if old_group_name else _("Chưa phân nhóm")
            make_ctk_label(card_rn, text=_("Nhập tên mới cho nhóm:") + f"\n({display_group})",
                           app=self, fg=self.text_gray, font_size=12, justify=tk.CENTER).pack(pady=(2, 8), padx=16)

            entry_var = tk.StringVar(value=old_group_name)
            entry_box, entry = make_ctk_entry(card_rn, app=self, textvariable=entry_var, height=36, font_size=13)
            entry_box.pack(fill=tk.X, padx=18, pady=(0, 12))
            entry.focus()
            entry.select_range(0, tk.END)

            def do_rename():
                new_name = entry_var.get().strip()
                if new_name != old_group_name:
                    comps = load_computers()
                    for c in comps:
                        if c.get("group", "").strip() == old_group_name:
                            c["group"] = new_name
                    save_computers(comps)
                    if old_group_name in getattr(self, 'collapsed_groups', set()):
                        self.collapsed_groups.remove(old_group_name)
                        self.collapsed_groups.add(new_name)
                    dialog._kb_selected = ("group", new_name)
                    dialog._pending_focus_selected = True
                    refresh_list()
                rn_win.destroy()

            btn_frame = make_ctk_card(card_rn, app=self, fg_color="transparent", corner_radius=0)
            btn_frame.pack(fill=tk.X, padx=18, pady=(0, 14))

            btn_save = make_ctk_button(btn_frame, _("Lưu"), do_rename, app=self, height=34)
            btn_save.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))

            btn_cancel = make_ctk_button(btn_frame, _("Hủy"), rn_win.destroy, app=self,
                                         fg=self.btn_cancel_bg, hover="#4B5563", text_color=self.btn_cancel_fg, height=34)
            btn_cancel.pack(side=tk.RIGHT, fill=tk.X, expand=True, padx=(4, 0))

            center_toplevel_96dpi(rn_win, dialog, 340, 190)
            rn_win.deiconify()

            setup_dialog_keyboard(
                rn_win,
                on_enter=do_rename,
                on_escape=rn_win.destroy,
                default_focus=entry,
                parent=dialog,
                restore_focus_to=canvas,
                nav_widgets=[entry, btn_save, btn_cancel],
                accent_color=self.btn_color,
            )

        def _get_visible_list_items():
            if not scrollable_frame.winfo_exists():
                return []
            return [
                w for w in scrollable_frame.pack_slaves()
                if getattr(w, "is_group_header", False) or hasattr(w, "comp_id")
            ]

        def _item_key(w):
            if getattr(w, "is_group_header", False):
                return ("group", getattr(w, "group_name", ""))
            return ("comp", getattr(w, "comp_id", ""), getattr(w, "comp_name", ""))

        def _sync_selection_highlight(ensure_visible=False):
            if not scrollable_frame.winfo_exists():
                return None
            items = _get_visible_list_items()
            sel_key = getattr(dialog, "_kb_selected", None)
            sel_w = None
            if sel_key is not None:
                for w in items:
                    if _item_key(w) == sel_key:
                        sel_w = w
                        break
                if sel_w is None and sel_key[0] == "comp":
                    for w in items:
                        if hasattr(w, "comp_id") and w.comp_id == sel_key[1]:
                            sel_w = w
                            break
            if sel_w is None and items:
                sel_w = next((w for w in items if hasattr(w, "comp_id")), items[0])
            dialog._kb_selected = _item_key(sel_w) if sel_w is not None else None

            for ch in scrollable_frame.winfo_children():
                if getattr(ch, "is_group_header", False) or hasattr(ch, "comp_id"):
                    is_sel = (ch is sel_w)
                    if is_sel or getattr(ch, "_kb_selected", False):
                        set_row_selected(
                            ch,
                            is_sel,
                            base_bg=self.card_color,
                            accent_color=self.btn_color,
                            fg_names=(self.text_white, self.text_gray),
                        )
            if ensure_visible and sel_w is not None:
                ensure_canvas_widget_visible(canvas, scrollable_frame, sel_w)
            return sel_w

        def _select_widget(target_w, ensure_visible=True):
            if target_w is None or not target_w.winfo_exists():
                return
            dialog._kb_selected = _item_key(target_w)
            _sync_selection_highlight(ensure_visible=ensure_visible)

        dialog._sync_saved_selection = _sync_selection_highlight

        def reorder_list(preserve_yview=None, preserve_top_px=None, anchor_group=None):
            if not scrollable_frame.winfo_exists(): return
            children = scrollable_frame.winfo_children()
            headers = [c for c in children if getattr(c, 'is_group_header', False)]
            cards = [c for c in children if hasattr(c, 'comp_id')]
            if not cards and not headers: return

            if preserve_top_px is None and preserve_yview is None:
                try:
                    old_req_h = scrollable_frame.winfo_reqheight()
                    old_canv_h = canvas.winfo_height()
                    preserve_top_px = (canvas.yview()[0] * old_req_h) if (old_req_h > old_canv_h > 1) else 0.0
                except Exception:
                    preserve_top_px = None
            
            def get_is_online(c):
                known = getattr(self, "_status_online", {}) or {}
                cid = self._canonical_saved_id(getattr(c, "comp_id", ""))
                if cid and cid in known:
                    return bool(known[cid])
                if c.comp_id in known:
                    return bool(known[c.comp_id])
                if c.comp_id in self.status_dots_widgets:
                    widgets = self.status_dots_widgets[c.comp_id]
                    if widgets and widgets[0].winfo_exists():
                        return widgets[0].cget("fg") == "#00F5D4"
                return False

            grouped_cards = {}
            header_map = {}
            dialog._building_list = True
            try:
                for c in children:
                    c.pack_forget()

                for c in cards:
                    grp = getattr(c, 'comp_group', '')
                    if grp not in grouped_cards:
                        grouped_cards[grp] = []
                    grouped_cards[grp].append(c)

                def group_sort_key(g):
                    return (1, g) if not g else (0, g.lower())
                
                sorted_groups = sorted(grouped_cards.keys(), key=group_sort_key)
                header_map = {h.group_name: h for h in headers}
                open_bg, open_fg = resolve_open_group_colors(self, self.card_color, self.btn_color)
                first_grp = True

                for grp in sorted_groups:
                    is_expanded = grp not in self.collapsed_groups
                    if grp in header_map:
                        hdr_w = header_map[grp]
                        g_display = grp if grp else _("Chưa phân nhóm")
                        icon = "▼" if is_expanded else "▶"
                        hdr_w.config(text=f"{icon} {g_display.upper()}")
                        apply_group_header_style(
                            hdr_w,
                            is_expanded,
                            collapsed_bg=self.card_color,
                            collapsed_fg=self.text_gray,
                            open_bg=open_bg,
                            open_fg=open_fg,
                            accent_color=self.btn_color,
                        )
                        top_pad = 8 if first_grp else 15
                        hdr_w.pack(fill=tk.X, pady=(top_pad, 5), padx=(4, 10))
                        first_grp = False
                    
                    if is_expanded:
                        grp_cards = grouped_cards.get(grp, [])
                        grp_cards.sort(key=lambda c: (not get_is_online(c), c.comp_name.lower()))
                        for c in grp_cards:
                            c.pack(fill=tk.X, pady=0, padx=(0, 10))
            finally:
                dialog._building_list = False
                try:
                    scrollable_frame.update_idletasks()
                    canvas.update_idletasks()
                    req_h = max(1, scrollable_frame.winfo_reqheight())
                    canv_w = max(1, canvas.winfo_width())
                    canv_h = max(1, canvas.winfo_height())
                    canvas.configure(scrollregion=(0, 0, canv_w, max(req_h, canv_h)))
                    if req_h > canv_h > 1:
                        if preserve_top_px is not None:
                            clamped_px = max(0.0, min(float(req_h - canv_h), float(preserve_top_px)))
                            canvas.yview_moveto(clamped_px / float(req_h))
                        elif preserve_yview is not None:
                            canvas.yview_moveto(preserve_yview)
                    else:
                        canvas.yview_moveto(0.0)
                except Exception:
                    pass

                if anchor_group is not None and anchor_group in header_map:
                    hdr_anchor = header_map[anchor_group]
                    if anchor_group not in self.collapsed_groups:
                        grp_rows_anchor = grouped_cards.get(anchor_group, [])
                        ensure_expanded_group_visible(canvas, scrollable_frame, hdr_anchor, grp_rows_anchor, pad=10)
                    else:
                        ensure_canvas_widget_visible(canvas, scrollable_frame, hdr_anchor, pad=10)

                need_focus = bool(getattr(dialog, "_pending_focus_selected", False))
                if need_focus:
                    dialog._pending_focus_selected = False
                _sync_selection_highlight(ensure_visible=need_focus)
                if need_focus or anchor_group is not None:
                    try:
                        canvas.focus_set()
                        def _post_focus_anchor(ag=anchor_group, nf=need_focus):
                            if not (dialog.winfo_exists() and canvas.winfo_exists() and scrollable_frame.winfo_exists()):
                                return
                            canvas.focus_set()
                            if ag is not None and ag in header_map and header_map[ag].winfo_exists():
                                if ag not in self.collapsed_groups:
                                    ensure_expanded_group_visible(canvas, scrollable_frame, header_map[ag], grouped_cards.get(ag, []), pad=10)
                                else:
                                    ensure_canvas_widget_visible(canvas, scrollable_frame, header_map[ag], pad=10)
                                _sync_selection_highlight(ensure_visible=False)
                            elif nf:
                                _sync_selection_highlight(ensure_visible=True)
                        dialog.after(25, _post_focus_anchor)
                    except Exception:
                        pass

        def schedule_reorder():
            job = getattr(self, "_saved_list_reorder_job", None)
            if job:
                try:
                    dialog.after_cancel(job)
                except Exception:
                    pass
            self._saved_list_reorder_job = dialog.after(200, reorder_list)

        self._reorder_saved_computers_func = schedule_reorder

        def refresh_list(force=False):
            def _refresh_task():
                try:
                    _refresh_list_inner(force)
                except Exception:
                    pass
            dialog.after(1, _refresh_task)
            
        def _refresh_list_inner(force=False):
            query = search_var.get().strip().lower()
            if query == _("Tìm kiếm theo tên hoặc ID...").lower() or query == _("tìm kiếm theo tên hoặc id...").lower():
                query = ""

            computers = load_computers()
            
            # Filter
            if query:
                computers = [c for c in computers if query in c["name"].lower() or query in c["id"].replace(" ", "")]

            if force:
                self._status_scanned = set()
                self._status_online = {}
                self._status_offline_strikes = {}

            current_hash = json.dumps(computers, sort_keys=True)
            if not force and getattr(dialog, '_last_rendered_hash', None) == current_hash:
                reorder_list()
                return
            dialog._last_rendered_hash = current_hash

            current_online = {}
            for cid, widgets in self.status_dots_widgets.items():
                if widgets and widgets[0].winfo_exists():
                    try:
                        fg = widgets[0].cget("fg")
                    except Exception:
                        continue
                    if fg != "#8A8A9A":
                        current_online[cid] = (fg == "#00F5D4")

            try:
                old_req_h = scrollable_frame.winfo_reqheight()
                old_canv_h = canvas.winfo_height()
                saved_scroll_px = (canvas.yview()[0] * old_req_h) if (old_req_h > old_canv_h > 1) else 0.0
            except Exception:
                saved_scroll_px = 0.0

            dialog._building_list = True
            try:
                for widget in scrollable_frame.winfo_children():
                    widget.destroy()
                self.status_dots_widgets.clear()
                self._saved_id_groups = {}

                if not computers:
                    txt = _("Không tìm thấy máy tính phù hợp.") if query else _("Chưa có máy tính nào được lưu.\nBấm nút thêm bên dưới để tạo mới.")
                    lbl_empty = tk.Label(scrollable_frame, text=txt, font=(APP_FONT_NAME, 9, "italic"), fg=self.text_gray, bg=self.card_color, justify=tk.CENTER)
                    lbl_empty.pack(pady=40, fill=tk.X, expand=True)
                    return

                unique_groups = set()
                for c in computers:
                    unique_groups.add(c.get("group", "").strip())
                
                open_bg, open_fg = resolve_open_group_colors(self, self.card_color, self.btn_color)
                for grp in unique_groups:
                    is_expanded = grp not in self.collapsed_groups
                    grp_display = grp if grp else _("Chưa phân nhóm")
                    icon = "▼" if is_expanded else "▶"
                    header_text = f"{icon} {grp_display.upper()}"
                    
                    header = tk.Label(
                        scrollable_frame,
                        text=header_text,
                        font=(APP_FONT_NAME, 9, "bold"),
                        fg=open_fg if is_expanded else self.text_gray,
                        bg=open_bg if is_expanded else self.card_color,
                        anchor=tk.W,
                        padx=8,
                        pady=5,
                        cursor="hand2",
                    )
                    header.is_group_header = True
                    header.group_name = grp
                    apply_group_header_style(
                        header,
                        is_expanded,
                        collapsed_bg=self.card_color,
                        collapsed_fg=self.text_gray,
                        open_bg=open_bg,
                        open_fg=open_fg,
                        accent_color=self.btn_color,
                    )
                    
                    def _toggle_group_by_name(g=grp, hdr_w=header):
                        if g in self.collapsed_groups:
                            self.collapsed_groups.remove(g)
                            just_expanded = True
                        else:
                            self.collapsed_groups.add(g)
                            just_expanded = False
                        is_exp = g not in self.collapsed_groups
                        new_icon = "▼" if is_exp else "▶"
                        g_display = g if g else _("Chưa phân nhóm")
                        if hdr_w.winfo_exists():
                            hdr_w.config(text=f"{new_icon} {g_display.upper()}")
                            cur_open_bg, cur_open_fg = resolve_open_group_colors(self, self.card_color, self.btn_color)
                            apply_group_header_style(
                                hdr_w,
                                is_exp,
                                collapsed_bg=self.card_color,
                                collapsed_fg=self.text_gray,
                                open_bg=cur_open_bg,
                                open_fg=cur_open_fg,
                                accent_color=self.btn_color,
                            )
                        dialog._kb_selected = ("group", g)
                        reorder_list(anchor_group=g)
                        self.save_group_states_only()
                        self._sync_saved_status_ui_flags()
                        if just_expanded:
                            # Chỉ đánh dấu nhóm + wake worker — burst trên UI thread
                            # sẽ chặn Tk (send nhiều check_online) và dễ làm UI đứng.
                            self._status_fg_focus_group = g
                            self._status_fg_scan_ids = None
                            self._status_fg_scan_idx = 0
                            self._wake_saved_status_workers()

                    def toggle_group(event, g=grp, hdr_w=header):
                        canvas.focus_set()
                        _toggle_group_by_name(g, hdr_w)
                        
                    header._toggle_fn = _toggle_group_by_name
                    header.bind("<Button-1>", toggle_group)
                    header.bind("<ButtonRelease-1>", on_drop)

                    grp_context_menu = tk.Menu(header, tearoff=0, bg=self.entry_bg, fg=self.text_white, bd=0, activebackground=self.btn_hover)
                    grp_context_menu.add_command(label=_("Đổi tên nhóm"), command=lambda g=grp: rename_group_dialog(g))
                    header._context_menu = grp_context_menu

                    def show_grp_context(event, menu=grp_context_menu, hdr_w=header):
                        _select_widget(hdr_w, ensure_visible=False)
                        canvas.focus_set()
                        menu.tk_popup(event.x_root, event.y_root)

                    header.bind("<ButtonRelease-3>", show_grp_context)

                for comp in computers:
                    card = tk.Frame(scrollable_frame, bg=self.card_color)
                    card.comp_id = comp["id"].replace(" ", "")
                    card.comp_name = comp["name"]
                    card.comp_group = comp.get("group", "").strip()
                    card.comp_data = comp

                    content_frame = tk.Frame(card, bg=self.card_color, pady=5, padx=12)
                    content_frame.pack(fill=tk.X)
                    
                    separator = tk.Frame(card, bg=self.divider_color, height=2)
                    separator.pack(fill=tk.X, padx=10)

                    info_frame = tk.Frame(content_frame, bg=self.card_color)
                    info_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

                    clean_id = card.comp_id
                    canon_id = self._canonical_saved_id(clean_id)
                    known = getattr(self, "_status_online", {})
                    if clean_id in current_online:
                        is_online = current_online[clean_id]
                        self._status_scanned.add(clean_id)
                        dot_color = "#00F5D4" if is_online else "#E05252"
                    elif canon_id in current_online:
                        is_online = current_online[canon_id]
                        self._status_scanned.add(canon_id)
                        dot_color = "#00F5D4" if is_online else "#E05252"
                    elif canon_id in known:
                        is_online = bool(known[canon_id])
                        self._status_scanned.add(canon_id)
                        dot_color = "#00F5D4" if is_online else "#E05252"
                    elif clean_id in known:
                        is_online = bool(known[clean_id])
                        self._status_scanned.add(clean_id)
                        dot_color = "#00F5D4" if is_online else "#E05252"
                    else:
                        is_online = False
                        dot_color = "#8A8A9A"
                    dot_lbl = tk.Label(info_frame, text="●", font=(APP_FONT_NAME, 13, "bold"), fg=dot_color, bg=self.card_color)
                    dot_lbl.pack(side=tk.LEFT, padx=(0, 5))

                    raw_cid = str(comp.get('id', '')).strip()
                    c_digits = "".join(c for c in raw_cid if c.isdigit())
                    disp_cid = " ".join(c_digits[i:i+3] for i in range(0, len(c_digits), 3)) if (c_digits and len(c_digits) == len(raw_cid.replace(" ", ""))) else raw_cid
                    id_lbl = tk.Label(info_frame, text=f"ID: {disp_cid}", font=(APP_FONT_NAME, 9), fg=self.text_gray, bg=self.card_color, anchor=tk.E)
                    id_lbl.pack(side=tk.RIGHT, padx=(0, 10))

                    name_lbl = tk.Label(info_frame, text=comp["name"], font=(APP_FONT_NAME, 10, "bold"), fg=self.text_white, bg=self.card_color, anchor=tk.W)
                    name_lbl.pack(side=tk.LEFT, fill=tk.X, expand=True)

                    context_menu = tk.Menu(card, tearoff=0, bg=self.entry_bg, fg=self.text_white, bd=0, activebackground=self.btn_hover)
                    context_menu.add_command(label=_("Kết nối"), command=lambda c=comp: connect_computer(c))
                    if comp.get("mac") and hasattr(self, "wake_on_lan"):
                        context_menu.add_command(
                            label=_("⚡ Bật nguồn (WOL)"),
                            command=lambda c=comp: self.wake_on_lan(
                                c["mac"],
                                computer_name=c.get("name", ""),
                                peer_id=c.get("id", ""),
                                parent_win=dialog
                            )
                        )
                    context_menu.add_separator()
                    context_menu.add_command(label=_("Thay đổi thông tin"), command=lambda c=comp: self.open_edit_computer_dialog(c, dialog, refresh_list))
                    context_menu.add_command(label=_("Xóa máy tính"), command=lambda c=comp: delete_computer(c))
                    card._context_menu = context_menu

                    def show_context_menu(event, menu=context_menu, row_card=card):
                        _select_widget(row_card, ensure_visible=False)
                        canvas.focus_set()
                        menu.tk_popup(event.x_root, event.y_root)
                            
                    def start_drag(event, c_id=clean_id, c_data=comp, row_card=card):
                        _select_widget(row_card, ensure_visible=False)
                        canvas.focus_set()
                        self.drag_card_id = c_id
                        self.drag_comp_data = c_data
                        self._drag_start_x = event.x_root
                        self._drag_start_y = event.y_root
                        self._is_dragging = False

                    for w in [card, content_frame, separator, info_frame, dot_lbl, name_lbl, id_lbl]:
                        w.bind("<Double-Button-1>", lambda e, c=comp, rc=card: (_select_widget(rc, ensure_visible=False), connect_computer(c)))
                        w.bind("<ButtonRelease-3>", show_context_menu)
                        w.bind("<ButtonPress-1>", start_drag)
                        w.bind("<B1-Motion>", on_drag_motion)
                        w.bind("<ButtonRelease-1>", on_drop)
                        try:
                            w.config(cursor="hand2")
                        except Exception:
                            pass

                    if clean_id not in self.status_dots_widgets:
                        self.status_dots_widgets[clean_id] = []
                    self.status_dots_widgets[clean_id].append(dot_lbl)
                    dot_lbl._row_root = card
                    if dot_color == "#E05252":
                        try:
                            from gui.components import apply_row_online_state
                            apply_row_online_state(card, False, self.card_color, (self.text_white, self.text_gray))
                        except Exception:
                            pass
                    self._saved_id_groups[clean_id] = card.comp_group
            finally:
                dialog._building_list = False
                
            reorder_list(preserve_top_px=saved_scroll_px)

        # Bottom buttons panel (neo dưới đáy trước khi pack list_container)
        bottom_frame = make_ctk_card(dialog, app=self, fg_color="transparent", corner_radius=0)
        bottom_frame.pack(side=tk.BOTTOM, fill=tk.X, padx=18, pady=(8, 14))

        def open_add_dialog():
            self.open_add_computer_dialog_with_vals("", "", parent_win=dialog, on_save=refresh_list)

        _ref_bg = "#00D4FF" if _is_neon else ("#3B82F6" if _is_space else ("#8CE60A" if _is_cyber else ("#A6E3A1" if _is_mocha else "#2ECC71")))
        _ref_hover = "#42E8FF" if _is_neon else ("#60A5FA" if _is_space else ("#A8F52C" if _is_cyber else ("#8BD885" if _is_mocha else "#27AE60")))
        _ref_fg = "#061826" if _is_neon else ("#FFFFFF" if _is_space else ("#071A00" if _is_cyber else ("#11111B" if _is_mocha else "#FFFFFF")))

        def start_refresh_cooldown():
            seconds_left = 30
            
            def update_timer():
                nonlocal seconds_left
                if seconds_left > 0:
                    btn_refresh.config(text=E(_("🔄 Làm mới")) + f" ({seconds_left}s)")
                    seconds_left -= 1
                    if dialog.winfo_exists():
                        dialog.after(1000, update_timer)
                else:
                    if dialog.winfo_exists():
                        btn_refresh.config(
                            state="normal", text=E(_("🔄 Làm mới")),
                            fg=_ref_fg, bg=_ref_bg,
                            cursor="hand2"
                        )
                        
            btn_refresh.config(state="disabled", text=E(_("🔄 Làm mới (30s)")), bg=self.btn_cancel_bg, fg=self.text_gray, cursor="arrow")
            update_timer()

        if _is_neon:
            btn_add = make_ctk_button(
                bottom_frame, _("+ Thêm Mới"), open_add_dialog, app=self, height=36,
                gradient_stops=("#0FE8FF", "#8E5AE8", "#F218E5"), text_color="#FFFFFF",
            )
        elif _is_space:
            btn_add = make_ctk_button(
                bottom_frame, _("+ Thêm Mới"), open_add_dialog, app=self, height=36,
                gradient_stops=("#2563EB", "#6D28D9", "#C026D3"), text_color="#FFFFFF",
            )
        elif _is_cyber:
            btn_add = make_ctk_button(
                bottom_frame, _("+ Thêm Mới"), open_add_dialog, app=self, height=36,
                gradient_stops=("#4C06A8", "#7E12EB", "#C837FF"), text_color="#FFFFFF",
            )
        elif _is_mocha:
            btn_add = make_ctk_button(
                bottom_frame, _("+ Thêm Mới"), open_add_dialog, app=self,
                fg="#B4BEFE", hover="#9BA8FC", text_color="#11111B", height=36,
            )
        else:
            btn_add = make_ctk_button(bottom_frame, _("+ Thêm Mới"), open_add_dialog, app=self, height=36)
        btn_add.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))

        btn_refresh = make_ctk_button(
            bottom_frame, E(_("🔄 Làm mới")),
            lambda: [refresh_list(force=True), start_refresh_cooldown()],
            app=self, fg=_ref_bg, hover=_ref_hover, text_color=_ref_fg, height=36
        )
        btn_refresh.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=4)

        btn_close = make_ctk_button(
            bottom_frame, _("Đóng"), on_dialog_destroy, app=self,
            fg=self.btn_cancel_bg, hover="#4B5563", text_color=self.btn_cancel_fg, height=36
        )
        btn_close.pack(side=tk.RIGHT, fill=tk.X, expand=True, padx=(4, 0))

        # Pack list_container sau cùng để lấp đầy phần diện tích còn lại ở giữa Search Bar và Bottom Buttons!
        list_container.pack(fill=tk.BOTH, expand=True, padx=18, pady=4)

        enhance_dialog_controls(bottom_frame, accent_color=self.btn_color)

        def _flush_pending_search():
            job = getattr(dialog, "_search_job", None)
            if job is not None:
                try:
                    dialog.after_cancel(job)
                except Exception:
                    pass
                dialog._search_job = None
                _refresh_list_inner()

        def _move_list_selection(delta=0, to_edge=None):
            _flush_pending_search()
            items = _get_visible_list_items()
            if not items:
                canvas.focus_set()
                return "break"
            cur_w = _sync_selection_highlight(ensure_visible=False)
            cur_idx = items.index(cur_w) if cur_w in items else 0
            if to_edge == "first":
                new_idx = 0
            elif to_edge == "last":
                new_idx = len(items) - 1
            else:
                new_idx = max(0, min(len(items) - 1, cur_idx + delta))
            _select_widget(items[new_idx], ensure_visible=True)
            canvas.focus_set()
            return "break"

        def _on_dialog_return(_event=None):
            _flush_pending_search()
            fw = None
            try:
                fw = dialog.focus_get()
                fw = getattr(fw, "_kb_owner", fw)
            except Exception:
                pass
            if isinstance(fw, tk.Button) or hasattr(fw, "invoke"):
                try:
                    if str(fw.cget("state")) != "disabled":
                        fw.invoke()
                except Exception:
                    pass
                return "break"
            sel_w = _sync_selection_highlight(ensure_visible=True)
            if sel_w is not None:
                if getattr(sel_w, "is_group_header", False):
                    fn = getattr(sel_w, "_toggle_fn", None)
                    if callable(fn):
                        fn()
                elif hasattr(sel_w, "comp_data"):
                    connect_computer(sel_w.comp_data)
            return "break"

        tab_ring = [entry_search, btn_add, btn_refresh, btn_close, canvas]

        def _cycle_tab(delta):
            avail = []
            for w in tab_ring:
                try:
                    if w.winfo_exists() and w.winfo_ismapped() and str(w.cget("state")) != "disabled":
                        avail.append(w)
                except Exception:
                    if w.winfo_exists() and w.winfo_ismapped():
                        avail.append(w)
            if not avail:
                return "break"
            cur = None
            try:
                cur = dialog.focus_get()
                cur = getattr(cur, "_kb_owner", cur)
            except Exception:
                pass
            idx = (avail.index(cur) + delta) % len(avail) if cur in avail else (0 if delta > 0 else len(avail) - 1)
            avail[idx].focus_set()
            if avail[idx] is canvas:
                _sync_selection_highlight(ensure_visible=True)
            return "break"

        def _on_left_right(delta, event):
            w = getattr(event.widget, "_kb_owner", event.widget)
            if w is entry_search:
                return None
            btns = [b for b in (btn_add, btn_refresh, btn_close) if b.winfo_exists() and str(b.cget("state")) != "disabled"]
            if w in btns:
                btns[(btns.index(w) + delta) % len(btns)].focus_set()
                return "break"
            sel_w = _sync_selection_highlight(ensure_visible=True)
            if sel_w is not None:
                if getattr(sel_w, "is_group_header", False):
                    grp_n = getattr(sel_w, "group_name", "")
                    is_col = grp_n in self.collapsed_groups
                    if (delta > 0 and is_col) or (delta < 0 and not is_col):
                        fn = getattr(sel_w, "_toggle_fn", None)
                        if callable(fn):
                            fn()
                elif delta < 0 and hasattr(sel_w, "comp_group"):
                    for it in _get_visible_list_items():
                        if getattr(it, "is_group_header", False) and getattr(it, "group_name", None) == sel_w.comp_group:
                            _select_widget(it, ensure_visible=True)
                            break
            return "break"

        def _on_canvas_space(_event=None):
            sel_w = _sync_selection_highlight(ensure_visible=True)
            if sel_w is not None and getattr(sel_w, "is_group_header", False):
                fn = getattr(sel_w, "_toggle_fn", None)
                if callable(fn):
                    fn()
            return "break"

        def _on_f2(_event=None):
            sel_w = _sync_selection_highlight(ensure_visible=True)
            if sel_w is None:
                return "break"
            if getattr(sel_w, "is_group_header", False):
                rename_group_dialog(getattr(sel_w, "group_name", ""))
            elif hasattr(sel_w, "comp_data"):
                self.open_edit_computer_dialog(sel_w.comp_data, dialog, refresh_list)
            return "break"

        def _on_delete(event):
            if event.widget is entry_search:
                return None
            sel_w = _sync_selection_highlight(ensure_visible=True)
            if sel_w is not None and hasattr(sel_w, "comp_data"):
                delete_computer(sel_w.comp_data)
            return "break"

        def _on_context_key(_event=None):
            sel_w = _sync_selection_highlight(ensure_visible=True)
            if sel_w is not None:
                m = getattr(sel_w, "_context_menu", None)
                if m is not None:
                    rx = sel_w.winfo_rootx() + 40
                    ry = sel_w.winfo_rooty() + max(8, sel_w.winfo_height() // 2)
                    m.tk_popup(rx, ry)
            return "break"

        def _focus_search(_event=None):
            entry_search.focus_set()
            if entry_search.get() != _("Tìm kiếm theo tên hoặc ID..."):
                entry_search.select_range(0, tk.END)
            return "break"

        dialog.bind("<Escape>", lambda e: (on_dialog_destroy(), "break")[1])
        dialog.bind("<Return>", _on_dialog_return)
        dialog.bind("<KP_Enter>", _on_dialog_return)
        dialog.bind("<Up>", lambda e: _move_list_selection(-1))
        dialog.bind("<Down>", lambda e: _move_list_selection(1))
        dialog.bind("<Tab>", lambda e: _cycle_tab(1))
        dialog.bind("<Shift-Tab>", lambda e: _cycle_tab(-1))
        if sys.platform != "win32":
            try:
                dialog.bind("<ISO_Left_Tab>", lambda e: _cycle_tab(-1))
            except Exception:
                pass
        dialog.bind("<Left>", lambda e: _on_left_right(-1, e))
        dialog.bind("<Right>", lambda e: _on_left_right(1, e))
        dialog.bind("<Delete>", _on_delete)
        dialog.bind("<F2>", _on_f2)
        for _ctx_seq in (("<App>",) if sys.platform == "win32" else ("<Menu>",)):
            try:
                dialog.bind(_ctx_seq, _on_context_key)
            except Exception:
                pass
        dialog.bind("<Shift-F10>", _on_context_key)
        dialog.bind("<Control-f>", _focus_search)
        dialog.bind("<Control-F>", _focus_search)

        canvas.bind("<space>", _on_canvas_space)
        canvas.bind("<Prior>", lambda e: _move_list_selection(-6))
        canvas.bind("<Next>", lambda e: _move_list_selection(6))
        canvas.bind("<Home>", lambda e: _move_list_selection(0, to_edge="first"))
        canvas.bind("<End>", lambda e: _move_list_selection(0, to_edge="last"))

        def _focus_list_initial():
            try:
                if dialog.winfo_exists():
                    canvas.focus_set()
                    _sync_selection_highlight(ensure_visible=True)
            except Exception:
                pass

        dialog._focus_list_initial = _focus_list_initial
        dialog.refresh_list_func = refresh_list
        refresh_list()

        # Hiển thị mượt mà bằng cách ẩn độ mờ trước, đợi Tk vẽ xong rồi mới hiện lên
        dialog.attributes("-alpha", 0.0)
        dialog.deiconify()
        def _show_initial():
            if dialog.winfo_exists():
                dialog.attributes("-alpha", 1.0)
                dialog.lift()
                dialog.focus_force()
                _focus_list_initial()
            self._sync_saved_status_ui_flags()
        dialog.after(50, _show_initial)
        self._sync_saved_status_ui_flags()
        self._wake_saved_status_workers()


    def add_current_partner_to_saved(self):
        curr_id = self.partner_id_var.get().strip()
        curr_pass = self.partner_pass_var.get().strip()
        self.open_add_computer_dialog_with_vals(curr_id, curr_pass)


    def open_add_computer_dialog_with_vals(self, initial_id="", initial_pass="", parent_win=None, on_save=None):
        from gui.ctk_ui import make_ctk_card, make_ctk_label, make_ctk_entry, make_ctk_button, make_ctk_dialog_header, center_toplevel_96dpi
        parent = parent_win if parent_win else self

        add_win = tk.Toplevel(parent)
        add_win.withdraw()
        add_win.title(_("Thêm Máy tính"))
        add_win.resizable(False, False)
        add_win.configure(bg=self.bg_color)
        add_win.transient(parent)
        add_win.grab_set()

        card = make_ctk_card(add_win, app=self, corner_radius=14)
        card.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

        make_ctk_dialog_header(card, _("THÊM MÁY TÍNH MỚI"), app=self, variant="sky", font_size=15, pady=(12, 8))

        def _field(label_txt, init_val=""):
            make_ctk_label(card, text=label_txt, app=self, fg=self.text_gray, font_size=12,
                           anchor="w").pack(anchor=tk.W, padx=18)
            box, ent = make_ctk_entry(card, app=self, height=34, font_size=13, corner_radius=9)
            box.pack(fill=tk.X, padx=18, pady=(2, 7))
            if init_val:
                ent.insert(0, init_val)
            return ent

        entry_name = _field(_("Tên gọi gợi nhớ:"))
        entry_comp_id = _field(_("ID đối tác:"), initial_id)
        entry_comp_pass = _field(_("Mật khẩu:"), initial_pass)
        entry_group = _field(_("Nhóm (Tùy chọn):"))
        entry_mac = _field(_("Địa chỉ MAC (Bật nguồn WOL):"))
        entry_name.focus()

        if hasattr(self, "make_context_menu"):
            for _ent in (entry_name, entry_comp_id, entry_group, entry_mac):
                self.make_context_menu(_ent)
        _bind_password_entry_ux(self, entry_comp_pass)

        def load_computers():
            return self.load_saved_computers()

        def save_computers(lst):
            self.save_saved_computers(lst)

        def save_new():
            name = entry_name.get().strip()
            cid = entry_comp_id.get().strip()
            cpass = entry_comp_pass.get().strip()
            cgroup = entry_group.get().strip()

            if not name or not cid or not cpass:
                self.show_custom_error(_("Lỗi nhập liệu"), _("Vui lòng điền đầy đủ các thông tin!"), parent=add_win)
                return

            clean_cid = "".join(ch for ch in cid if ch.isdigit())
            if clean_cid and len(clean_cid) == len(cid.replace(" ", "")) and len(clean_cid) in (9, 12):
                cid = " ".join(clean_cid[i:i+3] for i in range(0, len(clean_cid), 3))

            raw_mac = entry_mac.get().strip().upper()
            try:
                from utils.vpn_discovery import format_mac_address
                cmac = format_mac_address(raw_mac)
            except Exception:
                cmac = raw_mac

            computers = load_computers()
            existing_indices = []
            for idx_c, c in enumerate(computers):
                c_digits = "".join(ch for ch in str(c.get("id") or "") if ch.isdigit())
                if (clean_cid and c_digits == clean_cid) or (not clean_cid and c.get("id", "").strip() == cid):
                    existing_indices.append(idx_c)

            if existing_indices:
                # Nếu trùng hoàn toàn cả ID, tên và mật khẩu thì báo trùng lặp
                first_c = computers[existing_indices[-1]]
                if (
                    first_c.get("name", "").strip().lower() == name.lower()
                    and first_c.get("password", "") == cpass
                    and (not cmac or first_c.get("mac", "") == cmac)
                    and (not cgroup or first_c.get("group", "").strip() == cgroup)
                ):
                    self.show_custom_error(_("Trùng lặp"), _("Máy tính này đã tồn tại trong danh sách!"), parent=add_win)
                    return

                # Cùng ID nhưng đổi tên hoặc đổi mật khẩu mới -> cập nhật trực tiếp bản ghi đó và loại bỏ bản sao cũ trùng ID
                keep_idx = existing_indices[0]
                old_grp = computers[keep_idx].get("group", "")
                old_mac = computers[keep_idx].get("mac", "")
                computers[keep_idx] = {
                    "name": name,
                    "id": cid,
                    "password": cpass,
                    "group": cgroup if cgroup else old_grp,
                    "mac": cmac if cmac else old_mac,
                }
                for dup_idx in reversed(existing_indices[1:]):
                    computers.pop(dup_idx)
            else:
                computers.append({
                    "name": name,
                    "id": cid,
                    "password": cpass,
                    "group": cgroup,
                    "mac": cmac
                })
            save_computers(computers)
            self._sync_saved_entry_to_lan_peers(clean_cid, cpass, cmac)
            if hasattr(self, "partner_pass_var") and "".join(ch for ch in self.partner_id_var.get() if ch.isdigit()) == clean_cid:
                if hasattr(self, "_set_autofill_partner_pass"):
                    self._set_autofill_partner_pass(cpass)
                else:
                    self.partner_pass_var.set(cpass)
            if parent_win is not None and hasattr(parent_win, "_kb_selected"):
                target_grp = cgroup if (not existing_indices or cgroup) else old_grp
                if target_grp in getattr(self, "collapsed_groups", set()):
                    self.collapsed_groups.discard(target_grp)
                    self.save_group_states_only()
                parent_win._kb_selected = ("comp", cid.replace(" ", ""), name)
                parent_win._pending_focus_selected = True
            if on_save:
                on_save()
            if not parent_win:
                self.show_custom_info(_("Thành công"), _("Đã lưu máy tính '{name}' vào danh sách thành công!").replace("{name}", name), parent=add_win)
            add_win.destroy()

        btn_add_frame = make_ctk_card(card, app=self, fg_color="transparent", corner_radius=0)
        btn_add_frame.pack(fill=tk.X, padx=18, pady=(6, 12))

        btn_save = make_ctk_button(btn_add_frame, _("Lưu lại"), save_new, app=self, height=35)
        btn_save.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))

        btn_cancel = make_ctk_button(btn_add_frame, _("Hủy bỏ"), add_win.destroy, app=self,
                                     fg=self.btn_cancel_bg, hover="#4B5563", text_color=self.btn_cancel_fg, height=35)
        btn_cancel.pack(side=tk.RIGHT, fill=tk.X, expand=True, padx=(4, 0))

        center_toplevel_96dpi(add_win, parent, 360, 435)
        add_win.deiconify()

        setup_dialog_keyboard(
            add_win,
            on_enter=save_new,
            on_escape=add_win.destroy,
            default_focus=entry_name,
            parent=parent,
            restore_focus_to=getattr(parent, "_default_kb_focus", None),
            nav_widgets=[entry_name, entry_comp_id, entry_comp_pass, entry_group, entry_mac, btn_save, btn_cancel],
            accent_color=self.btn_color,
        )


    def open_edit_computer_dialog(self, item, parent_win, on_save):
        from gui.ctk_ui import make_ctk_card, make_ctk_label, make_ctk_entry, make_ctk_button, make_ctk_dialog_header, center_toplevel_96dpi
        parent = parent_win

        edit_win = tk.Toplevel(parent)
        edit_win.withdraw()
        edit_win.title(_("Sửa thông tin"))
        edit_win.resizable(False, False)
        edit_win.configure(bg=self.bg_color)
        edit_win.transient(parent)
        edit_win.grab_set()

        card = make_ctk_card(edit_win, app=self, corner_radius=14)
        card.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

        make_ctk_dialog_header(card, _("CẬP NHẬT THÔNG TIN"), app=self, variant="peach", font_size=15, pady=(12, 8))

        def _efield(label_txt, init_val=""):
            make_ctk_label(card, text=label_txt, app=self, fg=self.text_gray, font_size=12,
                           anchor="w").pack(anchor=tk.W, padx=18)
            box, ent = make_ctk_entry(card, app=self, height=34, font_size=13, corner_radius=9)
            box.pack(fill=tk.X, padx=18, pady=(2, 7))
            if init_val:
                ent.insert(0, init_val)
            return ent

        entry_name = _efield(_("Tên gọi gợi nhớ:"), item["name"])
        entry_comp_id = _efield(_("ID đối tác:"), item["id"])
        entry_comp_pass = _efield(_("Mật khẩu mới:"), item["password"])
        entry_group = _efield(_("Nhóm (Tùy chọn):"), item.get("group", ""))
        entry_mac = _efield(_("Địa chỉ MAC (Bật nguồn WOL):"), item.get("mac", ""))
        entry_name.focus()

        if hasattr(self, "make_context_menu"):
            for _ent in (entry_name, entry_comp_id, entry_group, entry_mac):
                self.make_context_menu(_ent)
        _bind_password_entry_ux(self, entry_comp_pass)

        def load_computers():
            return self.load_saved_computers()

        def save_computers(lst):
            self.save_saved_computers(lst)

        def save_edit():
            name = entry_name.get().strip()
            new_id = entry_comp_id.get().strip()
            cpass = entry_comp_pass.get().strip()
            cgroup = entry_group.get().strip()

            if not name or not new_id or not cpass:
                self.show_custom_error(_("Lỗi nhập liệu"), _("Vui lòng điền đầy đủ các thông tin!"), parent=edit_win)
                return

            clean_new_id = "".join(ch for ch in new_id if ch.isdigit())
            if clean_new_id and len(clean_new_id) == len(new_id.replace(" ", "")) and len(clean_new_id) in (9, 12):
                new_id = " ".join(clean_new_id[i:i+3] for i in range(0, len(clean_new_id), 3))

            raw_mac = entry_mac.get().strip().upper()
            try:
                from utils.vpn_discovery import format_mac_address
                cmac = format_mac_address(raw_mac)
            except Exception:
                cmac = raw_mac

            computers = load_computers()
            updated = False
            primary_idx = None
            dup_indices = []
            old_clean_id = "".join(ch for ch in str(item.get("id") or "") if ch.isdigit())

            for idx_c, c in enumerate(computers):
                if c["id"] == item["id"] and c["name"] == item["name"] and primary_idx is None:
                    c["name"] = name
                    c["id"] = new_id
                    c["password"] = cpass
                    c["group"] = cgroup
                    c["mac"] = cmac
                    primary_idx = idx_c
                    updated = True

            # Nếu vẫn còn bản ghi trùng đúng cùng ID số (ví dụ bản sao cũ từ đợt trước), đồng bộ hoặc gộp lại để không sót mật khẩu cũ
            if updated and clean_new_id:
                for idx_c, c in enumerate(computers):
                    if idx_c == primary_idx:
                        continue
                    c_digits = "".join(ch for ch in str(c.get("id") or "") if ch.isdigit())
                    if c_digits == clean_new_id:
                        if c.get("name", "").strip().lower() == name.lower() or clean_new_id == old_clean_id:
                            dup_indices.append(idx_c)
                for dup_idx in reversed(dup_indices):
                    computers.pop(dup_idx)

            if updated:
                save_computers(computers)
                self._sync_saved_entry_to_lan_peers(clean_new_id, cpass, cmac)
                if hasattr(self, "partner_pass_var") and "".join(ch for ch in self.partner_id_var.get() if ch.isdigit()) == clean_new_id:
                    if hasattr(self, "_set_autofill_partner_pass"):
                        self._set_autofill_partner_pass(cpass)
                    else:
                        self.partner_pass_var.set(cpass)
                if parent is not None and hasattr(parent, "_kb_selected"):
                    if cgroup in getattr(self, "collapsed_groups", set()):
                        self.collapsed_groups.discard(cgroup)
                        self.save_group_states_only()
                    parent._kb_selected = ("comp", new_id.replace(" ", ""), name)
                    parent._pending_focus_selected = True
                if on_save:
                    on_save()
                edit_win.destroy()
            else:
                self.show_custom_error(_("Lỗi"), _("Không tìm thấy máy tính tương ứng để sửa!"), parent=edit_win)

        btn_edit_frame = make_ctk_card(card, app=self, fg_color="transparent", corner_radius=0)
        btn_edit_frame.pack(fill=tk.X, padx=18, pady=(6, 12))

        btn_save = make_ctk_button(btn_edit_frame, _("Lưu lại"), save_edit, app=self, height=35)
        btn_save.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))

        btn_cancel = make_ctk_button(btn_edit_frame, _("Hủy bỏ"), edit_win.destroy, app=self,
                                     fg=self.btn_cancel_bg, hover="#4B5563", text_color=self.btn_cancel_fg, height=35)
        btn_cancel.pack(side=tk.RIGHT, fill=tk.X, expand=True, padx=(4, 0))

        center_toplevel_96dpi(edit_win, parent, 360, 435)
        edit_win.deiconify()

        setup_dialog_keyboard(
            edit_win,
            on_enter=save_edit,
            on_escape=edit_win.destroy,
            default_focus=entry_name,
            parent=parent,
            restore_focus_to=getattr(parent, "_default_kb_focus", None),
            nav_widgets=[entry_name, entry_comp_id, entry_comp_pass, entry_group, entry_mac, btn_save, btn_cancel],
            accent_color=self.btn_color,
        )


    def load_saved_computers(self):
        computers_file = get_computers_xml_path()
        try:
            mtime = os.path.getmtime(computers_file) if os.path.exists(computers_file) else None
        except Exception:
            mtime = None
        if (
            getattr(self, "_saved_computers_cache", None) is not None
            and mtime is not None
            and mtime == getattr(self, "_saved_computers_mtime", None)
        ):
            return [dict(c) for c in self._saved_computers_cache]

        import xml.etree.ElementTree as ET
        lst = []
        if os.path.exists(computers_file):
            try:
                tree = ET.parse(computers_file)
                root = tree.getroot()
                for comp_node in root.findall("computer"):
                    name_node = comp_node.find("name")
                    id_node = comp_node.find("id")
                    pass_node = comp_node.find("password")
                    group_node = comp_node.find("group")
                    
                    name = decrypt_text(name_node.text) if name_node is not None else ""
                    cid = decrypt_text(id_node.text) if id_node is not None else ""
                    cpass = decrypt_text(pass_node.text) if pass_node is not None else ""
                    cgroup = decrypt_text(group_node.text) if group_node is not None else ""
                    if cgroup:
                        cg_up = cgroup.strip().upper()
                        if cg_up in ("LAN", "MẠNG LAN", "MẠNG LAN & VPN", "MANG LAN", "MANG LAN & VPN") or cg_up.startswith("WINDOWS VPN"):
                            cgroup = ""
                    mac_node = comp_node.find("mac")
                    cmac = decrypt_text(mac_node.text) if mac_node is not None else ""
                    
                    if cid:
                        lst.append({
                            "name": name,
                            "id": cid,
                            "password": cpass,
                            "group": cgroup,
                            "mac": cmac
                        })
                        
                if not hasattr(self, 'collapsed_groups_loaded'):
                    self.collapsed_groups = set()
                    self.collapsed_groups_loaded = True
                    gs_node = root.find("group_states")
                    if gs_node is not None:
                        for g_node in gs_node.findall("collapsed_group"):
                            grp_txt = decrypt_text(g_node.text) if g_node.text else ""
                            gt_up = grp_txt.strip().upper()
                            if gt_up in ("LAN", "MẠNG LAN", "MẠNG LAN & VPN", "MANG LAN", "MANG LAN & VPN") or gt_up.startswith("WINDOWS VPN"):
                                continue
                            self.collapsed_groups.add(grp_txt)
                    self._saved_collapsed_snapshot = set(self.collapsed_groups)
            except Exception as e:
                print(f"[Config] Lỗi tải XML: {e}")
        self._saved_computers_cache = lst
        self._saved_computers_mtime = mtime
        return [dict(c) for c in lst]


    def save_saved_computers(self, lst):
        computers_file = get_computers_xml_path()
        import xml.etree.ElementTree as ET
        try:
            with _XML_FILE_LOCK:
                fixed_node = None
                zalo_node = None
                old_gs_node = None
                if os.path.exists(computers_file):
                    try:
                        tree = ET.parse(computers_file)
                        root = tree.getroot()
                        fixed_node = root.find("fixed_password")
                        zalo_node = root.find("zalo_phone")
                        old_gs_node = root.find("group_states")
                    except Exception:
                        pass

                root = ET.Element("computers")

                if fixed_node is not None:
                    root.append(fixed_node)
                if zalo_node is not None:
                    root.append(zalo_node)

                if hasattr(self, 'collapsed_groups'):
                    gs_node = ET.SubElement(root, "group_states")
                    for grp in self.collapsed_groups:
                        gt_up = grp.strip().upper()
                        if gt_up in ("LAN", "MẠNG LAN", "MẠNG LAN & VPN", "MANG LAN", "MANG LAN & VPN") or gt_up.startswith("WINDOWS VPN"):
                            continue
                        g_node = ET.SubElement(gs_node, "collapsed_group")
                        g_node.text = encrypt_text(grp)
                elif old_gs_node is not None:
                    root.append(old_gs_node)

                for comp in lst:
                    comp_node = ET.SubElement(root, "computer")
                    name_node = ET.SubElement(comp_node, "name")
                    name_node.text = encrypt_text(comp["name"])

                    id_node = ET.SubElement(comp_node, "id")
                    id_node.text = encrypt_text(comp["id"])

                    pass_node = ET.SubElement(comp_node, "password")
                    pass_node.text = encrypt_text(comp["password"])

                    group_node = ET.SubElement(comp_node, "group")
                    group_node.text = encrypt_text(comp.get("group", ""))

                    mac_node = ET.SubElement(comp_node, "mac")
                    mac_node.text = encrypt_text(comp.get("mac", ""))

                if hasattr(ET, "indent"):
                    ET.indent(root, space="  ")

                tree = ET.ElementTree(root)
                _atomic_write_xml(tree, computers_file)
                self._saved_computers_cache = [dict(c) for c in lst]
                try:
                    self._saved_computers_mtime = os.path.getmtime(computers_file)
                except Exception:
                    self._saved_computers_mtime = None

            try:
                self._ensure_status_query_worker()
            except Exception:
                pass
        except Exception as e:
            print(f"[Config] Lỗi lưu XML: {e}")
            if hasattr(self, 'show_custom_error'):
                self.after(0, lambda err=str(e): self.show_custom_error(_("Lỗi lưu file"), _("Không thể lưu danh sách máy tính. Vui lòng kiểm tra quyền ghi tệp (Administrator/Root)!\nChi tiết: {err}").format(err=err)))


    def save_group_states_only(self):
        computers_file = get_computers_xml_path()
        if not os.path.exists(computers_file):
            return
        import xml.etree.ElementTree as ET
        try:
            with _XML_FILE_LOCK:
                tree = ET.parse(computers_file)
                root = tree.getroot()
                old_gs = root.find("group_states")
                if old_gs is not None:
                    root.remove(old_gs)
                if hasattr(self, 'collapsed_groups'):
                    gs_node = ET.SubElement(root, "group_states")
                    for grp in self.collapsed_groups:
                        gt_up = grp.strip().upper()
                        if gt_up in ("LAN", "MẠNG LAN", "MẠNG LAN & VPN", "MANG LAN", "MANG LAN & VPN") or gt_up.startswith("WINDOWS VPN"):
                            continue
                        g_node = ET.SubElement(gs_node, "collapsed_group")
                        g_node.text = encrypt_text(grp)
                if hasattr(ET, "indent"):
                    ET.indent(root, space="  ")
                _atomic_write_xml(tree, computers_file)
                try:
                    self._saved_computers_mtime = os.path.getmtime(computers_file)
                except Exception:
                    pass
        except Exception:
            pass

    def _saved_list_is_open(self):
        # Worker không gọi Tk — dùng cờ main thread cập nhật.
        try:
            if threading.current_thread() is not threading.main_thread():
                return bool(getattr(self, "_saved_list_open_flag", False))
        except Exception:
            return bool(getattr(self, "_saved_list_open_flag", False))
        return self._read_saved_list_open_tk()

    def _read_saved_list_open_tk(self):
        dlg = getattr(self, "saved_computers_dialog", None)
        try:
            return bool(dlg and dlg.winfo_exists() and dlg.state() != "withdrawn")
        except Exception:
            return False

    def _saved_collapsed_set(self):
        try:
            if threading.current_thread() is not threading.main_thread():
                snap = getattr(self, "_saved_collapsed_snapshot", None)
                if snap is not None:
                    return set(snap)
        except Exception:
            pass
        return set(getattr(self, "collapsed_groups", set()) or [])

    def _sync_saved_status_ui_flags(self):
        """Main thread: snapshot list mở/đóng và nhóm thu gọn cho worker."""
        self._saved_list_open_flag = self._read_saved_list_open_tk()
        self._saved_collapsed_snapshot = set(getattr(self, "collapsed_groups", set()) or [])

    def _wake_saved_status_workers(self):
        ev = getattr(self, "_status_wake", None)
        if ev is not None:
            ev.set()

    def _drain_status_ui_q(self):
        q = getattr(self, "_status_ui_q", None)
        if q is None:
            return
        n = 0
        while n < 80:
            try:
                cid, online = q.get_nowait()
            except Exception:
                break
            n += 1
            try:
                self._apply_saved_computer_status(cid, online)
            except Exception:
                pass

    def _pump_saved_status_ui(self):
        self._sync_saved_status_ui_flags()
        self._drain_status_ui_q()
        try:
            self._expire_stale_online_probes()
        except Exception:
            pass
        try:
            self._ensure_open_groups_loop_alive()
        except Exception:
            pass
        try:
            self.after(80, self._pump_saved_status_ui)
        except Exception:
            pass

    def _saved_id_is_expanded(self, clean_id):
        if not self._saved_list_is_open():
            return False
        groups = getattr(self, "_saved_id_groups", {}) or {}
        grp = groups.get(clean_id, "")
        if not grp:
            grp = groups.get(self._canonical_saved_id(clean_id), "")
        return grp not in self._saved_collapsed_set()

    @staticmethod
    def _saved_group_sort_key(grp):
        return (1, grp) if not grp else (0, str(grp).lower())

    def _iter_saved_computer_ids(self):
        for cid, grp, _name in self._list_saved_computers_meta():
            yield cid, grp

    def _list_saved_computers_meta(self):
        """[(clean_id, group, name), ...] — luôn đọc XML/cache, kể cả khi list đang đóng."""
        out = []
        try:
            computers = self.load_saved_computers()
        except Exception:
            return out
        groups = getattr(self, "_saved_id_groups", None)
        if groups is None:
            self._saved_id_groups = {}
            groups = self._saved_id_groups
        for comp in computers:
            cid = str(comp.get("id") or "").replace(" ", "")
            if not cid:
                continue
            grp = (comp.get("group") or "").strip()
            name = str(comp.get("name") or "")
            groups[cid] = grp
            out.append((cid, grp, name))
        return out

    def _saved_status_partitions(self):
        """Tách máy theo trạng thái list: expanded (thứ tự nhóm trên→dưới), collapsed, all."""
        rows = self._list_saved_computers_meta()
        all_ids = [cid for cid, _g, _n in rows]
        if not self._saved_list_is_open():
            return [], [], all_ids
        collapsed = self._saved_collapsed_set()
        by_grp = {}
        for cid, grp, name in rows:
            by_grp.setdefault(grp, []).append((cid, name))
        expanded = []
        collapsed_ids = []
        focus = getattr(self, "_status_fg_focus_group", None)
        if not focus:
            focus = getattr(self, "_status_last_active_group", None)
        grp_order = sorted(by_grp.keys(), key=self._saved_group_sort_key)
        if focus in by_grp and focus not in collapsed:
            grp_order = [focus] + [g for g in grp_order if g != focus]
        for grp in grp_order:
            items = by_grp[grp]
            items.sort(key=lambda it: it[1].lower())
            ids = [cid for cid, _n in items]
            if grp in collapsed:
                collapsed_ids.extend(ids)
            else:
                expanded.extend(ids)
        return expanded, collapsed_ids, all_ids

    def _start_saved_status_bg(self):
        if getattr(self, "is_headless", False) or getattr(self, "is_host_only", False) or getattr(self, "_status_bg_started", False):
            return
        self._status_bg_started = True
        self._ensure_status_query_worker()
        if not getattr(self, "_status_ui_pump_started", False):
            self._status_ui_pump_started = True
            if getattr(self, "_status_ui_q", None) is None:
                self._status_ui_q = queue.Queue()
            self._pump_saved_status_ui()

    def query_computer_status(self, clean_id, priority=None):
        self._ensure_status_query_worker()
        self._start_saved_status_probe(clean_id)

    def _ids_in_saved_group(self, grp):
        want = (grp or "").strip()
        ids = []
        seen = set()

        def add(cid):
            cid = str(cid or "").replace(" ", "")
            if not cid:
                return
            key = self._canonical_saved_id(cid) or cid
            if key in seen:
                return
            seen.add(key)
            ids.append(cid)

        try:
            for cid, g, _n in self._list_saved_computers_meta():
                if (g or "").strip() == want:
                    add(cid)
        except Exception:
            pass
        groups = getattr(self, "_saved_id_groups", {}) or {}
        for cid, g in list(groups.items()):
            if (g or "").strip() == want:
                add(cid)
        return ids

    def _burst_saved_group_status(self, grp):
        """Hỏi check_online cả nhóm ngay (force) — dùng khi vừa bung nhóm."""
        self._ensure_status_query_worker()
        ids = self._ids_in_saved_group(grp)
        if not ids:
            return
        # Burst trên worker thread; giới hạn để không giữ signaling quá lâu.
        for i, cid in enumerate(ids):
            self._start_saved_status_probe(cid, force=True)
            if i + 1 < len(ids):
                time.sleep(0.02)

    def _canonical_saved_id(self, cid):
        from utils.hwid import canonical_hwid
        return canonical_hwid(str(cid or "").replace(" ", ""))

    def _is_live_saved_session(self, cid):
        """Máy của chính mình luôn online. Viewer treo sau khi host tắt không được ghim xanh."""
        cid = self._canonical_saved_id(cid)
        if not cid:
            return False
        return cid == self._canonical_saved_id(getattr(self, "my_id_clean", "") or "")

    def _next_online_gen(self, cid):
        gens = getattr(self, "_online_gen", None)
        if gens is None:
            self._online_gen = {}
            gens = self._online_gen
        n = int(gens.get(cid, 0) or 0) + 1
        gens[cid] = n
        return n

    def _clear_online_vote(self, cid):
        self._online_expect.pop(cid, None)
        self._online_got.pop(cid, None)
        self._online_any.pop(cid, None)
        deadlines = getattr(self, "_online_deadline", None)
        if deadlines is not None:
            deadlines.pop(cid, None)

    def _online_probe_pending(self, cid):
        cid = self._canonical_saved_id(cid)
        if not cid:
            return False
        lock = getattr(self, "_online_vote_lock", None)
        if lock is None:
            return False
        with lock:
            return cid in getattr(self, "_online_expect", {})

    def _start_saved_status_probe(self, cid, force=False):
        """Gửi 1 check_online, không chờ — kết quả/timeout cập nhật sau.

        force=True: hủy probe cũ và hỏi lại (burst khi bung nhóm).
        """
        cid = self._canonical_saved_id(cid)
        if not cid:
            return None
        if self._is_live_saved_session(cid):
            self.update_saved_computer_status(cid, True)
            return None
        lock = getattr(self, "_online_vote_lock", None)
        if lock is None:
            return None
        # Chỉ lấy ref socket dưới signaling_lock — KHÔNG giữ lock khi send.
        # Giữ signaling_lock suốt sendall dễ deadlock với luồng reconnect signaling.
        try:
            with self.signaling_lock:
                sock = getattr(self, "primary_signaling_socket", None)
        except Exception:
            sock = getattr(self, "primary_signaling_socket", None)
        if not sock:
            return None
        try:
            with lock:
                if cid in getattr(self, "_online_expect", {}):
                    if not force:
                        return None
                    self._clear_online_vote(cid)
                gen = self._next_online_gen(cid)
                self._online_expect[cid] = 1
                self._online_got[cid] = 0
                self._online_any[cid] = False
                if getattr(self, "_online_deadline", None) is None:
                    self._online_deadline = {}
                self._online_deadline[cid] = time.time() + 0.9
            req = json.dumps({"action": "check_online", "target": cid})
            ok = send_msg(sock, req.encode("utf-8"), APP_KEY)
            if ok is False:
                raise OSError("check_online send failed")
            return gen
        except Exception as e:
            if lock is not None:
                with lock:
                    self._clear_online_vote(cid)
            try:
                self.update_saved_computer_status(cid, False)
            except Exception:
                pass
            now = time.time()
            last = float(getattr(self, "_status_probe_err_log_at", 0) or 0)
            if now - last > 5.0:
                self._status_probe_err_log_at = now
                print(f"[StatusScan] check_online failed for {cid}: {e}")
            return None

    def _expire_stale_online_probes(self):
        lock = getattr(self, "_online_vote_lock", None)
        deadlines = getattr(self, "_online_deadline", None)
        if lock is None or not deadlines:
            return
        now = time.time()
        expired = []
        with lock:
            for cid, due in list(deadlines.items()):
                if now < due:
                    continue
                gen = getattr(self, "_online_gen", {}).get(cid)
                if cid in getattr(self, "_online_expect", {}):
                    expired.append((cid, gen))
                else:
                    deadlines.pop(cid, None)
        for cid, gen in expired:
            self.check_and_default_offline(cid, gen)

    def _pace_status_probe(self, started, gap, abort_on_open_burst=False):
        """Chờ đủ gap giữa 2 lần probe. True = cần restart vòng (vừa bung nhóm)."""
        while True:
            remain = gap - (time.time() - started)
            if remain <= 0:
                return False
            if abort_on_open_burst and getattr(self, "_status_fg_focus_group", None) is not None:
                return True
            slice_s = min(0.1, remain)
            ev = getattr(self, "_status_wake", None)
            if ev is None:
                time.sleep(slice_s)
                continue
            if ev.wait(timeout=slice_s):
                ev.clear()
                if abort_on_open_burst and getattr(self, "_status_fg_focus_group", None) is not None:
                    return True

    def _wait_probe_slot(self, cid, timeout_s=1.0, abort_on_open_burst=False):
        """Chờ probe trước xong (hoặc timeout) rồi mới hỏi máy này — tránh skip cả vòng."""
        deadline = time.time() + max(0.05, float(timeout_s or 0))
        while time.time() < deadline:
            try:
                self._expire_stale_online_probes()
            except Exception:
                pass
            if not self._online_probe_pending(cid):
                return True
            if abort_on_open_burst and getattr(self, "_status_fg_focus_group", None) is not None:
                return False
            time.sleep(0.05)
        try:
            self._expire_stale_online_probes()
        except Exception:
            pass
        return not self._online_probe_pending(cid)

    def _probe_one_saved_id(self, cid, gap, abort_on_open_burst=False, force=False):
        """Hỏi check_online 1 máy rồi pace theo gap. True = restart vòng."""
        # Open-groups: force hỏi lại để vòng quét nhanh không kẹt chờ vote cũ
        wait_s = 0.05 if force else 1.0
        self._wait_probe_slot(cid, timeout_s=wait_s, abort_on_open_burst=abort_on_open_burst)
        if self._online_probe_pending(cid):
            if force:
                pass  # _start_saved_status_probe(force=True) sẽ xóa vote cũ
            else:
                try:
                    self.check_and_default_offline(self._canonical_saved_id(cid))
                except Exception:
                    pass
        started = time.time()
        self._start_saved_status_probe(cid, force=force)
        return self._pace_status_probe(started, gap, abort_on_open_burst=abort_on_open_burst)

    def _touch_open_groups_heartbeat(self):
        self._status_open_loop_heartbeat = time.time()

    def _ensure_open_groups_loop_alive(self):
        """UI pump: nếu vòng open-groups im >5s thì khởi động lại thread."""
        if not getattr(self, "_status_query_worker_started", False):
            return
        if getattr(self, "is_headless", False) or getattr(self, "is_host_only", False):
            return
        now = time.time()
        hb = float(getattr(self, "_status_open_loop_heartbeat", 0) or 0)
        # Chưa từng đập (thread mới) — cho 3s khởi động
        if hb <= 0:
            self._status_open_loop_heartbeat = now
            return
        if now - hb < 5.0:
            return
        last_restart = float(getattr(self, "_status_open_loop_restart_at", 0) or 0)
        if now - last_restart < 5.0:
            return
        self._status_open_loop_restart_at = now
        self._status_open_loop_heartbeat = now
        self._status_open_loop_gen = int(getattr(self, "_status_open_loop_gen", 0) or 0) + 1
        print("[StatusScan] open-groups loop stalled — restarting thread")
        threading.Thread(
            target=self._saved_status_open_groups_loop,
            daemon=True,
            name="SavedStatusOpenGroups",
        ).start()

    def _saved_status_open_groups_loop(self):
        """Luôn chạy riêng: quét máy trong nhóm đang mở — round-robin nhanh, đáp ứng ngay khi máy online."""
        gap = 0.08
        my_gen = int(getattr(self, "_status_open_loop_gen", 0) or 0)
        self._touch_open_groups_heartbeat()
        while True:
            try:
                if int(getattr(self, "_status_open_loop_gen", 0) or 0) != my_gen:
                    return  # bị thread mới thay thế
                self._touch_open_groups_heartbeat()
                if getattr(self, "is_headless", False):
                    time.sleep(1.0)
                    continue

                focus = getattr(self, "_status_fg_focus_group", None)
                if focus is not None:
                    self._status_fg_focus_group = None
                    self._status_last_active_group = focus
                    if self._saved_list_is_open():
                        self._burst_saved_group_status(focus)
                        self._status_fg_scan_ids = list(self._ids_in_saved_group(focus))
                        self._status_fg_scan_idx = 0
                    self._touch_open_groups_heartbeat()
                    time.sleep(0.1)
                    continue

                if not self._saved_list_is_open():
                    self._status_fg_scan_ids = None
                    self._status_fg_scan_idx = 0
                    time.sleep(0.25)
                    continue

                try:
                    self._expire_stale_online_probes()
                except Exception:
                    pass

                expanded, _collapsed, _all_ids = self._saved_status_partitions()
                scan_ids = getattr(self, "_status_fg_scan_ids", None)
                if not scan_ids:
                    scan_ids = list(expanded)
                    self._status_fg_scan_ids = scan_ids
                    self._status_fg_scan_idx = 0

                if not scan_ids:
                    self._status_fg_scan_ids = None
                    self._status_fg_scan_idx = 0
                    time.sleep(0.25)
                    continue

                n = len(scan_ids)
                idx = int(getattr(self, "_status_fg_scan_idx", 0) or 0) % n
                cid = scan_ids[idx]
                nxt = (idx + 1) % n
                self._status_fg_scan_idx = nxt
                if nxt == 0:
                    # Hết vòng → lấy lại danh sách expanded (có thể đổi khi bung/thu)
                    self._status_fg_scan_ids = None
                    # Nghỉ 1.5s giữa các chu kỳ quét mở — nếu có bung nhóm mới sẽ được wake ngay lập tức
                    if self._pace_status_probe(time.time(), 1.5, abort_on_open_burst=True):
                        continue

                if not self._saved_id_is_expanded(cid):
                    # Máy đã thu nhóm — bỏ qua, không spin CPU
                    time.sleep(0.01)
                    continue

                if self._probe_one_saved_id(cid, gap, abort_on_open_burst=True, force=True):
                    continue
            except Exception as e:
                self._touch_open_groups_heartbeat()
                now = time.time()
                last = float(getattr(self, "_status_open_loop_err_at", 0) or 0)
                if now - last > 5.0:
                    self._status_open_loop_err_at = now
                    print(f"[StatusScan] open-groups loop error: {e}")
                time.sleep(0.5)

    def _saved_status_full_list_loop(self):
        """Luôn chạy riêng: list đóng → mọi máy 2s/máy; list mở → nhóm thu gọn 5s/máy."""
        gap_closed = 2.0
        gap_collapsed_open = 5.0
        while True:
            try:
                if getattr(self, "is_headless", False):
                    time.sleep(1.0)
                    continue
                list_open = self._saved_list_is_open()
                _expanded, collapsed_ids, all_ids = self._saved_status_partitions()
                if list_open:
                    targets = collapsed_ids
                    gap = gap_collapsed_open
                else:
                    targets = all_ids
                    gap = gap_closed
                if not targets:
                    time.sleep(0.4)
                    continue
                for cid in targets:
                    if getattr(self, "is_headless", False):
                        break
                    now_open = self._saved_list_is_open()
                    if now_open != list_open:
                        break
                    # List mở: máy đang ở nhóm bung do open-groups loop lo.
                    if now_open and self._saved_id_is_expanded(cid):
                        continue
                    try:
                        self._expire_stale_online_probes()
                    except Exception:
                        pass
                    if self._probe_one_saved_id(cid, gap, abort_on_open_burst=False, force=False):
                        break
            except Exception as e:
                now = time.time()
                last = float(getattr(self, "_status_full_loop_err_at", 0) or 0)
                if now - last > 5.0:
                    self._status_full_loop_err_at = now
                    print(f"[StatusScan] full-list loop error: {e}")
                time.sleep(0.5)

    def _ensure_status_query_worker(self):
        if getattr(self, "_status_query_worker_started", False):
            return
        self._status_query_worker_started = True
        self._online_vote_lock = threading.Lock()
        self._online_expect = {}
        self._online_got = {}
        self._online_any = {}
        self._online_gen = {}
        self._online_deadline = {}
        self._status_fg_scan_ids = None
        self._status_fg_scan_idx = 0
        self._status_open_loop_heartbeat = time.time()
        self._status_open_loop_gen = int(getattr(self, "_status_open_loop_gen", 0) or 0)
        if getattr(self, "_status_wake", None) is None:
            self._status_wake = threading.Event()
        if not hasattr(self, "_status_offline_strikes"):
            self._status_offline_strikes = {}

        threading.Thread(
            target=self._saved_status_open_groups_loop,
            daemon=True,
            name="SavedStatusOpenGroups",
        ).start()
        threading.Thread(
            target=self._saved_status_full_list_loop,
            daemon=True,
            name="SavedStatusFullList",
        ).start()
        try:
            if threading.current_thread() is threading.main_thread() and not getattr(self, "_status_ui_pump_started", False):
                self._status_ui_pump_started = True
                if getattr(self, "_status_ui_q", None) is None:
                    self._status_ui_q = queue.Queue()
                self._pump_saved_status_ui()
        except Exception:
            pass

    def _on_check_online_result(self, target, online):
        base = self._canonical_saved_id(target)
        if not base:
            return
        lock = getattr(self, "_online_vote_lock", None)
        if lock is None or not hasattr(self, "_online_expect"):
            self.update_saved_computer_status(base, online)
            return
        apply_now = False
        final = False
        with lock:
            if base not in self._online_expect:
                # Trả lời trễ / sau timeout — vẫn cập nhật UI (shutdown mềm về offline ngay).
                apply_now = True
                final = bool(online)
            elif online:
                self._online_any[base] = True
                apply_now = True
                final = True
                self._clear_online_vote(base)
            else:
                self._online_got[base] = self._online_got.get(base, 0) + 1
                if self._online_got[base] >= self._online_expect.get(base, 1):
                    apply_now = True
                    final = bool(self._online_any.get(base))
                    self._clear_online_vote(base)
        if apply_now:
            self.update_saved_computer_status(base, final)


    def check_and_default_offline(self, clean_id, gen=None):
        clean_id = self._canonical_saved_id(clean_id)
        lock = getattr(self, "_online_vote_lock", None)
        still_waiting = False
        any_on = False
        if lock is not None and hasattr(self, "_online_expect"):
            with lock:
                if gen is not None and getattr(self, "_online_gen", {}).get(clean_id) != gen:
                    return
                if clean_id in self._online_expect:
                    still_waiting = True
                    any_on = bool(self._online_any.get(clean_id))
                    self._clear_online_vote(clean_id)
        if not still_waiting:
            return
        if any_on or self._is_live_saved_session(clean_id):
            self.update_saved_computer_status(clean_id, True)
            return
        self.update_saved_computer_status(clean_id, False)


    def update_saved_computer_status(self, partner_id, is_online):
        if threading.current_thread() is not threading.main_thread():
            q = getattr(self, "_status_ui_q", None)
            if q is not None:
                try:
                    q.put((partner_id, bool(is_online)))
                    return
                except Exception:
                    pass
        self._apply_saved_computer_status(partner_id, is_online)

    def _apply_saved_computer_status(self, partner_id, is_online):
        from utils.hwid import canonical_hwid
        clean_id = canonical_hwid(partner_id)
        if not clean_id:
            return
        if self._is_live_saved_session(clean_id):
            is_online = True
        known = getattr(self, "_status_online", None)
        prev = None
        if known is not None:
            prev = known.get(clean_id)
            if prev is None:
                raw = str(partner_id or "").replace(" ", "")
                prev = known.get(raw)
            known[clean_id] = bool(is_online)
            raw = str(partner_id or "").replace(" ", "")
            if raw and raw != clean_id:
                known[raw] = bool(is_online)
        getattr(self, "_status_scanned", set()).add(clean_id)
        status_changed = (prev is None) or (bool(prev) != bool(is_online))
        new_color = "#00F5D4" if is_online else "#E05252"
        dots = getattr(self, "status_dots_widgets", None) or {}
        for key, widgets in list(dots.items()):
            if key != clean_id and self._canonical_saved_id(key) != clean_id:
                continue
            for dot_widget in widgets:
                try:
                    if dot_widget.winfo_exists() and dot_widget.cget("fg") != new_color:
                        dot_widget.config(fg=new_color)
                        from gui.components import apply_row_online_state
                        apply_row_online_state(getattr(dot_widget, "_row_root", None), bool(is_online), self.card_color, (self.text_white, self.text_gray))
                except Exception:
                    pass
        if status_changed and hasattr(self, '_reorder_saved_computers_func'):
            self.after(50, self._reorder_saved_computers_func)

