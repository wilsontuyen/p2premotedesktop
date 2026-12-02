#!/bin/bash
# Build EasyRemoteDesktop-x86_64.AppImage  (RUN ON LINUX x86_64, from any directory)
# Requires: python3, pip, wget (and libfuse2 to run AppImage; or uses --appimage-extract-and-run)
set -e
cd "$(dirname "$0")"
ROOT="$(cd .. && pwd)"

# 1. PyInstaller build (reuses build.sh)
sed -i 's/\r$//' build.sh
bash build.sh
BIN_DIR="dist/EasyRemoteDesktop"
[ -f "$BIN_DIR/EasyRemoteDesktop" ] || { echo "Build failed: binary not found"; exit 1; }

# 2. Assemble AppDir
APPDIR="EasyRemoteDesktop.AppDir"
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/bin"
cp -r "$BIN_DIR"/* "$APPDIR/usr/bin/"
cp "$ROOT/app_icon.png" "$APPDIR/usr/bin/"
cp -r "$ROOT/lang" "$APPDIR/usr/bin/"
cp "$ROOT/linux_service_loop.py" "$APPDIR/usr/bin/" 2>/dev/null || true
cp "$ROOT/app_icon.png" "$APPDIR/easyremotedesktop.png"

cat > "$APPDIR/AppRun" <<'EOF'
#!/bin/bash
HERE="$(dirname "$(readlink -f "$0")")"
cd "$HERE/usr/bin"
exec "$HERE/usr/bin/EasyRemoteDesktop" "$@"
EOF
chmod +x "$APPDIR/AppRun"

cat > "$APPDIR/easyremotedesktop.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Easy Remote Desktop
Exec=EasyRemoteDesktop
Icon=easyremotedesktop
Categories=Network;RemoteAccess;
Terminal=false
EOF

# 3. Package with appimagetool
if [ ! -x appimagetool ]; then
  wget -q -O appimagetool https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage
  chmod +x appimagetool
fi
ARCH=x86_64 ./appimagetool --appimage-extract-and-run "$APPDIR" "$ROOT/EasyRemoteDesktop-x86_64.AppImage"
echo "Done: $ROOT/EasyRemoteDesktop-x86_64.AppImage"
