#!/usr/bin/env python3
"""Roblox Auto Rejoin Manager for Rooted Android / Cloud Phones (Termux & ADB).

Zero external dependencies (Python 3.8+ standard library only).
"""

import argparse
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple


DEFAULT_USER_AGENT = "Mozilla/5.0 (Linux; Android 12) RobloxAutoRejoin/1.0"

POPULAR_GAMES: List[Tuple[str, str]] = [
    ("Blox Fruits", "2753915549"),
    ("Pet Simulator 99", "8737899170"),
    ("Fisch", "16732694052"),
    ("Anime Vanguards", "16146832113"),
    ("Grow a Garden", "126884695634066"),
    ("Brookhaven RP", "4924922222"),
]

DEFAULT_ACCOUNT: Dict[str, Any] = {
    "package_name": "com.roblox.client",
    "enabled": True,
    "label": "Main",
    "place_id": "",
    "private_server_url": "",
    "username": "",
    "user_id": 0,
}

DEFAULT_CONFIG: Dict[str, Any] = {
    "mode": "root",
    "adb_serial": "",
    "package_name": "com.roblox.client",
    "place_id": "",
    "private_server_url": "",
    "username": "",
    "user_id": 0,
    "accounts": [],
    "update_url": "",
    "check_interval_seconds": 10,
    "presence_check_interval_seconds": 30,
    "presence_offline_strikes": 2,
    "join_grace_period_seconds": 75,
    "startup_process_grace_seconds": 15,
    "relaunch_delay_seconds": 4,
    "check_foreground": True,
    "enable_log_detection": True,
    "enable_freeze_detection": False,
    "freeze_timeout_seconds": 180,
    "max_uptime_minutes": 0,
    "anti_afk_interval_seconds": 0,
    "anti_afk_tap_x": 500,
    "anti_afk_tap_y": 500,
    "discord_webhook_url": "",
    "log_file": "rejoin.log",
}

DISCONNECT_LOG_PATTERNS: List[Tuple[str, re.Pattern]] = [
    (
        "Roblox Error Code",
        re.compile(
            r"Error Code:\s*(266|267|268|272|277|278|279|291|292|524|529)\b",
            re.IGNORECASE,
        ),
    ),
    ("Connection lost", re.compile(r"Connection lost", re.IGNORECASE)),
    ("Disconnected from game", re.compile(r"Disconnected from game", re.IGNORECASE)),
    ("Client:Disconnect", re.compile(r"Client:Disconnect", re.IGNORECASE)),
    (
        "Lost connection to the game server",
        re.compile(r"Lost connection to the game server", re.IGNORECASE),
    ),
    (
        "You were kicked from this experience",
        re.compile(r"You were kicked from this experience", re.IGNORECASE),
    ),
    ("Same account launched", re.compile(r"Same account launched", re.IGNORECASE)),
    (
        "Failed to connect to the Game",
        re.compile(r"Failed to connect to the Game", re.IGNORECASE),
    ),
]


class Ansi:
    """ANSI escape helpers for Termux TUI."""

    RESET = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    RED = "\033[91m"
    GREEN = "\033[92m"
    YELLOW = "\033[93m"
    BLUE = "\033[94m"
    CYAN = "\033[96m"
    WHITE = "\033[97m"


def build_launch_uri(place_id: Any = "", private_server_url: str = "") -> str:
    """Build an Android VIEW intent URI for joining a Roblox place or private server."""
    pid_str = str(place_id).strip() if place_id is not None else ""
    vip_str = str(private_server_url).strip() if private_server_url is not None else ""

    if vip_str:
        if vip_str.lower().startswith("roblox://"):
            return vip_str

        parsed = urllib.parse.urlparse(vip_str)
        query = urllib.parse.parse_qs(parsed.query)
        link_codes = query.get("privateServerLinkCode") or query.get("linkCode")
        if link_codes and link_codes[0].strip():
            code = link_codes[0].strip()
            path_match = re.search(r"/games/(\d+)", parsed.path or "")
            resolved_pid = path_match.group(1) if path_match else (pid_str if pid_str.isdigit() else "")
            if resolved_pid:
                return f"roblox://placeId={resolved_pid}&linkCode={code}"

        return vip_str

    if pid_str.isdigit():
        return f"roblox://placeId={pid_str}"

    raise ValueError("ต้องระบุ place_id หรือ private_server_url อย่างน้อย 1 อย่าง")


def normalize_accounts(cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Return normalized account entries from `accounts` list or legacy flat fields."""
    raw_accounts = cfg.get("accounts")
    if isinstance(raw_accounts, list) and len(raw_accounts) > 0:
        normalized: List[Dict[str, Any]] = []
        for idx, item in enumerate(raw_accounts):
            if not isinstance(item, dict):
                continue
            entry = dict(DEFAULT_ACCOUNT)
            entry.update(item)
            entry["package_name"] = str(entry.get("package_name") or "com.roblox.client").strip()
            if not str(entry.get("label") or "").strip():
                entry["label"] = f"Account-{idx + 1}"
            normalized.append(entry)
        if normalized:
            return normalized

    fallback = dict(DEFAULT_ACCOUNT)
    fallback.update(
        {
            "package_name": str(cfg.get("package_name") or "com.roblox.client").strip(),
            "enabled": True,
            "label": str(cfg.get("username") or "Main").strip() or "Main",
            "place_id": str(cfg.get("place_id") or "").strip(),
            "private_server_url": str(cfg.get("private_server_url") or "").strip(),
            "username": str(cfg.get("username") or "").strip(),
            "user_id": int(cfg.get("user_id", 0) or 0),
        }
    )
    return [fallback]


def _default_is_root() -> bool:
    geteuid = getattr(os, "geteuid", None)
    if callable(geteuid):
        try:
            return geteuid() == 0
        except OSError:
            return False
    return False


class Logger:
    """Writes timestamped logs to stdout (optional) and a log file."""

    def __init__(self, log_path: Optional[Path] = None, echo_stdout: bool = True) -> None:
        self.log_path = log_path
        self.echo_stdout = echo_stdout

    def log(self, message: str, level: str = "INFO") -> None:
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        line = f"[{ts}] [{level}] {message}"
        if self.echo_stdout:
            print(line, flush=True)
        if self.log_path is not None:
            try:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                with self.log_path.open("a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
            except OSError:
                pass


class ShellRunner:
    """Executes Android shell commands via sh/su (Termux root) or adb shell."""

    def __init__(
        self,
        mode: str = "root",
        adb_serial: str = "",
        timeout: int = 15,
        is_root_fn: Optional[Callable[[], bool]] = None,
    ) -> None:
        self.mode = mode.strip().lower()
        self.adb_serial = adb_serial.strip()
        self.timeout = timeout
        self.is_root_fn = _default_is_root if is_root_fn is None else is_root_fn

    def _build_command(self, cmd: str) -> List[str]:
        if self.mode == "root":
            if self.is_root_fn():
                return ["sh", "-c", cmd]
            return ["su", "-c", cmd]
        if self.mode == "adb":
            base = ["adb"]
            if self.adb_serial:
                base.extend(["-s", self.adb_serial])
            base.extend(["shell", cmd])
            return base
        raise ValueError(f"Unsupported mode: {self.mode!r} (expected 'root' or 'adb')")

    def run(self, cmd: str, timeout: Optional[int] = None) -> Tuple[int, str, str]:
        args = self._build_command(cmd)
        effective_timeout = self.timeout if timeout is None else timeout
        try:
            proc = subprocess.run(
                args,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=effective_timeout,
            )
            return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
        except FileNotFoundError as exc:
            return -1, "", f"Command not found: {exc}"
        except subprocess.TimeoutExpired:
            return -1, "", f"Command timed out after {effective_timeout}s"
        except OSError as exc:
            return -1, "", f"OS error: {exc}"

    def check_access(self) -> Tuple[bool, str]:
        rc, out, err = self.run("id")
        combined = out or err
        if self.mode == "root":
            return (rc == 0 and "uid=0" in out), combined
        if rc == 0 and "uid=" in out:
            return True, combined
        if not combined or "no devices" in combined.lower() or "device offline" in combined.lower():
            hint = "ไม่พบอุปกรณ์ ADB — ใช้เมนู [8] เพื่อเชื่อมต่อ ADB"
            return False, f"{hint} ({combined})" if combined else hint
        return False, combined


EMULATOR_ADB_TARGETS: List[str] = [
    "127.0.0.1:5555",
    "10.0.2.2:5555",
    "127.0.0.1:16384",
    "127.0.0.1:62001",
]


def parse_adb_devices(output: str) -> List[Tuple[str, str]]:
    """Parse `adb devices` stdout into [(serial, state), ...]."""
    devices: List[Tuple[str, str]] = []
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line or line.lower().startswith("list of devices"):
            continue
        parts = line.split()
        if len(parts) >= 2:
            devices.append((parts[0], parts[1]))
    return devices


def _run_adb_cli(args: List[str], timeout: int = 10) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(
            ["adb"] + args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except FileNotFoundError:
        return -1, "", "ไม่พบคำสั่ง adb (กรุณารัน pkg install android-tools -y ใน Termux)"
    except subprocess.TimeoutExpired:
        return -1, "", f"คำสั่ง adb เกินเวลา {timeout} วินาที"
    except OSError as exc:
        return -1, "", str(exc)


def list_adb_devices(timeout: int = 10) -> List[Tuple[str, str]]:
    rc, out, _ = _run_adb_cli(["devices"], timeout=timeout)
    if rc != 0 or not out:
        return []
    return parse_adb_devices(out)


def adb_connect(target: str, timeout: int = 10) -> Tuple[bool, str]:
    clean = target.strip()
    if not clean:
        return False, "กรุณาระบุ IP:PORT"
    rc, out, err = _run_adb_cli(["connect", clean], timeout=timeout)
    msg = (out or err).strip()
    lower = msg.lower()
    ok = rc == 0 and (
        "connected to" in lower or "already connected" in lower
    ) and "unable to" not in lower and "failed" not in lower
    return ok, msg


def adb_pair(target: str, pair_code: str, timeout: int = 15) -> Tuple[bool, str]:
    clean_target = target.strip()
    clean_code = pair_code.strip()
    if not clean_target or not clean_code:
        return False, "กรุณาระบุ IP:PORT และรหัสจับคู่ให้ครบ"
    rc, out, err = _run_adb_cli(["pair", clean_target, clean_code], timeout=timeout)
    msg = (out or err).strip()
    ok = rc == 0 and "successfully paired" in msg.lower()
    return ok, msg


def auto_connect_adb(targets: Optional[List[str]] = None) -> List[str]:
    """Return already-connected ADB serials or try connecting common emulator ADB ports."""
    existing = [serial for serial, state in list_adb_devices() if state == "device"]
    if existing:
        return existing

    for target in (EMULATOR_ADB_TARGETS if targets is None else targets):
        ok, _ = adb_connect(target, timeout=5)
        if ok:
            break

    return [serial for serial, state in list_adb_devices() if state == "device"]


def scan_roblox_packages(shell: ShellRunner) -> List[str]:
    """Scan installed Android packages for Roblox and cloned Roblox clients."""
    rc, out, _ = shell.run("pm list packages")
    if rc != 0 or not out:
        return []

    found: List[str] = []
    seen = set()
    for raw_line in out.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        pkg = line[len("package:") :].strip() if line.startswith("package:") else line
        lower = pkg.lower()
        if ("roblox" in lower or "rbx" in lower) and pkg not in seen:
            seen.add(pkg)
            found.append(pkg)

    found.sort(key=lambda name: (0 if name == "com.roblox.client" else 1, name.lower()))
    return found


class RobloxApiClient:
    """Public Roblox HTTP API + Discord webhook client (no .ROBLOSECURITY cookie needed)."""

    def __init__(self, timeout: int = 10, user_agent: str = DEFAULT_USER_AGENT) -> None:
        self.timeout = timeout
        self.user_agent = user_agent

    def _post_json(self, url: str, payload: Dict[str, Any]) -> Tuple[int, Any]:
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": self.user_agent,
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            status = getattr(resp, "status", 200)
            raw = resp.read().decode("utf-8", errors="replace").strip()
            data = json.loads(raw) if raw else {}
            return status, data

    def resolve_username(self, username: str) -> Optional[int]:
        clean = username.strip()
        if not clean:
            return None
        try:
            _, data = self._post_json(
                "https://users.roblox.com/v1/usernames/users",
                {"usernames": [clean], "excludeBannedUsers": False},
            )
            entries = data.get("data") or []
            if entries and "id" in entries[0]:
                return int(entries[0]["id"])
        except (urllib.error.URLError, ValueError, KeyError, OSError):
            return None
        return None

    def get_user_presence(self, user_id: int) -> Optional[int]:
        """Return userPresenceType: 0=Offline, 1=Online, 2=InGame, 3=InStudio, or None on error."""
        if not user_id or int(user_id) <= 0:
            return None
        try:
            _, data = self._post_json(
                "https://presence.roblox.com/v1/presence/users",
                {"userIds": [int(user_id)]},
            )
            presences = data.get("userPresences") or []
            if presences and "userPresenceType" in presences[0]:
                return int(presences[0]["userPresenceType"])
        except (urllib.error.URLError, ValueError, KeyError, OSError):
            return None
        return None

    def send_discord_webhook(self, webhook_url: str, message: str) -> bool:
        url = webhook_url.strip()
        if not url:
            return False
        try:
            status, _ = self._post_json(url, {"content": message})
            return 200 <= status < 300
        except (urllib.error.URLError, ValueError, OSError):
            return False


class RobloxClientMonitor:
    """Monitors and restarts a Roblox Android client package via ShellRunner."""

    def __init__(
        self,
        shell: ShellRunner,
        package_name: str,
        launch_uri: str,
        relaunch_delay_seconds: float = 4.0,
        freeze_timeout_seconds: float = 180.0,
        tap_x: int = 500,
        tap_y: int = 500,
        sleep_fn: Callable[[float], None] = time.sleep,
        logger: Optional[Logger] = None,
    ) -> None:
        self.shell = shell
        self.package_name = package_name.strip()
        self.launch_uri = launch_uri
        self.relaunch_delay_seconds = float(relaunch_delay_seconds)
        self.freeze_timeout_seconds = float(freeze_timeout_seconds)
        self.tap_x = int(tap_x)
        self.tap_y = int(tap_y)
        self.sleep_fn = sleep_fn
        self.logger = logger

        self._last_log_file: Optional[str] = None
        self._last_log_lines: int = 0
        self._last_screen_hash: Optional[str] = None
        self._last_screen_change_at: Optional[float] = None

    def _log(self, message: str, level: str = "INFO") -> None:
        if self.logger is not None:
            self.logger.log(f"[{self.package_name}] {message}", level=level)

    def _log_dirs(self) -> List[str]:
        pkg = self.package_name
        return [
            f"/data/data/{pkg}/files/appData/logs",
            f"/data/user/0/{pkg}/files/appData/logs",
            f"/storage/emulated/0/Android/data/{pkg}/files/appData/logs",
        ]

    def is_package_installed(self) -> bool:
        rc, out, _ = self.shell.run(f"pm path {shlex.quote(self.package_name)}")
        return rc == 0 and "package:" in out

    def is_process_running(self) -> bool:
        rc, out, _ = self.shell.run(f"pidof {shlex.quote(self.package_name)}")
        if rc != 0 or not out:
            return False
        return any(token.isdigit() for token in out.split())

    def _matches_package_line(self, line: str) -> bool:
        pkg = self.package_name
        return f"{pkg}/" in line or f"{pkg} " in line or line.rstrip().endswith(pkg)

    def is_in_foreground(self) -> bool:
        _, act_out, _ = self.shell.run("dumpsys activity activities")
        matched_lines: List[str] = []

        if act_out:
            for key in ("topResumedActivity", "mResumedActivity", "ResumedActivity"):
                lines = [ln for ln in act_out.splitlines() if key in ln]
                if lines:
                    matched_lines = lines
                    break

        if not matched_lines:
            _, win_out, _ = self.shell.run("dumpsys window")
            if win_out:
                for key in ("mCurrentFocus", "mFocusedApp"):
                    lines = [ln for ln in win_out.splitlines() if key in ln and "null" not in ln.lower()]
                    if lines:
                        matched_lines = lines
                        break

            if not act_out and not win_out:
                return True

        if not matched_lines:
            return True

        return any(self._matches_package_line(line) for line in matched_lines)

    def _find_latest_log_file(self) -> Optional[str]:
        quoted_dirs = " ".join(shlex.quote(d) for d in self._log_dirs())
        cmd = (
            f"for d in {quoted_dirs}; do "
            'if [ -d "$d" ]; then '
            'f=$(ls -t "$d"/*.log 2>/dev/null | head -n 1); '
            'if [ -n "$f" ]; then echo "$f"; break; fi; '
            "fi; done"
        )
        rc, out, _ = self.shell.run(cmd)
        if rc == 0 and out:
            first = out.splitlines()[0].strip()
            return first or None
        return None

    def _count_file_lines(self, file_path: str) -> int:
        rc, out, _ = self.shell.run(f"wc -l < {shlex.quote(file_path)}")
        if rc == 0 and out:
            token = out.strip().split()[0]
            if token.isdigit():
                return int(token)
        return 0

    def snapshot_log_baseline(self) -> None:
        latest = self._find_latest_log_file()
        if latest:
            self._last_log_file = latest
            self._last_log_lines = self._count_file_lines(latest)
        else:
            self._last_log_file = None
            self._last_log_lines = 0

    def check_log_disconnect(self) -> Optional[str]:
        latest = self._find_latest_log_file()
        if not latest:
            return None

        total_lines = self._count_file_lines(latest)
        if total_lines <= 0:
            return None

        if latest != self._last_log_file:
            start_line = 1
        elif total_lines <= self._last_log_lines:
            self._last_log_lines = total_lines
            return None
        else:
            start_line = self._last_log_lines + 1

        rc, out, _ = self.shell.run(
            f"sed -n '{start_line},$p' {shlex.quote(latest)}"
        )
        self._last_log_file = latest
        self._last_log_lines = total_lines

        if rc != 0 or not out:
            return None

        for line in out.splitlines():
            for label, pattern in DISCONNECT_LOG_PATTERNS:
                match = pattern.search(line)
                if match:
                    return f"Log ตรวจพบหลุดจากเกม ({label}: {match.group(0)})"
        return None

    def reset_freeze_timer(self, now: Optional[float] = None) -> None:
        self._last_screen_hash = None
        self._last_screen_change_at = now

    def check_screen_freeze(self, now: float) -> Optional[str]:
        rc, out, _ = self.shell.run(
            "screencap | (md5sum 2>/dev/null || sha256sum)"
        )
        if rc != 0 or not out:
            return None
        digest = out.strip().split()[0]
        if not digest:
            return None

        if self._last_screen_hash is None or digest != self._last_screen_hash:
            self._last_screen_hash = digest
            self._last_screen_change_at = now
            return None

        if self._last_screen_change_at is not None:
            frozen_for = now - self._last_screen_change_at
            if frozen_for >= self.freeze_timeout_seconds:
                return f"หน้าจอค้างไม่เปลี่ยนแปลงนาน {int(frozen_for)} วินาที"
        return None

    def send_anti_afk_tap(self) -> bool:
        rc, _, _ = self.shell.run(f"input tap {self.tap_x} {self.tap_y}")
        return rc == 0

    def relaunch(self, reason: str) -> bool:
        pkg_q = shlex.quote(self.package_name)
        uri_q = shlex.quote(self.launch_uri)

        self._log(f"กำลังรีสตาร์ท Roblox ({reason})...")
        self.shell.run(f"am force-stop {pkg_q}")

        if self.relaunch_delay_seconds > 0:
            self.sleep_fn(self.relaunch_delay_seconds)

        self.shell.run("input keyevent KEYCODE_WAKEUP")

        cmd_with_pkg = (
            f"am start -p {pkg_q} -a android.intent.action.VIEW -d {uri_q}"
        )
        rc, out, err = self.shell.run(cmd_with_pkg)
        combined = f"{out}\n{err}"
        if rc != 0 or "Error:" in combined:
            self._log(
                "am start แบบระบุ -p ไม่สำเร็จ กำลังลองเปิด URI โดยตรง...",
                level="WARN",
            )
            cmd_fallback = f"am start -a android.intent.action.VIEW -d {uri_q}"
            rc, out, err = self.shell.run(cmd_fallback)
            combined = f"{out}\n{err}"

        ok = rc == 0 and "Error:" not in combined
        if ok:
            self._log("เปิด Roblox เข้าแมพเรียบร้อยแล้ว")
        else:
            self._log(f"เปิด Roblox ไม่สำเร็จ: {combined.strip()}", level="ERROR")
        return ok


class AutoRejoinRunner:
    """Coordinates periodic health checks and automatic relaunches for one package."""

    def __init__(
        self,
        config: Dict[str, Any],
        monitor: RobloxClientMonitor,
        api: RobloxApiClient,
        logger: Optional[Logger] = None,
        clock_fn: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.config = config
        self.monitor = monitor
        self.api = api
        self.logger = logger
        self.clock_fn = clock_fn
        self.sleep_fn = sleep_fn

        self.last_launch_at: Optional[float] = None
        self.last_presence_check_at: float = 0.0
        self.last_afk_tap_at: float = 0.0
        self.presence_offline_count: int = 0
        self.last_presence: Optional[int] = None
        self.rejoin_count: int = 0

    def _log(self, message: str, level: str = "INFO") -> None:
        if self.logger is not None:
            self.logger.log(message, level=level)

    def trigger_rejoin(self, reason: str, now: Optional[float] = None) -> bool:
        ts = self.clock_fn() if now is None else now
        ok = self.monitor.relaunch(reason)
        self.last_launch_at = ts
        self.last_presence_check_at = ts
        self.last_afk_tap_at = ts
        self.presence_offline_count = 0
        self.last_presence = None
        self.rejoin_count += 1
        self.monitor.reset_freeze_timer(ts)
        self.monitor.snapshot_log_baseline()

        webhook = str(self.config.get("discord_webhook_url", "")).strip()
        if webhook:
            pkg = self.monitor.package_name
            status_txt = "สำเร็จ" if ok else "ล้มเหลว"
            self.api.send_discord_webhook(
                webhook,
                f"🔄 **[Roblox Auto Rejoin]** `{pkg}`\n"
                f"• สาเหตุ: {reason}\n"
                f"• ผลการเปิดใหม่: {status_txt} (ครั้งที่ {self.rejoin_count})",
            )
        return ok

    def check_once(self, now: Optional[float] = None) -> Optional[str]:
        ts = self.clock_fn() if now is None else now

        if self.last_launch_at is None:
            reason = "เริ่มต้นทำงาน (Initial launch)"
            self.trigger_rejoin(reason, now=ts)
            return reason

        elapsed = ts - self.last_launch_at
        max_uptime_min = float(self.config.get("max_uptime_minutes", 0) or 0)
        if max_uptime_min > 0 and elapsed >= max_uptime_min * 60.0:
            reason = f"ครบกำหนดรีสตาร์ทตามเวลา ({int(max_uptime_min)} นาที)"
            self.trigger_rejoin(reason, now=ts)
            return reason

        startup_grace = float(self.config.get("startup_process_grace_seconds", 15))
        afk_interval = float(self.config.get("anti_afk_interval_seconds", 0) or 0)
        if (
            afk_interval > 0
            and elapsed >= startup_grace
            and (ts - self.last_afk_tap_at) >= afk_interval
        ):
            self.monitor.send_anti_afk_tap()
            self.last_afk_tap_at = ts

        if elapsed < startup_grace:
            return None

        if not self.monitor.is_process_running():
            reason = "แอป Roblox ปิดตัวหรือเด้งหลุด (Process not running)"
            self.trigger_rejoin(reason, now=ts)
            return reason

        if self.config.get("check_foreground", True) and not self.monitor.is_in_foreground():
            reason = "แอป Roblox ไม่อยู่หน้าจอหลัก (Not in foreground)"
            self.trigger_rejoin(reason, now=ts)
            return reason

        join_grace = float(self.config.get("join_grace_period_seconds", 75))
        if elapsed < join_grace:
            return None

        if self.config.get("enable_log_detection", True):
            log_reason = self.monitor.check_log_disconnect()
            if log_reason:
                self.trigger_rejoin(log_reason, now=ts)
                return log_reason

        user_id = int(self.config.get("user_id", 0) or 0)
        presence_interval = float(self.config.get("presence_check_interval_seconds", 30))
        offline_strikes = int(self.config.get("presence_offline_strikes", 2))
        if user_id > 0 and (ts - self.last_presence_check_at) >= presence_interval:
            self.last_presence_check_at = ts
            presence = self.api.get_user_presence(user_id)
            if presence is not None:
                self.last_presence = presence
                if presence == 2:
                    self.presence_offline_count = 0
                else:
                    self.presence_offline_count += 1
                    self._log(
                        f"[{self.monitor.package_name}] Presence API แจ้งสถานะไม่ใช่ InGame "
                        f"(type={presence}, strike {self.presence_offline_count}/{offline_strikes})",
                        level="WARN",
                    )
                    if self.presence_offline_count >= offline_strikes:
                        reason = (
                            f"Presence API หลุดจากเกม (type={presence}, "
                            f"{self.presence_offline_count} ครั้งติด)"
                        )
                        self.trigger_rejoin(reason, now=ts)
                        return reason

        if self.config.get("enable_freeze_detection", False):
            freeze_reason = self.monitor.check_screen_freeze(ts)
            if freeze_reason:
                self.trigger_rejoin(freeze_reason, now=ts)
                return freeze_reason

        return None

    def run_forever(self) -> None:
        interval = max(1.0, float(self.config.get("check_interval_seconds", 10)))
        wake_lock_acquired = _acquire_termux_wake_lock()
        if wake_lock_acquired:
            self._log("เปิดใช้งาน termux-wake-lock แล้ว")

        stop_requested = False

        def _handle_signal(_signum: int, _frame: Any) -> None:
            nonlocal stop_requested
            stop_requested = True

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                signal.signal(sig, _handle_signal)
            except (ValueError, OSError):
                pass

        try:
            self._log(
                f"เริ่มทำงาน Auto Rejoin (mode={self.config.get('mode')}, "
                f"package={self.monitor.package_name})"
            )
            while not stop_requested:
                self.check_once()
                if stop_requested:
                    break
                self.sleep_fn(interval)
        finally:
            if wake_lock_acquired:
                _release_termux_wake_lock()
            self._log("หยุดการทำงาน Auto Rejoin แล้ว")


class MultiAccountRunner:
    """Runs AutoRejoinRunner across 1..N enabled Roblox packages with a live ANSI dashboard."""

    def __init__(
        self,
        config: Dict[str, Any],
        shell: ShellRunner,
        api: RobloxApiClient,
        logger: Optional[Logger] = None,
        clock_fn: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
        monitor_factory: Optional[Callable[..., RobloxClientMonitor]] = None,
    ) -> None:
        self.config = config
        self.shell = shell
        self.api = api
        self.logger = logger
        self.clock_fn = clock_fn
        self.sleep_fn = sleep_fn
        self.entries: List[Dict[str, Any]] = []

        accounts = [acc for acc in normalize_accounts(config) if acc.get("enabled", True)]
        if not accounts:
            raise ValueError("ไม่มีบัญชีหรือแพ็กเกจที่เปิดใช้งาน (enabled=true)")

        multi_mode = len(accounts) > 1
        for acc in accounts:
            per_cfg = dict(config)
            per_cfg["package_name"] = acc["package_name"]
            per_cfg["place_id"] = acc.get("place_id", "")
            per_cfg["private_server_url"] = acc.get("private_server_url", "")
            per_cfg["username"] = acc.get("username", "")
            per_cfg["user_id"] = int(acc.get("user_id", 0) or 0)
            if multi_mode:
                # Only one app can stay in foreground at a time when running multiple clones.
                per_cfg["check_foreground"] = False

            if per_cfg["user_id"] <= 0 and str(per_cfg["username"]).strip():
                resolved = self.api.resolve_username(str(per_cfg["username"]))
                if resolved:
                    per_cfg["user_id"] = resolved
                    acc["user_id"] = resolved

            uri = build_launch_uri(per_cfg["place_id"], per_cfg["private_server_url"])
            factory = RobloxClientMonitor if monitor_factory is None else monitor_factory
            monitor = factory(
                shell=self.shell,
                package_name=per_cfg["package_name"],
                launch_uri=uri,
                relaunch_delay_seconds=float(config.get("relaunch_delay_seconds", 4)),
                freeze_timeout_seconds=float(config.get("freeze_timeout_seconds", 180)),
                tap_x=int(config.get("anti_afk_tap_x", 500)),
                tap_y=int(config.get("anti_afk_tap_y", 500)),
                sleep_fn=self.sleep_fn,
                logger=self.logger,
            )
            runner = AutoRejoinRunner(
                config=per_cfg,
                monitor=monitor,
                api=self.api,
                logger=self.logger,
                clock_fn=self.clock_fn,
                sleep_fn=self.sleep_fn,
            )
            self.entries.append(
                {
                    "account": acc,
                    "config": per_cfg,
                    "monitor": monitor,
                    "runner": runner,
                    "last_event": "รอเริ่มทำงาน",
                }
            )

    def check_once_all(self, now: Optional[float] = None) -> Dict[str, Optional[str]]:
        ts = self.clock_fn() if now is None else now
        results: Dict[str, Optional[str]] = {}
        for entry in self.entries:
            pkg = entry["account"]["package_name"]
            reason = entry["runner"].check_once(now=ts)
            if reason:
                entry["last_event"] = reason
            results[pkg] = reason
        return results

    @staticmethod
    def _format_presence(runner: AutoRejoinRunner) -> str:
        uid = int(runner.config.get("user_id", 0) or 0)
        if uid <= 0:
            return "Process/Log"
        if runner.last_presence == 2:
            return f"{Ansi.GREEN}InGame{Ansi.RESET}"
        if runner.last_presence is None:
            return f"{Ansi.DIM}Pending{Ansi.RESET}"
        return f"{Ansi.YELLOW}Code={runner.last_presence}{Ansi.RESET}"

    def render_dashboard(self, now: Optional[float] = None) -> str:
        ts = self.clock_fn() if now is None else now
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        lines = [
            f"{Ansi.CYAN}{Ansi.BOLD}=================================================================={Ansi.RESET}",
            f"{Ansi.CYAN}{Ansi.BOLD}   ROBLOX AUTO REJOIN MANAGER  |  LIVE DASHBOARD{Ansi.RESET}",
            f"{Ansi.CYAN}{Ansi.BOLD}=================================================================={Ansi.RESET}",
            f" เวลา: {Ansi.WHITE}{now_str}{Ansi.RESET}  |  โหมด: {self.config.get('mode')}  |  แพ็กเกจ: {len(self.entries)} จอ",
            f" {'แพ็กเกจ (Package)':<24} {'ชื่อ/ID':<14} {'สถานะ':<14} {'Uptime':<9} {'Rejoin':<7} เหตุการณ์ล่าสุด",
            f" {'-' * 24} {'-' * 14} {'-' * 12} {'-' * 9} {'-' * 7} {'-' * 22}",
        ]
        for entry in self.entries:
            acc = entry["account"]
            runner: AutoRejoinRunner = entry["runner"]
            pkg = acc["package_name"][:24]
            label = (acc.get("username") or acc.get("label") or "-")[:14]
            if runner.last_launch_at is None:
                uptime_str = "-"
            else:
                sec = max(0, int(ts - runner.last_launch_at))
                mins, rem_sec = divmod(sec, 60)
                uptime_str = f"{mins}m{rem_sec:02d}s"
            status_str = self._format_presence(runner)
            event_str = str(entry["last_event"])[:34]
            lines.append(
                f" {pkg:<24} {label:<14} {status_str:<23} {uptime_str:<9} {runner.rejoin_count:<7} {event_str}"
            )
        lines.append(f"{Ansi.DIM}------------------------------------------------------------------{Ansi.RESET}")
        lines.append(f"{Ansi.YELLOW} กด Ctrl+C เพื่อหยุดการทำงานและกลับสู่หน้าเมนู{Ansi.RESET}")
        return "\n".join(lines)

    def run_dashboard_forever(self) -> None:
        interval = max(1.0, float(self.config.get("check_interval_seconds", 10)))
        wake_lock_acquired = _acquire_termux_wake_lock()
        stop_requested = False

        prev_sigint = signal.getsignal(signal.SIGINT)
        prev_sigterm = signal.getsignal(signal.SIGTERM)

        def _handle_signal(_signum: int, _frame: Any) -> None:
            nonlocal stop_requested
            stop_requested = True

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                signal.signal(sig, _handle_signal)
            except (ValueError, OSError):
                pass

        try:
            while not stop_requested:
                self.check_once_all()
                if sys.stdout.isatty():
                    print("\033[2J\033[H", end="")
                print(self.render_dashboard(), flush=True)
                slept = 0.0
                while not stop_requested and slept < interval:
                    step = min(0.5, interval - slept)
                    self.sleep_fn(step)
                    slept += step
        finally:
            for sig, prev in ((signal.SIGINT, prev_sigint), (signal.SIGTERM, prev_sigterm)):
                try:
                    signal.signal(sig, prev)
                except (ValueError, OSError):
                    pass
            if wake_lock_acquired:
                _release_termux_wake_lock()


def _acquire_termux_wake_lock() -> bool:
    if shutil.which("termux-wake-lock") is None:
        return False
    try:
        res = subprocess.run(["termux-wake-lock"], capture_output=True, timeout=5)
        return res.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _release_termux_wake_lock() -> None:
    if shutil.which("termux-wake-unlock") is None:
        return
    try:
        subprocess.run(["termux-wake-unlock"], capture_output=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        pass


def load_config(config_path: Path) -> Dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    if config_path.exists():
        with config_path.open("r", encoding="utf-8") as fh:
            user_cfg = json.load(fh)
        if not isinstance(user_cfg, dict):
            raise ValueError("ไฟล์ config.json ต้องเป็น JSON object")
        cfg.update(user_cfg)
    return cfg


def save_config(config_path: Path, cfg: Dict[str, Any]) -> None:
    config_path.parent.mkdir(parents=True, exist_ok=True)
    with config_path.open("w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2, ensure_ascii=False)
        fh.write("\n")


def _sync_legacy_fields_from_accounts(cfg: Dict[str, Any]) -> None:
    accounts = cfg.get("accounts")
    if isinstance(accounts, list) and accounts:
        primary = next((a for a in accounts if a.get("enabled", True)), accounts[0])
        cfg["package_name"] = primary.get("package_name", cfg.get("package_name", "com.roblox.client"))
        cfg["place_id"] = primary.get("place_id", "")
        cfg["private_server_url"] = primary.get("private_server_url", "")
        cfg["username"] = primary.get("username", "")
        cfg["user_id"] = int(primary.get("user_id", 0) or 0)


class ManagerTUI:
    """Interactive Rokid-Manager style Termux console UI."""

    def __init__(self, config_path: Path, mode_override: Optional[str] = None) -> None:
        self.config_path = config_path
        self.cfg = load_config(config_path)
        if mode_override:
            self.cfg["mode"] = mode_override.strip().lower()
        elif not config_path.exists():
            root_ok, _ = ShellRunner(mode="root").check_access()
            if not root_ok:
                self.cfg["mode"] = "adb"
        if not self.cfg.get("accounts"):
            self.cfg["accounts"] = normalize_accounts(self.cfg)
        self.api = RobloxApiClient()

    def _clear(self) -> None:
        if sys.stdout.isatty():
            print("\033[2J\033[H", end="")

    def _pause(self, msg: str = "กด Enter เพื่อกลับหน้าเมนู...") -> None:
        try:
            input(f"\n{Ansi.DIM}{msg}{Ansi.RESET}")
        except EOFError:
            pass

    def _save(self) -> None:
        _sync_legacy_fields_from_accounts(self.cfg)
        save_config(self.config_path, self.cfg)

    def _shell(self) -> ShellRunner:
        return ShellRunner(mode=self.cfg.get("mode", "root"), adb_serial=self.cfg.get("adb_serial", ""))

    def _print_banner(self) -> None:
        shell = self._shell()
        access_ok, _ = shell.check_access()
        root_badge = (
            f"{Ansi.GREEN}OK (Root/Shell){Ansi.RESET}"
            if access_ok
            else f"{Ansi.RED}NO ACCESS{Ansi.RESET}"
        )
        accounts = normalize_accounts(self.cfg)
        enabled_count = sum(1 for a in accounts if a.get("enabled", True))
        print(f"{Ansi.CYAN}{Ansi.BOLD}==================================================={Ansi.RESET}")
        print(f"{Ansi.CYAN}{Ansi.BOLD}          ROBLOX AUTO REJOIN MANAGER (TERMUX)      {Ansi.RESET}")
        print(f"{Ansi.CYAN}{Ansi.BOLD}==================================================={Ansi.RESET}")
        print(f" สิทธิ์ระบบ : {root_badge}   |   โหมด: {self.cfg.get('mode')}")
        print(f" แพ็กเกจ    : เปิดใช้งาน {Ansi.GREEN}{enabled_count}/{len(accounts)}{Ansi.RESET} จอ")
        print(f" ไฟล์ตั้งค่า : {Ansi.DIM}{self.config_path}{Ansi.RESET}")
        print(f"{Ansi.CYAN}---------------------------------------------------{Ansi.RESET}")

    def _menu_start_dashboard(self) -> None:
        shell = self._shell()
        access_ok, access_msg = shell.check_access()
        if not access_ok:
            print(f"{Ansi.RED}[ERROR] ไม่ได้รับสิทธิ์ {self.cfg.get('mode')}: {access_msg}{Ansi.RESET}")
            self._pause()
            return

        log_file = str(self.cfg.get("log_file", "")).strip()
        log_path = (self.config_path.parent / log_file) if log_file else None
        logger = Logger(log_path, echo_stdout=False)
        try:
            runner = MultiAccountRunner(config=self.cfg, shell=shell, api=self.api, logger=logger)
        except ValueError as exc:
            print(f"{Ansi.RED}[ERROR] ตั้งค่ายังไม่ครบ: {exc}{Ansi.RESET}")
            print("กรุณาเลือกเมนู [3] ตั้งค่าแมพ / ลิงก์เซิร์ฟวี ก่อนเริ่มทำงาน")
            self._pause()
            return

        runner.run_dashboard_forever()
        self._pause("หยุด Live Dashboard แล้ว กด Enter เพื่อกลับเมนู...")

    def _menu_scan_packages(self) -> None:
        self._clear()
        print(f"{Ansi.CYAN}{Ansi.BOLD}=== สแกนหาแอป Roblox / แอปโคลนในเครื่อง ==={Ansi.RESET}")
        shell = self._shell()
        discovered = scan_roblox_packages(shell)
        accounts = normalize_accounts(self.cfg)
        existing_map = {a["package_name"]: a for a in accounts}

        if discovered:
            print(f"{Ansi.GREEN}พบ {len(discovered)} แพ็กเกจในเครื่อง:{Ansi.RESET}")
            for pkg in discovered:
                if pkg not in existing_map:
                    new_entry = dict(DEFAULT_ACCOUNT)
                    new_entry["package_name"] = pkg
                    new_entry["label"] = "Main" if pkg == "com.roblox.client" else pkg.split(".")[-1]
                    accounts.append(new_entry)
                    existing_map[pkg] = new_entry
        else:
            print(f"{Ansi.YELLOW}สแกนไม่พบแพ็กเกจ (หรือยังไม่มีสิทธิ์ Root) ใช้รายการเดิมที่มีอยู่{Ansi.RESET}")

        while True:
            print("\nรายการแพ็กเกจ:")
            for idx, acc in enumerate(accounts, start=1):
                state = f"{Ansi.GREEN}[ON ]{Ansi.RESET}" if acc.get("enabled", True) else f"{Ansi.DIM}[OFF]{Ansi.RESET}"
                target = acc.get("private_server_url") or acc.get("place_id") or "ยังไม่ตั้งแมพ"
                print(f"  [{idx}] {state} {acc['package_name']} ({acc.get('label', '-')}) -> {target[:40]}")
            print("\nคำสั่ง: พิมพ์เลขเพื่อสลับเปิด/ปิด | a=เปิดทั้งหมด | n=เพิ่มแพ็กเกจเอง | 0=บันทึกและกลับ")
            choice = input("เลือก: ").strip().lower()
            if choice == "0" or choice == "":
                break
            if choice == "a":
                for acc in accounts:
                    acc["enabled"] = True
            elif choice == "n":
                custom_pkg = input("กรอกชื่อ Package Name (เช่น com.roblox.clien1): ").strip()
                if custom_pkg and custom_pkg not in existing_map:
                    entry = dict(DEFAULT_ACCOUNT)
                    entry["package_name"] = custom_pkg
                    entry["label"] = custom_pkg.split(".")[-1]
                    accounts.append(entry)
                    existing_map[custom_pkg] = entry
            elif choice.isdigit():
                pos = int(choice) - 1
                if 0 <= pos < len(accounts):
                    accounts[pos]["enabled"] = not accounts[pos].get("enabled", True)

        self.cfg["accounts"] = accounts
        self._save()
        print(f"{Ansi.GREEN}บันทึกรายการแพ็กเกจแล้ว{Ansi.RESET}")
        self._pause()

    def _menu_configure_game(self) -> None:
        self._clear()
        print(f"{Ansi.CYAN}{Ansi.BOLD}=== ตั้งค่าแมพ / ลิงก์เซิร์ฟวี (Private Server) ==={Ansi.RESET}")
        accounts = normalize_accounts(self.cfg)
        for idx, acc in enumerate(accounts, start=1):
            print(f"  [{idx}] {acc['package_name']} ({acc.get('label', '-')})")
        print("  [A] ตั้งค่าเหมือนกันทุกแพ็กเกจ (แนะนำ)")

        target_choice = input("เลือกแพ็กเกจที่จะตั้งค่า (Enter = A): ").strip().lower() or "a"
        selected: List[Dict[str, Any]] = []
        if target_choice == "a":
            selected = accounts
        elif target_choice.isdigit() and 1 <= int(target_choice) <= len(accounts):
            selected = [accounts[int(target_choice) - 1]]
        else:
            print("ตัวเลือกไม่ถูกต้อง")
            self._pause()
            return

        print("\nแมพยอดนิยม:")
        for idx, (name, pid) in enumerate(POPULAR_GAMES, start=1):
            print(f"  [{idx}] {name} (Place ID: {pid})")
        print("  [0] กรอก Place ID หรือลิงก์เซิร์ฟวีเอง")

        game_choice = input("เลือก (Enter = 0): ").strip() or "0"
        new_place_id = ""
        new_vip_url = ""

        if game_choice.isdigit() and 1 <= int(game_choice) <= len(POPULAR_GAMES):
            name, new_place_id = POPULAR_GAMES[int(game_choice) - 1]
            print(f"เลือกแมพ: {name} ({new_place_id})")
            extra_vip = input("ถ้ามีลิงก์เซิร์ฟวีด้วย วางที่นี่ (ไม่มีกด Enter ข้าม): ").strip()
            new_vip_url = extra_vip
        else:
            new_place_id = input("กรอก Place ID (ถ้าใช้ลิงก์เซิร์ฟวีอย่างเดียวกด Enter ข้าม): ").strip()
            new_vip_url = input("กรอกลิงก์เซิร์ฟวี / Private Server URL (ไม่มีกด Enter ข้าม): ").strip()

        try:
            uri = build_launch_uri(new_place_id, new_vip_url)
        except ValueError as exc:
            print(f"{Ansi.RED}[ERROR] {exc}{Ansi.RESET}")
            self._pause()
            return

        for acc in selected:
            acc["place_id"] = new_place_id
            acc["private_server_url"] = new_vip_url

        self.cfg["accounts"] = accounts
        self._save()
        print(f"{Ansi.GREEN}บันทึกสำเร็จ! Launch URI: {uri}{Ansi.RESET}")
        self._pause()

    def _menu_configure_accounts_webhook(self) -> None:
        self._clear()
        print(f"{Ansi.CYAN}{Ansi.BOLD}=== ตั้งค่า Presence API & Discord Webhook ==={Ansi.RESET}")
        accounts = normalize_accounts(self.cfg)
        for idx, acc in enumerate(accounts, start=1):
            print(
                f"  [{idx}] {acc['package_name']} | user={acc.get('username') or '-'} "
                f"(id={acc.get('user_id', 0)})"
            )
        pick = input("เลือกเลขแพ็กเกจที่จะตั้งค่า Username (หรือ Enter เพื่อตั้ง Webhook อย่างเดียว): ").strip()
        if pick.isdigit() and 1 <= int(pick) <= len(accounts):
            acc = accounts[int(pick) - 1]
            lbl = input(f"ชื่อเรียกหน้าจอ (เดิม: {acc.get('label', '')}): ").strip()
            if lbl:
                acc["label"] = lbl
            uname = input(f"Roblox Username (ไม่ต้องใส่รหัส/Cookie) (เดิม: {acc.get('username', '')}): ").strip()
            if uname:
                acc["username"] = uname
                uid = self.api.resolve_username(uname)
                if uid:
                    acc["user_id"] = uid
                    print(f"{Ansi.GREEN}พบ User ID: {uid}{Ansi.RESET}")
                else:
                    manual = input("หาไม่พบอัตโนมัติ กรอก User ID เอง (หรือ Enter ข้าม): ").strip()
                    if manual.isdigit():
                        acc["user_id"] = int(manual)

        webhook = input(
            f"\nDiscord Webhook URL (เดิม: {self.cfg.get('discord_webhook_url', '') or 'ไม่มี'}): "
        ).strip()
        if webhook:
            self.cfg["discord_webhook_url"] = webhook

        self.cfg["accounts"] = accounts
        self._save()
        print(f"{Ansi.GREEN}บันทึกข้อมูลเรียบร้อยแล้ว{Ansi.RESET}")
        self._pause()

    def _menu_settings(self) -> None:
        self._clear()
        print(f"{Ansi.CYAN}{Ansi.BOLD}=== ตั้งค่าระบบตรวจจับและ Anti-AFK ==={Ansi.RESET}")
        prompts = [
            ("check_interval_seconds", "รอบเช็ก (วินาที)", int),
            ("join_grace_period_seconds", "เวลารอโหลดเข้าแมพ (วินาที)", int),
            ("max_uptime_minutes", "รีสตาร์ทตามเวลาอัตโนมัติ (นาที, 0=ปิด)", int),
            ("anti_afk_interval_seconds", "Anti-AFK แตะจออัตโนมัติทุกๆ (วินาที, 0=ปิด)", int),
            ("freeze_timeout_seconds", "เวลาหน้าจอค้างก่อนรีสตาร์ท (วินาที)", int),
        ]
        for key, label, caster in prompts:
            cur = self.cfg.get(key)
            val = input(f"{label} (เดิม: {cur}): ").strip()
            if val:
                try:
                    self.cfg[key] = caster(val)
                except ValueError:
                    print(f"{Ansi.YELLOW}ข้ามค่า {key} (ไม่ใช่ตัวเลข){Ansi.RESET}")

        for key, label in (
            ("check_foreground", "ตรวจจับแอปหลุดจากหน้าจอหลัก (y/n)"),
            ("enable_log_detection", "ตรวจจับ Error Code ใน Log (y/n)"),
            ("enable_freeze_detection", "ตรวจจับหน้าจอค้างด้วย screencap (y/n)"),
        ):
            cur = "y" if self.cfg.get(key, False) else "n"
            ans = input(f"{label} (เดิม: {cur}): ").strip().lower()
            if ans in ("y", "yes", "1", "true"):
                self.cfg[key] = True
            elif ans in ("n", "no", "0", "false"):
                self.cfg[key] = False

        self._save()
        print(f"{Ansi.GREEN}บันทึกการตั้งค่าแล้ว{Ansi.RESET}")
        self._pause()

    def _menu_check_and_test(self) -> None:
        self._clear()
        run_diagnostics(self.cfg)
        ans = input("\nต้องการทดสอบปิดและเปิดเกมเข้าแมพทันที 1 ครั้งไหม? (y/N): ").strip().lower()
        if ans == "y":
            shell = self._shell()
            for acc in normalize_accounts(self.cfg):
                if not acc.get("enabled", True):
                    continue
                try:
                    uri = build_launch_uri(acc.get("place_id", ""), acc.get("private_server_url", ""))
                except ValueError as exc:
                    print(f"{Ansi.RED}[{acc['package_name']}] ข้าม: {exc}{Ansi.RESET}")
                    continue
                mon = RobloxClientMonitor(shell, acc["package_name"], uri)
                mon.relaunch("ทดสอบเปิดเกมจากเมนู")
        self._pause()

    def _menu_update_from_github(self) -> None:
        self._clear()
        print(f"{Ansi.CYAN}{Ansi.BOLD}=== อัปเดตสคริปต์จาก GitHub ==={Ansi.RESET}")
        default_url = (
            str(self.cfg.get("update_url") or "").strip()
            or os.environ.get("REJOIN_UPDATE_URL", "").strip()
        )
        url = input(f"Raw URL ของ rejoin.py (เดิม: {default_url or 'ไม่มี'}): ").strip() or default_url
        if not url:
            print(f"{Ansi.YELLOW}ยังไม่ได้ระบุ URL สำหรับอัปเดต{Ansi.RESET}")
            self._pause()
            return

        try:
            req = urllib.request.Request(url, headers={"User-Agent": DEFAULT_USER_AGENT})
            with urllib.request.urlopen(req, timeout=15) as resp:
                content = resp.read().decode("utf-8", errors="replace")
            if not content.startswith("#!/usr/bin/env python3") or "def main(" not in content:
                raise ValueError("ไฟล์ที่ดาวน์โหลดไม่ใช่สคริปต์ rejoin.py ที่ถูกต้อง")
            target = Path(__file__).resolve()
            target.write_text(content, encoding="utf-8")
            self.cfg["update_url"] = url
            self._save()
            print(f"{Ansi.GREEN}อัปเดต {target.name} สำเร็จ! กรุณารันสคริปต์ใหม่อีกครั้ง{Ansi.RESET}")
        except (urllib.error.URLError, ValueError, OSError) as exc:
            print(f"{Ansi.RED}[ERROR] อัปเดตไม่สำเร็จ: {exc}{Ansi.RESET}")
        self._pause()

    def _menu_mode_and_adb(self) -> None:
        while True:
            self._clear()
            print(f"{Ansi.CYAN}{Ansi.BOLD}=== ตั้งค่าโหมด Root / ADB (ไม่ใช้ Root / Emulator) ==={Ansi.RESET}")
            print(f" โหมดปัจจุบัน : {Ansi.WHITE}{self.cfg.get('mode', 'root')}{Ansi.RESET}")
            print(f" ADB Serial  : {self.cfg.get('adb_serial') or 'อัตโนมัติ (เครื่องเดียว)'}")
            devices = list_adb_devices()
            if devices:
                print(" อุปกรณ์ ADB ที่พบ:")
                for serial, state in devices:
                    color = Ansi.GREEN if state == "device" else Ansi.YELLOW
                    print(f"   • {serial} ({color}{state}{Ansi.RESET})")
            else:
                print(f" อุปกรณ์ ADB : {Ansi.DIM}ยังไม่พบอุปกรณ์ที่เชื่อมต่อ{Ansi.RESET}")

            print("\n  [1] สลับเป็นโหมด ADB (ไม่ใช้ Root — VSPhone / Emulator / Wireless Debugging)")
            print("  [2] สลับเป็นโหมด Root (su / Magisk)")
            print("  [3] เชื่อมต่อ ADB อัตโนมัติ (สแกนพอร์ต Emulator: 5555, 16384, 62001)")
            print("  [4] เชื่อมต่อ ADB ด้วยตนเอง (adb connect <IP:PORT>)")
            print("  [5] จับคู่ Wireless Debugging Android 11+ (adb pair <IP:PORT> <CODE>)")
            print("  [6] เลือก ADB Serial (กรณีเปิดหลายจอ)")
            print("  [0] กลับหน้าเมนูหลัก")

            sub = input("\nเลือก [0-6]: ").strip()
            if sub == "0" or sub == "":
                return
            if sub == "1":
                self.cfg["mode"] = "adb"
                self._save()
                print(f"{Ansi.GREEN}เปลี่ยนเป็นโหมด ADB แล้ว{Ansi.RESET}")
                self._pause()
            elif sub == "2":
                self.cfg["mode"] = "root"
                self._save()
                print(f"{Ansi.GREEN}เปลี่ยนเป็นโหมด Root แล้ว{Ansi.RESET}")
                self._pause()
            elif sub == "3":
                self.cfg["mode"] = "adb"
                found = auto_connect_adb()
                if found:
                    if len(found) == 1 and not self.cfg.get("adb_serial"):
                        self.cfg["adb_serial"] = found[0]
                    self._save()
                    print(f"{Ansi.GREEN}เชื่อมต่อ ADB สำเร็จ: {', '.join(found)}{Ansi.RESET}")
                else:
                    print(f"{Ansi.YELLOW}ยังไม่พบอุปกรณ์ ADB อัตโนมัติ (ตรวจสอบว่าเปิด ADB Debugging ใน Emulator แล้วหรือยัง){Ansi.RESET}")
                self._pause()
            elif sub == "4":
                target = input("กรอก IP:PORT (เช่น 127.0.0.1:5555 หรือ 192.168.1.10:37521): ").strip()
                ok, msg = adb_connect(target)
                print(f"{Ansi.GREEN if ok else Ansi.RED}{msg}{Ansi.RESET}")
                if ok:
                    self.cfg["mode"] = "adb"
                    self.cfg["adb_serial"] = target
                    self._save()
                self._pause()
            elif sub == "5":
                pair_target = input("กรอก IP:PORT สำหรับ Pair (จากเมนู Wireless Debugging): ").strip()
                pair_code = input("กรอกรหัสจับคู่ 6 หลัก: ").strip()
                ok, msg = adb_pair(pair_target, pair_code)
                print(f"{Ansi.GREEN if ok else Ansi.RED}{msg}{Ansi.RESET}")
                if ok:
                    conn_target = input("กรอก IP:PORT สำหรับ Connect (พอร์ตหลักในหน้า Wireless Debugging): ").strip()
                    if conn_target:
                        c_ok, c_msg = adb_connect(conn_target)
                        print(f"{Ansi.GREEN if c_ok else Ansi.RED}{c_msg}{Ansi.RESET}")
                        if c_ok:
                            self.cfg["mode"] = "adb"
                            self.cfg["adb_serial"] = conn_target
                            self._save()
                self._pause()
            elif sub == "6":
                ready = [s for s, st in list_adb_devices() if st == "device"]
                if not ready:
                    print(f"{Ansi.YELLOW}ยังไม่มีอุปกรณ์ที่พร้อมใช้งาน{Ansi.RESET}")
                else:
                    for idx, s in enumerate(ready, start=1):
                        print(f"  [{idx}] {s}")
                    pick = input("เลือกเลข (หรือ Enter เพื่อล้างค่าเป็นอัตโนมัติ): ").strip()
                    if pick == "":
                        self.cfg["adb_serial"] = ""
                    elif pick.isdigit() and 1 <= int(pick) <= len(ready):
                        self.cfg["adb_serial"] = ready[int(pick) - 1]
                    self._save()
                self._pause()

    def run(self) -> int:
        while True:
            self._clear()
            self._print_banner()
            print("  [1] เริ่ม Auto Rejoin (เปิดหน้า Live Dashboard)")
            print("  [2] สแกนหาแอป Roblox / แอปโคลนในเครื่องอัตโนมัติ")
            print("  [3] ตั้งค่าแมพ / ลิงก์เซิร์ฟวี (Private Server)")
            print("  [4] ตั้งค่า Username (Presence API) & Discord Webhook")
            print("  [5] ตั้งค่าระบบเสริม (Grace Period / Freeze / Anti-AFK)")
            print("  [6] ตรวจสอบความพร้อม (--check) & ทดสอบเปิดเกม")
            print("  [7] อัปเดตสคริปต์จาก GitHub")
            print("  [8] ตั้งค่าโหมด Root / ADB (ไม่ใช้ Root / Emulator / Wireless ADB)")
            print("  [0] ออกจากโปรแกรม")
            print(f"{Ansi.CYAN}---------------------------------------------------{Ansi.RESET}")

            try:
                choice = input("เลือกเมนู [0-8]: ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return 0

            if choice == "1":
                self._menu_start_dashboard()
            elif choice == "2":
                self._menu_scan_packages()
            elif choice == "3":
                self._menu_configure_game()
            elif choice == "4":
                self._menu_configure_accounts_webhook()
            elif choice == "5":
                self._menu_settings()
            elif choice == "6":
                self._menu_check_and_test()
            elif choice == "7":
                self._menu_update_from_github()
            elif choice == "8":
                self._menu_mode_and_adb()
            elif choice == "0":
                return 0


def run_setup_wizard(config_path: Path) -> int:
    print("=== ตั้งค่า Roblox Auto Rejoin ===")
    existing = load_config(config_path) if config_path.exists() else dict(DEFAULT_CONFIG)

    mode = input(f"โหมดการทำงาน [root/adb] (ค่าเดิม: {existing['mode']}): ").strip()
    if mode:
        existing["mode"] = mode.lower()

    if existing["mode"] == "adb":
        serial = input(
            f"ADB Serial (เว้นว่างถ้าต่อเครื่องเดียว) (ค่าเดิม: {existing['adb_serial']}): "
        ).strip()
        existing["adb_serial"] = serial

    pkg = input(
        f"Package Name ของ Roblox (ค่าเดิม: {existing['package_name']}): "
    ).strip()
    if pkg:
        existing["package_name"] = pkg

    place_id = input(
        f"Place ID ของแมพ (ถ้าใช้ลิงก์เซิร์ฟวีอย่างเดียวกด Enter ข้ามได้) (ค่าเดิม: {existing['place_id']}): "
    ).strip()
    if place_id:
        existing["place_id"] = place_id

    vip_url = input(
        f"ลิงก์เซิร์ฟวี / Private Server URL (เว้นว่างได้) (ค่าเดิม: {existing['private_server_url']}): "
    ).strip()
    if vip_url:
        existing["private_server_url"] = vip_url

    try:
        uri = build_launch_uri(existing.get("place_id", ""), existing.get("private_server_url", ""))
        print(f"URI สำหรับเปิดแมพ: {uri}")
    except ValueError as exc:
        print(f"คำเตือน: {exc}", file=sys.stderr)

    username = input(
        f"ชื่อผู้ใช้ Roblox สำหรับเช็ก Presence API (ไม่ใช้รหัส/Cookie, เว้นว่างได้) (ค่าเดิม: {existing['username']}): "
    ).strip()
    if username:
        existing["username"] = username
        api = RobloxApiClient()
        resolved_id = api.resolve_username(username)
        if resolved_id:
            existing["user_id"] = resolved_id
            print(f"พบ User ID: {resolved_id}")
        else:
            manual_id = input("ไม่พบ User ID อัตโนมัติ กรอก User ID เอง (หรือ Enter เพื่อข้าม): ").strip()
            if manual_id.isdigit():
                existing["user_id"] = int(manual_id)

    webhook = input(
        f"Discord Webhook URL สำหรับแจ้งเตือน (เว้นว่างได้) (ค่าเดิม: {existing['discord_webhook_url']}): "
    ).strip()
    if webhook:
        existing["discord_webhook_url"] = webhook

    existing["accounts"] = normalize_accounts(existing)
    if existing["accounts"]:
        existing["accounts"][0].update(
            {
                "package_name": existing["package_name"],
                "place_id": existing["place_id"],
                "private_server_url": existing["private_server_url"],
                "username": existing["username"],
                "user_id": existing["user_id"],
            }
        )

    save_config(config_path, existing)
    print(f"\nบันทึกการตั้งค่าไปที่: {config_path}")
    print("ขั้นตอนถัดไป:")
    print(f"  1. เปิดเมนูจัดการ: python rejoin.py --config {config_path.name}")
    print(f"  2. ตรวจสอบระบบ:  python rejoin.py --config {config_path.name} --check")
    print(f"  3. เริ่มทันที:    python rejoin.py --config {config_path.name} --start")
    return 0


def run_diagnostics(cfg: Dict[str, Any]) -> int:
    print("=== ตรวจสอบความพร้อม Roblox Auto Rejoin ===")
    all_ok = True

    shell = ShellRunner(mode=cfg["mode"], adb_serial=cfg.get("adb_serial", ""))
    access_ok, access_msg = shell.check_access()
    print(f"[{'OK' if access_ok else 'FAIL'}] สิทธิ์ {cfg['mode']}: {access_msg or 'ไม่มี output'}")
    if not access_ok:
        all_ok = False

    api = RobloxApiClient()
    accounts = [a for a in normalize_accounts(cfg) if a.get("enabled", True)]
    if not accounts:
        print("[FAIL] ไม่มีแพ็กเกจที่เปิดใช้งาน (enabled=true)")
        return 1

    for acc in accounts:
        pkg = acc["package_name"]
        print(f"\n--- แพ็กเกจ: {pkg} ---")
        try:
            uri = build_launch_uri(acc.get("place_id", ""), acc.get("private_server_url", ""))
            print(f"[OK] Launch URI: {uri}")
        except ValueError as exc:
            print(f"[FAIL] Launch URI: {exc}")
            uri = ""
            all_ok = False

        monitor = RobloxClientMonitor(shell=shell, package_name=pkg, launch_uri=uri)
        pkg_ok = monitor.is_package_installed()
        print(f"[{'OK' if pkg_ok else 'FAIL'}] แอป {pkg}: {'ติดตั้งแล้ว' if pkg_ok else 'ไม่พบแพ็กเกจ'}")
        if not pkg_ok:
            all_ok = False

        user_id = int(acc.get("user_id", 0) or 0)
        if not user_id and acc.get("username"):
            user_id = api.resolve_username(acc["username"]) or 0

        if user_id > 0:
            presence = api.get_user_presence(user_id)
            if presence is not None:
                print(f"[OK] Roblox Presence API (userId={user_id}): userPresenceType={presence}")
            else:
                print(f"[WARN] Roblox Presence API (userId={user_id}): เชื่อมต่อไม่สำเร็จ")
        else:
            print("[SKIP] Roblox Presence API: ไม่ได้ตั้งค่า username/user_id")

    return 0 if all_ok else 1


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Roblox Auto Rejoin Manager สำหรับ Android (Root / Cloud Phone / ADB)"
    )
    parser.add_argument(
        "--config",
        default=str(Path(__file__).resolve().parent / "config.json"),
        help="พาธไปยังไฟล์ config.json",
    )
    parser.add_argument(
        "--menu",
        action="store_true",
        help="เปิดหน้าเมนูจัดการแบบโต้ตอบ (ค่าเริ่มต้นเมื่อไม่ระบุแฟล็ก)",
    )
    parser.add_argument(
        "--start",
        action="store_true",
        help="ข้ามหน้าเมนูและเริ่ม Auto Rejoin Live Dashboard ทันที",
    )
    parser.add_argument(
        "--setup",
        action="store_true",
        help="เปิดวิซาร์ดตั้งค่าแบบย่อเพื่อสร้าง/แก้ไข config.json",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="ตรวจสอบสิทธิ์ Root/ADB, แอป Roblox, URI และ Presence API",
    )
    parser.add_argument(
        "--test-launch",
        action="store_true",
        help="ทดสอบปิดและเปิดแอป Roblox เข้าแมพทันที 1 ครั้ง",
    )
    parser.add_argument(
        "--mode",
        choices=["root", "adb"],
        default=None,
        help="ระบุโหมดการทำงาน (root หรือ adb) ทับค่าใน config.json",
    )
    args = parser.parse_args(argv)
    config_path = Path(args.config).expanduser().resolve()

    if args.setup:
        return run_setup_wizard(config_path)

    if args.menu or (not args.start and not args.check and not args.test_launch):
        return ManagerTUI(config_path, mode_override=args.mode).run()

    if not config_path.exists():
        print(
            f"ไม่พบไฟล์ตั้งค่า: {config_path}\n"
            f"รัน `python {Path(__file__).name}` (เพื่อเปิดเมนู) หรือ `--setup` ก่อนใช้งาน",
            file=sys.stderr,
        )
        return 1

    try:
        cfg = load_config(config_path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"อ่านไฟล์ตั้งค่าไม่สำเร็จ: {exc}", file=sys.stderr)
        return 1

    if args.mode:
        cfg["mode"] = args.mode

    if args.check:
        return run_diagnostics(cfg)

    shell = ShellRunner(mode=cfg["mode"], adb_serial=cfg.get("adb_serial", ""))
    access_ok, access_msg = shell.check_access()
    if not access_ok:
        print(
            f"ไม่สามารถเข้าถึงสิทธิ์ {cfg['mode']} ได้ ({access_msg})",
            file=sys.stderr,
        )
        return 1

    api = RobloxApiClient()
    if args.test_launch:
        ok_all = True
        for acc in normalize_accounts(cfg):
            if not acc.get("enabled", True):
                continue
            try:
                uri = build_launch_uri(acc.get("place_id", ""), acc.get("private_server_url", ""))
            except ValueError as exc:
                print(f"[{acc['package_name']}] ตั้งค่าไม่ถูกต้อง: {exc}", file=sys.stderr)
                ok_all = False
                continue
            mon = RobloxClientMonitor(
                shell=shell,
                package_name=acc["package_name"],
                launch_uri=uri,
                relaunch_delay_seconds=float(cfg.get("relaunch_delay_seconds", 4)),
            )
            if not mon.relaunch("ทดสอบเปิดแมพ (--test-launch)"):
                ok_all = False
        return 0 if ok_all else 1

    log_file = str(cfg.get("log_file", "")).strip()
    log_path = (config_path.parent / log_file) if log_file else None
    logger = Logger(log_path, echo_stdout=False)
    try:
        runner = MultiAccountRunner(config=cfg, shell=shell, api=api, logger=logger)
    except ValueError as exc:
        print(f"ตั้งค่าไม่ถูกต้อง: {exc}", file=sys.stderr)
        return 1

    runner.run_dashboard_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
