#!/bin/bash
echo "Build Easy Remote Desktop for Linux"
pip install pyinstaller
pip install -r ../requirements.txt

# Create a modified spec for Linux
cat << 'EOF' > app_linux.spec
# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all, collect_submodules

ctk_datas, ctk_binaries, ctk_hiddenimports = [], [], []
try:
    ctk_datas, ctk_binaries, ctk_hiddenimports = collect_all('customtkinter')
except Exception:
    pass

pil_hiddenimports = []
try:
    pil_hiddenimports = collect_submodules('PIL')
except Exception:
    pass

a = Analysis(
    ['../app.py'],
    pathex=['..'],
    binaries=ctk_binaries,
    datas=ctk_datas,
    hiddenimports=[
        'cv2', 'numpy', 'pygame', 'pynput', 'pyperclip', 'psutil',
        'PIL', 'PIL.Image', 'PIL.ImageDraw', 'PIL.ImageTk', 'PIL._tkinter_finder', 'PIL._imagingtk',
        'customtkinter', 'gui.ctk_ui', 'gui.linux_ui', 'gui.host_ui',
        'os_utils.system', 'os_utils.linux_system',
        'os_utils.ui', 'os_utils.linux_ui',
        'os_utils.linux_input', 'os_utils.linux_clipboard',
    ] + ctk_hiddenimports + pil_hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['win32api', 'win32con', 'win32gui', 'win32security', 'win32event', 'win32service', 'win32serviceutil', 'win32com', 'gi.repository.GLibUnix'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='EasyRemoteDesktop',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    contents_directory='app_internal',
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='EasyRemoteDesktop',
)
EOF

pyinstaller app_linux.spec --clean 2>&1 | grep -v "GLibUnix" | grep -v "g-irepository-error-quark" | grep -v "PyInstaller/isolated/_child.py" | grep -v "PyInstaller/utils/hooks/gi.py" | grep -v "output = function(\*args, \*\*kwargs)" | grep -v "repo.require(module, version"
echo "Build finished. Output is in linux_deploy/dist/"
