import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

import rejoin


class FakeShell:
    def __init__(self, handler=None, bytes_handler=None):
        self.commands = []
        self.handler = handler or (lambda cmd: (0, "", ""))
        self.bytes_handler = bytes_handler or (lambda cmd: (1, b"", ""))

    def run(self, cmd, timeout=None):
        self.commands.append(cmd)
        return self.handler(cmd)

    def run_bytes(self, cmd, timeout=None):
        self.commands.append(cmd)
        return self.bytes_handler(cmd)

    def check_access(self):
        return True, "uid=0(root)"


class TestBuildLaunchUri(unittest.TestCase):
    def test_place_id_only(self):
        self.assertEqual(
            rejoin.build_launch_uri(place_id="2753915549", private_server_url=""),
            "roblox://placeId=2753915549",
        )

    def test_classic_vip_link(self):
        url = "https://www.roblox.com/games/2753915549/Blox-Fruits?privateServerLinkCode=1234567890"
        self.assertEqual(
            rejoin.build_launch_uri(place_id="", private_server_url=url),
            "roblox://placeId=2753915549&linkCode=1234567890",
        )

    def test_share_server_link_kept_intact(self):
        url = "https://www.roblox.com/share?code=abc123def&type=Server"
        self.assertEqual(
            rejoin.build_launch_uri(place_id="2753915549", private_server_url=url),
            url,
        )

    def test_raw_roblox_scheme_kept_intact(self):
        uri = "roblox://placeId=123&linkCode=999"
        self.assertEqual(
            rejoin.build_launch_uri(place_id="", private_server_url=uri),
            uri,
        )

    def test_empty_inputs_raise(self):
        with self.assertRaises(ValueError):
            rejoin.build_launch_uri(place_id="", private_server_url="")

    def test_public_game_url_extracts_place_id(self):
        url = "https://www.roblox.com/games/1537690962/Bee-Swarm-Simulator"
        self.assertEqual(
            rejoin.build_launch_uri(place_id="", private_server_url=url),
            "roblox://placeId=1537690962",
        )


class TestRobloxApiClient(unittest.TestCase):
    def test_search_games_parses_omni_search_and_handles_errors(self):
        api = rejoin.RobloxApiClient()
        payload = {
            "searchResults": [
                {
                    "contentGroupType": "Game",
                    "contents": [
                        {"name": "Bee Swarm Simulator", "rootPlaceId": 1537690962, "playerCount": 25000},
                        {"name": "Bee Swarm Simulator", "rootPlaceId": 1537690962, "playerCount": 25000},
                        {"name": "Fisch", "rootPlaceId": 16732694052, "playerCount": 90000},
                    ],
                }
            ]
        }
        with unittest.mock.patch.object(api, "_get_json", return_value=(200, payload)):
            games = api.search_games("Bee Swarm")
            self.assertEqual(len(games), 2)
            self.assertEqual(games[0]["place_id"], "1537690962")
            self.assertEqual(games[1]["name"], "Fisch")

        with unittest.mock.patch.object(api, "_get_json", side_effect=OSError("network down")):
            self.assertEqual(api.search_games("Fisch"), [])


class TestShellAndDiscovery(unittest.TestCase):
    def test_shell_runner_avoids_double_su_when_already_root(self):
        root_shell = rejoin.ShellRunner(mode="root", is_root_fn=lambda: True)
        self.assertEqual(root_shell._build_command("id"), ["sh", "-c", "id"])

        non_root_shell = rejoin.ShellRunner(mode="root", is_root_fn=lambda: False)
        self.assertEqual(non_root_shell._build_command("id"), ["su", "-c", "id"])

    def test_scan_roblox_packages_finds_main_and_clones(self):
        pm_output = "\n".join(
            [
                "package:com.android.settings",
                "package:com.roblox.clien2",
                "package:com.roblox.client",
                "package:com.whatsapp",
                "package:com.rbx.clone1",
                "package:com.roblox.client",
            ]
        )
        shell = FakeShell(lambda cmd: (0, pm_output, "") if cmd == "pm list packages" else (1, "", ""))
        pkgs = rejoin.scan_roblox_packages(shell)
        self.assertEqual(pkgs, ["com.roblox.client", "com.rbx.clone1", "com.roblox.clien2"])

    def test_normalize_accounts_legacy_and_array(self):
        legacy_cfg = dict(rejoin.DEFAULT_CONFIG)
        legacy_cfg.update({"package_name": "com.roblox.client", "place_id": "2753915549", "username": "Tester"})
        accs = rejoin.normalize_accounts(legacy_cfg)
        self.assertEqual(len(accs), 1)
        self.assertEqual(accs[0]["package_name"], "com.roblox.client")
        self.assertEqual(accs[0]["place_id"], "2753915549")

        multi_cfg = dict(rejoin.DEFAULT_CONFIG)
        multi_cfg["accounts"] = [
            {"package_name": "com.roblox.client", "place_id": "111", "enabled": True},
            {"package_name": "com.roblox.clien1", "place_id": "222", "enabled": False},
        ]
        accs_multi = rejoin.normalize_accounts(multi_cfg)
        self.assertEqual(len(accs_multi), 2)
        self.assertEqual(accs_multi[0]["enabled"], True)
        self.assertFalse(accs_multi[1]["enabled"])

    def test_parse_adb_devices(self):
        sample = "\n".join(
            [
                "List of devices attached",
                "127.0.0.1:5555\tdevice",
                "emulator-5554\toffline",
                "192.168.1.5:41235\tunauthorized",
                "",
            ]
        )
        self.assertEqual(
            rejoin.parse_adb_devices(sample),
            [
                ("127.0.0.1:5555", "device"),
                ("emulator-5554", "offline"),
                ("192.168.1.5:41235", "unauthorized"),
            ],
        )

    def test_adb_connect_and_auto_connect(self):
        with unittest.mock.patch.object(
            rejoin,
            "_run_adb_cli",
            side_effect=[
                (0, "connected to 127.0.0.1:5555", ""),
                (0, "failed to connect to 127.0.0.1:9999", ""),
            ],
        ):
            ok1, _ = rejoin.adb_connect("127.0.0.1:5555")
            ok2, _ = rejoin.adb_connect("127.0.0.1:9999")
            self.assertTrue(ok1)
            self.assertFalse(ok2)

        with unittest.mock.patch.object(
            rejoin,
            "list_adb_devices",
            side_effect=[[], [("127.0.0.1:5555", "device")]],
        ), unittest.mock.patch.object(
            rejoin,
            "adb_connect",
            return_value=(True, "connected to 127.0.0.1:5555"),
        ) as mock_conn:
            found = rejoin.auto_connect_adb(["127.0.0.1:5555", "10.0.2.2:5555"])
            self.assertEqual(found, ["127.0.0.1:5555"])
            mock_conn.assert_called_once()


class TestRobloxClientMonitor(unittest.TestCase):
    def test_process_running_checks_numeric_pid(self):
        shell = FakeShell(lambda cmd: (0, "14322 14390", "") if cmd.startswith("pidof") else (1, "", ""))
        mon = rejoin.RobloxClientMonitor(shell, "com.roblox.client", "roblox://placeId=1")
        self.assertTrue(mon.is_process_running())

        shell_down = FakeShell(lambda cmd: (1, "", ""))
        mon_down = rejoin.RobloxClientMonitor(shell_down, "com.roblox.client", "roblox://placeId=1")
        self.assertFalse(mon_down.is_process_running())

    def test_foreground_detection_android_versions_and_fallback(self):
        shell_top = FakeShell(
            lambda cmd: (
                0,
                "  topResumedActivity=ActivityRecord{abc u0 com.roblox.client/.ActivityStartup t12}",
                "",
            )
            if "dumpsys activity activities" in cmd
            else (0, "", "")
        )
        mon = rejoin.RobloxClientMonitor(shell_top, "com.roblox.client", "roblox://placeId=1")
        self.assertTrue(mon.is_in_foreground())

        shell_bg = FakeShell(
            lambda cmd: (
                0,
                "  mResumedActivity: ActivityRecord{xyz u0 com.android.launcher3/.Launcher t1}",
                "",
            )
            if "dumpsys activity activities" in cmd
            else (0, "", "")
        )
        mon_bg = rejoin.RobloxClientMonitor(shell_bg, "com.roblox.client", "roblox://placeId=1")
        self.assertFalse(mon_bg.is_in_foreground())

        shell_win = FakeShell(
            lambda cmd: (0, "other stuff", "")
            if "dumpsys activity activities" in cmd
            else (0, "  mCurrentFocus=Window{123 u0 com.roblox.client/com.roblox.client.ActivityNativeMain}", "")
        )
        mon_win = rejoin.RobloxClientMonitor(shell_win, "com.roblox.client", "roblox://placeId=1")
        self.assertTrue(mon_win.is_in_foreground())

        shell_empty = FakeShell(lambda cmd: (0, "", ""))
        mon_empty = rejoin.RobloxClientMonitor(shell_empty, "com.roblox.client", "roblox://placeId=1")
        self.assertTrue(mon_empty.is_in_foreground())

    def test_log_disconnect_ignores_baseline_catches_errors_and_handles_rotation(self):
        state = {
            "latest": "/data/data/com.roblox.client/files/appData/logs/log1.log",
            "lines": [
                "2026-12-08 Info: Started",
                "2026-12-08 Error Code: 277",
            ],
        }

        def handler(cmd):
            if "for d in" in cmd:
                return (0, state["latest"], "")
            if cmd.startswith("wc -l <"):
                return (0, str(len(state["lines"])), "")
            if cmd.startswith("sed -n"):
                range_part = cmd.split("'")[1]
                start = int(range_part.split(",")[0])
                selected = "\n".join(state["lines"][start - 1 :])
                return (0, selected, "")
            return (0, "", "")

        shell = FakeShell(handler)
        mon = rejoin.RobloxClientMonitor(shell, "com.roblox.client", "roblox://placeId=1")
        mon.snapshot_log_baseline()

        self.assertIsNone(mon.check_log_disconnect())

        state["lines"].append("2026-12-08 Disconnected: Error Code: 277")
        reason = mon.check_log_disconnect()
        self.assertIsNotNone(reason)
        self.assertIn("277", reason)

        state["latest"] = "/data/data/com.roblox.client/files/appData/logs/log2.log"
        state["lines"] = ["2026-12-08 Connection lost while joining"]
        reason2 = mon.check_log_disconnect()
        self.assertIsNotNone(reason2)
        self.assertIn("Connection lost", reason2)

    def test_relaunch_quotes_ampersand_and_falls_back(self):
        calls = []

        def handler(cmd):
            calls.append(cmd)
            if "ActivityProtocolLaunch" in cmd:
                return (1, "", "Error: Activity class does not exist")
            return (0, "Starting: Intent ...", "")

        shell = FakeShell(handler)
        uri = "roblox://placeId=2753915549&linkCode=98765"
        mon = rejoin.RobloxClientMonitor(
            shell,
            "com.roblox.client",
            uri,
            relaunch_delay_seconds=0,
            sleep_fn=lambda _: None,
        )
        ok = mon.relaunch("test")
        self.assertTrue(ok)
        self.assertEqual(mon.last_launch_error, "")
        self.assertEqual(calls[0], "am force-stop com.roblox.client")
        self.assertIn("KEYCODE_WAKEUP", calls[1])
        self.assertNotIn(" -p ", calls[2])
        self.assertIn("ActivityProtocolLaunch", calls[2])
        self.assertIn(f"'{uri}'", calls[2])
        self.assertIn("am start --user 0 -a android.intent.action.VIEW", calls[3])
        self.assertIn(f"'{uri}'", calls[3])

    def test_relaunch_failure_records_error_and_alternate_uri(self):
        self.assertEqual(
            rejoin._alternate_roblox_uri("roblox://placeId=107573139811370"),
            "roblox://experiences/start?placeId=107573139811370",
        )
        shell = FakeShell(lambda cmd: (1, "", "Error: Unable to resolve intent") if cmd.startswith(("am start", "monkey")) else (0, "", ""))
        mon = rejoin.RobloxClientMonitor(
            shell,
            "com.roblox.client",
            "roblox://placeId=107573139811370",
            relaunch_delay_seconds=0,
            sleep_fn=lambda _: None,
        )
        ok = mon.relaunch("test")
        self.assertFalse(ok)
        self.assertIn("Unable to resolve intent", mon.last_launch_error)

        api = MagicMock()
        cfg = dict(rejoin.DEFAULT_CONFIG)
        cfg["discord_webhook_url"] = "https://discord.com/api/webhooks/123/abc"
        runner = rejoin.AutoRejoinRunner(cfg, mon, api, sleep_fn=lambda _: None)
        runner.trigger_rejoin("Crash", now=10.0)
        sent_msg = api.send_discord_webhook.call_args[0][1]
        self.assertIn("Unable to resolve intent", sent_msg)


class TestAutoRejoinRunner(unittest.TestCase):
    def _make_runner(self, config_overrides=None):
        cfg = dict(rejoin.DEFAULT_CONFIG)
        cfg.update(
            {
                "place_id": "2753915549",
                "user_id": 12345,
                "startup_process_grace_seconds": 15,
                "join_grace_period_seconds": 75,
                "presence_check_interval_seconds": 30,
                "presence_offline_strikes": 2,
                "relaunch_delay_seconds": 0,
            }
        )
        if config_overrides:
            cfg.update(config_overrides)

        monitor = MagicMock()
        monitor.package_name = cfg["package_name"]
        monitor.relaunch.return_value = True
        monitor.is_process_running.return_value = True
        monitor.is_in_foreground.return_value = True
        monitor.check_log_disconnect.return_value = None
        monitor.check_screen_freeze.return_value = None

        api = MagicMock()
        api.get_user_presence.return_value = 2

        runner = rejoin.AutoRejoinRunner(
            config=cfg,
            monitor=monitor,
            api=api,
            logger=None,
            sleep_fn=lambda _: None,
        )
        return runner, monitor, api

    def test_grace_periods_and_crash_rejoin(self):
        runner, monitor, api = self._make_runner()

        self.assertIn("Initial launch", runner.check_once(now=100.0))
        self.assertEqual(monitor.relaunch.call_count, 1)

        monitor.is_process_running.return_value = False
        self.assertIsNone(runner.check_once(now=110.0))

        reason = runner.check_once(now=116.0)
        self.assertIsNotNone(reason)
        self.assertIn("Process", reason)
        self.assertEqual(monitor.relaunch.call_count, 2)

        monitor.is_process_running.return_value = True
        api.get_user_presence.return_value = 0
        self.assertIsNone(runner.check_once(now=160.0))
        api.get_user_presence.assert_not_called()

    def test_presence_strikes_and_transient_none(self):
        runner, monitor, api = self._make_runner()
        runner.check_once(now=0.0)

        api.get_user_presence.return_value = None
        self.assertIsNone(runner.check_once(now=80.0))
        self.assertEqual(runner.presence_offline_count, 0)

        api.get_user_presence.return_value = 1
        self.assertIsNone(runner.check_once(now=115.0))
        self.assertEqual(runner.presence_offline_count, 1)

        reason = runner.check_once(now=150.0)
        self.assertIsNotNone(reason)
        self.assertIn("Presence API", reason)
        self.assertEqual(monitor.relaunch.call_count, 2)

    def test_scheduled_max_uptime_restart(self):
        runner, monitor, _ = self._make_runner({"max_uptime_minutes": 10})
        runner.check_once(now=0.0)
        self.assertIsNone(runner.check_once(now=599.0))
        reason = runner.check_once(now=600.0)
        self.assertIsNotNone(reason)
        self.assertIn("10", reason)
        self.assertEqual(monitor.relaunch.call_count, 2)


class TestMultiAccountRunner(unittest.TestCase):
    def test_multi_clone_disables_foreground_and_handles_individual_crash(self):
        cfg = dict(rejoin.DEFAULT_CONFIG)
        cfg.update(
            {
                "check_foreground": True,
                "startup_process_grace_seconds": 10,
                "join_grace_period_seconds": 60,
                "accounts": [
                    {"package_name": "com.roblox.client", "place_id": "2753915549", "enabled": True, "label": "Main"},
                    {"package_name": "com.roblox.clien1", "place_id": "2753915549", "enabled": True, "label": "Alt1"},
                ],
            }
        )

        monitors = {}

        def fake_factory(**kwargs):
            pkg = kwargs["package_name"]
            mon = MagicMock()
            mon.package_name = pkg
            mon.relaunch.return_value = True
            mon.is_process_running.return_value = True
            mon.is_in_foreground.return_value = False
            mon.check_log_disconnect.return_value = None
            mon.check_screen_freeze.return_value = None
            monitors[pkg] = mon
            return mon

        multi = rejoin.MultiAccountRunner(
            config=cfg,
            shell=FakeShell(),
            api=MagicMock(),
            sleep_fn=lambda _: None,
            monitor_factory=fake_factory,
        )

        self.assertEqual(len(multi.entries), 2)
        self.assertFalse(multi.entries[0]["config"]["check_foreground"])
        self.assertFalse(multi.entries[1]["config"]["check_foreground"])

        # Initial launch for both
        res0 = multi.check_once_all(now=0.0)
        self.assertIn("Initial launch", res0["com.roblox.client"])
        self.assertIn("Initial launch", res0["com.roblox.clien1"])

        # Crash only on Alt1 at t=20; Main remains healthy
        monitors["com.roblox.clien1"].is_process_running.return_value = False
        res1 = multi.check_once_all(now=20.0)
        self.assertIsNone(res1["com.roblox.client"])
        self.assertIsNotNone(res1["com.roblox.clien1"])
        self.assertIn("Process", res1["com.roblox.clien1"])

        dashboard = multi.render_dashboard(now=25.0)
        self.assertIn("LIVE DASHBOARD", dashboard)
        self.assertIn("com.roblox.client", dashboard)
        self.assertIn("com.roblox.clien1", dashboard)
        self.assertIn("ACTIVITY", dashboard)
        self.assertTrue(len(multi.activity_log) >= 3)
        expected_w = rejoin.Ui.width()
        for line in dashboard.splitlines():
            self.assertEqual(rejoin.Ui.visible_len(line), expected_w)


class TestVSPhoneFeatures(unittest.TestCase):
    def test_parse_meminfo_and_ram_dashboard_display(self):
        modern = "\n".join(
            [
                "MemTotal:        4194304 kB",
                "MemFree:          524288 kB",
                "MemAvailable:    1572864 kB",
            ]
        )
        info = rejoin.parse_meminfo(modern)
        self.assertIsNotNone(info)
        self.assertEqual(info["total_mb"], 4096)
        self.assertEqual(info["available_mb"], 1536)
        self.assertEqual(info["used_mb"], 2560)
        self.assertEqual(info["used_percent"], 62)

        legacy = "\n".join(
            [
                "MemTotal:        2097152 kB",
                "MemFree:          262144 kB",
                "Buffers:          131072 kB",
                "Cached:           131072 kB",
            ]
        )
        info_legacy = rejoin.parse_meminfo(legacy)
        self.assertIsNotNone(info_legacy)
        self.assertEqual(info_legacy["total_mb"], 2048)
        self.assertEqual(info_legacy["available_mb"], 512)

        shell = FakeShell(lambda cmd: (0, modern, "") if "meminfo" in cmd else (0, "", ""))
        cfg = dict(rejoin.DEFAULT_CONFIG)
        cfg["accounts"] = [{"package_name": "com.roblox.client", "place_id": "123", "enabled": True}]
        multi = rejoin.MultiAccountRunner(
            config=cfg,
            shell=shell,
            api=MagicMock(),
            sleep_fn=lambda _: None,
        )
        dash = multi.render_dashboard(now=10.0)
        self.assertIn("1536/4096 MB free", dash)
        self.assertIn("Net:", dash)

    def test_auto_clear_cache_periodic_and_low_ram(self):
        mem_low = "MemTotal: 4194304 kB\nMemAvailable: 204800 kB\n"
        mem_ok = "MemTotal: 4194304 kB\nMemAvailable: 2097152 kB\n"
        state = {"mem": mem_ok}

        def handler(cmd):
            if "meminfo" in cmd:
                return (0, state["mem"], "")
            return (0, "Starting: Intent ...", "")

        shell = FakeShell(handler)
        mon = rejoin.RobloxClientMonitor(
            shell=shell,
            package_name="com.roblox.client",
            launch_uri="roblox://placeId=123",
            relaunch_delay_seconds=0,
            sleep_fn=lambda _: None,
        )
        cfg = dict(rejoin.DEFAULT_CONFIG)
        cfg.update(
            {
                "clear_cache_every_rejoins": 2,
                "low_ram_threshold_mb": 300,
                "discord_webhook_url": "",
            }
        )
        api = MagicMock()
        runner = rejoin.AutoRejoinRunner(cfg, mon, api, sleep_fn=lambda _: None)

        # Rejoin #1: RAM OK, 1 % 2 != 0 -> no cache clear
        runner.trigger_rejoin("Initial launch", now=0.0)
        self.assertEqual(runner.cache_clear_count, 0)
        self.assertFalse(any("/cache" in c for c in shell.commands))

        # Rejoin #2: 2 % 2 == 0 -> periodic cache clear (no am kill-all since RAM OK)
        shell.commands.clear()
        runner.trigger_rejoin("Crash", now=100.0)
        self.assertEqual(runner.cache_clear_count, 1)
        self.assertTrue(any("/data/data/com.roblox.client/cache" in c for c in shell.commands))
        self.assertFalse(any("am kill-all" in c for c in shell.commands))

        # Rejoin #3: RAM low (200 MB < 300 MB) -> cache clear + am kill-all
        shell.commands.clear()
        state["mem"] = mem_low
        runner.trigger_rejoin("Crash", now=200.0)
        self.assertEqual(runner.cache_clear_count, 2)
        self.assertTrue(any("/data/data/com.roblox.client/cache" in c for c in shell.commands))
        self.assertTrue(any("am kill-all" in c for c in shell.commands))

    def test_discord_embed_screenshot_and_heartbeat(self):
        fake_png = rejoin.PNG_MAGIC + b"IHDRFAKEPNGDATA"
        shell = FakeShell(
            handler=lambda cmd: (0, "MemTotal: 4194304 kB\nMemAvailable: 2097152 kB\n", "")
            if "meminfo" in cmd
            else (0, "Starting: Intent ...", ""),
            bytes_handler=lambda cmd: (0, fake_png, "") if "screencap" in cmd else (1, b"", ""),
        )

        captured = rejoin.capture_screenshot(shell)
        self.assertEqual(captured, fake_png)

        body, content_type = rejoin._encode_multipart_form_data(
            payload_json={"embeds": [{"title": "Test"}]},
            file_field="files[0]",
            filename="screenshot.png",
            file_bytes=fake_png,
        )
        self.assertIn("multipart/form-data; boundary=", content_type)
        self.assertIn(b'name="payload_json"', body)
        self.assertIn(b'filename="screenshot.png"', body)
        self.assertIn(fake_png, body)

        # Trigger rejoin with webhook + screenshot attached
        api = MagicMock()
        api.check_internet.return_value = True
        api.send_discord_webhook.return_value = True
        cfg = dict(rejoin.DEFAULT_CONFIG)
        cfg.update(
            {
                "discord_webhook_url": "https://discord.com/api/webhooks/1/tok",
                "discord_attach_screenshot": True,
                "discord_heartbeat_minutes": 30,
                "relaunch_delay_seconds": 0,
                "accounts": [
                    {
                        "package_name": "com.roblox.client",
                        "place_id": "2753915549",
                        "enabled": True,
                        "label": "VSPhone-1",
                    }
                ],
            }
        )
        multi = rejoin.MultiAccountRunner(
            config=cfg,
            shell=shell,
            api=api,
            sleep_fn=lambda _: None,
        )
        # Initial launch at t=0 sets heartbeat baseline without sending heartbeat yet
        multi.check_once_all(now=0.0)
        self.assertEqual(api.send_discord_webhook.call_count, 1)
        kwargs0 = api.send_discord_webhook.call_args.kwargs
        self.assertIn("embed", kwargs0)
        self.assertIsNone(kwargs0["image_bytes"])  # Initial launch skips screenshot

        # Disconnect rejoin sends embed + screenshot captured before force-stop
        multi.entries[0]["runner"].trigger_rejoin("Log disconnect (Error Code: 277)", now=100.0)
        kwargs1 = api.send_discord_webhook.call_args.kwargs
        self.assertEqual(kwargs1["image_bytes"], fake_png)
        self.assertIn("Roblox Auto Rejoin Triggered", kwargs1["embed"]["title"])

        # Heartbeat at t=1800s (30 min) sends summary embed + screenshot
        sent_before = api.send_discord_webhook.call_count
        self.assertFalse(multi.maybe_send_heartbeat(now=1799.0))
        self.assertTrue(multi.maybe_send_heartbeat(now=1800.0))
        self.assertEqual(api.send_discord_webhook.call_count, sent_before + 1)
        hb_kwargs = api.send_discord_webhook.call_args.kwargs
        self.assertIn("Heartbeat Report", hb_kwargs["embed"]["title"])
        self.assertEqual(hb_kwargs["image_bytes"], fake_png)

    def test_network_check_delays_rejoin_with_backoff_until_online(self):
        cfg = dict(rejoin.DEFAULT_CONFIG)
        cfg.update(
            {
                "enable_network_check": True,
                "network_retry_backoff_seconds": 15,
                "startup_process_grace_seconds": 10,
                "relaunch_delay_seconds": 0,
            }
        )
        monitor = MagicMock()
        monitor.package_name = "com.roblox.client"
        monitor.shell = FakeShell()
        monitor.relaunch.return_value = True
        monitor.is_process_running.return_value = False

        api = MagicMock()
        api.check_internet.return_value = False

        runner = rejoin.AutoRejoinRunner(cfg, monitor, api, sleep_fn=lambda _: None)

        # Offline at t=0: should NOT launch, backoff=15s
        self.assertIsNone(runner.check_once(now=0.0))
        self.assertEqual(monitor.relaunch.call_count, 0)
        self.assertFalse(runner.network_ok)
        self.assertEqual(api.check_internet.call_count, 1)

        # Still inside backoff window at t=10: should NOT even call check_internet again
        self.assertIsNone(runner.check_once(now=10.0))
        self.assertEqual(api.check_internet.call_count, 1)

        # Backoff expired at t=15, still offline -> backoff doubles to 30s (next=45)
        self.assertIsNone(runner.check_once(now=15.0))
        self.assertEqual(api.check_internet.call_count, 2)
        self.assertEqual(runner.next_network_retry_at, 45.0)

        # Internet returns at t=45 -> launches immediately and resets backoff
        api.check_internet.return_value = True
        reason = runner.check_once(now=45.0)
        self.assertEqual(reason, "Initial launch")
        self.assertTrue(runner.network_ok)
        self.assertEqual(runner.network_backoff_step, 0)
        self.assertIsNone(runner.pending_rejoin_reason)
        self.assertEqual(monitor.relaunch.call_count, 1)

        # Log disconnect occurs while offline -> reason is preserved until online
        monitor.is_process_running.return_value = True
        monitor.is_in_foreground.return_value = True
        monitor.check_log_disconnect.side_effect = ["Log disconnect (Error Code: 277)", None]
        api.check_internet.return_value = False
        self.assertIsNone(runner.check_once(now=200.0))
        self.assertEqual(runner.pending_rejoin_reason, "Log disconnect (Error Code: 277)")
        self.assertEqual(monitor.relaunch.call_count, 1)

        api.check_internet.return_value = True
        reason2 = runner.check_once(now=220.0)
        self.assertEqual(reason2, "Log disconnect (Error Code: 277)")
        self.assertEqual(monitor.relaunch.call_count, 2)

    def test_logger_rotates_files_when_exceeding_max_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "rejoin.log"
            logger = rejoin.Logger(
                log_path,
                echo_stdout=False,
                max_bytes=80,
                backup_count=2,
            )
            for idx in range(10):
                logger.log(f"event number {idx} " + ("x" * 40))

            self.assertTrue(log_path.exists())
            self.assertTrue(Path(f"{log_path}.1").exists())
            self.assertTrue(Path(f"{log_path}.2").exists())
            self.assertFalse(Path(f"{log_path}.3").exists())

    def test_ui_box_alignment_and_progress_bar(self):
        for w in (46, 50, 64):
            lines = [
                rejoin.Ui.top(w, title="● LIVE DASHBOARD"),
                rejoin.Ui.row(f"{rejoin.Ansi.GREEN}Hello{rejoin.Ansi.RESET} world", width=w),
                rejoin.Ui.split_row(
                    f"{rejoin.Ansi.NEON_CYAN}com.roblox.client{rejoin.Ansi.RESET} (VeryLongAccountNameHere)",
                    rejoin.Ui.status_pill("ok", "● IN-GAME"),
                    width=w,
                ),
                rejoin.Ui.menu_item(
                    "1",
                    "Start Auto Rejoin Dashboard",
                    right_hint=rejoin.Ui.status_pill("ok", "LIVE"),
                    width=w,
                    highlight=True,
                ),
                rejoin.Ui.kv_row("Target", "https://www.roblox.com/games/1234567890/very-long-name-here", width=w),
                rejoin.Ui.sep(w, title="STATUS"),
                rejoin.Ui.soft_sep(w),
                rejoin.Ui.bottom(w),
            ]
            for line in lines:
                self.assertEqual(rejoin.Ui.visible_len(line), w)

        colored = f"{rejoin.Ansi.NEON_CYAN}abcdefghijklmno{rejoin.Ansi.RESET}"
        trunc = rejoin.Ui.truncate(colored, 8)
        self.assertEqual(rejoin.Ui.visible_len(trunc), 8)
        self.assertIn(rejoin.Ansi.NEON_CYAN, trunc)
        self.assertTrue(trunc.endswith(rejoin.Ansi.RESET))

        self.assertEqual(rejoin._format_target_summary("2753915549"), "Blox Fruits (2753915549)")
        self.assertEqual(
            rejoin._format_target_summary("2753915549", "https://www.roblox.com/share?code=abc&type=Server"),
            "Blox Fruits [VIP]",
        )
        self.assertEqual(rejoin._format_target_summary("", ""), "Not configured")

        bar = rejoin.Ui.progress_bar(50, bars=10, use_ansi=False)
        self.assertEqual(bar, "█████░░░░░")

    def test_proactive_low_ram_auto_restart_after_strikes(self):
        cfg = dict(rejoin.DEFAULT_CONFIG)
        cfg.update(
            {
                "low_ram_threshold_mb": 300,
                "low_ram_auto_restart": True,
                "low_ram_restart_strikes": 3,
                "max_uptime_minutes": 0,
                "join_grace_period_seconds": 60,
                "startup_process_grace_seconds": 10,
                "relaunch_delay_seconds": 0,
                "enable_network_check": False,
            }
        )
        monitor = MagicMock()
        monitor.package_name = "com.roblox.client"
        monitor.shell = FakeShell(
            lambda cmd: (0, "MemTotal: 4194304 kB\nMemAvailable: 204800 kB\n", "")
            if "meminfo" in cmd
            else (0, "", "")
        )
        monitor.relaunch.return_value = True
        monitor.is_process_running.return_value = True
        monitor.is_in_foreground.return_value = True
        monitor.check_log_disconnect.return_value = None

        api = MagicMock()
        runner = rejoin.AutoRejoinRunner(cfg, monitor, api, sleep_fn=lambda _: None)

        # Initial launch at t=0
        self.assertEqual(runner.check_once(now=0.0), "Initial launch")

        # Low RAM strike 1 & 2 -> no restart yet
        low_ram = {"total_mb": 4096, "available_mb": 200, "used_mb": 3896, "used_percent": 95}
        ok_ram = {"total_mb": 4096, "available_mb": 1200, "used_mb": 2896, "used_percent": 71}
        self.assertIsNone(runner.check_once(now=70.0, ram_info=low_ram))
        self.assertEqual(runner.low_ram_strikes, 1)
        self.assertIsNone(runner.check_once(now=85.0, ram_info=low_ram))
        self.assertEqual(runner.low_ram_strikes, 2)

        # Recovery resets strikes
        self.assertIsNone(runner.check_once(now=100.0, ram_info=ok_ram))
        self.assertEqual(runner.low_ram_strikes, 0)

        # 3 consecutive low RAM strikes -> triggers auto-restart + cache clear + trim
        self.assertIsNone(runner.check_once(now=115.0, ram_info=low_ram))
        self.assertIsNone(runner.check_once(now=130.0, ram_info=low_ram))
        reason = runner.check_once(now=145.0, ram_info=low_ram)
        self.assertIsNotNone(reason)
        self.assertIn("Low RAM auto-restart", reason)
        self.assertEqual(runner.low_ram_strikes, 0)
        self.assertTrue(monitor.relaunch.call_args.kwargs.get("clear_cache"))
        self.assertTrue(monitor.relaunch.call_args.kwargs.get("trim_memory"))


if __name__ == "__main__":
    unittest.main()
