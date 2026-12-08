#!/usr/bin/env python3
"""Roblox Auto Rejoin Manager for Android (Root / Cloud Phone / ADB).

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
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple


DEFAULT_USER_AGENT = "Mozilla/5.0 (Linux; Android 12) RobloxAutoRejoin/1.0"

POPULAR_GAMES: List[Tuple[str, str]] = [
    ("Anime Crusaders X", "107573139811370"),
    ("Blox Fruits", "2753915549"),
    ("Pet Simulator 99", "8737899170"),
    ("Fisch", "16732694052"),
    ("Anime Vanguards", "16146832113"),
    ("Grow a Garden", "126884695634066"),
    ("Bee Swarm Simulator", "1537690962"),
    ("Sol's RNG", "15532962292"),
    ("King Legacy", "4520749081"),
    ("Brookhaven RP", "4924922222"),
    ("Adopt Me!", "920587237"),
]

DEFAULT_ACCOUNT: Dict[str, Any] = {
    "package_name": "com.roblox.client",
    "enabled": True,
    "label": "Main",
    "place_id": "107573139811370",
    "private_server_url": "",
    "username": "",
    "user_id": 0,
}

DEFAULT_CONFIG: Dict[str, Any] = {
    "mode": "root",
    "adb_serial": "",
    "package_name": "com.roblox.client",
    "place_id": "107573139811370",
    "private_server_url": "",
    "username": "",
    "user_id": 0,
    "accounts": [],
    "update_url": "https://raw.githubusercontent.com/LostInSyntaxx/roblox-auto-rejoin/refs/heads/main/rejoin.py",
    "check_interval_seconds": 15,
    "presence_check_interval_seconds": 30,
    "presence_offline_strikes": 2,
    "join_grace_period_seconds": 75,
    "startup_process_grace_seconds": 15,
    "relaunch_delay_seconds": 4,
    "check_foreground": True,
    "enable_log_detection": True,
    "enable_freeze_detection": False,
    "freeze_timeout_seconds": 180,
    "max_uptime_minutes": 180,
    "anti_afk_interval_seconds": 0,
    "anti_afk_tap_x": 500,
    "anti_afk_tap_y": 500,
    "discord_webhook_url": "",
    "discord_attach_screenshot": True,
    "discord_heartbeat_minutes": 60,
    "clear_cache_every_rejoins": 3,
    "low_ram_threshold_mb": 300,
    "low_ram_auto_restart": True,
    "low_ram_restart_strikes": 3,
    "enable_network_check": True,
    "network_retry_backoff_seconds": 15,
    "log_file": "rejoin.log",
    "max_log_size_kb": 1024,
    "max_log_backups": 2,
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
    MAGENTA = "\033[95m"
    CYAN = "\033[96m"
    WHITE = "\033[97m"
    GRAY = "\033[90m"


_ANSI_RE = re.compile(r"\033\[[0-9;]*m")


class Ui:
    """Rounded Unicode box-drawing & progress-bar renderer for Termux TUI."""

    DEFAULT_WIDTH = 52
    MIN_WIDTH = 46
    MAX_WIDTH = 64

    @classmethod
    def width(cls) -> int:
        try:
            cols = shutil.get_terminal_size((cls.DEFAULT_WIDTH, 24)).columns
            return max(cls.MIN_WIDTH, min(cls.MAX_WIDTH, cols - 2))
        except OSError:
            return cls.DEFAULT_WIDTH

    @staticmethod
    def strip_ansi(text: str) -> str:
        return _ANSI_RE.sub("", text)

    @classmethod
    def visible_len(cls, text: str) -> int:
        return len(cls.strip_ansi(text))

    @classmethod
    def truncate(cls, text: str, max_len: int) -> str:
        if max_len <= 0:
            return ""
        if cls.visible_len(text) <= max_len:
            return text
        plain = cls.strip_ansi(text)
        if max_len <= 1:
            return plain[:max_len]
        return plain[: max_len - 1] + "…"

    @classmethod
    def top(cls, width: Optional[int] = None, title: str = "", color: str = Ansi.CYAN) -> str:
        w = cls.width() if width is None else width
        inner = w - 2
        if not title:
            return f"{color}╭{'─' * inner}╮{Ansi.RESET}"
        label = f" {title} "
        vis = cls.visible_len(label)
        if vis >= inner - 2:
            label = f" {cls.truncate(title, max(1, inner - 4))} "
            vis = cls.visible_len(label)
        left = 2
        right = max(0, inner - left - vis)
        return (
            f"{color}╭{'─' * left}{Ansi.RESET}"
            f"{Ansi.BOLD}{Ansi.WHITE}{label}{Ansi.RESET}"
            f"{color}{'─' * right}╮{Ansi.RESET}"
        )

    @classmethod
    def sep(cls, width: Optional[int] = None, title: str = "", color: str = Ansi.GRAY) -> str:
        w = cls.width() if width is None else width
        inner = w - 2
        if not title:
            return f"{color}├{'─' * inner}┤{Ansi.RESET}"
        label = f" {title} "
        vis = cls.visible_len(label)
        left = 2
        right = max(0, inner - left - vis)
        return (
            f"{color}├{'─' * left}{Ansi.RESET}"
            f"{Ansi.BOLD}{Ansi.CYAN}{label}{Ansi.RESET}"
            f"{color}{'─' * right}┤{Ansi.RESET}"
        )

    @classmethod
    def bottom(cls, width: Optional[int] = None, color: str = Ansi.CYAN) -> str:
        w = cls.width() if width is None else width
        return f"{color}╰{'─' * (w - 2)}╯{Ansi.RESET}"

    @classmethod
    def row(
        cls,
        content: str = "",
        width: Optional[int] = None,
        border_color: str = Ansi.CYAN,
        align: str = "left",
    ) -> str:
        w = cls.width() if width is None else width
        inner = w - 4  # 1 space padding on each side inside borders
        vis = cls.visible_len(content)
        if vis > inner:
            content = cls.truncate(content, inner)
            vis = cls.visible_len(content)
        pad = max(0, inner - vis)
        if align == "center":
            left_pad = pad // 2
            right_pad = pad - left_pad
            body = f"{' ' * left_pad}{content}{' ' * right_pad}"
        else:
            body = f"{content}{' ' * pad}"
        return f"{border_color}│{Ansi.RESET} {body} {border_color}│{Ansi.RESET}"

    @classmethod
    def kv_row(
        cls,
        key: str,
        value: str,
        key_width: int = 8,
        width: Optional[int] = None,
        border_color: str = Ansi.CYAN,
    ) -> str:
        w = cls.width() if width is None else width
        inner = w - 4
        max_val = max(4, inner - key_width - 3)
        val_fit = cls.truncate(value, max_val)
        return cls.row(
            f"{Ansi.GRAY}{key:<{key_width}}{Ansi.RESET} {Ansi.DIM}│{Ansi.RESET} {val_fit}",
            width=w,
            border_color=border_color,
        )

    @staticmethod
    def progress_bar(
        percent: int,
        bars: int = 10,
        fill_color: str = Ansi.GREEN,
        empty_color: str = Ansi.GRAY,
        use_ansi: bool = True,
    ) -> str:
        pct = max(0, min(100, int(percent)))
        filled = int(round((pct / 100.0) * bars))
        empty = max(0, bars - filled)
        if not use_ansi:
            return ("█" * filled) + ("░" * empty)
        return f"{fill_color}{'█' * filled}{empty_color}{'░' * empty}{Ansi.RESET}"

    @classmethod
    def section_header(cls, title: str, subtitle: str = "") -> str:
        w = cls.width()
        lines = [cls.top(w, color=Ansi.CYAN)]
        lines.append(cls.row(f"{Ansi.BOLD}{Ansi.WHITE}◆ {title}{Ansi.RESET}", width=w, align="center"))
        if subtitle:
            lines.append(cls.row(f"{Ansi.DIM}{subtitle}{Ansi.RESET}", width=w, align="center"))
        lines.append(cls.bottom(w, color=Ansi.CYAN))
        return "\n".join(lines)


def _extract_place_id_from_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    match = re.search(r"/games/(\d+)", parsed.path or "")
    return match.group(1) if match else ""


def build_launch_uri(place_id: Any = "", private_server_url: str = "") -> str:
    """Build an Android VIEW intent URI for joining a Roblox place or private server."""
    pid_str = str(place_id).strip() if place_id is not None else ""
    vip_str = str(private_server_url).strip() if private_server_url is not None else ""

    if pid_str and not pid_str.isdigit():
        extracted = _extract_place_id_from_url(pid_str)
        if extracted:
            pid_str = extracted

    if vip_str:
        if vip_str.lower().startswith("roblox://"):
            return vip_str

        parsed = urllib.parse.urlparse(vip_str)
        query = urllib.parse.parse_qs(parsed.query)
        link_codes = query.get("privateServerLinkCode") or query.get("linkCode")
        url_pid = _extract_place_id_from_url(vip_str)

        if link_codes and link_codes[0].strip():
            code = link_codes[0].strip()
            resolved_pid = url_pid or (pid_str if pid_str.isdigit() else "")
            if resolved_pid:
                return f"roblox://placeId={resolved_pid}&linkCode={code}"

        if url_pid and "/share" not in (parsed.path or "").lower():
            return f"roblox://placeId={url_pid}"

        return vip_str

    if pid_str.isdigit():
        return f"roblox://placeId={pid_str}"

    raise ValueError("Please provide a valid Place ID or Roblox game / Private Server URL")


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
    """Writes timestamped logs to stdout (optional) and a size-rotated log file."""

    def __init__(
        self,
        log_path: Optional[Path] = None,
        echo_stdout: bool = True,
        max_bytes: int = 1024 * 1024,
        backup_count: int = 2,
    ) -> None:
        self.log_path = log_path
        self.echo_stdout = echo_stdout
        self.max_bytes = max(0, int(max_bytes))
        self.backup_count = max(0, int(backup_count))

    def _rotate_if_needed(self) -> None:
        if self.log_path is None or self.max_bytes <= 0:
            return
        try:
            if not self.log_path.exists():
                return
            if self.log_path.stat().st_size < self.max_bytes:
                return
            if self.backup_count == 0:
                self.log_path.write_text("", encoding="utf-8")
                return
            oldest = Path(f"{self.log_path}.{self.backup_count}")
            if oldest.exists():
                oldest.unlink()
            for idx in range(self.backup_count - 1, 0, -1):
                src = Path(f"{self.log_path}.{idx}")
                dst = Path(f"{self.log_path}.{idx + 1}")
                if src.exists():
                    src.replace(dst)
            self.log_path.replace(Path(f"{self.log_path}.1"))
        except OSError:
            pass

    def log(self, message: str, level: str = "INFO") -> None:
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        line = f"[{ts}] [{level}] {message}"
        if self.echo_stdout:
            print(line, flush=True)
        if self.log_path is not None:
            try:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                self._rotate_if_needed()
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

    def _build_binary_command(self, cmd: str) -> List[str]:
        if self.mode == "root":
            if self.is_root_fn():
                return ["sh", "-c", cmd]
            return ["su", "-c", cmd]
        if self.mode == "adb":
            base = ["adb"]
            if self.adb_serial:
                base.extend(["-s", self.adb_serial])
            base.extend(["exec-out", cmd])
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

    def run_bytes(self, cmd: str, timeout: Optional[int] = None) -> Tuple[int, bytes, str]:
        args = self._build_binary_command(cmd)
        effective_timeout = self.timeout if timeout is None else timeout
        try:
            proc = subprocess.run(
                args,
                capture_output=True,
                timeout=effective_timeout,
            )
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            return proc.returncode, proc.stdout, err
        except FileNotFoundError as exc:
            return -1, b"", f"Command not found: {exc}"
        except subprocess.TimeoutExpired:
            return -1, b"", f"Command timed out after {effective_timeout}s"
        except OSError as exc:
            return -1, b"", f"OS error: {exc}"

    def check_access(self) -> Tuple[bool, str]:
        rc, out, err = self.run("id")
        combined = out or err
        if self.mode == "root":
            return (rc == 0 and "uid=0" in out), combined
        if rc == 0 and "uid=" in out:
            return True, combined
        if not combined or "no devices" in combined.lower() or "device offline" in combined.lower():
            hint = "No ADB device found - open [8] Root / ADB Mode to connect"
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
        return -1, "", "adb not found (run: pkg install android-tools -y)"
    except subprocess.TimeoutExpired:
        return -1, "", f"adb timed out after {timeout}s"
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
        return False, "Please enter IP:PORT"
    rc, out, err = _run_adb_cli(["connect", clean], timeout=timeout)
    msg = (out or err).strip()
    lower = msg.lower()
    ok = (
        rc == 0
        and ("connected to" in lower or "already connected" in lower)
        and "unable to" not in lower
        and "failed" not in lower
    )
    return ok, msg


def adb_pair(target: str, pair_code: str, timeout: int = 15) -> Tuple[bool, str]:
    clean_target = target.strip()
    clean_code = pair_code.strip()
    if not clean_target or not clean_code:
        return False, "Please enter both IP:PORT and 6-digit pairing code"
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


PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
DISCORD_COLOR_GREEN = 0x2ECC71
DISCORD_COLOR_ORANGE = 0xF39C12
DISCORD_COLOR_RED = 0xE74C3C
DISCORD_COLOR_BLUE = 0x3498DB


def parse_meminfo(raw: str) -> Optional[Dict[str, int]]:
    """Parse Android /proc/meminfo text into MB statistics."""
    values_kb: Dict[str, int] = {}
    for line in raw.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].endswith(":") and parts[1].isdigit():
            values_kb[parts[0][:-1]] = int(parts[1])

    total_kb = values_kb.get("MemTotal", 0)
    if total_kb <= 0:
        return None

    if "MemAvailable" in values_kb:
        avail_kb = values_kb["MemAvailable"]
    else:
        avail_kb = (
            values_kb.get("MemFree", 0)
            + values_kb.get("Buffers", 0)
            + values_kb.get("Cached", 0)
        )

    avail_kb = max(0, min(avail_kb, total_kb))
    total_mb = total_kb // 1024
    available_mb = avail_kb // 1024
    used_mb = max(0, total_mb - available_mb)
    used_percent = int(round((used_mb / total_mb) * 100)) if total_mb > 0 else 0
    return {
        "total_mb": total_mb,
        "available_mb": available_mb,
        "used_mb": used_mb,
        "used_percent": used_percent,
    }


def _can_use_local_android_fs(shell: Any) -> bool:
    """True when running directly as root on Android (zero-subprocess /proc & log I/O)."""
    return (
        isinstance(shell, ShellRunner)
        and shell.mode == "root"
        and shell.is_root_fn()
        and os.path.exists("/proc/meminfo")
    )


def get_device_ram_info(shell: Any) -> Optional[Dict[str, int]]:
    """Read Android device RAM statistics via /proc/meminfo."""
    if _can_use_local_android_fs(shell):
        try:
            raw = Path("/proc/meminfo").read_text(encoding="utf-8", errors="replace")
            return parse_meminfo(raw)
        except OSError:
            pass
    if shell is None or not hasattr(shell, "run"):
        return None
    res = shell.run("cat /proc/meminfo")
    if not isinstance(res, tuple) or len(res) != 3:
        return None
    rc, out, _ = res
    if rc != 0 or not isinstance(out, str) or not out:
        return None
    return parse_meminfo(out)


def capture_screenshot(shell: Any, max_bytes: int = 7_500_000) -> Optional[bytes]:
    """Capture a PNG screenshot from Android via `screencap -p`."""
    if shell is None or not hasattr(shell, "run_bytes"):
        return None
    res = shell.run_bytes("screencap -p", timeout=10)
    if not isinstance(res, tuple) or len(res) != 3:
        return None
    rc, data, _ = res
    if rc != 0 or not isinstance(data, (bytes, bytearray)) or not data or len(data) > max_bytes:
        return None
    raw = bytes(data)
    if raw.startswith(PNG_MAGIC):
        return raw
    # Skip any leading shell/su warning text before the PNG header
    idx = raw.find(PNG_MAGIC)
    if idx > 0 and (len(raw) - idx) <= max_bytes:
        return raw[idx:]
    return None


def build_discord_embed(
    title: str,
    description: str = "",
    color: int = DISCORD_COLOR_BLUE,
    fields: Optional[List[Tuple[str, str, bool]]] = None,
    footer: str = "Roblox Auto Rejoin • Android/VSPhone",
) -> Dict[str, Any]:
    """Build a Discord webhook embed payload dictionary."""
    embed: Dict[str, Any] = {
        "title": title,
        "color": int(color),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    if description:
        embed["description"] = description
    if fields:
        embed["fields"] = [
            {"name": str(name), "value": str(value), "inline": bool(inline)}
            for name, value, inline in fields
        ]
    if footer:
        embed["footer"] = {"text": footer}
    return embed


def _encode_multipart_form_data(
    payload_json: Dict[str, Any],
    file_field: str,
    filename: str,
    file_bytes: bytes,
    content_type: str = "image/png",
) -> Tuple[bytes, str]:
    """Encode a Discord multipart/form-data webhook body without external libraries."""
    boundary = f"----RobloxAutoRejoin{uuid.uuid4().hex}"
    crlf = b"\r\n"
    parts: List[bytes] = [
        f"--{boundary}".encode("ascii"),
        b'Content-Disposition: form-data; name="payload_json"',
        b"Content-Type: application/json",
        b"",
        json.dumps(payload_json, ensure_ascii=False).encode("utf-8"),
        f"--{boundary}".encode("ascii"),
        f'Content-Disposition: form-data; name="{file_field}"; filename="{filename}"'.encode(
            "utf-8"
        ),
        f"Content-Type: {content_type}".encode("ascii"),
        b"",
        file_bytes,
        f"--{boundary}--".encode("ascii"),
        b"",
    ]
    return crlf.join(parts), f"multipart/form-data; boundary={boundary}"


class RobloxApiClient:
    """Public Roblox HTTP API + Discord webhook client (no .ROBLOSECURITY cookie needed)."""

    def __init__(self, timeout: int = 10, user_agent: str = DEFAULT_USER_AGENT) -> None:
        self.timeout = timeout
        self.user_agent = user_agent

    def _get_json(self, url: str) -> Tuple[int, Any]:
        req = urllib.request.Request(
            url,
            headers={
                "Accept": "application/json",
                "User-Agent": self.user_agent,
            },
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            status = getattr(resp, "status", 200)
            raw = resp.read().decode("utf-8", errors="replace").strip()
            data = json.loads(raw) if raw else {}
            return status, data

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

    def search_games(self, query: str, limit: int = 10) -> List[Dict[str, Any]]:
        """Search public Roblox experiences by name using omni-search."""
        clean = query.strip()
        if not clean:
            return []
        params = urllib.parse.urlencode(
            {
                "searchQuery": clean,
                "sessionId": str(uuid.uuid4()),
            }
        )
        url = f"https://apis.roblox.com/search-api/omni-search?{params}"
        try:
            _, data = self._get_json(url)
        except (urllib.error.URLError, ValueError, OSError):
            return []

        results: List[Dict[str, Any]] = []
        seen_ids = set()
        for group in data.get("searchResults") or []:
            if not isinstance(group, dict) or group.get("contentGroupType") != "Game":
                continue
            for item in group.get("contents") or []:
                if not isinstance(item, dict):
                    continue
                root_pid = item.get("rootPlaceId")
                if not root_pid:
                    continue
                pid_str = str(root_pid)
                if pid_str in seen_ids:
                    continue
                seen_ids.add(pid_str)
                results.append(
                    {
                        "name": str(item.get("name") or f"Place {pid_str}"),
                        "place_id": pid_str,
                        "player_count": int(item.get("playerCount") or 0),
                    }
                )
                if len(results) >= limit:
                    return results
        return results

    def check_internet(self, timeout: int = 5) -> bool:
        """Check whether internet connectivity and Roblox endpoints are reachable."""
        urls = (
            "https://connectivitycheck.gstatic.com/generate_204",
            "https://www.roblox.com/",
        )
        for url in urls:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": self.user_agent},
                method="HEAD",
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    status = getattr(resp, "status", 200)
                    if status < 500:
                        return True
            except urllib.error.HTTPError as exc:
                if exc.code < 500:
                    return True
            except (urllib.error.URLError, ValueError, OSError):
                continue
        return False

    def send_discord_webhook(
        self,
        webhook_url: str,
        message: str = "",
        embed: Optional[Dict[str, Any]] = None,
        image_bytes: Optional[bytes] = None,
        image_filename: str = "screenshot.png",
    ) -> bool:
        url = webhook_url.strip()
        if not url:
            return False
        payload: Dict[str, Any] = {}
        if embed is not None:
            embed_copy = dict(embed)
            if image_bytes:
                embed_copy["image"] = {"url": f"attachment://{image_filename}"}
            payload["embeds"] = [embed_copy]
        else:
            payload["content"] = message

        try:
            if image_bytes:
                body, content_type = _encode_multipart_form_data(
                    payload_json=payload,
                    file_field="files[0]",
                    filename=image_filename,
                    file_bytes=image_bytes,
                    content_type="image/png",
                )
                req = urllib.request.Request(
                    url,
                    data=body,
                    headers={
                        "Content-Type": content_type,
                        "Accept": "application/json",
                        "User-Agent": self.user_agent,
                    },
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=max(self.timeout, 15)) as resp:
                    status = getattr(resp, "status", 200)
                    return 200 <= status < 300

            status, _ = self._post_json(url, payload)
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
        self._last_log_offset: int = 0
        self._cached_pid: Optional[int] = None
        self._last_screen_hash: Optional[str] = None
        self._last_screen_change_at: Optional[float] = None
        self.last_launch_error: str = ""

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

    def _find_pids_local(self) -> List[int]:
        """Find matching Android PIDs directly via /proc without spawning a subprocess."""
        target = self.package_name.encode("utf-8")
        if self._cached_pid is not None:
            try:
                raw = Path(f"/proc/{self._cached_pid}/cmdline").read_bytes()
                if raw.split(b"\x00", 1)[0] == target:
                    return [self._cached_pid]
            except OSError:
                self._cached_pid = None

        pids: List[int] = []
        try:
            with os.scandir("/proc") as entries:
                for entry in entries:
                    if not entry.name.isdigit():
                        continue
                    try:
                        raw = Path(entry.path, "cmdline").read_bytes()
                        if raw.split(b"\x00", 1)[0] == target:
                            pids.append(int(entry.name))
                    except OSError:
                        continue
        except OSError:
            return []

        if pids:
            self._cached_pid = pids[0]
        return pids

    def _is_foreground_via_proc(self) -> Optional[bool]:
        """Fast foreground check via /proc/<pid>/oom_score_adj (avoids heavy dumpsys)."""
        pids = self._find_pids_local()
        if not pids:
            return None
        for pid in pids:
            try:
                adj_txt = Path(f"/proc/{pid}/oom_score_adj").read_text(encoding="ascii").strip()
                if adj_txt == "0":
                    return True
            except OSError:
                continue
        return None

    def is_package_installed(self) -> bool:
        rc, out, _ = self.shell.run(f"pm path {shlex.quote(self.package_name)}")
        return rc == 0 and "package:" in out

    def is_process_running(self) -> bool:
        if _can_use_local_android_fs(self.shell):
            return len(self._find_pids_local()) > 0
        rc, out, _ = self.shell.run(f"pidof {shlex.quote(self.package_name)}")
        if rc != 0 or not out:
            return False
        return any(token.isdigit() for token in out.split())

    def _matches_package_line(self, line: str) -> bool:
        pkg = self.package_name
        return f"{pkg}/" in line or f"{pkg} " in line or line.rstrip().endswith(pkg)

    def is_in_foreground(self) -> bool:
        if _can_use_local_android_fs(self.shell):
            fast_fg = self._is_foreground_via_proc()
            if fast_fg is True:
                return True

        _, act_out, _ = self.shell.run(
            "dumpsys activity activities | grep -E 'topResumedActivity|mResumedActivity|ResumedActivity'"
        )
        matched_lines: List[str] = []

        if act_out:
            for key in ("topResumedActivity", "mResumedActivity", "ResumedActivity"):
                lines = [ln for ln in act_out.splitlines() if key in ln]
                if lines:
                    matched_lines = lines
                    break

        if not matched_lines:
            _, win_out, _ = self.shell.run(
                "dumpsys window | grep -E 'mCurrentFocus|mFocusedApp'"
            )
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

    def _find_latest_log_file_local(self) -> Optional[str]:
        for directory in self._log_dirs():
            try:
                newest_path: Optional[str] = None
                newest_mtime = -1.0
                with os.scandir(directory) as entries:
                    for entry in entries:
                        if not entry.name.endswith(".log"):
                            continue
                        try:
                            mtime = entry.stat().st_mtime
                        except OSError:
                            continue
                        if mtime > newest_mtime:
                            newest_mtime = mtime
                            newest_path = entry.path
                if newest_path:
                    return newest_path
            except OSError:
                continue
        return None

    def _find_latest_log_file(self) -> Optional[str]:
        if _can_use_local_android_fs(self.shell):
            return self._find_latest_log_file_local()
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
        if _can_use_local_android_fs(self.shell):
            latest = self._find_latest_log_file_local()
            if latest:
                self._last_log_file = latest
                try:
                    self._last_log_offset = os.path.getsize(latest)
                except OSError:
                    self._last_log_offset = 0
            else:
                self._last_log_file = None
                self._last_log_offset = 0
            return

        latest = self._find_latest_log_file()
        if latest:
            self._last_log_file = latest
            self._last_log_lines = self._count_file_lines(latest)
        else:
            self._last_log_file = None
            self._last_log_lines = 0

    def _check_log_disconnect_local(self) -> Optional[str]:
        """O(delta) byte-offset log reader for Android root (0 subprocesses, fast on 10h+ logs)."""
        latest = self._find_latest_log_file_local()
        if not latest:
            return None
        try:
            size = os.path.getsize(latest)
        except OSError:
            return None
        if size <= 0:
            return None

        if latest != self._last_log_file:
            start_offset = max(0, size - 262_144)
        elif size <= self._last_log_offset:
            self._last_log_offset = size
            return None
        else:
            start_offset = max(self._last_log_offset, size - 262_144)

        try:
            with open(latest, "rb") as fh:
                fh.seek(start_offset)
                chunk = fh.read(size - start_offset)
        except OSError:
            return None

        self._last_log_file = latest
        self._last_log_offset = size
        if not chunk:
            return None

        text = chunk.decode("utf-8", errors="replace")
        for line in text.splitlines():
            for label, pattern in DISCONNECT_LOG_PATTERNS:
                match = pattern.search(line)
                if match:
                    return f"Log disconnect ({label}: {match.group(0)})"
        return None

    def check_log_disconnect(self) -> Optional[str]:
        if _can_use_local_android_fs(self.shell):
            return self._check_log_disconnect_local()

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
                    return f"Log disconnect ({label}: {match.group(0)})"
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
                return f"Screen frozen for {int(frozen_for)}s"
        return None

    def send_anti_afk_tap(self) -> bool:
        rc, _, _ = self.shell.run(f"input tap {self.tap_x} {self.tap_y}")
        return rc == 0

    def _cache_dirs(self) -> List[str]:
        pkg = self.package_name
        return [
            f"/data/data/{pkg}/cache",
            f"/data/data/{pkg}/code_cache",
            f"/data/user/0/{pkg}/cache",
            f"/data/user/0/{pkg}/code_cache",
            f"/storage/emulated/0/Android/data/{pkg}/cache",
        ]

    def clear_cache(self, trim_memory: bool = False) -> bool:
        """Clear Roblox cache & old log files without touching login/session data."""
        quoted_cache = " ".join(shlex.quote(d) for d in self._cache_dirs())
        quoted_logs = " ".join(shlex.quote(d) for d in self._log_dirs())
        cmd = (
            f"for d in {quoted_cache}; do "
            'if [ -d "$d" ]; then rm -rf "$d"/* 2>/dev/null || true; fi; '
            "done; "
            f"for d in {quoted_logs}; do "
            'if [ -d "$d" ]; then rm -f "$d"/*.log 2>/dev/null || true; fi; '
            "done"
        )
        rc, _, _ = self.shell.run(cmd)
        if trim_memory:
            self.shell.run(
                "am kill-all 2>/dev/null || true; "
                "pm trim-caches 512M 2>/dev/null || true; "
                "sync 2>/dev/null || true; "
                "echo 3 > /proc/sys/vm/drop_caches 2>/dev/null || true"
            )
        self._log(
            "Cleared Roblox cache & old logs" + (" + trimmed RAM" if trim_memory else "")
        )
        return rc == 0

    def relaunch(
        self,
        reason: str,
        clear_cache: bool = False,
        trim_memory: bool = False,
    ) -> bool:
        pkg_q = shlex.quote(self.package_name)
        uri_q = shlex.quote(self.launch_uri)
        comp_q = shlex.quote(f"{self.package_name}/com.roblox.client.ActivityProtocolLaunch")

        self._log(f"Restarting Roblox ({reason})...")
        self._cached_pid = None
        self.shell.run(f"am force-stop {pkg_q}")

        if clear_cache:
            self.clear_cache(trim_memory=trim_memory)

        if self.relaunch_delay_seconds > 0:
            self.sleep_fn(self.relaunch_delay_seconds)

        self.shell.run("input keyevent KEYCODE_WAKEUP")

        attempts: List[str] = [
            f"am start --user 0 -n {comp_q} -a android.intent.action.VIEW -d {uri_q}",
            f"am start --user 0 -a android.intent.action.VIEW -d {uri_q}",
        ]
        alt_uri = _alternate_roblox_uri(self.launch_uri)
        if alt_uri:
            attempts.append(
                f"am start --user 0 -a android.intent.action.VIEW -d {shlex.quote(alt_uri)}"
            )
        attempts.append(f"am start -a android.intent.action.VIEW -d {uri_q}")
        attempts.append(f"monkey -p {pkg_q} -c android.intent.category.LAUNCHER 1")

        last_err = ""
        last_rc = -1
        for cmd in attempts:
            rc, out, err = self.shell.run(cmd)
            last_rc = rc
            combined = "\n".join(part for part in (out, err) if part).strip()
            lower = combined.lower()
            has_err = any(
                tok in lower
                for tok in ("error:", "exception", "unable to resolve", "not found")
            )
            if rc == 0 and not has_err:
                self.last_launch_error = ""
                self._log("Roblox launched successfully")
                return True
            if combined:
                last_err = combined

        self.last_launch_error = (last_err or f"exit code {last_rc}")[:180]
        self._log(f"Failed to launch Roblox: {self.last_launch_error}", level="ERROR")
        return False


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
        self.cache_clear_count: int = 0
        self.low_ram_strikes: int = 0
        self.network_ok: bool = True
        self.next_network_retry_at: float = 0.0
        self.network_backoff_step: int = 0
        self.pending_rejoin_reason: Optional[str] = None
        self.last_status_note: str = ""

    def _log(self, message: str, level: str = "INFO") -> None:
        if self.logger is not None:
            self.logger.log(message, level=level)

    def _check_network_before_rejoin(self, reason: str, ts: float) -> bool:
        if not self.config.get("enable_network_check", True):
            self.network_ok = True
            self.last_status_note = ""
            return True

        if ts < self.next_network_retry_at:
            remaining = max(1, int(self.next_network_retry_at - ts))
            self.last_status_note = f"Network offline (retry in {remaining}s)"
            return False

        online = bool(self.api.check_internet())
        if online:
            if not self.network_ok:
                self._log(f"[{self.monitor.package_name}] Internet connectivity restored")
            self.network_ok = True
            self.network_backoff_step = 0
            self.next_network_retry_at = 0.0
            self.last_status_note = ""
            return True

        base_backoff = max(5.0, float(self.config.get("network_retry_backoff_seconds", 15) or 15))
        delay = min(60.0, base_backoff * (2 ** min(self.network_backoff_step, 3)))
        self.network_ok = False
        self.network_backoff_step += 1
        self.next_network_retry_at = ts + delay
        self.last_status_note = f"Network offline (retry in {int(delay)}s)"
        self._log(
            f"[{self.monitor.package_name}] Network offline — delaying rejoin ({reason}) for {int(delay)}s",
            level="WARN",
        )
        return False

    def trigger_rejoin(self, reason: str, now: Optional[float] = None) -> bool:
        ts = self.clock_fn() if now is None else now
        webhook = str(self.config.get("discord_webhook_url", "")).strip()
        attach_ss = bool(self.config.get("discord_attach_screenshot", True))
        shell = getattr(self.monitor, "shell", None)

        # Capture screenshot before force-stop so Discord shows the disconnect/error state
        screenshot_bytes: Optional[bytes] = None
        if webhook and attach_ss and reason != "Initial launch":
            screenshot_bytes = capture_screenshot(shell)

        ram_info = get_device_ram_info(shell)
        next_count = self.rejoin_count + 1
        clear_every = int(self.config.get("clear_cache_every_rejoins", 0) or 0)
        low_ram_mb = int(self.config.get("low_ram_threshold_mb", 0) or 0)
        is_low_ram = bool(
            low_ram_mb > 0 and ram_info is not None and ram_info["available_mb"] < low_ram_mb
        )
        should_clear_cache = bool(
            (clear_every > 0 and (next_count % clear_every == 0)) or is_low_ram
        )

        if should_clear_cache:
            ok = self.monitor.relaunch(reason, clear_cache=True, trim_memory=is_low_ram)
            self.cache_clear_count += 1
        else:
            ok = self.monitor.relaunch(reason)

        self.last_launch_at = ts
        self.last_presence_check_at = ts
        self.last_afk_tap_at = ts
        self.presence_offline_count = 0
        self.last_presence = None
        self.rejoin_count = next_count
        self.low_ram_strikes = 0
        self.pending_rejoin_reason = None
        self.last_status_note = ""
        self.monitor.reset_freeze_timer(ts)
        self.monitor.snapshot_log_baseline()

        if webhook:
            pkg = self.monitor.package_name
            account_label = (
                str(self.config.get("username") or self.config.get("label") or "").strip() or "-"
            )
            status_txt = "Success" if ok else "Failed"
            msg = (
                f"**[Roblox Auto Rejoin]** `{pkg}`\n"
                f"- Reason: {reason}\n"
                f"- Launch: {status_txt} (Count #{self.rejoin_count})"
            )
            err_detail = str(getattr(self.monitor, "last_launch_error", "") or "").strip()
            if not ok and err_detail:
                msg += f"\n- Error: `{err_detail}`"

            if not ok:
                embed_color = DISCORD_COLOR_RED
                embed_title = "🔴 Roblox Launch Failed"
            elif reason == "Initial launch":
                embed_color = DISCORD_COLOR_GREEN
                embed_title = "🟢 Roblox Auto Rejoin Started"
            else:
                embed_color = DISCORD_COLOR_ORANGE
                embed_title = "🟠 Roblox Auto Rejoin Triggered"

            fields: List[Tuple[str, str, bool]] = [
                ("📦 Package", f"`{pkg}`", True),
                ("👤 Account", f"**{account_label}**", True),
                ("🔄 Launch", f"**{status_txt}** (`#{self.rejoin_count}`)", True),
                ("📋 Reason", f"```{reason}```", False),
            ]
            if should_clear_cache:
                cache_note = "Cache cleared" + (" + Low RAM trim" if is_low_ram else "")
                fields.append(("🧹 Maintenance", cache_note, True))
            if ram_info is not None:
                bar = Ui.progress_bar(ram_info["used_percent"], bars=10, use_ansi=False)
                fields.append(
                    (
                        "🧠 Device RAM",
                        f"`{bar}` **{ram_info['used_percent']}%** ({ram_info['available_mb']}/{ram_info['total_mb']} MB free)",
                        True,
                    )
                )
            if not ok and err_detail:
                fields.append(("⚠️ Error", f"`{err_detail}`", False))

            embed = build_discord_embed(
                title=embed_title,
                color=embed_color,
                fields=fields,
            )
            self.api.send_discord_webhook(
                webhook,
                msg,
                embed=embed,
                image_bytes=screenshot_bytes,
            )
        return ok

    def _trigger_if_online(self, reason: str, ts: float) -> Optional[str]:
        if not self._check_network_before_rejoin(reason, ts):
            self.pending_rejoin_reason = reason
            return None
        self.pending_rejoin_reason = None
        self.trigger_rejoin(reason, now=ts)
        return reason

    def check_once(
        self,
        now: Optional[float] = None,
        ram_info: Optional[Dict[str, int]] = None,
    ) -> Optional[str]:
        ts = self.clock_fn() if now is None else now

        if self.pending_rejoin_reason is not None:
            return self._trigger_if_online(self.pending_rejoin_reason, ts)

        if self.last_launch_at is None:
            return self._trigger_if_online("Initial launch", ts)

        elapsed = ts - self.last_launch_at
        max_uptime_min = float(self.config.get("max_uptime_minutes", 0) or 0)
        if max_uptime_min > 0 and elapsed >= max_uptime_min * 60.0:
            return self._trigger_if_online(f"Scheduled restart ({int(max_uptime_min)}m)", ts)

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
            return self._trigger_if_online("Process not running (crashed/closed)", ts)

        if self.config.get("check_foreground", True) and not self.monitor.is_in_foreground():
            return self._trigger_if_online("Not in foreground", ts)

        join_grace = float(self.config.get("join_grace_period_seconds", 75))
        if elapsed < join_grace:
            return None

        if self.config.get("enable_log_detection", True):
            log_reason = self.monitor.check_log_disconnect()
            if log_reason:
                return self._trigger_if_online(log_reason, ts)

        low_ram_mb = int(self.config.get("low_ram_threshold_mb", 0) or 0)
        low_ram_strikes_max = max(1, int(self.config.get("low_ram_restart_strikes", 3) or 3))
        if low_ram_mb > 0 and self.config.get("low_ram_auto_restart", True):
            cur_ram = (
                ram_info
                if ram_info is not None
                else get_device_ram_info(getattr(self.monitor, "shell", None))
            )
            if cur_ram is not None:
                if cur_ram["available_mb"] < low_ram_mb:
                    self.low_ram_strikes += 1
                    self._log(
                        f"[{self.monitor.package_name}] Low RAM detected "
                        f"({cur_ram['available_mb']}MB < {low_ram_mb}MB, "
                        f"strike {self.low_ram_strikes}/{low_ram_strikes_max})",
                        level="WARN",
                    )
                    if self.low_ram_strikes >= low_ram_strikes_max:
                        reason = (
                            f"Low RAM auto-restart ({cur_ram['available_mb']}MB < {low_ram_mb}MB)"
                        )
                        return self._trigger_if_online(reason, ts)
                else:
                    self.low_ram_strikes = 0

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
                        f"[{self.monitor.package_name}] Presence API not InGame "
                        f"(type={presence}, strike {self.presence_offline_count}/{offline_strikes})",
                        level="WARN",
                    )
                    if self.presence_offline_count >= offline_strikes:
                        reason = (
                            f"Presence API offline (type={presence}, "
                            f"{self.presence_offline_count} strikes)"
                        )
                        return self._trigger_if_online(reason, ts)

        if self.config.get("enable_freeze_detection", False):
            freeze_reason = self.monitor.check_screen_freeze(ts)
            if freeze_reason:
                return self._trigger_if_online(freeze_reason, ts)

        return None

    def run_forever(self) -> None:
        interval = max(1.0, float(self.config.get("check_interval_seconds", 10)))
        wake_lock_acquired = _acquire_termux_wake_lock()
        if wake_lock_acquired:
            self._log("Acquired termux-wake-lock")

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
                f"Auto Rejoin started (mode={self.config.get('mode')}, "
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
            self._log("Auto Rejoin stopped")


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
        self.last_heartbeat_at: Optional[float] = None
        self.last_ram_info: Optional[Dict[str, int]] = None

        accounts = [acc for acc in normalize_accounts(config) if acc.get("enabled", True)]
        if not accounts:
            raise ValueError("No enabled package/account found (enabled=true)")

        multi_mode = len(accounts) > 1
        for acc in accounts:
            per_cfg = dict(config)
            per_cfg["package_name"] = acc["package_name"]
            per_cfg["label"] = acc.get("label", "")
            per_cfg["place_id"] = acc.get("place_id", "")
            per_cfg["private_server_url"] = acc.get("private_server_url", "")
            per_cfg["username"] = acc.get("username", "")
            per_cfg["user_id"] = int(acc.get("user_id", 0) or 0)
            if multi_mode:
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
                    "last_event": "Waiting",
                }
            )

    @staticmethod
    def _format_uptime(runner: AutoRejoinRunner, ts: float) -> str:
        if runner.last_launch_at is None:
            return "-"
        sec = max(0, int(ts - runner.last_launch_at))
        hours, rem = divmod(sec, 3600)
        mins, rem_sec = divmod(rem, 60)
        if hours > 0:
            return f"{hours}h{mins:02d}m"
        return f"{mins}m{rem_sec:02d}s"

    @staticmethod
    def _format_presence_plain(runner: AutoRejoinRunner) -> str:
        uid = int(runner.config.get("user_id", 0) or 0)
        if uid <= 0:
            return "Process/Log"
        if runner.last_presence == 2:
            return "InGame"
        if runner.last_presence is None:
            return "Pending"
        return f"Code={runner.last_presence}"

    def maybe_send_heartbeat(self, now: Optional[float] = None) -> bool:
        """Send periodic Discord status summary embed (+ optional screenshot)."""
        webhook = str(self.config.get("discord_webhook_url", "")).strip()
        hb_min = float(self.config.get("discord_heartbeat_minutes", 0) or 0)
        if not webhook or hb_min <= 0:
            return False

        ts = self.clock_fn() if now is None else now
        if self.last_heartbeat_at is None:
            self.last_heartbeat_at = ts
            return False

        if (ts - self.last_heartbeat_at) < hb_min * 60.0:
            return False

        self.last_heartbeat_at = ts
        ram_info = self.last_ram_info or get_device_ram_info(self.shell)
        fields: List[Tuple[str, str, bool]] = []
        for entry in self.entries:
            acc = entry["account"]
            runner: AutoRejoinRunner = entry["runner"]
            pkg = acc["package_name"]
            label = acc.get("username") or acc.get("label") or "-"
            uptime_str = self._format_uptime(runner, ts)
            pres_str = self._format_presence_plain(runner)
            note = runner.last_status_note or entry["last_event"]
            status_icon = "🟢" if pres_str in ("InGame", "Process/Log") else ("🟡" if pres_str == "Pending" else "🟠")
            fields.append(
                (
                    f"{status_icon} {pkg} ({label})",
                    f"Status: **{pres_str}** • Uptime: `{uptime_str}` • Rejoins: `{runner.rejoin_count}`\n↳ {note}",
                    False,
                )
            )

        if ram_info is not None:
            bar = Ui.progress_bar(ram_info["used_percent"], bars=10, use_ansi=False)
            fields.append(
                (
                    "🧠 Device RAM",
                    f"`{bar}` **{ram_info['used_percent']}%** ({ram_info['available_mb']}/{ram_info['total_mb']} MB free)",
                    True,
                )
            )
        fields.append(("⚙️ Mode", f"`{self.config.get('mode', 'root')}`", True))

        embed = build_discord_embed(
            title=f"💙 Heartbeat Report • {len(self.entries)} app(s)",
            color=DISCORD_COLOR_BLUE,
            fields=fields,
        )
        screenshot_bytes = (
            capture_screenshot(self.shell)
            if self.config.get("discord_attach_screenshot", True)
            else None
        )
        summary_msg = f"**[Roblox Auto Rejoin]** Heartbeat ({len(self.entries)} app(s))"
        return self.api.send_discord_webhook(
            webhook,
            summary_msg,
            embed=embed,
            image_bytes=screenshot_bytes,
        )

    def check_once_all(self, now: Optional[float] = None) -> Dict[str, Optional[str]]:
        ts = self.clock_fn() if now is None else now
        self.last_ram_info = get_device_ram_info(self.shell)
        results: Dict[str, Optional[str]] = {}
        for entry in self.entries:
            pkg = entry["account"]["package_name"]
            runner: AutoRejoinRunner = entry["runner"]
            reason = runner.check_once(now=ts, ram_info=self.last_ram_info)
            if reason:
                entry["last_event"] = reason
            elif runner.last_status_note:
                entry["last_event"] = runner.last_status_note
            results[pkg] = reason
        self.maybe_send_heartbeat(now=ts)
        return results

    @staticmethod
    def _format_presence(runner: AutoRejoinRunner) -> str:
        uid = int(runner.config.get("user_id", 0) or 0)
        if uid <= 0:
            return f"{Ansi.CYAN}● Process/Log{Ansi.RESET}"
        if runner.last_presence == 2:
            return f"{Ansi.GREEN}● InGame{Ansi.RESET}"
        if runner.last_presence is None:
            return f"{Ansi.DIM}◐ Pending{Ansi.RESET}"
        return f"{Ansi.YELLOW}▲ Code={runner.last_presence}{Ansi.RESET}"

    def _format_ram_line(self, ram_info: Optional[Dict[str, int]]) -> Optional[str]:
        if ram_info is None:
            return None
        avail = ram_info["available_mb"]
        total = ram_info["total_mb"]
        pct = ram_info["used_percent"]
        low_thresh = int(self.config.get("low_ram_threshold_mb", 300) or 0)
        if low_thresh > 0 and avail < low_thresh:
            color = Ansi.RED
        elif avail < max(500, low_thresh * 2):
            color = Ansi.YELLOW
        else:
            color = Ansi.GREEN
        bar = Ui.progress_bar(pct, bars=10, fill_color=color)
        return f"RAM [{bar}] {color}{pct}%{Ansi.RESET} {Ansi.DIM}({avail}/{total} MB free){Ansi.RESET}"

    def render_dashboard(self, now: Optional[float] = None) -> str:
        ts = self.clock_fn() if now is None else now
        now_str = datetime.now().strftime("%H:%M:%S")
        w = Ui.width()
        any_net_offline = any(not e["runner"].network_ok for e in self.entries)
        net_badge = (
            f"{Ansi.RED}✗ OFFLINE{Ansi.RESET}"
            if any_net_offline
            else f"{Ansi.GREEN}● OK{Ansi.RESET}"
        )
        mode_str = str(self.config.get("mode", "root")).upper()
        ram_info = (
            self.last_ram_info
            if self.last_ram_info is not None
            else get_device_ram_info(self.shell)
        )

        lines = [
            Ui.top(w, title="● ROBLOX AUTO REJOIN | LIVE DASHBOARD", color=Ansi.CYAN),
            Ui.row(
                f"{Ansi.GRAY}Time:{Ansi.RESET} {Ansi.WHITE}{now_str}{Ansi.RESET}  "
                f"{Ansi.GRAY}Mode:{Ansi.RESET} {Ansi.CYAN}{mode_str}{Ansi.RESET}  "
                f"{Ansi.GRAY}Apps:{Ansi.RESET} {Ansi.WHITE}{len(self.entries)}{Ansi.RESET}  "
                f"{Ansi.GRAY}Net:{Ansi.RESET} {net_badge}",
                width=w,
            ),
        ]
        ram_line = self._format_ram_line(ram_info)
        if ram_line:
            lines.append(Ui.row(ram_line, width=w))

        lines.append(Ui.sep(w, title="MONITORS", color=Ansi.CYAN))

        for idx, entry in enumerate(self.entries):
            acc = entry["account"]
            runner: AutoRejoinRunner = entry["runner"]
            pkg = acc["package_name"]
            label = acc.get("username") or acc.get("label") or "-"
            uptime_str = self._format_uptime(runner, ts)
            status_str = self._format_presence(runner)
            event_str = runner.last_status_note or entry["last_event"]
            event_color = Ansi.RED if not runner.network_ok else Ansi.DIM

            lines.append(
                Ui.row(
                    f"{Ansi.BOLD}{Ansi.WHITE}{pkg}{Ansi.RESET} "
                    f"{Ansi.GRAY}({label}){Ansi.RESET}  {status_str}",
                    width=w,
                )
            )
            stats_line = (
                f"  {Ansi.GRAY}Uptime:{Ansi.RESET} {Ansi.WHITE}{uptime_str}{Ansi.RESET}  "
                f"{Ansi.GRAY}↻ Rejoins:{Ansi.RESET} {Ansi.YELLOW}{runner.rejoin_count}{Ansi.RESET}"
            )
            if runner.cache_clear_count > 0:
                stats_line += (
                    f"  {Ansi.GRAY}Cache:{Ansi.RESET} {Ansi.CYAN}{runner.cache_clear_count}{Ansi.RESET}"
                )
            lines.append(Ui.row(stats_line, width=w))
            lines.append(Ui.row(f"  {event_color}↳ {event_str}{Ansi.RESET}", width=w))
            if idx < len(self.entries) - 1:
                lines.append(Ui.sep(w, color=Ansi.GRAY))

        hb_min = int(self.config.get("discord_heartbeat_minutes", 0) or 0)
        webhook_set = bool(str(self.config.get("discord_webhook_url", "")).strip())
        dc_info = (
            f"Discord: {Ansi.GREEN}ON{Ansi.RESET}"
            + (f" ({hb_min}m)" if hb_min > 0 else "")
            if webhook_set
            else f"Discord: {Ansi.DIM}OFF{Ansi.RESET}"
        )
        lines.append(Ui.sep(w, color=Ansi.CYAN))
        lines.append(
            Ui.row(
                f"{Ansi.YELLOW}Ctrl+C{Ansi.RESET} {Ansi.DIM}to stop{Ansi.RESET}  "
                f"{Ansi.GRAY}•{Ansi.RESET}  {dc_info}",
                width=w,
            )
        )
        lines.append(Ui.bottom(w, color=Ansi.CYAN))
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
            first_draw = True
            while not stop_requested:
                self.check_once_all()
                if sys.stdout.isatty():
                    if first_draw:
                        print("\033[2J\033[H", end="")
                        first_draw = False
                    else:
                        print("\033[H", end="")
                print(self.render_dashboard(), end="\033[J\n" if sys.stdout.isatty() else "\n", flush=True)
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
            raise ValueError("config.json must be a JSON object")
        cfg.update(user_cfg)
    return cfg


def save_config(config_path: Path, cfg: Dict[str, Any]) -> None:
    config_path.parent.mkdir(parents=True, exist_ok=True)
    with config_path.open("w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2, ensure_ascii=False)
        fh.write("\n")


def _build_logger(config_path: Path, cfg: Dict[str, Any], echo_stdout: bool = False) -> Logger:
    log_file = str(cfg.get("log_file", "")).strip()
    log_path = (config_path.parent / log_file) if log_file else None
    max_kb = int(cfg.get("max_log_size_kb", 1024) or 0)
    backups = int(cfg.get("max_log_backups", 2) or 0)
    return Logger(
        log_path,
        echo_stdout=echo_stdout,
        max_bytes=max(0, max_kb) * 1024,
        backup_count=max(0, backups),
    )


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

    def _pause(self, msg: str = "Press Enter to return...") -> None:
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
        w = Ui.width()
        shell = self._shell()
        access_ok, _ = shell.check_access()
        mode_str = str(self.cfg.get("mode", "root")).upper()
        badge = (
            f"{Ansi.GREEN}● {mode_str} OK{Ansi.RESET}"
            if access_ok
            else f"{Ansi.RED}✗ {mode_str} NO ACCESS{Ansi.RESET}"
        )
        accounts = normalize_accounts(self.cfg)
        enabled_count = sum(1 for a in accounts if a.get("enabled", True))
        first_target = next(
            (
                a.get("private_server_url") or a.get("place_id")
                for a in accounts
                if a.get("enabled", True) and (a.get("private_server_url") or a.get("place_id"))
            ),
            "Not set",
        )
        ram_info = get_device_ram_info(shell) if access_ok else None
        webhook_set = bool(str(self.cfg.get("discord_webhook_url", "")).strip())
        hb_min = int(self.cfg.get("discord_heartbeat_minutes", 0) or 0)
        ss_on = bool(self.cfg.get("discord_attach_screenshot", True))
        if webhook_set:
            dc_parts = ["SS" if ss_on else "No-SS"]
            if hb_min > 0:
                dc_parts.append(f"{hb_min}m")
            discord_str = f"{Ansi.GREEN}● ON{Ansi.RESET} {Ansi.DIM}({' • '.join(dc_parts)}){Ansi.RESET}"
        else:
            discord_str = f"{Ansi.DIM}○ OFF{Ansi.RESET}"

        cache_every = int(self.cfg.get("clear_cache_every_rejoins", 0) or 0)
        net_on = bool(self.cfg.get("enable_network_check", True))
        guard_str = (
            f"Cache:{Ansi.CYAN}{f'/{cache_every}' if cache_every > 0 else 'OFF'}{Ansi.RESET}  "
            f"Net:{Ansi.GREEN + 'ON' if net_on else Ansi.DIM + 'OFF'}{Ansi.RESET}"
        )

        print(Ui.top(w, color=Ansi.CYAN))
        print(
            Ui.row(
                f"{Ansi.BOLD}{Ansi.CYAN}◆ ROBLOX AUTO REJOIN MANAGER ◆{Ansi.RESET}",
                width=w,
                align="center",
            )
        )
        print(
            Ui.row(
                f"{Ansi.DIM}Android Root • VSPhone • Cloud Phone • ADB{Ansi.RESET}",
                width=w,
                align="center",
            )
        )
        print(Ui.sep(w, title="STATUS", color=Ansi.CYAN))
        print(Ui.kv_row("Access", badge, width=w))
        if ram_info is not None:
            avail = ram_info["available_mb"]
            total = ram_info["total_mb"]
            pct = ram_info["used_percent"]
            low_thresh = int(self.cfg.get("low_ram_threshold_mb", 300) or 0)
            r_col = Ansi.RED if (low_thresh > 0 and avail < low_thresh) else (Ansi.YELLOW if avail < 500 else Ansi.GREEN)
            bar = Ui.progress_bar(pct, bars=8, fill_color=r_col)
            ram_val = f"[{bar}] {r_col}{pct}%{Ansi.RESET} {Ansi.DIM}{avail}/{total}MB{Ansi.RESET}"
            print(Ui.kv_row("RAM", ram_val, width=w))
        print(
            Ui.kv_row(
                "Apps",
                f"{Ansi.GREEN}{enabled_count}/{len(accounts)}{Ansi.RESET} enabled  {Ansi.DIM}•{Ansi.RESET}  {guard_str}",
                width=w,
            )
        )
        print(Ui.kv_row("Target", f"{Ansi.WHITE}{first_target}{Ansi.RESET}", width=w))
        print(Ui.kv_row("Discord", discord_str, width=w))

    def _menu_start_dashboard(self) -> None:
        shell = self._shell()
        access_ok, access_msg = shell.check_access()
        if not access_ok:
            print(f"{Ansi.RED}[ERROR] {self.cfg.get('mode')} unavailable: {access_msg}{Ansi.RESET}")
            self._pause()
            return

        logger = _build_logger(self.config_path, self.cfg, echo_stdout=False)
        try:
            runner = MultiAccountRunner(config=self.cfg, shell=shell, api=self.api, logger=logger)
        except ValueError as exc:
            print(f"{Ansi.RED}[ERROR] Invalid config: {exc}{Ansi.RESET}")
            print("Please use menu [3] Set Game / Private Server first.")
            self._pause()
            return

        runner.run_dashboard_forever()
        self._pause("Stopped Live Dashboard. Press Enter...")

    def _menu_scan_packages(self) -> None:
        self._clear()
        print(Ui.section_header("Scan Roblox / Cloned Packages"))
        shell = self._shell()
        discovered = scan_roblox_packages(shell)
        accounts = normalize_accounts(self.cfg)
        existing_map = {a["package_name"]: a for a in accounts}

        if discovered:
            print(f"{Ansi.GREEN}Found {len(discovered)} package(s):{Ansi.RESET}")
            for pkg in discovered:
                if pkg not in existing_map:
                    new_entry = dict(DEFAULT_ACCOUNT)
                    new_entry["package_name"] = pkg
                    new_entry["label"] = "Main" if pkg == "com.roblox.client" else pkg.split(".")[-1]
                    accounts.append(new_entry)
                    existing_map[pkg] = new_entry
        else:
            print(f"{Ansi.YELLOW}No packages discovered (check Root/ADB access).{Ansi.RESET}")

        while True:
            print("\nPackages:")
            for idx, acc in enumerate(accounts, start=1):
                state = f"{Ansi.GREEN}[ON ]{Ansi.RESET}" if acc.get("enabled", True) else f"{Ansi.DIM}[OFF]{Ansi.RESET}"
                target = acc.get("private_server_url") or acc.get("place_id") or "No game set"
                print(f"  [{idx}] {state} {acc['package_name']} ({acc.get('label', '-')})")
                print(f"      -> {str(target)[:40]}")
            print("\nCmd: <num>=toggle | a=enable all | n=add | 0=save")
            choice = input("Select: ").strip().lower()
            if choice in ("0", ""):
                break
            if choice == "a":
                for acc in accounts:
                    acc["enabled"] = True
            elif choice == "n":
                custom_pkg = input("Package name (e.g. com.roblox.clien1): ").strip()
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
        print(f"{Ansi.GREEN}Saved package list.{Ansi.RESET}")
        self._pause()

    def _search_and_pick_game(self) -> Optional[str]:
        query = input("Enter game name to search: ").strip()
        if not query:
            return None
        print("Searching Roblox...")
        results = self.api.search_games(query, limit=10)
        if not results:
            print(f"{Ansi.YELLOW}No games found or network error.{Ansi.RESET}")
            return None

        print("\nSearch results:")
        for idx, g in enumerate(results, start=1):
            players = f"{g['player_count']:,}"
            print(f"  [{idx}] {g['name']} ({players} playing)")
            print(f"      Place ID: {g['place_id']}")
        pick = input("Select number [1-10] (Enter=cancel): ").strip()
        if pick.isdigit() and 1 <= int(pick) <= len(results):
            chosen = results[int(pick) - 1]
            print(f"{Ansi.GREEN}Selected: {chosen['name']} ({chosen['place_id']}){Ansi.RESET}")
            return chosen["place_id"]
        return None

    def _menu_configure_game(self) -> None:
        self._clear()
        print(Ui.section_header("Set Game / Private Server"))
        accounts = normalize_accounts(self.cfg)
        for idx, acc in enumerate(accounts, start=1):
            print(f"  [{idx}] {acc['package_name']} ({acc.get('label', '-')})")
        print("  [A] Apply to all packages (Recommended)")

        target_choice = input("Target package (Enter=A): ").strip().lower() or "a"
        selected: List[Dict[str, Any]] = []
        if target_choice == "a":
            selected = accounts
        elif target_choice.isdigit() and 1 <= int(target_choice) <= len(accounts):
            selected = [accounts[int(target_choice) - 1]]
        else:
            print("Invalid selection.")
            self._pause()
            return

        print("\nChoose how to set your game:")
        print("  [S] Search ANY Roblox game by name")
        print("  [M] Enter Place ID or paste ANY Roblox URL")
        print("\nPopular presets:")
        for idx, (name, pid) in enumerate(POPULAR_GAMES, start=1):
            print(f"  [{idx}] {name} ({pid})")

        raw_choice = (
            input(f"\nSelect [S / M / 1-{len(POPULAR_GAMES)}] or ID/URL (Enter=1): ").strip()
            or "1"
        )
        game_choice = raw_choice.lower()
        new_place_id = ""
        new_vip_url = ""

        if game_choice == "s":
            picked_pid = self._search_and_pick_game()
            if not picked_pid:
                self._pause()
                return
            new_place_id = picked_pid
            new_vip_url = input("Private Server URL (optional, Enter=skip): ").strip()
        elif game_choice.isdigit() and 1 <= int(game_choice) <= len(POPULAR_GAMES):
            name, new_place_id = POPULAR_GAMES[int(game_choice) - 1]
            print(f"Selected: {name} ({new_place_id})")
            new_vip_url = input("Private Server URL (optional, Enter=skip): ").strip()
        else:
            raw_input = (
                input("Paste Place ID, Game URL, or Private Server URL: ").strip()
                if game_choice == "m"
                else raw_choice
            )
            if raw_input.isdigit():
                new_place_id = raw_input
                new_vip_url = input("Private Server URL (optional, Enter=skip): ").strip()
            elif raw_input:
                extracted = _extract_place_id_from_url(raw_input)
                if "privateServerLinkCode" in raw_input or "share?" in raw_input or raw_input.lower().startswith("roblox://"):
                    new_vip_url = raw_input
                    new_place_id = extracted
                elif extracted:
                    new_place_id = extracted
                    new_vip_url = input("Private Server URL (optional, Enter=skip): ").strip()
                else:
                    new_vip_url = raw_input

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
        print(f"{Ansi.GREEN}Saved! Launch URI: {uri}{Ansi.RESET}")
        self._pause()

    def _menu_configure_accounts_webhook(self) -> None:
        self._clear()
        print(Ui.section_header("Presence API & Discord Webhook"))
        accounts = normalize_accounts(self.cfg)
        for idx, acc in enumerate(accounts, start=1):
            print(
                f"  [{idx}] {acc['package_name']} | user={acc.get('username') or '-'} "
                f"(id={acc.get('user_id', 0)})"
            )
        pick = input("Package # to edit (Enter=Webhook only): ").strip()
        if pick.isdigit() and 1 <= int(pick) <= len(accounts):
            acc = accounts[int(pick) - 1]
            lbl = input(f"Label (current: {acc.get('label', '')}): ").strip()
            if lbl:
                acc["label"] = lbl
            uname = input(f"Roblox Username (no password/cookie) (current: {acc.get('username', '')}): ").strip()
            if uname:
                acc["username"] = uname
                uid = self.api.resolve_username(uname)
                if uid:
                    acc["user_id"] = uid
                    print(f"{Ansi.GREEN}Resolved User ID: {uid}{Ansi.RESET}")
                else:
                    manual = input("Could not auto-resolve. Enter User ID (or Enter=skip): ").strip()
                    if manual.isdigit():
                        acc["user_id"] = int(manual)

        webhook = input(
            f"\nDiscord Webhook URL (type 'clear' to remove) (current: {self.cfg.get('discord_webhook_url', '') or 'None'}): "
        ).strip()
        if webhook.lower() in ("clear", "none", "-"):
            self.cfg["discord_webhook_url"] = ""
        elif webhook:
            self.cfg["discord_webhook_url"] = webhook

        if self.cfg.get("discord_webhook_url"):
            cur_ss = "y" if self.cfg.get("discord_attach_screenshot", True) else "n"
            ans_ss = input(f"Attach screenshot (screencap) to Discord alerts? (y/n) (current: {cur_ss}): ").strip().lower()
            if ans_ss in ("y", "yes", "1", "true"):
                self.cfg["discord_attach_screenshot"] = True
            elif ans_ss in ("n", "no", "0", "false"):
                self.cfg["discord_attach_screenshot"] = False

            cur_hb = self.cfg.get("discord_heartbeat_minutes", 60)
            val_hb = input(f"Heartbeat summary interval (min, 0=off) (current: {cur_hb}): ").strip()
            if val_hb:
                try:
                    self.cfg["discord_heartbeat_minutes"] = max(0, int(val_hb))
                except ValueError:
                    print(f"{Ansi.YELLOW}Skipped heartbeat interval (not a number){Ansi.RESET}")

        self.cfg["accounts"] = accounts
        self._save()
        print(f"{Ansi.GREEN}Saved settings.{Ansi.RESET}")

        if self.cfg.get("discord_webhook_url"):
            test_ans = input("\nSend a Test Discord Embed (+ screenshot) now? (y/N): ").strip().lower()
            if test_ans == "y":
                shell = self._shell()
                ram_info = get_device_ram_info(shell)
                ss_bytes = (
                    capture_screenshot(shell)
                    if self.cfg.get("discord_attach_screenshot", True)
                    else None
                )
                fields: List[Tuple[str, str, bool]] = [
                    ("⚙️ Mode", f"`{self.cfg.get('mode', 'root')}`", True),
                    ("📸 Screenshot", "Attached" if ss_bytes else "Skipped/Unavailable", True),
                    ("💓 Heartbeat", f"`{self.cfg.get('discord_heartbeat_minutes', 0)}m`", True),
                ]
                if ram_info is not None:
                    bar = Ui.progress_bar(ram_info["used_percent"], bars=10, use_ansi=False)
                    fields.append(
                        (
                            "🧠 Device RAM",
                            f"`{bar}` **{ram_info['used_percent']}%** ({ram_info['available_mb']}/{ram_info['total_mb']} MB free)",
                            False,
                        )
                    )
                embed = build_discord_embed(
                    title="🟢 Discord Webhook Test Successful",
                    description="Roblox Auto Rejoin is connected and ready.",
                    color=DISCORD_COLOR_GREEN,
                    fields=fields,
                )
                ok = self.api.send_discord_webhook(
                    self.cfg["discord_webhook_url"],
                    "Test message from Roblox Auto Rejoin",
                    embed=embed,
                    image_bytes=ss_bytes,
                )
                if ok:
                    print(f"{Ansi.GREEN}[OK] Sent test embed to Discord!{Ansi.RESET}")
                else:
                    print(f"{Ansi.RED}[FAIL] Could not send to Discord Webhook.{Ansi.RESET}")
        self._pause()

    def _menu_settings(self) -> None:
        self._clear()
        print(Ui.section_header("Detection, Cache & Network Settings"))
        prompts = [
            ("check_interval_seconds", "Check interval (sec)", int),
            ("join_grace_period_seconds", "Join grace period (sec)", int),
            ("max_uptime_minutes", "Scheduled restart (min, 0=off)", int),
            ("anti_afk_interval_seconds", "Anti-AFK tap interval (sec, 0=off)", int),
            ("freeze_timeout_seconds", "Freeze timeout (sec)", int),
            ("clear_cache_every_rejoins", "Auto-clear Roblox cache every N rejoins (0=off)", int),
            ("low_ram_threshold_mb", "Low RAM threshold to clear cache (MB, 0=off)", int),
            ("network_retry_backoff_seconds", "Network offline retry backoff (sec)", int),
            ("max_log_size_kb", "Max log file size before rotate (KB, 0=off)", int),
        ]
        for key, label, caster in prompts:
            cur = self.cfg.get(key)
            val = input(f"{label} (current: {cur}): ").strip()
            if val:
                try:
                    self.cfg[key] = max(0, caster(val))
                except ValueError:
                    print(f"{Ansi.YELLOW}Skipped {key} (not a number){Ansi.RESET}")

        for key, label in (
            ("check_foreground", "Check foreground app (y/n)"),
            ("enable_log_detection", "Check Roblox log errors (y/n)"),
            ("enable_freeze_detection", "Check screen freeze via screencap [heavy CPU on VSPhone] (y/n)"),
            ("low_ram_auto_restart", "Auto-restart Roblox when RAM stays low (y/n)"),
            ("enable_network_check", "Check internet before rejoin (y/n)"),
        ):
            cur = "y" if self.cfg.get(key, False) else "n"
            ans = input(f"{label} (current: {cur}): ").strip().lower()
            if ans in ("y", "yes", "1", "true"):
                self.cfg[key] = True
            elif ans in ("n", "no", "0", "false"):
                self.cfg[key] = False

        self._save()
        print(f"{Ansi.GREEN}Saved settings.{Ansi.RESET}")
        self._pause()

    def _menu_check_and_test(self) -> None:
        self._clear()
        run_diagnostics(self.cfg)
        ans = input("\nTest relaunching enabled game(s) now? (y/N): ").strip().lower()
        if ans == "y":
            shell = self._shell()
            for acc in normalize_accounts(self.cfg):
                if not acc.get("enabled", True):
                    continue
                try:
                    uri = build_launch_uri(acc.get("place_id", ""), acc.get("private_server_url", ""))
                except ValueError as exc:
                    print(f"{Ansi.RED}[{acc['package_name']}] Skipped: {exc}{Ansi.RESET}")
                    continue
                mon = RobloxClientMonitor(shell, acc["package_name"], uri)
                ok = mon.relaunch("Manual test launch")
                if ok:
                    print(f"{Ansi.GREEN}[{acc['package_name']}] Launch OK{Ansi.RESET}")
                else:
                    print(
                        f"{Ansi.RED}[{acc['package_name']}] Launch FAILED: "
                        f"{mon.last_launch_error or 'unknown error'}{Ansi.RESET}"
                    )
        self._pause()

    def _menu_update_from_github(self) -> None:
        self._clear()
        print(Ui.section_header("Update Script from GitHub"))
        default_url = (
            str(self.cfg.get("update_url") or "").strip()
            or os.environ.get("REJOIN_UPDATE_URL", "").strip()
            or DEFAULT_CONFIG["update_url"]
        )
        url = input(f"Raw URL (Enter=default): ").strip() or default_url
        if not url:
            print(f"{Ansi.YELLOW}No update URL provided.{Ansi.RESET}")
            self._pause()
            return

        try:
            req = urllib.request.Request(url, headers={"User-Agent": DEFAULT_USER_AGENT})
            with urllib.request.urlopen(req, timeout=15) as resp:
                content = resp.read().decode("utf-8", errors="replace")
            if not content.startswith("#!/usr/bin/env python3") or "def main(" not in content:
                raise ValueError("Downloaded file is not a valid rejoin.py script")
            target = Path(__file__).resolve()
            target.write_text(content, encoding="utf-8")
            self.cfg["update_url"] = url
            self._save()
            print(f"{Ansi.GREEN}Updated {target.name}! Please restart the script.{Ansi.RESET}")
        except (urllib.error.URLError, ValueError, OSError) as exc:
            print(f"{Ansi.RED}[ERROR] Update failed: {exc}{Ansi.RESET}")
        self._pause()

    def _menu_mode_and_adb(self) -> None:
        while True:
            self._clear()
            print(Ui.section_header("Root / ADB Mode Settings"))
            print(f" Current mode : {Ansi.WHITE}{self.cfg.get('mode', 'root')}{Ansi.RESET}")
            print(f" ADB serial   : {self.cfg.get('adb_serial') or 'Auto (single device)'}")
            devices = list_adb_devices()
            if devices:
                print(" ADB devices:")
                for serial, state in devices:
                    color = Ansi.GREEN if state == "device" else Ansi.YELLOW
                    print(f"   - {serial} ({color}{state}{Ansi.RESET})")
            else:
                print(f" ADB devices  : {Ansi.DIM}None connected{Ansi.RESET}")

            print("\n  [1] Switch to ADB Mode (No-Root / Emulator)")
            print("  [2] Switch to Root Mode (su / Magisk)")
            print("  [3] Auto-Connect ADB (Emulator ports)")
            print("  [4] Manual ADB Connect (IP:PORT)")
            print("  [5] Pair Wireless Debugging (Android 11+)")
            print("  [6] Select ADB Serial (Multi-instance)")
            print("  [0] Back to Main Menu")

            sub = input("\nSelect [0-6]: ").strip()
            if sub in ("0", ""):
                return
            if sub == "1":
                self.cfg["mode"] = "adb"
                self._save()
                print(f"{Ansi.GREEN}Switched to ADB mode.{Ansi.RESET}")
                self._pause()
            elif sub == "2":
                self.cfg["mode"] = "root"
                self._save()
                print(f"{Ansi.GREEN}Switched to Root mode.{Ansi.RESET}")
                self._pause()
            elif sub == "3":
                self.cfg["mode"] = "adb"
                found = auto_connect_adb()
                if found:
                    if len(found) == 1 and not self.cfg.get("adb_serial"):
                        self.cfg["adb_serial"] = found[0]
                    self._save()
                    print(f"{Ansi.GREEN}Connected ADB: {', '.join(found)}{Ansi.RESET}")
                else:
                    print(f"{Ansi.YELLOW}No ADB devices found. Enable ADB Debugging in your Emulator/Phone.{Ansi.RESET}")
                self._pause()
            elif sub == "4":
                target = input("Enter IP:PORT (e.g. 127.0.0.1:5555): ").strip()
                ok, msg = adb_connect(target)
                print(f"{Ansi.GREEN if ok else Ansi.RED}{msg}{Ansi.RESET}")
                if ok:
                    self.cfg["mode"] = "adb"
                    self.cfg["adb_serial"] = target
                    self._save()
                self._pause()
            elif sub == "5":
                pair_target = input("Pairing IP:PORT (from Wireless Debugging): ").strip()
                pair_code = input("6-digit pairing code: ").strip()
                ok, msg = adb_pair(pair_target, pair_code)
                print(f"{Ansi.GREEN if ok else Ansi.RED}{msg}{Ansi.RESET}")
                if ok:
                    conn_target = input("Connect IP:PORT (main Wireless Debugging port): ").strip()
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
                    print(f"{Ansi.YELLOW}No ready ADB devices found.{Ansi.RESET}")
                else:
                    for idx, s in enumerate(ready, start=1):
                        print(f"  [{idx}] {s}")
                    pick = input("Select # (Enter=Auto): ").strip()
                    if pick == "":
                        self.cfg["adb_serial"] = ""
                    elif pick.isdigit() and 1 <= int(pick) <= len(ready):
                        self.cfg["adb_serial"] = ready[int(pick) - 1]
                    self._save()
                self._pause()

    def run(self) -> int:
        while True:
            self._clear()
            w = Ui.width()
            self._print_banner()
            print(Ui.sep(w, title="CONTROL", color=Ansi.CYAN))
            print(
                Ui.row(
                    f"{Ansi.GREEN}{Ansi.BOLD}[1]{Ansi.RESET} {Ansi.BOLD}{Ansi.GREEN}▸ Start Auto Rejoin (Live Dashboard){Ansi.RESET}",
                    width=w,
                )
            )
            print(Ui.sep(w, title="SETUP", color=Ansi.CYAN))
            print(Ui.row(f"{Ansi.CYAN}[2]{Ansi.RESET} Scan Roblox / Cloned Packages", width=w))
            print(Ui.row(f"{Ansi.CYAN}[3]{Ansi.RESET} Set Game / Search Map / VIP Link", width=w))
            print(Ui.row(f"{Ansi.CYAN}[4]{Ansi.RESET} Presence API & Discord Webhook", width=w))
            print(Ui.row(f"{Ansi.CYAN}[5]{Ansi.RESET} Detection, Cache & Network Settings", width=w))
            print(Ui.sep(w, title="TOOLS", color=Ansi.CYAN))
            print(Ui.row(f"{Ansi.BLUE}[6]{Ansi.RESET} Run Diagnostics & Test Launch", width=w))
            print(Ui.row(f"{Ansi.BLUE}[7]{Ansi.RESET} Update Script from GitHub", width=w))
            print(Ui.row(f"{Ansi.BLUE}[8]{Ansi.RESET} Root / ADB Mode (No-Root / Emulator)", width=w))
            print(Ui.row(f"{Ansi.GRAY}[0]{Ansi.RESET} {Ansi.DIM}Exit{Ansi.RESET}", width=w))
            print(Ui.bottom(w, color=Ansi.CYAN))

            try:
                choice = input(f"\n{Ansi.CYAN}▸ Select [0-8]:{Ansi.RESET} ").strip()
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
    print("=== Roblox Auto Rejoin Quick Setup ===")
    existing = load_config(config_path) if config_path.exists() else dict(DEFAULT_CONFIG)

    mode = input(f"Mode [root/adb] (current: {existing['mode']}): ").strip()
    if mode:
        existing["mode"] = mode.lower()

    if existing["mode"] == "adb":
        serial = input(
            f"ADB Serial (Enter=auto) (current: {existing['adb_serial']}): "
        ).strip()
        existing["adb_serial"] = serial

    pkg = input(
        f"Roblox Package Name (current: {existing['package_name']}): "
    ).strip()
    if pkg:
        existing["package_name"] = pkg

    place_id = input(
        f"Place ID or Game URL (Enter=skip) (current: {existing['place_id']}): "
    ).strip()
    if place_id:
        extracted = _extract_place_id_from_url(place_id)
        existing["place_id"] = extracted or place_id

    vip_url = input(
        f"Private Server URL (Enter=skip) (current: {existing['private_server_url']}): "
    ).strip()
    if vip_url:
        existing["private_server_url"] = vip_url

    try:
        uri = build_launch_uri(existing.get("place_id", ""), existing.get("private_server_url", ""))
        print(f"Launch URI: {uri}")
    except ValueError as exc:
        print(f"Warning: {exc}", file=sys.stderr)

    username = input(
        f"Roblox Username for Presence API (optional) (current: {existing['username']}): "
    ).strip()
    if username:
        existing["username"] = username
        api = RobloxApiClient()
        resolved_id = api.resolve_username(username)
        if resolved_id:
            existing["user_id"] = resolved_id
            print(f"Resolved User ID: {resolved_id}")
        else:
            manual_id = input("Could not resolve automatically. Enter User ID (Enter=skip): ").strip()
            if manual_id.isdigit():
                existing["user_id"] = int(manual_id)

    webhook = input(
        f"Discord Webhook URL (optional) (current: {existing['discord_webhook_url']}): "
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
    print(f"\nSaved config to: {config_path}")
    print("Next steps:")
    print(f"  1. Open Manager : python rejoin.py --config {config_path.name}")
    print(f"  2. Diagnostics  : python rejoin.py --config {config_path.name} --check")
    print(f"  3. Direct Start : python rejoin.py --config {config_path.name} --start")
    return 0


def run_diagnostics(cfg: Dict[str, Any]) -> int:
    print("=== Roblox Auto Rejoin Diagnostics ===")
    all_ok = True

    shell = ShellRunner(mode=cfg["mode"], adb_serial=cfg.get("adb_serial", ""))
    access_ok, access_msg = shell.check_access()
    print(f"[{'OK' if access_ok else 'FAIL'}] {cfg['mode']} access: {access_msg or 'no output'}")
    if not access_ok:
        all_ok = False

    ram_info = get_device_ram_info(shell) if access_ok else None
    if ram_info is not None:
        print(
            f"[OK] Device RAM: {ram_info['available_mb']} / {ram_info['total_mb']} MB free "
            f"({ram_info['used_percent']}% used)"
        )
    elif access_ok:
        print("[SKIP] Device RAM: /proc/meminfo unavailable")

    api = RobloxApiClient()
    net_ok = api.check_internet()
    print(f"[{'OK' if net_ok else 'WARN'}] Internet connectivity: {'reachable' if net_ok else 'offline/unreachable'}")

    webhook = str(cfg.get("discord_webhook_url", "")).strip()
    if webhook:
        ss_state = "ON" if cfg.get("discord_attach_screenshot", True) else "OFF"
        hb_min = int(cfg.get("discord_heartbeat_minutes", 0) or 0)
        print(f"[OK] Discord Webhook: configured (screenshot={ss_state}, heartbeat={hb_min}m)")
    else:
        print("[SKIP] Discord Webhook: not configured")

    accounts = [a for a in normalize_accounts(cfg) if a.get("enabled", True)]
    if not accounts:
        print("[FAIL] No enabled accounts found (enabled=true)")
        return 1

    for acc in accounts:
        pkg = acc["package_name"]
        print(f"\n--- Package: {pkg} ---")
        try:
            uri = build_launch_uri(acc.get("place_id", ""), acc.get("private_server_url", ""))
            print(f"[OK] Launch URI: {uri}")
        except ValueError as exc:
            print(f"[FAIL] Launch URI: {exc}")
            uri = ""
            all_ok = False

        monitor = RobloxClientMonitor(shell=shell, package_name=pkg, launch_uri=uri)
        pkg_ok = monitor.is_package_installed()
        print(f"[{'OK' if pkg_ok else 'FAIL'}] Package {pkg}: {'installed' if pkg_ok else 'not found'}")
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
                print(f"[WARN] Roblox Presence API (userId={user_id}): request failed")
        else:
            print("[SKIP] Roblox Presence API: no username/user_id set")

    return 0 if all_ok else 1


def _alternate_roblox_uri(uri: str) -> Optional[str]:
    if uri.lower().startswith("roblox://placeid="):
        return re.sub(
            r"^roblox://placeId=",
            "roblox://experiences/start?placeId=",
            uri,
            flags=re.IGNORECASE,
        )
    return None


def _ensure_android_system_path() -> None:
    """Ensure /system/bin precedes Termux wrappers (like termux-am) on Android."""
    if os.path.exists("/system/bin/am"):
        sys_dirs = "/system/bin:/system/xbin:/vendor/bin"
        cur = os.environ.get("PATH", "")
        if not cur.startswith(sys_dirs):
            os.environ["PATH"] = f"{sys_dirs}:{cur}" if cur else sys_dirs


def main(argv: Optional[List[str]] = None) -> int:
    _ensure_android_system_path()
    parser = argparse.ArgumentParser(
        description="Roblox Auto Rejoin Manager for Android (Root / Cloud Phone / ADB)"
    )
    parser.add_argument(
        "--config",
        default=str(Path(__file__).resolve().parent / "config.json"),
        help="Path to config.json",
    )
    parser.add_argument(
        "--menu",
        action="store_true",
        help="Open interactive TUI manager (default when no action flags given)",
    )
    parser.add_argument(
        "--start",
        action="store_true",
        help="Skip menu and start Auto Rejoin Live Dashboard directly",
    )
    parser.add_argument(
        "--setup",
        action="store_true",
        help="Run quick CLI setup wizard to create/update config.json",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Check Root/ADB access, Roblox package, URI, and Presence API",
    )
    parser.add_argument(
        "--test-launch",
        action="store_true",
        help="Force-stop and launch configured Roblox package(s) once",
    )
    parser.add_argument(
        "--mode",
        choices=["root", "adb"],
        default=None,
        help="Override execution mode (root or adb)",
    )
    args = parser.parse_args(argv)
    config_path = Path(args.config).expanduser().resolve()

    if args.setup:
        return run_setup_wizard(config_path)

    if args.menu or (not args.start and not args.check and not args.test_launch):
        return ManagerTUI(config_path, mode_override=args.mode).run()

    if not config_path.exists():
        print(
            f"Config file not found: {config_path}\n"
            f"Run `python {Path(__file__).name}` (menu) or `--setup` first.",
            file=sys.stderr,
        )
        return 1

    try:
        cfg = load_config(config_path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Failed to read config: {exc}", file=sys.stderr)
        return 1

    if args.mode:
        cfg["mode"] = args.mode

    if args.check:
        return run_diagnostics(cfg)

    shell = ShellRunner(mode=cfg["mode"], adb_serial=cfg.get("adb_serial", ""))
    access_ok, access_msg = shell.check_access()
    if not access_ok:
        print(
            f"Cannot access {cfg['mode']} shell ({access_msg})",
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
                print(f"[{acc['package_name']}] Invalid config: {exc}", file=sys.stderr)
                ok_all = False
                continue
            mon = RobloxClientMonitor(
                shell=shell,
                package_name=acc["package_name"],
                launch_uri=uri,
                relaunch_delay_seconds=float(cfg.get("relaunch_delay_seconds", 4)),
            )
            if not mon.relaunch("Manual test launch (--test-launch)"):
                ok_all = False
        return 0 if ok_all else 1

    logger = _build_logger(config_path, cfg, echo_stdout=False)
    try:
        runner = MultiAccountRunner(config=cfg, shell=shell, api=api, logger=logger)
    except ValueError as exc:
        print(f"Invalid config: {exc}", file=sys.stderr)
        return 1

    runner.run_dashboard_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
