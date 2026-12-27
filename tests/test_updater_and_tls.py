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
    extract_semver,
    install_staged_update,
    is_newer_version,
    parse_semver,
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
        self.assertIsNone(parse_semver("latest"))
        self.assertEqual(extract_semver("Decky Discord Integration v1.0.0"), (1, 0, 0))
        self.assertEqual(extract_semver("Decky-Discord-Integration-1.1.0.zip"), (1, 1, 0))
        self.assertIsNone(extract_semver("Linux"))
        self.assertTrue(is_newer_version("v1.0.1", "1.0.0"))
        self.assertTrue(is_newer_version("1.1.0", "1.0.9"))
        self.assertFalse(is_newer_version("1.0.0", "1.0.0"))
        self.assertFalse(is_newer_version("0.9.9", "1.0.0"))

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

            # Simulate Decky non-root layout where plugin.json is read-only
            os.chmod(target / "plugin.json", 0o444)

            try:
                zip_bytes = _make_valid_update_zip(
                    version="1.0.1", main_py="UPDATED = True\n"
                )
                staged_root, new_ver = validate_and_extract_update_zip(
                    zip_bytes, tmp_path / "staging"
                )
                self.assertEqual(new_ver, "1.0.1")

                installed = install_staged_update(staged_root, target)
                self.assertIn("main.py", installed)
                self.assertIn("dist/index.js", installed)
                self.assertEqual((target / "main.py").read_text(encoding="utf-8"), "UPDATED = True\n")
                pkg = json.loads((target / "package.json").read_text(encoding="utf-8"))
                self.assertEqual(pkg["version"], "1.0.1")
            finally:
                os.chmod(target / "plugin.json", 0o644)


if __name__ == "__main__":
    unittest.main()
