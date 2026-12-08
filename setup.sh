#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

GITHUB_USER="${REJOIN_GITHUB_USER:-LostInSyntaxx}"
GITHUB_REPO="${REJOIN_GITHUB_REPO:-roblox-auto-rejoin}"
GITHUB_BRANCH="${REJOIN_GITHUB_BRANCH:-main}"

RAW_BASE="https://raw.githubusercontent.com/${GITHUB_USER}/${GITHUB_REPO}/refs/heads/${GITHUB_BRANCH}"

echo "=================================================="
echo "   Roblox Auto Rejoin Manager Installer (Termux)"
echo "=================================================="

echo "[1/4] Updating packages & installing Python, curl, android-tools..."
pkg update -y
pkg install -y python curl
pkg install -y android-tools || true

echo "[2/4] Preparing target directory..."
TARGET_DIR="/storage/emulated/0/Download"
if [ ! -d "$TARGET_DIR" ] || [ ! -w "$TARGET_DIR" ]; then
  if command -v termux-setup-storage >/dev/null 2>&1; then
    echo "Requesting storage permission..."
    termux-setup-storage || true
    sleep 2
  fi
fi

if [ ! -d "$TARGET_DIR" ] || [ ! -w "$TARGET_DIR" ]; then
  TARGET_DIR="$HOME/roblox-auto-rejoin"
  mkdir -p "$TARGET_DIR"
  echo "[INFO] Using fallback directory: $TARGET_DIR"
fi

echo "[3/4] Downloading rejoin.py to $TARGET_DIR..."
TMP_PY="${TARGET_DIR}/rejoin.py.tmp"
if ! curl -fsSL "${RAW_BASE}/rejoin.py" -o "$TMP_PY"; then
  rm -f "$TMP_PY"
  echo "[ERROR] Download failed. Check GITHUB_USER/GITHUB_REPO in setup.sh."
  exit 1
fi

if ! head -n 1 "$TMP_PY" | grep -q "^#!/usr/bin/env python3"; then
  rm -f "$TMP_PY"
  echo "[ERROR] Downloaded file is not a valid Python script (404 or invalid URL)."
  exit 1
fi

mv "$TMP_PY" "${TARGET_DIR}/rejoin.py"
chmod +x "${TARGET_DIR}/rejoin.py"

echo "[4/4] Creating 'rejoin' launcher..."
if [ -n "${PREFIX:-}" ] && [ -d "${PREFIX}/bin" ]; then
  cat > "${PREFIX}/bin/rejoin" <<EOF
#!/data/data/com.termux/files/usr/bin/bash
if su -c id 2>/dev/null | grep -q "uid=0"; then
  exec su -c "export PATH=/system/bin:/system/xbin:/vendor/bin:\$PATH:/data/data/com.termux/files/usr/bin && export TERM=xterm-256color && cd '${TARGET_DIR}' && python ./rejoin.py \"\$*\""
else
  cd "${TARGET_DIR}" && exec python ./rejoin.py "\$@"
fi
EOF
  chmod +x "${PREFIX}/bin/rejoin"
fi

echo ""
echo "=================================================="
echo "   Installation Complete!"
echo "=================================================="
echo "Run this command anytime to open the manager:"
echo ""
echo "  rejoin"
echo ""
echo "Or with Root explicitly:"
echo "  su -c \"export PATH=/system/bin:/system/xbin:/vendor/bin:\$PATH:/data/data/com.termux/files/usr/bin && export TERM=xterm-256color && cd ${TARGET_DIR} && python ./rejoin.py\""
