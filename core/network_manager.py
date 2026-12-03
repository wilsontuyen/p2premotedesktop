import os
import sys
import time
import json
import socket
import struct
import threading
import subprocess
import tkinter as tk
import select
import traceback
import tempfile
import platform
import psutil
import re
import random
import multiprocessing as mp
from tkinter import ttk, messagebox
try:
    from PIL import Image, ImageTk
except ImportError:
    pass

from core.i18n import _
from core.config import *
import core.config
from utils.hwid import get_local_ip, get_public_ip, get_public_ipv6
from network.socket_utils import socket_passwords, force_close_socket, APP_KEY


from network.socket_utils import send_msg, recv_msg, is_lan_socket, tune_socket_for_lan_bulk
from utils.vpn_discovery import (
    detect_vpn_interfaces, scan_vpn_network, scan_custom_range, probe_single_host, match_saved_computer,
    hash_password_md5, get_last_seen_epoch, format_last_seen_str,
    deduplicate_lan_peers, are_same_machine, merge_peers, release_ip_from_other_peers, get_all_local_ipv4,
    parse_ip_range_input, connect_tcp_any_route, is_in_physical_lan_subnet
)
from utils.logger import log_debug, log_connection_event


def _peer_lan_password(info):
    """Lấy mật khẩu plaintext đã lưu riêng cho máy LAN/VPN (mã hóa trong lan_peers.json),
    dùng cho máy không nằm trong 'Danh sách máy tính đã lưu'."""
    try:
        enc = (info or {}).get("lan_password_enc")
        if enc:
            from core.host import decrypt_text
            return decrypt_text(enc) or ""
    except Exception:
        pass
    return ""


def _handshake_is_android(res):
    if not isinstance(res, dict):
        return False
    if res.get("is_android"):
        return True
    osr = str(res.get("os_release") or "").lower()
    if "android" in osr:
        return True
    name = str(res.get("computer_name") or "")
    if name.startswith("MC-Android"):
        return True
    return False


def _is_process_alive(proc):
    """Kiểm tra tiến trình còn chạy an toàn, tránh ValueError khi process object đã bị close()."""
    if proc is None:
        return False
    try:
        return bool(proc.is_alive())
    except (ValueError, OSError, AssertionError):
        return False
    except Exception:
        return False


def _safe_queue_put(q, item):
    """Đẩy dữ liệu vào multiprocessing.Queue an toàn nếu queue chưa bị đóng."""
    if q is None:
        return
    try:
        q.put(item)
    except Exception:
        pass


def _can_close_process_handle(proc):
    """Chỉ đóng handle Process khi tiến trình đã dừng và không còn monitor/connect thread nào giữ tham chiếu."""
    if proc is None or getattr(proc, "_closed_handle", False):
        return False
    if _is_process_alive(proc):
        return False
    if getattr(proc, "_monitor_started", False) and not getattr(proc, "_monitor_done", False):
        return False
    if getattr(proc, "_active_connect_count", 0) > 0:
        return False
    return True


def _safe_close_process_handle(proc):
    """Đóng Process handle an toàn đúng một lần."""
    if not _can_close_process_handle(proc):
        return
    try:
        proc.close()
        proc._closed_handle = True
    except ValueError:
        proc._closed_handle = True
    except Exception:
        pass


def client_android_speed_test(sock, password, status_cb=None):
    """Mở khóa startFrameSender trên host Android.

    Handshake Android gọi triggerFullFrame() (xóa lastJpegBytes). Trong lúc
    đọc dummy, ImageReader kịp ghi lại JPEG cache. Gửi result quá sớm
    → FrameSender vào lúc cache trống, phải đợi capture mới (chậm hơn).
    """
    def _status(msg):
        if status_cb:
            try:
                status_cb(msg)
            except Exception:
                pass

    net_class, avg_ping, bandwidth = "medium", 50.0, 10.0
    try:
        sock.settimeout(8.0)
        _status(_("Đang kiểm tra chất lượng mạng..."))
        t0 = time.time()
        send_msg(sock, json.dumps({"action": "speed_test_ping"}).encode("utf-8"), password)
        pong_msg = recv_msg(sock, password)
        if pong_msg:
            try:
                pong_data = json.loads(pong_msg.decode("utf-8"))
            except Exception:
                pong_data = {}
            if pong_data.get("action") == "speed_test_pong":
                avg_ping = (time.time() - t0) * 1000.0

        send_msg(sock, json.dumps({"action": "speed_test_bw_req"}).encode("utf-8"), password)
        bw_start_msg = recv_msg(sock, password)
        if bw_start_msg:
            try:
                bw_start_data = json.loads(bw_start_msg.decode("utf-8"))
            except Exception:
                bw_start_data = {}
            if bw_start_data.get("action") == "speed_test_bw_start":
                dummy_size = int(bw_start_data.get("size", 1572864))
                dummy_size = max(1024, min(dummy_size, 1572864))
                got = b""
                t_bw = time.time()
                while len(got) < dummy_size:
                    chunk = sock.recv(min(65536, dummy_size - len(got)))
                    if not chunk:
                        break
                    got += chunk
                dur = time.time() - t_bw
                if dur > 0 and len(got) == dummy_size:
                    bandwidth = (dummy_size * 8.0) / (dur * 1024.0 * 1024.0)

        if bandwidth >= 20.0 and avg_ping <= 45.0:
            net_class = "high"
        elif bandwidth < 5.0 or avg_ping > 95.0:
            net_class = "low"
        else:
            net_class = "medium"
    except Exception as e:
        print(f"[Client] Android speed test error: {e}")
        net_class, avg_ping, bandwidth = "medium", 50.0, 10.0
    finally:
        try:
            sock.settimeout(None)
        except Exception:
            pass
    try:
        send_msg(sock, json.dumps({
            "action": "speed_test_result",
            "net_class": net_class,
            "ping": avg_ping,
            "bandwidth": bandwidth,
        }).encode("utf-8"), password)
    except Exception:
        pass
    return net_class, avg_ping, bandwidth


def client_quick_link_probe(sock, password, status_cb=None):
    """Phân loại mạng nhanh rồi cho host gửi khung hình. LAN bỏ đo băng thông (tiết kiệm vài giây)."""
    def _status(msg):
        if status_cb:
            try:
                status_cb(msg)
            except Exception:
                pass

    if is_lan_socket(sock):
        # Không gửi result trước khi mở viewer: host sẽ flood JPEG trên LAN
        # rồi multiprocessing nhân socket → Win7/LAN RST ngay ("mất kết nối").
        return "high", 1.0, 100.0

    _status(_("Đang kiểm tra chất lượng mạng..."))
    net_class, ping, bandwidth = "medium", 50.0, 10.0
    try:
        sock.settimeout(5.0)
        t0 = time.time()
        send_msg(sock, json.dumps({"action": "speed_test_ping"}).encode("utf-8"), password)
        pong_msg = recv_msg(sock, password)
        if pong_msg:
            pong_data = json.loads(pong_msg.decode("utf-8"))
            if pong_data.get("action") == "speed_test_pong":
                ping = (time.time() - t0) * 1000.0
                _status(_("Đang đo tốc độ mạng (Ping: {ping:.1f}ms)...").format(ping=ping))
        dummy_size = 262144
        if ping > 200.0:
            dummy_size = 65536
        elif ping > 50.0:
            dummy_size = 131072
        send_msg(sock, json.dumps({
            "action": "speed_test_bw_req",
            "suggested_size": dummy_size,
        }).encode("utf-8"), password)
        bw_start_msg = recv_msg(sock, password)
        if bw_start_msg:
            bw_start_data = json.loads(bw_start_msg.decode("utf-8"))
            if bw_start_data.get("action") == "speed_test_bw_start":
                dummy_size = int(bw_start_data.get("size", dummy_size))
                t_start = time.time()
                got = b""
                while len(got) < dummy_size:
                    chunk = sock.recv(min(65536, dummy_size - len(got)))
                    if not chunk:
                        break
                    got += chunk
                dur = time.time() - t_start
                if dur > 0 and len(got) == dummy_size:
                    bandwidth = (dummy_size * 8.0) / (dur * 1024.0 * 1024.0)
        if bandwidth >= 20.0 and ping <= 45.0:
            net_class = "high"
        elif bandwidth < 5.0 or ping > 95.0:
            net_class = "low"
        else:
            net_class = "medium"
    except Exception as e:
        print(f"[Client] Speed test error: {e}")
        net_class, ping, bandwidth = "medium", 50.0, 10.0
    finally:
        try:
            sock.settimeout(None)
        except Exception:
            pass
    try:
        send_msg(sock, json.dumps({
            "action": "speed_test_result",
            "net_class": net_class,
            "ping": ping,
            "bandwidth": bandwidth,
        }).encode("utf-8"), password)
    except Exception:
        pass
    return net_class, ping, bandwidth
from network.upnp import attempt_upnp_forward
try:
    from host_build_flag import HOST_ONLY_BUILD, QUICKSUPPORT_BUILD
except Exception:
    HOST_ONLY_BUILD = False
    QUICKSUPPORT_BUILD = False
if HOST_ONLY_BUILD or QUICKSUPPORT_BUILD:
    run_client_viewer_loop = None
else:
    from core.viewer import run_client_viewer_loop

if getattr(sys, 'frozen', False):
    app_dir = os.path.dirname(sys.executable)
else:
    app_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

class NetworkMixin:
    def _is_host_only_app(self):
        """Host build / host.mode: incoming sessions only — no outbound viewer."""
        return bool(getattr(self, "is_host_only", False) or HOST_ONLY_BUILD)

    def add_firewall_rule_for_app(self):
        # Dùng COM HNetCfg.FwPolicy2 thay cho `netsh` qua shell=True: spawn cmd.exe lúc
        # app autostart ngay sau khi login, nếu user bấm Shutdown/Restart liền thì
        # cmd.exe chết khi khởi tạo DLL và bật dialog "cmd.exe - Application Error 0xc0000142".
        if sys.platform != "win32":
            return
        try:
            from os_utils.windows_system import ensure_firewall_rule_native
            is_comp = getattr(sys, "frozen", False) or ("__compiled__" in globals()) or hasattr(sys, "__compiled__")
            inner_exe = os.path.abspath(sys.executable) if is_comp else os.path.abspath(sys.argv[0])
            rule_prefix = "EasyQuickSupport_P2P" if getattr(self, "is_quicksupport", False) else "EasyRemoteDesktop_P2P"
            ensure_firewall_rule_native(rule_prefix, inner_exe)
            if is_comp:
                from core.config import get_outer_executable
                outer_exe = get_outer_executable()
                if outer_exe and os.path.normcase(outer_exe) != os.path.normcase(inner_exe):
                    ensure_firewall_rule_native(rule_prefix + "_Launcher", outer_exe)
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

    def show_wol_notification(self, computer_name="", peer_id="", parent_win=None):
        """Hiển thị dialog nhỏ thông báo 'Đang bật máy <Tên máy tính> - <ID>'."""
        try:
            import tkinter as tk
            p = parent_win
            if not p or not getattr(p, "winfo_exists", lambda: False)():
                p = getattr(self, "lan_computers_dialog", None)
            if not p or not getattr(p, "winfo_exists", lambda: False)():
                p = getattr(self, "root", None) or self

            clean_id = ''.join(ch for ch in str(peer_id) if ch.isdigit())
            fmt_id = f"{clean_id[:3]} {clean_id[3:6]} {clean_id[6:9]} {clean_id[9:]}" if len(clean_id) == 12 else (peer_id or clean_id)
            comp_name = computer_name or _("Máy tính")

            template = _("Đang bật máy {name} - {id}")
            if "{name}" in template:
                msg_title = template.format(name=comp_name, id=fmt_id)
            else:
                msg_title = f"{_('Đang bật máy')} {comp_name} - {fmt_id}"

            from gui.ctk_ui import make_ctk_card, make_ctk_label, make_ctk_button, center_toplevel_96dpi
            top = tk.Toplevel(p)
            top.withdraw()
            top.title(_("Bật nguồn (WOL)"))
            bg_col = getattr(self, "bg_color", "#FFFFFF")
            text_col = getattr(self, "text_white", "#000000")
            gray_col = getattr(self, "text_gray", "#666666")
            btn_col = getattr(self, "btn_color", "#0088CC")
            btn_hover_col = getattr(self, "btn_hover", "#006699")

            top.configure(bg=bg_col)
            top.resizable(False, False)
            top.attributes("-topmost", True)
            try:
                top.transient(p)
            except Exception:
                pass

            card = make_ctk_card(top, app=self, corner_radius=14)
            card.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

            inner = make_ctk_card(card, app=self, fg_color="transparent", corner_radius=0)
            inner.pack(fill=tk.BOTH, expand=True, padx=16, pady=(14, 8))

            make_ctk_label(inner, text="⚡", app=self, fg="#F39C12", font_size=26, bold=True).pack(
                side=tk.LEFT, padx=(0, 12)
            )

            txt_frame = make_ctk_card(inner, app=self, fg_color="transparent", corner_radius=0)
            txt_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

            make_ctk_label(
                txt_frame, text=msg_title, app=self, fg=text_col, font_size=13, bold=True,
                wraplength=285, justify=tk.LEFT, anchor="w"
            ).pack(anchor=tk.W, pady=(0, 3))

            make_ctk_label(
                txt_frame, text=_("Đã gửi tín hiệu Wake-on-LAN qua mạng..."), app=self,
                fg=gray_col, font_size=11, justify=tk.LEFT, anchor="w"
            ).pack(anchor=tk.W)

            btn_close = make_ctk_button(
                card, f"{_('Đóng')} (5s)", top.destroy, app=self,
                fg=btn_col, hover=btn_hover_col, width=110, height=32, font_size=12
            )
            btn_close.pack(side=tk.BOTTOM, pady=(0, 12))

            center_toplevel_96dpi(top, p, 400, 155)
            top.deiconify()
            from gui.components import setup_dialog_keyboard
            setup_dialog_keyboard(
                top,
                on_enter=top.destroy,
                on_escape=top.destroy,
                default_focus=btn_close,
                parent=p,
                accent_color=btn_col,
            )

            def _update_wol_countdown(remaining):
                try:
                    if not top.winfo_exists():
                        return
                    if remaining > 0:
                        btn_close.config(text=f"{_('Đóng')} ({remaining}s)")
                        top.after(1000, _update_wol_countdown, remaining - 1)
                    else:
                        top.destroy()
                except Exception:
                    pass

            top.after(1000, _update_wol_countdown, 4)
        except Exception as e:
            print(f"[WOL] Notification error: {e}")

    def wake_on_lan(self, mac_str, extra_ips=None, computer_name="", peer_id="", parent_win=None):
        if computer_name or peer_id:
            try:
                self.show_wol_notification(computer_name=computer_name, peer_id=peer_id, parent_win=parent_win)
            except Exception:
                pass
        # mac_str can be multiple MACs separated by comma
        dest_ips = ["255.255.255.255"]
        try:
            local_ips = getattr(self, 'local_ip', get_local_ip()).split(',')
            for lip in local_ips:
                lip = lip.strip()
                if lip and not lip.startswith('127.'):
                    parts = lip.split('.')
                    if len(parts) == 4:
                        dest_ips.append(f"{parts[0]}.{parts[1]}.{parts[2]}.255")
        except Exception:
            pass
        for extra in extra_ips or []:
            if not extra:
                continue
            for ip in str(extra).split(","):
                ip = ip.strip()
                if ip and ip not in dest_ips:
                    dest_ips.append(ip)
                    parts = ip.split(".")
                    if len(parts) == 4:
                        bcast = f"{parts[0]}.{parts[1]}.{parts[2]}.255"
                        if bcast not in dest_ips:
                            dest_ips.append(bcast)
        sent_any = False
        for m in mac_str.split(','):
            m = m.strip()
            if not m: continue
            try:
                # Remove common separators
                mac = m.replace(':', '').replace('-', '').replace('.', '')
                if len(mac) != 12:
                    continue
                data = bytes.fromhex('F' * 12 + mac * 16)
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                for ip in dest_ips:
                    for port in (9, 7):
                        try:
                            sock.sendto(data, (ip, port))
                        except Exception:
                            pass
                sock.close()
                sent_any = True
                self.update_status(_("Đã gửi Wake-On-Lan tới MAC {mac}").format(mac=m), is_success=True)
            except Exception as e:
                print(f"[WOL] Lỗi gửi Wake-On-Lan tới MAC {m}: {e}")
        if not sent_any:
            print("[WOL] Không gửi được: MAC trống hoặc không hợp lệ.")

    def sync_received_host_mac(self, target_id, target_name, host_macs, peer_info=None):
        """Đồng bộ địa chỉ MAC nhận được từ Host vào lan_peers.json và saved_computers.xml rồi làm mới giao diện."""
        if not host_macs:
            return
        host_macs = str(host_macs).strip()
        if not host_macs:
            return
        clean_id = ''.join(ch for ch in str(target_id or '') if ch.isdigit())
        comp_name = str(target_name or '').strip()
        with self.lan_peers_lock:
            if peer_info is not None:
                peer_info["macs"] = host_macs
            for pk, pv in self.lan_peers.items():
                if pk == clean_id or are_same_machine(pk, pv, clean_id, {"hwid": clean_id, "computer_name": comp_name}):
                    pv["macs"] = host_macs
        self.save_lan_peers()
        try:
            if hasattr(self, 'load_saved_computers') and hasattr(self, 'save_saved_computers'):
                comps = self.load_saved_computers()
                updated = False
                for c in comps:
                    c_id_clean = ''.join(ch for ch in str(c.get('id', '')) if ch.isdigit())
                    c_name_lower = str(c.get('name', '')).strip().lower()
                    if (clean_id and c_id_clean == clean_id) or (comp_name and comp_name.lower() == c_name_lower):
                        c["mac"] = host_macs
                        updated = True
                if updated:
                    self.save_saved_computers(comps)
        except Exception as e:
            print(f"[Network] Error updating saved_computers with host MAC: {e}")
        def _refresh_mac_ui():
            try:
                fn = getattr(self, "_lan_refresh_list_func", None)
                if callable(fn):
                    fn()
            except Exception:
                pass
            try:
                rfn = getattr(self, "_reorder_saved_computers_func", None)
                if callable(rfn):
                    rfn()
            except Exception:
                pass
        try:
            self.after(50, _refresh_mac_ui)
        except Exception:
            pass

    # ==================== LAN DISCOVERY (UDP Broadcast) ====================
    def start_lan_discovery(self):
        """Khởi chạy 2 luồng: beacon broadcaster và beacon listener cho LAN Discovery."""
        threading.Thread(target=self._lan_beacon_sender, daemon=True).start()
        threading.Thread(target=self._lan_beacon_listener, daemon=True).start()
        print("[LAN Discovery] Started beacon sender and listener threads.")

    def _lan_beacon_sender(self):
        """Phát UDP broadcast beacon mỗi LAN_BEACON_INTERVAL giây."""
        import platform
        
        comp_name = platform.node()
        # Host Windows build does not advertise as Android.
        if not self._is_host_only_app():
            try:
                import os, sys
                is_android = 'ANDROID_ARGUMENT' in os.environ or 'ANDROID_BOOTLOGO' in os.environ
                if hasattr(sys, 'getandroidapilevel'):
                    is_android = True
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
                        comp_name = f"MC-Android {serial}"
            except Exception:
                pass

        while getattr(self, 'running_server', True):
            if not self.is_headless and getattr(self, "is_service_active", False):
                # Service is active, GUI app should not broadcast beacon to avoid hijacking LAN connection
                time.sleep(LAN_BEACON_INTERVAL)
                continue
            try:
                beacon = json.dumps({
                    "sig": LAN_APP_SIGNATURE,
                    "hwid": self.my_id_clean,
                    "computer_name": comp_name,
                    "port": BOUND_PORT,
                    "local_ip": getattr(self, 'local_ip', get_local_ip()),
                    "macs": getattr(self, 'my_macs', "")
                }).encode('utf-8')
                
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                sock.settimeout(1.0)
                try:
                    sock.sendto(beacon, ('255.255.255.255', LAN_DISCOVERY_PORT))
                except Exception:
                    pass
                # Gửi thêm tới các subnet broadcast cụ thể (hỗ trợ router chặn global broadcast)
                try:
                    local_ips = getattr(self, 'local_ip', '').split(',')
                    for lip in local_ips:
                        lip = lip.strip()
                        if lip and not lip.startswith('127.'):
                            parts = lip.split('.')
                            if len(parts) == 4:
                                subnet_broadcast = f"{parts[0]}.{parts[1]}.{parts[2]}.255"
                                sock.sendto(beacon, (subnet_broadcast, LAN_DISCOVERY_PORT))
                except Exception:
                    pass
                sock.close()
            except Exception as e:
                print(f"[LAN Discovery] Beacon send error: {e}")
            time.sleep(LAN_BEACON_INTERVAL)

    def _lan_beacon_listener(self):
        """Lắng nghe UDP broadcast beacon từ các máy khác trong LAN."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        try:
            sock.bind(('', LAN_DISCOVERY_PORT))
        except Exception as e:
            print(f"[LAN Discovery] Cannot bind UDP listener on port {LAN_DISCOVERY_PORT}: {e}")
            return
        sock.settimeout(2.0)
        
        while getattr(self, 'running_server', True):
            try:
                data, addr = sock.recvfrom(4096)
                try:
                    beacon = json.loads(data.decode('utf-8'))
                except Exception:
                    continue
                    
                # Xác thực beacon
                if beacon.get("sig") != LAN_APP_SIGNATURE:
                    continue
                    
                peer_hwid = beacon.get("hwid", "")
                # Bỏ qua chính mình
                if peer_hwid == self.my_id_clean:
                    continue
                    
                clean_peer_hwid = ''.join(ch for ch in str(peer_hwid) if ch.isdigit())
                peer_info = {
                    "computer_name": beacon.get("computer_name", "Unknown"),
                    "name_verified": True,
                    "hwid_verified": (len(clean_peer_hwid) == 12),
                    "local_ip": beacon.get("local_ip", addr[0]),
                    "port": int(beacon.get("port", 12345)),
                    "hwid": clean_peer_hwid if len(clean_peer_hwid) == 12 else peer_hwid,
                    "macs": beacon.get("macs", ""),
                    "network_type": "LAN" if is_in_physical_lan_subnet(addr[0]) else "VPN",
                    "last_seen": time.time(),
                    "source_ip": addr[0],
                    "_live_authoritative": True,
                }
                peer_key = peer_info["hwid"]
                
                with self.lan_peers_lock:
                    matched_k = None
                    for k, v in self.lan_peers.items():
                        if k == peer_key or are_same_machine(k, v, peer_key, peer_info):
                            matched_k = k
                            break
                    old_ip = None
                    old_net = None
                    old_src = None
                    if matched_k:
                        old_info = self.lan_peers[matched_k]
                        old_ip = old_info.get("local_ip")
                        old_net = old_info.get("network_type")
                        old_src = old_info.get("source_ip")
                        peer_info = merge_peers(peer_info, old_info)
                        if matched_k != peer_key:
                            self.lan_peers.pop(matched_k, None)
                    is_new = matched_k is None
                    pruned_other = release_ip_from_other_peers(self.lan_peers, peer_key, peer_info, addr[0])
                    should_save = (
                        is_new
                        or pruned_other
                        or (old_ip != peer_info.get("local_ip"))
                        or (old_net != peer_info.get("network_type"))
                        or (old_src != peer_info.get("source_ip"))
                    )
                    self.lan_peers[peer_key] = peer_info
                    cache_map = getattr(self, "_lan_online_status_cache", None)
                    if cache_map is None:
                        cache_map = {}
                        self._lan_online_status_cache = cache_map
                    if matched_k and matched_k != peer_key:
                        cache_map.pop(matched_k, None)
                    cache_map[peer_key] = (True, time.time())
                    
                if should_save:
                    self.save_lan_peers()
                try:
                    dlg_ref = getattr(self, "lan_computers_dialog", None)
                    if dlg_ref is not None and dlg_ref.winfo_exists() and hasattr(dlg_ref, "_set_peer_online_external"):
                        pi_snap = dict(peer_info)
                        self.after(0, lambda pk=peer_key, pi=pi_snap: dlg_ref._set_peer_online_external(pk, True, pi) if dlg_ref.winfo_exists() else None)
                except Exception:
                    pass
                    
                if is_new:
                    fmt_id = f"{peer_key[:3]} {peer_key[3:6]} {peer_key[6:9]} {peer_key[9:]}" if len(peer_key) == 12 else peer_key
                    print(f"[LAN Discovery] Phát hiện máy mới: {peer_info['computer_name']} ({fmt_id}) tại {peer_info['local_ip']}:{peer_info['port']}")
            except socket.timeout:
                continue
            except Exception as e:
                if getattr(self, 'running_server', True):
                    print(f"[LAN Discovery] Listener error: {e}")
                time.sleep(1)

    def _merge_stored_lan_peers_safe(self):
        """Hợp nhất dữ liệu từ đĩa vào bộ nhớ mà KHÔNG bao giờ ghi đè làm mất các máy đang có trong bộ nhớ."""
        try:
            stored = self.load_lan_peers()
            if stored and isinstance(stored, dict):
                with self.lan_peers_lock:
                    combined = dict(self.lan_peers)
                    for sk, sv in stored.items():
                        if not isinstance(sv, dict):
                            continue
                        found_k = None
                        for mk, mv in list(combined.items()):
                            if mk == sk or are_same_machine(mk, mv, sk, sv):
                                found_k = mk
                                break
                        if found_k:
                            if get_last_seen_epoch(combined[found_k].get("last_seen", 0)) >= get_last_seen_epoch(sv.get("last_seen", 0)):
                                combined[found_k] = merge_peers(combined[found_k], sv)
                            else:
                                combined[found_k] = merge_peers(sv, combined[found_k])
                        else:
                            combined[sk] = dict(sv)
                    self.lan_peers = deduplicate_lan_peers(combined)
                self.save_lan_peers()
        except Exception:
            pass

    def show_lan_computers_dialog(self):
        """Hiển thị dialog danh sách các máy tính phát hiện được trong mạng LAN & VPN."""
        if self._is_host_only_app():
            return
        if hasattr(self, 'lan_computers_dialog') and self.lan_computers_dialog.winfo_exists():
            self._merge_stored_lan_peers_safe()
            if self.lan_computers_dialog.state() == 'withdrawn':
                self.lan_computers_dialog.deiconify()
            self.lan_computers_dialog.lift()
            self.lan_computers_dialog.focus_force()
            if hasattr(self, '_lan_refresh_list_func') and self._lan_refresh_list_func:
                self._lan_refresh_list_func()
            if hasattr(self.lan_computers_dialog, '_focus_lan_list_initial'):
                self.lan_computers_dialog._focus_lan_list_initial()
            return

        self._merge_stored_lan_peers_safe()
            
        from gui.ctk_ui import make_ctk_card, make_ctk_label, make_ctk_button, make_ctk_entry, make_ctk_checkbox, make_ctk_dialog_header, center_toplevel_96dpi
        from gui.themes import apply_ttk_theme_styles
        _cur_theme = getattr(self, "_last_applied_theme", "")
        _is_neon = (_cur_theme == "neon")
        _is_space = (_cur_theme == "space")
        _is_cyber = (_cur_theme == "cyber")
        _is_mocha = (_cur_theme == "mocha")
        dialog = tk.Toplevel(self)
        dialog.withdraw()  # Ẩn tạm thời để tính toán kích thước/vị trí tránh nháy hình
        self.lan_computers_dialog = dialog
        dialog.title(_("Máy tính trong mạng LAN & VPN"))
        dialog.resizable(True, True)
        dialog.configure(bg=self.bg_color)
        dialog.transient(self)  # Gắn transient vào cửa sổ chính để không tạo thêm icon riêng trên Taskbar (giống Danh sách máy tính đã lưu)
        apply_ttk_theme_styles(dialog, _cur_theme)

        w = 720
        h = 560
        parent_x = self.winfo_x()
        parent_y = self.winfo_y()
        parent_w = self.winfo_width()
        parent_h = self.winfo_height()

        # Căn giữa theo cả chiều ngang và chiều dọc giống dialog Danh sách máy tính đã lưu
        x = parent_x + (parent_w - w) // 2
        y = parent_y + (parent_h - h) // 2
        try:
            screen_w = self.winfo_screenwidth()
            screen_h = self.winfo_screenheight()
            if x + w > screen_w:
                x = max(10, screen_w - w - 20)
            if y + h > screen_h - 40:
                y = max(35, screen_h - h - 40)
            if x < 10:
                x = 10
            if y < 35:
                y = 35
        except Exception:
            pass

        dialog.geometry(f"{w}x{h}+{x}+{y}")
        dialog.minsize(650, 500)
        dialog.deiconify()
        dialog.lift()
        dialog.focus_force()

        # Title
        _lan_hdr_col = "#00F0FF" if _is_neon else ("#D8B4FE" if _is_space else ("#FFFFFF" if _is_cyber else ("#CBA6F7" if _is_mocha else self.btn_color)))
        _lan_sub_col = "#FF5593" if _is_neon else ("#818CF8" if _is_space else ("#9FEF00" if _is_cyber else ("#F5B895" if _is_mocha else self.text_gray)))
        lbl_title = make_ctk_label(dialog, text=_("📡 MÁY TÍNH TRONG MẠNG LAN & VPN"), app=self,
                                   fg=_lan_hdr_col, bg_fallback=self.bg_color, font_size=17, bold=True)
        lbl_title.pack(pady=(12, 2))

        lbl_desc = make_ctk_label(dialog, text=_("Kết nối trực tiếp tốc độ cao qua mạng nội bộ hoặc VPN (không qua Signaling Server)"),
                                  app=self, fg=_lan_sub_col, bg_fallback=self.bg_color, font_size=12, italic=True)
        lbl_desc.pack(pady=(0, 8))

        def get_custom_ip_file():
            data_dir = os.path.join(app_dir, "Data")
            try:
                os.makedirs(data_dir, exist_ok=True)
            except Exception:
                pass
            return os.path.join(data_dir, "custom_ip_range.json")

        def _read_lan_dialog_json():
            fpath = get_custom_ip_file()
            if os.path.exists(fpath):
                try:
                    with open(fpath, "r", encoding="utf-8") as f:
                        data = json.load(f)
                        if isinstance(data, dict):
                            return data
                except Exception:
                    pass
            return {}

        def _write_lan_dialog_json(updates):
            fpath = get_custom_ip_file()
            try:
                data = _read_lan_dialog_json()
                data.update(updates)
                with open(fpath, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2, ensure_ascii=False)
            except Exception as e:
                print(f"[Custom IP] Save error: {e}")

        def load_saved_custom_ip(default_s, default_e):
            data = _read_lan_dialog_json()
            s = str(data.get("start_ip", "") or "").strip()
            e = str(data.get("end_ip", "") or "").strip()
            if s and e:
                return s, e
            return default_s, default_e

        def save_saved_custom_ip(s_ip, e_ip):
            _write_lan_dialog_json({"start_ip": s_ip.strip(), "end_ip": e_ip.strip()})

        def load_lan_dialog_prefs():
            data = _read_lan_dialog_json()
            if "collapsed_groups" in data and isinstance(data["collapsed_groups"], list):
                self.lan_collapsed_groups = {
                    str(g).strip().upper()
                    for g in data["collapsed_groups"]
                    if str(g).strip().upper() in ("LAN", "VPN")
                }
            elif not hasattr(self, "lan_collapsed_groups"):
                self.lan_collapsed_groups = set()
            if "hide_offline" in data:
                self._lan_hide_offline = bool(data["hide_offline"])
            if "filter_named" in data:
                self._lan_filter_named = bool(data["filter_named"])

        def save_lan_dialog_prefs():
            _write_lan_dialog_json({
                "collapsed_groups": sorted(list(getattr(self, "lan_collapsed_groups", set()))),
                "hide_offline": bool(getattr(self, "_lan_hide_offline", False)),
                "filter_named": bool(getattr(self, "_lan_filter_named", True)),
            })

        load_lan_dialog_prefs()

        # Giá trị dải IP mặc định (ưu tiên dải đã lưu lần trước -> dải IP giao diện mạng phụ/VPN -> dải LAN hiện tại)
        saved_s, saved_e = load_saved_custom_ip("", "")
        if saved_s and saved_e:
            init_start, init_end = saved_s, saved_e
        else:
            default_start = "192.168.1.1"
            default_end = "192.168.1.254"
            try:
                from utils.vpn_discovery import get_vpn_tunnel_if_indices
                tun_ifs = get_vpn_tunnel_if_indices()
                picked_ip = tun_ifs[0][1] if tun_ifs else ""
                if not picked_ip:
                    detected_vpns = detect_vpn_interfaces()
                    if detected_vpns:
                        bp = detected_vpns[0].get("base_prefix", "")
                        if bp:
                            picked_ip = f"{bp}1"
                if not picked_ip:
                    picked_ip = getattr(self, 'local_ip', '').split(',')[0].strip()
                if picked_ip and '.' in picked_ip:
                    parts = picked_ip.split('.')
                    if len(parts) == 4:
                        default_start = f"{parts[0]}.{parts[1]}.{parts[2]}.1"
                        default_end = f"{parts[0]}.{parts[1]}.{parts[2]}.254"
            except Exception:
                pass
            init_start, init_end = default_start, default_end

        # IP Range Toolbar bo góc hiện đại
        toolbar_bg = "#151026" if _is_neon else ("#100B29" if _is_space else ("#290B65" if _is_cyber else ("#181825" if _is_mocha else getattr(self, 'card_color', '#252836'))))
        vpn_toolbar = make_ctk_card(
            dialog, app=self, fg_color=toolbar_bg, corner_radius=12,
            border_width=1 if (_is_neon or _is_space or _is_cyber or _is_mocha) else 0,
            border_color="#FF3D94" if _is_neon else ("#B845FF" if _is_space else ("#E291FA" if _is_cyber else ("#45475A" if _is_mocha else None))),
        )
        vpn_toolbar.pack(fill=tk.X, padx=18, pady=(0, 6))

        tb_inner = make_ctk_card(vpn_toolbar, app=self, fg_color="transparent", corner_radius=0)
        tb_inner.pack(fill=tk.X, padx=12, pady=7)

        if _is_neon:
            btn_vpn_scan = make_ctk_button(
                tb_inner, _("🔍 Quét dải IP"), None, app=self,
                gradient_stops=("#0FE8FF", "#8E5AE8", "#F218E5"), text_color="#FFFFFF", height=32, font_size=12
            )
        elif _is_space:
            btn_vpn_scan = make_ctk_button(
                tb_inner, _("🔍 Quét dải IP"), None, app=self,
                gradient_stops=("#2563EB", "#6D28D9", "#C026D3"), text_color="#FFFFFF", height=32, font_size=12
            )
        elif _is_cyber:
            btn_vpn_scan = make_ctk_button(
                tb_inner, _("🔍 Quét dải IP"), None, app=self,
                gradient_stops=("#4C06A8", "#7E12EB", "#C837FF"), text_color="#FFFFFF", height=32, font_size=12
            )
        elif _is_mocha:
            btn_vpn_scan = make_ctk_button(
                tb_inner, _("🔍 Quét dải IP"), None, app=self,
                fg="#CBA6F7", hover="#B78CF2", text_color="#11111B", height=32, font_size=12
            )
        else:
            btn_vpn_scan = make_ctk_button(
                tb_inner, _("🔍 Quét dải IP"), None, app=self,
                fg="#8E44AD", hover="#9B59B6", text_color="#FFFFFF", height=32, font_size=12
            )
        btn_vpn_scan.pack(side=tk.RIGHT, padx=(8, 0))

        lbl_ip_from = make_ctk_label(tb_inner, text="🌐 " + _("Từ IP:"), app=self, fg=self.text_white,
                                     bg_fallback=toolbar_bg, font_size=12, bold=True)
        lbl_ip_from.pack(side=tk.LEFT, padx=(0, 6))

        start_var = tk.StringVar(value=init_start)
        start_box, entry_start = make_ctk_entry(tb_inner, app=self, textvariable=start_var, width=140,
                                                height=32, font_size=13, corner_radius=8)
        start_box.pack(side=tk.LEFT, padx=(0, 12))

        lbl_ip_to = make_ctk_label(tb_inner, text=_("Đến IP:"), app=self, fg=self.text_white,
                                   bg_fallback=toolbar_bg, font_size=12, bold=True)
        lbl_ip_to.pack(side=tk.LEFT, padx=(0, 6))

        end_var = tk.StringVar(value=init_end)
        end_box, entry_end = make_ctk_entry(tb_inner, app=self, textvariable=end_var, width=140,
                                            height=32, font_size=13, corner_radius=8)
        end_box.pack(side=tk.LEFT, padx=(0, 4))

        # Progress / Status label
        progress_label = make_ctk_label(dialog, text="", app=self, fg="#56CCF2", bg_fallback=self.bg_color,
                                        font_size=11, italic=True)
        progress_label.pack(pady=(0, 4))

        # Scrollable list frame bo góc
        _lan_list_bd = "#00EEFF" if _is_neon else ("#4F8BFF" if _is_space else ("#A5B4FC" if _is_cyber else ("#45475A" if _is_mocha else self.divider_color)))
        _lan_focus_bd = "#FF3D94" if _is_neon else ("#B845FF" if _is_space else ("#9FEF00" if _is_cyber else ("#89DCEB" if _is_mocha else self.btn_color)))
        list_outer = make_ctk_card(
            dialog, app=self, fg_color=self.entry_bg, corner_radius=14,
            border_width=2 if (_is_neon or _is_space or _is_cyber) else 1, border_color=_lan_list_bd
        )
        list_outer.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=18, pady=(0, 8))

        canvas = tk.Canvas(list_outer, bg=self.entry_bg, highlightthickness=0, takefocus=1)
        scrollbar = ttk.Scrollbar(list_outer, orient=tk.VERTICAL, command=canvas.yview, takefocus=0)
        scroll_frame = tk.Frame(canvas, bg=self.entry_bg)
        active_frame_box = [scroll_frame]
        dialog._kb_selected = None
        dialog._default_kb_focus = canvas

        canvas.bind("<FocusIn>", lambda e: list_outer.config(highlightbackground=_lan_focus_bd) if e.widget is canvas else None)
        canvas.bind("<FocusOut>", lambda e: list_outer.config(highlightbackground=_lan_list_bd) if e.widget is canvas else None)

        canvas_win_id = canvas.create_window((0, 0), window=scroll_frame, anchor="nw")
        configure_suspended = [False]

        def _sync_canvas_layout(target_frame=None, reset_top=False):
            if not dialog.winfo_exists():
                return
            tf = target_frame or active_frame_box[0]
            if not tf or not tf.winfo_exists():
                return
            try:
                tf.update_idletasks()
                req_h = tf.winfo_reqheight()
                canv_w = max(1, canvas.winfo_width())
                canv_h = max(1, canvas.winfo_height())
                canvas.coords(canvas_win_id, 0, 0)
                canvas.configure(scrollregion=(0, 0, canv_w, max(req_h, canv_h)))
                if req_h <= canv_h or reset_top:
                    canvas.yview_moveto(0.0)
            except Exception:
                pass

        def _on_frame_configure(target_frame):
            if configure_suspended[0]:
                return
            _sync_canvas_layout(target_frame, reset_top=False)

        def _on_canvas_configure(event):
            canvas.itemconfig(canvas_win_id, width=event.width)
            tf = active_frame_box[0]
            if tf and tf.winfo_exists():
                req_h = tf.winfo_reqheight()
                canvas.coords(canvas_win_id, 0, 0)
                canvas.configure(scrollregion=(0, 0, max(1, event.width), max(req_h, event.height)))
                if req_h <= event.height:
                    canvas.yview_moveto(0.0)

        scroll_frame.bind("<Configure>", lambda e, f=scroll_frame: _on_frame_configure(f))
        canvas.bind("<Configure>", _on_canvas_configure)
        canvas.configure(yscrollcommand=scrollbar.set)

        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(8, 0), pady=8)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y, padx=(0, 6), pady=8)

        def _on_mousewheel(event):
            try:
                if not dialog.winfo_exists() or not canvas.winfo_exists():
                    return
                mx, my = dialog.winfo_pointerxy()
                dx, dy = dialog.winfo_rootx(), dialog.winfo_rooty()
                dw, dh = dialog.winfo_width(), dialog.winfo_height()
                if not (dx <= mx <= dx + dw and dy <= my <= dy + dh):
                    return
                tf = active_frame_box[0]
                if tf and tf.winfo_exists() and tf.winfo_reqheight() <= canvas.winfo_height():
                    canvas.coords(canvas_win_id, 0, 0)
                    canvas.yview_moveto(0.0)
                    return
                if getattr(event, "num", None) == 4:
                    canvas.yview_scroll(-1, "units")
                elif getattr(event, "num", None) == 5:
                    canvas.yview_scroll(1, "units")
                elif getattr(event, "delta", 0):
                    step = -1 if sys.platform == "darwin" and event.delta > 0 else (1 if sys.platform == "darwin" else int(-1 * (event.delta / 120)))
                    canvas.yview_scroll(step, "units")
            except Exception:
                pass
        canvas.bind_all("<MouseWheel>", _on_mousewheel)
        if sys.platform.startswith("linux"):
            canvas.bind_all("<Button-4>", _on_mousewheel)
            canvas.bind_all("<Button-5>", _on_mousewheel)

        # Status label (sẽ được pack neo dưới đáy trước list_outer cùng btn_frame)
        status_label = make_ctk_label(dialog, text="", app=self, fg=self.text_gray, bg_fallback=self.bg_color,
                                      font_size=11, italic=True)

        if not hasattr(self, "_lan_online_status_cache") or not isinstance(self._lan_online_status_cache, dict):
            self._lan_online_status_cache = {}

        def _remember_lan_online(h_key, is_on_val):
            if not h_key:
                return
            self._lan_online_status_cache[h_key] = (bool(is_on_val), time.time())

        def _seed_online_status_from_cache(target_status_dict):
            now_ep = time.time()
            cache_ref = getattr(self, "_lan_online_status_cache", {}) or {}
            for ck, cval in list(cache_ref.items()):
                if isinstance(cval, tuple) and len(cval) == 2:
                    c_on, c_ts = cval
                    if (now_ep - float(c_ts or 0)) <= 60.0:
                        target_status_dict[ck] = bool(c_on)
            with self.lan_peers_lock:
                for pk, pv in self.lan_peers.items():
                    if isinstance(pv, dict) and pv.get("_live_authoritative"):
                        ls_ep = get_last_seen_epoch(pv.get("last_seen", 0))
                        if ls_ep > 0 and (now_ep - ls_ep) <= 25.0:
                            target_status_dict[pk] = True
                            cache_ref[pk] = (True, now_ep)

        # Quản lý luồng quét & trạng thái trực tuyến
        initial_online_status = {}
        _seed_online_status_from_cache(initial_online_status)
        scan_state = {
            "is_scanning": False,
            "cancel_event": threading.Event(),
            "online_status": initial_online_status,  # hwid -> bool (True=Online, False=Offline, None=Checking)
            "probe_gen": 0,
            "probe_cancel_event": threading.Event(),
            "dialog_closed": threading.Event(),
        }
        dialog.bind(
            "<Destroy>",
            lambda e: scan_state["dialog_closed"].set() if e.widget is dialog else None,
            add="+",
        )

        def _find_exact_saved_comp(comp_name, cand_hwid, cand_saved_id=None, comps_list=None):
            """Chỉ đối chiếu CHÍNH XÁC 100% theo ID 12 số hoặc tên máy (tuyệt đối không khớp mờ theo từ đơn làm lệch mật khẩu sang máy khác)."""
            saved = comps_list if comps_list is not None else (self.load_saved_computers() if hasattr(self, "load_saved_computers") else [])
            if not saved:
                return None
            id_cands = ["".join(ch for ch in str(x or "") if ch.isdigit()) for x in (cand_hwid, cand_saved_id) if x]
            id_cands = [x for x in id_cands if len(x) == 12]
            for cid in id_cands:
                for c in reversed(saved):
                    c_digits = "".join(ch for ch in str(c.get("id") or "") if ch.isdigit())
                    if c_digits == cid and c.get("password"):
                        return c
                for c in reversed(saved):
                    c_digits = "".join(ch for ch in str(c.get("id") or "") if ch.isdigit())
                    if c_digits == cid:
                        return c
            cn = str(comp_name or "").strip().lower()
            if cn and cn not in ("unknown", "không rõ", "localhost") and not re.match(r"^(unknown|pc)-\d+$", cn):
                for c in reversed(saved):
                    c_digits = "".join(ch for ch in str(c.get("id") or "") if ch.isdigit())
                    if id_cands and len(c_digits) == 12 and c_digits not in id_cands:
                        continue
                    if str(c.get("name") or "").strip().lower() == cn and c.get("password"):
                        return c
                for c in reversed(saved):
                    c_digits = "".join(ch for ch in str(c.get("id") or "") if ch.isdigit())
                    if id_cands and len(c_digits) == 12 and c_digits not in id_cands:
                        continue
                    if str(c.get("name") or "").strip().lower() == cn:
                        return c
            return None

        def _persist_peer_password(target_hwid, peer_info, new_pw, new_mac=None):
            """Lưu mật khẩu và MAC đồng bộ vào cả saved_computers.xml (CHỈ khi khớp chính xác 100%) và lan_peers.json."""
            comp_name = str(peer_info.get("computer_name") or "").strip()
            comp_name_lower = comp_name.lower()
            p_hw = ''.join(ch for ch in str(peer_info.get("hwid") or target_hwid or "") if ch.isdigit())
            p_sid = ''.join(ch for ch in str(peer_info.get("saved_id") or "") if ch.isdigit())
            is_ver_hwid = bool(peer_info.get("hwid_verified")) and len(p_hw) == 12
            canonical_id = p_hw if len(p_hw) == 12 else (p_sid if len(p_sid) == 12 else (p_hw or p_sid or target_hwid))

            # 1. Cập nhật saved_computers.xml (CHỈ cập nhật bản ghi trùng CHÍNH XÁC ID 12 số hoặc trùng CHÍNH XÁC tên máy khi không mâu thuẫn ID)
            comps = self.load_saved_computers()
            exact_id_targets = {x for x in (p_hw, p_sid) if len(x) == 12}
            fmt_saved_id = f"{canonical_id[:3]} {canonical_id[3:6]} {canonical_id[6:9]} {canonical_id[9:]}" if len(canonical_id) == 12 else canonical_id
            updated_any = False
            for idx, c in enumerate(comps):
                c_id_clean = ''.join(ch for ch in str(c.get('id', '')) if ch.isdigit())
                c_name_lower = str(c.get('name', '')).strip().lower()
                id_exact = bool(c_id_clean and c_id_clean in exact_id_targets)
                name_exact = (
                    bool(comp_name_lower and comp_name_lower not in ('unknown', 'không rõ', 'localhost'))
                    and c_name_lower == comp_name_lower
                    and not (len(c_id_clean) == 12 and is_ver_hwid and c_id_clean != p_hw)
                )
                if id_exact or name_exact:
                    comps[idx]["password"] = new_pw
                    if new_mac is not None:
                        comps[idx]["mac"] = new_mac
                    # CHỈ cập nhật lại ID khi peer có HWID 12 số ĐÃ XÁC THỰC và bản ghi cũ bị thiếu/sai định dạng
                    if is_ver_hwid and len(c_id_clean) != 12:
                        comps[idx]["id"] = fmt_saved_id
                    # Xóa nhóm tự động từ LAN/VPN nếu bản ghi cũ đã vô tình lưu
                    c_grp = comps[idx].get("group", "").strip()
                    if c_grp:
                        cg_up = c_grp.upper()
                        if cg_up in ("LAN", "MẠNG LAN", "MẠNG LAN & VPN", "MANG LAN", "MANG LAN & VPN") or cg_up.startswith("WINDOWS VPN"):
                            comps[idx]["group"] = ""
                    updated_any = True

            # Máy LAN/VPN chưa có trong "Danh sách máy tính đã lưu" thì KHÔNG tự thêm vào;
            # mật khẩu/MAC của nó chỉ được lưu trong lan_peers.json (bước 2 bên dưới).
            if updated_any:
                self.save_saved_computers(comps)
                if hasattr(self, '_reorder_saved_computers_func'):
                    self.after(50, self._reorder_saved_computers_func)

            # 2. Cập nhật trực tiếp vào peer_info và toàn bộ bản ghi tương ứng trong self.lan_peers rồi ghi ra lan_peers.json
            pw_md5 = hash_password_md5(new_pw)
            from core.host import encrypt_text
            pw_enc = encrypt_text(new_pw)
            peer_info["saved_password"] = pw_md5
            peer_info["lan_password_enc"] = pw_enc
            peer_info["saved_id"] = canonical_id
            peer_info["hwid"] = canonical_id
            if new_mac is not None:
                peer_info["macs"] = new_mac

            with self.lan_peers_lock:
                found_in_peers = False
                for k, v in list(self.lan_peers.items()):
                    if k == target_hwid or k == canonical_id or are_same_machine(k, v, canonical_id, peer_info):
                        v["saved_password"] = pw_md5
                        v["lan_password_enc"] = pw_enc
                        v["saved_id"] = canonical_id
                        v["hwid"] = canonical_id
                        if new_mac is not None:
                            v["macs"] = new_mac
                        found_in_peers = True
                if not found_in_peers and canonical_id:
                    self.lan_peers[canonical_id] = dict(peer_info)

            self.save_lan_peers()

        def connect_to_peer(hwid, peer_info, force_prompt=False):
            try:
                dialog._kb_selected = ("comp", hwid)
                if hasattr(dialog, "_sync_lan_selection"):
                    dialog._sync_lan_selection(ensure_visible=False)
                if canvas.winfo_exists():
                    canvas.focus_set()
            except Exception:
                pass
            # Nếu máy này đã có cửa sổ điều khiển đang mở -> không mở thêm, chỉ blink viền đỏ & đưa lên trên cùng
            if not force_prompt and self._focus_existing_viewer(hwid, peer_info.get("saved_id"), peer_info.get("hwid")):
                return
            # Đang trong quá trình kết nối tới máy này (bấm liên tục nhiều lần) -> bỏ qua
            if not force_prompt and hwid in getattr(self, "_lan_connecting_ids", set()):
                print(f"[LAN Direct] Connection to {hwid} already in progress, ignoring duplicate click.")
                return

            # Lưu lại hàm gọi để có thể mở lại khi sai mật khẩu
            self._last_lan_connect_fn = lambda fp=True: connect_to_peer(hwid, peer_info, force_prompt=fp)

            # 1. Tìm đối chiếu máy tính trong saved_computers (CHỈ khớp chính xác HWID 12 số hoặc tên máy; ưu tiên mật khẩu LAN mới nhất nếu đã nhập riêng)
            existing_comp = _find_exact_saved_comp(peer_info.get("computer_name"), hwid, peer_info.get("saved_id"))
            lan_explicit_pw = _peer_lan_password(peer_info)
            saved_pw = lan_explicit_pw or (existing_comp.get("password", "") if existing_comp else "")
            saved_id = (existing_comp.get("id", "") if existing_comp else "") or peer_info.get("saved_id") or hwid

            # Đồng bộ lại thông tin vào peer_info (mã hóa MD5 mật khẩu, không xóa hash cũ nếu chưa khớp)
            if saved_pw:
                peer_info["saved_password"] = hash_password_md5(saved_pw)
            peer_info["saved_id"] = saved_id

            clean_id = ''.join(ch for ch in str(saved_id) if ch.isdigit()) if saved_id else ''.join(ch for ch in str(hwid) if ch.isdigit())
            fmt_id = f"{clean_id[:3]} {clean_id[3:6]} {clean_id[6:9]} {clean_id[9:]}" if len(clean_id) == 12 else (saved_id or hwid)

            # Điền ID và Mật khẩu lên cửa sổ chính để người dùng thấy rõ
            if hasattr(self, 'partner_id_var'):
                self._last_autofill_partner_id = clean_id[:12]
                self.partner_id_var.set(fmt_id)
            if saved_pw and hasattr(self, 'partner_pass_var'):
                if hasattr(self, '_set_autofill_partner_pass'):
                    self._set_autofill_partner_pass(saved_pw)
                else:
                    self.partner_pass_var.set(saved_pw)

            # Nếu đã lưu và có mật khẩu và không ép nhập lại, kết nối luôn không cần hỏi lại
            if saved_pw and not force_prompt:
                self.update_status(_("Đang kết nối trực tiếp tới {name}...").format(name=peer_info['computer_name']))
                if hasattr(self, 'connect_btn'):
                    self.connect_btn.config(state=tk.DISABLED)
                threading.Thread(target=self._connect_lan_direct, args=(hwid, peer_info, saved_pw), daemon=True).start()
                return

            """Mở dialog nhập mật khẩu rồi kết nối trực tiếp qua LAN/VPN."""
            if hasattr(self, '_active_lan_pass_dialog') and self._active_lan_pass_dialog:
                try:
                    if self._active_lan_pass_dialog.winfo_exists():
                        self._active_lan_pass_dialog.destroy()
                except Exception:
                    pass

            pass_dialog = tk.Toplevel(dialog)
            self._active_lan_pass_dialog = pass_dialog
            pass_dialog.withdraw()
            pass_dialog.title(_("Kết nối tới ") + str(peer_info['computer_name']))
            pass_dialog.resizable(False, False)
            pass_dialog.configure(bg=self.bg_color)
            pass_dialog.transient(dialog)
            pass_dialog.bind("<Escape>", lambda e: pass_dialog.destroy())

            card_pw = make_ctk_card(pass_dialog, app=self, corner_radius=14)
            card_pw.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

            fmt_id = f"{hwid[:3]} {hwid[3:6]} {hwid[6:9]} {hwid[9:]}" if len(hwid) == 12 else hwid
            make_ctk_dialog_header(card_pw, _("Máy: ") + str(peer_info['computer_name']), app=self, variant="sky", font_size=15, pady=(12, 2))
            make_ctk_label(card_pw, text=_("ID: ") + str(fmt_id) + _("  •  IP: ") + str(peer_info['local_ip']),
                           app=self, fg=self.text_gray, font_size=11).pack(pady=(0, 10))

            make_ctk_label(card_pw, text=_("Nhập mật khẩu:"), app=self, fg=self.text_gray,
                           font_size=12, anchor="w").pack(anchor=tk.W, padx=22)

            pass_var = tk.StringVar(value=saved_pw)
            pass_box, pass_entry = make_ctk_entry(card_pw, app=self, textvariable=pass_var, height=38,
                                                  show="*", font_size=16)
            pass_box.pack(padx=22, fill=tk.X, pady=(3, 8))
            if hasattr(self, "make_context_menu"):
                self.make_context_menu(pass_entry, replace_on_paste=True)

            save_var = tk.BooleanVar(value=True)
            save_cb = make_ctk_checkbox(card_pw, text=_("Lưu mật khẩu máy tính này"), variable=save_var,
                                        app=self, font_size=12)
            save_cb.pack(anchor=tk.W, padx=22, pady=(0, 12))

            def do_connect():
                password = pass_var.get().strip()
                if not password:
                    self.show_custom_error(_("Lỗi"), _("Vui lòng nhập mật khẩu!"), parent=pass_dialog)
                    return

                if save_var.get():
                    _persist_peer_password(hwid, peer_info, password)
                    refresh_list()

                pass_dialog.destroy()
                self.update_status(_("Đang kết nối trực tiếp tới {name}...").format(name=peer_info['computer_name']))
                if hasattr(self, 'connect_btn'):
                    self.connect_btn.config(state=tk.DISABLED)
                threading.Thread(target=self._connect_lan_direct, args=(hwid, peer_info, password), daemon=True).start()

            btn_frame = make_ctk_card(card_pw, app=self, fg_color="transparent", corner_radius=0)
            btn_frame.pack(fill=tk.X, padx=22, pady=(0, 14))
            btn_conn_pw = make_ctk_button(btn_frame, _("Kết nối"), do_connect, app=self, height=35)
            btn_conn_pw.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
            btn_canc_pw = make_ctk_button(btn_frame, _("Hủy"), pass_dialog.destroy, app=self,
                                          fg=self.btn_cancel_bg, hover="#4B5563", text_color=self.btn_cancel_fg, height=35)
            btn_canc_pw.pack(side=tk.RIGHT, fill=tk.X, expand=True, padx=(4, 0))

            center_toplevel_96dpi(pass_dialog, dialog, 380, 260)
            pass_dialog.deiconify()
            pass_dialog.lift()
            pass_dialog.grab_set()
            pass_entry.focus_set()
            if saved_pw:
                pass_entry.select_range(0, tk.END)

            from gui.components import setup_dialog_keyboard
            setup_dialog_keyboard(
                pass_dialog,
                on_enter=do_connect,
                on_escape=pass_dialog.destroy,
                default_focus=pass_entry,
                parent=dialog,
                restore_focus_to=canvas,
                nav_widgets=[pass_entry, save_cb, btn_conn_pw, btn_canc_pw],
                accent_color=self.btn_color,
            )

        def open_change_lan_password_dialog(hwid, peer_info):
            """Hộp thoại thay đổi mật khẩu và địa chỉ MAC cho máy trong danh sách LAN & VPN."""
            existing = _find_exact_saved_comp(peer_info.get("computer_name"), hwid, peer_info.get("saved_id"))
            current_pw = _peer_lan_password(peer_info) or (existing.get("password", "") if existing else "")
            current_mac = str(peer_info.get("macs") or (existing.get("mac") if existing else "") or "").strip()

            pwd_win = tk.Toplevel(dialog)
            pwd_win.withdraw()
            pwd_win.title(_("Cài đặt Mật khẩu & MAC"))
            pwd_win.resizable(False, False)
            pwd_win.configure(bg=self.bg_color)
            pwd_win.transient(dialog)
            pwd_win.grab_set()
            pwd_win.bind("<Escape>", lambda e: pwd_win.destroy())

            card_pm = make_ctk_card(pwd_win, app=self, corner_radius=14)
            card_pm.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

            comp_name = peer_info.get("computer_name", _("Máy tính"))
            disp_id = peer_info.get("hwid") or peer_info.get("saved_id") or hwid
            clean_h = ''.join(ch for ch in str(disp_id) if ch.isdigit())
            fmt_id = f"{clean_h[:3]} {clean_h[3:6]} {clean_h[6:9]} {clean_h[9:]}" if len(clean_h) == 12 else disp_id

            make_ctk_dialog_header(card_pm, _("🔑 MẬT KHẨU & ĐỊA CHỈ MAC"), app=self, variant="peach", font_size=14, pady=(12, 3))

            make_ctk_label(card_pm, text=f"💻 {comp_name}  •  ID: {fmt_id}", app=self, fg=self.text_gray,
                           font_size=11).pack(pady=(0, 10))

            make_ctk_label(card_pm, text=_("Nhập mật khẩu kết nối:"), app=self, fg=self.text_white,
                           font_size=12, anchor="w").pack(anchor=tk.W, padx=22)

            pw_var = tk.StringVar(value=current_pw)
            pw_box, entry_pw = make_ctk_entry(card_pm, app=self, textvariable=pw_var, height=36, show="*", font_size=14)
            pw_box.pack(fill=tk.X, padx=22, pady=(3, 8))

            make_ctk_label(card_pm, text=_("Địa chỉ MAC (Bật nguồn WOL):"), app=self, fg=self.text_white,
                           font_size=12, anchor="w").pack(anchor=tk.W, padx=22)

            mac_var = tk.StringVar(value=current_mac)
            mac_box, entry_mac = make_ctk_entry(card_pm, app=self, textvariable=mac_var, height=36, font_size=13)
            mac_box.pack(fill=tk.X, padx=22, pady=(3, 2))
            if hasattr(self, "make_context_menu"):
                self.make_context_menu(entry_pw, replace_on_paste=True)
                self.make_context_menu(entry_mac)

            make_ctk_label(card_pm, text=_("Ví dụ: 00-11-22-33-44-55 (hoặc dấu hai chấm)"), app=self,
                           fg=self.text_gray, font_size=11, anchor="w").pack(anchor=tk.W, padx=22, pady=(0, 10))

            def do_save_password():
                new_pw = pw_var.get().strip()
                if not new_pw:
                    self.show_custom_error(_("Lỗi"), _("Mật khẩu không được để trống!"), parent=pwd_win)
                    return

                raw_mac = mac_var.get().strip().upper()
                try:
                    from utils.vpn_discovery import format_mac_address
                    new_mac = format_mac_address(raw_mac)
                except Exception:
                    new_mac = raw_mac

                _persist_peer_password(hwid, peer_info, new_pw, new_mac)

                if hasattr(self, 'partner_pass_var') and hasattr(self, 'partner_id_var'):
                    cur_main_id = ''.join(ch for ch in self.partner_id_var.get() if ch.isdigit())
                    if cur_main_id and cur_main_id == clean_h:
                        if hasattr(self, '_set_autofill_partner_pass'):
                            self._set_autofill_partner_pass(new_pw)
                        else:
                            self.partner_pass_var.set(new_pw)

                target_sel_id = peer_info.get("hwid") or hwid
                dialog._kb_selected = ("comp", target_sel_id)
                pwd_win.destroy()
                refresh_list()
                if hasattr(dialog, "_sync_lan_selection"):
                    dialog.after(30, lambda: (canvas.focus_set(), dialog._sync_lan_selection(ensure_visible=True)) if dialog.winfo_exists() else None)
                progress_label.config(text=_("Đã cập nhật mật khẩu & MAC cho {name}!").format(name=comp_name))
                dialog.after(3000, lambda: progress_label.config(text=""))

            btn_f = make_ctk_card(card_pm, app=self, fg_color="transparent", corner_radius=0)
            btn_f.pack(fill=tk.X, padx=22, pady=(0, 14))
            btn_save_pw = make_ctk_button(btn_f, _("Lưu"), do_save_password, app=self, height=35)
            btn_save_pw.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
            btn_canc_mac = make_ctk_button(btn_f, _("Hủy"), pwd_win.destroy, app=self,
                                           fg=self.btn_cancel_bg, hover="#4B5563", text_color=self.btn_cancel_fg, height=35)
            btn_canc_mac.pack(side=tk.RIGHT, fill=tk.X, expand=True, padx=(4, 0))

            center_toplevel_96dpi(pwd_win, dialog, 400, 320)
            pwd_win.deiconify()
            entry_pw.focus()
            if current_pw:
                entry_pw.select_range(0, tk.END)

            from gui.components import setup_dialog_keyboard
            setup_dialog_keyboard(
                pwd_win,
                on_enter=do_save_password,
                on_escape=pwd_win.destroy,
                default_focus=entry_pw,
                parent=dialog,
                restore_focus_to=canvas,
                nav_widgets=[entry_pw, entry_mac, btn_save_pw, btn_canc_mac],
                accent_color=self.btn_color,
            )

        def delete_lan_peer(hwid, peer_info):
            """Xóa máy tính khỏi danh sách LAN & VPN (chỉ khi người dùng bấm Xóa và xác nhận)."""
            comp_name = peer_info.get("computer_name", hwid)
            if self.show_custom_question(_("Xóa máy tính"), _("Bạn có chắc muốn xóa") + f" '{comp_name}' " + _("khỏi danh sách?"), parent=dialog):
                try:
                    af = active_frame_box[0]
                    if af and af.winfo_exists():
                        vis = [w for w in af.pack_slaves() if getattr(w, "is_group_header", False) or hasattr(w, "comp_id")]
                        del_idx = next((i for i, w in enumerate(vis) if getattr(w, "comp_id", None) == hwid), None)
                        if del_idx is not None and len(vis) > 1:
                            nxt_w = vis[del_idx + 1] if del_idx + 1 < len(vis) else vis[del_idx - 1]
                            dialog._kb_selected = ("group", nxt_w.group_name) if getattr(nxt_w, "is_group_header", False) else ("comp", nxt_w.comp_id)
                except Exception:
                    pass
                with self.lan_peers_lock:
                    keys_to_del = [
                        k for k, v in list(self.lan_peers.items())
                        if k == hwid or are_same_machine(k, v, hwid, peer_info)
                    ]
                    for dk in keys_to_del:
                        self.lan_peers.pop(dk, None)
                        scan_state.setdefault("online_status", {}).pop(dk, None)
                        self._lan_online_status_cache.pop(dk, None)
                self.save_lan_peers(allow_shrink=True)
                refresh_list()
                if hasattr(dialog, "_sync_lan_selection"):
                    dialog.after(30, lambda: (canvas.focus_set(), dialog._sync_lan_selection(ensure_visible=False)) if dialog.winfo_exists() else None)
                progress_label.config(text=_("Đã xóa '{name}' khỏi danh sách!").format(name=comp_name))
                dialog.after(3000, lambda: progress_label.config(text=""))


        class RowTooltip:
            """Hiển thị tooltip chi tiết khi rê chuột vào hàng hoặc tên máy tính."""
            def __init__(self, widgets, text, bg=None, fg=None, border_color=None):
                self.widgets = widgets if isinstance(widgets, (list, tuple)) else [widgets]
                self.text = text
                self.bg = bg or "#1E202B"
                self.fg = fg or "#E6EDF3"
                self.border_color = border_color or "#374151"
                self.tw = None
                self.after_id = None
                self.lbl_widget = None
                for w in self.widgets:
                    w.bind("<Enter>", self.schedule_show, add="+")
                    w.bind("<Leave>", self.hide, add="+")
                    w.bind("<ButtonPress>", self.hide, add="+")
                    w.bind("<Destroy>", self.hide, add="+")

            def _resolve_text(self):
                try:
                    return self.text() if callable(self.text) else self.text
                except Exception:
                    return ""

            def update_text(self, new_text):
                self.text = new_text
                try:
                    if self.tw and self.lbl_widget and self.lbl_widget.winfo_exists():
                        self.lbl_widget.config(text=self._resolve_text())
                except Exception:
                    pass

            def schedule_show(self, event=None):
                self.hide()
                if self.widgets:
                    try:
                        self.after_id = self.widgets[0].after(250, self.show)
                    except Exception:
                        pass

            def show(self, event=None):
                if not self.widgets:
                    return
                w0 = self.widgets[0]
                try:
                    if not w0.winfo_exists():
                        return
                    x, y = w0.winfo_pointerxy()
                    x += 15
                    y += 12
                    screen_w = w0.winfo_screenwidth()
                    screen_h = w0.winfo_screenheight()
                    if x + 340 > screen_w:
                        x = max(10, screen_w - 350)
                    if y + 210 > screen_h:
                        y = max(10, y - 220)

                    self.tw = tk.Toplevel(w0)
                    self.tw.wm_overrideredirect(True)
                    self.tw.wm_geometry(f"+{x}+{y}")
                    self.tw.configure(bg=self.border_color)
                    
                    pad_x = 8 if self.bg == "#FFFFFF" else 10
                    pad_y = 4 if self.bg == "#FFFFFF" else 8
                    inner = tk.Frame(self.tw, bg=self.bg, padx=pad_x, pady=pad_y)
                    inner.pack(padx=1, pady=1)
                    
                    self.lbl_widget = tk.Label(
                        inner, text=self._resolve_text(), font=("Segoe UI", 8),
                        fg=self.fg, bg=self.bg, justify=tk.LEFT, anchor="w"
                    )
                    self.lbl_widget.pack()
                except Exception:
                    self.hide()

            def hide(self, event=None):
                if self.after_id:
                    try:
                        if self.widgets and self.widgets[0].winfo_exists():
                            self.widgets[0].after_cancel(self.after_id)
                    except Exception:
                        pass
                    self.after_id = None
                if self.tw:
                    try:
                        self.tw.destroy()
                    except Exception:
                        pass
                    self.tw = None
                self.lbl_widget = None

        # Gắn tooltip cho thanh nhập dải IP và nút Quét dải IP
        RowTooltip(
            btn_vpn_scan,
            _("Quét các máy tính theo dải địa chỉ IP đã nhập (không phân biệt loại kết nối VPN)"),
            bg="#FFFFFF", fg="#000000", border_color="#B0B7C3"
        )
        RowTooltip(
            [entry_start, entry_end],
            _("Nhập dải IP cần quét (VD: 192.168.10.1 đến 192.168.10.254 hoặc gõ tắt 192.168.10.xxx)"),
            bg="#FFFFFF", fg="#000000", border_color="#B0B7C3"
        )

        # Bộ đệm cập nhật danh sách chống nháy giật màn hình
        if not hasattr(self, "lan_collapsed_groups"):
            self.lan_collapsed_groups = set()
        refresh_timer = [None]
        reorder_timer = [None]
        auto_probe_timer = [None]
        rescan_group_ref = [None]
        def schedule_refresh(delay_ms=160):
            if not dialog.winfo_exists():
                return
            # Khi đang trong tiến trình Quét dải IP, không cập nhật giao diện để tránh chớp nháy màn hình
            if scan_state.get("is_scanning", False):
                return
            if refresh_timer[0] is not None:
                try:
                    dialog.after_cancel(refresh_timer[0])
                except Exception:
                    pass
            refresh_timer[0] = dialog.after(delay_ms, refresh_list)

        def _is_self_peer(p_hwid, p_info):
            """Kiểm tra xem peer có phải là máy tính hiện tại (self) hay không."""
            from utils.vpn_discovery import _is_valid_unique_physical_mac
            my_clean = ''.join(ch for ch in str(getattr(self, "my_id_clean", "") or "") if ch.isdigit())
            if not my_clean:
                try:
                    from utils.hwid import get_hwid
                    my_clean = ''.join(ch for ch in str(get_hwid()[0] or "") if ch.isdigit())
                except Exception:
                    my_clean = ""
            k_clean = ''.join(ch for ch in str(p_hwid or "") if ch.isdigit())
            h_clean = ''.join(ch for ch in str((p_info or {}).get("hwid") or "") if ch.isdigit())
            s_clean = ''.join(ch for ch in str((p_info or {}).get("saved_id") or "") if ch.isdigit())
            if my_clean and (my_clean == k_clean or my_clean == h_clean or my_clean == s_clean):
                return True

            # Nếu cả máy mình và máy đích đều có HWID thực 12 chữ số (đã xác thực) và KHÁC nhau,
            # chắc chắn KHÔNG phải chính mình (kể cả khi 2 máy cài cùng tên Windows như 'ADMIN' hay 'PC')
            if len(my_clean) == 12 and len(h_clean) == 12 and (p_info or {}).get("hwid_verified") and h_clean != my_clean:
                return False

            try:
                my_ips = get_all_local_ipv4()
            except Exception:
                my_ips = set()

            src_ip = str((p_info or {}).get("source_ip") or "").strip()
            if src_ip and not src_ip.startswith("127.") and src_ip in my_ips:
                return True
            if src_ip and not src_ip.startswith("127.") and src_ip not in my_ips:
                return False

            p_name = str((p_info or {}).get("computer_name") or "").strip().lower()
            my_hostname = socket.gethostname().strip().lower()
            if p_name and p_name == my_hostname and p_name not in ("unknown", "không rõ", "localhost"):
                return True

            p_ips = [x.strip() for x in str((p_info or {}).get("local_ip") or "").split(",") if x.strip()]
            if any(ip in my_ips for ip in p_ips if not ip.startswith("127.") and ip != "192.168.56.1"):
                return True

            my_macs_raw = str(getattr(self, "my_macs", "") or "")
            if not my_macs_raw:
                try:
                    from utils.hwid import get_hwid
                    my_macs_raw = str(get_hwid()[2] or "")
                except Exception:
                    pass
            my_mac_list = [
                re.sub(r'[^A-Fa-f0-9]', '', m).upper()
                for m in my_macs_raw.split(',')
                if _is_valid_unique_physical_mac(re.sub(r'[^A-Fa-f0-9]', '', m))
            ]
            p_macs = [
                re.sub(r'[^A-Fa-f0-9]', '', m).upper()
                for m in str((p_info or {}).get("macs") or "").split(',')
                if _is_valid_unique_physical_mac(re.sub(r'[^A-Fa-f0-9]', '', m))
            ]
            if any(m in my_mac_list for m in p_macs):
                return True
            return False

        def _on_peer_found(p):
            if not p or not p.get("hwid"):
                return
            # Loại bỏ hoàn toàn nếu là ID/máy tính của chính mình
            if _is_self_peer(p.get("hwid"), p):
                return
            with self.lan_peers_lock:
                # Kiểm tra máy này đã tồn tại chưa bằng are_same_machine (trùng HWID, MAC, tên máy hoặc IP)
                existing_key = None
                for k, v in self.lan_peers.items():
                    if are_same_machine(k, v, p["hwid"], p):
                        existing_key = k
                        break

                if existing_key:
                    old = self.lan_peers[existing_key]
                    # p vừa được dò trực tiếp (mới nhất), gộp thông tin bổ sung từ old vào p
                    p = merge_peers(p, old)
                    target_key = p.get("hwid") or existing_key
                    if existing_key != target_key:
                        try:
                            del self.lan_peers[existing_key]
                        except Exception:
                            pass
                        scan_state.setdefault("online_status", {}).pop(existing_key, None)
                        self._lan_online_status_cache.pop(existing_key, None)
                    self.lan_peers[target_key] = p
                    release_ip_from_other_peers(self.lan_peers, target_key, p, p.get("source_ip"))
                    scan_state.setdefault("online_status", {})[target_key] = True
                    _remember_lan_online(target_key, True)
                else:
                    self.lan_peers[p["hwid"]] = p
                    release_ip_from_other_peers(self.lan_peers, p["hwid"], p, p.get("source_ip"))
                    scan_state.setdefault("online_status", {})[p["hwid"]] = True
                    _remember_lan_online(p["hwid"], True)

            # Không cập nhật giao diện trong lúc đang quét để tránh giật nháy màn hình liên tục.
            # Giao diện danh sách máy sẽ được cập nhật đúng 1 lần khi toàn bộ quá trình quét kết thúc.

        def _extract_ip_prefix(ip_text):
            m = re.match(r'^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.', str(ip_text or "").strip())
            if m:
                o1, o2, o3 = int(m.group(1)), int(m.group(2)), int(m.group(3))
                if all(0 <= x <= 255 for x in (o1, o2, o3)):
                    return f"{o1}.{o2}.{o3}."
            return ""

        last_start_prefix = [_extract_ip_prefix(init_start)]

        def _on_start_ip_change(*_args):
            new_pfx = _extract_ip_prefix(start_var.get())
            if not new_pfx:
                return
            old_pfx = last_start_prefix[0]
            if new_pfx != old_pfx:
                cur_end = end_var.get().strip()
                if not cur_end or (old_pfx and cur_end.startswith(old_pfx)):
                    end_suffix = "254"
                    m_end = re.match(r'^\d{1,3}\.\d{1,3}\.\d{1,3}\.(\d{1,3})$', cur_end)
                    if m_end and 1 <= int(m_end.group(1)) <= 255:
                        end_suffix = m_end.group(1)
                    end_var.set(f"{new_pfx}{end_suffix}")
                last_start_prefix[0] = new_pfx

        def _on_start_focus_out(_event=None):
            s_norm, e_norm = parse_ip_range_input(start_var.get(), end_var.get())
            if s_norm and e_norm:
                if start_var.get().strip() != s_norm:
                    start_var.set(s_norm)
                if end_var.get().strip() != e_norm:
                    end_var.set(e_norm)
                last_start_prefix[0] = _extract_ip_prefix(s_norm)

        start_var.trace_add("write", _on_start_ip_change)
        entry_start.bind("<FocusOut>", _on_start_focus_out)

        def run_vpn_scan_background():
            """Quét trực tiếp theo dải IP người dùng nhập vào (không phân biệt loại kết nối VPN hiện tại)."""
            if scan_state["is_scanning"]:
                scan_state["cancel_event"].set()
                btn_vpn_scan.config(state=tk.DISABLED, text=_("Đang dừng..."))
                return

            s_ip, e_ip = parse_ip_range_input(start_var.get(), end_var.get())
            if not s_ip or not e_ip:
                progress_label.config(
                    text=_("Dải IP không hợp lệ! Ví dụ: 192.168.10.1 đến 192.168.10.254"),
                    fg="#F39C12"
                )
                dialog.after(3500, lambda: progress_label.config(text="", fg="#56CCF2") if dialog.winfo_exists() else None)
                return

            start_var.set(s_ip)
            end_var.set(e_ip)
            last_start_prefix[0] = _extract_ip_prefix(s_ip)
            save_saved_custom_ip(s_ip, e_ip)

            # Ngắt ngay mọi luồng quét ngầm đang chạy dở để không chồng gói SYN lên RRAS khi quét dải IP
            scan_state["probe_gen"] = scan_state.get("probe_gen", 0) + 1
            scan_state["is_probing"] = False
            if scan_state.get("probe_cancel_event") is not None:
                scan_state["probe_cancel_event"].set()

            scan_state["is_scanning"] = True
            scan_state["cancel_event"].clear()
            progress_label.config(fg="#56CCF2")
            btn_vpn_scan.config(
                state=tk.NORMAL,
                text=_("⏹ Dừng quét"),
                bg="#D9534F",
                activebackground="#C9302C"
            )

            def _thread():
                dlg_closed = scan_state["dialog_closed"]
                try:
                    last_prog_time = [0.0]
                    def _prog(cur, tot, target_ip):
                        now = time.time()
                        if cur == tot or (now - last_prog_time[0] >= 0.08):
                            last_prog_time[0] = now
                            if not dlg_closed.is_set():
                                self.after(0, lambda c=cur, t=tot, tip=target_ip: progress_label.config(
                                    text=_("Đang quét {ip} ({c}/{t})...").format(ip=tip, c=c, t=t)
                                ) if dialog.winfo_exists() else None)

                    with self.lan_peers_lock:
                        current_known = dict(self.lan_peers)

                    found = scan_custom_range(
                        s_ip, e_ip,
                        ports=[12345, 12346],
                        max_workers=75,
                        progress_callback=_prog,
                        cancel_event=scan_state["cancel_event"],
                        peer_found_callback=_on_peer_found,
                        known_peers=current_known
                    )

                    was_cancelled = scan_state["cancel_event"].is_set()
                    self.save_lan_peers()
                    if not dlg_closed.is_set():
                        found_cnt = len(found)
                        if was_cancelled:
                            msg_done = _("Đã dừng quét ({s} - {e}). Đã tìm thấy {count} máy.").format(s=s_ip, e=e_ip, count=found_cnt)
                        else:
                            msg_done = _("Quét hoàn tất ({s} - {e})! Tìm thấy {count} máy trực tuyến.").format(s=s_ip, e=e_ip, count=found_cnt)
                        self.after(0, lambda m=msg_done: progress_label.config(text=m) if dialog.winfo_exists() else None)
                        self.after(4500, lambda: progress_label.config(text="") if dialog.winfo_exists() and not scan_state["is_scanning"] else None)
                except Exception as ex:
                    print(f"[VPN Scan] Error: {ex}")
                finally:
                    scan_state["is_scanning"] = False
                    self.save_lan_peers()
                    if not dlg_closed.is_set():
                        self.after(0, lambda: btn_vpn_scan.config(
                            state=tk.NORMAL,
                            text=_("🔍 Quét dải IP"),
                            bg="#8E44AD",
                            activebackground="#9B59B6"
                        ) if dialog.winfo_exists() else None)
                        # Cập nhật lại toàn bộ danh sách máy đúng 1 lần duy nhất sau khi quét xong
                        self.after(50, lambda: refresh_list() if dialog.winfo_exists() else None)

            threading.Thread(target=_thread, daemon=True).start()

        btn_vpn_scan.config(command=run_vpn_scan_background)
        entry_start.bind("<Return>", lambda e: run_vpn_scan_background())
        entry_end.bind("<Return>", lambda e: run_vpn_scan_background())
        entry_start.bind("<KP_Enter>", lambda e: run_vpn_scan_background())
        entry_end.bind("<KP_Enter>", lambda e: run_vpn_scan_background())

        # Biến lọc: Chỉ hiện máy có tên xác định (mặc định BẬT) và Ẩn máy Offline (mặc định TẮT)
        filter_named_var = tk.BooleanVar(value=getattr(self, "_lan_filter_named", True))
        filter_named_tip_box = [None]
        hide_offline_var = tk.BooleanVar(value=getattr(self, "_lan_hide_offline", False))
        hide_offline_tip_box = [None]
        reorder_lan_list_ref = [None]

        def is_named_peer(info):
            # Nếu máy đã được người dùng lưu mật khẩu thì luôn hiển thị, không bao giờ ẩn
            if info.get("saved_password"):
                return True
            name = (info.get("computer_name") or "").strip()
            if not name or name.lower() in ("unknown", "không rõ"):
                return False
            # Ẩn các mục fallback chưa xác thực dạng Unknown-xxx (nhưng VẪN hiển thị máy thật đặt tên PC-01, PC-102...)
            if re.match(r"^unknown-\d{1,3}$", name, re.IGNORECASE):
                return False
            if not info.get("name_verified", True):
                return False
            return True

        def toggle_filter_named():
            new_val = not filter_named_var.get()
            filter_named_var.set(new_val)
            self._lan_filter_named = new_val
            save_lan_dialog_prefs()
            _update_filter_btn_ui()
            refresh_list()

        _tgl_on_bg = "#0A4F48" if _is_neon else ("#2E1A6E" if _is_space else ("#3B078A" if _is_cyber else ("#A6E3A1" if _is_mocha else "#27AE60")))
        _tgl_on_hover = "#0F6E65" if _is_neon else ("#3F2594" if _is_space else ("#580EC9" if _is_cyber else ("#8BD885" if _is_mocha else "#2ECC71")))
        _tgl_on_fg = "#39FF6A" if _is_neon else ("#67E8F9" if _is_space else ("#9FEF00" if _is_cyber else ("#11111B" if _is_mocha else "#FFFFFF")))
        _tgl_off_bg = "#28184A" if _is_neon else ("#181136" if _is_space else ("#1B0945" if _is_cyber else ("#3B3D52" if _is_mocha else "#5D6D7E")))
        _tgl_off_hover = "#3D2470" if _is_neon else ("#261B54" if _is_space else ("#2A0F6B" if _is_cyber else ("#4E516B" if _is_mocha else "#7F8C8D")))
        _tgl_off_fg = "#A9A2C6" if _is_neon else ("#A5A1CA" if _is_space else ("#C4B5FD" if _is_cyber else ("#CDD6F4" if _is_mocha else "#FFFFFF")))

        def _update_filter_btn_ui():
            try:
                if filter_named_var.get():
                    btn_filter_named.config(
                        text=_("🏷 Hiện tên máy: BẬT"),
                        bg=_tgl_on_bg,
                        activebackground=_tgl_on_hover,
                        fg=_tgl_on_fg,
                    )
                    if filter_named_tip_box[0]:
                        filter_named_tip_box[0].update_text(_("Đang BẬT lọc: Chỉ hiện các máy có tên xác định (ẩn các IP chưa rõ tên).\nBấm để TẮT và hiển thị tất cả thiết bị."))
                else:
                    btn_filter_named.config(
                        text=_("🏷 Hiện tên máy: TẮT"),
                        bg=_tgl_off_bg,
                        activebackground=_tgl_off_hover,
                        fg=_tgl_off_fg,
                    )
                    if filter_named_tip_box[0]:
                        filter_named_tip_box[0].update_text(_("Đang TẮT lọc: Hiển thị tất cả thiết bị (bao gồm cả IP chưa rõ tên).\nBấm để BẬT và chỉ hiện các máy có tên xác định."))
            except Exception:
                pass

        def toggle_hide_offline():
            new_val = not hide_offline_var.get()
            hide_offline_var.set(new_val)
            self._lan_hide_offline = new_val
            save_lan_dialog_prefs()
            _update_hide_offline_btn_ui()
            if reorder_lan_list_ref[0] is not None:
                reorder_lan_list_ref[0](reset_top=True)
            else:
                refresh_list()

        def _update_hide_offline_btn_ui():
            try:
                if hide_offline_var.get():
                    btn_hide_offline.config(
                        text=_("Ẩn máy Offline: BẬT"),
                        bg=_tgl_on_bg,
                        activebackground=_tgl_on_hover,
                        fg=_tgl_on_fg,
                    )
                    if hide_offline_tip_box[0]:
                        hide_offline_tip_box[0].update_text(_("Đang BẬT ẩn máy Offline: Chỉ hiển thị các máy đang trực tuyến (Online).\nBấm để TẮT và hiển thị cả máy Offline."))
                else:
                    btn_hide_offline.config(
                        text=_("Ẩn máy Offline: TẮT"),
                        bg=_tgl_off_bg,
                        activebackground=_tgl_off_hover,
                        fg=_tgl_off_fg,
                    )
                    if hide_offline_tip_box[0]:
                        hide_offline_tip_box[0].update_text(_("Đang TẮT ẩn máy Offline: Hiển thị cả máy Online và Offline.\nBấm để BẬT và chỉ hiển thị các máy đang Online."))
            except Exception:
                pass

        def refresh_list():
            if not dialog.winfo_exists():
                return
            reorder_lan_list_ref[0] = None
            rescan_group_ref[0] = None
            if reorder_timer[0] is not None:
                try:
                    dialog.after_cancel(reorder_timer[0])
                except Exception:
                    pass
                reorder_timer[0] = None
            try:
                cur_scroll = canvas.yview()
            except Exception:
                cur_scroll = (0.0, 1.0)

            # Container mới (kỹ thuật double-buffering chuyển mượt mà không chớp nháy)
            new_scroll_frame = tk.Frame(canvas, bg=self.entry_bg)
            old_scroll_frame = active_frame_box[0]

            def _finish_swap():
                new_scroll_frame.bind("<Configure>", lambda e, f=new_scroll_frame: _on_frame_configure(f))
                canvas.itemconfig(canvas_win_id, window=new_scroll_frame)
                active_frame_box[0] = new_scroll_frame
                if old_scroll_frame and old_scroll_frame.winfo_exists():
                    old_scroll_frame.destroy()
                _sync_canvas_layout(new_scroll_frame, reset_top=False)
                try:
                    if new_scroll_frame.winfo_reqheight() > canvas.winfo_height():
                        canvas.yview_moveto(cur_scroll[0])
                    else:
                        canvas.yview_moveto(0.0)
                except Exception:
                    pass

            _seed_online_status_from_cache(scan_state.setdefault("online_status", {}))
            saved_comps_snapshot = self.load_saved_computers() if hasattr(self, "load_saved_computers") else []

            with self.lan_peers_lock:
                self.lan_peers = deduplicate_lan_peers(self.lan_peers)
                # Chỉ hiển thị các máy khác (ẩn chính mình khỏi giao diện, KHÔNG tự ý xóa bản ghi khỏi lan_peers)
                peers = {h: i for h, i in self.lan_peers.items() if not _is_self_peer(h, i)}

            if not peers:
                tk.Label(new_scroll_frame, text=_("Chưa có máy tính nào trong danh sách.\nNhập dải IP và bấm 'Quét dải IP' hoặc bấm 'Làm mới' để dò tìm các máy trong mạng."), font=("Segoe UI", 9), fg=self.text_gray, bg=self.entry_bg, justify=tk.CENTER).pack(pady=40, padx=20)
                status_label.config(text=_("Danh sách máy tính (0 máy)"))
                _finish_swap()
                return

            total_all = len(peers)
            if filter_named_var.get():
                filtered_peers = {h: i for h, i in peers.items() if is_named_peer(i)}
            else:
                filtered_peers = peers
            filtered_peers = deduplicate_lan_peers(filtered_peers)

            hidden_count = total_all - len(filtered_peers)
            if hidden_count > 0 and filter_named_var.get():
                status_label.config(text=_("Tìm thấy ") + str(len(filtered_peers)) + _(" máy trong mạng LAN & VPN (Đã ẩn {n} máy chưa rõ tên)").format(n=hidden_count))
            else:
                status_label.config(text=_("Tìm thấy ") + str(len(filtered_peers)) + _(" máy trong mạng LAN & VPN"))

            if not filtered_peers:
                tk.Label(new_scroll_frame, text=_("Không có máy tính nào có tên xác định.\nBấm nút 'Hiện tên máy' bên dưới để xem tất cả {n} thiết bị đã phát hiện.").format(n=total_all), font=("Segoe UI", 9), fg=self.text_gray, bg=self.entry_bg, justify=tk.CENTER).pack(pady=40, padx=20)
                _finish_swap()
                return

            from utils.vpn_discovery import is_in_physical_lan_subnet

            def _resolve_peer_group(h_key, h_info):
                primary_ip_check = str(h_info.get('source_ip') or '').strip() or str(h_info.get('local_ip') or '').split(',')[0].strip()
                if primary_ip_check:
                    normalized_net = "LAN" if is_in_physical_lan_subnet(primary_ip_check) else "VPN"
                else:
                    net_type = str(h_info.get("network_type") or "LAN").strip()
                    normalized_net = "LAN" if net_type.lower() == "lan" else "VPN"
                if h_info.get("network_type") != normalized_net:
                    h_info["network_type"] = normalized_net
                    with self.lan_peers_lock:
                        if h_key in self.lan_peers:
                            self.lan_peers[h_key]["network_type"] = normalized_net
                return normalized_net

            def _get_peer_online_state(h_key, h_info):
                online_state = scan_state.get("online_status", {})
                if h_key in online_state:
                    return online_state[h_key]
                return None

            # Sắp xếp: nhóm "LAN" lên trên, nhóm "VPN" ở dưới; trong mỗi nhóm máy Online đưa lên trên, sau đó theo bảng chữ cái
            def _peer_sort_key(item):
                hwid, p = item
                grp = _resolve_peer_group(hwid, p)
                group_rank = 0 if grp == "LAN" else 1
                is_on = _get_peer_online_state(hwid, p)
                online_rank = 0 if is_on is True else (1 if is_on is None else 2)
                comp_name = (p.get("computer_name") or "").strip().lower()
                return (group_rank, online_rank, comp_name)

            from gui.components import apply_group_header_style, resolve_open_group_colors
            sorted_items = sorted(filtered_peers.items(), key=_peer_sort_key)
            row_ui_map = {}
            group_headers = {}
            open_bg, open_fg = resolve_open_group_colors(self, self.card_color, self.btn_color)

            for grp_name in ("LAN", "VPN"):
                is_expanded = grp_name not in self.lan_collapsed_groups
                icon = "▼" if is_expanded else "▶"
                hdr_lbl = tk.Label(
                    new_scroll_frame,
                    text=f"{icon} {grp_name}",
                    font=("Segoe UI", 9, "bold"),
                    fg=open_fg if is_expanded else self.text_gray,
                    bg=open_bg if is_expanded else self.entry_bg,
                    anchor=tk.W,
                    padx=8,
                    pady=5,
                    cursor="hand2",
                )
                hdr_lbl.is_group_header = True
                hdr_lbl.group_name = grp_name
                apply_group_header_style(
                    hdr_lbl,
                    is_expanded,
                    collapsed_bg=self.entry_bg,
                    collapsed_fg=self.text_gray,
                    open_bg=open_bg,
                    open_fg=open_fg,
                    accent_color=self.btn_color,
                )

                def _toggle_lan_group_direct(g=grp_name):
                    if g in self.lan_collapsed_groups:
                        self.lan_collapsed_groups.remove(g)
                        just_expanded = True
                    else:
                        self.lan_collapsed_groups.add(g)
                        just_expanded = False
                    dialog._kb_selected = ("group", g)
                    save_lan_dialog_prefs()
                    reorder_lan_list(anchor_group=g)
                    if just_expanded and rescan_group_ref[0] is not None:
                        rescan_group_ref[0](g, reset_dots=False)

                def _toggle_lan_group(event, g=grp_name, h_w=hdr_lbl):
                    dialog._kb_selected = ("group", g)
                    canvas.focus_set()
                    _toggle_lan_group_direct(g)

                hdr_lbl._toggle_fn = _toggle_lan_group_direct
                hdr_lbl.bind("<Button-1>", _toggle_lan_group)
                group_headers[grp_name] = hdr_lbl

            def _make_tooltip_text(h_info, is_on, f_id):
                ip_str = h_info.get('local_ip', '')
                src_ip_tip = str(h_info.get('source_ip') or '').strip()
                ip_list = []
                if src_ip_tip and not src_ip_tip.startswith('127.'):
                    ip_list.append(src_ip_tip)
                for ip_item in ip_str.split(','):
                    ip_clean = ip_item.strip()
                    if ip_clean and ip_clean not in ip_list:
                        ip_list.append(ip_clean)
                display_ip = f"{ip_list[0]} (+{len(ip_list)-1})" if len(ip_list) > 1 else (ip_list[0] if ip_list else ip_str)

                if is_on is True:
                    status_str = _("Trực tuyến (Online)")
                elif is_on is False:
                    status_str = _("Ngoại tuyến (Offline)")
                else:
                    status_str = _("Đang kiểm tra kết nối...")

                matched_c = match_saved_computer(
                    h_info.get("computer_name"),
                    h_info.get("hwid"),
                    h_info.get("saved_id"),
                    saved_list=saved_comps_snapshot,
                )
                sp = (matched_c.get("password", "") if matched_c else "") or _peer_lan_password(h_info) or h_info.get("saved_password", "")
                pw_status = _("🔑 Đã lưu mật khẩu") if sp else _("⚠ Chưa lưu mật khẩu (Sẽ hỏi khi kết nối)")

                raw_net_tip = str(h_info.get('network_type') or 'LAN').strip()
                net_disp = 'LAN' if raw_net_tip.upper() == 'LAN' else 'VPN'

                tip_lines = [
                    f"💻 {h_info.get('computer_name', 'Unknown')}",
                    "──────────────────────────────",
                    f"• ID: {f_id}",
                    f"• IP: {display_ip}:{h_info.get('port', BOUND_PORT)}",
                    f"• Mạng: {net_disp}",
                ]
                if h_info.get("os"):
                    tip_lines.append(f"• Hệ điều hành: {h_info['os']}")
                if h_info.get("macs"):
                    tip_lines.append(f"• Địa chỉ MAC: {h_info['macs']}")
                tip_lines.append(f"• Trạng thái: {status_str}")
                tip_lines.append(f"• Mật khẩu: {pw_status}")
                tip_lines.append("──────────────────────────────")
                tip_lines.append(_("💡 Bấm chuột trái: Kết nối trực tiếp ngay\n💡 Bấm chuột phải: Thay đổi mật khẩu hoặc Xóa máy"))
                return "\n".join(tip_lines)

            def _get_wol_icon(icon_size, dpi_scale):
                cache = getattr(self, "_wol_icons_cache", None)
                if cache is None:
                    cache = {}
                    self._wol_icons_cache = cache
                if icon_size in cache:
                    return cache[icon_size]
                try:
                    from PIL import Image, ImageDraw, ImageTk
                    scale = 2
                    canvas_size = icon_size * scale
                    img = Image.new('RGBA', (canvas_size, canvas_size), (0, 0, 0, 0))
                    draw = ImageDraw.Draw(img)
                    cx, cy = canvas_size / 2, canvas_size / 2
                    r = int(canvas_size * 0.36)
                    stroke_w = max(2, int(scale * 1.5 * dpi_scale))
                    draw.arc([cx - r, cy - r, cx + r, cy + r], start=315, end=225, fill=(255, 255, 255, 255), width=stroke_w)
                    draw.line([cx, cy - r - 2, cx, cy + 1], fill=(255, 255, 255, 255), width=stroke_w)
                    resized = img.resize((icon_size, icon_size), Image.Resampling.LANCZOS)
                    photo = ImageTk.PhotoImage(resized)
                    cache[icon_size] = photo
                    return photo
                except Exception:
                    return None

            def _build_wol_button(container, h_info, is_online=False, ref_widget=None):
                has_mac = bool(str(h_info.get("macs") or "").strip())
                try:
                    dpi = container.winfo_fpixels('1i')
                    dpi_scale = max(1.0, dpi / 96.0)
                except Exception:
                    dpi_scale = 1.0

                target_w = 0
                target_h = 0
                if ref_widget and ref_widget.winfo_exists():
                    target_w = ref_widget.winfo_reqwidth()
                    target_h = ref_widget.winfo_reqheight()

                if not target_w or not target_h:
                    target_w = int(round(29 * dpi_scale))
                    target_h = int(round(23 * dpi_scale))

                icon_size = max(14, int(target_h * 0.65))
                wol_icon = _get_wol_icon(icon_size, dpi_scale)

                if is_online is True:
                    wol_bg = "#2980B9"
                    wol_active_bg = "#3498DB"
                    cursor_style = "hand2"
                elif is_online is False:
                    wol_bg = "#D35400" if has_mac else "#6B7280"
                    wol_active_bg = "#E67E22" if has_mac else "#6B7280"
                    cursor_style = "hand2"
                else:
                    wol_bg = "#6B7280"
                    wol_active_bg = "#6B7280"
                    cursor_style = "hand2"

                def _do_wol(i=h_info):
                    if is_online is True:
                        connect_to_peer(i.get("hwid") or i.get("saved_id") or "", i)
                        return
                    if not str(i.get("macs") or "").strip():
                        open_change_lan_password_dialog(i.get("hwid") or i.get("saved_id") or "", i)
                        return
                    self.wake_on_lan(
                        i.get("macs", ""), extra_ips=[i.get("local_ip"), i.get("source_ip")],
                        computer_name=i.get("computer_name", ""),
                        peer_id=i.get("hwid") or i.get("saved_id") or "",
                        parent_win=dialog
                    )

                if wol_icon:
                    btn = tk.Button(
                        container, image=wol_icon, width=target_w, height=target_h,
                        bg=wol_bg, activebackground=wol_active_bg,
                        relief=tk.FLAT, bd=0, highlightthickness=0, cursor=cursor_style,
                        takefocus=0, command=_do_wol
                    )
                    btn.image = wol_icon
                else:
                    font_size = max(9, int(round(9 * dpi_scale)))
                    btn = tk.Button(
                        container, text="⏻", font=("Segoe UI Symbol", font_size, "bold"),
                        fg="#FFFFFF", activeforeground="#FFFFFF", bg=wol_bg, activebackground=wol_active_bg,
                        relief=tk.FLAT, bd=0, highlightthickness=0, padx=6, pady=2, cursor=cursor_style,
                        takefocus=0, command=_do_wol
                    )

                if is_online is True:
                    wol_tip = _("Máy đang bật (Online) - Bấm để kết nối ngay")
                elif has_mac:
                    wol_tip = _("Bật nguồn (WOL): Gửi lệnh bật nguồn từ xa")
                else:
                    wol_tip = _("Bật nguồn (WOL): Chưa có địa chỉ MAC.\nNhấp chuột vào đây để cài đặt địa chỉ MAC cho máy này.")
                RowTooltip(btn, wol_tip, bg="#FFFFFF", fg="#000000", border_color="#B0B7C3")
                return btn

            any_peer_synced = False
            my_clean_id = ''.join(ch for ch in str(getattr(self, "my_id_clean", "") or "") if ch.isdigit())
            if not my_clean_id:
                try:
                    from utils.hwid import get_hwid
                    my_clean_id = ''.join(ch for ch in str(get_hwid()[0] or "") if ch.isdigit())
                except Exception:
                    my_clean_id = ""
            my_hostname_lower = socket.gethostname().strip().lower()
            try:
                my_ips_set = get_all_local_ipv4()
            except Exception:
                my_ips_set = set()

            def _sync_menu_wol(m, h_info, is_on):
                try:
                    end_idx = m.index(tk.END)
                    if end_idx is not None:
                        for idx in range(end_idx, -1, -1):
                            if m.type(idx) == "command" and "WOL" in m.entrycget(idx, "label"):
                                m.delete(idx)
                                break
                except Exception:
                    pass
                if not is_on and h_info.get("macs"):
                    m.insert_command(
                        2,
                        label=_("⚡ Bật nguồn (WOL)"),
                        command=lambda mac=h_info.get("macs", ""), inf=h_info: self.wake_on_lan(
                            mac, extra_ips=[inf.get("local_ip"), inf.get("source_ip")],
                            computer_name=inf.get("computer_name", ""),
                            peer_id=inf.get("hwid") or inf.get("saved_id") or "",
                            parent_win=dialog
                        )
                    )

            def _ensure_peer_row_built(hwid):
                ui_it = row_ui_map.get(hwid)
                if not ui_it:
                    return None
                existing_row = ui_it.get("row")
                if existing_row is not None and existing_row.winfo_exists():
                    return existing_row
                if not new_scroll_frame.winfo_exists():
                    return None

                info = ui_it["info"]
                fmt_id = ui_it["fmt_id"]
                peer_online = ui_it.get("peer_online")
                normalized_net = ui_it.get("comp_group") or _resolve_peer_group(hwid, info)
                ui_it["comp_group"] = normalized_net

                row = tk.Frame(new_scroll_frame, bg=self.card_color, bd=0)

                dot_color = "#2ECC71" if peer_online is True else ("#FF4D4D" if peer_online is False else "#8A8A9A")
                lbl_dot = tk.Label(row, text="●", font=("Segoe UI", 9), fg=dot_color, bg=self.card_color)
                lbl_dot.pack(side=tk.LEFT, padx=(8, 4))

                if normalized_net == "VPN":
                    badge_text, badge_bg, badge_fg = "VPN", "#1B334D", "#56CCF2"
                else:
                    badge_text, badge_bg, badge_fg = "LAN", "#145A32", "#D4EFDF"

                lbl_badge = tk.Label(row, text=badge_text, font=("Segoe UI", 7, "bold"), bg=badge_bg, fg=badge_fg, padx=4, pady=1)
                lbl_badge.pack(side=tk.LEFT, padx=(0, 8))

                right_box = tk.Frame(row, bg=self.card_color)
                right_box.pack(side=tk.RIGHT, padx=(0, 10), pady=4)

                wol_container = tk.Frame(right_box, bg=self.card_color)
                wol_container.pack(side=tk.RIGHT, padx=(6, 0))

                has_saved_pw = bool(ui_it.get("has_saved_pw") or info.get("saved_password"))
                k_bg = "#145A32" if has_saved_pw else "#4A5568"
                k_fg = "#2ECC71" if has_saved_pw else "#D1D5DB"
                k_tip = _("Mật khẩu: đã lưu") if has_saved_pw else _("Mật khẩu: chưa lưu")

                lbl_key = tk.Label(
                    right_box, text="🔑", font=("Segoe UI", 9, "bold"),
                    bg=k_bg, fg=k_fg, padx=6, pady=2, cursor="hand2"
                )
                lbl_key.pack(side=tk.RIGHT, padx=(8, 0))

                btn = _build_wol_button(wol_container, info, is_online=peer_online, ref_widget=lbl_key)
                btn.pack()
                key_tooltip_obj = RowTooltip(lbl_key, k_tip, bg="#FFFFFF", fg="#000000", border_color="#B0B7C3")
                lbl_key.bind("<Button-1>", lambda e, h=hwid, i=info: open_change_lan_password_dialog(h, i))

                lbl_id = tk.Label(right_box, text="ID: " + str(fmt_id), font=("Segoe UI", 9), fg=self.text_gray, bg=self.card_color)
                lbl_id.pack(side=tk.RIGHT, padx=(8, 0))

                lbl_name = tk.Label(row, text=info.get("computer_name", "Unknown"), font=("Segoe UI", 10, "bold"), fg=self.text_white, bg=self.card_color, anchor=tk.W)
                lbl_name.pack(side=tk.LEFT, fill=tk.X, expand=True, pady=4)

                tooltip_fn = lambda inf=info, u_ref=ui_it, f_id=fmt_id: _make_tooltip_text(inf, u_ref.get("peer_online"), f_id)

                def _get_or_build_row_menu():
                    m_existing = ui_it.get("menu")
                    if m_existing is not None and m_existing.winfo_exists():
                        return m_existing
                    m_new = tk.Menu(row, tearoff=0, bg=self.entry_bg, fg=self.text_white, bd=0, activebackground=self.btn_hover)
                    m_new.add_command(label=_("🚀 Kết nối"), command=lambda h=hwid, i=info: connect_to_peer(h, i))
                    m_new.add_command(label=_("🔑 Thay đổi mật khẩu & MAC"), command=lambda h=hwid, i=info: open_change_lan_password_dialog(h, i))
                    _sync_menu_wol(m_new, info, ui_it.get("peer_online"))
                    m_new.add_separator()
                    m_new.add_command(label=_("🗑 Xóa"), command=lambda h=hwid, i=info: delete_lan_peer(h, i))
                    ui_it["menu"] = m_new
                    row._context_menu = m_new
                    return m_new

                def show_context(event, r_w=row):
                    dialog._kb_selected = ("comp", getattr(r_w, "comp_id", hwid))
                    canvas.focus_set()
                    if hasattr(dialog, "_sync_lan_selection"):
                        dialog._sync_lan_selection(ensure_visible=False)
                    m = _get_or_build_row_menu()
                    try:
                        m.tk_popup(event.x_root, event.y_root)
                    finally:
                        m.grab_release()

                lbl_key.bind("<Button-3>", show_context)
                lbl_key.bind("<ButtonRelease-3>", show_context)

                tooltip_targets = [lbl_name, lbl_id]
                tooltip_obj = RowTooltip(tooltip_targets, tooltip_fn)

                bind_targets = [row, lbl_name, lbl_id, lbl_badge, lbl_dot, right_box]

                row.comp_id = hwid
                row.comp_name = info.get("computer_name", "Unknown")
                row.comp_group = normalized_net
                row.comp_info = info
                row._context_menu = None

                ui_it.update({
                    "row": row,
                    "dot": lbl_dot,
                    "badge": lbl_badge,
                    "wol_container": wol_container,
                    "lbl_key": lbl_key,
                    "key_tooltip": key_tooltip_obj,
                    "tooltip": tooltip_obj,
                    "sync_menu_wol": _sync_menu_wol,
                })

                def on_row_click(e, h=hwid, i=info):
                    dialog._kb_selected = ("comp", h)
                    canvas.focus_set()
                    if hasattr(dialog, "_sync_lan_selection"):
                        dialog._sync_lan_selection(ensure_visible=False)
                    connect_to_peer(h, i)

                try:
                    from gui.components import apply_row_online_state
                    apply_row_online_state(row, peer_online, self.card_color, (self.text_white, self.text_gray))
                except Exception:
                    pass

                for w in bind_targets:
                    w.bind("<Button-1>", on_row_click)
                    w.bind("<Double-1>", on_row_click)
                    w.bind("<ButtonRelease-3>", show_context)
                    w.bind("<Button-3>", show_context)
                    w.bind("<ButtonRelease-2>", show_context)
                    w.bind("<Button-2>", show_context)
                    try:
                        w.config(cursor="hand2")
                    except Exception:
                        pass
                return row

            for hwid, info in sorted_items:
                if _is_self_peer(hwid, info):
                    continue

                clean_hwid_key = ''.join(ch for ch in str(hwid) if ch.isdigit())
                clean_info_hwid = ''.join(ch for ch in str(info.get("hwid") or "") if ch.isdigit())

                # Ưu tiên HWID thực tế 12 số của peer (từ probe_pong hoặc key 12 số)
                actual_hwid = clean_info_hwid if len(clean_info_hwid) == 12 else (clean_hwid_key if len(clean_hwid_key) == 12 else "")

                # Đối chiếu CHÍNH XÁC với danh sách máy tính chính ở thư mục app (không khớp mờ tên làm lấy nhầm mật khẩu máy khác)
                from utils.vpn_discovery import _is_exact_saved_match
                matched = _find_exact_saved_comp(
                    info.get("computer_name"),
                    actual_hwid or hwid,
                    info.get("saved_id"),
                    comps_list=saved_comps_snapshot,
                )
                saved_pw = _peer_lan_password(info) or (matched.get("password", "") if matched else "")
                saved_mac = matched.get("mac", "") if matched else ""
                if saved_mac and not info.get("macs"):
                    info["macs"] = saved_mac
                m_id_clean = ''.join(ch for ch in str(matched.get("id", "")) if ch.isdigit()) if matched else ""
                exact_saved = _is_exact_saved_match(matched, info.get("computer_name"), actual_hwid or hwid)

                is_hwid_verified = bool(info.get("hwid_verified", False))
                if is_hwid_verified and actual_hwid:
                    clean_hwid = actual_hwid
                elif exact_saved and m_id_clean and len(m_id_clean) == 12:
                    clean_hwid = m_id_clean
                    info["hwid_verified"] = True
                elif actual_hwid:
                    clean_hwid = actual_hwid
                else:
                    clean_hwid = ''.join(ch for ch in str(info.get("saved_id") or hwid) if ch.isdigit())

                info["saved_id"] = clean_hwid
                info["hwid"] = clean_hwid

                if saved_pw:
                    pw_hash = hash_password_md5(saved_pw)
                    if info.get("saved_password") != pw_hash or info.get("saved_id") != clean_hwid:
                        any_peer_synced = True
                    info["saved_password"] = pw_hash

                with self.lan_peers_lock:
                    if hwid in self.lan_peers:
                        if info.get("saved_password"):
                            self.lan_peers[hwid]["saved_password"] = info["saved_password"]
                        if info.get("macs") and not self.lan_peers[hwid].get("macs"):
                            self.lan_peers[hwid]["macs"] = info["macs"]
                        if clean_hwid:
                            self.lan_peers[hwid]["saved_id"] = clean_hwid
                            self.lan_peers[hwid]["hwid"] = clean_hwid

                clean_disp = clean_hwid if clean_hwid else ''.join(ch for ch in str(info.get("saved_id") or hwid) if ch.isdigit())
                fmt_id = f"{clean_disp[:3]} {clean_disp[3:6]} {clean_disp[6:9]} {clean_disp[9:]}" if len(clean_disp) == 12 else (clean_disp or info.get("saved_id") or hwid)

                # Trạng thái trực tuyến (None = đang kiểm tra, True = online, False = offline)
                peer_online = _get_peer_online_state(hwid, info)
                normalized_net = _resolve_peer_group(hwid, info)
                has_saved_pw = bool(saved_pw or info.get("saved_password"))

                # Khởi tạo lười (lazy widget creation): chỉ tạo Tk widget cho máy thực sự được hiển thị lên màn hình
                row_ui_map[hwid] = {
                    "row": None,
                    "dot": None,
                    "badge": None,
                    "wol_container": None,
                    "lbl_key": None,
                    "key_tooltip": None,
                    "info": info,
                    "tooltip": None,
                    "menu": None,
                    "sync_menu_wol": _sync_menu_wol,
                    "fmt_id": fmt_id,
                    "peer_online": peer_online,
                    "comp_group": normalized_net,
                    "has_saved_pw": has_saved_pw,
                }

            if any_peer_synced:
                self.save_lan_peers()

            empty_offline_lbl = tk.Label(
                new_scroll_frame,
                text="",
                font=("Segoe UI", 9),
                fg=self.text_gray,
                bg=self.entry_bg,
                justify=tk.CENTER
            )

            last_pack_meta = [None]

            def reorder_lan_list(anchor_group=None, reset_top=False, sync_layout=True):
                if not dialog.winfo_exists() or not new_scroll_frame.winfo_exists():
                    return
                if reorder_timer[0] is not None:
                    try:
                        dialog.after_cancel(reorder_timer[0])
                    except Exception:
                        pass
                    reorder_timer[0] = None
                try:
                    old_req_h = new_scroll_frame.winfo_reqheight()
                    old_canv_h = canvas.winfo_height()
                    prev_top_px = (canvas.yview()[0] * old_req_h) if (not reset_top and old_req_h > old_canv_h > 1) else 0.0
                except Exception:
                    prev_top_px = None
                try:
                    hide_off = hide_offline_var.get()
                    st_map = scan_state.get("online_status", {})
                    grouped_rows = {"LAN": [], "VPN": []}
                    total_in_group = {"LAN": 0, "VPN": 0}
                    visible_count = 0
                    hidden_offline_count = 0

                    for h_id, ui_it in row_ui_map.items():
                        grp = ui_it.get("comp_group") or "LAN"
                        if grp not in grouped_rows:
                            grp = "VPN"
                        total_in_group[grp] = total_in_group.get(grp, 0) + 1
                        val = st_map[h_id] if h_id in st_map else ui_it.get("peer_online")
                        if hide_off and val is not True:
                            hidden_offline_count += 1
                            continue
                        r = _ensure_peer_row_built(h_id)
                        if not r or not r.winfo_exists():
                            continue
                        visible_count += 1
                        grouped_rows[grp].append((h_id, r, ui_it))

                    # Cập nhật dòng trạng thái tổng số máy hiển thị / đã ẩn
                    try:
                        extra_notes = []
                        if hide_off and hidden_offline_count > 0:
                            extra_notes.append(_("Đã ẩn {n} máy Offline").format(n=hidden_offline_count))
                        if hidden_count > 0 and filter_named_var.get():
                            extra_notes.append(_("Đã ẩn {n} máy chưa rõ tên").format(n=hidden_count))
                        suffix_note = f" ({', '.join(extra_notes)})" if extra_notes else ""
                        status_label.config(text=_("Tìm thấy ") + str(visible_count) + _(" máy trong mạng LAN & VPN") + suffix_note)
                    except Exception:
                        pass

                    def _online_rank(h_id, ui_it):
                        st = scan_state.get("online_status", {})
                        val = st[h_id] if h_id in st else ui_it.get("peer_online")
                        if val is True:
                            return 0
                        if val is None:
                            return 1
                        return 2

                    desired_items = []
                    cur_open_bg, cur_open_fg = resolve_open_group_colors(self, self.card_color, self.btn_color)
                    first_grp = True
                    for grp in ("LAN", "VPN"):
                        grp_items = grouped_rows.get(grp, [])
                        if not grp_items and total_in_group.get(grp, 0) == 0:
                            continue
                        hdr = group_headers.get(grp)
                        if hdr and hdr.winfo_exists():
                            is_exp = grp not in self.lan_collapsed_groups
                            icon = "▼" if is_exp else "▶"
                            hdr.config(text=f"{icon} {grp}")
                            apply_group_header_style(
                                hdr,
                                is_exp,
                                collapsed_bg=self.entry_bg,
                                collapsed_fg=self.text_gray,
                                open_bg=cur_open_bg,
                                open_fg=cur_open_fg,
                                accent_color=self.btn_color,
                            )
                            top_pad = 8 if first_grp else 14
                            desired_items.append((hdr, {"fill": tk.X, "padx": 5, "pady": (top_pad, 4)}))
                            first_grp = False

                        if grp not in self.lan_collapsed_groups and grp_items:
                            grp_items.sort(
                                key=lambda item: (
                                    _online_rank(item[0], item[2]),
                                    str(item[2].get("info", {}).get("computer_name") or getattr(item[1], "comp_name", "")).strip().lower(),
                                )
                            )
                            for _h_id, r, _ui_it in grp_items:
                                desired_items.append((r, {"fill": tk.X, "padx": 5, "pady": 2}))

                    if visible_count == 0 and len(row_ui_map) > 0 and hide_off:
                        if scan_state.get("is_probing", False):
                            empty_offline_lbl.config(text=_("Đang kiểm tra trạng thái trực tuyến của các máy..."))
                        else:
                            empty_offline_lbl.config(
                                text=_("Không có máy tính nào đang trực tuyến (Online).\nBấm nút 'Ẩn máy Offline' bên dưới để hiển thị {n} máy đang Offline.").format(n=len(row_ui_map))
                            )
                        desired_items.append((empty_offline_lbl, {"pady": 24, "padx": 20}))

                    desired_meta = [(w, tuple(sorted(kw.items()))) for w, kw in desired_items]
                    layout_changed = (desired_meta != last_pack_meta[0])
                    if layout_changed:
                        configure_suspended[0] = True
                        try:
                            for ch in new_scroll_frame.pack_slaves():
                                ch.pack_forget()
                            for w, kw in desired_items:
                                w.pack(**kw)
                            last_pack_meta[0] = desired_meta
                        finally:
                            configure_suspended[0] = False

                    if sync_layout and (layout_changed or reset_top):
                        _sync_canvas_layout(new_scroll_frame, reset_top=reset_top)
                        if not reset_top and prev_top_px is not None:
                            try:
                                new_req_h = max(1, new_scroll_frame.winfo_reqheight())
                                new_canv_h = max(1, canvas.winfo_height())
                                if new_req_h > new_canv_h > 1:
                                    clamped_px = max(0.0, min(float(new_req_h - new_canv_h), float(prev_top_px)))
                                    canvas.yview_moveto(clamped_px / float(new_req_h))
                            except Exception:
                                pass
                    if anchor_group is not None and anchor_group in group_headers:
                        from gui.components import ensure_expanded_group_visible, ensure_canvas_widget_visible
                        hdr_a = group_headers[anchor_group]
                        if anchor_group not in self.lan_collapsed_groups:
                            grp_rows_a = [it[1] for it in grouped_rows.get(anchor_group, [])]
                            ensure_expanded_group_visible(canvas, new_scroll_frame, hdr_a, grp_rows_a, pad=10)
                        else:
                            ensure_canvas_widget_visible(canvas, new_scroll_frame, hdr_a, pad=10)
                    if hasattr(dialog, "_sync_lan_selection"):
                        dialog._sync_lan_selection(ensure_visible=False)
                except Exception:
                    configure_suspended[0] = False

            reorder_lan_list_ref[0] = reorder_lan_list

            def schedule_reorder_lan(delay_ms=120):
                if not dialog.winfo_exists():
                    return
                if reorder_timer[0] is not None:
                    try:
                        dialog.after_cancel(reorder_timer[0])
                    except Exception:
                        pass
                reorder_timer[0] = dialog.after(delay_ms, reorder_lan_list)

            # Sắp xếp và phân nhóm ("LAN", "VPN") trước khi hiển thị (vẽ 1 lần qua _finish_swap)
            scan_state["is_probing"] = bool(filtered_peers)
            reorder_lan_list(sync_layout=False)

            # Hoàn tất hiển thị giao diện mới mượt mà (double-buffering)
            _finish_swap()
            if hasattr(dialog, "_sync_lan_selection"):
                dialog._sync_lan_selection(ensure_visible=False)

            # Khởi chạy luồng thăm dò trạng thái trực tuyến của toàn bộ máy trong mạng LAN & VPN
            # Dùng trực tiếp TCP socket kết nối thẳng tới từng máy (cực nhanh, không qua Signaling Server)
            scan_state["probe_gen"] = scan_state.get("probe_gen", 0) + 1
            cur_probe_gen = scan_state["probe_gen"]

            def _apply_peer_online_status_ui(h_id, is_on, u_data=None, defer_reorder=False):
                if not dialog.winfo_exists():
                    return False
                ui_item = row_ui_map.get(h_id)
                if not ui_item:
                    return False

                prev_online = ui_item.get("peer_online")
                status_changed = (prev_online != is_on)
                ui_item["peer_online"] = is_on

                # Kiểm tra và gộp thông tin mới (nếu có) trước để xác định xem nhóm hoặc địa chỉ IP có thay đổi không
                inf = ui_item.get("info", {})
                group_changed = False
                meta_changed = False
                if u_data:
                    old_src_ui = inf.get("source_ip")
                    old_lip_ui = inf.get("local_ip")
                    old_mac_ui = inf.get("macs")
                    merged_ui = merge_peers(u_data, inf)
                    merged_ui["hwid"] = inf.get("hwid") or h_id
                    inf.update(merged_ui)
                    meta_changed = (
                        old_src_ui != inf.get("source_ip")
                        or old_lip_ui != inf.get("local_ip")
                        or old_mac_ui != inf.get("macs")
                    )
                    new_grp = _resolve_peer_group(h_id, inf)
                    if new_grp != ui_item.get("comp_group"):
                        ui_item["comp_group"] = new_grp
                        r_w = ui_item.get("row")
                        if r_w and r_w.winfo_exists():
                            r_w.comp_group = new_grp
                        b_w = ui_item.get("badge")
                        if b_w and b_w.winfo_exists():
                            if new_grp == "VPN":
                                b_w.config(text="VPN", bg="#1B334D", fg="#56CCF2")
                            else:
                                b_w.config(text="LAN", bg="#145A32", fg="#D4EFDF")
                        group_changed = True

                # CHỈ cập nhật giao diện dòng và làm mới/sắp xếp lại danh sách khi trạng thái Online/Offline
                # hoặc nhóm mạng của máy thực sự thay đổi (riêng khi đổi IP/MAC vẫn cập nhật lại Tooltip)
                if not status_changed and not group_changed:
                    if meta_changed:
                        tip = ui_item.get("tooltip")
                        if tip:
                            f_id_cur = ui_item.get("fmt_id", h_id)
                            tip.update_text(lambda i_snap=inf, on_snap=is_on, fid_snap=f_id_cur: _make_tooltip_text(i_snap, on_snap, fid_snap))
                    return False

                # Đồng bộ trạng thái sang Danh sách máy tính đã lưu (nếu máy có mặt ở cả 2 danh sách)
                try:
                    c_id_sync = ''.join(ch for ch in str(inf.get("hwid") or inf.get("saved_id") or h_id) if ch.isdigit())
                    if len(c_id_sync) == 12 and hasattr(self, "update_saved_computer_status"):
                        self.update_saved_computer_status(c_id_sync, bool(is_on))
                except Exception:
                    pass

                # Nếu dòng này đang ẩn (chưa tạo Tk widget), không tốn chi phí cập nhật widget vô ích
                r_existing = ui_item.get("row")
                if r_existing is None or not r_existing.winfo_exists():
                    if not defer_reorder:
                        schedule_reorder_lan()
                    return True

                # 1. Cập nhật màu đèn LED (Xanh = Online, Đỏ = Offline)
                d = ui_item.get("dot")
                new_dot_fg = "#2ECC71" if is_on else "#FF4D4D"
                if d and d.winfo_exists() and d.cget("fg") != new_dot_fg:
                    d.config(fg=new_dot_fg)

                try:
                    from gui.components import apply_row_online_state
                    apply_row_online_state(r_existing, is_on, self.card_color, (self.text_white, self.text_gray))
                except Exception:
                    pass

                tip = ui_item.get("tooltip")
                if tip:
                    f_id_cur = ui_item.get("fmt_id", h_id)
                    tip.update_text(lambda i_snap=inf, on_snap=is_on, fid_snap=f_id_cur: _make_tooltip_text(i_snap, on_snap, fid_snap))

                # Cập nhật biểu tượng 🔑 (mật khẩu)
                k_lbl = ui_item.get("lbl_key")
                k_tip = ui_item.get("key_tooltip")
                if k_lbl and k_lbl.winfo_exists():
                    matched_c = _find_exact_saved_comp(
                        inf.get("computer_name"),
                        inf.get("hwid"),
                        inf.get("saved_id"),
                        comps_list=saved_comps_snapshot,
                    )
                    sp = _peer_lan_password(inf) or (matched_c.get("password", "") if matched_c else "") or inf.get("saved_password", "")
                    h_pw = bool(sp)
                    k_lbl.config(
                        bg="#145A32" if h_pw else "#4A5568",
                        fg="#2ECC71" if h_pw else "#D1D5DB"
                    )
                    if k_tip:
                        k_tip.update_text(_("Mật khẩu: đã lưu") if h_pw else _("Mật khẩu: chưa lưu"))

                # 3. Nút Nguồn: Màu xanh dương nếu Online, màu Cam (WOL) nếu Offline
                w_box = ui_item.get("wol_container")
                if w_box and w_box.winfo_exists():
                    for ch in w_box.winfo_children():
                        ch.destroy()
                    w_btn = _build_wol_button(w_box, inf, is_online=is_on, ref_widget=ui_item.get("lbl_key"))
                    w_btn.pack()

                # 4. Menu chuột phải
                m_ctx = ui_item.get("menu")
                sync_fn = ui_item.get("sync_menu_wol")
                if m_ctx and sync_fn and m_ctx.winfo_exists():
                    sync_fn(m_ctx, inf, is_on)

                # 5. Sắp xếp lại danh sách trong mỗi nhóm (nếu không ở chế độ batch gom 1 lần)
                if not defer_reorder:
                    schedule_reorder_lan()
                return True

            def _probe_all_peers_bg(peers_to_check, gen):
                from concurrent.futures import ThreadPoolExecutor
                from utils.vpn_discovery import probe_peer_direct, get_last_seen_epoch

                old_cancel = scan_state.get("probe_cancel_event")
                if old_cancel is not None:
                    old_cancel.set()
                probe_cancel = threading.Event()
                scan_state["probe_cancel_event"] = probe_cancel
                dlg_closed = scan_state["dialog_closed"]

                any_changed = [False]
                _bg_pacer_lock = threading.Lock()
                next_bg_slot = [time.monotonic()]
                pending_lock = threading.Lock()
                pending_updates = []
                early_online_timer = [None]
                early_online_scheduled = [False]

                def _flush_pending_to_ui(is_final=False):
                    if dlg_closed.is_set() or scan_state.get("probe_gen") != gen:
                        return
                    with pending_lock:
                        if not pending_updates and not is_final:
                            return
                        batch = list(pending_updates)
                        pending_updates.clear()

                    def _apply_batch(updates=batch, final_pass=is_final):
                        if not dialog.winfo_exists() or scan_state.get("probe_gen") != gen:
                            return
                        need_redraw = False
                        configure_suspended[0] = True
                        try:
                            for h_val, on_val, u_val in updates:
                                if _apply_peer_online_status_ui(h_val, on_val, u_val, defer_reorder=True):
                                    need_redraw = True
                        finally:
                            configure_suspended[0] = False
                        if need_redraw:
                            reorder_lan_list()
                        elif final_pass and empty_offline_lbl.winfo_exists() and empty_offline_lbl.winfo_ismapped():
                            empty_offline_lbl.config(
                                text=_("Không có máy tính nào đang trực tuyến (Online).\nBấm nút 'Ẩn máy Offline' bên dưới để hiển thị {n} máy đang Offline.").format(n=len(row_ui_map))
                            )

                    try:
                        self.after(0, _apply_batch)
                    except Exception:
                        pass

                def _check_one(item_entry):
                    h, inf = item_entry
                    if probe_cancel.is_set() or dlg_closed.is_set() or scan_state.get("probe_gen") != gen:
                        return

                    with self.lan_peers_lock:
                        if h in self.lan_peers and isinstance(self.lan_peers[h], dict):
                            inf = dict(self.lan_peers[h])

                    # Bộ điều nhịp lệch pha siêu nhẹ: không chặn hàng đợi mà vẫn tránh dồn gói tại cùng 1 mili-giây
                    is_vpn_peer = _resolve_peer_group(h, inf) == "VPN"
                    gap = 0.008 if is_vpn_peer else 0.002
                    with _bg_pacer_lock:
                        now_m = time.monotonic()
                        slot_m = max(now_m, next_bg_slot[0])
                        next_bg_slot[0] = slot_m + gap
                    wait_sec = slot_m - now_m
                    if wait_sec > 0:
                        if probe_cancel.wait(wait_sec):
                            return
                    if probe_cancel.is_set() or dlg_closed.is_set() or scan_state.get("probe_gen") != gen:
                        return

                    is_on, u_data = probe_peer_direct(inf, timeout=0.45, cancel_event=probe_cancel)
                    if probe_cancel.is_set() or dlg_closed.is_set() or scan_state.get("probe_gen") != gen:
                        return
                    # Chỉ chấp nhận cập nhật nếu u_data thực sự là cùng 1 máy tính với bản ghi h (tránh ghi đè khi DHCP đổi IP)
                    if is_on and u_data and not are_same_machine(h, inf, u_data.get("hwid"), u_data):
                        is_on, u_data = False, None
                    st_dict = scan_state.setdefault("online_status", {})
                    prev_st = st_dict.get(h)
                    ui_prev = row_ui_map.get(h, {}).get("peer_online")
                    st_dict[h] = is_on
                    _remember_lan_online(h, is_on)
                    group_or_ip_changed = False
                    ui_grp = row_ui_map.get(h, {}).get("comp_group")
                    merged_copy = None
                    if is_on and u_data:
                        with self.lan_peers_lock:
                            if h in self.lan_peers:
                                old_net = self.lan_peers[h].get("network_type")
                                old_src = self.lan_peers[h].get("source_ip")
                                old_lip = self.lan_peers[h].get("local_ip")
                                old_mac = self.lan_peers[h].get("macs")
                                merged = merge_peers(u_data, self.lan_peers[h])
                                merged["hwid"] = self.lan_peers[h].get("hwid") or h
                                self.lan_peers[h] = merged
                                pruned_other = release_ip_from_other_peers(self.lan_peers, h, merged, merged.get("source_ip"))
                                merged_copy = dict(merged)
                                if old_lip != merged.get("local_ip") or old_mac != merged.get("macs") or pruned_other:
                                    any_changed[0] = True
                                group_or_ip_changed = (old_net != merged.get("network_type")) or (old_src != merged.get("source_ip"))
                    if merged_copy is not None:
                        if ui_grp is not None and ui_grp != _resolve_peer_group(h, merged_copy):
                            group_or_ip_changed = True
                    elif ui_grp is not None and ui_grp != _resolve_peer_group(h, inf):
                        u_data = dict(inf)
                        group_or_ip_changed = True
                    # Gom kết quả: nếu có máy Online mới phản hồi sớm (vài chục ms) trong khi còn hàng chục máy Offline
                    # đang chờ timeout, thực hiện đúng 1 đợt hiển thị sớm (~220ms) cho toàn bộ máy Online để không phải chờ máy Offline.
                    if prev_st != is_on or ui_prev != is_on or group_or_ip_changed:
                        any_changed[0] = True
                        should_arm_early = False
                        with pending_lock:
                            pending_updates.append((h, is_on, u_data))
                            if is_on and ui_prev is not True and not early_online_scheduled[0]:
                                early_online_scheduled[0] = True
                                should_arm_early = True
                        if should_arm_early:
                            t_early = threading.Timer(0.22, lambda: _flush_pending_to_ui(is_final=False))
                            t_early.daemon = True
                            early_online_timer[0] = t_early
                            t_early.start()

                def _worker():
                    try:
                        online_map = scan_state.get("online_status", {})
                        items = list(peers_to_check.items())
                        if not items:
                            return
                        # Ưu tiên kiểm tra: 1) máy từng Online, 2) máy mạng LAN vật lý (<10ms), 3) last_seen mới nhất
                        items.sort(
                            key=lambda kv: (
                                0 if online_map.get(kv[0]) is True else 1,
                                0 if _resolve_peer_group(kv[0], kv[1]) == "LAN" else 1,
                                -get_last_seen_epoch(kv[1].get("last_seen", 0)),
                            )
                        )
                        # Dùng ThreadPool 28 worker để 40-50 máy kiểm tra song song hoàn tất trong ~0.8-1.1s thay vì 15s
                        pool = getattr(self, "_lan_probe_executor", None)
                        if pool is None or getattr(pool, "_max_workers", 0) < 28:
                            pool = ThreadPoolExecutor(max_workers=28, thread_name_prefix="LANProbe")
                            self._lan_probe_executor = pool
                        futs = [pool.submit(_check_one, it) for it in items]
                        for fut in futs:
                            try:
                                fut.result()
                            except Exception:
                                pass
                        if any_changed[0] and not probe_cancel.is_set():
                            self.save_lan_peers()
                    finally:
                        t_ref = early_online_timer[0]
                        if t_ref is not None:
                            try:
                                t_ref.cancel()
                            except Exception:
                                pass
                        if scan_state.get("probe_gen") == gen:
                            scan_state["is_probing"] = False
                            if not dlg_closed.is_set():
                                _flush_pending_to_ui(is_final=True)

                threading.Thread(target=_worker, daemon=True).start()

            def _rescan_group_peers(target_group=None, reset_dots=False):
                """Quét lại trạng thái Online / Offline cho nhóm (LAN hoặc VPN) và chỉ cập nhật danh sách khi có máy đổi trạng thái."""
                if not dialog.winfo_exists() or scan_state.get("is_scanning", False):
                    return
                target_peers = {}
                for h_id, ui_it in row_ui_map.items():
                    grp = ui_it.get("comp_group") or _resolve_peer_group(h_id, ui_it.get("info", {}))
                    if target_group is None or grp == target_group:
                        inf = ui_it.get("info") or filtered_peers.get(h_id, {})
                        target_peers[h_id] = inf
                        if reset_dots:
                            d = ui_it.get("dot")
                            if d and d.winfo_exists():
                                d.config(fg="#8A8A9A")

                if target_group in (None, "LAN"):
                    def _send_beacon_bg():
                        try:
                            comp_name = platform.node()
                            beacon = json.dumps({
                                "sig": LAN_APP_SIGNATURE,
                                "hwid": getattr(self, "my_id_clean", ""),
                                "computer_name": comp_name,
                                "port": BOUND_PORT,
                                "local_ip": getattr(self, 'local_ip', get_local_ip()),
                                "macs": getattr(self, 'my_macs', "")
                            }).encode('utf-8')
                            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                            sock.settimeout(0.8)
                            try:
                                sock.sendto(beacon, ('255.255.255.255', LAN_DISCOVERY_PORT))
                            except Exception:
                                pass
                            try:
                                local_ips = getattr(self, 'local_ip', '').split(',')
                                for lip in local_ips:
                                    lip = lip.strip()
                                    if lip and not lip.startswith('127.'):
                                        parts = lip.split('.')
                                        if len(parts) == 4:
                                            sock.sendto(beacon, (f"{parts[0]}.{parts[1]}.{parts[2]}.255", LAN_DISCOVERY_PORT))
                            except Exception:
                                pass
                            sock.close()
                        except Exception:
                            pass
                    threading.Thread(target=_send_beacon_bg, daemon=True).start()

                if target_peers:
                    scan_state["probe_gen"] = scan_state.get("probe_gen", 0) + 1
                    new_gen = scan_state["probe_gen"]
                    scan_state["is_probing"] = True
                    _probe_all_peers_bg(target_peers, new_gen)

            rescan_group_ref[0] = _rescan_group_peers

            def _set_peer_online_external(h_target, is_on_val, u_val=None):
                if not dialog.winfo_exists():
                    return
                matched_h = h_target if h_target in row_ui_map else None
                if matched_h is None and u_val:
                    for cand_k, cand_ui in row_ui_map.items():
                        if are_same_machine(cand_k, cand_ui.get("info", {}), h_target, u_val):
                            matched_h = cand_k
                            break
                if matched_h is not None:
                    scan_state.setdefault("online_status", {})[matched_h] = is_on_val
                    _remember_lan_online(matched_h, is_on_val)
                    _apply_peer_online_status_ui(matched_h, is_on_val, u_val)

            dialog._set_peer_online_external = _set_peer_online_external

            if filtered_peers:
                _probe_all_peers_bg(filtered_peers, cur_probe_gen)

        def clear_all_peers():
            """Xóa sạch toàn bộ danh sách máy đã quét (chỉ khi người dùng xác nhận)."""
            if not self.show_custom_question(
                _("Xóa sạch danh sách"),
                _("Bạn có chắc chắn muốn xóa toàn bộ danh sách máy tính mạng LAN & VPN không?"),
                parent=dialog
            ):
                return
            with self.lan_peers_lock:
                self.lan_peers.clear()
            scan_state.setdefault("online_status", {}).clear()
            self._lan_online_status_cache.clear()
            self.save_lan_peers(allow_shrink=True)
            refresh_list()
            progress_label.config(text=_("Đã xóa sạch danh sách máy đã quét!"))
            dialog.after(2500, lambda: progress_label.config(text=""))

        def do_scan_once():
            """Thực hiện làm mới danh sách máy và kiểm tra lại trạng thái trực tuyến đúng 1 lần duy nhất."""
            if not hide_offline_var.get():
                scan_state.setdefault("online_status", {}).clear()
                self._lan_online_status_cache.clear()
            # 1. Phát 1 beacon LAN
            try:
                comp_name = platform.node()
                beacon = json.dumps({
                    "sig": LAN_APP_SIGNATURE,
                    "hwid": getattr(self, "my_id_clean", ""),
                    "computer_name": comp_name,
                    "port": BOUND_PORT,
                    "local_ip": getattr(self, 'local_ip', get_local_ip()),
                    "macs": getattr(self, 'my_macs', "")
                }).encode('utf-8')
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                sock.settimeout(1.0)
                try: sock.sendto(beacon, ('255.255.255.255', LAN_DISCOVERY_PORT))
                except Exception: pass
                try:
                    local_ips = getattr(self, 'local_ip', '').split(',')
                    for lip in local_ips:
                        lip = lip.strip()
                        if lip and not lip.startswith('127.'):
                            parts = lip.split('.')
                            if len(parts) == 4:
                                sock.sendto(beacon, (f"{parts[0]}.{parts[1]}.{parts[2]}.255", LAN_DISCOVERY_PORT))
                except Exception: pass
                sock.close()
            except Exception:
                pass

            # 2. Làm mới danh sách đúng 1 lần duy nhất (kiểm tra trạng thái online/offline của tất cả máy)
            schedule_refresh(30)

        def _auto_probe_expanded_groups():
            if not dialog.winfo_exists():
                return
            try:
                if (
                    dialog.state() != "withdrawn"
                    and not scan_state.get("is_scanning", False)
                    and not scan_state.get("is_probing", False)
                    and rescan_group_ref[0] is not None
                ):
                    expanded_grps = [g for g in ("LAN", "VPN") if g not in self.lan_collapsed_groups]
                    if len(expanded_grps) == 2:
                        rescan_group_ref[0](None, reset_dots=False)
                    elif len(expanded_grps) == 1:
                        rescan_group_ref[0](expanded_grps[0], reset_dots=False)
            except Exception:
                pass
            if dialog.winfo_exists():
                auto_probe_timer[0] = dialog.after(8000, _auto_probe_expanded_groups)

        def on_dialog_close():
            scan_state["dialog_closed"].set()
            self._lan_refresh_list_func = None
            scan_state["cancel_event"].set()
            scan_state["probe_gen"] = scan_state.get("probe_gen", 0) + 1
            scan_state["is_probing"] = False
            if scan_state.get("probe_cancel_event") is not None:
                scan_state["probe_cancel_event"].set()
            if refresh_timer[0] is not None:
                try:
                    dialog.after_cancel(refresh_timer[0])
                except Exception:
                    pass
                refresh_timer[0] = None
            if reorder_timer[0] is not None:
                try:
                    dialog.after_cancel(reorder_timer[0])
                except Exception:
                    pass
                reorder_timer[0] = None
            if auto_probe_timer[0] is not None:
                try:
                    dialog.after_cancel(auto_probe_timer[0])
                except Exception:
                    pass
                auto_probe_timer[0] = None
            try:
                canvas.unbind_all("<MouseWheel>")
                if sys.platform.startswith("linux"):
                    canvas.unbind_all("<Button-4>")
                    canvas.unbind_all("<Button-5>")
            except: pass
            dialog.destroy()
            try:
                if self.winfo_exists() and self.state() != "withdrawn":
                    self.lift()
                    def _ret_main():
                        if self.winfo_exists() and self.state() != "withdrawn":
                            cand = getattr(self, "_default_kb_focus", None)
                            if cand is not None and cand.winfo_exists():
                                cand.focus_set()
                            else:
                                self.focus_force()
                    self.after(20, _ret_main)
            except Exception:
                pass

        dialog.protocol("WM_DELETE_WINDOW", on_dialog_close)
        dialog.bind("<Escape>", lambda e: on_dialog_close())

        # Bottom buttons bo tròn hiện đại (neo cố định ở đáy trước list_outer)
        btn_frame = make_ctk_card(dialog, app=self, fg_color="transparent", corner_radius=0)
        btn_frame.pack(side=tk.BOTTOM, before=list_outer, fill=tk.X, padx=18, pady=(0, 14))
        status_label.pack(side=tk.BOTTOM, before=list_outer, pady=(0, 4))

        btn_refresh = make_ctk_button(
            btn_frame, _("🔄 Làm mới"), do_scan_once, app=self,
            fg="#00D4FF" if _is_neon else ("#3B82F6" if _is_space else ("#8CE60A" if _is_cyber else ("#89DCEB" if _is_mocha else "#007ACC"))),
            hover="#42E8FF" if _is_neon else ("#60A5FA" if _is_space else ("#A8F52C" if _is_cyber else ("#68C5DA" if _is_mocha else "#005A9E"))),
            text_color="#051B1E" if (_is_neon or _is_cyber or _is_mocha) else "#FFFFFF",
            height=34, font_size=12
        )
        btn_refresh.pack(side=tk.LEFT)
        RowTooltip(btn_refresh, _("Dò tìm lại các máy trong mạng LAN & VPN và kiểm tra trạng thái Online/Offline"), bg="#FFFFFF", fg="#000000", border_color="#B0B7C3")

        btn_clear = make_ctk_button(
            btn_frame, _("🗑 Xóa sạch"), clear_all_peers, app=self,
            fg="#D9534F", hover="#C9302C", text_color="#FFFFFF", height=34, font_size=12
        )
        btn_clear.pack(side=tk.LEFT, padx=(6, 0))
        RowTooltip(btn_clear, _("Xóa sạch toàn bộ danh sách các máy đã quét trong mạng LAN & VPN"), bg="#FFFFFF", fg="#000000", border_color="#B0B7C3")

        btn_filter_named = make_ctk_button(
            btn_frame, _("🏷 Hiện tên máy: BẬT"), toggle_filter_named, app=self,
            fg="#27AE60", hover="#2ECC71", text_color="#FFFFFF", height=34, font_size=12
        )
        btn_filter_named.pack(side=tk.LEFT, padx=(6, 0))
        filter_named_tip_box[0] = RowTooltip(
            btn_filter_named,
            _("Đang BẬT lọc: Chỉ hiện các máy có tên xác định (ẩn các IP chưa rõ tên).\nBấm để TẮT và hiển thị tất cả thiết bị."),
            bg="#FFFFFF", fg="#000000", border_color="#B0B7C3"
        )
        _update_filter_btn_ui()

        btn_hide_offline = make_ctk_button(
            btn_frame,
            _("Ẩn máy Offline: BẬT") if hide_offline_var.get() else _("Ẩn máy Offline: TẮT"),
            toggle_hide_offline, app=self,
            fg="#27AE60" if hide_offline_var.get() else "#5D6D7E",
            hover="#2ECC71" if hide_offline_var.get() else "#7F8C8D",
            text_color="#FFFFFF", height=34, font_size=12
        )
        btn_hide_offline.pack(side=tk.LEFT, padx=(6, 0))
        hide_offline_tip_box[0] = RowTooltip(
            btn_hide_offline,
            _("Đang BẬT ẩn máy Offline: Chỉ hiển thị các máy đang trực tuyến (Online).\nBấm để TẮT và hiển thị cả máy Offline.")
            if hide_offline_var.get()
            else _("Đang TẮT ẩn máy Offline: Hiển thị cả máy Online và Offline.\nBấm để BẬT và chỉ hiển thị các máy đang Online."),
            bg="#FFFFFF", fg="#000000", border_color="#B0B7C3"
        )
        _update_hide_offline_btn_ui()

        btn_close = make_ctk_button(
            btn_frame, _("Đóng"), on_dialog_close, app=self,
            fg=self.btn_cancel_bg, hover="#4B5563", text_color=self.btn_cancel_fg, height=34, font_size=12
        )
        btn_close.pack(side=tk.RIGHT)
        RowTooltip(btn_close, _("Đóng cửa sổ máy tính mạng LAN & VPN"), bg="#FFFFFF", fg="#000000", border_color="#B0B7C3")

        from gui.components import enhance_dialog_controls, ensure_canvas_widget_visible, set_row_selected
        enhance_dialog_controls(vpn_toolbar, accent_color=self.btn_color)
        enhance_dialog_controls(btn_frame, accent_color=self.btn_color)

        def _get_visible_lan_items():
            af = active_frame_box[0]
            if not af or not af.winfo_exists():
                return []
            return [
                w for w in af.pack_slaves()
                if getattr(w, "is_group_header", False) or hasattr(w, "comp_id")
            ]

        def _lan_item_key(w):
            if getattr(w, "is_group_header", False):
                return ("group", getattr(w, "group_name", ""))
            return ("comp", getattr(w, "comp_id", ""))

        def _sync_lan_selection(ensure_visible=False):
            af = active_frame_box[0]
            if not af or not af.winfo_exists():
                return None
            items = _get_visible_lan_items()
            sel_key = getattr(dialog, "_kb_selected", None)
            sel_w = None
            if sel_key is not None:
                for w in items:
                    if _lan_item_key(w) == sel_key:
                        sel_w = w
                        break
            if sel_w is None and items:
                sel_w = next((w for w in items if hasattr(w, "comp_id")), items[0])
            dialog._kb_selected = _lan_item_key(sel_w) if sel_w is not None else None

            for ch in af.winfo_children():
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
                ensure_canvas_widget_visible(canvas, af, sel_w)
            return sel_w

        dialog._sync_lan_selection = _sync_lan_selection

        def _move_lan_selection(delta=0, to_edge=None):
            items = _get_visible_lan_items()
            if not items:
                canvas.focus_set()
                return "break"
            cur_w = _sync_lan_selection(ensure_visible=False)
            cur_idx = items.index(cur_w) if cur_w in items else 0
            if to_edge == "first":
                new_idx = 0
            elif to_edge == "last":
                new_idx = len(items) - 1
            else:
                new_idx = max(0, min(len(items) - 1, cur_idx + delta))
            dialog._kb_selected = _lan_item_key(items[new_idx])
            _sync_lan_selection(ensure_visible=True)
            canvas.focus_set()
            return "break"

        def _on_lan_return(_event=None):
            fw = None
            try:
                fw = dialog.focus_get()
                fw = getattr(fw, "_kb_owner", fw)
            except Exception:
                pass
            if fw in (entry_start, entry_end):
                run_vpn_scan_background()
                return "break"
            if isinstance(fw, tk.Button) or hasattr(fw, "invoke"):
                try:
                    if str(fw.cget("state")) != "disabled":
                        fw.invoke()
                except Exception:
                    pass
                return "break"
            sel_w = _sync_lan_selection(ensure_visible=True)
            if sel_w is not None:
                if getattr(sel_w, "is_group_header", False):
                    fn = getattr(sel_w, "_toggle_fn", None)
                    if callable(fn):
                        fn()
                elif hasattr(sel_w, "comp_id") and hasattr(sel_w, "comp_info"):
                    connect_to_peer(sel_w.comp_id, sel_w.comp_info)
            return "break"

        lan_tab_ring = [
            entry_start, entry_end, btn_vpn_scan, canvas,
            btn_refresh, btn_clear, btn_filter_named, btn_hide_offline, btn_close,
        ]

        def _cycle_lan_tab(delta):
            avail = []
            for w in lan_tab_ring:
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
                _sync_lan_selection(ensure_visible=True)
            return "break"

        def _on_lan_left_right(delta, event):
            w = getattr(event.widget, "_kb_owner", event.widget)
            if w in (entry_start, entry_end):
                return None
            btns = [
                b for b in (btn_vpn_scan, btn_refresh, btn_clear, btn_filter_named, btn_hide_offline, btn_close)
                if b.winfo_exists() and str(b.cget("state")) != "disabled"
            ]
            if w in btns:
                btns[(btns.index(w) + delta) % len(btns)].focus_set()
                return "break"
            sel_w = _sync_lan_selection(ensure_visible=True)
            if sel_w is not None:
                if getattr(sel_w, "is_group_header", False):
                    grp_n = getattr(sel_w, "group_name", "")
                    is_col = grp_n in self.lan_collapsed_groups
                    if (delta > 0 and is_col) or (delta < 0 and not is_col):
                        fn = getattr(sel_w, "_toggle_fn", None)
                        if callable(fn):
                            fn()
                elif delta < 0 and hasattr(sel_w, "comp_group"):
                    for it in _get_visible_lan_items():
                        if getattr(it, "is_group_header", False) and getattr(it, "group_name", None) == sel_w.comp_group:
                            dialog._kb_selected = _lan_item_key(it)
                            _sync_lan_selection(ensure_visible=True)
                            break
            return "break"

        def _on_lan_f2(_event=None):
            sel_w = _sync_lan_selection(ensure_visible=True)
            if sel_w is not None and hasattr(sel_w, "comp_id") and hasattr(sel_w, "comp_info"):
                open_change_lan_password_dialog(sel_w.comp_id, sel_w.comp_info)
            return "break"

        def _on_lan_delete(event):
            if event.widget in (entry_start, entry_end):
                return None
            sel_w = _sync_lan_selection(ensure_visible=True)
            if sel_w is not None and hasattr(sel_w, "comp_id") and hasattr(sel_w, "comp_info"):
                delete_lan_peer(sel_w.comp_id, sel_w.comp_info)
            return "break"

        def _on_lan_context_key(_event=None):
            sel_w = _sync_lan_selection(ensure_visible=True)
            if sel_w is not None:
                m = getattr(sel_w, "_context_menu", None)
                if m is not None:
                    rx = sel_w.winfo_rootx() + 40
                    ry = sel_w.winfo_rooty() + max(8, sel_w.winfo_height() // 2)
                    try:
                        m.tk_popup(rx, ry)
                    finally:
                        m.grab_release()
            return "break"

        def _on_lan_space(_event=None):
            sel_w = _sync_lan_selection(ensure_visible=True)
            if sel_w is not None and getattr(sel_w, "is_group_header", False):
                fn = getattr(sel_w, "_toggle_fn", None)
                if callable(fn):
                    fn()
            return "break"

        dialog.bind("<Return>", _on_lan_return)
        dialog.bind("<KP_Enter>", _on_lan_return)
        dialog.bind("<Up>", lambda e: _move_lan_selection(-1))
        dialog.bind("<Down>", lambda e: _move_lan_selection(1))
        dialog.bind("<Tab>", lambda e: _cycle_lan_tab(1))
        dialog.bind("<Shift-Tab>", lambda e: _cycle_lan_tab(-1))
        if sys.platform != "win32":
            try:
                dialog.bind("<ISO_Left_Tab>", lambda e: _cycle_lan_tab(-1))
            except Exception:
                pass
        dialog.bind("<Left>", lambda e: _on_lan_left_right(-1, e))
        dialog.bind("<Right>", lambda e: _on_lan_left_right(1, e))
        dialog.bind("<F2>", _on_lan_f2)
        dialog.bind("<Delete>", _on_lan_delete)
        for _ctx_seq in (("<App>",) if sys.platform == "win32" else ("<Menu>",)):
            try:
                dialog.bind(_ctx_seq, _on_lan_context_key)
            except Exception:
                pass
        dialog.bind("<Shift-F10>", _on_lan_context_key)

        canvas.bind("<space>", _on_lan_space)
        canvas.bind("<Prior>", lambda e: _move_lan_selection(-6))
        canvas.bind("<Next>", lambda e: _move_lan_selection(6))
        canvas.bind("<Home>", lambda e: _move_lan_selection(0, to_edge="first"))
        canvas.bind("<End>", lambda e: _move_lan_selection(0, to_edge="last"))

        def _focus_lan_list_initial():
            try:
                if dialog.winfo_exists():
                    items = _get_visible_lan_items()
                    if items:
                        canvas.focus_set()
                        _sync_lan_selection(ensure_visible=True)
                    else:
                        entry_start.focus_set()
            except Exception:
                pass

        dialog._focus_lan_list_initial = _focus_lan_list_initial

        self._lan_refresh_list_func = refresh_list
        refresh_list()
        dialog.after(50, _focus_lan_list_initial)
        auto_probe_timer[0] = dialog.after(8000, _auto_probe_expanded_groups)

    def _focus_existing_viewer(self, *candidate_ids):
        """Nếu đã có cửa sổ Viewer đang mở tới một trong các ID cho trước thì không mở thêm:
        gửi tín hiệu blink (viền đỏ nhấp nháy) và đưa cửa sổ đó lên trên cùng.
        Trả về True nếu đã tìm thấy cửa sổ đang mở."""
        targets = set()
        for cid in candidate_ids:
            s = str(cid or "").strip()
            if not s:
                continue
            targets.add(s.replace(" ", ""))
            digits = "".join(ch for ch in s if ch.isdigit())
            if digits:
                targets.add(digits)
        if not targets:
            return False

        self.active_viewers = [v for v in getattr(self, "active_viewers", []) if _is_process_alive(v.get("process"))]
        for v in self.active_viewers:
            v_pid = str(v.get("partner_id") or "").strip()
            if not v_pid:
                continue
            v_digits = "".join(ch for ch in v_pid if ch.isdigit())
            if v_pid.replace(" ", "") not in targets and not (v_digits and v_digits in targets):
                continue
            print(f"[Client] Already connected to {v_pid}. Sending blink signal.")
            # Cho phép tiến trình Viewer giành quyền foreground (tiến trình GUI hiện đang ở foreground)
            if sys.platform == "win32":
                try:
                    import ctypes
                    ctypes.windll.user32.AllowSetForegroundWindow(int(v["process"].pid))
                except Exception:
                    pass
            import tempfile
            blink_file = os.path.join(tempfile.gettempdir(), f"antigravity_blink_{v_pid}.tmp")
            try:
                with open(blink_file, "w") as f:
                    f.write("1")
            except Exception as write_err:
                print(f"[Client] Failed to write blink signal: {write_err}")
            return True
        return False

    def _connect_lan_direct(self, hwid, peer_info, password):
        """Kết nối TCP trực tiếp tới máy trong LAN (không qua Signaling Server)."""
        if self._is_host_only_app():
            return
        if not hasattr(self, "_lan_connecting_ids"):
            self._lan_connecting_ids = set()
        self._lan_connecting_ids.add(hwid)
        try:
            self._connect_lan_direct_impl(hwid, peer_info, password)
        finally:
            # Giữ cờ "đang kết nối" thêm một nhịp để launch_pygame_viewer (qua self.after) kịp đăng ký viewer
            def _clear_pending():
                try:
                    self._lan_connecting_ids.discard(hwid)
                except Exception:
                    pass
            try:
                self.after(500, _clear_pending)
            except Exception:
                _clear_pending()

    def _connect_lan_direct_impl(self, hwid, peer_info, password):
        import platform
        ip = peer_info.get("local_ip", "")
        port = peer_info.get("port", BOUND_PORT)

        try:
            my_local_ips = get_all_local_ipv4()
        except Exception:
            my_local_ips = set()

        def _valid_conn_ip(ip_s):
            if not ip_s or ip_s.startswith("127.") or ip_s.startswith("169.254.") or ip_s == "192.168.56.1":
                return False
            if ip_s in my_local_ips:
                return False
            return True

        # Ưu tiên kết nối tới source_ip (IP thực tế đã dò thấy qua VPN/LAN) và IP cùng dải / LAN vật lý trước
        raw_candidates = []
        source_ip = str(peer_info.get("source_ip") or "").strip()
        if _valid_conn_ip(source_ip):
            raw_candidates.append(source_ip)
        for i in str(ip).split(','):
            i_clean = i.strip()
            if _valid_conn_ip(i_clean) and i_clean not in raw_candidates:
                raw_candidates.append(i_clean)

        src_pfx = source_ip.rsplit(".", 1)[0] if (source_ip in raw_candidates and source_ip.count(".") == 3) else ""
        primary_ips = []
        secondary_ips = []
        for cand_ip in raw_candidates:
            if cand_ip == source_ip or is_in_physical_lan_subnet(cand_ip) or (src_pfx and cand_ip.rsplit(".", 1)[0] == src_pfx):
                primary_ips.append(cand_ip)
            else:
                secondary_ips.append(cand_ip)
        ips_to_try = primary_ips + secondary_ips

        ports_to_try = [port]
        for p_alt in (12345, 12346):
            if p_alt not in ports_to_try:
                ports_to_try.append(p_alt)

        sock = None
        connected = False
        connected_port = port
        mismatched_hosts = []  # [(ip, other_name)] khi IP cũ nay thuộc về máy khác

        for try_ip in ips_to_try:
            ip_is_lan = is_in_physical_lan_subnet(try_ip)
            vpn_lbl = "LAN" if ip_is_lan else "VPN"
            for try_port in ports_to_try:
                # Xác minh danh tính máy đích trước khi gửi mật khẩu (chống kết nối nhầm khi VPN/DHCP cấp lại IP cho máy khác)
                probe_res, probe_reason = probe_single_host(
                    try_ip,
                    port=try_port,
                    vpn_type_label=vpn_lbl,
                    timeout=2.0,
                    recv_timeout=2.0,
                    known_peer=peer_info,
                    retries=0,
                    return_err_reason=True,
                )
                if probe_res is not None and not are_same_machine(hwid, peer_info, probe_res.get("hwid"), probe_res):
                    other_name = probe_res.get("computer_name") or try_ip
                    print(f"[LAN Direct] Skipping {try_ip}:{try_port} — occupied by another host ({other_name} / {probe_res.get('hwid')}), expected {peer_info.get('computer_name')} ({hwid})")
                    mismatched_hosts.append((try_ip, other_name))
                    if probe_res.get("hwid_verified"):
                        with self.lan_peers_lock:
                            if release_ip_from_other_peers(self.lan_peers, probe_res.get("hwid"), probe_res, try_ip):
                                self.save_lan_peers()
                    break

                if probe_res is None and probe_reason == "timeout":
                    print(f"[LAN Direct] Probe timed out on {try_ip}:{try_port}")
                    break

                s = None
                try:
                    s, _used_tun = connect_tcp_any_route(
                        try_ip, try_port, timeout=2.5, prefer_vpn_only=(not ip_is_lan)
                    )
                    if not s:
                        raise ConnectionError(f"Timed out / unreachable {try_ip}:{try_port}")
                    s.settimeout(15.0)
                    sock = s
                    connected = True
                    connected_port = try_port
                    if probe_res is not None:
                        merged_live = merge_peers(probe_res, peer_info)
                        merged_live["hwid"] = peer_info.get("hwid") or hwid
                        peer_info.update(merged_live)
                        with self.lan_peers_lock:
                            if hwid in self.lan_peers:
                                self.lan_peers[hwid] = dict(merged_live)
                                release_ip_from_other_peers(self.lan_peers, hwid, merged_live, try_ip)
                        self.save_lan_peers()
                        dlg_ref = getattr(self, "lan_computers_dialog", None)
                        if dlg_ref is not None and hasattr(dlg_ref, "_set_peer_online_external"):
                            self.after(0, lambda h_v=hwid, m_v=dict(merged_live): dlg_ref._set_peer_online_external(h_v, True, m_v) if dlg_ref.winfo_exists() else None)
                    print(f"[LAN Direct] Connected to {try_ip}:{try_port}")
                    break
                except Exception as e:
                    print(f"[LAN Direct] Failed to connect to {try_ip}:{try_port}: {e}")
                    if s:
                        try: s.close()
                        except: pass
                    continue
            if connected:
                break

        if not connected or not sock:
            comp_name = peer_info.get('computer_name', 'máy đích')
            self.update_status(_("Kết nối LAN thất bại!"))
            dlg_ref = getattr(self, "lan_computers_dialog", None)
            if dlg_ref is not None and hasattr(dlg_ref, "_set_peer_online_external"):
                self.after(0, lambda h_v=hwid: dlg_ref._set_peer_online_external(h_v, False, None) if dlg_ref.winfo_exists() else None)
            disp_ip = source_ip or (ips_to_try[0] if ips_to_try else ip)
            if mismatched_hosts:
                stale_ip = mismatched_hosts[0][0]
                err_msg = _(
                    "Máy {name} hiện đang Ngoại tuyến (Offline) hoặc đã đổi sang địa chỉ IP mới.\n"
                    "(Địa chỉ IP cũ {ip} hiện đang được cấp cho một máy tính khác trong mạng).\n\n"
                    "Vui lòng bấm 'Làm mới' hoặc 'Quét dải IP' nếu máy đích vừa kết nối lại mạng."
                ).format(name=comp_name, ip=stale_ip)
            else:
                err_msg = _("Không thể kết nối tới {name} ({ip}:{port}).\n\nVui lòng kiểm tra lại:\n• Đảm bảo máy đích đang bật và mở Easy Remote Desktop.\n• Bấm 'Làm mới' hoặc 'Quét dải IP' nếu máy đích đã đổi địa chỉ IP.\n• Kiểm tra Tường lửa (Firewall).").format(
                    name=comp_name, ip=disp_ip, port=port
                )
            parent_win = dlg_ref if (dlg_ref is not None and dlg_ref.winfo_exists()) else None
            self.after(0, lambda p_w=parent_win, m=err_msg: self.show_custom_error(_("Máy đang Ngoại tuyến hoặc đổi IP"), m, parent=p_w))
            self.after(0, lambda: self.connect_btn.config(state=tk.NORMAL))
            return

        # Sử dụng lại flow handshake hiện có
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except: pass
        if is_lan_socket(sock):
            tune_socket_for_lan_bulk(sock)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            if sys.platform == "win32":
                sio_keepalive = getattr(socket, "SIO_KEEPALIVE_VALS", 0x98000004)
                sock.ioctl(sio_keepalive, (1, 10000, 2000))
        except: pass

        try:
            socket_passwords[sock] = password
            hs_data = json.dumps({"password": password, "client_id": self.my_id_clean, "computer_name": platform.node()}).encode('utf-8')
            send_msg(sock, hs_data, password)
            
            res_msg = recv_msg(sock, [password, APP_KEY])
            if not res_msg:
                self.update_status(_("Sẵn sàng kết nối"))
                comp_name = peer_info.get('computer_name', '')
                err_msg = _("Không thể hoàn tất xác thực kết nối tới {name}.\nNguyên nhân có thể do mật khẩu không chính xác hoặc đối tác ngắt kết nối.\n\nVui lòng kiểm tra lại mật khẩu (nhấp chuột phải chọn 'Thay đổi mật khẩu').").format(name=comp_name)
                force_close_socket(sock)
                socket_passwords.pop(sock, None)
                def _on_auth_empty():
                    if hasattr(self, 'connect_btn'):
                        self.connect_btn.config(state=tk.NORMAL)
                    parent_win = self.lan_computers_dialog if (hasattr(self, 'lan_computers_dialog') and self.lan_computers_dialog.winfo_exists()) else None
                    # Hiển thị dialog báo lỗi trước và chờ người dùng bấm OK (wait_window bên trong show_custom_error)
                    self.show_custom_error(_("Sai mật khẩu hoặc lỗi xác thực"), err_msg, parent=parent_win)
                    # Chỉ sau khi bấm OK đóng thông báo lỗi thì mới mở dialog nhập mật khẩu lên
                    if hasattr(self, '_last_lan_connect_fn') and self._last_lan_connect_fn:
                        if hasattr(self, 'lan_computers_dialog') and self.lan_computers_dialog.winfo_exists():
                            fn = self._last_lan_connect_fn
                            fn(fp=True)
                self.after(0, _on_auth_empty)
                return

            res = json.loads(res_msg.decode('utf-8'))
            
            if res.get("status") == "ok":
                host_w = res.get("width")
                host_h = res.get("height")
                computer_name = res.get("computer_name", "")
                zalo_phone = res.get("zalo_phone", "")
                os_release = res.get("os_release", "")
                is_domain = res.get("is_domain", False)
                is_android = _handshake_is_android(res)
                if is_android and not os_release:
                    os_release = "android"
                partner_id = hwid

                host_macs = str(res.get("macs") or "").strip()
                if host_macs:
                    self.sync_received_host_mac(hwid, computer_name, host_macs, peer_info)

                # Nếu mật khẩu này là mật khẩu người dùng đã chủ động bấm Lưu ở LAN/VPN (lan_password_enc)
                # và vừa xác thực thành công với máy có HWID 12 số chuẩn -> đồng bộ sang bản ghi trùng đúng ID trong saved_computers.xml
                try:
                    explicit_lan_pw = _peer_lan_password(peer_info)
                    ver_id = ''.join(ch for ch in str(peer_info.get("hwid") or hwid or "") if ch.isdigit()) if peer_info.get("hwid_verified") else ""
                    if explicit_lan_pw and password == explicit_lan_pw and len(ver_id) == 12 and hasattr(self, "load_saved_computers") and hasattr(self, "save_saved_computers"):
                        comps = self.load_saved_computers()
                        pw_synced = False
                        for c in comps:
                            if ''.join(ch for ch in str(c.get("id") or "") if ch.isdigit()) == ver_id and c.get("password") != password:
                                c["password"] = password
                                pw_synced = True
                        if pw_synced:
                            self.save_saved_computers(comps)
                except Exception as sync_pw_err:
                    print(f"[LAN Direct] Warning syncing verified saved password: {sync_pw_err}")

                if is_android:
                    client_android_speed_test(sock, password, self.update_status)
                self.update_status(_("Kết nối LAN thành công! Đang khởi động màn hình..."))
                sock.settimeout(None)
                lan_net_info = {
                    "ping": 1.0,
                    "latency": 1.0,
                    "bandwidth": 100.0,
                    "avg_speed": 100.0,
                    "net_class": "high",
                    "mode": "lan"
                }
                def _launch_lan_viewer():
                    # Chống mở trùng: nếu trong lúc kết nối đã có cửa sổ tới máy này thì chỉ highlight cửa sổ cũ
                    if self._focus_existing_viewer(partner_id, peer_info.get("saved_id")):
                        force_close_socket(sock)
                        socket_passwords.pop(sock, None)
                        if hasattr(self, 'connect_btn'):
                            self.connect_btn.config(state=tk.NORMAL)
                        return
                    self.launch_pygame_viewer(sock, host_w, host_h, computer_name, zalo_phone, is_domain, partner_id, password, is_android, os_release, res.get("monitor_count"), res.get("monitors"), lan_net_info)
                self.after(0, _launch_lan_viewer)
            else:
                msg = res.get("message", _("Sai mật khẩu!"))
                self.update_status(_("Bị từ chối kết nối"))
                comp_name = peer_info.get('computer_name', '')
                if any(w in msg.lower() for w in ("mật khẩu", "password", "auth", "xác thực")):
                    err_title = _("Sai mật khẩu kết nối")
                    err_msg = _("Mật khẩu kết nối tới {name} không chính xác!\n\nVui lòng kiểm tra lại mật khẩu hoặc nhấp chuột phải vào tên máy để chọn 'Thay đổi mật khẩu'.").format(name=comp_name)
                else:
                    err_title = _("Từ chối kết nối")
                    err_msg = _("Kết nối tới {name} bị từ chối:\n{msg}").format(name=comp_name, msg=msg)
                force_close_socket(sock)
                socket_passwords.pop(sock, None)
                def _on_auth_rejected(t=err_title, m=err_msg):
                    if hasattr(self, 'connect_btn'):
                        self.connect_btn.config(state=tk.NORMAL)
                    parent_win = self.lan_computers_dialog if (hasattr(self, 'lan_computers_dialog') and self.lan_computers_dialog.winfo_exists()) else None
                    # Hiển thị dialog báo sai mật khẩu trước và chờ người dùng bấm OK
                    self.show_custom_error(t, m, parent=parent_win)
                    # Chỉ sau khi bấm OK đóng thông báo lỗi thì mới mở dialog nhập mật khẩu lên
                    if hasattr(self, '_last_lan_connect_fn') and self._last_lan_connect_fn:
                        if hasattr(self, 'lan_computers_dialog') and self.lan_computers_dialog.winfo_exists():
                            fn = self._last_lan_connect_fn
                            fn(fp=True)
                self.after(0, _on_auth_rejected)
        except Exception as e:
            self.update_status(_("Sẵn sàng kết nối"))
            comp_name = peer_info.get('computer_name', '')
            self.after(0, lambda err=str(e): self.show_custom_error(_("Lỗi kết nối LAN"), _("Lỗi trong quá trình kết nối tới {name}:\n{err}\n\nVui lòng kiểm tra lại mật khẩu hoặc mạng.").format(name=comp_name, err=err)))
            self.after(0, lambda: self.connect_btn.config(state=tk.NORMAL))
            if sock:
                force_close_socket(sock)
                socket_passwords.pop(sock, None)

    def init_network_services(self):
        # 0. Thử tự động thêm rule Tường lửa và cấu hình UAC (sẽ thành công nếu có quyền Admin)
        self.configure_uac_registry()
        self.add_firewall_rule_for_app()
        
        # 1. Start Host Server first to determine which port is available
        if not self.is_headless and getattr(self, "is_service_active", False):
            print("[Host GUI] Service is active. Skipping local host TCP server startup to avoid conflict.")
            self.server_socket = None
            upnp_success = False
        else:
            self.update_status(_("Đang khởi động Server lắng nghe..."))
            self.start_host_server()
            
            # 2. Try automatic UPnP Port Forwarding
            self.update_status(_("Đang tự động cấu hình Router (UPnP)..."))
            upnp_success = attempt_upnp_forward(BOUND_PORT)
        
        # 3. Get Local IP ngay lập tức; Public IPv4/IPv6 lấy ở nền để không làm nghẽn kết nối Signaling khi mất mạng
        self.local_ip = get_local_ip()
        self._refresh_public_ips_async()
        print(f"[Host] Local IP: {self.local_ip}")

        # 4. Start LAN Discovery (UDP Broadcast) - Phát hiện máy trong mạng nội bộ ngay lập tức
        self.start_lan_discovery()

        # 5. Connect to real-time Signaling Server (tuần tự + retry ngẫu nhiên 1-5s + đếm ngược 10-20s khi hết danh sách)
        self.signaling_sockets = {}
        self.primary_signaling_socket = None
        self.current_signaling_host = None
        self.start_signaling_connection(upnp_success=upnp_success)

    def _refresh_public_ips_silent(self):
        try:
            self.local_ip = get_local_ip()
        except Exception:
            pass
        try:
            ip4 = get_public_ip()
            if ip4:
                self.current_ip = ip4
        except Exception:
            pass
        try:
            ip6 = get_public_ipv6()
            if ip6:
                self.ipv6 = ip6
        except Exception:
            pass

    def _refresh_public_ips_async(self):
        threading.Thread(target=self._refresh_public_ips_silent, daemon=True, name="RefreshPublicIPs").start()

    def _ensure_signaling_ctrl_state(self):
        if not hasattr(self, "signaling_lock") or self.signaling_lock is None:
            self.signaling_lock = threading.Lock()
        if not hasattr(self, "_signaling_ctrl_lock") or self._signaling_ctrl_lock is None:
            self._signaling_ctrl_lock = threading.Lock()
        if not hasattr(self, "_signaling_gen"):
            self._signaling_gen = 0
        if not hasattr(self, "_signaling_cancel_event") or self._signaling_cancel_event is None:
            self._signaling_cancel_event = threading.Event()
        if not hasattr(self, "_suppressed_disconnect_gens") or self._suppressed_disconnect_gens is None:
            self._suppressed_disconnect_gens = set()
        if not hasattr(self, "signaling_sockets") or self.signaling_sockets is None:
            self.signaling_sockets = {}

    def start_signaling_connection(self, upnp_success=None, suppress_disconnect_log=False):
        """Khởi động (hoặc khởi động lại từ đầu) quá trình kết nối & retry tuần tự tới danh sách Signaling Server."""
        self._ensure_signaling_ctrl_state()
        with self._signaling_ctrl_lock:
            if upnp_success is not None:
                self._upnp_success = bool(upnp_success)
            prev_gen = getattr(self, "_signaling_gen", 0)
            if suppress_disconnect_log and prev_gen > 0:
                self._suppressed_disconnect_gens.add(prev_gen)

            self._signaling_gen = prev_gen + 1
            my_gen = self._signaling_gen

            old_cancel = getattr(self, "_signaling_cancel_event", None)
            if old_cancel is not None:
                old_cancel.set()

            cancel_ev = threading.Event()
            self._signaling_cancel_event = cancel_ev

            connecting_sock = getattr(self, "_connecting_signaling_sock", None)
            self._connecting_signaling_sock = None
            if connecting_sock is not None:
                try:
                    force_close_socket(connecting_sock)
                except Exception:
                    pass

            with self.signaling_lock:
                old_socks = list(self.signaling_sockets.values())
                self.signaling_sockets.clear()
                self.primary_signaling_socket = None
                self.current_signaling_host = None
            for s in old_socks:
                try:
                    force_close_socket(s)
                except Exception:
                    pass

        threading.Thread(
            target=self._signaling_lifecycle_worker,
            args=(my_gen, cancel_ev),
            daemon=True,
            name=f"SignalingWorker-{my_gen}",
        ).start()

    def restart_signaling_connection(self, suppress_disconnect_log=False):
        """Hủy tiến trình retry / kết nối hiện tại và khởi động lại quá trình kết nối Signaling từ đầu danh sách."""
        self.start_signaling_connection(suppress_disconnect_log=suppress_disconnect_log)

    def _is_signaling_gen_aborted(self, my_gen, cancel_ev):
        return (
            not getattr(self, "running_server", True)
            or cancel_ev.is_set()
            or getattr(self, "_signaling_gen", 0) != my_gen
        )

    def _try_connect_single_signaling(self, host, port, cancel_ev, my_gen):
        """Thử kết nối và xác thực đăng ký tới 1 Signaling Server duy nhất. Trả về (sock, early_messages)."""
        if self._is_signaling_gen_aborted(my_gen, cancel_ev):
            return None, []

        sock = None
        try:
            try:
                self.local_ip = get_local_ip()
            except Exception:
                pass

            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self._connecting_signaling_sock = sock
            try:
                sock.bind(("0.0.0.0", BOUND_PORT))
            except Exception as e:
                print(f"[Signaling] Warning: Could not bind to BOUND_PORT {BOUND_PORT} for signaling: {e}")
                try:
                    sock.close()
                except Exception:
                    pass
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                self._connecting_signaling_sock = sock

            try:
                if os.name == "nt":
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                    sio_keepalive = getattr(socket, "SIO_KEEPALIVE_VALS", 0x98000004)
                    sock.ioctl(sio_keepalive, (1, 30000, 10000))
                else:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            except Exception:
                pass

            sock.settimeout(4.0)
            try:
                sock.connect((host, int(port)))
            except Exception as ce:
                if getattr(ce, "winerror", None) == 10048 or "10048" in str(ce):
                    try:
                        sock.close()
                    except Exception:
                        pass
                    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    self._connecting_signaling_sock = sock
                    sock.settimeout(4.0)
                    sock.connect((host, int(port)))
                else:
                    raise ce

            if self._is_signaling_gen_aborted(my_gen, cancel_ev):
                force_close_socket(sock)
                return None, []

            is_svc_active = (
                self.check_if_service_active()
                if hasattr(self, "check_if_service_active")
                else getattr(self, "is_service_active", False)
            )
            register_id = (
                self.my_id_clean
                if (BOUND_PORT == PORTS_TO_TRY[0] and not is_svc_active)
                else f"{self.my_id_clean}_{BOUND_PORT}"
            )
            print(f"[Signaling] Register as {register_id} on {host}:{port} (port={BOUND_PORT}, service={is_svc_active})")

            req_data = json.dumps({"action": "register", "hwid": register_id}).encode("utf-8")
            if not send_msg(sock, req_data, APP_KEY):
                raise ConnectionError("Failed to send register packet")

            ping_data = json.dumps({"action": "ping"}).encode("utf-8")
            if not send_msg(sock, ping_data, APP_KEY):
                raise ConnectionError("Failed to send initial ping packet")

            # Chờ xác nhận pong từ Signaling Server để đảm bảo kết nối thực sự thông suốt
            deadline = time.monotonic() + 4.0
            verified = False
            early_msgs = []
            while time.monotonic() < deadline:
                if self._is_signaling_gen_aborted(my_gen, cancel_ev):
                    force_close_socket(sock)
                    return None, []
                r, _w, _e = select.select([sock], [], [], 0.2)
                if not r:
                    continue
                msg_bytes = recv_msg(sock, APP_KEY)
                if msg_bytes is None or msg_bytes == b"":
                    raise ConnectionError("Signaling server closed or rejected handshake")
                decoded = msg_bytes.decode("utf-8")
                for line in decoded.splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    obj = json.loads(line)
                    act = obj.get("action")
                    if act == "pong":
                        verified = True
                    elif act:
                        verified = True
                        early_msgs.append(line)
                if verified:
                    break

            if not verified:
                raise TimeoutError("Timed out waiting for signaling pong")

            sock.settimeout(None)
            return sock, early_msgs
        except Exception as e:
            print(f"[Signaling] Connection error on {host}:{port}: {e}")
            if sock:
                force_close_socket(sock)
            return None, []
        finally:
            if getattr(self, "_connecting_signaling_sock", None) is sock:
                self._connecting_signaling_sock = None

    def _run_signaling_monitor_loop(self, sock, host, port, cancel_ev, my_gen):
        """Luồng kiểm tra kết nối (heartbeat ping/pong) sau khi đã kết nối thành công với Signaling Server."""
        last_ping = time.time()
        last_pong = time.time()
        try:
            while not self._is_signaling_gen_aborted(my_gen, cancel_ev):
                r, _w, _e = select.select([sock], [], [], 1.0)
                if r:
                    msg_bytes = recv_msg(sock, APP_KEY)
                    if msg_bytes is None:
                        break
                    if msg_bytes == b"":
                        continue
                    try:
                        msg = msg_bytes.decode("utf-8")
                        for part in msg.splitlines():
                            part = part.strip()
                            if not part:
                                continue
                            self.process_signaling_message(part, sock, host)
                            if "pong" in part:
                                last_pong = time.time()
                    except Exception as de:
                        print(f"[Signaling] Decode error: {de}")

                now = time.time()
                if now - last_ping > 20:
                    ping_req = json.dumps({"action": "ping"})
                    if not send_msg(sock, ping_req.encode("utf-8"), APP_KEY):
                        print(f"[Signaling] Ping send failed for {host}:{port}")
                        break
                    last_ping = now

                if now - last_pong > 50:
                    print(f"[Signaling] Heartbeat timeout for {host}:{port}")
                    break
        except Exception as e:
            print(f"[Signaling] Monitor error on {host}:{port}: {e}")
        finally:
            try:
                force_close_socket(sock)
            except Exception:
                pass
            with self.signaling_lock:
                if self.signaling_sockets.get(host) is sock:
                    del self.signaling_sockets[host]
                if getattr(self, "primary_signaling_socket", None) is sock:
                    self.primary_signaling_socket = None
                    self.current_signaling_host = None

            suppressed_gens = getattr(self, "_suppressed_disconnect_gens", None)
            suppress_log = bool(suppressed_gens is not None and my_gen in suppressed_gens)
            if suppressed_gens is not None:
                suppressed_gens.discard(my_gen)
            if getattr(self, "running_server", True) and not suppress_log:
                log_connection_event(False, host, port)
                print(f"[Signaling] Disconnected from {host}:{port}")

    def _signaling_lifecycle_worker(self, my_gen, cancel_ev):
        """
        Vòng đời kết nối Signaling:
        1. Retry tuần tự từng máy chủ trong danh sách với độ trễ ngẫu nhiên 1-5s (chống lụt mạng),
           cập nhật thanh trạng thái "Đang thử kết nối tới signaling server: abc.com...".
           Khi đi hết danh sách mà chưa kết nối được, tạm ngưng ngẫu nhiên 10-20s và đếm ngược
           trên thanh trạng thái "Thử kết nối lại trong vòng xx giây...".
        2. Khi kết nối thành công với 1 máy chủ: hủy toàn bộ quá trình retry, ghi connection.log,
           và chỉ chạy luồng kiểm tra kết nối (_run_signaling_monitor_loop).
        3. Nếu mất kết nối: ghi connection.log và tự động bắt đầu lại quy trình retry (1).
        """
        while not self._is_signaling_gen_aborted(my_gen, cancel_ev):
            raw_hosts = list(core.config.SIGNALING_SERVER_HOSTS or [])
            default_port = int(getattr(core.config, "SIGNALING_SERVER_PORT", 8765) or 8765)
            targets = []
            for entry in raw_hosts:
                h_name, h_port = core.config.parse_signaling_host_entry(entry, default_port)
                if h_name and (h_name, h_port) not in targets:
                    targets.append((h_name, h_port))

            if not targets:
                if cancel_ev.wait(5.0):
                    return
                continue

            connected_sock = None
            connected_host = None
            connected_port = None
            early_msgs = []

            for srv_host, srv_port in targets:
                if self._is_signaling_gen_aborted(my_gen, cancel_ev):
                    return

                self.update_status(
                    _("Đang thử kết nối tới signaling server: {server}...").format(server=srv_host)
                )

                sock, early = self._try_connect_single_signaling(srv_host, srv_port, cancel_ev, my_gen)
                if self._is_signaling_gen_aborted(my_gen, cancel_ev):
                    if sock:
                        force_close_socket(sock)
                    return

                if sock is not None:
                    connected_sock = sock
                    connected_host = srv_host
                    connected_port = srv_port
                    early_msgs = early
                    break

                # Ngẫu nhiên từ 1 đến 5 giây cho mỗi lần retry để tránh spam / lụt đường truyền
                retry_delay = random.uniform(1.0, 5.0)
                if cancel_ev.wait(retry_delay):
                    return

            if connected_sock is None:
                pause_secs = random.randint(10, 20)
                for remaining in range(pause_secs, 0, -1):
                    if self._is_signaling_gen_aborted(my_gen, cancel_ev):
                        return
                    self.update_status(
                        _("Thử kết nối lại trong vòng {sec} giây...").format(sec=remaining)
                    )
                    if cancel_ev.wait(1.0):
                        return
                continue

            # Kết nối thành công -> hủy toàn bộ quá trình retry ở trên, lưu socket và ghi connection.log
            with self.signaling_lock:
                if self._is_signaling_gen_aborted(my_gen, cancel_ev):
                    force_close_socket(connected_sock)
                    return
                self.signaling_sockets.clear()
                self.signaling_sockets[connected_host] = connected_sock
                self.current_signaling_host = connected_host
                self.current_signaling_port = connected_port
                self.primary_signaling_socket = connected_sock

            log_connection_event(True, connected_host, connected_port)
            print(f"[Signaling] Connected to {connected_host}:{connected_port}")
            self._refresh_public_ips_async()

            suffix = _(" (Dịch vụ hoạt động)") if getattr(self, "is_service_active", False) else ""
            if getattr(self, "_upnp_success", False) and not getattr(self, "_shown_upnp_banner", False):
                self._shown_upnp_banner = True
                self.update_status(
                    _("Kết nối Signaling & Mở cổng Router thành công (Cổng {port})!{suffix}").format(
                        port=BOUND_PORT, suffix=suffix
                    ),
                    is_success=True,
                )
            else:
                self.update_status(_("Kết nối Signaling thành công! Sẵn sàng kết nối."), is_success=True)

            for emsg in early_msgs:
                try:
                    self.process_signaling_message(emsg, connected_sock, connected_host)
                except Exception as pe:
                    print(f"[Signaling] Early message error: {pe}")

            # Chỉ còn luồng kiểm tra kết nối duy trì như hiện có
            self._run_signaling_monitor_loop(connected_sock, connected_host, connected_port, cancel_ev, my_gen)

    def signaling_maintainer_thread(self, host=None):
        """Giữ tương thích ngược nếu có lời gọi cũ: chuyển sang cơ chế quản lý tập trung mới."""
        self.start_signaling_connection()

    def process_signaling_message(self, msg, sock, host):
        try:
            res = json.loads(msg)
            action = res.get("action")
            
            if action == "incoming_request":
                from_hwid = res.get("from_hwid")
                public_ip = res.get("public_ip")
                public_port = int(res.get("port") or res.get("public_port") or 0)
                local_ip = res.get("local_ip")
                local_port = int(res.get("local_port") or 12345)
                
                print(f"[Signaling] Connection request from {from_hwid} ({public_ip}:{public_port}) via {host}")
                
                accept_req = json.dumps({
                    "action": "connect_accept",
                    "target": from_hwid,
                    "port": BOUND_PORT,
                    "local_ip": self.local_ip,
                    "local_port": BOUND_PORT
                })
                with self.signaling_lock:
                    send_msg(sock, accept_req.encode('utf-8'), APP_KEY)
                    
                threading.Thread(target=self.punch_hole_to_client, args=(public_ip, public_port), daemon=True).start()
                
            elif action == "request_accepted":
                public_ip = res.get("public_ip")
                public_port = int(res.get("port") or res.get("public_port") or 0)
                local_ip = res.get("local_ip")
                local_port = int(res.get("local_port") or 12345)
                self.pending_connection_info = (public_ip, public_port, local_ip, local_port)
                self.current_signaling_host = host
                self.primary_signaling_socket = sock
                
            elif action == "error":
                print(f"[Signaling] Error on {host}: {res.get('message')}")
                self.pending_connection_info = "error"
                
            elif action == "relay_request":
                session_id = res.get("session_id")
                relay_host = res.get("relay_host") or host
                print(f"[Signaling] Nhận yêu cầu trung chuyển (RELAY) via {host}. Đang kết nối làm Host...")
                threading.Thread(target=self.start_relay_host, args=(session_id, relay_host), daemon=True).start()
                
            elif action == "online_status":
                target = res.get("target")
                online = res.get("online", False)
                self.after(0, lambda t=target, o=online: self._on_check_online_result(t, o))
                
        except Exception as e:
            print(f"[Signaling] Lỗi xử lý tin nhắn từ {host}: {e}")

    def start_relay_host(self, session_id, specific_host=None):
        try:
            print(f"[Relay] Host đang kết nối tới Relay Server cho session: {session_id}")
            raw_target = specific_host or getattr(self, "current_signaling_host", None) or (core.config.SIGNALING_SERVER_HOSTS[0] if core.config.SIGNALING_SERVER_HOSTS else "")
            host_to_connect, relay_port = core.config.parse_signaling_host_entry(raw_target, core.config.SIGNALING_SERVER_PORT)
            if host_to_connect == getattr(self, "current_signaling_host", None) and getattr(self, "current_signaling_port", None):
                relay_port = int(self.current_signaling_port)

            relay_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            relay_sock.settimeout(5.0)
            relay_sock.connect((host_to_connect, relay_port))
            relay_sock.settimeout(None)
            
            header = f"RELAY_HOST:{session_id}\n"
            relay_sock.sendall(header.encode('utf-8'))
            
            # Truyền hình ảnh qua kết nối Relay
            threading.Thread(target=self.handle_host_handshake, args=(relay_sock, (host_to_connect, relay_port)), daemon=True).start()
        except Exception as e:
            print(f"[Relay] Host kết nối Relay Server thất bại: {e}")

    def punch_hole_to_client(self, c_ip, c_port):
        # 0. Đợi Client thử kết nối mạng LAN trước (2.0 giây)
        # Việc này giúp giữ listener mở để Client có thể kết nối nội bộ.
        # Đồng thời đồng bộ thời gian đục lỗ (Simultaneous Open) với Client (Client timeout LAN là 2.0s)
        time.sleep(2.0)
        
        # 1. Tạm thời đóng server_socket để giải phóng port
        if self.server_socket:
            try:
                self.server_socket.close()
            except: pass
            
        success_sock = None
        
        # Spam outbound connections quickly for Simultaneous Open
        for _i in range(10):
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(('0.0.0.0', BOUND_PORT))
            except:
                pass
            sock.settimeout(0.5)
            try:
                sock.connect((c_ip, c_port))
                print("[HolePunch] Host successfully punched through to Client!")
                success_sock = sock
                break
            except Exception:
                force_close_socket(sock)
                time.sleep(0.1)
                
        if not success_sock:
            print("[HolePunch] Host gave up trying to punch hole.")
            
        # 2. Mở lại server_socket bất kể đục lỗ thành công hay thất bại
        try:
            try:
                if hasattr(socket, 'AF_INET6'):
                    self.server_socket = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
                    self.server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    if hasattr(socket, 'IPPROTO_IPV6') and hasattr(socket, 'IPV6_V6ONLY'):
                        try: self.server_socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
                        except: pass
                    self.server_socket.bind(("", BOUND_PORT))
                else:
                    raise Exception("No IPv6")
            except Exception:
                self.server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                self.server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                self.server_socket.bind(('0.0.0.0', BOUND_PORT))
            self.server_socket.listen(5)
            print(f"[Host] Đã phục hồi TCP server lắng nghe trên port {BOUND_PORT}")
        except Exception as e:
            print(f"[Host] Cảnh báo: Không thể phục hồi server_socket: {e}")
            
        # 3. Bắt tay kết nối nếu thành công
        if success_sock:
            # Khôi phục timeout về None (blocking) cho socket sau khi đục lỗ thành công
            success_sock.settimeout(None)
            threading.Thread(target=self.handle_host_handshake, args=(success_sock, (c_ip, c_port)), daemon=True).start()


    # TCP Server (Host) functions


    def click_connect(self):
        if self._is_host_only_app():
            return
        partner_id = self.partner_id_var.get().strip().replace(" ", "")
        partner_pass = self.partner_pass_var.get().strip()
        
        if not partner_id or len(partner_id) < 12:
            self.show_custom_error(_("Lỗi"), _("Vui lòng nhập mã ID đối tác hợp lệ (12 chữ số)!"))
            return
            
        if not partner_pass and hasattr(self, 'load_saved_computers'):
            try:
                saved = self.load_saved_computers()
                matched = next(
                    (
                        c for c in reversed(saved)
                        if ("".join(ch for ch in c.get('id', '') if ch.isdigit()) == partner_id or c.get('id', '').replace(' ', '') == partner_id)
                        and c.get('password')
                    ),
                    None,
                )
                if matched and matched.get('password'):
                    partner_pass = matched['password']
                    if hasattr(self, '_set_autofill_partner_pass'):
                        self._set_autofill_partner_pass(partner_pass)
                    else:
                        self.partner_pass_var.set(partner_pass)
            except Exception:
                pass

        if not partner_pass:
            self.show_custom_error(_("Lỗi"), _("Vui lòng nhập mật khẩu đối tác!"))
            return

        if partner_id == getattr(self, "my_id_clean", ""):
            self.show_custom_info(_("Thông báo"), _("Bạn không thể kết nối tới chính bạn :-)"))
            return

        # Dọn dẹp tiến trình viewer đã thoát
        self.active_viewers = [v for v in self.active_viewers if _is_process_alive(v.get("process"))]
        
        # Kiểm tra xem đã có cửa sổ nào đang kết nối tới partner_id này chưa
        for v in self.active_viewers:
            if v.get("partner_id") == partner_id:
                print(f"[Client] Already connected to {partner_id}. Sending blink signal.")
                import tempfile
                blink_file = os.path.join(tempfile.gettempdir(), f"antigravity_blink_{partner_id}.tmp")
                try:
                    with open(blink_file, "w") as f:
                        f.write("1")
                except Exception as write_err:
                    print(f"[Client] Failed to write blink signal: {write_err}")
                return

        # Tìm tên máy từ danh sách máy đã lưu
        computer_name = ""
        if hasattr(self, 'load_saved_computers'):
            try:
                saved_comps = self.load_saved_computers()
                for c in saved_comps:
                    if c.get("id", "").replace(" ", "") == partner_id:
                        computer_name = c.get("name", "")
                        break
            except Exception:
                pass
        if not computer_name:
            clean_digits = "".join(c for c in str(partner_id or "") if c.isdigit())
            disp_id = " ".join(clean_digits[i:i+3] for i in range(0, len(clean_digits), 3)) if (clean_digits and len(clean_digits) == len(str(partner_id).replace(" ", ""))) else partner_id
            computer_name = f"ID: {disp_id}"

        # Lưu biến UI force_relay
        self._current_force_relay = False
        if hasattr(self, 'force_relay_var'):
            self._current_force_relay = self.force_relay_var.get()

        # Mở ngay cửa sổ Pygame Viewer (1024x768, nền đen, chữ trắng)
        import multiprocessing as mp
        reconnect_queue = mp.Queue()
        cmd_queue = mp.Queue()
        p = mp.Process(
            target=run_client_viewer_loop,
            args=(None, 1024, 768, computer_name, False, partner_id, reconnect_queue, partner_pass, False, "", cmd_queue),
            daemon=True,
        )
        p.start()
        p._cmd_queue = cmd_queue

        self.active_viewers.append({
            "process": p,
            "computer_name": computer_name,
            "zalo_phone": "",
            "partner_id": partner_id
        })

        # Nút kết nối vẫn ở trạng thái NORMAL để có thể mở nhiều máy cùng lúc
        self.connect_btn.config(state=tk.NORMAL)

        def run_connect():
            try:
                self.connect_to_partner(
                    partner_id,
                    partner_pass,
                    reconnect_queue=reconnect_queue,
                    retry_count=0,
                    viewer_pid=p.pid,
                    reconnect_reason="",
                    computer_name_override=computer_name,
                    viewer_proc=p
                )
            except Exception as e:
                import traceback
                print(f"[Client] Background connect thread crashed: {e}")
                if reconnect_queue:
                    try: reconnect_queue.put(f"FAILED|{e}")
                    except: pass

        threading.Thread(target=run_connect, daemon=True).start()

    def connect_to_partner(self, partner_id, partner_pass, reconnect_queue=None, retry_count=0, viewer_pid=None, reconnect_reason="", computer_name_override="", viewer_proc=None):
        if self._is_host_only_app():
            return
        if partner_id == getattr(self, "my_id_clean", ""):
            self.after(0, lambda: self.show_custom_info(_("Thông báo"), _("Bạn không thể kết nối tới chính bạn :-)")))
            self.after(0, lambda: self.connect_btn.config(state=tk.NORMAL))
            _safe_queue_put(reconnect_queue, "FAILED|" + _("Bạn không thể kết nối tới chính bạn :-)"))
            return

        # Nếu được gọi trực tiếp mà chưa có reconnect_queue (fallback):
        if reconnect_queue is None:
            self.active_viewers = [v for v in self.active_viewers if _is_process_alive(v.get("process"))]
            for v in self.active_viewers:
                if v.get("partner_id") == partner_id:
                    print(f"[Client] Already connected to {partner_id}. Sending blink signal.")
                    import tempfile
                    blink_file = os.path.join(tempfile.gettempdir(), f"antigravity_blink_{partner_id}.tmp")
                    try:
                        with open(blink_file, "w") as f:
                            f.write("1")
                    except Exception:
                        pass
                    return

            computer_name = computer_name_override
            if not computer_name and hasattr(self, 'load_saved_computers'):
                try:
                    saved_comps = self.load_saved_computers()
                    for c in saved_comps:
                        if c.get("id", "").replace(" ", "") == partner_id:
                            computer_name = c.get("name", "")
                            break
                except Exception:
                    pass
            if not computer_name:
                clean_digits = "".join(c for c in str(partner_id or "") if c.isdigit())
                disp_id = " ".join(clean_digits[i:i+3] for i in range(0, len(clean_digits), 3)) if (clean_digits and len(clean_digits) == len(str(partner_id).replace(" ", ""))) else partner_id
                computer_name = f"ID: {disp_id}"

            import multiprocessing as mp
            reconnect_queue = mp.Queue()
            cmd_queue = mp.Queue()
            p = mp.Process(
                target=run_client_viewer_loop,
                args=(None, 1024, 768, computer_name, False, partner_id, reconnect_queue, partner_pass, False, "", cmd_queue),
                daemon=True,
            )
            p.start()
            p._cmd_queue = cmd_queue
            viewer_pid = p.pid
            viewer_proc = p
            computer_name_override = computer_name

            self.active_viewers.append({
                "process": p,
                "computer_name": computer_name,
                "zalo_phone": "",
                "partner_id": partner_id
            })

        if viewer_proc is not None:
            try:
                viewer_proc._active_connect_count = getattr(viewer_proc, "_active_connect_count", 0) + 1
            except Exception:
                pass

        try:
            def notify_status(msg):
                # Nếu đang ở chế độ reconnect hoặc chu kỳ retry, không gửi các trạng thái chi tiết nội bộ
                # vào reconnect_queue (để tránh đè mất dòng chữ "Đang thử kết nối lại (lần {x}/10)...")
                is_retry_status = ("Đang thử kết nối lại" in msg or _("Đang thử kết nối lại") in msg or "lần " in msg)
                if is_reconnect or retry_count > 0:
                    if is_retry_status:
                        _safe_queue_put(reconnect_queue, f"STATUS|{msg}")
                    return

                _safe_queue_put(reconnect_queue, f"STATUS|{msg}")

            def is_cancelled():
                if viewer_proc is None:
                    return False
                if getattr(viewer_proc, "_cancelled", False) or not _is_process_alive(viewer_proc):
                    print(f"[Client] Viewer process closed by user, cancelling connect to {partner_id}")
                    return True
                return False

            def sleep_or_cancel(seconds):
                deadline = time.monotonic() + seconds
                while time.monotonic() < deadline:
                    if is_cancelled():
                        return True
                    time.sleep(min(0.25, max(0.01, deadline - time.monotonic())))
                return is_cancelled()

            while True:
                sock = None
                connected = False
                handshake_done = False
                cached_res_payload = None
                conn_mode_info = None
                force_relay = getattr(self, '_current_force_relay', False)
                specific_host = getattr(self, 'current_signaling_host', None)

                is_reconnect = bool(reconnect_reason or retry_count > 0)
                current_attempt = min(10, retry_count + 1)
                retry_banner = _("Đang thử kết nối lại (lần {x}/10)...").format(x=current_attempt)
                if is_reconnect:
                    notify_status(retry_banner)

                # ====== BƯỚC 0: Thử kết nối lại siêu tốc bằng thông số phiên gần nhất (Fast-Path Reconnect) ======
                # Nếu trước đó đã kết nối thành công (LAN / Direct WAN / Relay), ưu tiên thử ngay thông số cũ
                # để bỏ qua thời gian quét mạng và đục lỗ không cần thiết.
                p_key = str(partner_id).replace(" ", "")
                cached_conn = getattr(self, 'last_connected_peers', {}).get(p_key)
                if is_reconnect and cached_conn and retry_count < 5 and not is_cancelled():
                    c_mode = cached_conn.get("mode")
                    if c_mode == "lan" and not force_relay:
                        c_ip = cached_conn.get("ip")
                        c_port = cached_conn.get("port", 12345)
                        ports_to_try = [c_port]
                        for p_port in [12345, 12346, 12347, 12348]:
                            if p_port not in ports_to_try:
                                ports_to_try.append(p_port)
                        print(f"[FastReconnect] Ưu tiên thử kết nối nhanh LAN gần nhất: {c_ip}:{ports_to_try}")
                        for p_port in ports_to_try:
                            if connected or is_cancelled(): break
                            try:
                                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                                s.settimeout(1.0)
                                s.connect((c_ip, p_port))
                                s.settimeout(2.0)
                                socket_passwords[s] = partner_pass
                                import platform
                                hs_data = json.dumps({"password": partner_pass, "client_id": self.my_id_clean, "computer_name": platform.node()}).encode('utf-8')
                                send_msg(s, hs_data, partner_pass)
                                tmp_res_msg = recv_msg(s, [partner_pass, APP_KEY])
                                if tmp_res_msg:
                                    tmp_res = json.loads(tmp_res_msg.decode('utf-8'))
                                    if tmp_res.get("status") in ("ok", "error"):
                                        s.settimeout(None)
                                        sock = s
                                        connected = True
                                        handshake_done = True
                                        cached_res_payload = tmp_res
                                        conn_mode_info = {"mode": "lan", "ip": c_ip, "port": p_port}
                                        print(f"[FastReconnect] Thành công kết nối lại LAN trực tiếp: {c_ip}:{p_port}")
                                        break
                                if not connected:
                                    force_close_socket(s)
                            except Exception:
                                try: s.close()
                                except: pass

                    elif c_mode == "direct" and not force_relay:
                        c_ip = cached_conn.get("ip")
                        c_port = cached_conn.get("port")
                        if c_ip and c_port:
                            print(f"[FastReconnect] Ưu tiên thử kết nối nhanh Direct WAN gần nhất: {c_ip}:{c_port}")
                            try:
                                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                                s.settimeout(1.5)
                                s.connect((c_ip, c_port))
                                s.settimeout(None)
                                sock = s
                                connected = True
                                conn_mode_info = {"mode": "direct", "ip": c_ip, "port": c_port}
                                print(f"[FastReconnect] Thành công kết nối lại Direct WAN: {c_ip}:{c_port}")
                            except Exception:
                                force_close_socket(s)

                    elif c_mode == "relay":
                        r_host = cached_conn.get("relay_host") or specific_host or (core.config.SIGNALING_SERVER_HOSTS[0] if core.config.SIGNALING_SERVER_HOSTS else None)
                        if r_host:
                            print(f"[FastReconnect] Phiên trước dùng Relay -> Nhảy thẳng tới kết nối Relay ({r_host})...")
                            try:
                                relay_session_id = f"relay_{self.my_id_clean}_{partner_id}"
                                relay_req = json.dumps({
                                    "action": "relay_request",
                                    "target": partner_id,
                                    "session_id": relay_session_id,
                                    "relay_host": r_host
                                }) + '\n'
                                with self.signaling_lock:
                                    if getattr(self, 'primary_signaling_socket', None):
                                        send_msg(self.primary_signaling_socket, relay_req.encode('utf-8'), APP_KEY)
                                    else:
                                        raise Exception("Chưa kết nối tới Signaling Server!")

                                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                                s.settimeout(4.0)
                                r_name, r_port = core.config.parse_signaling_host_entry(r_host, core.config.SIGNALING_SERVER_PORT)
                                if r_name == getattr(self, "current_signaling_host", None) and getattr(self, "current_signaling_port", None):
                                    r_port = int(self.current_signaling_port)
                                s.connect((r_name, r_port))
                                s.settimeout(None)
                                header = f"RELAY_CLIENT:{relay_session_id}\n"
                                s.sendall(header.encode('utf-8'))
                                time.sleep(1.0)
                                sock = s
                                connected = True
                                conn_mode_info = {"mode": "relay", "relay_host": r_host}
                                print(f"[FastReconnect] Thành công kết nối lại qua Relay: {r_host}")
                            except Exception as e:
                                print(f"[FastReconnect] Thử Relay nhanh thất bại ({e}), tiếp tục quy trình dò tìm đầy đủ...")
                                connected = False

                # ====== BƯỚC 1: Quét mạng LAN để tìm ID ======
                lan_target = None
                if not connected and not force_relay and hasattr(self, 'lan_peers'):
                    scan_rounds = 1 if is_reconnect else 5
                    for attempt in range(scan_rounds):
                        if is_cancelled(): return
                        if is_reconnect:
                            notify_status(retry_banner)
                        else:
                            notify_status(_("Đang tìm máy trong mạng LAN (lần {n}/5)...").format(n=attempt + 1))
                        current_time = time.time()
                        with self.lan_peers_lock:
                            if partner_id in self.lan_peers:
                                p_peer = self.lan_peers[partner_id]
                                is_vpn = bool(p_peer.get("network_type"))
                                max_age = 180 if is_vpn else 15
                                if current_time - get_last_seen_epoch(p_peer.get("last_seen", 0)) < max_age:
                                    lan_target = p_peer
                        if lan_target:
                            print(f"[LAN Discovery] Tìm thấy đối tác {partner_id} trong mạng LAN/VPN!")
                            break
                        time.sleep(0.3 if is_reconnect else 0.5)

                if not connected and lan_target:
                    if is_cancelled(): return
                    if not is_reconnect and retry_count == 0:
                        notify_status(_("Đang thử kết nối LAN trực tiếp..."))
                    local_ip = lan_target.get("local_ip", "")
                    local_port = lan_target.get("port", 12345)
                    ips_to_try = []
                    src_ip = str(lan_target.get("source_ip") or "").strip()
                    if src_ip and not src_ip.startswith("127."):
                        ips_to_try.append(src_ip)
                    for ip_part in local_ip.split(','):
                        ip_c = ip_part.strip()
                        if ip_c and not ip_c.startswith("127.") and ip_c not in ips_to_try:
                            ips_to_try.append(ip_c)
                    ports_to_try = [local_port]
                    for p_port in [12345, 12346, 12347, 12348]:
                        if p_port not in ports_to_try:
                            ports_to_try.append(p_port)
                    
                    for try_ip in ips_to_try:
                        if connected or is_cancelled(): break
                        for p_port in ports_to_try:
                            if connected or is_cancelled(): break
                            s = None
                            try:
                                s, _route_desc = connect_tcp_any_route(try_ip, p_port, timeout=1.5)
                                if not s:
                                    continue
                                s.settimeout(2.5)
                                # Handshake
                                socket_passwords[s] = partner_pass
                                import platform
                                hs_data = json.dumps({"password": partner_pass, "client_id": self.my_id_clean, "computer_name": platform.node()}).encode('utf-8')
                                send_msg(s, hs_data, partner_pass)
                                tmp_res_msg = recv_msg(s, [partner_pass, APP_KEY])
                                if tmp_res_msg:
                                    tmp_res = json.loads(tmp_res_msg.decode('utf-8'))
                                    if tmp_res.get("status") in ("ok", "error"):
                                        s.settimeout(None)
                                        sock = s
                                        connected = True
                                        handshake_done = True
                                        cached_res_payload = tmp_res
                                        conn_mode_info = {"mode": "lan", "ip": try_ip, "port": p_port}
                                        print(f"[Client] Connected & Handshaked via LAN Direct ({_route_desc}): {try_ip}:{p_port}")
                                        break
                                if not connected:
                                    force_close_socket(s)
                            except Exception:
                                try: s.close()
                                except: pass

                # ====== BƯỚC 2: Hỏi Signaling Server (nếu LAN thất bại hoặc không tìm thấy) ======
                public_ip, port = None, None
                specific_host = getattr(self, 'current_signaling_host', None)
                
                if not connected:
                    if is_cancelled(): return
                    if not hasattr(self, 'signaling_sockets') or not self.signaling_sockets:
                        notify_status(_("Chưa kết nối Máy chủ Tín hiệu!"))
                        _safe_queue_put(reconnect_queue, "FAILED|" + _("Chưa kết nối đến Máy chủ Tín hiệu. Vui lòng kiểm tra lại mạng."))
                        self.after(0, lambda: self.connect_btn.config(state=tk.NORMAL))
                        return

                    sockets_to_try = []
                    with self.signaling_lock:
                        if getattr(self, 'primary_signaling_socket', None):
                            sockets_to_try.append(self.primary_signaling_socket)
                        for s in getattr(self, 'signaling_sockets', {}).values():
                            if s not in sockets_to_try:
                                sockets_to_try.append(s)
                                
                    if not is_reconnect:
                        notify_status(_("Đang tìm địa chỉ đối tác trên server danh bạ..."))
                    
                    from utils.hwid import signaling_lookup_ids
                    signaling_success = False
                    lookup_ids = signaling_lookup_ids(partner_id)
                    for target_id in lookup_ids:
                        if is_cancelled(): return
                        req = json.dumps({
                            "action": "connect_request",
                            "target": target_id,
                            "port": BOUND_PORT,
                            "local_ip": getattr(self, 'local_ip', "127.0.0.1"),
                            "local_port": BOUND_PORT
                        }) + '\n'
                        wait_timeout = (2.5 if is_reconnect else 6.0) if target_id == lookup_ids[0] else 1.5
                        for s in sockets_to_try:
                            self.pending_connection_info = None
                            try:
                                with self.signaling_lock:
                                    send_msg(s, req.encode('utf-8'), APP_KEY)
                            except Exception:
                                continue
                                
                            remain = wait_timeout
                            while remain > 0 and self.pending_connection_info is None:
                                if is_cancelled(): return
                                time.sleep(0.2)
                                remain -= 0.2
                                
                            if self.pending_connection_info and self.pending_connection_info != "error":
                                signaling_success = True
                                break
                        if signaling_success:
                            break
                            
                    if not signaling_success:
                        if reconnect_queue and retry_count + 1 < 10:
                            if is_cancelled():
                                return
                            next_attempt = retry_count + 2
                            notify_status(_("Đang thử kết nối lại (lần {x}/10)...").format(x=next_attempt))
                            if sleep_or_cancel(4.0):
                                return
                            retry_count += 1
                            reconnect_reason = reconnect_reason or "drop"
                            continue
                        notify_status(_("Không thể tìm thấy hoặc đối tác đang Offline."))
                        _safe_queue_put(reconnect_queue, "FAILED|" + _("Không thể tìm thấy hoặc đối tác đang Offline."))
                        self.after(0, lambda: self.connect_btn.config(state=tk.NORMAL))
                        return
                        
                    if len(self.pending_connection_info) >= 4:
                        public_ip, port_str, _dummy1, _dummy2 = self.pending_connection_info[:4]
                    else:
                        public_ip, port_str, _dummy1 = self.pending_connection_info
                        
                    port = int(port_str) if port_str else 0

                # ====== BƯỚC 3: Đục lỗ Tường lửa (TCP Hole Punching) 10 lần ======
                if not connected and not force_relay and public_ip and port:
                    if is_cancelled(): return
                    skip_hole_punch = False
                    if hasattr(self, 'current_ip') and self.current_ip == public_ip:
                        print("[Client] Skipping Hole Punching because both peers share the same Public IP (same router).")
                        skip_hole_punch = True
                    
                    if not skip_hole_punch:
                        notify_status(_("Đang đục lỗ Tường lửa tới {ip}:{port}...").format(ip=public_ip, port=port))
                        
                        if getattr(self, 'server_socket', None):
                            try: self.server_socket.close()
                            except: pass
                        
                        for attempt in range(10):
                            if is_cancelled():
                                break
                            notify_status(_("Đang đục lỗ Tường lửa lần {n}/10...").format(n=attempt + 1))
                            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                            try: s.bind(('0.0.0.0', BOUND_PORT))
                            except: pass
                            s.settimeout(0.5)
                            try:
                                s.connect((public_ip, port))
                                s.settimeout(None)
                                connected = True
                                sock = s
                                conn_mode_info = {"mode": "direct", "ip": public_ip, "port": port}
                                print(f"[Client] Hole punch successful!")
                                break
                            except Exception:
                                force_close_socket(s)
                                time.sleep(0.1)
                                
                        # Phục hồi server_socket
                        try:
                            try:
                                if hasattr(socket, 'AF_INET6'):
                                    self.server_socket = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
                                    self.server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                                    if hasattr(socket, 'IPPROTO_IPV6') and hasattr(socket, 'IPV6_V6ONLY'):
                                        try: self.server_socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
                                        except: pass
                                    self.server_socket.bind(("", BOUND_PORT))
                                else:
                                    raise Exception("No IPv6")
                            except Exception:
                                self.server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                                self.server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                                self.server_socket.bind(('0.0.0.0', BOUND_PORT))
                            self.server_socket.listen(5)
                        except Exception:
                            pass

                # ====== BƯỚC 4: Server Trung Chuyển (Relay) Fallback ======
                if not connected:
                    if is_cancelled(): return
                    display_host = specific_host or 'Relay'
                    notify_status(_("Đục lỗ thất bại. Đang thử kết nối qua Server Trung Chuyển ({host})...").format(host=display_host))
                    try:
                        relay_session_id = f"relay_{self.my_id_clean}_{partner_id}"
                        relay_req = json.dumps({
                            "action": "relay_request",
                            "target": partner_id,
                            "session_id": relay_session_id,
                            "relay_host": specific_host
                        }) + '\n'
                        with self.signaling_lock:
                            if getattr(self, 'primary_signaling_socket', None):
                                send_msg(self.primary_signaling_socket, relay_req.encode('utf-8'), APP_KEY)
                            else:
                                raise Exception("Chưa kết nối tới Signaling Server!")
                        
                        raw_relay_target = specific_host if specific_host else (core.config.SIGNALING_SERVER_HOSTS[0] if core.config.SIGNALING_SERVER_HOSTS else "")
                        host_to_connect, relay_port = core.config.parse_signaling_host_entry(raw_relay_target, core.config.SIGNALING_SERVER_PORT)
                        if host_to_connect == getattr(self, "current_signaling_host", None) and getattr(self, "current_signaling_port", None):
                            relay_port = int(self.current_signaling_port)
                        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                        s.settimeout(5.0)
                        s.connect((host_to_connect, relay_port))
                        s.settimeout(None)
                        header = f"RELAY_CLIENT:{relay_session_id}\n"
                        s.sendall(header.encode('utf-8'))
                        
                        time.sleep(1.5)
                        sock = s
                        connected = True
                        conn_mode_info = {"mode": "relay", "relay_host": host_to_connect}
                        notify_status(_("Đã kết nối qua Relay Server! Đang bắt tay..."))
                    except Exception:
                        connected = False

                if not connected:
                    if reconnect_queue and retry_count + 1 < 10:
                        if is_cancelled():
                            return
                        next_attempt = retry_count + 2
                        notify_status(_("Đang thử kết nối lại (lần {x}/10)...").format(x=next_attempt))
                        if sleep_or_cancel(4.0):
                            return
                        retry_count += 1
                        reconnect_reason = reconnect_reason or "drop"
                        continue
                    notify_status(_("Không thể kết nối (LAN, Đục lỗ, Relay đều thất bại)."))
                    _safe_queue_put(reconnect_queue, "FAILED|" + _("Không thể kết nối (LAN, Đục lỗ, Relay đều thất bại)."))
                    self.after(0, lambda: self.connect_btn.config(state=tk.NORMAL))
                    if sock: force_close_socket(sock)
                    return

                # ======================================================================
                # Hoàn tất kết nối và handshake
                # ======================================================================
                try:
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                except Exception as e:
                    print(f"[TCP_NODELAY] Lỗi thiết lập TCP_NODELAY trên Client: {e}")
                if is_lan_socket(sock):
                    tune_socket_for_lan_bulk(sock)
                sock.settimeout(15.0)
                    
                try:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                    if sys.platform == "win32":
                        ka = (1, 10000, 2000) if is_lan_socket(sock) else (1, 1000, 1000)
                        sio_keepalive = getattr(socket, "SIO_KEEPALIVE_VALS", 0x98000004)
                        sock.ioctl(sio_keepalive, ka)
                except Exception as e:
                    print(f"[KeepAlive] Lỗi cấu hình Keep-Alive trên Client: {e}")

                handshake_error = None
                try:
                    if not handshake_done:
                        if is_cancelled():
                            force_close_socket(sock)
                            return
                        notify_status(_("Đang bắt tay xác thực với đối tác..."))
                        socket_passwords[sock] = partner_pass
                        import platform
                        handshake = json.dumps({
                            "password": partner_pass,
                            "client_id": self.my_id_clean,
                            "computer_name": platform.node()
                        }).encode('utf-8')
                        send_msg(sock, handshake, partner_pass)
                        
                        res_msg = recv_msg(sock, [partner_pass, APP_KEY])
                        if not res_msg:
                            notify_status(_("Đối tác ngắt kết nối đột ngột!"))
                            _safe_queue_put(reconnect_queue, "FAILED|" + _("Đối tác ngắt kết nối đột ngột!"))
                            self.after(0, lambda: self.connect_btn.config(state=tk.NORMAL))
                            force_close_socket(sock)
                            return
                            
                        res = json.loads(res_msg.decode('utf-8'))
                    else:
                        res = cached_res_payload
                        
                    if res.get("status") == "ok":
                        if not hasattr(self, 'last_connected_peers'):
                            self.last_connected_peers = {}
                        p_key = str(partner_id).replace(" ", "")
                        if 'conn_mode_info' in locals() and conn_mode_info:
                            self.last_connected_peers[p_key] = conn_mode_info
                            print(f"[Client] Đã lưu thông số kết nối gần nhất cho {p_key}: {conn_mode_info}")

                        host_w = res.get("width")
                        host_h = res.get("height")
                        computer_name = res.get("computer_name", "")
                        
                        if computer_name_override:
                            original_name = computer_name
                            computer_name = f"{computer_name_override} | {original_name}" if original_name else computer_name_override
                        elif hasattr(self, 'load_saved_computers'):
                            try:
                                saved_comps = self.load_saved_computers()
                                for c in saved_comps:
                                    if c.get("id", "").replace(" ", "") == partner_id:
                                        if c.get("name"):
                                            original_name = computer_name
                                            computer_name = f"{c.get('name')} | {original_name}" if original_name else c.get("name")
                                        break
                            except Exception:
                                pass
                                
                        zalo_phone = res.get("zalo_phone", "")
                        os_release = res.get("os_release", "")
                        is_domain = res.get("is_domain", False)
                        is_android = _handshake_is_android(res)
                        if is_android and not os_release:
                            os_release = "android"
                        
                        host_macs = str(res.get("macs") or "").strip()
                        if host_macs:
                            self.sync_received_host_mac(partner_id, computer_name, host_macs)

                        probe_status_cb = None if (is_reconnect or retry_count > 0) else notify_status
                        if is_android:
                            net_class, avg_ping, bandwidth = client_android_speed_test(sock, partner_pass, probe_status_cb)
                        else:
                            net_class, avg_ping, bandwidth = client_quick_link_probe(sock, partner_pass, probe_status_cb)
                        if net_class == "high":
                            net_class_viet = _("Tốt (High-speed)")
                        elif net_class == "low":
                            net_class_viet = _("Yếu (Low-speed)")
                        else:
                            net_class_viet = _("Trung bình (Medium)")
                        status_text = _("Đo tốc độ: Ping {ping:.1f}ms, Băng thông {bw:.2f} Mbps. Chất lượng: {quality}.").format(ping=avg_ping, bw=bandwidth, quality=net_class_viet)
                        print(f"[Client] {status_text}")
                        if not is_reconnect and retry_count == 0:
                            notify_status(status_text)
                        
                        conn_mode = "lan" if is_lan_socket(sock) else (conn_mode_info.get("mode", "direct") if conn_mode_info else "direct")
                        net_info = {
                            "ping": round(float(avg_ping), 1),
                            "latency": round(float(avg_ping), 1),
                            "bandwidth": round(float(bandwidth), 2),
                            "avg_speed": round(float(bandwidth), 2),
                            "net_class": net_class,
                            "mode": conn_mode
                        }
                        if reconnect_queue:
                            _safe_queue_put(reconnect_queue, f"NET_INFO|{json.dumps(net_info)}")
                        try:
                            sock.settimeout(None)
                            sock.setblocking(True)
                        except Exception:
                            pass
                            
                        if not is_reconnect and retry_count == 0:
                            notify_status(_("Kết nối thành công! Đang chuyển sang màn hình Host..."))
                        if reconnect_queue:
                            try:
                                if viewer_pid and sys.platform == "win32":
                                    sock_data = sock.share(viewer_pid)
                                    reconnect_queue.put(("CONNECTED", ("SHARED_SOCK", sock_data), host_w, host_h, is_domain, is_android, os_release, zalo_phone, computer_name, res.get("monitor_count"), res.get("monitors"), net_info))
                                    
                                    def delayed_reconnect_close():
                                        try:
                                            import psutil
                                            ps_proc = psutil.Process(viewer_pid)
                                            ps_proc.wait()
                                        except:
                                            import time
                                            time.sleep(10.0)
                                        socket_passwords.pop(sock, None)
                                        try: sock.close()
                                        except: pass
                                    threading.Thread(target=delayed_reconnect_close, daemon=True).start()
                                    
                                else:
                                    reconnect_queue.put(("CONNECTED", sock, host_w, host_h, is_domain, is_android, os_release, zalo_phone, computer_name, res.get("monitor_count"), res.get("monitors"), net_info))
                            except Exception as e:
                                print(f"Failed to put socket in reconnect queue: {e}")
                                _safe_queue_put(reconnect_queue, "FAILED|" + str(e))
                                force_close_socket(sock)
                                socket_passwords.pop(sock, None)
                                return
                        else:
                            self.after(0, self.launch_pygame_viewer, sock, host_w, host_h, computer_name, zalo_phone, is_domain, partner_id, partner_pass, is_android, os_release, res.get("monitor_count"), res.get("monitors"))

                        # Cập nhật trạng thái App chính
                        self.after(0, lambda: self.update_status(_("Đã kết nối"), is_success=True))
                        self.after(0, lambda: self.connect_btn.config(state=tk.NORMAL))

                        # Kích hoạt giám sát reconnect cho phiên làm việc
                        if viewer_proc and partner_id and partner_pass and not getattr(viewer_proc, '_monitor_started', False):
                            self._start_viewer_reconnect_monitor(
                                viewer_proc, partner_id, partner_pass, reconnect_queue,
                                getattr(viewer_proc, '_cmd_queue', None),
                                computer_name=computer_name,
                                reconnect_name_override=computer_name,
                            )
                        return

                    else:
                        msg = res.get("message", _("Sai mật khẩu!"))
                        notify_status(_("Bị từ chối kết nối: ") + msg)
                        _safe_queue_put(reconnect_queue, "FAILED|" + _("Kết nối bị từ chối:\n{msg}").format(msg=msg))
                        self.after(0, lambda: self.connect_btn.config(state=tk.NORMAL))
                        force_close_socket(sock)
                        socket_passwords.pop(sock, None)
                        return
                except Exception as e:
                    handshake_error = e

                # Xử lý retry ngoài khối except để tránh lồng stack frame & chained exceptions
                if handshake_error is not None:
                    if sock:
                        force_close_socket(sock)
                        socket_passwords.pop(sock, None)
                        sock = None
                    if reconnect_queue and retry_count + 1 < 10:
                        if is_cancelled():
                            return
                        next_attempt = retry_count + 2
                        notify_status(_("Đang thử kết nối lại (lần {x}/10)...").format(x=next_attempt))
                        if sleep_or_cancel(4.0):
                            return
                        retry_count += 1
                        reconnect_reason = reconnect_reason or "drop"
                        continue

                    err_str = str(handshake_error)
                    if "10054" in err_str:
                        err_str = "Kết nối bị ngắt đột ngột bởi máy đích hoặc Relay Server (WinError 10054)."
                    notify_status(_("Lỗi xác thực handshake:\n{err}").format(err=err_str))
                    _safe_queue_put(reconnect_queue, "FAILED|" + _("Lỗi xác thực handshake:\n{err}").format(err=err_str))
                    self.after(0, lambda: self.connect_btn.config(state=tk.NORMAL))
                    return
        finally:
            if viewer_proc is not None:
                try:
                    viewer_proc._active_connect_count = max(0, getattr(viewer_proc, "_active_connect_count", 1) - 1)
                    if getattr(viewer_proc, "_monitor_done", False):
                        _safe_close_process_handle(viewer_proc)
                except Exception:
                    pass

    def _start_viewer_reconnect_monitor(self, process, partner_id, partner_pass, req_queue, cmd_q=None, computer_name="", reconnect_name_override=""):
        """Khởi động luồng nền giám sát RECONNECT_REQUEST / CANCEL_CONNECT và dọn dẹp phiên Viewer."""
        if process is None or getattr(process, "_monitor_started", False):
            return
        process._monitor_started = True
        try:
            proc_pid = process.pid
        except Exception:
            proc_pid = None

        def monitor_reconnect():
            print(f"[Client Monitor] Started reconnect monitor for {partner_id}...")
            while _is_process_alive(process) and not getattr(process, "_cancelled", False):
                try:
                    msg = None
                    if cmd_q:
                        try:
                            msg = cmd_q.get(timeout=0.3)
                        except Exception:
                            pass
                    if not msg and req_queue:
                        try:
                            raw_msg = req_queue.get_nowait()
                            if isinstance(raw_msg, str) and (raw_msg.startswith("RECONNECT_REQUEST") or raw_msg == "CANCEL_CONNECT"):
                                msg = raw_msg
                            else:
                                _safe_queue_put(req_queue, raw_msg)
                                time.sleep(0.1)
                        except Exception:
                            pass
                    if not msg:
                        continue

                    if isinstance(msg, str) and msg.startswith("RECONNECT_REQUEST"):
                        reason = "login" if "|LOGIN" in msg else "drop"
                        print(f"[Client Monitor] Pygame requested reconnect for {partner_id}... reason={reason}")
                        if reason != "login":
                            self.after(0, lambda: self.update_status(_("Đang tự động kết nối lại...")))
                        threading.Thread(
                            target=self.connect_to_partner,
                            args=(partner_id, partner_pass, req_queue, 0, proc_pid, reason, reconnect_name_override, process),
                            daemon=True,
                        ).start()
                    elif msg == "CANCEL_CONNECT":
                        print(f"[Client Monitor] Reconnect monitor cancelled for {partner_id}")
                        try:
                            process._cancelled = True
                        except Exception:
                            pass
                        break
                except Exception:
                    pass

            exit_code = None
            try:
                exit_code = process.exitcode
            except Exception:
                pass
            print(f"[Client Monitor] Pygame viewer process exited with code: {exit_code}")
            if exit_code not in (0, 99, None):
                try:
                    from utils.logger import log_system_crash, read_log_tail
                    log_system_crash(
                        title=f"Cửa sổ điều khiển (Viewer) thoát bất thường (PID {proc_pid}, Đối tác: {partner_id})",
                        role="ClientMonitor -> Viewer",
                        pid=proc_pid,
                        exit_code=exit_code,
                        details={"Partner ID": partner_id, "Computer Name": computer_name},
                        extra_logs={
                            "viewer.log": read_log_tail("viewer.log", max_lines=15),
                            "native_fault.log": read_log_tail("native_fault.log", max_lines=15),
                            "client_crash.log": read_log_tail("client_crash.log", max_lines=15),
                        },
                    )
                except Exception:
                    pass
            try:
                process._cancelled = True
                process._monitor_done = True
            except Exception:
                pass
            self._cleanup_viewer_session(process, reconnect_queue=req_queue, cmd_queue=cmd_q)
            alive_viewers = [v for v in getattr(self, "active_viewers", []) if _is_process_alive(v.get("process"))]
            if not alive_viewers:
                self.after(0, lambda: self.update_status(_("Sẵn sàng kết nối")))

        threading.Thread(target=monitor_reconnect, daemon=True).start()

    def _cleanup_viewer_session(self, proc=None, sock=None, reconnect_queue=None, cmd_queue=None):
        """Giải phóng triệt để Pipe/Queue, Handle tiến trình con, socket_passwords và danh sách active_viewers sau khi đóng Viewer."""
        if sock is not None:
            socket_passwords.pop(sock, None)
            try:
                sock.close()
            except Exception:
                pass
        for q in (reconnect_queue, cmd_queue, getattr(proc, "_cmd_queue", None)):
            if q is not None:
                try:
                    q.close()
                except Exception:
                    pass
                try:
                    q.cancel_join_thread()
                except Exception:
                    pass
        try:
            kept = []
            dead_procs = []
            for v in list(getattr(self, "active_viewers", [])):
                vp = v.get("process")
                if vp is None or vp is proc:
                    continue
                if _is_process_alive(vp):
                    kept.append(v)
                else:
                    dead_procs.append(vp)
            self.active_viewers = kept
            for dp in dead_procs:
                _safe_close_process_handle(dp)
        except Exception:
            pass
        if proc is not None:
            try:
                proc._cancelled = True
                proc._cmd_queue = None
            except Exception:
                pass
            _safe_close_process_handle(proc)

    def launch_pygame_viewer(self, sock, host_w, host_h, computer_name="", zalo_phone="", is_domain=False, partner_id="", partner_pass="", is_android=False, os_release="", monitor_count=None, monitors=None, net_info=None):
        if self._is_host_only_app() or run_client_viewer_loop is None:
            socket_passwords.pop(sock, None)
            try:
                sock.close()
            except Exception:
                pass
            return
        try:
            import multiprocessing as mp
            reconnect_queue = mp.Queue()
            cmd_queue = mp.Queue()
            p = mp.Process(
                target=run_client_viewer_loop,
                args=(sock, host_w, host_h, computer_name, is_domain, partner_id, reconnect_queue, partner_pass, is_android, os_release, cmd_queue, monitor_count, monitors, net_info),
                daemon=True,
            )
            p.start()
            p._cmd_queue = cmd_queue
            
            # Track active viewer (dọn sẵn các tiến trình cũ đã kết thúc)
            self._cleanup_viewer_session()
            self.active_viewers.append({
                "process": p,
                "computer_name": computer_name,
                "zalo_phone": zalo_phone,
                "partner_id": partner_id
            })
            
            # Parent giữ socket đến khi viewer thoát — không close sớm (Win7 sẽ RST).
            has_monitor = bool(partner_id and partner_pass and not getattr(p, '_monitor_started', False))
            def wait_and_close():
                try:
                    p.join()
                except:
                    pass
                socket_passwords.pop(sock, None)
                try:
                    sock.close()
                except:
                    pass
                if not has_monitor:
                    self._cleanup_viewer_session(p, reconnect_queue=reconnect_queue, cmd_queue=cmd_queue)
            threading.Thread(target=wait_and_close, daemon=True).start()
            
            if has_monitor:
                self._start_viewer_reconnect_monitor(
                    p, partner_id, partner_pass, reconnect_queue,
                    getattr(p, '_cmd_queue', None),
                    computer_name=computer_name,
                    reconnect_name_override="",
                )
            
            self.connect_btn.config(state=tk.NORMAL)
            self.update_status(_("Đã mở một cửa sổ điều khiển mới (Sẵn sàng kết nối)"))
            print(f"[Client] Đã mở tiến trình điều khiển cho {computer_name or 'đối tác'}")
            
        except Exception as e:
            print(f"[Client] Lỗi khởi chạy tiến trình điều khiển: {e}")
            self.connect_btn.config(state=tk.NORMAL)
            try: force_close_socket(sock)
            except: pass
            
