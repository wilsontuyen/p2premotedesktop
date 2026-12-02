# -*- coding: utf-8 -*-
"""
build_winpe.py
Đóng gói phiên bản Portable 1 file duy nhất EasyRemote_WinPE.exe tương thích xuyên suốt:
  Windows XP SP2/SP3 -> Win7 PE (chưa vá KB2533623/KB3063858!) -> Win8 PE -> Win10 PE -> Win11 PE (Anhdv, NHV, Strelec...).

Kiến trúc chống lỗi 0x40000015 trên Win7 PE:
  1. Lõi EasyRemoteWinPE_Core.exe được đóng gói bằng .venv_xp32 (cx_Freeze + CPython 3.8.20 WinXP Subsystem 5.01),
     tự động dùng LOAD_WITH_ALTERED_SEARCH_PATH khi nhân Win7 PE chưa có KB2533623 (khắc phục triệt để lỗi
     0x40000015 do Nuitka gọi cứng LoadLibraryExW 0x0F00 trên Win7 PE).
  2. Nhúng trọn bộ UCRT chuẩn NT 5.1 (.xp_toolchain/ucrt_xp_x86) + vcruntime140.dll + Tcl/Tk 8.6 + Icon 3D.
  3. Nén toàn bộ thư mục lõi vào tài nguyên chuẩn PE RT_RCDATA (Deflate RFC 1951 + CRC32) bên trong bộ khởi chạy
     Win32 C thuần (winpe_sfx_stub.c, /NODEFAULTLIB, Subsystem 5.01, chỉ liên kết KERNEL32.dll & USER32.dll).
  4. Kiểm toán toàn bộ file nhị phân bằng lief, chạy --selftest mô phỏng môi trường Win7 PE sạch (CWD=SysWOW64,
     TEMP mới tinh), ký số Authenticode SHA256 và quét Microsoft Defender.
"""

import glob
import os
import py_compile
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
WINPE_SRC_DIR = os.path.join(ROOT_DIR, "winpe_qs")
XP_DIR = os.path.join(ROOT_DIR, "xp_host")
DIST_DIR = os.path.join(ROOT_DIR, "dist_nuitka_winpe")
CORE_OUT_DIR = os.path.join(DIST_DIR, "core_runtime")
SFX_BUILD_DIR = os.path.join(DIST_DIR, "sfx_build")
TOOLCHAIN_DIR = os.path.join(ROOT_DIR, ".xp_toolchain")
PY38_XP_BASE = os.path.join(TOOLCHAIN_DIR, "python38_xp")
VENV_XP_PYTHON = os.path.join(ROOT_DIR, ".venv_xp32", "Scripts", "python.exe")
LOG_PATH = os.path.join(ROOT_DIR, "build_winpe.log")
OUTPUT_EXE_NAME = "EasyRemote_WinPE.exe"

PERSONAL_FILES_BLACKLIST = {
    "saved_computers.xml",
    "lan_peers.json",
    "config.json",
    "app.ini",
    "window_config.json",
    "custom_ip_range.json",
    "session_pass.txt",
    "host_hwid.txt",
    "xp_prefs.json",
    "fm_config.json",
}

FORBIDDEN_WINPE_IMPORTS = {
    "GetTickCount64",
    "InitializeSRWLock",
    "AcquireSRWLockExclusive",
    "AcquireSRWLockShared",
    "ReleaseSRWLockExclusive",
    "ReleaseSRWLockShared",
    "InitializeConditionVariable",
    "SleepConditionVariableCS",
    "SleepConditionVariableSRW",
    "WakeConditionVariable",
    "WakeAllConditionVariable",
    "GetFinalPathNameByHandleW",
    "CreateSymbolicLinkW",
    "BCryptGenRandom",
    "AddDllDirectory",
    "SetDefaultDllDirectories",
}

FORBIDDEN_WINPE_DLLS = {
    "mfplat.dll",
    "mf.dll",
    "mfreadwrite.dll",
    "bcrypt.dll",
    "mfc140u.dll",
    "oledlg.dll",
    "pdh.dll",
}


def log(msg):
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}\n"
    try:
        print(line, end="")
    except UnicodeEncodeError:
        print(line.encode("ascii", "replace").decode("ascii"), end="")
    try:
        with open(LOG_PATH, "a", encoding="utf-8-sig") as f:
            f.write(line)
    except Exception:
        pass


def verify_winpe_syntax():
    log("[1/7] Kiểm tra cú pháp Python toàn bộ module winpe_qs/ và xp_host/...")
    targets = [os.path.abspath(__file__)]
    for sub in (WINPE_SRC_DIR, XP_DIR):
        if os.path.isdir(sub):
            for fn in sorted(os.listdir(sub)):
                if fn.endswith(".py"):
                    targets.append(os.path.join(sub, fn))
    for fp in targets:
        py_compile.compile(fp, doraise=True)
    log(f"  OK: {len(targets)} tệp mã nguồn sạch lỗi cú pháp.")


def _run_cx_freeze_worker():
    """Chạy bên trong .venv_xp32\\Scripts\\python.exe để đóng gói EasyRemoteWinPE_Core.exe (Subsystem 5.01)."""
    if ROOT_DIR not in sys.path:
        sys.path.insert(0, ROOT_DIR)
    from cx_Freeze import Executable, setup
    from xp_host.build_xp_host import build_xp_uncompressed_ico

    master_png = os.path.join(ROOT_DIR, "app_icon.png")
    master_ico = os.path.join(ROOT_DIR, "app_icon.ico")
    xp_ico = os.path.join(DIST_DIR, "app_icon_xp.ico")
    src_img = master_png if os.path.isfile(master_png) else master_ico
    if os.path.isfile(src_img):
        build_xp_uncompressed_ico(src_img, xp_ico)

    icon_use = xp_ico if os.path.isfile(xp_ico) else master_ico
    include_files = []
    if os.path.isfile(xp_ico):
        include_files.append((xp_ico, "app_icon_xp.ico"))
    if os.path.isfile(master_ico):
        include_files.append((master_ico, "app_icon.ico"))
    if os.path.isfile(master_png):
        include_files.append((master_png, "app_icon.png"))
    srv_ini = os.path.join(ROOT_DIR, "server.ini")
    if os.path.isfile(srv_ini):
        include_files.append((srv_ini, "server.ini"))

    exe = Executable(
        script=os.path.join(WINPE_SRC_DIR, "app_winpe.py"),
        base="Win32GUI",
        target_name="EasyRemoteWinPE_Core.exe",
        icon=icon_use if os.path.isfile(icon_use) else None,
        copyright="Copyright (C) 2026 P2P Remote Desktop",
    )

    build_options = {
        "build_exe": CORE_OUT_DIR,
        "packages": [
            "winpe_qs",
            "xp_host",
            "tkinter",
            "PIL",
            "Cryptodome",
            "ctypes",
            "xml",
            "urllib",
            "http",
            "email",
            "configparser",
            "ipaddress",
        ],
        "excludes": [
            "cv2",
            "numpy",
            "pygame",
            "cryptography",
            "Cryptodome.SelfTest",
            "dxcam",
            "psutil",
            "xp_host.xp_service",
            "xp_host.build_xp_host",
            "unittest",
            "sqlite3",
            "test",
            "pydoc_data",
            "distutils",
            "setuptools",
            "pip",
            "cx_Freeze",
            "lief",
        ],
        "include_files": include_files,
        "zip_include_packages": [],
        "zip_exclude_packages": ["*"],
        "include_msvcr": False,
        "optimize": 1,
    }

    setup(
        name="EasyRemoteWinPECore",
        version="1.0.2",
        description="Easy QuickSupport Portable Core for WinPE",
        options={"build_exe": build_options},
        executables=[exe],
        script_args=["build_exe"],
    )


def patch_pe_subsystem_501(pe_path):
    if not os.path.isfile(pe_path):
        return False
    with open(pe_path, "r+b") as f:
        mz = f.read(64)
        if len(mz) < 64 or mz[:2] != b"MZ":
            return False
        e_lfanew = struct.unpack_from("<I", mz, 0x3C)[0]
        f.seek(e_lfanew)
        pe_sig = f.read(24)
        if len(pe_sig) < 24 or pe_sig[:4] != b"PE\x00\x00":
            return False
        opt_offset = e_lfanew + 24
        f.seek(opt_offset)
        magic = struct.unpack("<H", f.read(2))[0]
        if magic not in (0x10B, 0x20B):
            return False
        f.seek(opt_offset + 40)
        f.write(struct.pack("<HH", 5, 1))
        f.seek(opt_offset + 48)
        f.write(struct.pack("<HH", 5, 1))
        f.seek(opt_offset + 64)
        f.write(struct.pack("<I", 0))
    return True


def bundle_xp_win7pe_runtime(core_dir):
    """Nhúng đầy đủ UCRT chuẩn XP/Win7PE + Tcl/Tk 8.6 + VCRuntime (tối ưu dung lượng không nhân đôi thừa)."""
    for sr in (PY38_XP_BASE,):
        if not os.path.isdir(sr):
            continue
        for dll_rel in (
            "vcruntime140.dll",
            "python38.dll",
            "python3.dll",
            os.path.join("DLLs", "tcl86t.dll"),
            os.path.join("DLLs", "tk86t.dll"),
            os.path.join("DLLs", "libcrypto-1_1.dll"),
            os.path.join("DLLs", "libssl-1_1.dll"),
            os.path.join("DLLs", "libffi-7.dll"),
        ):
            sp = os.path.join(sr, dll_rel)
            if os.path.isfile(sp):
                dp = os.path.join(core_dir, os.path.basename(sp))
                if not os.path.isfile(dp):
                    shutil.copy2(sp, dp)
        for tk_sub in ("tcl8.6", "tk8.6"):
            tk_src = os.path.join(sr, "tcl", tk_sub)
            tk_dst = os.path.join(core_dir, "lib", tk_sub)
            if os.path.isdir(tk_src) and not os.path.isdir(tk_dst):
                shutil.copytree(tk_src, tk_dst)

    # Lược bỏ tzdata / demos / msgs không cần thiết trong tcl8.6 & tk8.6 để giảm nhẹ ổ RAM X:\ trên WinPE
    for junk_rel in (
        os.path.join("lib", "tcl8.6", "tzdata"),
        os.path.join("lib", "tk8.6", "demos"),
        os.path.join("lib", "tk8.6", "images"),
        os.path.join("lib", "tcl8.6", "msgs"),
        os.path.join("lib", "tk8.6", "msgs"),
        os.path.join("lib", "Cryptodome", "SelfTest"),
    ):
        jp = os.path.join(core_dir, junk_rel)
        if os.path.isdir(jp):
            shutil.rmtree(jp, ignore_errors=True)

    # Xoá các tệp .pyi type-stub không cần thiết lúc chạy
    for r, _d, files in os.walk(os.path.join(core_dir, "lib")):
        for fn in files:
            if fn.lower().endswith(".pyi"):
                try:
                    os.remove(os.path.join(r, fn))
                except Exception:
                    pass

    ucrt_xp_dir = os.path.join(TOOLCHAIN_DIR, "ucrt_xp_x86")
    if not os.path.isdir(ucrt_xp_dir):
        raise RuntimeError(f"Missing XP/Win7PE UCRT directory: {ucrt_xp_dir}")
    lib_out = os.path.join(core_dir, "lib")
    os.makedirs(lib_out, exist_ok=True)
    vcr_root = os.path.join(core_dir, "vcruntime140.dll")
    if os.path.isfile(vcr_root):
        shutil.copy2(vcr_root, os.path.join(lib_out, "vcruntime140.dll"))
    for fn in os.listdir(ucrt_xp_dir):
        if fn.lower().endswith(".dll"):
            sp = os.path.join(ucrt_xp_dir, fn)
            shutil.copy2(sp, os.path.join(core_dir, fn))
            shutil.copy2(sp, os.path.join(lib_out, fn))

    # Xóa sạch file cá nhân nếu có
    for r, dirs, files in os.walk(core_dir):
        if os.path.basename(r).lower() in ("data", "logs"):
            shutil.rmtree(r, ignore_errors=True)
            dirs[:] = []
            continue
        for fn in files:
            if fn.lower() in PERSONAL_FILES_BLACKLIST or fn.lower().endswith(".log"):
                try:
                    os.remove(os.path.join(r, fn))
                except Exception:
                    pass


def pack_deflate_payload(core_dir, out_payload_path):
    """Đóng gói toàn bộ core_dir thành luồng nén EWPE (Deflate RFC 1951 level 9 + CRC32)."""
    all_files = []
    for r, _dirs, files in os.walk(core_dir):
        for fn in sorted(files):
            full_p = os.path.join(r, fn)
            rel_p = os.path.relpath(full_p, core_dir).replace("/", "\\")
            all_files.append((rel_p, full_p))
    all_files.sort(key=lambda x: x[0].lower())

    chunks = [struct.pack("<I", len(all_files))]
    for rel_p, full_p in all_files:
        rel_u16 = rel_p.encode("utf-16le")
        char_len = len(rel_p)
        with open(full_p, "rb") as f:
            data = f.read()
        chunks.append(struct.pack("<H", char_len))
        chunks.append(rel_u16)
        chunks.append(struct.pack("<I", len(data)))
        chunks.append(data)

    raw_blob = b"".join(chunks)
    crc = zlib.crc32(raw_blob) & 0xFFFFFFFF
    comp = zlib.compressobj(level=9, method=zlib.DEFLATED, wbits=-15)
    deflated = comp.compress(raw_blob) + comp.flush()

    os.makedirs(os.path.dirname(out_payload_path), exist_ok=True)
    with open(out_payload_path, "wb") as f:
        f.write(b"EWPE")
        f.write(struct.pack("<II", len(raw_blob), crc))
        f.write(deflated)

    return len(all_files), len(raw_blob), len(deflated)


def find_vcvars32():
    patterns = [
        r"C:\Program Files\Microsoft Visual Studio\*\*\VC\Auxiliary\Build\vcvars32.bat",
        r"C:\Program Files (x86)\Microsoft Visual Studio\*\*\VC\Auxiliary\Build\vcvars32.bat",
    ]
    for pat in patterns:
        hits = sorted(glob.glob(pat))
        if hits:
            return hits[-1]
    raise RuntimeError("Không tìm thấy vcvars32.bat của Visual Studio C++!")


def compile_sfx_single_exe(payload_bin, icon_ico, out_exe):
    """Biên dịch winpe_sfx_stub.c + tài nguyên nén RT_RCDATA ra 1 file EasyRemote_WinPE.exe (Subsystem 5.01)."""
    os.makedirs(SFX_BUILD_DIR, exist_ok=True)
    rc_path = os.path.join(SFX_BUILD_DIR, "winpe_sfx.rc")
    res_path = os.path.join(SFX_BUILD_DIR, "winpe_sfx.res")
    stub_c = os.path.join(WINPE_SRC_DIR, "winpe_sfx_stub.c")
    ico_esc = icon_ico.replace("\\", "\\\\")
    pay_esc = payload_bin.replace("\\", "\\\\")

    rc_content = f'''#include <windows.h>

1 ICON "{ico_esc}"
101 RCDATA "{pay_esc}"

1 VERSIONINFO
FILEVERSION 1,0,2,0
PRODUCTVERSION 1,0,2,0
FILEOS 0x40004L
FILETYPE 0x1L
BEGIN
    BLOCK "StringFileInfo"
    BEGIN
        BLOCK "040904B0"
        BEGIN
            VALUE "CompanyName", "P2P Remote Desktop\\0"
            VALUE "FileDescription", "Easy QuickSupport Portable for WinPE (XP/Win7PE/Win10PE/Win11PE)\\0"
            VALUE "FileVersion", "1.0.2.0\\0"
            VALUE "InternalName", "EasyRemote_WinPE\\0"
            VALUE "OriginalFilename", "EasyRemote_WinPE.exe\\0"
            VALUE "ProductName", "Easy Remote Desktop WinPE\\0"
            VALUE "ProductVersion", "1.0.2.0\\0"
        END
    END
    BLOCK "VarFileInfo"
    BEGIN
        VALUE "Translation", 0x0409, 1200
    END
END
'''
    with open(rc_path, "w", encoding="utf-8") as f:
        f.write(rc_content)

    vcvars = find_vcvars32()
    build_bat = os.path.join(SFX_BUILD_DIR, "compile_stub.bat")
    with open(build_bat, "w", encoding="utf-8") as f:
        f.write(f'@echo off\r\n')
        f.write(f'call "{vcvars}" >nul || exit /b 1\r\n')
        f.write(f'rc.exe /nologo /fo "{res_path}" "{rc_path}" || exit /b 2\r\n')
        f.write(
            f'cl.exe /nologo /O2 /Os /GS- /Gs9999999 /Zl /W3 /c "{stub_c}" /Fo"{SFX_BUILD_DIR}\\winpe_sfx_stub.obj" || exit /b 3\r\n'
        )
        f.write(
            f'link.exe /nologo /NODEFAULTLIB /SUBSYSTEM:WINDOWS,5.01 /ENTRY:WinMainCRTStartup /DYNAMICBASE:NO '
            f'"{SFX_BUILD_DIR}\\winpe_sfx_stub.obj" "{res_path}" kernel32.lib user32.lib /OUT:"{out_exe}" || exit /b 4\r\n'
        )

    res = subprocess.run(["cmd.exe", "/c", build_bat], capture_output=True, text=True, cwd=SFX_BUILD_DIR)
    if res.returncode != 0:
        log(f"ERROR compiling C SFX stub:\n{res.stdout}\n{res.stderr}")
        raise RuntimeError(f"SFX stub compile failed (code {res.returncode})")
    patch_pe_subsystem_501(out_exe)


def audit_all_binaries(core_dir, outer_exe):
    """Kiểm toán cả thư mục nhân bên trong lẫn file EasyRemote_WinPE.exe bên ngoài bằng lief."""
    code = f"""
import lief, os, re, sys
bad_apis = {repr(FORBIDDEN_WINPE_IMPORTS)}
bad_dlls = {repr(FORBIDDEN_WINPE_DLLS)}
targets = [r'{outer_exe}']
for r, _d, files in os.walk(r'{core_dir}'):
    for fn in files:
        if fn.lower().endswith(('.exe', '.dll', '.pyd')):
            targets.append(os.path.join(r, fn))

issues = []
for fp in targets:
    raw = open(fp, 'rb').read()
    fwds = [x.decode('ascii', 'ignore') for x in re.findall(b'[A-Za-z0-9_-]+\\\\.dll\\\\.[A-Za-z0-9_]+', raw)]
    if fwds:
        issues.append((os.path.basename(fp), 'bad_forwarder', fwds[:3]))
    pe = lief.parse(fp)
    if pe is None:
        continue
    sub = (pe.optional_header.major_subsystem_version, pe.optional_header.minor_subsystem_version)
    if sub > (5, 2):
        issues.append((os.path.basename(fp), 'subsystem', sub))
    for lib in pe.imports:
        ln = lib.name.lower()
        if ln in bad_dlls:
            issues.append((os.path.basename(fp), 'forbidden_dll', ln))
        for e in lib.entries:
            if e.name in bad_apis:
                issues.append((os.path.basename(fp), 'forbidden_api', f'{{lib.name}}!{{e.name}}'))

outer_pe = lief.parse(r'{outer_exe}')
print('OUTER_EXE_LIBS:', outer_pe.libraries)
print('CHECKED_COUNT:', len(targets), 'ISSUES:', issues)
sys.exit(1 if issues else 0)
"""
    res = subprocess.run([VENV_XP_PYTHON, "-c", code], capture_output=True, text=True)
    for line in (res.stdout or "").splitlines():
        if "OUTER_EXE_LIBS:" in line or "CHECKED_COUNT:" in line:
            log("  " + line.strip())
    if res.returncode != 0:
        log("PE AUDIT FAILED:\n" + (res.stdout or "") + "\n" + (res.stderr or ""))
        return False
    return True


def sign_and_scan(exe_path):
    from build_and_deploy import try_authenticode_sign
    try_authenticode_sign(exe_path)

    mpcmd_candidates = []
    plat_root = r"C:\ProgramData\Microsoft\Windows Defender\Platform"
    if os.path.isdir(plat_root):
        for sub in sorted(os.listdir(plat_root), reverse=True):
            cand = os.path.join(plat_root, sub, "MpCmdRun.exe")
            if os.path.isfile(cand):
                mpcmd_candidates.append(cand)
                break
    mpcmd_candidates.append(r"C:\Program Files\Windows Defender\MpCmdRun.exe")
    mpcmd = next((p for p in mpcmd_candidates if os.path.isfile(p)), None)
    if mpcmd:
        res = subprocess.run([mpcmd, "-Scan", "-ScanType", "3", "-File", exe_path], capture_output=True, text=True)
        log("  Defender scan: " + ((res.stdout or "") + (res.stderr or "")).strip())


def main():
    if "--cx-worker" in sys.argv:
        _run_cx_freeze_worker()
        return 0

    if os.path.exists(LOG_PATH):
        try:
            os.remove(LOG_PATH)
        except Exception:
            pass

    log("=== BUILDING EASYREMOTE_WINPE.EXE (NT 5.1 / Win7PE + Win8PE + Win10PE + Win11PE) ===")
    verify_winpe_syntax()

    if not os.path.isfile(VENV_XP_PYTHON):
        raise RuntimeError(f"Không tìm thấy môi trường .venv_xp32 tại: {VENV_XP_PYTHON}")

    if os.path.exists(DIST_DIR):
        shutil.rmtree(DIST_DIR, ignore_errors=True)
    os.makedirs(DIST_DIR, exist_ok=True)

    log("[2/7] Đóng gói nhân EasyRemoteWinPE_Core.exe qua .venv_xp32 (cx_Freeze WinXP/Win7PE)...")
    res = subprocess.run([VENV_XP_PYTHON, os.path.abspath(__file__), "--cx-worker"], cwd=ROOT_DIR)
    if res.returncode != 0:
        log(f"ERROR: cx_Freeze worker failed with exit code {res.returncode}")
        return 1

    log("[3/7] Tích hợp UCRT chuẩn NT 5.1 + Tcl/Tk 8.6 + Icon 3D và hạ Subsystem 5.01...")
    bundle_xp_win7pe_runtime(CORE_OUT_DIR)
    patched = 0
    for r, _d, files in os.walk(CORE_OUT_DIR):
        for fn in files:
            if fn.lower().endswith((".exe", ".dll", ".pyd")):
                if patch_pe_subsystem_501(os.path.join(r, fn)):
                    patched += 1
    log(f"  Đã chuẩn hóa Subsystem 5.01 cho {patched} tệp thực thi & thư viện.")

    log("[4/7] Nén toàn bộ nhân WinPE bằng Deflate RFC 1951 (mức 9 + CRC32)...")
    payload_bin = os.path.join(SFX_BUILD_DIR, "payload.bin")
    n_files, raw_sz, comp_sz = pack_deflate_payload(CORE_OUT_DIR, payload_bin)
    log(f"  Đã nén {n_files} tệp: {raw_sz / (1024*1024):.1f} MB -> {comp_sz / (1024*1024):.1f} MB")

    log("[5/7] Biên dịch bộ tự bung 1 file EasyRemote_WinPE.exe thuần Win32 C (/NODEFAULTLIB, Subsystem 5.01)...")
    xp_ico = os.path.join(DIST_DIR, "app_icon_xp.ico")
    ico_for_sfx = xp_ico if os.path.isfile(xp_ico) else os.path.join(ROOT_DIR, "app_icon.ico")
    built_exe = os.path.join(DIST_DIR, OUTPUT_EXE_NAME)
    compile_sfx_single_exe(payload_bin, ico_for_sfx, built_exe)

    log("[6/7] Kiểm toán bảng Import PE & chạy --selftest mô phỏng Win7 PE sạch (CWD=SysWOW64, TEMP cô lập)...")
    if not audit_all_binaries(CORE_OUT_DIR, built_exe):
        return 2

    final_exe = os.path.join(ROOT_DIR, OUTPUT_EXE_NAME)
    shutil.copy2(built_exe, final_exe)

    # Mô phỏng chạy trên máy Win7 PE mới tinh: TEMP trống hoàn toàn, CWD = SysWOW64, PATH chỉ có System32
    test_temp = tempfile.mkdtemp(prefix="win7pe_sim_")
    try:
        sys_root = os.environ.get("SystemRoot", r"C:\Windows")
        sys_cwd = os.path.join(sys_root, "SysWOW64")
        if not os.path.isdir(sys_cwd):
            sys_cwd = os.path.join(sys_root, "System32")
        clean_env = {
            "SystemRoot": sys_root,
            "WINDIR": sys_root,
            "PATH": os.path.join(sys_root, "System32") + os.pathsep + sys_root,
            "TEMP": test_temp,
            "TMP": test_temp,
        }
        st = subprocess.run(
            [final_exe, "--selftest"],
            cwd=sys_cwd,
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=45,
        )
        log("  Selftest stdout: " + (st.stdout or "").strip())
        if st.returncode != 0:
            log("  ERROR Selftest stderr: " + (st.stderr or "").strip())
            return 3
    finally:
        shutil.rmtree(test_temp, ignore_errors=True)

    log("[7/7] Ký số Authenticode SHA256 + DigiCert Timestamp và quét Microsoft Defender...")
    sign_and_scan(final_exe)

    mb = os.path.getsize(final_exe) / (1024.0 * 1024.0)
    log(f"=== HOÀN TẤT: {final_exe} ({mb:.1f} MB) — SẴN SÀNG CHO CẢ WIN7 PE / WIN8 PE / WIN10 PE / WIN11 PE ===")
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
