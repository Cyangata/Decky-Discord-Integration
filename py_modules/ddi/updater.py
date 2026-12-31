"""
Hardened GitHub Releases self-updater for Decky Discord Integration.

Security & reliability guarantees:
  - Strictly hardcoded repository (`Cyangata/Decky-Discord-Integration`)
  - Verified TLS 1.2+ via cross-distro CA bundle discovery (works inside Decky's
    PyInstaller runtime on Bazzite, SteamOS, Arch, Fedora, Debian, Ubuntu)
  - Strict HTTPS hostname allowlisting on both initial requests and HTTP redirects
  - Size caps on API JSON (512 KB), compressed ZIP (15 MB), uncompressed ZIP (35 MB),
    and entry count (250 entries)
  - Zip-Slip, symlink, FIFO, device-node, and CRC integrity checks
  - Manifest validation (`plugin.json` name/api_version), semver match, Python AST
    syntax check on `main.py` and `py_modules/ddi/*.py`, and `dist/index.js` check
  - Non-root Decky compatibility: uses atomic temp-file replacement in all user-owned
    directories (`dist/`, `py_modules/`, `assets/`, `docs/`) and safely updates
    user-owned root files (`main.py`, `package.json`, `README.md`, `LICENSE`) even
    when Decky Loader owns the plugin root directory and `plugin.json` as root
  - Never touches `DECKY_PLUGIN_SETTINGS_DIR` or `DECKY_PLUGIN_RUNTIME_DIR`
"""

from __future__ import annotations

import ast
import asyncio
import hashlib
import io
import json
import logging
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import __version__
from .tls import build_verified_ssl_context


PLUGIN_NAME = "Decky Discord Integration"
GITHUB_OWNER = "Cyangata"
GITHUB_REPO = "Decky-Discord-Integration"
GITHUB_LATEST_RELEASE_URL = (
    f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/releases/latest"
)
GITHUB_RELEASES_LIST_URL = (
    f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/releases?per_page=10"
)
GITHUB_DOWNLOAD_PREFIX = (
    f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases/download/"
)

ALLOWED_API_HOSTS = frozenset({"api.github.com"})
ALLOWED_DOWNLOAD_HOSTS = frozenset(
    {
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
        "github-releases.githubusercontent.com",
        "codeload.github.com",
    }
)

MAX_API_RESPONSE_BYTES = 512 * 1024           # 512 KB
MAX_UPDATE_ZIP_BYTES = 15 * 1024 * 1024       # 15 MB compressed
MAX_UPDATE_UNCOMPRESSED_BYTES = 35 * 1024 * 1024  # 35 MB uncompressed
MAX_UPDATE_ZIP_ENTRIES = 250

_RE_SEMVER = re.compile(
    r"^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$"
)
_RE_SEMVER_EMBEDDED = re.compile(
    r"(?<![0-9A-Za-z])v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?![0-9A-Za-z])"
)
_RE_SHA256_HEX = re.compile(r"\b([0-9a-fA-F]{64})\b")
_RE_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def sanitize_update_text(text: Any, max_len: int = 200) -> str:
    if not isinstance(text, str):
        return ""
    return _RE_CONTROL_CHARS.sub(" ", text).strip()[:max_len]


def _parse_prerelease_identifiers(pre: Optional[str]) -> Tuple[Tuple[int, Any], ...]:
    """Encode SemVer 2.0.0 pre-release identifiers so numeric < alphanumeric."""
    if not pre:
        return ()
    parts: List[Tuple[int, Any]] = []
    for token in pre.split("."):
        if token.isdigit():
            parts.append((0, int(token)))
        else:
            parts.append((1, token.lower()))
    return tuple(parts)


def parse_semver_key(
    version: Any,
) -> Optional[Tuple[int, int, int, int, Tuple[Tuple[int, Any], ...]]]:
    """
    Parse full SemVer 2.0.0 comparison key where pre-releases sort strictly below
    their corresponding stable release (e.g. 1.2.1 < 1.3.0-rc.1 < 1.3.0-rc.2 < 1.3.0).
    """
    if not isinstance(version, str):
        return None
    m = _RE_SEMVER.match(version.strip())
    if not m:
        return None
    pre = m.group(4)
    return (
        int(m.group(1)),
        int(m.group(2)),
        int(m.group(3)),
        0 if pre else 1,
        _parse_prerelease_identifiers(pre),
    )


def normalize_semver(text: Any) -> Optional[str]:
    """Normalize a SemVer tag/title into canonical `X.Y.Z` or `X.Y.Z-pre` form."""
    if not isinstance(text, str):
        return None
    s = text.strip()
    m = _RE_SEMVER.match(s) or _RE_SEMVER_EMBEDDED.search(s)
    if not m:
        return None
    base = f"{int(m.group(1))}.{int(m.group(2))}.{int(m.group(3))}"
    pre = m.group(4)
    return f"{base}-{pre}" if pre else base


def parse_semver(version: Any) -> Optional[Tuple[int, int, int]]:
    key = parse_semver_key(version)
    if key is None:
        return None
    return (key[0], key[1], key[2])


def extract_semver(text: Any) -> Optional[Tuple[int, int, int]]:
    """
    Extract a (major, minor, patch) tuple from either a pure SemVer tag ('v1.1.0')
    or a release title/filename ('Decky Discord Integration v1.1.0').
    """
    norm = normalize_semver(text)
    if norm is None:
        return None
    return parse_semver(norm)


def is_newer_version(latest: str, current: str) -> bool:
    v_latest = parse_semver_key(latest)
    v_current = parse_semver_key(current)
    if v_latest is None or v_current is None:
        return False
    return v_latest > v_current


def parse_sha256_text(text: str) -> Optional[str]:
    """Extract a lowercase 64-char SHA-256 hex digest from a `.sha256` checksum file."""
    m = _RE_SHA256_HEX.search(text or "")
    return m.group(1).lower() if m else None


def validate_https_url(url: str, allowed_hosts: Iterable[str]) -> str:
    """Enforce HTTPS, strict hostname allowlist, and no userinfo/control chars."""
    if not isinstance(url, str) or not url or _RE_CONTROL_CHARS.search(url):
        raise ValueError("URL inválida")
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https":
        raise ValueError(f"Esquema no HTTPS bloqueado: {parsed.scheme!r}")
    if parsed.username or parsed.password:
        raise ValueError("URL con credenciales bloqueada")
    host = (parsed.hostname or "").lower()
    allowed_set = {h.lower() for h in allowed_hosts}
    if host not in allowed_set:
        raise ValueError(f"Host no autorizado bloqueado: {host!r}")
    return url


class _AllowlistedRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, allowed_hosts: Iterable[str]) -> None:
        super().__init__()
        self._allowed_hosts = frozenset(h.lower() for h in allowed_hosts)

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        validate_https_url(resolved, self._allowed_hosts)
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def https_get_bytes(
    url: str,
    allowed_hosts: Iterable[str],
    max_bytes: int,
    timeout: float = 20.0,
    accept: str = "application/octet-stream",
) -> bytes:
    """Download bytes over verified TLS 1.2+ with redirect host allowlisting and size caps."""
    validate_https_url(url, allowed_hosts)
    ctx = build_verified_ssl_context()
    opener = urllib.request.build_opener(
        _AllowlistedRedirectHandler(allowed_hosts),
        urllib.request.HTTPSHandler(context=ctx),
    )
    req = urllib.request.Request(
        url,
        headers={
            "Accept": accept,
            "User-Agent": f"Decky-Discord-Integration/{__version__}",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        method="GET",
    )
    with opener.open(req, timeout=timeout) as resp:
        final_url = resp.geturl()
        validate_https_url(final_url, allowed_hosts)
        chunks: List[bytes] = []
        total = 0
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(f"La descarga supera el límite de seguridad ({max_bytes} bytes)")
            chunks.append(chunk)
        return b"".join(chunks)


def validate_and_extract_update_zip(
    zip_bytes: bytes, staging_dir: Path
) -> Tuple[Path, str]:
    """
    Strictly validate an update ZIP archive (Zip-Slip, symlink, zip-bomb, CRC,
    manifest, Python AST, and frontend bundle checks) and extract into `staging_dir`.
    Returns (extracted_plugin_root, new_version).
    """
    if len(zip_bytes) > MAX_UPDATE_ZIP_BYTES:
        raise ValueError("El archivo ZIP supera el tamaño máximo permitido")

    staging_root = staging_dir.resolve()
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        bad = zf.testzip()
        if bad is not None:
            raise ValueError(f"Archivo corrupto dentro del ZIP: {bad}")

        infos = zf.infolist()
        if not infos or len(infos) > MAX_UPDATE_ZIP_ENTRIES:
            raise ValueError("Número de archivos inválido dentro del ZIP")

        top_dirs: set[str] = set()
        total_uncompressed = 0

        for info in infos:
            name = info.filename
            if not name or "\x00" in name or "\\" in name or name.startswith("/"):
                raise ValueError(f"Ruta insegura en el ZIP: {name!r}")

            unix_mode = (info.external_attr >> 16) & 0xFFFF
            if unix_mode != 0:
                if (
                    stat.S_ISLNK(unix_mode)
                    or stat.S_ISCHR(unix_mode)
                    or stat.S_ISBLK(unix_mode)
                    or stat.S_ISFIFO(unix_mode)
                ):
                    raise ValueError(f"Enlace simbólico o archivo especial bloqueado: {name!r}")

            parts = Path(name).parts
            if not parts or any(p in ("", ".", "..") or ":" in p for p in parts):
                raise ValueError(f"Intento de path traversal detectado: {name!r}")

            top_dirs.add(parts[0])
            if len(top_dirs) > 1:
                raise ValueError("El ZIP debe contener una única carpeta raíz del plugin")

            total_uncompressed += max(0, info.file_size)
            if total_uncompressed > MAX_UPDATE_UNCOMPRESSED_BYTES:
                raise ValueError("El contenido descomprimido supera el límite de seguridad")

        top_folder = next(iter(top_dirs))

        for info in infos:
            rel_path = Path(info.filename)
            dest = (staging_root / rel_path).resolve()
            if staging_root not in dest.parents and dest != staging_root:
                raise ValueError(f"Entrada fuera de staging: {info.filename!r}")

            if info.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
                continue

            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, dest.open("wb") as dst:
                remaining = MAX_UPDATE_UNCOMPRESSED_BYTES
                while True:
                    buf = src.read(65536)
                    if not buf:
                        break
                    remaining -= len(buf)
                    if remaining < 0:
                        raise ValueError("El archivo descomprimido excede el límite de seguridad")
                    dst.write(buf)
            os.chmod(dest, 0o644)

    plugin_root = (staging_root / top_folder).resolve()
    required_files = ("plugin.json", "package.json", "main.py", "dist/index.js")
    for rel in required_files:
        fpath = plugin_root / rel
        if not fpath.is_file() or fpath.is_symlink():
            raise ValueError(f"Falta archivo obligatorio en la actualización: {rel}")

    plugin_meta = json.loads((plugin_root / "plugin.json").read_text(encoding="utf-8"))
    if plugin_meta.get("name") != PLUGIN_NAME:
        raise ValueError(f"Nombre de plugin inesperado: {plugin_meta.get('name')!r}")
    if plugin_meta.get("api_version") != 1:
        raise ValueError(f"api_version no soportada: {plugin_meta.get('api_version')!r}")

    pkg_meta = json.loads((plugin_root / "package.json").read_text(encoding="utf-8"))
    new_version = str(pkg_meta.get("version", "")).strip()
    if parse_semver(new_version) is None:
        raise ValueError(f"Versión inválida en package.json: {new_version!r}")

    # Validate syntax of main.py and every py_modules/ddi/*.py before installing
    ast.parse((plugin_root / "main.py").read_text(encoding="utf-8"), filename="main.py")
    ddi_dir = plugin_root / "py_modules" / "ddi"
    if ddi_dir.is_dir():
        for py_file in sorted(ddi_dir.glob("*.py")):
            ast.parse(py_file.read_text(encoding="utf-8"), filename=py_file.name)

    dist_js = (plugin_root / "dist/index.js").read_text(encoding="utf-8")
    if len(dist_js) < 100 or PLUGIN_NAME not in dist_js:
        raise ValueError("Bundle dist/index.js inválido en la actualización")

    return (plugin_root, new_version)


def _write_file_safely(dest_path: Path, data: bytes) -> None:
    """
    Write `data` to `dest_path`:
      1. Prefer atomic temp-file + fsync + os.replace in `dest_path.parent`.
      2. If `dest_path.parent` is owned by root (Decky non-root plugin root dir)
         but `dest_path` itself is user-writable and not a symlink, update in-place
         safely with O_NOFOLLOW + fsync.
    """
    if dest_path.is_symlink():
        raise ValueError(f"Rechazado sobrescribir enlace simbólico: {dest_path}")

    try:
        fd, tmp_name = tempfile.mkstemp(
            dir=str(dest_path.parent), prefix=".update.", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "wb") as fp:
                fp.write(data)
                fp.flush()
                os.fsync(fp.fileno())
            os.chmod(tmp_name, 0o644)
            os.replace(tmp_name, dest_path)
            return
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
    except PermissionError:
        # Fallback for Decky Loader non-root plugins where the top-level plugin
        # folder is root-owned (0755) while files like main.py / package.json are user-owned
        if not dest_path.is_file() or dest_path.is_symlink():
            raise
        flags = os.O_WRONLY | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
        fd2 = os.open(str(dest_path), flags)
        with os.fdopen(fd2, "wb") as fp:
            fp.write(data)
            fp.flush()
            os.fsync(fp.fileno())


NON_RUNTIME_ROOT_DOCS = frozenset({"SECURITY.md", "README.md", "LICENSE", "CHANGELOG.md"})

# Obsolete runtime files removed in newer versions; cleaned up atomically with rollback
OBSOLETE_RUNTIME_FILES = (
    "py_modules/ddi/voice.py",
)


def install_staged_update(
    staged_plugin_dir: Path,
    target_plugin_dir: Path,
    logger: Optional[logging.Logger] = None,
) -> List[str]:
    """
    Transactionally install validated files from `staged_plugin_dir` into
    `target_plugin_dir` with automatic rollback on any write failure.
    Compatible with Decky Loader non-root plugins (where the top-level plugin
    directory and `plugin.json` are root-owned while runtime files/subdirs are
    user-owned). Never touches DECKY_PLUGIN_SETTINGS_DIR or follows symlinks.
    """
    log = logger or logging.getLogger("ddi.updater")
    if (
        not target_plugin_dir.exists()
        or target_plugin_dir.is_symlink()
        or not target_plugin_dir.is_dir()
    ):
        raise ValueError("El directorio destino del plugin no es válido")

    existing_manifest = target_plugin_dir / "plugin.json"
    if not existing_manifest.is_file() or existing_manifest.is_symlink():
        raise ValueError("El directorio destino no contiene un plugin.json válido")
    existing_meta = json.loads(existing_manifest.read_text(encoding="utf-8"))
    if existing_meta.get("name") != PLUGIN_NAME:
        raise ValueError("Se rechazó sobrescribir un directorio de otro plugin")

    target_root = target_plugin_dir.resolve()
    installed_files: List[str] = []
    rollback_originals: List[Tuple[Path, bytes]] = []
    rollback_created: List[Path] = []

    try:
        for src_path in sorted(staged_plugin_dir.rglob("*")):
            rel = src_path.relative_to(staged_plugin_dir)
            dest_path = (target_root / rel).resolve()
            if target_root not in dest_path.parents:
                raise ValueError(f"Rechazado escribir fuera del directorio del plugin: {rel}")

            if src_path.is_dir():
                if dest_path.is_symlink():
                    raise ValueError(f"Rechazado seguir directorio symlink: {dest_path}")
                dest_path.mkdir(parents=True, exist_ok=True)
                try:
                    os.chmod(dest_path, 0o755)
                except PermissionError:
                    pass
                continue

            if dest_path.is_symlink():
                raise ValueError(f"Rechazado sobrescribir symlink: {dest_path}")

            dest_path.parent.mkdir(parents=True, exist_ok=True)
            data = src_path.read_bytes()
            existed_before = dest_path.is_file()
            prev_bytes = dest_path.read_bytes() if existed_before else None

            try:
                _write_file_safely(dest_path, data)
                if existed_before and prev_bytes is not None:
                    rollback_originals.append((dest_path, prev_bytes))
                else:
                    rollback_created.append(dest_path)
                installed_files.append(rel.as_posix())
            except PermissionError:
                rel_posix = rel.as_posix()
                # Decky Loader installs plugin.json and the top-level plugin folder owned
                # by root for non-root plugins; Decky reads the version from package.json.
                if rel_posix == "plugin.json":
                    new_meta = json.loads(data.decode("utf-8"))
                    if (
                        new_meta.get("name") == existing_meta.get("name")
                        and new_meta.get("api_version") == existing_meta.get("api_version")
                        and new_meta.get("flags") == existing_meta.get("flags")
                    ):
                        log.info(
                            "plugin.json is root-owned with unchanged manifest; skipped cleanly"
                        )
                        continue
                    raise PermissionError(
                        "Esta actualización cambia permisos en plugin.json; instálala desde el ZIP en Decky."
                    )
                # Non-runtime root documentation files (e.g. newly added SECURITY.md)
                # cannot be created inside a root-owned top-level plugin folder; skip cleanly.
                if (
                    dest_path.parent == target_root
                    and rel_posix in NON_RUNTIME_ROOT_DOCS
                ):
                    log.info(
                        "Skipping root-level doc %s inside root-owned plugin directory",
                        rel_posix,
                    )
                    continue
                raise

        # Remove obsolete runtime files from older releases if not present in the new staging tree
        for rel_obs in OBSOLETE_RUNTIME_FILES:
            if (staged_plugin_dir / rel_obs).exists():
                continue
            obs_path = (target_root / rel_obs).resolve()
            if target_root not in obs_path.parents:
                continue
            if obs_path.is_file() and not obs_path.is_symlink():
                try:
                    obs_bytes = obs_path.read_bytes()
                    obs_path.unlink()
                    rollback_originals.append((obs_path, obs_bytes))
                    log.info("Removed obsolete runtime file %s", rel_obs)
                except OSError as exc:
                    log.debug("Could not remove obsolete file %s: %s", rel_obs, exc)
    except Exception:
        # Atomic rollback: restore previous files and clean up newly created files
        for created_path in reversed(rollback_created):
            try:
                if created_path.is_file() and not created_path.is_symlink():
                    created_path.unlink()
            except OSError:
                pass
        for orig_path, orig_bytes in reversed(rollback_originals):
            try:
                _write_file_safely(orig_path, orig_bytes)
            except Exception:
                pass
        raise

    return installed_files


class PluginUpdater:
    """Async controller for checking and installing official GitHub Releases."""

    def __init__(
        self,
        plugin_dir: Path,
        current_version: str = __version__,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self._plugin_dir = plugin_dir
        self._loaded_version = current_version
        self._current_version = current_version
        self.logger = logger or logging.getLogger("ddi.updater")
        self._lock = asyncio.Lock()
        self._latest_cache: Optional[Dict[str, Any]] = None

    def _effective_installed_version(self) -> Tuple[str, bool]:
        """
        Return `(effective_version, pending_reload)` by comparing the in-memory
        loaded backend version against `package.json` on disk. Prevents infinite
        re-download loops when an update was installed on disk and Steam UI
        restarted without reloading Decky Loader's Python process.
        """
        best = self._current_version
        pkg_path = self._plugin_dir / "package.json"
        if pkg_path.is_file() and not pkg_path.is_symlink():
            try:
                disk_ver = str(
                    json.loads(pkg_path.read_text(encoding="utf-8")).get("version", "")
                ).strip()
                if parse_semver_key(disk_ver) is not None and is_newer_version(disk_ver, best):
                    best = disk_ver
            except Exception:
                pass
        pending_reload = is_newer_version(best, self._loaded_version)
        return (best, pending_reload)

    def _parse_release_entry(self, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if not isinstance(data, dict) or data.get("draft"):
            return None

        tag = sanitize_update_text(str(data.get("tag_name", "")), 64)
        release_name = sanitize_update_text(str(data.get("name") or tag), 128)
        assets = data.get("assets") or []
        download_url = ""
        asset_name = ""
        asset_size = 0
        sha256_url = ""
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = str(asset.get("name", ""))
            url = str(asset.get("browser_download_url", ""))
            if not url.startswith(GITHUB_DOWNLOAD_PREFIX):
                continue
            if not download_url and name.lower().endswith(".zip"):
                validate_https_url(url, ALLOWED_DOWNLOAD_HOSTS)
                download_url = url
                asset_name = sanitize_update_text(name, 128)
                asset_size = int(asset.get("size") or 0)
            elif not sha256_url and name.lower().endswith(".sha256"):
                validate_https_url(url, ALLOWED_DOWNLOAD_HOSTS)
                sha256_url = url

        normalized_ver = (
            normalize_semver(tag)
            or normalize_semver(release_name)
            or normalize_semver(asset_name)
        )
        if normalized_ver is None or not download_url:
            return None

        effective_version, pending_reload = self._effective_installed_version()
        return {
            "ok": True,
            "current_version": effective_version,
            "loaded_version": self._loaded_version,
            "pending_reload": pending_reload,
            "latest_version": normalized_ver,
            "tag_name": tag,
            "release_name": release_name,
            "prerelease": bool(data.get("prerelease")),
            "release_url": f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases/tag/{tag}",
            "download_url": download_url,
            "sha256_url": sha256_url or None,
            "asset_name": asset_name,
            "asset_size": asset_size,
            "update_available": is_newer_version(normalized_ver, effective_version),
            "error": None,
        }

    def _fetch_latest_release_sync(self, include_prereleases: bool = False) -> Dict[str, Any]:
        if not include_prereleases:
            raw_bytes = https_get_bytes(
                GITHUB_LATEST_RELEASE_URL,
                allowed_hosts=ALLOWED_API_HOSTS,
                max_bytes=MAX_API_RESPONSE_BYTES,
                timeout=15.0,
                accept="application/vnd.github+json",
            )
            data = json.loads(raw_bytes.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("Respuesta inesperada de la API de GitHub")
            if data.get("draft") or data.get("prerelease"):
                raise ValueError("El último release en GitHub no es estable")
            parsed = self._parse_release_entry(data)
            if parsed is None:
                raise ValueError(
                    "No se encontró un release con versión SemVer y archivo .zip válido en GitHub"
                )
            return parsed

        # Pre-release channel enabled: pick the highest SemVer non-draft release
        raw_bytes = https_get_bytes(
            GITHUB_RELEASES_LIST_URL,
            allowed_hosts=ALLOWED_API_HOSTS,
            max_bytes=MAX_API_RESPONSE_BYTES,
            timeout=15.0,
            accept="application/vnd.github+json",
        )
        items = json.loads(raw_bytes.decode("utf-8"))
        if not isinstance(items, list):
            raise ValueError("Respuesta inesperada de la API de GitHub")

        candidates: List[Dict[str, Any]] = []
        for entry in items:
            parsed = self._parse_release_entry(entry)
            if parsed is not None:
                candidates.append(parsed)
        if not candidates:
            raise ValueError("No se encontraron releases instalables en GitHub")

        candidates.sort(
            key=lambda item: parse_semver_key(item["latest_version"]) or (0, 0, 0, 0, ()),
            reverse=True,
        )
        return candidates[0]

    async def check_for_updates(self, include_prereleases: bool = False) -> Dict[str, Any]:
        try:
            info = await asyncio.to_thread(
                self._fetch_latest_release_sync, bool(include_prereleases)
            )
            self._latest_cache = info
            return dict(info)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                err = "Aún no hay ningún Release publicado en GitHub."
            else:
                err = f"Error HTTP {exc.code} de la API de GitHub"
        except urllib.error.URLError as exc:
            err = f"Error de red: {sanitize_update_text(str(exc.reason), 120)}"
        except Exception as exc:
            err = sanitize_update_text(str(exc), 160)

        self.logger.warning("Update check failed: %s", err)
        return {
            "ok": False,
            "current_version": self._current_version,
            "latest_version": None,
            "tag_name": None,
            "release_name": None,
            "prerelease": False,
            "release_url": f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases",
            "download_url": None,
            "sha256_url": None,
            "asset_name": None,
            "asset_size": 0,
            "update_available": False,
            "error": err,
        }

    def _download_and_install_sync(
        self,
        download_url: str,
        expected_version: str,
        sha256_url: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not download_url.startswith(GITHUB_DOWNLOAD_PREFIX):
            raise ValueError("La URL de descarga no corresponde al repositorio oficial")
        validate_https_url(download_url, ALLOWED_DOWNLOAD_HOSTS)

        # Mandatory SHA-256 verification: refuse to install if the release has no .sha256 asset
        if not sha256_url or not sha256_url.startswith(GITHUB_DOWNLOAD_PREFIX):
            raise ValueError(
                "El release no incluye un archivo de verificación .sha256; actualización cancelada por seguridad."
            )
        validate_https_url(sha256_url, ALLOWED_DOWNLOAD_HOSTS)

        sha_bytes = https_get_bytes(
            sha256_url,
            allowed_hosts=ALLOWED_DOWNLOAD_HOSTS,
            max_bytes=4096,
            timeout=15.0,
            accept="text/plain",
        )
        expected_sha = parse_sha256_text(sha_bytes.decode("utf-8", errors="ignore"))
        if not expected_sha:
            raise ValueError(
                "El archivo .sha256 del release no contiene una huella SHA-256 válida; actualización cancelada."
            )

        zip_bytes = https_get_bytes(
            download_url,
            allowed_hosts=ALLOWED_DOWNLOAD_HOSTS,
            max_bytes=MAX_UPDATE_ZIP_BYTES,
            timeout=30.0,
            accept="application/octet-stream",
        )

        actual_sha = hashlib.sha256(zip_bytes).hexdigest().lower()
        if actual_sha != expected_sha:
            raise ValueError(
                "Error de integridad: la huella SHA-256 del ZIP no coincide con el archivo .sha256 del release."
            )

        staging_base = Path(tempfile.mkdtemp(prefix="ddi-update-"))
        try:
            os.chmod(staging_base, 0o700)
            staged_root, archive_version = validate_and_extract_update_zip(
                zip_bytes, staging_base
            )
            if parse_semver_key(archive_version) != parse_semver_key(expected_version):
                raise ValueError(
                    f"La versión del ZIP ({archive_version}) no coincide con el release ({expected_version})"
                )
            installed_files = install_staged_update(
                staged_root, self._plugin_dir, logger=self.logger
            )
            return {
                "ok": True,
                "installed_version": archive_version,
                "files_updated": len(installed_files),
                "reload_required": True,
                "error": None,
            }
        finally:
            shutil.rmtree(staging_base, ignore_errors=True)

    async def install_latest_update(
        self, include_prereleases: bool = False, force: bool = False
    ) -> Dict[str, Any]:
        async with self._lock:
            info = await self.check_for_updates(include_prereleases=include_prereleases)
            if not info.get("ok"):
                return {
                    "ok": False,
                    "installed_version": None,
                    "files_updated": 0,
                    "reload_required": False,
                    "error": info.get("error") or "No se pudo comprobar actualizaciones",
                }
            if not force and not info.get("update_available"):
                effective_ver, pending_reload = self._effective_installed_version()
                return {
                    "ok": True,
                    "installed_version": effective_ver,
                    "files_updated": 0,
                    "reload_required": pending_reload,
                    "already_up_to_date": True,
                    "error": None,
                }
            download_url = str(info.get("download_url") or "")
            expected_version = str(info.get("latest_version") or "")
            sha256_url = info.get("sha256_url")
            try:
                result = await asyncio.to_thread(
                    self._download_and_install_sync,
                    download_url,
                    expected_version,
                    sha256_url,
                )
                if result.get("ok") and result.get("installed_version"):
                    self._current_version = str(result["installed_version"])
                self.logger.info(
                    "Installed Decky Discord Integration v%s (%d files updated)",
                    result["installed_version"],
                    result["files_updated"],
                )
                return result
            except Exception as exc:
                err = sanitize_update_text(str(exc), 200)
                self.logger.error("Self-update failed: %s", err)
                return {
                    "ok": False,
                    "installed_version": None,
                    "files_updated": 0,
                    "reload_required": False,
                    "error": err,
                }
