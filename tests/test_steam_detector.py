"""Tests for native Linux /proc + Steam appmanifest_*.acf game auto-detector."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "py_modules"))

from ddi.steam_detector import (
    SteamProcessDetector,
    parse_appmanifest_name,
    parse_library_folders_vdf,
)


class TestSteamDetector(unittest.TestCase):
    def test_parse_vdf_and_acf(self) -> None:
        vdf = """
"libraryfolders"
{
\t"0"
\t{
\t\t"path"\t\t"/home/deck/.local/share/Steam"
\t}
\t"1"
\t{
\t\t"path"\t\t"/run/media/mmcblk0p1/SteamLibrary"
\t}
}
"""
        libs = parse_library_folders_vdf(vdf)
        self.assertEqual(
            libs,
            ["/home/deck/.local/share/Steam", "/run/media/mmcblk0p1/SteamLibrary"],
        )

        acf = '"AppState"\n{\n\t"appid"\t\t"2142790"\n\t"name"\t\t"Sample App"\n}\n'
        self.assertEqual(parse_appmanifest_name(acf), "Sample App")

    def test_detect_running_game_on_sd_library_and_ignore_proton(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = os.path.join(tmp, "home")
            sd_lib = os.path.join(tmp, "sd_library")
            proc = os.path.join(tmp, "proc")

            os.makedirs(os.path.join(home, ".local", "share", "Steam", "steamapps"))
            os.makedirs(os.path.join(sd_lib, "steamapps"))
            os.makedirs(os.path.join(proc, "500"))
            os.makedirs(os.path.join(proc, "501"))

            with open(
                os.path.join(home, ".local", "share", "Steam", "steamapps", "libraryfolders.vdf"),
                "w",
                encoding="utf-8",
            ) as fh:
                fh.write(f'"libraryfolders"\n{{\n"0"\n{{\n"path"\t"{sd_lib}"\n}}\n}}\n')

            with open(
                os.path.join(sd_lib, "steamapps", "appmanifest_2142790.acf"),
                "w",
                encoding="utf-8",
            ) as fh:
                fh.write('"AppState"\n{\n"appid"\t"2142790"\n"name"\t"Sample App"\n}\n')

            # Process 500: Proton Experimental (should be ignored)
            with open(os.path.join(proc, "500", "environ"), "wb") as fh:
                fh.write(b"SteamAppId=1493710\x00HOME=/home/deck\x00")
            with open(os.path.join(proc, "500", "cmdline"), "wb") as fh:
                fh.write(b"proton\x00")

            # Process 501: Actual game running
            with open(os.path.join(proc, "501", "environ"), "wb") as fh:
                fh.write(b"SteamAppId=2142790\x00HOME=/home/deck\x00")
            with open(os.path.join(proc, "501", "cmdline"), "wb") as fh:
                fh.write(b"/games/SampleApp.exe\x00")

            detector = SteamProcessDetector(user_home=home, proc_root=proc)
            detected = detector.detect_running_game()
            self.assertIsNotNone(detected)
            assert detected is not None
            self.assertEqual(detected.app_id, "2142790")
            self.assertEqual(detected.title, "Sample App")
            self.assertTrue(detected.is_steam_game)

    def test_ignores_orphaned_reaper_and_stopped_processes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = os.path.join(tmp, "home")
            steamapps = os.path.join(home, ".local", "share", "Steam", "steamapps")
            proc = os.path.join(tmp, "proc")
            os.makedirs(steamapps, exist_ok=True)
            for pid in ("100", "200", "201", "202"):
                os.makedirs(os.path.join(proc, pid), exist_ok=True)

            with open(os.path.join(steamapps, "appmanifest_1091500.acf"), "w", encoding="utf-8") as fh:
                fh.write('"AppState"\n{\n"appid"\t"1091500"\n"name"\t"Cyberpunk 2077"\n}\n')

            # PID 100: systemd --user
            with open(os.path.join(proc, "100", "comm"), "w", encoding="utf-8") as fh:
                fh.write("systemd\n")
            with open(os.path.join(proc, "100", "stat"), "w", encoding="utf-8") as fh:
                fh.write("100 (systemd) S 1 100 100\n")

            # PID 200: orphaned Steam reaper adopted by systemd --user (PPID=100)
            with open(os.path.join(proc, "200", "cmdline"), "wb") as fh:
                fh.write(b"/steam/reaper\x00SteamLaunch\x00AppId=1091500\x00--\x00proton\x00")
            with open(os.path.join(proc, "200", "stat"), "w", encoding="utf-8") as fh:
                fh.write("200 (reaper) S 100 200 200\n")

            # PID 201: child of orphaned reaper (even if sleeping 'S') -> must be ignored
            with open(os.path.join(proc, "201", "cmdline"), "wb") as fh:
                fh.write(b"Cyberpunk2077.exe\x00")
            with open(os.path.join(proc, "201", "environ"), "wb") as fh:
                fh.write(b"SteamAppId=1091500\x00")
            with open(os.path.join(proc, "201", "stat"), "w", encoding="utf-8") as fh:
                fh.write("201 (GameThread) S 200 200 200\n")

            # PID 202: stopped ('T') process with SteamAppId -> must be ignored
            with open(os.path.join(proc, "202", "cmdline"), "wb") as fh:
                fh.write(b"OtherGame.exe\x00")
            with open(os.path.join(proc, "202", "environ"), "wb") as fh:
                fh.write(b"SteamAppId=1091500\x00")
            with open(os.path.join(proc, "202", "stat"), "w", encoding="utf-8") as fh:
                fh.write("202 (OtherGame) T 999 202 202\n")

            detector = SteamProcessDetector(user_home=home, proc_root=proc)
            self.assertIsNone(detector.detect_running_game())


if __name__ == "__main__":
    unittest.main()
