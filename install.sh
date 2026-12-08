#!/data/data/com.termux/files/usr/bin/bash
set -e

echo "=== ติดตั้ง Roblox Auto Rejoin สำหรับ Termux ==="
pkg update -y
pkg install -y python

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if [ ! -f "config.json" ] && [ -f "config.example.json" ]; then
  cp config.example.json config.json
  echo "[OK] สร้าง config.json จาก config.example.json แล้ว"
fi

echo "กำลังตรวจสอบสิทธิ์ Root (su)..."
if su -c id 2>/dev/null | grep -q "uid=0"; then
  echo "[OK] ได้รับสิทธิ์ Root แล้ว"
else
  echo "[WARN] ยังไม่ได้รับสิทธิ์ Root: กรุณากดอนุญาต (Allow) ในแอป Magisk/SuperSU หรือเปิด Root ใน Cloud Phone ก่อนใช้งาน"
fi

echo ""
echo "ขั้นตอนถัดไป:"
echo "  1. ตั้งค่าแมพ/เซิร์ฟวี: python rejoin.py --setup"
echo "  2. ตรวจสอบความพร้อม:  python rejoin.py --check"
echo "  3. เริ่ม Auto Rejoin:   python rejoin.py"
