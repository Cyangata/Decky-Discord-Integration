"""
Resilient, non-root Flatpak Discord auto-installer for SteamOS and Bazzite.

Features:
  - Installs `com.discordapp.Discord` in `--user` scope from Flathub (zero root required).
  - Automatically ensures the `flathub` `--user` remote exists.
  - Exploits OSTree's native object-level resume when the network drops or is slow.
  - Detects corrupted downloads/OSTree objects and runs `flatpak repair --user`
    before automatically retrying with exponential backoff.
  - Streams live download percentage and state to the QAM UI.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import time
from typing import Any, Awaitable, Callable, Dict, Optional

FLATHUB_REPO_URL = "https://dl.flathub.org/repo/flathub.flatpakrepo"
DISCORD_FLATPAK_ID = "com.discordapp.Discord"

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
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    return env


class FlatpakDiscordInstaller:
    """Background resilient installer for Flatpak Discord with resume & repair."""

    def __init__(
        self,
        is_installed_fn: Callable[[], Awaitable[bool]],
        on_status_change: Optional[Callable[[], Awaitable[None]]] = None,
        on_installed: Optional[Callable[[], Awaitable[None]]] = None,
        which_fn: Callable[[str], Optional[str]] = shutil.which,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self._is_installed = is_installed_fn
        self._on_status_change = on_status_change
        self._on_installed = on_installed
        self._which = which_fn
        self.logger = logger or logging.getLogger("ddi.flatpak_installer")

        self._task: Optional[asyncio.Task[None]] = None
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._state: str = "idle"  # idle | checking_remote | downloading | repairing | retrying | installed | error | cancelled
        self._progress: int = 0
        self._attempt: int = 0
        self._max_attempts: int = 10
        self._last_error: Optional[str] = None
        self._message: str = ""
        self._updated_at: float = 0.0

    @property
    def active(self) -> bool:
        return self._task is not None and not self._task.done()

    def get_status(self) -> Dict[str, Any]:
        return {
            "state": self._state,
            "active": self.active,
            "progress": self._progress,
            "attempt": self._attempt,
            "max_attempts": self._max_attempts,
            "message": self._message,
            "last_error": self._last_error,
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
        if not self._which("flatpak"):
            self._state = "error"
            self._last_error = "flatpak no está disponible en este sistema."
            self._message = self._last_error
            await self._notify()
            return {"ok": False, "error": self._last_error, "installer": self.get_status()}

        if await self._is_installed():
            self._state = "installed"
            self._progress = 100
            self._last_error = None
            self._message = "Discord (Flatpak) ya está instalado."
            await self._notify()
            return {"ok": True, "already_installed": True, "installer": self.get_status()}

        self._max_attempts = max(1, min(20, int(max_attempts)))
        self._attempt = 0
        self._progress = 0
        self._last_error = None
        self._state = "checking_remote"
        self._message = "Preparando instalación de Discord (Flatpak)..."
        self._task = asyncio.create_task(
            self._run_resilient_install(), name="ddi-flatpak-installer"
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

    async def _run_resilient_install(self) -> None:
        backoff_steps = (5.0, 10.0, 15.0, 25.0, 40.0, 60.0)
        try:
            for attempt in range(1, self._max_attempts + 1):
                self._attempt = attempt
                self._state = "checking_remote"
                self._message = f"Verificando Flathub (intento {attempt}/{self._max_attempts})..."
                await self._notify()

                # Ensure Flathub user remote is configured
                rc_rem, out_rem = await self._run_simple(
                    "flatpak",
                    "remote-add",
                    "--user",
                    "--if-not-exists",
                    "flathub",
                    FLATHUB_REPO_URL,
                    timeout=45.0,
                )
                if rc_rem != 0:
                    self.logger.warning("Flathub remote-add attempt %d failed: %s", attempt, out_rem[:160])

                self._state = "downloading"
                self._message = (
                    f"Descargando Discord (Flatpak)... {self._progress}%"
                    if self._progress > 0
                    else "Descargando Discord (Flatpak) desde Flathub..."
                )
                await self._notify()

                rc, output = await self._run_install_once()
                if rc == 0 and await self._is_installed():
                    self._state = "installed"
                    self._progress = 100
                    self._last_error = None
                    self._message = "Discord (Flatpak) instalado correctamente."
                    self.logger.info("Flatpak Discord installed successfully on attempt %d", attempt)
                    await self._notify()
                    if self._on_installed is not None:
                        try:
                            await self._on_installed()
                        except Exception as exc:
                            self.logger.warning("Post-install hook error: %s", exc)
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
                        "Revisa tu conexión y pulsa Reintentar."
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
