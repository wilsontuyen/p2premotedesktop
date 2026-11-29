import os
import sys
import shutil
import subprocess
import time

from build_and_deploy import (
    run_cmd,
    run_cmd_args,
    try_authenticode_sign,
    verify_project_syntax,
)

workspace_dir = os.path.dirname(os.path.abspath(__file__))
output_dir = os.path.join(workspace_dir, "dist_nuitka_qs")
flag_path = os.path.join(workspace_dir, "host_build_flag.py")
log_path = os.path.join(workspace_dir, "build_quicksupport.log")
OUTPUT_EXE_NAME = "EasyQuickSupport.exe"


def log(msg):
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{timestamp}] {msg}\n"
    try:
        print(line, end="")
    except UnicodeEncodeError:
        print(line.encode("ascii", "replace").decode("ascii"), end="")
    try:
        with open(log_path, "a", encoding="utf-8-sig") as f:
            f.write(line)
    except Exception:
        pass


def write_quicksupport_flag():
    with open(flag_path, "w", encoding="utf-8") as f:
        f.write("HOST_ONLY_BUILD = True\nQUICKSUPPORT_BUILD = True\n")


def reset_build_flags():
    try:
        with open(flag_path, "w", encoding="utf-8") as f:
            f.write("HOST_ONLY_BUILD = False\nQUICKSUPPORT_BUILD = False\n")
    except Exception:
        pass


def ensure_zstandard(python_path):
    """Đảm bảo zstandard có trong .venv để Nuitka --onefile nén tối đa dung lượng file .exe."""
    chk = subprocess.run(
        [python_path, "-c", "import zstandard"],
        capture_output=True,
        text=True,
    )
    if chk.returncode == 0:
        return True
    log("Installing 'zstandard' into .venv for Nuitka onefile compression...")
    res = subprocess.run(
        [python_path, "-m", "pip", "install", "zstandard"],
        capture_output=True,
        text=True,
    )
    if res.returncode == 0:
        log("Installed zstandard successfully.")
        return True
    log(f"WARNING: Could not install zstandard (onefile will still build uncompressed): {res.stderr}")
    return False


def scan_with_defender(exe_path):
    mpcmd_candidates = [
        r"C:\Program Files\Windows Defender\MpCmdRun.exe",
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Windows Defender", "MpCmdRun.exe"),
    ]
    plat_root = r"C:\ProgramData\Microsoft\Windows Defender\Platform"
    if os.path.isdir(plat_root):
        for sub in sorted(os.listdir(plat_root), reverse=True):
            cand = os.path.join(plat_root, sub, "MpCmdRun.exe")
            if os.path.exists(cand):
                mpcmd_candidates.insert(0, cand)
                break
    mpcmd = next((p for p in mpcmd_candidates if os.path.exists(p)), None)
    if not mpcmd:
        log("MpCmdRun.exe not found — skipping Defender scan.")
        return True
    log(f"Scanning {exe_path} with Microsoft Defender...")
    res = subprocess.run(
        [mpcmd, "-Scan", "-ScanType", "3", "-File", exe_path],
        capture_output=True,
        text=True,
    )
    out = (res.stdout or "") + (res.stderr or "")
    log("Defender scan output: " + out.strip())
    return res.returncode == 0


def show_build_done_popup(ok, detail=""):
    try:
        import ctypes
        MB_OK = 0x00000000
        MB_ICONINFORMATION = 0x00000040
        MB_ICONERROR = 0x00000010
        MB_SERVICE_NOTIFICATION = 0x00200000
        MB_TOPMOST = 0x00040000
        if ok:
            msg = (
                "Đã build xong bản chạy ngay Easy QuickSupport!\nFile xuất ra tại:\n"
                + os.path.join(workspace_dir, OUTPUT_EXE_NAME)
            )
            if detail:
                msg += "\n" + detail
            title = "Build QuickSupport Thành Công"
            flags = MB_OK | MB_ICONINFORMATION | MB_SERVICE_NOTIFICATION | MB_TOPMOST
        else:
            msg = "Build Easy QuickSupport thất bại.\nXem build_quicksupport.log trong thư mục dự án."
            if detail:
                msg += "\n" + detail
            title = "Build QuickSupport Thất Bại"
            flags = MB_OK | MB_ICONERROR | MB_SERVICE_NOTIFICATION | MB_TOPMOST
        ctypes.windll.user32.MessageBoxW(0, msg, title, flags)
    except Exception as e:
        log(f"Failed to show popup: {e}")


def main():
    if os.path.exists(log_path):
        try:
            os.remove(log_path)
        except Exception:
            pass

    log("=== STARTING EASY QUICKSUPPORT SINGLE-EXE BUILD (TeamViewer QS Style) ===")
    if not verify_project_syntax(ws_dir=workspace_dir, log_fn=log):
        log("Aborting QuickSupport build due to syntax check failure.")
        show_build_done_popup(False, "Phát hiện lỗi cú pháp mã nguồn. Đã hủy tiến trình build.")
        return 1

    python_path = os.path.join(workspace_dir, ".venv", "Scripts", "python.exe")
    if not os.path.exists(python_path):
        python_path = sys.executable

    ensure_zstandard(python_path)

    company_name = "P2P Remote Desktop"
    product_name = "Easy QuickSupport"
    desc = "Easy QuickSupport - Instant Remote Support"
    version_string = "1.0.0.0"
    cpu_count = os.cpu_count() or 4
    jobs_limit = max(1, int(cpu_count * 0.8))

    nofollow = ",".join([
        "pygame",
        "pygame.tests",
        "core.viewer",
        "utils.file_manager",
        "utils.keyboard_map",
        "unittest",
        "sqlite3",
        "tkmacosx",
        "gui.mac_ui",
        "gui.linux_ui",
        "os_utils.mac_clipboard",
        "os_utils.linux_clipboard",
        "os_utils.mac_input",
        "os_utils.linux_input",
        "os_utils.mac_system",
        "os_utils.linux_system",
        "os_utils.mac_ui",
        "os_utils.linux_ui",
        "AppKit",
        "Foundation",
        "Quartz",
        "Cocoa",
        "gi",
        "gi.repository",
        "Xlib",
        "pyatspi",
    ])

    data_args = []
    # Chỉ đóng gói tài nguyên tĩnh cần thiết — TUYỆT ĐỐI không đóng gói dữ liệu cá nhân
    for static_file in ("app_icon.ico", "app_icon.png", "disclaimer_vi.txt", "disclaimer_en.txt", "server.ini"):
        full_src = os.path.join(workspace_dir, static_file)
        if os.path.exists(full_src):
            data_args.append(f'--include-data-files="{full_src}"={static_file}')

    lang_dir = os.path.join(workspace_dir, "lang")
    if os.path.isdir(lang_dir):
        data_args.append(f'--include-data-dir="{lang_dir}"=lang')

    data_flags_str = " ".join(data_args)

    os.makedirs(output_dir, exist_ok=True)
    built_exe = os.path.join(output_dir, OUTPUT_EXE_NAME)
    if os.path.exists(built_exe):
        try:
            os.remove(built_exe)
        except Exception:
            pass

    write_quicksupport_flag()
    try:
        log("Compiling single-file EasyQuickSupport.exe via Nuitka (--onefile --windows-uac-admin)...")
        nuitka_cmd = (
            f'"{python_path}" -m nuitka --onefile --windows-disable-console --windows-uac-admin '
            f'--enable-plugin=tk-inter --assume-yes-for-downloads '
            f'--windows-icon-from-ico=app_icon.ico '
            f'--onefile-tempdir-spec="{{CACHE_DIR}}/EasyQuickSupport/{version_string}" '
            f'--onefile-cache-mode=cached '
            f'--nofollow-import-to={nofollow} '
            f'--noinclude-dlls=*opencv_videoio_ffmpeg* '
            f'--include-module=cv2 --include-module=numpy --include-module=psutil '
            f'--include-module=ntsecuritycon --include-module=dxcam --include-module=comtypes '
            f'--include-module=win32com.client --include-module=pythoncom '
            f'--include-module=gui.host_ui --include-module=host_build_flag '
            f'{data_flags_str} '
            f'--no-deployment-flag=excluded-module-usage '
            f'--windows-company-name="{company_name}" --windows-product-name="{product_name}" '
            f'--windows-file-version={version_string} --windows-product-version={version_string} '
            f'--windows-file-description="{desc}" '
            f'--jobs={jobs_limit} '
            f'--output-dir="{output_dir}" --output-filename={OUTPUT_EXE_NAME} app.py'
        )
        if not run_cmd(nuitka_cmd):
            log("ERROR: Nuitka QuickSupport onefile build failed.")
            show_build_done_popup(False, "Nuitka QuickSupport build failed.")
            return 1
    finally:
        reset_build_flags()

    if not os.path.exists(built_exe):
        log(f"ERROR: Expected output binary not found: {built_exe}")
        show_build_done_popup(False, f"Missing: {built_exe}")
        return 1

    final_exe = os.path.join(workspace_dir, OUTPUT_EXE_NAME)
    shutil.copy2(built_exe, final_exe)
    # Lưu ý: KHÔNG chạy editbin /LARGEADDRESSAWARE lên file --onefile vì sẽ cắt mất phần dữ liệu nén nối ở cuối PE.
    try_authenticode_sign(final_exe)
    defender_ok = scan_with_defender(final_exe)

    size_mb = os.path.getsize(final_exe) / (1024 * 1024)
    log(f"=== EASY QUICKSUPPORT BUILD FINISHED: {final_exe} ({size_mb:.1f} MB, Defender clean={defender_ok}) ===")
    if "--no-popup" not in sys.argv:
        show_build_done_popup(True, f"Dung lượng file: {size_mb:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
