"""
Resilient, non-root Flatpak Discord auto-installer for SteamOS, Bazzite, CachyOS,
and any Linux distribution with Flathub.

Features:
  - Installs `com.discordapp.Discord` in `--user` scope from Flathub (zero root required).
  - Verifies free disk space (>= 600 MiB) before downloading.
  - Detects missing `flatpak` or missing Flathub remote and guides the user to
    install Discord from Flathub in Desktop Mode when Flathub is unavailable.
  - Persists an install-in-progress marker in `runtime_dir` so power cuts or
    reboots are detected on next boot and automatically resumed/repaired.
  - Exploits OSTree's native object-level resume on slow/unstable networks and
    runs `flatpak repair --user` automatically if corruption is detected.
  - Streams live progress (%) without blocking the UI and prompts the user to
    sign in to Discord in Desktop Mode upon first-time installation.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import time
from typing import Any, Awaitable, Callable, Dict, Optional

FLATHUB_REPO_URL = "https://dl.flathub.org/repo/flathub.flatpakrepo"
DISCORD_FLATPAK_ID = "com.discordapp.Discord"
MIN_FREE_DISK_BYTES = 600 * 1024 * 1024  # 600 MiB safety floor

CORRUPTION_TOKENS = (
    "corrupt",
    "checksum",
    "invalid",
    "mismatch",
    "truncated",
    "fsck",
    "bad object",
    "gpg",
    "broken",
    "unexpected eof",
)

_RE_PERCENT = re.compile(r"\b(100|[1-9]?\d)%")


def output_indicates_corruption(text: str) -> bool:
    low = (text or "").lower()
    return any(tok in low for tok in CORRUPTION_TOKENS)


def parse_flatpak_progress(chunk: str) -> Optional[int]:
    matches = _RE_PERCENT.findall(chunk or "")
    if not matches:
        return None
    try:
        val = int(matches[-1])
        return max(0, min(100, val))
    except ValueError:
        return None


def _clean_flatpak_env() -> Dict[str, str]:
    """Strip PyInstaller's LD_LIBRARY_PATH so host `flatpak` uses system libraries."""
    env = dict(os.environ)
    orig_ld = env.pop("LD_LIBRARY_PATH_ORIG", None)
    if orig_ld:
        env["LD_LIBRARY_PATH"] = orig_ld
    else:
        env.pop("LD_LIBRARY_PATH", None)
    path_val = env.get("PATH", "")
    for required_dir in ("/usr/local/bin", "/usr/bin", "/bin"):
        if required_dir not in path_val.split(":"):
            path_val = f"{path_val}:{required_dir}" if path_val else required_dir
    env["PATH"] = path_val
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    return env


def check_free_disk_space(
    target_dir: Optional[str] = None,
    min_bytes: int = MIN_FREE_DISK_BYTES,
) -> tuple[bool, int]:
    """Return (has_enough_space, free_bytes) for the user's Flatpak storage partition."""
    check_path = target_dir or os.path.join(os.path.expanduser("~"), ".local", "share")
    while check_path and not os.path.exists(check_path):
        parent = os.path.dirname(check_path)
        if parent == check_path:
            break
        check_path = parent
    try:
        usage = shutil.disk_usage(check_path or "/")
        return (usage.free >= min_bytes, int(usage.free))
    except OSError:
        return (True, min_bytes)


class FlatpakDiscordInstaller:
    """Background resilient installer for Flatpak Discord with resume, disk check & repair."""

    def __init__(
        self,
        is_installed_fn: Callable[[], Awaitable[bool]],
        is_flathub_configured_fn: Optional[Callable[[], Awaitable[bool]]] = None,
        on_status_change: Optional[Callable[[], Awaitable[None]]] = None,
        on_installed: Optional[Callable[[], Awaitable[None]]] = None,
        runtime_dir: Optional[str] = None,
        which_fn: Callable[[str], Optional[str]] = shutil.which,
        disk_space_fn: Callable[[], tuple[bool, int]] = check_free_disk_space,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self._is_installed = is_installed_fn
        self._is_flathub_configured = is_flathub_configured_fn
        self._on_status_change = on_status_change
        self._on_installed = on_installed
        self._runtime_dir = runtime_dir
        self._marker_path = (
            os.path.join(runtime_dir, "flatpak_install_in_progress.json")
            if runtime_dir
            else None
        )
        self._which = which_fn
        self._disk_space_fn = disk_space_fn
        self.logger = logger or logging.getLogger("ddi.flatpak_installer")

        self._task: Optional[asyncio.Task[None]] = None
        self._proc: Optional[asyncio.subprocess.Process] = None
        # idle | checking_remote | downloading | repairing | retrying | installed | flathub_missing | error | cancelled
        self._state: str = "idle"
        self._progress: int = 0
        self._attempt: int = 0
        self._max_attempts: int = 10
        self._last_error: Optional[str] = None
        self._message: str = ""
        self._needs_first_login: bool = False
        self._updated_at: float = 0.0

    @property
    def active(self) -> bool:
        return self._task is not None and not self._task.done()

    def has_interrupted_install(self) -> bool:
        """Detect an installation interrupted by power loss or reboot."""
        return bool(self._marker_path and os.path.isfile(self._marker_path))

    def _write_marker(self, state: str) -> None:
        if not self._marker_path:
            return
        try:
            os.makedirs(os.path.dirname(self._marker_path), exist_ok=True)
            with open(self._marker_path, "w", encoding="utf-8") as fh:
                json.dump({"state": state, "ts": int(time.time())}, fh)
        except OSError:
            pass

    def _clear_marker(self) -> None:
        if not self._marker_path:
            return
        try:
            if os.path.exists(self._marker_path):
                os.unlink(self._marker_path)
        except OSError:
            pass

    def get_status(self) -> Dict[str, Any]:
        return {
            "state": self._state,
            "active": self.active,
            "progress": self._progress,
            "attempt": self._attempt,
            "max_attempts": self._max_attempts,
            "message": self._message,
            "last_error": self._last_error,
            "needs_first_login": self._needs_first_login,
            "interrupted_install_detected": self.has_interrupted_install(),
        }

    async def _notify(self) -> None:
        self._updated_at = time.monotonic()
        if self._on_status_change is not None:
            try:
                await self._on_status_change()
            except Exception:
                pass

    async def start(self, max_attempts: int = 10) -> Dict[str, Any]:
        """Start or resume resilient Flatpak Discord installation in background."""
        if self.active:
            return {"ok": True, "already_running": True, "installer": self.get_status()}

        if await self._is_installed():
            self._clear_marker()
            self._state = "installed"
            self._progress = 100
            self._last_error = None
            self._message = "Discord (Flatpak) ya está instalado."
            await self._notify()
            return {"ok": True, "already_installed": True, "installer": self.get_status()}

        if not self._which("flatpak"):
            self._state = "flathub_missing"
            self._last_error = (
                "No se detectó Flatpak/Flathub en este sistema. "
                "Instala Discord desde Flathub en Modo Escritorio."
            )
            self._message = self._last_error
            await self._notify()
            return {"ok": False, "error": self._last_error, "installer": self.get_status()}

        has_space, free_bytes = self._disk_space_fn()
        if not has_space:
            free_mb = round(free_bytes / (1024 * 1024))
            self._state = "error"
            self._last_error = (
                f"Espacio insuficiente en disco ({free_mb} MB libres). "
                "Se necesitan al menos 600 MB para instalar Discord."
            )
            self._message = self._last_error
            await self._notify()
            return {"ok": False, "error": self._last_error, "installer": self.get_status()}

        was_interrupted = self.has_interrupted_install()
        self._max_attempts = max(1, min(20, int(max_attempts)))
        self._attempt = 0
        self._progress = 0
        self._last_error = None
        self._needs_first_login = False
        self._state = "checking_remote"
        self._message = (
            "Reanudando instalación interrumpida de Discord (Flatpak)..."
            if was_interrupted
            else "Preparando instalación de Discord (Flatpak)..."
        )
        self._write_marker("starting")
        self._task = asyncio.create_task(
            self._run_resilient_install(was_interrupted=was_interrupted),
            name="ddi-flatpak-installer",
        )
        await self._notify()
        return {"ok": True, "started": True, "installer": self.get_status()}

    async def cancel(self) -> None:
        proc = self._proc
        if proc and proc.returncode is None:
            try:
                proc.terminate()
            except OSError:
                pass
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        if proc and proc.returncode is None:
            try:
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                try:
                    proc.kill()
                except OSError:
                    pass
        self._proc = None
        self._task = None
        if self._state not in ("installed", "idle"):
            self._state = "cancelled"
            self._message = "Instalación pausada (se puede reanudar en cualquier momento)."
            await self._notify()

    async def _run_simple(self, *cmd: str, timeout: float = 90.0) -> tuple[int, str]:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            env=_clean_flatpak_env(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        self._proc = proc
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
            return (proc.returncode or 0, out.decode("utf-8", errors="ignore"))
        except asyncio.TimeoutError:
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                except OSError:
                    pass
            return (124, "timeout")
        finally:
            self._proc = None

    async def _run_install_once(self, stall_timeout: float = 120.0) -> tuple[int, str]:
        """Run `flatpak install --user` streaming live progress with stall detection."""
        proc = await asyncio.create_subprocess_exec(
            "flatpak",
            "install",
            "--user",
            "--noninteractive",
            "--or-update",
            "flathub",
            DISCORD_FLATPAK_ID,
            env=_clean_flatpak_env(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        self._proc = proc
        collected: list[str] = []
        last_notify = 0.0
        try:
            assert proc.stdout is not None
            while True:
                try:
                    chunk = await asyncio.wait_for(proc.stdout.read(1024), timeout=stall_timeout)
                except asyncio.TimeoutError:
                    try:
                        proc.terminate()
                        await asyncio.wait_for(proc.wait(), timeout=2.0)
                    except Exception:
                        try:
                            proc.kill()
                        except OSError:
                            pass
                    collected.append("stall_timeout")
                    return (124, "".join(collected[-20:]))

                if not chunk:
                    break
                text = chunk.decode("utf-8", errors="ignore")
                collected.append(text)
                if len(collected) > 80:
                    collected = collected[-40:]
                pct = parse_flatpak_progress(text)
                if pct is not None and pct != self._progress:
                    self._progress = pct
                    self._message = f"Descargando Discord (Flatpak)... {pct}%"
                    now = time.monotonic()
                    if now - last_notify >= 1.5:
                        last_notify = now
                        await self._notify()

            rc = await proc.wait()
            return (rc, "".join(collected[-25:]))
        finally:
            self._proc = None

    async def _ensure_flathub_remote(self) -> tuple[bool, str]:
        """Ensure Flathub exists in `--user` scope; supports SteamOS, Bazzite, CachyOS, etc."""
        rc_rem, out_rem = await self._run_simple(
            "flatpak",
            "remote-add",
            "--user",
            "--if-not-exists",
            "flathub",
            FLATHUB_REPO_URL,
            timeout=45.0,
        )
        if rc_rem == 0:
            return (True, "")
        # If remote-add failed (e.g. offline), check if flathub is already configured
        if self._is_flathub_configured is not None:
            try:
                if await self._is_flathub_configured():
                    return (True, "")
            except Exception:
                pass
        return (False, out_rem)

    async def _run_resilient_install(self, was_interrupted: bool = False) -> None:
        backoff_steps = (5.0, 10.0, 15.0, 25.0, 40.0, 60.0)
        try:
            # If recovering from a power cut / reboot, proactively repair partial OSTree objects
            if was_interrupted:
                self._state = "repairing"
                self._message = "Verificando descarga previa interrumpida..."
                await self._notify()
                await self._run_simple("flatpak", "repair", "--user", timeout=120.0)

            for attempt in range(1, self._max_attempts + 1):
                self._attempt = attempt
                self._state = "checking_remote"
                self._message = f"Verificando Flathub (intento {attempt}/{self._max_attempts})..."
                await self._notify()

                flathub_ok, out_rem = await self._ensure_flathub_remote()
                if not flathub_ok and attempt == 1:
                    self.logger.warning("Flathub remote setup failed: %s", out_rem[:160])

                self._state = "downloading"
                self._write_marker(f"downloading:{attempt}")
                self._message = (
                    f"Descargando Discord (Flatpak)... {self._progress}%"
                    if self._progress > 0
                    else "Descargando Discord (Flatpak) desde Flathub..."
                )
                await self._notify()

                rc, output = await self._run_install_once()
                if rc == 0 and await self._is_installed():
                    self._clear_marker()
                    self._state = "installed"
                    self._progress = 100
                    self._last_error = None
                    self._needs_first_login = True
                    self._message = (
                        "Discord (Flatpak) instalado. Cambia al Modo Escritorio "
                        "para iniciar sesión por primera vez."
                    )
                    self.logger.info("Flatpak Discord installed successfully on attempt %d", attempt)
                    await self._notify()
                    if self._on_installed is not None:
                        try:
                            await self._on_installed()
                        except Exception as exc:
                            self.logger.warning("Post-install hook error: %s", exc)
                    return

                # If Flathub remote itself is missing and unreachable, report clearly
                if "no remote refs found" in output.lower() or (
                    not flathub_ok and "flathub" in output.lower() and attempt >= 2
                ):
                    self._clear_marker()
                    self._state = "flathub_missing"
                    self._last_error = (
                        "No se encontró Flathub configurado. "
                        "Instala Discord desde Flathub en Modo Escritorio."
                    )
                    self._message = self._last_error
                    await self._notify()
                    return

                # Detect corruption and run flatpak repair --user before retrying
                if output_indicates_corruption(output):
                    self._state = "repairing"
                    self._progress = 0
                    self._message = "Descarga dañada detectada; reparando caché de Flatpak..."
                    self.logger.warning("Corruption detected during Discord Flatpak install; running repair")
                    await self._notify()
                    await self._run_simple("flatpak", "repair", "--user", timeout=120.0)

                if attempt >= self._max_attempts:
                    self._state = "error"
                    self._last_error = (
                        "No se pudo completar la descarga de Discord tras varios intentos. "
                        "Revisa tu conexión o instala Discord desde Flathub en Modo Escritorio."
                    )
                    self._message = self._last_error
                    await self._notify()
                    return

                delay = backoff_steps[min(attempt - 1, len(backoff_steps) - 1)]
                self._state = "retrying"
                self._last_error = (
                    "Conexión lenta o interrumpida; reanudando descarga automáticamente..."
                )
                self._message = (
                    f"Red interrumpida; reanudando en {int(delay)}s "
                    f"(intento {attempt + 1}/{self._max_attempts})..."
                )
                self.logger.info(
                    "Flatpak Discord install attempt %d failed (rc=%d); retrying in %.0fs",
                    attempt,
                    rc,
                    delay,
                )
                await self._notify()
                await asyncio.sleep(delay)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._state = "error"
            self._last_error = str(exc)[:180]
            self._message = f"Error al instalar Discord: {self._last_error}"
            self.logger.error("Unexpected Flatpak installer error: %s", exc)
            await self._notify()
