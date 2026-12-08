# Roblox Auto Rejoin Manager (Termux + Android Root / Cloud Phone)

ใช้งานแบบ 3 ขั้นตอนสั้นๆ พร้อมหน้าเมนู Manager ใน Termux รองรับทั้งจอเดียวและหลายแอปโคลน (Auto-Scan แพ็กเกจ, Live Dashboard, Presence API, Log Error Detection, Anti-AFK, Discord Webhook)

---

## วิธีติดตั้งและใช้งาน (3 ขั้นตอน)

> **สำคัญ:** ดาวน์โหลดแอป **Termux** จาก [F-Droid](https://f-droid.org/en/packages/com.termux/) หรือ [GitHub Releases](https://github.com/termux/termux-app/releases) เท่านั้น และเปิดสิทธิ์ **Root** ให้ Termux (Magisk / Cloud Phone เช่น UgPhone, Redfinger, LDCloud)

### ขั้นตอนที่ 1
```bash
termux-change-repo
```
*(กด OK เลือก Mirror ที่ใกล้หรือค่าเริ่มต้น เพื่อให้อัปเดตแพ็กเกจ Termux ได้ปกติ)*

### ขั้นตอนที่ 2
*(ตั้งค่าพร้อมใช้งานสำหรับ GitHub `LostInSyntaxx/roblox-auto-rejoin` แล้ว)*
```bash
curl -Ls https://raw.githubusercontent.com/LostInSyntaxx/roblox-auto-rejoin/refs/heads/main/setup.sh | bash
```

### ขั้นตอนที่ 3 (เอาไว้รันทุกครั้งเวลาใช้งาน)
```bash
su -c "export PATH=$PATH:/data/data/com.termux/files/usr/bin && export TERM=xterm-256color && cd /storage/emulated/0/Download && python ./rejoin.py"
```
*(หรือพิมพ์คำสั่งลัด `rejoin` ที่ตัวติดตั้งสร้างไว้ให้)*

---

## วิธีอัปโหลดขึ้น GitHub ของตัวเอง (เพื่อให้ใช้ลิงก์ `curl -Ls ... | bash` ได้ทันที)

1. สร้าง Repository ใหม่บน GitHub (แบบ Public) ชื่อ `roblox-auto-rejoin` (Branch `main`)
2. เปิดไฟล์ [setup.sh](setup.sh) แก้บรรทัดที่ 5 (ปัจจุบันตั้งไว้เป็น `LostInSyntaxx` แล้ว):
   ```bash
   GITHUB_USER="${REJOIN_GITHUB_USER:-LostInSyntaxx}"
   ```
   หากต้องการใช้บัญชีอื่น ให้เปลี่ยน `LostInSyntaxx` เป็นชื่อผู้ใช้ GitHub ของคุณ
3. อัปโหลดไฟล์ `setup.sh` และ `rejoin.py` ขึ้นไปที่ Root ของ Repository นั้น
4. หลังจากนั้นคุณและเพื่อนสามารถใช้คำสั่ง `curl -Ls https://raw.githubusercontent.com/<ชื่อผู้ใช้ของคุณ>/roblox-auto-rejoin/refs/heads/main/setup.sh | bash` ติดตั้งจาก Termux ได้เลย

---

## เมนูภายใน Manager (`python ./rejoin.py`)

- **[1] เริ่ม Auto Rejoin (Live Dashboard)** — แสดงสถานะทุกจอแบบเรียลไทม์ (แพ็กเกจ, Presence, Uptime, จำนวนครั้งที่ Rejoin, RAM คงเหลือ, สถานะเน็ต, เหตุการณ์ล่าสุด) พร้อม `termux-wake-lock`
- **[2] สแกนหาแอป Roblox / แอปโคลน** — รัน `pm list packages` หาแอป Roblox และแอปโคลนทั้งหมดในเครื่องอัตโนมัติ เลือกเปิด/ปิดทีละจอได้
- **[3] ตั้งค่าแมพ / ลิงก์เซิร์ฟวี** — มีแมพยอดนิยมให้เลือกหรือใส่ `Place ID` / `Private Server URL` (`/games/...?privateServerLinkCode=...` หรือ `/share?code=...&type=Server`)
- **[4] ตั้งค่า Username & Discord Webhook** — เช็กสถานะ `InGame` ผ่าน Roblox Presence API โดย**ไม่ต้องใช้รหัสผ่านหรือ `.ROBLOSECURITY` Cookie**, แจ้งเตือน Discord แบบ **Embed + แนบภาพหน้าจอ (`screencap`)**, ส่งรายงาน **Heartbeat** อัตโนมัติทุก X นาที พร้อมปุ่มทดสอบส่ง Webhook
- **[5] ตั้งค่าระบบเสริม (ตรวจจับ / แคช / เน็ต)** — ปรับ Check Interval, Grace Period, Foreground Check, Log Error Check, Screen Freeze (`screencap`), Scheduled Restart, Anti-AFK Tap, **Auto-Clear Cache + Low RAM Trim**, **เช็กอินเทอร์เน็ตก่อน Rejoin (Backoff)** และ **Log Rotation** จำกัดขนาดไฟล์ log อัตโนมัติ
- **[6] ตรวจสอบความพร้อม & ทดสอบเปิดเกม**
- **[7] อัปเดตสคริปต์จาก GitHub**
- **[8] ตั้งค่าโหมด Root / ADB** — สลับระหว่างโหมด `root` และ `adb` (สำหรับ Emulator / VSPhone / มือถือไม่รูท), สแกนพอร์ต ADB อัตโนมัติ, `adb connect`, และจับคู่ Wireless Debugging (`adb pair`)

---

## สำหรับผู้ใช้ VSPhone (แก้ `No su program found`)

1. เข้า **Toolbox / Settings** ของ **VSPhone** -> เปิดสวิตช์ **Root / Magisk**
2. **รีบูต (Reboot) เครื่อง VSPhone 1 รอบ** (สำคัญมาก — ถ้าไม่รีบูตไฟล์ `su` จะยังไม่ถูกสร้าง)
3. หลังเปิดเครื่องใหม่ ให้ดูว่ามีแอป **Magisk** บนหน้าจอ แล้วเปิด **Termux** พิมพ์ `su -c id` เพื่อกด **Grant / Allow** ในหน้าต่างแจ้งเตือนสิทธิ์ Superuser
4. *(แนะนำสำหรับ Roblox)* ในแอป **Magisk -> Settings -> เปิด Zygisk / Configure DenyList** แล้วติ๊ก **Roblox** เพื่อกันเกมเด้งจากการตรวจจับ Root

---

## สำหรับ Emulator (LDPlayer / MuMu / BlueStacks / Nox) หรือมือถือไม่รูท (โหมด ADB)

หากเครื่องไม่มี `su` สามารถใช้คำสั่ง `rejoin` ได้เลย (ไม่ต้องพิมพ์ `su -c`) แล้วเข้าเมนู **[8] ตั้งค่าโหมด Root / ADB**:
- **LDPlayer / Nox:** เปิด `Settings -> Other -> ADB debugging`
- **MuMu:** เปิด `Settings -> Other -> Enable ADB debugging`
- **BlueStacks 5:** เปิด `Settings -> Advanced -> Enable Android Debug Bridge (ADB)`
- จากนั้นใน Termux พิมพ์ `rejoin` -> เมนู `[8]` -> เลือก `[3] เชื่อมต่อ ADB อัตโนมัติ` (หรือ `[4] adb connect <IP:PORT>`)
- *(หรือสามารถรัน `python rejoin.py --mode adb` จาก PowerShell บน Windows โดยตรงเพื่อคุม Emulator ทุกจอได้เลย)*

---

## คำสั่ง CLI สำหรับรันอัตโนมัติ (ข้ามเมนู)

- `python ./rejoin.py --menu` — เปิดหน้าเมนู Manager (ค่าเริ่มต้น)
- `python ./rejoin.py --start` — ข้ามเมนูและเริ่ม Live Dashboard ทันที
- `python ./rejoin.py --check` — ตรวจเช็กสิทธิ์ Root, แพ็กเกจ, URI และ Presence API
- `python ./rejoin.py --test-launch` — ทดสอบปิดและเปิดเกมทันที 1 ครั้ง
- `python ./rejoin.py --setup` — ตั้งค่าแบบตอบคำถามย่อ

---

## แก้ปัญหาเบื้องต้น

- **ติดสิทธิ์เข้าถึง `/storage/emulated/0/Download`:** รัน `termux-setup-storage` แล้วกด Allow จากนั้นรันขั้นตอนที่ 2 ใหม่ (หรือตัวติดตั้งจะย้ายไปเก็บใน `~/roblox-auto-rejoin` ให้อัตโนมัติ)
- **รันหลายแอปโคลนพร้อมกัน:** เมื่อเปิดใช้งานมากกว่า 1 แพ็กเกจ ระบบจะปิด `check_foreground` ให้อัตโนมัติ เพื่อไม่ให้ตัวที่อยู่เบื้องหลังโดนสั่งรีสตาร์ทซ้ำ
- **ลิงก์ `/share?code=...` เปิดเข้าเบราว์เซอร์:** ตั้งค่า Android Settings -> Apps -> Roblox -> Open by default -> เปิด **Open supported links**
