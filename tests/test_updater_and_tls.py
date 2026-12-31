"""Tests for cross-distro verified TLS and hardened GitHub Releases self-updater."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import ssl
import stat
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "py_modules"))

from ddi.tls import build_verified_ssl_context, find_ca_bundle
from ddi.updater import (
    ALLOWED_API_HOSTS,
    ALLOWED_DOWNLOAD_HOSTS,
    PLUGIN_NAME,
    PluginUpdater,
    extract_semver,
    install_staged_update,
    is_newer_version,
    normalize_semver,
    parse_semver,
    parse_sha256_text,
    validate_and_extract_update_zip,
    validate_https_url,
)


def _make_valid_update_zip(
    version: str = "1.0.1",
    plugin_name: str = PLUGIN_NAME,
    main_py: str = "class Plugin:\n    pass\n",
    extra_entries: list[tuple[str, bytes, int]] | None = None,
) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        prefix = "decky-discord-integration"
        zf.writestr(
            f"{prefix}/plugin.json",
            json.dumps({"name": plugin_name, "api_version": 1, "flags": []}),
        )
        zf.writestr(
            f"{prefix}/package.json",
            json.dumps({"name": "decky-discord-integration", "version": version}),
        )
        zf.writestr(f"{prefix}/main.py", main_py)
        zf.writestr(
            f"{prefix}/py_modules/ddi/__init__.py",
            f'__version__ = "{version}"\n',
        )
        zf.writestr(
            f"{prefix}/dist/index.js",
            f'console.log("{PLUGIN_NAME} v{version}");' + (" " * 120),
        )
        for path, content, mode in extra_entries or []:
            zi = zipfile.ZipInfo(path)
            zi.external_attr = (mode & 0xFFFF) << 16
            zf.writestr(zi, content)
    return buf.getvalue()


class TestTLSAndUpdater(unittest.TestCase):
    def test_verified_ssl_context_discovers_system_ca_bundle(self) -> None:
        ca = find_ca_bundle(force_refresh=True)
        self.assertIsNotNone(ca)
        assert ca is not None
        self.assertTrue(os.path.isfile(ca))
        ctx = build_verified_ssl_context()
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(ctx.check_hostname)
        if hasattr(ssl, "TLSVersion"):
            self.assertGreaterEqual(ctx.minimum_version, ssl.TLSVersion.TLSv1_2)

    def test_semver_and_url_allowlist_validation(self) -> None:
        self.assertEqual(parse_semver("v1.2.3"), (1, 2, 3))
        self.assertEqual(parse_semver("1.0.0"), (1, 0, 0))
        self.assertEqual(normalize_semver("v1.3.0-rc.1"), "1.3.0-rc.1")
        self.assertIsNone(parse_semver("latest"))
        self.assertEqual(extract_semver("Decky Discord Integration v1.0.0"), (1, 0, 0))
        self.assertEqual(extract_semver("Decky-Discord-Integration-1.1.0.zip"), (1, 1, 0))
        self.assertIsNone(extract_semver("Linux"))
        self.assertTrue(is_newer_version("v1.0.1", "1.0.0"))
        self.assertTrue(is_newer_version("1.1.0", "1.0.9"))
        self.assertTrue(is_newer_version("1.3.0-rc.1", "1.2.1"))
        self.assertTrue(is_newer_version("1.3.0-rc.2", "1.3.0-rc.1"))
        self.assertTrue(is_newer_version("1.3.0", "1.3.0-rc.1"))
        self.assertFalse(is_newer_version("1.3.0-rc.1", "1.3.0"))
        self.assertFalse(is_newer_version("1.3.0-rc.1", "1.3.0-rc.1"))
        self.assertFalse(is_newer_version("1.0.0", "1.0.0"))
        self.assertFalse(is_newer_version("0.9.9", "1.0.0"))

        digest = "a" * 64
        self.assertEqual(parse_sha256_text(f"{digest}  Decky Discord Integration.zip\n"), digest)
        self.assertIsNone(parse_sha256_text("not a checksum"))

        self.assertEqual(
            validate_https_url(
                "https://api.github.com/repos/Cyangata/Decky-Discord-Integration/releases/latest",
                ALLOWED_API_HOSTS,
            ),
            "https://api.github.com/repos/Cyangata/Decky-Discord-Integration/releases/latest",
        )
        with self.assertRaises(ValueError):
            validate_https_url("http://api.github.com/foo", ALLOWED_API_HOSTS)
        with self.assertRaises(ValueError):
            validate_https_url("https://evil.example.com/release.zip", ALLOWED_DOWNLOAD_HOSTS)
        with self.assertRaises(ValueError):
            validate_https_url("https://user:pass@github.com/file.zip", ALLOWED_DOWNLOAD_HOSTS)

    def test_zip_security_blocks_traversal_symlinks_wrong_plugin_and_bad_ast(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            staging = Path(tmp)

            # Zip-Slip traversal
            bad_zip = _make_valid_update_zip(
                extra_entries=[("decky-discord-integration/../../pwn.txt", b"x", 0o100644)]
            )
            with self.assertRaises(ValueError):
                validate_and_extract_update_zip(bad_zip, staging / "s1")

            # Symlink inside ZIP
            sym_zip = _make_valid_update_zip(
                extra_entries=[
                    ("decky-discord-integration/evil_link", b"/etc/passwd", stat.S_IFLNK | 0o777)
                ]
            )
            with self.assertRaises(ValueError):
                validate_and_extract_update_zip(sym_zip, staging / "s2")

            # Wrong plugin name
            wrong_name_zip = _make_valid_update_zip(plugin_name="Other Plugin")
            with self.assertRaises(ValueError):
                validate_and_extract_update_zip(wrong_name_zip, staging / "s3")

            # Broken Python syntax in main.py
            bad_ast_zip = _make_valid_update_zip(main_py="def broken(:\n  pass\n")
            with self.assertRaises(SyntaxError):
                validate_and_extract_update_zip(bad_ast_zip, staging / "s4")

    def test_valid_update_installs_cleanly_including_readonly_plugin_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            target = tmp_path / "decky-discord-integration"
            (target / "dist").mkdir(parents=True)
            (target / "py_modules" / "ddi").mkdir(parents=True)
            (target / "plugin.json").write_text(
                json.dumps({"name": PLUGIN_NAME, "api_version": 1, "flags": []}),
                encoding="utf-8",
            )
            (target / "package.json").write_text(
                json.dumps({"name": "decky-discord-integration", "version": "1.0.0"}),
                encoding="utf-8",
            )
            (target / "main.py").write_text("OLD = True\n", encoding="utf-8")
            (target / "dist" / "index.js").write_text("old", encoding="utf-8")

            # Simulate Decky non-root layout where plugin.json AND top-level plugin
            # directory are root-owned/read-only (0555) while runtime files are user-writable
            os.chmod(target / "plugin.json", 0o444)
            os.chmod(target, 0o555)

            try:
                zip_bytes = _make_valid_update_zip(
                    version="1.2.1",
                    main_py="UPDATED = True\n",
                    extra_entries=[
                        ("decky-discord-integration/SECURITY.md", b"# Security\n", 0o100644)
                    ],
                )
                staged_root, new_ver = validate_and_extract_update_zip(
                    zip_bytes, tmp_path / "staging"
                )
                self.assertEqual(new_ver, "1.2.1")

                installed = install_staged_update(staged_root, target)
                self.assertIn("main.py", installed)
                self.assertIn("dist/index.js", installed)
                self.assertEqual((target / "main.py").read_text(encoding="utf-8"), "UPDATED = True\n")
                pkg = json.loads((target / "package.json").read_text(encoding="utf-8"))
                self.assertEqual(pkg["version"], "1.2.1")
            finally:
                os.chmod(target, 0o755)
                os.chmod(target / "plugin.json", 0o644)

    def test_atomic_rollback_restores_previous_files_on_mid_update_failure(self) -> None:
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            target = tmp_path / "decky-discord-integration"
            (target / "dist").mkdir(parents=True)
            (target / "py_modules" / "ddi").mkdir(parents=True)
            (target / "plugin.json").write_text(
                json.dumps({"name": PLUGIN_NAME, "api_version": 1, "flags": []}),
                encoding="utf-8",
            )
            (target / "package.json").write_text(
                json.dumps({"name": "decky-discord-integration", "version": "1.2.0"}),
                encoding="utf-8",
            )
            (target / "main.py").write_text("ORIGINAL_MAIN = True\n", encoding="utf-8")
            (target / "dist" / "index.js").write_text("ORIGINAL_JS", encoding="utf-8")

            zip_bytes = _make_valid_update_zip(version="1.2.1", main_py="NEW_MAIN = True\n")
            staged_root, _ = validate_and_extract_update_zip(zip_bytes, tmp_path / "staging")

            from ddi import updater as upd_mod
            real_write = upd_mod._write_file_safely
            calls = {"count": 0}

            def _failing_write(dest: Path, data: bytes) -> None:
                calls["count"] += 1
                if dest.name == "main.py":
                    raise OSError("Simulated disk full mid-update")
                real_write(dest, data)

            with patch.object(upd_mod, "_write_file_safely", side_effect=_failing_write):
                with self.assertRaises(OSError):
                    install_staged_update(staged_root, target)

            # Verify earlier overwritten dist/index.js was atomically rolled back!
            self.assertEqual((target / "dist" / "index.js").read_text(encoding="utf-8"), "ORIGINAL_JS")
            self.assertEqual((target / "main.py").read_text(encoding="utf-8"), "ORIGINAL_MAIN = True\n")

    def test_prerelease_channel_and_sha256_verification(self) -> None:
        import hashlib
        from unittest.mock import patch
        from ddi import updater as upd_mod

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            target = tmp_path / "decky-discord-integration"
            (target / "dist").mkdir(parents=True)
            (target / "py_modules" / "ddi").mkdir(parents=True)
            (target / "plugin.json").write_text(
                json.dumps({"name": PLUGIN_NAME, "api_version": 1, "flags": []}),
                encoding="utf-8",
            )
            (target / "package.json").write_text(
                json.dumps({"name": "decky-discord-integration", "version": "1.2.1"}),
                encoding="utf-8",
            )
            (target / "main.py").write_text("OLD = True\n", encoding="utf-8")
            (target / "dist" / "index.js").write_text("old", encoding="utf-8")

            rc_zip = _make_valid_update_zip(version="1.3.0-rc.1", main_py="RC1 = True\n")
            good_sha = hashlib.sha256(rc_zip).hexdigest()
            dl_url = "https://github.com/Cyangata/Decky-Discord-Integration/releases/download/v1.3.0-rc.1/Decky.Discord.Integration.zip"
            sha_url = dl_url + ".sha256"

            releases_payload = json.dumps([
                {
                    "tag_name": "v1.3.0-rc.1",
                    "name": "Decky Discord Integration v1.3.0-rc.1",
                    "draft": False,
                    "prerelease": True,
                    "assets": [
                        {"name": "Decky.Discord.Integration.zip", "browser_download_url": dl_url, "size": len(rc_zip)},
                        {"name": "Decky.Discord.Integration.zip.sha256", "browser_download_url": sha_url, "size": 96},
                    ],
                },
                {
                    "tag_name": "v1.2.1",
                    "name": "Decky Discord Integration v1.2.1",
                    "draft": False,
                    "prerelease": False,
                    "assets": [
                        {"name": "Decky.Discord.Integration.zip", "browser_download_url": "https://github.com/Cyangata/Decky-Discord-Integration/releases/download/v1.2.1/Decky.Discord.Integration.zip", "size": 100},
                    ],
                },
            ]).encode("utf-8")

            updater = PluginUpdater(plugin_dir=target, current_version="1.2.1")
            with patch.object(upd_mod, "https_get_bytes", return_value=releases_payload):
                info = updater._fetch_latest_release_sync(include_prereleases=True)
            self.assertTrue(info["ok"])
            self.assertTrue(info["prerelease"])
            self.assertEqual(info["latest_version"], "1.3.0-rc.1")
            self.assertTrue(info["update_available"])
            self.assertEqual(info["sha256_url"], sha_url)

            # Matching SHA-256 succeeds
            def _fake_get_good(url: str, **_kw) -> bytes:
                if url == sha_url:
                    return f"{good_sha}  Decky.Discord.Integration.zip\n".encode("utf-8")
                return rc_zip

            with patch.object(upd_mod, "https_get_bytes", side_effect=_fake_get_good):
                res = updater._download_and_install_sync(dl_url, "1.3.0-rc.1", sha256_url=sha_url)
            self.assertTrue(res["ok"])
            self.assertEqual(res["installed_version"], "1.3.0-rc.1")

            # Tampered SHA-256 is rejected before extracting
            def _fake_get_bad(url: str, **_kw) -> bytes:
                if url == sha_url:
                    return ("0" * 64 + "  Decky.Discord.Integration.zip\n").encode("utf-8")
                return rc_zip

            with patch.object(upd_mod, "https_get_bytes", side_effect=_fake_get_bad):
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    updater._download_and_install_sync(dl_url, "1.3.0-rc.1", sha256_url=sha_url)

            # Missing .sha256 asset is strictly rejected (mandatory verification)
            with self.assertRaisesRegex(ValueError, r"\.sha256"):
                updater._download_and_install_sync(dl_url, "1.3.0-rc.1", sha256_url=None)

            # Malformed .sha256 content is strictly rejected
            def _fake_get_invalid_sha(url: str, **_kw) -> bytes:
                if url == sha_url:
                    return b"not-a-valid-sha256-checksum\n"
                return rc_zip

            with patch.object(upd_mod, "https_get_bytes", side_effect=_fake_get_invalid_sha):
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    updater._download_and_install_sync(dl_url, "1.3.0-rc.1", sha256_url=sha_url)


class TestFlatpakInstaller(unittest.IsolatedAsyncioTestCase):
    def test_progress_and_corruption_parsers(self) -> None:
        from ddi.flatpak_installer import output_indicates_corruption, parse_flatpak_progress

        self.assertEqual(parse_flatpak_progress("Downloading... 42%"), 42)
        self.assertEqual(parse_flatpak_progress("10% ... 85%"), 85)
        self.assertIsNone(parse_flatpak_progress("Resolving dependencies"))
        self.assertTrue(output_indicates_corruption("error: Corrupted object checksum mismatch"))
        self.assertFalse(output_indicates_corruption("Network unreachable"))

    async def test_resilient_installer_repairs_corruption_and_retries_until_success(self) -> None:
        from ddi.flatpak_installer import FlatpakDiscordInstaller

        state = {"installed": False, "attempts": 0, "repaired": False}

        async def _is_installed() -> bool:
            return state["installed"]

        installer = FlatpakDiscordInstaller(
            is_installed_fn=_is_installed,
            which_fn=lambda name: f"/usr/bin/{name}",
        )

        async def _fake_simple(*cmd: str, **_kw):
            if "repair" in cmd:
                state["repaired"] = True
            return (0, "ok")

        async def _fake_install_once(*_a, **_kw):
            state["attempts"] += 1
            if state["attempts"] == 1:
                return (1, "error: checksum mismatch corrupted ostree object")
            state["installed"] = True
            return (0, "100% Installation complete.")

        installer._run_simple = _fake_simple  # type: ignore
        installer._run_install_once = _fake_install_once  # type: ignore

        from unittest.mock import patch
        with patch("asyncio.sleep", return_value=None):
            res = await installer.start(max_attempts=3)
            self.assertTrue(res["ok"])
            assert installer._task is not None
            await installer._task

        self.assertTrue(state["repaired"])
        self.assertEqual(state["attempts"], 2)
        self.assertEqual(installer.get_status()["state"], "installed")
        self.assertEqual(installer.get_status()["progress"], 100)
        self.assertTrue(installer.get_status()["needs_first_login"])

    async def test_installer_detects_low_disk_space_and_missing_flatpak(self) -> None:
        from ddi.flatpak_installer import FlatpakDiscordInstaller

        async def _not_installed() -> bool:
            return False

        # Missing flatpak -> flathub_missing state with clear Desktop Mode guidance
        inst_no_fp = FlatpakDiscordInstaller(
            is_installed_fn=_not_installed,
            which_fn=lambda _name: None,
        )
        res_no_fp = await inst_no_fp.start()
        self.assertFalse(res_no_fp["ok"])
        self.assertEqual(inst_no_fp.get_status()["state"], "flathub_missing")

        # Insufficient disk space -> clear error before downloading
        inst_low_disk = FlatpakDiscordInstaller(
            is_installed_fn=_not_installed,
            which_fn=lambda name: f"/usr/bin/{name}",
            disk_space_fn=lambda: (False, 120 * 1024 * 1024),
        )
        res_low = await inst_low_disk.start()
        self.assertFalse(res_low["ok"])
        self.assertEqual(inst_low_disk.get_status()["state"], "error")
        self.assertIn("600 MB", res_low["error"])

    def test_install_staged_update_cleans_obsolete_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "installed"
            staging = root / "staging"
            (target / "py_modules" / "ddi").mkdir(parents=True)
            (target / "plugin.json").write_text(
                json.dumps({"name": "Decky Discord Integration", "api_version": 1, "flags": []}),
                encoding="utf-8",
            )
            obsolete = target / "py_modules" / "ddi" / "voice.py"
            obsolete.write_text("# legacy obsolete file\n", encoding="utf-8")

            zip_bytes = _make_valid_update_zip(version="1.3.0-rc.1")
            staged_root, ver = validate_and_extract_update_zip(zip_bytes, staging)
            self.assertEqual(ver, "1.3.0-rc.1")
            install_staged_update(staged_root, target)
            self.assertFalse(obsolete.exists())

    def test_updater_reads_disk_version_and_avoids_redownload_loop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plugin_dir = Path(tmp)
            # Loaded backend in memory is 1.3.1, but 1.3.3 is already installed on disk
            (plugin_dir / "package.json").write_text(
                json.dumps({"name": "decky-discord-integration", "version": "1.3.3"}),
                encoding="utf-8",
            )
            updater = PluginUpdater(plugin_dir=plugin_dir, current_version="1.3.1")
            parsed = updater._parse_release_entry(
                {
                    "tag_name": "v1.3.3",
                    "name": "Decky Discord Integration v1.3.3",
                    "draft": False,
                    "prerelease": False,
                    "assets": [
                        {
                            "name": "Decky.Discord.Integration.zip",
                            "browser_download_url": "https://github.com/Cyangata/Decky-Discord-Integration/releases/download/v1.3.3/Decky.Discord.Integration.zip",
                            "size": 1024,
                        },
                        {
                            "name": "Decky.Discord.Integration.zip.sha256",
                            "browser_download_url": "https://github.com/Cyangata/Decky-Discord-Integration/releases/download/v1.3.3/Decky.Discord.Integration.zip.sha256",
                            "size": 96,
                        },
                    ],
                }
            )
            assert parsed is not None
            self.assertFalse(parsed["update_available"])
            self.assertTrue(parsed["pending_reload"])
            self.assertEqual(parsed["current_version"], "1.3.3")
            self.assertEqual(parsed["loaded_version"], "1.3.1")


if __name__ == "__main__":
    unittest.main()
