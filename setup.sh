#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

# แก้ 3 บรรทัดนี้ให้ตรงกับ GitHub Repo ของคุณ
GITHUB_USER="${REJOIN_GITHUB_USER:-LostInSyntaxx}"
GITHUB_REPO="${REJOIN_GITHUB_REPO:-roblox-auto-rejoin}"
GITHUB_BRANCH="${REJOIN_GITHUB_BRANCH:-main}"

RAW_BASE="https://raw.githubusercontent.com/${GITHUB_USER}/${GITHUB_REPO}/refs/heads/${GITHUB_BRANCH}"

echo "=================================================="
echo "   ติดตั้ง Roblox Auto Rejoin Manager (Termux)"
echo "=================================================="

echo "[1/4] อัปเดตและติดตั้ง Python + curl + android-tools..."
pkg update -y
pkg install -y python curl
pkg install -y android-tools || true

echo "[2/4] เตรียมโฟลเดอร์สำหรับเก็บสคริปต์..."
TARGET_DIR="/storage/emulated/0/Download"
if [ ! -d "$TARGET_DIR" ] || [ ! -w "$TARGET_DIR" ]; then
  if command -v termux-setup-storage >/dev/null 2>&1; then
    echo "กำลังขอสิทธิ์เข้าถึงพื้นที่เก็บข้อมูล (Storage)..."
    termux-setup-storage || true
    sleep 2
  fi
fi

if [ ! -d "$TARGET_DIR" ] || [ ! -w "$TARGET_DIR" ]; then
  TARGET_DIR="$HOME/roblox-auto-rejoin"
  mkdir -p "$TARGET_DIR"
  echo "[INFO] ใช้โฟลเดอร์สำรอง: $TARGET_DIR"
fi

echo "[3/4] ดาวน์โหลด rejoin.py ไปยัง $TARGET_DIR..."
TMP_PY="${TARGET_DIR}/rejoin.py.tmp"
if ! curl -fsSL "${RAW_BASE}/rejoin.py" -o "$TMP_PY"; then
  rm -f "$TMP_PY"
  echo "[ERROR] ดาวน์โหลดไม่สำเร็จ กรุณาตรวจสอบ GITHUB_USER/GITHUB_REPO ใน setup.sh"
  exit 1
fi

if ! head -n 1 "$TMP_PY" | grep -q "^#!/usr/bin/env python3"; then
  rm -f "$TMP_PY"
  echo "[ERROR] ไฟล์ที่ดาวน์โหลดไม่ใช่สคริปต์ Python ที่ถูกต้อง (อาจติดหน้า 404)"
  exit 1
fi

mv "$TMP_PY" "${TARGET_DIR}/rejoin.py"
chmod +x "${TARGET_DIR}/rejoin.py"

echo "[4/4] สร้างคำสั่งลัด..."
if [ -n "${PREFIX:-}" ] && [ -d "${PREFIX}/bin" ]; then
  cat > "${PREFIX}/bin/rejoin" <<EOF
#!/data/data/com.termux/files/usr/bin/bash
if su -c id 2>/dev/null | grep -q "uid=0"; then
  exec su -c "export PATH=\$PATH:/data/data/com.termux/files/usr/bin && export TERM=xterm-256color && cd '${TARGET_DIR}' && python ./rejoin.py \"\$*\""
else
  cd "${TARGET_DIR}" && exec python ./rejoin.py "\$@"
fi
EOF
  chmod +x "${PREFIX}/bin/rejoin"
fi

echo ""
echo "=================================================="
echo "   ติดตั้งเสร็จสมบูรณ์!"
echo "=================================================="
echo "พิมพ์คำสั่งนี้เพื่อเปิดโปรแกรม (รองรับทั้ง Root และโหมด ADB ไม่ใช้ Root):"
echo ""
echo "  rejoin"
echo ""
echo "หรือสำหรับเครื่องที่เปิด Root แล้ว:"
echo "  su -c \"export PATH=\$PATH:/data/data/com.termux/files/usr/bin && export TERM=xterm-256color && cd ${TARGET_DIR} && python ./rejoin.py\""
