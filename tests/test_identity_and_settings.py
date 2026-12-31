"""Tests for OS/hardware identity detection, Rich Presence formatting, and atomic settings."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "py_modules"))

from ddi.identity import (
    detect_system_identity,
    format_presence_texts,
    resolve_platform_badge,
    sanitize_discord_text,
)
from ddi.settings import PluginSettings, SettingsManager


class TestIdentity(unittest.TestCase):
    def _detect_with_files(self, os_release: str, product: str = "", board: str = ""):
        with tempfile.TemporaryDirectory() as tmp:
            os_rel = os.path.join(tmp, "os-release")
            prod = os.path.join(tmp, "product_name")
            brd = os.path.join(tmp, "board_name")
            with open(os_rel, "w", encoding="utf-8") as fh:
                fh.write(os_release)
            with open(prod, "w", encoding="utf-8") as fh:
                fh.write(product)
            with open(brd, "w", encoding="utf-8") as fh:
                fh.write(board)
            return detect_system_identity(
                os_release_paths=(os_rel,),
                dmi_product_path=prod,
                dmi_board_path=brd,
            )

    def test_detect_bazzite_deck(self) -> None:
        ident = self._detect_with_files(
            'NAME="Bazzite"\nID=bazzite\nPRETTY_NAME="Bazzite 41 (FROM Fedora Kinoite)"\n',
            product="Galileo",
        )
        self.assertTrue(ident.is_bazzite)
        self.assertFalse(ident.is_steamos)
        self.assertEqual(ident.distro_name, "Bazzite")
        self.assertEqual(ident.distro_icon_slug, "bazzite")
        self.assertEqual(ident.hardware_hint, "steam_deck")

    def test_detect_steamos_jupiter(self) -> None:
        ident = self._detect_with_files(
            'NAME="SteamOS"\nID=steamos\nPRETTY_NAME="SteamOS 3.6.20"\n',
            product="Jupiter",
        )
        self.assertTrue(ident.is_steamos)
        self.assertEqual(ident.distro_name, "SteamOS")
        self.assertEqual(ident.distro_icon_slug, "steamos")
        self.assertEqual(ident.hardware_hint, "steam_deck")

    def test_detect_steam_machine_and_htpc(self) -> None:
        sm = self._detect_with_files('ID=bazzite\nNAME="Bazzite"\n', product="Steam Machine")
        self.assertEqual(sm.hardware_hint, "steam_machine")

        htpc = self._detect_with_files('ID=fedora\nNAME="Fedora Linux 42 (Workstation)"\n', product="Custom HTPC")
        self.assertEqual(htpc.distro_name, "Fedora")
        self.assertEqual(htpc.hardware_hint, "htpc")

    def test_format_all_presence_modes(self) -> None:
        bazzite = self._detect_with_files('ID=bazzite\nNAME="Bazzite"\n')

        # 1. Generic fallback Client ID (app name is "Steam", so include title cleanly once)
        details, state = format_presence_texts("Sample App", "distro", bazzite, "en")
        self.assertEqual(details, "Ejecutando Sample App")
        self.assertEqual(state, "en Bazzite")

        details_en, state_en = format_presence_texts("Sample App", "distro", bazzite, "on")
        self.assertEqual(details_en, "Running Sample App")
        self.assertEqual(state_en, "on Bazzite")

        _, s_steamos = format_presence_texts("Sample App", "steamos", bazzite, "en")
        self.assertEqual(s_steamos, "en SteamOS")

        _, s_deck = format_presence_texts("Sample App", "steam_deck", bazzite, "en")
        self.assertEqual(s_deck, "en Steam Deck")

        _, s_sm = format_presence_texts("Sample App", "steam_machine", bazzite, "en")
        self.assertEqual(s_sm, "en Steam Machine")

        _, s_htpc = format_presence_texts("Sample App", "htpc", bazzite, "en")
        self.assertEqual(s_htpc, "en PC")

        d_only, s_only = format_presence_texts("Sample App", "app_only", bazzite, "en")
        self.assertEqual(d_only, "Sample App")
        self.assertIsNone(s_only)

        # 2. Catalog-matched app (minimalist: real title on Line 1, only "en Bazzite" on Line 2)
        cat_d, cat_s = format_presence_texts(
            "Celeste",
            "distro",
            bazzite,
            "en",
            app_name_matches_title=True,
            session_mode="gaming",
        )
        self.assertIsNone(cat_d)
        self.assertEqual(cat_s, "en Bazzite")

        cat_act_d, cat_act_s = format_presence_texts(
            "Celeste",
            "distro",
            bazzite,
            "en",
            app_name_matches_title=True,
            activity_text="Capítulo 3",
        )
        self.assertEqual(cat_act_d, "Capítulo 3")
        self.assertEqual(cat_act_s, "en Bazzite")

    def test_platform_badges_asset_key_and_external_url(self) -> None:
        bazzite = self._detect_with_files('ID=bazzite\nNAME="Bazzite"\n')

        label, img, slug = resolve_platform_badge("htpc", bazzite, "asset_key")
        self.assertEqual((label, img, slug), ("PC", "device_htpc", "htpc"))

        label2, img2, slug2 = resolve_platform_badge(
            "steam_machine",
            bazzite,
            "external_url",
            "https://cdn.example.com/icons/",
        )
        self.assertEqual(
            (label2, img2, slug2),
            ("Steam Machine", "https://cdn.example.com/icons/steam-machine.png", "steam-machine"),
        )

        self.assertEqual(resolve_platform_badge("app_only", bazzite), (None, None, None))
        self.assertEqual(resolve_platform_badge("game_only", bazzite), (None, None, None))

    def test_sanitize_discord_text_bounds(self) -> None:
        self.assertEqual(len(sanitize_discord_text("A")), 2)
        long_str = sanitize_discord_text("X" * 200, max_len=128)
        self.assertLessEqual(len(long_str), 128)
        self.assertTrue(long_str.endswith("…"))


class TestSettingsManager(unittest.TestCase):
    def test_atomic_save_validation_and_corruption_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mgr = SettingsManager(tmp)
            loaded = mgr.load()
            self.assertEqual(loaded.schema_version, 3)
            self.assertTrue(loaded.integration_enabled)
            self.assertEqual(loaded.presence_mode, "distro")
            self.assertTrue(loaded.auto_start_discord)
            self.assertFalse(loaded.report_home_menu)
            self.assertFalse(loaded.streamer_mode)
            self.assertEqual(loaded.user_pronouns, "")
            self.assertEqual(loaded.user_tag, "")
            self.assertFalse(loaded.include_prereleases)

            updated = mgr.update(
                {
                    "presence_mode": "htpc",
                    "notification_duration_ms": 999999,  # should clamp to 15000
                    "discord_client_id": "not-digits!!",  # invalid -> empty default (primary catalog mode)
                    "headless_backend": "invalid_backend",  # should fall back to auto
                    "user_pronouns": "  She/her\n ",
                    "user_tag": " gata99! ",  # max 4 letters only
                    "report_home_menu": True,
                    "include_prereleases": True,
                    "voice_module_enabled": True,  # obsolete key ignored cleanly
                }
            )
            self.assertEqual(updated.presence_mode, "htpc")
            self.assertEqual(updated.notification_duration_ms, 15000)
            self.assertEqual(updated.discord_client_id, "")
            self.assertFalse(updated.use_custom_client_id)
            self.assertEqual(updated.headless_backend, "auto")
            self.assertEqual(updated.user_pronouns, "She/her")
            self.assertEqual(updated.user_tag, "gata")
            self.assertTrue(updated.report_home_menu)
            self.assertTrue(updated.include_prereleases)

            # Whitespace-only pronouns/tag collapse to empty string (no UI gap)
            empty_profile = mgr.update({"user_pronouns": "   ", "user_tag": "  123 "})
            self.assertEqual(empty_profile.user_pronouns, "")
            self.assertEqual(empty_profile.user_tag, "")

            # Legacy v1 "game_only" migrates cleanly to "app_only"
            legacy = PluginSettings.from_dict({"schema_version": 1, "presence_mode": "game_only"})
            self.assertEqual(legacy.presence_mode, "app_only")
            self.assertEqual(legacy.schema_version, 3)

            # Retired/deleted IDs must clear cleanly instead of being forced
            migrated = mgr.update({"discord_client_id": "1586535849888055419", "use_custom_client_id": True})
            self.assertEqual(migrated.discord_client_id, "")
            self.assertFalse(migrated.use_custom_client_id)

            # Valid custom numeric Discord Application ID persists AND can be cleared cleanly!
            valid_cid = mgr.update({"discord_client_id": "123456789012345678", "use_custom_client_id": True})
            self.assertEqual(valid_cid.discord_client_id, "123456789012345678")
            self.assertTrue(valid_cid.use_custom_client_id)

            cleared = mgr.update({"discord_client_id": "", "use_custom_client_id": False})
            self.assertEqual(cleared.discord_client_id, "")
            self.assertFalse(cleared.use_custom_client_id)

            # Reload from disk
            mgr2 = SettingsManager(tmp)
            reloaded = mgr2.load()
            self.assertEqual(reloaded.presence_mode, "htpc")
            self.assertEqual(reloaded.notification_duration_ms, 15000)

            # Corrupt file on disk -> should back up and restore defaults cleanly
            with open(mgr2.settings_path, "w", encoding="utf-8") as fh:
                fh.write("{broken json")
            recovered = mgr2.load()
            self.assertEqual(recovered.presence_mode, "distro")
            corrupt_backups = [f for f in os.listdir(tmp) if ".corrupt." in f]
            self.assertEqual(len(corrupt_backups), 1)

    def test_auto_start_discord_fresh_migration_and_user_choice_persistence(self) -> None:
        import json

        # Case 1: Fresh install -> auto_start_discord is enabled by default
        with tempfile.TemporaryDirectory() as tmp_fresh:
            mgr_fresh = SettingsManager(tmp_fresh)
            fresh = mgr_fresh.load()
            self.assertEqual(fresh.schema_version, 3)
            self.assertTrue(fresh.auto_start_discord)

        # Case 2: Updating from v1.2.1 (schema_version=1, auto_start_discord=False)
        # -> activates auto_start_discord ONCE and persists schema_version=2
        with tempfile.TemporaryDirectory() as tmp_upgrade:
            settings_path = os.path.join(tmp_upgrade, "settings.json")
            with open(settings_path, "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "schema_version": 1,
                        "auto_start_discord": False,
                        "presence_mode": "steam_deck",
                    },
                    fh,
                )

            mgr_up = SettingsManager(tmp_upgrade)
            migrated = mgr_up.load()
            self.assertEqual(migrated.schema_version, 3)
            self.assertTrue(migrated.auto_start_discord)
            self.assertFalse(migrated.report_home_menu)
            self.assertEqual(migrated.presence_mode, "steam_deck")

            # Verify migrated schema_version=3 was immediately written to disk
            with open(settings_path, "r", encoding="utf-8") as fh:
                disk_data = json.load(fh)
            self.assertEqual(disk_data["schema_version"], 3)
            self.assertTrue(disk_data["auto_start_discord"])

            # Case 3: After migration, disabling auto_start_discord is strictly respected
            # across restarts AND future updates (schema_version >= 2)
            mgr_up.update({"auto_start_discord": False})
            restarted = SettingsManager(tmp_upgrade).load()
            self.assertFalse(restarted.auto_start_discord)
            self.assertEqual(restarted.schema_version, 3)

            # Simulate a future update loading the already-migrated schema v2/v3 config
            future_loaded = PluginSettings.from_dict(
                {"schema_version": 2, "auto_start_discord": False, "report_home_menu": True}
            )
            self.assertFalse(future_loaded.auto_start_discord)
            self.assertFalse(future_loaded.report_home_menu)

            v3_loaded = PluginSettings.from_dict(
                {"schema_version": 3, "auto_start_discord": False, "report_home_menu": True}
            )
            self.assertFalse(v3_loaded.auto_start_discord)
            self.assertTrue(v3_loaded.report_home_menu)


if __name__ == "__main__":
    unittest.main()
