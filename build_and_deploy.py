import os
import sys
import subprocess
import shutil
import time
import struct

workspace_dir = os.path.dirname(os.path.abspath(__file__))
target_dir = r"C:\Program Files (x86)\Easy Remote Desktop"
log_path = os.path.join(workspace_dir, "build_deploy.log")

RUST_DEV_DIR = os.path.join(workspace_dir, "rust.dev")
RUST_DLL_X86 = "erd_rs_x86.dll"   # 32-bit
RUST_DLL_X64 = "erd_rs_x64.dll"   # 64-bit


def log(msg):
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    log_line = f"[{timestamp}] {msg}\n"
    try:
        print(log_line, end="")
    except UnicodeEncodeError:
        print(log_line.encode("ascii", "replace").decode("ascii"), end="")
    try:
        with open(log_path, "a", encoding="utf-8-sig") as f:
            f.write(log_line)
    except Exception as e:
        print(f"Failed to write log: {e}")


def run_cmd(cmd, cwd=workspace_dir):
    log(f"Running command: {cmd}")
    p = subprocess.Popen(cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, cwd=cwd)
    output_lines = []
    while True:
        line = p.stdout.readline()
        if not line:
            break
        output_lines.append(line)
        # log in real time
        print(line, end="")
        try:
            with open(log_path, "a", encoding="utf-8-sig") as f:
                f.write(line)
        except:
            pass
    p.wait()
    if p.returncode != 0:
        log(f"Command failed with exit code {p.returncode}")
        return False
    return True


def build_rust_dll():
    """Build erd_rs.dll từ rust.dev/ cho cả 2 kiến trúc (i686 Win32 + x86_64 Win64)."""
    if not os.path.isdir(RUST_DEV_DIR):
        log("Thư mục rust.dev không tồn tại, bỏ qua build Rust DLL.")
        return False

    # Kiểm tra cargo có sẵn không
    if not run_cmd("cargo --version", cwd=RUST_DEV_DIR):
        log("Cargo không tìm thấy trong PATH, bỏ qua build Rust DLL.")
        return False

    targets = ["i686-pc-windows-msvc", "x86_64-pc-windows-msvc"]
    ok = True
    for target in targets:
        log(f"=== Build Rust DLL ({target}) ===")
        cmd = f'cargo build --release --target {target}'
        if not run_cmd(cmd, cwd=RUST_DEV_DIR):
            log(f"CẢNH BÁO: Build Rust DLL cho {target} thất bại.")
            ok = False
        else:
            dll_path = os.path.join(RUST_DEV_DIR, "target", target, "release", "erd_rs.dll")
            if os.path.exists(dll_path):
                size = os.path.getsize(dll_path)
                dll_name = _rust_dll_name_for_target(target)
                log(f"Đã build {dll_name} ({target}): {size / 1024:.1f} KB")
            else:
                log(f"CẢNH BÁO: Không tìm thấy file đầu ra {dll_path}")
                ok = False
    return ok


def _rust_dll_src_for_target(target):
    # Cargo sinh ra file erd_rs.dll trong mỗi thư mục target/release/ (không đổi tên theo arch).
    return os.path.join(RUST_DEV_DIR, "target", target, "release", "erd_rs.dll")


def _rust_dll_name_for_target(target):
    # Tên DLL muốn đặt trong app.dist sau khi copy.
    return RUST_DLL_X64 if target == "x86_64-pc-windows-msvc" else RUST_DLL_X86


def copy_rust_dlls_to_dist(app_dist_dir):
    """
    Copy Rust DLL(s) vào app.dist để .exe đóng gói có thể load được.
    - Copy erd_rs_x86.dll (32-bit) và erd_rs_x64.dll (64-bit).
    - rust_dev_bridge.py sẽ tự chọn DLL khớp với kiến trúc Python đang chạy.
    """
    if not os.path.isdir(RUST_DEV_DIR):
        log("Thư mục rust.dev không tồn tại, bỏ qua copy Rust DLL.")
        return False

    copied_any = False

    mapping = (
        ("i686-pc-windows-msvc", RUST_DLL_X86),
        ("x86_64-pc-windows-msvc", RUST_DLL_X64),
    )
    for target, dst_name in mapping:
        src = _rust_dll_src_for_target(target)
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(app_dist_dir, dst_name))
            log(f"Đã copy {dst_name} ({target}) vào app.dist")
            copied_any = True
        else:
            log(f"CẢNH BÁO: Không tìm thấy {src}")

    return copied_any


def verify_project_syntax(ws_dir=workspace_dir, log_fn=log):
    import py_compile
    if log_fn:
        log_fn("Checking Python syntax across official project files before build...")

    official_root = [
        "app.py", "host.py", "client.py", "signaling_server.py", "windows_service.py",
        "windows_service_loop.py", "linux_service_loop.py", "clipboard_agent.py",
        "clipboardtext.py", "filecopyhost.py", "filecopyclient.py", "pclist.py",
        "host_build_flag.py", "build_and_deploy.py", "build_host.py", "build_quicksupport.py", "build_signaling.py"
    ]
    files_to_check = [os.path.join(ws_dir, f) for f in official_root if os.path.exists(os.path.join(ws_dir, f))]

    for sub in ["core", "gui", "os_utils", "utils", "network"]:
        sub_dir = os.path.join(ws_dir, sub)
        if os.path.isdir(sub_dir):
            for fname in os.listdir(sub_dir):
                if fname.endswith(".py"):
                    files_to_check.append(os.path.join(sub_dir, fname))

    errors = []
    import ast
    import symtable
    for fpath in files_to_check:
        try:
            py_compile.compile(fpath, doraise=True)
            with open(fpath, "r", encoding="utf-8-sig") as src_f:
                src_text = src_f.read()
            tree = ast.parse(src_text, filename=fpath)
            st = symtable.symtable(src_text, fpath, "exec")

            def _check_unbound_locals(tbl, fn_node):
                locals_set = {s.get_name() for s in tbl.get_symbols() if s.is_local() and not s.is_parameter()}
                assigned_so_far = set()
                def _walk_stmt(n):
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        assigned_so_far.add(n.name)
                        return
                    if isinstance(n, (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
                        return
                    if isinstance(n, ast.Assign):
                        _walk_stmt(n.value)
                        for t in n.targets:
                            _walk_stmt(t)
                        return
                    if isinstance(n, ast.Name):
                        if isinstance(n.ctx, ast.Load) and n.id in locals_set and n.id not in assigned_so_far:
                            ub_msg = (
                                f"UNBOUND LOCAL ERROR in {os.path.relpath(fpath, ws_dir)}:{n.lineno} "
                                f"func '{tbl.get_name()}' references local '{n.id}' before assignment/import"
                            )
                            if log_fn:
                                log_fn(f"CRITICAL: {ub_msg}")
                            errors.append(ub_msg)
                        elif isinstance(n.ctx, (ast.Store, ast.Del)):
                            assigned_so_far.add(n.id)
                    elif isinstance(n, (ast.Import, ast.ImportFrom)):
                        for a in n.names:
                            assigned_so_far.add((a.asname or a.name).split(".")[0])
                    elif isinstance(n, ast.ExceptHandler) and n.name:
                        assigned_so_far.add(n.name)
                    for child in ast.iter_child_nodes(n):
                        _walk_stmt(child)
                for stmt in fn_node.body:
                    _walk_stmt(stmt)

            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for child_tbl in st.get_children():
                        if child_tbl.get_name() == node.name and child_tbl.get_lineno() == node.lineno:
                            _check_unbound_locals(child_tbl, node)
                        for sub_tbl in child_tbl.get_children():
                            if sub_tbl.get_name() == node.name and sub_tbl.get_lineno() == node.lineno:
                                _check_unbound_locals(sub_tbl, node)
                    var_stores = []
                    has_local_import_i18n = False
                    stack = list(node.body)
                    for arg in node.args.args + node.args.kwonlyargs:
                        if arg.arg == "_":
                            var_stores.append(node.lineno)
                    while stack:
                        cur = stack.pop()
                        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
                            continue
                        if isinstance(cur, ast.Name) and cur.id == "_" and isinstance(cur.ctx, (ast.Store, ast.Del)):
                            var_stores.append(cur.lineno)
                        elif isinstance(cur, (ast.Import, ast.ImportFrom)):
                            for alias in cur.names:
                                if (alias.asname or alias.name) == "_":
                                    has_local_import_i18n = True
                        elif isinstance(cur, ast.ExceptHandler) and cur.name == "_":
                            var_stores.append(cur.lineno)
                        stack.extend(ast.iter_child_nodes(cur))
                    if var_stores:
                        call_lines = [
                            sub.lineno for sub in ast.walk(node)
                            if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name) and sub.func.id == "_"
                        ]
                        if call_lines:
                            err_msg = (
                                f"SHADOWED '_' ERROR in {os.path.relpath(fpath, ws_dir)}:{node.lineno} "
                                f"func '{node.name}' assigns local '_' at {sorted(set(var_stores))} "
                                f"while calling _('...') at {sorted(set(call_lines))}"
                            )
                            if log_fn:
                                log_fn(f"CRITICAL: {err_msg}")
                            errors.append(err_msg)
        except py_compile.PyCompileError as pe:
            err_msg = f"SYNTAX ERROR in {os.path.relpath(fpath, ws_dir)}: {pe}"
            if log_fn:
                log_fn(f"CRITICAL: {err_msg}")
            errors.append(err_msg)

    if errors:
        if log_fn:
            log_fn(f"ABORTING BUILD: Found {len(errors)} syntax error(s). Please fix before building!")
        return False
    if log_fn:
        log_fn(f"All {len(files_to_check)} official project source files passed syntax check successfully.")
    return True


def main():
    if os.path.exists(log_path):
        try: os.remove(log_path)
        except: pass

    log("=== STARTING BUILD AND DEPLOYMENT ===")

    # BẮT BUỘC: Kiểm tra toàn bộ cú pháp mã nguồn trước khi bắt đầu biên dịch
    if not verify_project_syntax():
        log("Aborting build due to syntax check failure.")
        return False

    # --- MỚI: Build Rust DLL trước khi build Nuitka ---
    log("=== BUILD RUST NATIVE DLL (erd_rs.dll) ===")
    rust_ok = build_rust_dll()
    if not rust_ok:
        log("CẢNH BÁO: Rust DLL build không thành công hoàn toàn. App sẽ chạy bằng fallback Python/OpenCV nếu thiếu DLL.")

    # Đảm bảo full client build (không phải host-only)
    flag_file = os.path.join(workspace_dir, "host_build_flag.py")
    try:
        with open(flag_file, "w", encoding="utf-8") as f:
            f.write("HOST_ONLY_BUILD = False\nQUICKSUPPORT_BUILD = False\n")
    except Exception:
        pass
    # Không tắt app/service đang chạy — build ra dist riêng, không đụng process đang mở.

    # Metadata for Anti-Virus (Reduces False Positives)
    company_name = "P2P Remote Desktop"
    version_string = "1.0.0.0"

    # Calculate jobs to limit CPU usage to ~80%
    cpu_count = os.cpu_count() or 4
    jobs_limit = max(1, int(cpu_count * 0.8))

    # 3. Build Service using Nuitka (standalone)
    log("Building RemoteDesktopService via Nuitka (standalone)...")
    python_path = os.path.join(workspace_dir, ".venv", "Scripts", "python.exe")
    service_product_name = "P2P Remote Desktop Service"
    service_desc = "Background Service for P2P Remote Desktop"
    nuitka_service_cmd = (
        f'"{python_path}" -m nuitka --standalone --windows-console-mode=disable '
        f'--assume-yes-for-downloads '
        f'--windows-icon-from-ico=app_icon.ico '
        f'--include-module=os_utils.windows_system --include-module=psutil --include-module=ntsecuritycon '
        f'--include-module=win32service --include-module=win32evtlog --include-module=faulthandler --include-module=win32com.client --include-module=pythoncom '
        f'--windows-company-name="{company_name}" --windows-product-name="{service_product_name}" '
        f'--windows-file-version={version_string} --windows-product-version={version_string} '
        f'--windows-file-description="{service_desc}" '
        f'--jobs={jobs_limit} '
        f'--output-dir=dist_nuitka_service windows_service_loop.py'
    )
    if not run_cmd(nuitka_service_cmd):
        log("ERROR: Nuitka service build failed. Aborting deployment.")
        return

    # 4. Build Agent using Nuitka
    log("Building RemoteDesktopP2P via Nuitka (standalone)...")
    app_product_name = "P2P Remote Desktop Client"
    app_desc = "Client GUI for P2P Remote Desktop"
    nuitka_cmd = (
        f'"{python_path}" -m nuitka --standalone --windows-console-mode=disable --enable-plugin=tk-inter '
        f'--assume-yes-for-downloads '
        f'--include-package=customtkinter --include-package-data=customtkinter --include-module=gui.ctk_ui '
        f'--windows-icon-from-ico=app_icon.ico --nofollow-import-to=pygame.tests,unittest,sqlite3 --include-module=cv2 --include-module=numpy --include-module=psutil --include-module=ntsecuritycon --include-module=dxcam --include-module=comtypes --include-module=win32com.client --include-module=pythoncom --include-module=faulthandler '
        f'--no-deployment-flag=excluded-module-usage '
        f'--windows-company-name="{company_name}" --windows-product-name="{app_product_name}" '
        f'--windows-file-version={version_string} --windows-product-version={version_string} '
        f'--windows-file-description="{app_desc}" '
        f'--jobs={jobs_limit} '
        f'--output-dir=dist_nuitka app.py'
    )
    if not run_cmd(nuitka_cmd):
        log("ERROR: Nuitka build failed. Aborting deployment.")
        return

    # --- MỚI: Copy Rust DLL vào app.dist sau khi Nuitka build xong ---
    app_dist_dir = os.path.join(workspace_dir, "dist_nuitka", "app.dist")
    if os.path.isdir(app_dist_dir):
        log("=== COPY RUST DLL INTO app.dist ===")
        copy_rust_dlls_to_dist(app_dist_dir)
    else:
        log("CẢNH BÁO: app.dist không tồn tại, không thể copy Rust DLL vào dist.")

    # 5. Post-build renaming and asset preparation
    log("Preparing build outputs...")

    # Rename app.exe -> RemoteDesktopP2P.exe
    old_exe = os.path.join(app_dist_dir, "app.exe")
    new_exe = os.path.join(app_dist_dir, "RemoteDesktopP2P.exe")
    if os.path.exists(old_exe):
        try:
            if os.path.exists(new_exe):
                os.remove(new_exe)
            os.rename(old_exe, new_exe)
            log("Successfully renamed app.exe to RemoteDesktopP2P.exe")
            enable_large_address_aware(new_exe)
            try_authenticode_sign(new_exe)
        except Exception as e:
            log(f"Failed to rename app.exe: {e}")
            return

    # Chỉ lấy service exe + file runtime còn thiếu — không đè cả cây standalone (tránh phình / ghi đè DLL).
    if not merge_full_service(app_dist_dir):
        log("ERROR: Compiled RemoteDesktopService standalone directory not found!")
        return

    shorten_openblas_dll(app_dist_dir)
    log_dist_size(app_dist_dir, "Full app.dist")

    # Tuyệt đối KHÔNG đóng gói dữ liệu cá nhân hoặc file .bat cài đặt cũ vào bộ cài đặt phân phối
    data_dist = os.path.join(app_dist_dir, "Data")
    if os.path.isdir(data_dist):
        try:
            shutil.rmtree(data_dist)
            log("Removed personal Data directory from app.dist")
        except Exception as e:
            log(f"Warning: could not remove Data directory from app.dist: {e}")
    for personal_file in ("saved_computers.xml", "lan_peers.json", "config.json", "app.ini", "window_config.json", "custom_ip_range.json", "session_pass.txt", "host_hwid.txt", "fm_config.json", "install.bat", "uninstall.bat"):
        pf_dist = os.path.join(app_dist_dir, personal_file)
        if os.path.exists(pf_dist):
            try:
                os.remove(pf_dist)
                log(f"Removed excluded file from app.dist: {personal_file}")
            except Exception as e:
                log(f"Warning: could not remove {personal_file} from app.dist: {e}")

    # Copy icons, readme.txt, and disclaimer to app.dist
    files_to_copy = ["app_icon.png", "app_icon.ico", "readme.txt", "disclaimer_vi.txt", "disclaimer_en.txt"]
    for file_name in files_to_copy:
        src = os.path.join(workspace_dir, file_name)
        dst = os.path.join(app_dist_dir, file_name)
        if os.path.exists(src):
            try:
                shutil.copy2(src, dst)
                log(f"Copied {file_name} to app.dist")
            except Exception as e:
                log(f"Failed to copy {file_name}: {e}")

    # Copy lang directory to app.dist
    lang_src = os.path.join(workspace_dir, "lang")
    lang_dst = os.path.join(app_dist_dir, "lang")
    if os.path.exists(lang_src):
        try:
            if os.path.exists(lang_dst):
                shutil.rmtree(lang_dst)
            shutil.copytree(lang_src, lang_dst)
            log("Copied lang directory to app.dist")
        except Exception as e:
            log(f"Failed to copy lang directory: {e}")

    # Build Inno Setup Installer (with signed inner Setup.tmp + unins000.exe + outer installer)
    log("Building Installer via Inno Setup...")
    iss_file = os.path.join(workspace_dir, "installer.iss")
    if os.path.exists(iss_file):
        if compile_inno_installer(iss_file, "EasyRemoteDesktop_Installer.exe"):
            installer_path = os.path.join(workspace_dir, "EasyRemoteDesktop_Installer.exe")
            log_file_size(installer_path, "Full installer")
        else:
            log("WARNING: Inno Setup build failed.")
    else:
        log("WARNING: installer.iss not found. Skipping installer build.")

    # 6. Show Popup Notification
    try:
        import ctypes
        MB_OK = 0x00000000
        MB_ICONINFORMATION = 0x00000040
        MB_SERVICE_NOTIFICATION = 0x00200000
        MB_TOPMOST = 0x00040000
        try:
            ctypes.windll.user32.MessageBoxTimeoutW(
                0,
                "Đã build xong Easy Remote Desktop! Hãy kiểm tra thư mục dự án.",
                "Build Thành Công",
                MB_OK | MB_ICONINFORMATION | MB_SERVICE_NOTIFICATION | MB_TOPMOST,
                0,
                15000,
            )
        except Exception:
            ctypes.windll.user32.MessageBoxW(
                0,
                "Đã build xong Easy Remote Desktop! Hãy kiểm tra thư mục dự án.",
                "Build Thành Công",
                MB_OK | MB_ICONINFORMATION | MB_SERVICE_NOTIFICATION | MB_TOPMOST,
            )
        log("Shown success popup to user.")
    except Exception as e:
        log(f"Failed to show popup: {e}")

    log("=== BUILD AND DEPLOYMENT FINISHED ===")
    log("Note: Host installer is separate (build_host.py → EasyRemoteDesktopHost_Installer.exe); not packed into full installer.")


def merge_full_service(app_dist_dir):
    """Ghép RemoteDesktopService.exe + deps thiếu vào app.dist (giống slim merge của Host)."""
    service_dist_dir = os.path.join(workspace_dir, "dist_nuitka_service", "windows_service_loop.dist")
    if not os.path.exists(service_dist_dir):
        return False
    svc_src = os.path.join(service_dist_dir, "windows_service_loop.exe")
    svc_dst = os.path.join(app_dist_dir, "RemoteDesktopService.exe")
    if not os.path.exists(svc_src):
        log("ERROR: windows_service_loop.exe missing in service dist.")
        return False
    log("Merging RemoteDesktopService.exe (slim — only missing runtime files)...")
    shutil.copy2(svc_src, svc_dst)
    for item in os.listdir(service_dist_dir):
        if item.lower() == "windows_service_loop.exe":
            continue
        s = os.path.join(service_dist_dir, item)
        d = os.path.join(app_dist_dir, item)
        if os.path.exists(d):
            continue
        try:
            if os.path.isdir(s):
                shutil.copytree(s, d)
            else:
                shutil.copy2(s, d)
        except Exception as e:
            log(f"Warning: Failed to merge service file {item}: {e}")
    enable_large_address_aware(svc_dst)
    try_authenticode_sign(svc_dst)
    log("Added RemoteDesktopService.exe")
    return True


def log_dist_size(app_dist_dir, label):
    try:
        total = 0
        for root, _dirs, files in os.walk(app_dist_dir):
            for name in files:
                try:
                    total += os.path.getsize(os.path.join(root, name))
                except Exception:
                    pass
        log(f"{label}: {total / (1024 * 1024):.1f} MB")
    except Exception as e:
        log(f"Could not measure {label}: {e}")


def log_file_size(path, label):
    try:
        if os.path.exists(path):
            log(f"{label}: {os.path.getsize(path) / (1024 * 1024):.1f} MB ({path})")
    except Exception as e:
        log(f"Could not measure {label}: {e}")


def shorten_openblas_dll(app_dist_dir):
    """Đổi tên DLL OpenBLAS do NumPy đóng gói (tên hash dài) thành libopenblas.dll và vá import trong .pyd."""
    import re
    short_name = "libopenblas.dll"
    long_path = None
    long_name = None
    try:
        names = os.listdir(app_dist_dir)
    except Exception as e:
        log(f"Không đọc được {app_dist_dir}: {e}")
        return
    for name in names:
        if re.match(r"libopenblas\..+\.dll$", name, re.I) and name.lower() != short_name:
            long_path = os.path.join(app_dist_dir, name)
            long_name = name
            break
    if not long_path:
        log("No hashed libopenblas DLL found to rename.")
        return
    old_bytes = long_name.encode("ascii")
    short_bytes = short_name.encode("ascii")
    if len(short_bytes) >= len(old_bytes):
        log(f"Short name {short_name} is not shorter; skip.")
        return
    padded = short_bytes + b"\x00" * (len(old_bytes) - len(short_bytes))
    patched = 0
    for root, _dirs, files in os.walk(app_dist_dir):
        for f in files:
            if not f.lower().endswith((".dll", ".pyd", ".exe")):
                continue
            path = os.path.join(root, f)
            try:
                with open(path, "rb") as fh:
                    data = fh.read()
            except Exception:
                continue
            if old_bytes not in data:
                continue
            data = data.replace(old_bytes, padded)
            with open(path, "wb") as fh:
                fh.write(data)
            patched += 1
            log(f"Patched OpenBLAS import in {os.path.relpath(path, app_dist_dir)}")
    dest = os.path.join(app_dist_dir, short_name)
    if os.path.abspath(dest) != os.path.abspath(long_path):
        if os.path.exists(dest):
            try:
                os.remove(dest)
            except Exception as e:
                log(f"Could not remove old {short_name}: {e}")
                return
        os.rename(long_path, dest)
    log(f"Renamed {long_name} -> {short_name} (patched {patched} files).")


def find_editbin():
    import glob
    patterns = [
        r"C:\Program Files\Microsoft Visual Studio\*\*\VC\Tools\MSVC\*\bin\Hostx64\x64\editbin.exe",
        r"C:\Program Files\Microsoft Visual Studio\*\*\VC\Tools\MSVC\*\bin\Hostx64\x86\editbin.exe",
        r"C:\Program Files (x86)\Microsoft Visual Studio\*\*\VC\Tools\MSVC\*\bin\Hostx64\x64\editbin.exe",
        r"C:\Program Files (x86)\Microsoft Visual Studio\*\*\VC\Tools\MSVC\*\bin\Hostx86\x86\editbin.exe",
    ]
    for pat in patterns:
        hits = sorted(glob.glob(pat))
        if hits:
            return hits[-1]
    return shutil.which("editbin")


def enable_large_address_aware(exe_path):
    """Kích hoạt cờ /LARGEADDRESSAWARE cho file thực thi 32-bit bằng MSVC editbin.exe (mở rộng trần RAM ảo từ 2GB lên 4GB trên Windows 64-bit)."""
    if not exe_path or not os.path.exists(exe_path):
        return False
    editbin = find_editbin()
    if not editbin:
        log(f"WARNING: Không tìm thấy editbin.exe để bật LARGEADDRESSAWARE cho {exe_path}")
        return False
    if run_cmd_args([editbin, "/NOLOGO", "/LARGEADDRESSAWARE", exe_path]):
        log(f"Đã bật /LARGEADDRESSAWARE thành công cho: {exe_path}")
        return True
    log(f"WARNING: Không bật được /LARGEADDRESSAWARE cho {exe_path}")
    return False


def find_signtool():
    signtool = None
    kit = os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Windows Kits", "10", "bin")
    if os.path.isdir(kit):
        for root, _dirs, files in os.walk(kit):
            if "signtool.exe" in files and os.path.basename(root).lower() == "x64":
                signtool = os.path.join(root, "signtool.exe")
    return signtool


def run_cmd_args(args, cwd=workspace_dir):
    log("Running command args: " + " ".join(f'"{a}"' if " " in a else a for a in args))
    p = subprocess.Popen(args, shell=False, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, cwd=cwd)
    while True:
        line = p.stdout.readline()
        if not line:
            break
        try:
            print(line, end="")
        except UnicodeEncodeError:
            print(line.encode("ascii", "replace").decode("ascii"), end="")
        try:
            with open(log_path, "a", encoding="utf-8-sig") as f:
                f.write(line)
        except Exception:
            pass
    p.wait()
    if p.returncode != 0:
        log(f"Command failed with exit code {p.returncode}")
        return False
    return True


def ensure_redist_files():
    """Tự động tải các gói bổ trợ (Windows 7 KB3063858 + VC++ Redistributable) nếu thiếu."""
    redist_dir = os.path.join(workspace_dir, "redist")
    os.makedirs(redist_dir, exist_ok=True)
    urls = [
        ("Windows6.1-KB3063858-x86.msu", "https://download.microsoft.com/download/C/9/6/C96CD606-3E05-4E1C-B201-51211AE80B1E/Windows6.1-KB3063858-x86.msu"),
        ("Windows6.1-KB3063858-x64.msu", "https://download.microsoft.com/download/0/8/E/08E0386B-F6AF-4651-8D1B-C0A95D2731F0/Windows6.1-KB3063858-x64.msu"),
        ("vc_redist.x86.exe", "https://aka.ms/vs/17/release/vc_redist.x86.exe"),
    ]
    for filename, url in urls:
        dest = os.path.join(redist_dir, filename)
        if not os.path.exists(dest) or os.path.getsize(dest) < 10000:
            log(f"Downloading required redistributable: {filename}...")
            try:
                import urllib.request
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=30) as resp, open(dest, "wb") as f:
                    f.write(resp.read())
                log(f"Downloaded {filename} ({os.path.getsize(dest)} bytes)")
            except Exception as e:
                log(f"WARNING: Could not auto-download {filename}: {e}")


def compile_inno_installer(iss_file, installer_name):
    """Biên dịch Inno Setup kèm ký Authenticode cho cả Setup.tmp (%TEMP%), unins000.exe và file cài đặt cuối."""
    ensure_redist_files()
    iscc_path = r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
    if not os.path.exists(iscc_path):
        iscc_path = r"C:\Program Files\Inno Setup 6\ISCC.exe"
    if not os.path.exists(iscc_path):
        found = shutil.which("iscc")
        if found:
            iscc_path = found
        else:
            log("WARNING: ISCC.exe not found, skipping installer.")
            return False

    signtool = find_signtool()
    installer_path = os.path.join(workspace_dir, installer_name)

    if signtool:
        # $q trong Inno Setup được thay bằng dấu nháy kép ", $f được thay bằng đường dẫn file cần ký
        sign_def = f"/Smysign=$q{signtool}$q sign /a /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 $f"
        if run_cmd_args([iscc_path, "/DSIGN_INSTALLER=1", sign_def, iss_file]):
            log(f"Successfully built and signed installer (including inner Setup.tmp & unins000.exe): {installer_path}")
            return True
        log("WARNING: Signed ISCC compile failed (chưa cài chứng chỉ hoặc timestamp server bận). Thử biên dịch không bật SignTool...")

    if not run_cmd_args([iscc_path, iss_file]):
        return False
    try_authenticode_sign(installer_path)
    return True


def try_authenticode_sign(exe_path):
    """Ký Authenticode nếu máy có signtool + chứng chỉ code signing (cách đúng để giảm Defender ML)."""
    if not os.path.exists(exe_path):
        return
    signtool = find_signtool()
    if not signtool:
        log("Không tìm thấy signtool.exe — bỏ qua ký Authenticode. Defender ML có thể vẫn cảnh báo installer chưa ký.")
        log("Cách xử lý: chứng chỉ code signing, hoặc gửi file lên https://www.microsoft.com/en-us/wdsi/filesubmission")
        return
    cmd = f'"{signtool}" sign /a /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 "{exe_path}"'
    for attempt in range(4):
        if attempt > 0:
            time.sleep(1.5)
        if run_cmd(cmd):
            log(f"Đã ký Authenticode: {exe_path}")
            return
    log("Không ký được (chưa có chứng chỉ code signing hoặc file đang bận). Gửi Microsoft WDSI nếu Defender cảnh báo.")


if __name__ == "__main__":
    main()
