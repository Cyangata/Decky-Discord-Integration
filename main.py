"""
Decky Discord Integration - Main Python Backend Entry Point (Decky API v1).
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
import sys
import time
from typing import Any, Coroutine, Dict, Optional, Set

# Ensure py_modules is importable both under Decky Loader and standalone test runners
_PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
_PY_MODULES_DIR = os.path.join(_PLUGIN_DIR, "py_modules")
if _PY_MODULES_DIR not in sys.path:
    sys.path.insert(0, _PY_MODULES_DIR)

try:
    import decky  # type: ignore
except ImportError:  # pragma: no cover - standalone fallback for local tests
    class _DeckyFallback:
        DECKY_PLUGIN_SETTINGS_DIR = os.path.join(_PLUGIN_DIR, ".local_settings")
        DECKY_PLUGIN_RUNTIME_DIR = os.path.join(_PLUGIN_DIR, ".local_runtime")
        DECKY_PLUGIN_LOG_DIR = os.path.join(_PLUGIN_DIR, ".local_logs")
        DECKY_USER = os.environ.get("USER", "deck")
        DECKY_USER_HOME = os.path.expanduser("~")
        logger = logging.getLogger("decky-discord-integration")

        @staticmethod
        async def emit(event: str, *args: Any) -> None:
            _DeckyFallback.logger.debug("emit(%s, %s)", event, args)

    decky = _DeckyFallback()  # type: ignore

from ddi import __version__
from ddi.catalog import DiscordAppCatalog, OFFICIAL_STEAM_APP_ID
from ddi.flatpak_installer import FlatpakDiscordInstaller
from ddi.identity import SystemIdentity, detect_system_identity
from ddi.ipc import DiscordIPCClient
from ddi.launcher import DiscordBackgroundLauncher, detect_discord_processes
from ddi.notifications import DiscordNotification, NotificationBridge
from ddi.presence import GameArtworkResolver, PresenceManager
from ddi.session import SessionInfo, detect_session_mode
from ddi.settings import SettingsManager
from ddi.steam_detector import SteamProcessDetector
from ddi.updater import PluginUpdater


PRESENCE_KEEPALIVE_INTERVAL_SEC = 60.0
SUSPEND_WAKE_THRESHOLD_SEC = 10.0
APP_CHANGE_DEBOUNCE_SEC = 5.0
FRONTEND_HEARTBEAT_STALE_SEC = 45.0


def detect_suspend_gap(
    prev_wall: float,
    now_wall: float,
    prev_mono: float,
    now_mono: float,
    threshold_sec: float = SUSPEND_WAKE_THRESHOLD_SEC,
) -> float:
    """
    Detect Linux S3/s2idle suspend-resume by comparing CLOCK_REALTIME advance
    against CLOCK_MONOTONIC (which freezes during suspend). Returns sleep seconds
    if >= threshold_sec, else 0.0.
    """
    gap = (now_wall - prev_wall) - (now_mono - prev_mono)
    return gap if gap >= threshold_sec else 0.0


class Plugin:
    """Decky Loader backend controller for Decky Discord Integration."""

    def __init__(self) -> None:
        self._logger = getattr(decky, "logger", logging.getLogger("ddi"))
        self._settings_mgr: Optional[SettingsManager] = None
        self._identity: Optional[SystemIdentity] = None
        self._catalog: Optional[DiscordAppCatalog] = None
        self._ipc: Optional[DiscordIPCClient] = None
        self._presence: Optional[PresenceManager] = None
        self._launcher: Optional[DiscordBackgroundLauncher] = None
        self._flatpak_installer: Optional[FlatpakDiscordInstaller] = None
        self._notifications: Optional[NotificationBridge] = None
        self._steam_detector: Optional[SteamProcessDetector] = None
        self._updater: Optional[PluginUpdater] = None
        self._supervisor_task: Optional[asyncio.Task[None]] = None
        self._reconcile_task: Optional[asyncio.Task[None]] = None
        self._app_change_task: Optional[asyncio.Task[None]] = None
        self._pending_app_report: Optional[Dict[str, Any]] = None
        self._app_change_debounce_sec: float = APP_CHANGE_DEBOUNCE_SEC
        self._frontend_last_report_mono: float = 0.0
        self._background_tasks: Set[asyncio.Task[Any]] = set()
        self._frontend_game_active: bool = False
        self._steam_logged_in_frontend: Optional[bool] = None
        self._discord_unlogged_since: float = 0.0
        self._last_session: SessionInfo = SessionInfo(
            mode="unknown", desktop_env="Linux", reason="init"
        )
        self._last_presence_push_mono: float = 0.0
        self._running = False

    def _spawn_bg_task(self, coro: Coroutine[Any, Any, Any], name: str) -> asyncio.Task[Any]:
        """Track background tasks so Python GC never collects them and _unload cancels all."""
        task: asyncio.Task[Any] = asyncio.create_task(coro, name=name)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)
        return task

    def _ensure_initialized(self) -> None:
        if self._settings_mgr is not None:
            return

        settings_dir = getattr(
            decky,
            "DECKY_PLUGIN_SETTINGS_DIR",
            os.path.join(_PLUGIN_DIR, ".local_settings"),
        )
        runtime_dir = getattr(
            decky,
            "DECKY_PLUGIN_RUNTIME_DIR",
            os.path.join(_PLUGIN_DIR, ".local_runtime"),
        )
        self._settings_mgr = SettingsManager(settings_dir, logger=self._logger)
        settings = self._settings_mgr.load()

        self._identity = detect_system_identity()
        self._catalog = DiscordAppCatalog(cache_dir=runtime_dir, logger=self._logger)
        initial_cid = (
            settings.discord_client_id
            if (settings.use_custom_client_id and settings.discord_client_id)
            else self._catalog.idle_client_id or OFFICIAL_STEAM_APP_ID
        )
        self._ipc = DiscordIPCClient(
            client_id=initial_cid,
            custom_socket_path=settings.custom_ipc_socket_path,
            logger=self._logger,
        )
        self._presence = PresenceManager(
            ipc_client=self._ipc,
            identity=self._identity,
            artwork_resolver=GameArtworkResolver(logger=self._logger),
            catalog=self._catalog,
            logger=self._logger,
        )
        self._launcher = DiscordBackgroundLauncher(logger=self._logger)
        self._flatpak_installer = FlatpakDiscordInstaller(
            is_installed_fn=self._is_discord_flatpak_installed,
            is_flathub_configured_fn=self._is_flathub_configured,
            on_status_change=self._emit_status_update,
            on_installed=self._on_discord_flatpak_installed,
            runtime_dir=runtime_dir,
            logger=self._logger,
        )
        self._notifications = NotificationBridge(
            on_notification=self._on_discord_notification,
            rate_limit_ms=settings.notification_rate_limit_ms,
            logger=self._logger,
        )
        user_home = getattr(decky, "DECKY_USER_HOME", os.path.expanduser("~"))
        self._steam_detector = SteamProcessDetector(user_home=user_home)
        plugin_dir = Path(getattr(decky, "DECKY_PLUGIN_DIR", _PLUGIN_DIR))
        self._updater = PluginUpdater(
            plugin_dir=plugin_dir,
            current_version=__version__,
            logger=self._logger,
        )

    async def _is_discord_flatpak_installed(self) -> bool:
        if not self._launcher:
            return False
        found = await self._launcher.discover_flatpaks(force_refresh=True)
        return len(found) > 0

    async def _is_flathub_configured(self) -> bool:
        if not self._launcher:
            return False
        return await self._launcher.check_flathub_configured(force_refresh=True)

    async def _check_and_autoinstall_discord_flatpak(self) -> None:
        """
        Verify whether Flatpak Discord is installed on startup; if missing (or an
        earlier install was interrupted by a reboot/power cut), launch resilient
        Flathub installation automatically (or flag flathub_missing).
        """
        if not self._running or not self._settings_mgr or not self._flatpak_installer:
            return
        if not self._settings_mgr.current.integration_enabled:
            return
        try:
            installed = await self._is_discord_flatpak_installed()
            if installed:
                self._flatpak_installer._clear_marker()
                return
            self._logger.info(
                "Flatpak Discord missing on startup (interrupted=%s); triggering resilient Flathub check/install.",
                self._flatpak_installer.has_interrupted_install(),
            )
            await self._flatpak_installer.start()
        except Exception as exc:
            self._logger.debug("Auto-install startup check error: %s", exc)

    async def _on_discord_flatpak_installed(self) -> None:
        if not self._running or not self._settings_mgr or not self._launcher:
            return
        settings = self._settings_mgr.current
        session = await asyncio.to_thread(self._detect_session)
        self._last_session = session
        if (
            not session.is_desktop
            and settings.integration_enabled
            and settings.background_enabled
            and settings.auto_start_discord
        ):
            await self._start_discord_after_notifications()

    async def _on_discord_notification(self, notif: DiscordNotification) -> None:
        settings = self._settings_mgr.current if self._settings_mgr else None
        payload = notif.to_dict()
        payload["silent"] = True
        payload["interactive"] = False
        base_duration = settings.notification_duration_ms if settings else 5000
        payload["duration_ms"] = max(base_duration, 7000) if notif.is_call else base_duration
        try:
            await decky.emit("ddi_notification", payload)
        except Exception as exc:
            self._logger.debug("Failed to emit ddi_notification: %s", exc)

    async def _emit_status_update(self) -> None:
        try:
            status = await self.get_status()
            await decky.emit("ddi_status", status)
        except Exception as exc:
            self._logger.debug("Failed to emit ddi_status: %s", exc)

    async def _reconcile_backend_game(self, settings: Any) -> bool:
        """
        Fallback game detector via /proc + Steam appmanifest_*.acf ONLY when
        SteamUI frontend has not reported yet (fast boot) or has gone stale
        (>45s without a heartbeat). When SteamUI is actively reporting, trust
        SteamUI as authoritative so orphaned host processes never override it.
        """
        if not self._steam_detector or not self._presence:
            return False
        if self._frontend_game_active:
            return False
        if (
            self._frontend_last_report_mono > 0.0
            and (time.monotonic() - self._frontend_last_report_mono) < FRONTEND_HEARTBEAT_STALE_SEC
        ):
            return False

        detected = await asyncio.to_thread(self._steam_detector.detect_running_game)
        cur = self._presence.current_game

        if detected is not None:
            is_hidden = await asyncio.to_thread(
                self._steam_detector.is_app_hidden, detected.app_id
            )
            if cur is None or cur.app_id != detected.app_id or cur.is_private != is_hidden:
                await self._presence.set_game(
                    app_id=detected.app_id,
                    title=detected.title,
                    is_steam_game=detected.is_steam_game,
                    settings=settings,
                    source="backend_proc",
                    is_private=is_hidden,
                )
                return True
        elif cur is not None and cur.source == "backend_proc":
            await self._presence.clear_game(settings)
            return True
        return False

    def _detect_session(self) -> SessionInfo:
        """Detect Gaming Mode vs Desktop Mode (overridable in unit tests)."""
        return detect_session_mode()

    async def _handle_session_transition(self, session: SessionInfo, settings: Any) -> bool:
        """
        Enforce clean handoff when switching between Gaming Mode and Desktop Mode:
          - Desktop Mode: shut down ONLY our invisible headless Discord wrapper,
            pause Gaming Mode notifications, and let the user manage Discord freely
            while Rich Presence continues reporting games!
          - Gaming Mode: resume Gaming Mode notifications and optional auto-start.
        """
        assert self._launcher is not None
        assert self._notifications is not None

        prev_mode = self._last_session.mode
        self._last_session = session
        if self._presence is not None:
            self._presence.set_session_mode(session.mode)
        changed = prev_mode != session.mode

        if session.is_desktop:
            if self._launcher.has_headless_instance():
                self._logger.info(
                    "Desktop Mode detected (%s); closing headless Gaming Mode Discord.",
                    session.desktop_env,
                )
                await self._launcher.stop_headless_only(settings)
                changed = True
            if self._notifications.get_status()["enabled"]:
                await self._notifications.stop()
                changed = True
        elif session.is_gaming and prev_mode == "desktop":
            self._logger.info("Returned to Gaming Mode (%s); resuming background controls.", session.reason)
            if settings.integration_enabled:
                if settings.notifications_enabled and not self._notifications.get_status()["enabled"]:
                    await self._notifications.start()
                if settings.background_enabled and settings.auto_start_discord:
                    if settings.notifications_enabled:
                        await self._notifications.wait_until_ready(timeout=3.0)
                    await self._launcher.start(settings)
            changed = True

        return changed

    async def _post_resume_refresh(self) -> None:
        """
        After waking from handheld suspend (Steam Deck / Steam Machine), Wi-Fi
        and Discord Gateway take several seconds to re-establish. Re-push
        SET_ACTIVITY at +4s and +12s so friends immediately see the active game.
        """
        for delay in (4.0, 8.0):
            await asyncio.sleep(delay)
            if not self._running or not self._presence or not self._settings_mgr:
                return
            settings = self._settings_mgr.current
            if not settings.integration_enabled or not settings.presence_enabled:
                return
            await self._reconcile_backend_game(settings)
            if self._presence.current_game is not None:
                await self._presence.refresh_current_game_artwork(settings)
                if await self._presence.sync(settings):
                    self._last_presence_push_mono = time.monotonic()
                    await self._emit_status_update()
            else:
                await self._presence.ensure_connected(settings)

    async def _supervisor_loop(self) -> None:
        """
        Resilient background watchdog for handheld PCs:
          - Detects suspend/resume (S3/s2idle) to recover Wi-Fi/Gateway presence automatically
          - Re-pushes SET_ACTIVITY every 60s while playing (recovers after internet dropouts)
          - Monitors Gaming Mode vs Desktop Mode transitions to hand off Discord cleanly
          - Detects running Steam games from /proc as fallback if frontend missed them
          - Proactively connects to Discord IPC and heartbeats dead pipes
          - Throttles PipeWire/PulseAudio notification muting in Gaming Mode
        """
        backoff = 3.0
        prev_wall = time.time()
        prev_mono = time.monotonic()

        while self._running:
            try:
                assert self._settings_mgr is not None
                assert self._presence is not None
                assert self._launcher is not None
                assert self._ipc is not None

                now_wall = time.time()
                now_mono = time.monotonic()
                sleep_gap = detect_suspend_gap(prev_wall, now_wall, prev_mono, now_mono)
                prev_wall = now_wall
                prev_mono = now_mono

                settings = self._settings_mgr.current
                session = await asyncio.to_thread(self._detect_session)
                changed = await self._handle_session_transition(session, settings)

                if not settings.integration_enabled:
                    if changed:
                        await self._emit_status_update()
                    await asyncio.sleep(backoff)
                    continue

                if sleep_gap > 0.0:
                    self._logger.info(
                        "Wake from suspend detected (slept ~%.0fs); scheduling Presence refresh.",
                        sleep_gap,
                    )
                    self._presence.icons.clear_cache()
                    self._presence.artwork.clear_unverified()
                    if self._catalog is not None:
                        self._catalog.reset_failure_cooldown()
                        self._spawn_bg_task(
                            self._catalog.ensure_loaded(), name="ddi-catalog-resume"
                        )
                    self._spawn_bg_task(
                        self._post_resume_refresh(), name="ddi-resume-refresh"
                    )

                if settings.presence_enabled:
                    if await self._reconcile_backend_game(settings):
                        changed = True
                        self._last_presence_push_mono = now_mono

                    if self._presence.current_game is not None:
                        keepalive_due = (
                            now_mono - self._last_presence_push_mono
                        ) >= PRESENCE_KEEPALIVE_INTERVAL_SEC

                        if self._ipc.connected:
                            alive = await self._ipc.ping()
                            if not alive or keepalive_due:
                                await self._presence.refresh_current_game_artwork(settings)
                                if await self._presence.sync(settings):
                                    self._last_presence_push_mono = now_mono
                                if not alive:
                                    changed = True
                        else:
                            await self._presence.refresh_current_game_artwork(settings)
                            synced = await self._presence.sync(settings)
                            if synced:
                                self._last_presence_push_mono = now_mono
                            changed = True
                            backoff = 3.0 if synced else min(backoff * 1.5, 12.0)
                    else:
                        # Connect proactively so QAM shows IPC Connected (@user) even before launch,
                        # and reliably publish Home Menu when `report_home_menu` is enabled.
                        home_keepalive_due = (
                            now_mono - self._last_presence_push_mono
                        ) >= PRESENCE_KEEPALIVE_INTERVAL_SEC
                        if self._ipc.connected:
                            alive = await self._ipc.ping()
                            if not alive:
                                changed = True
                            if settings.report_home_menu and (
                                not alive
                                or self._presence._last_payload is None
                                or home_keepalive_due
                            ):
                                if await self._presence.sync(settings):
                                    self._last_presence_push_mono = now_mono
                                    changed = True
                        else:
                            connected = await self._presence.ensure_connected(settings)
                            if connected:
                                if settings.report_home_menu:
                                    if await self._presence.sync(settings):
                                        self._last_presence_push_mono = now_mono
                                changed = True
                                backoff = 3.0
                            else:
                                backoff = min(backoff * 1.5, 12.0)

                if changed:
                    await self._emit_status_update()

                # Suppress Discord's own desktop notification sounds ONLY in Gaming Mode
                # (throttled and skipped completely when Discord is not running)
                if (
                    not session.is_desktop
                    and settings.notifications_enabled
                    and settings.suppress_discord_sounds
                ):
                    discord_pids, _, _ = await asyncio.to_thread(detect_discord_processes)
                    if discord_pids:
                        await self._launcher.audio.apply_mute_if_needed(
                            discord_pids=discord_pids,
                            muted=True,
                            voice_active=False,
                        )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._logger.debug("Supervisor iteration warning: %s", exc)

            await asyncio.sleep(backoff)

    async def _start_discord_after_notifications(self) -> None:
        """
        Wait for NotificationBridge to claim org.freedesktop.Notifications +
        org.kde.StatusNotifierWatcher before starting headless Flatpak Discord,
        so Electron sees both D-Bus services from its very first frame.
        """
        if not self._running or not self._settings_mgr or not self._launcher:
            return
        settings = self._settings_mgr.current
        if settings.notifications_enabled and self._notifications is not None:
            await self._notifications.wait_until_ready(timeout=6.0)
        if not self._running:
            return
        # Re-check session in case Desktop Mode started during boot wait
        session = await asyncio.to_thread(self._detect_session)
        self._last_session = session
        if session.is_desktop:
            return
        settings = self._settings_mgr.current
        if not (
            settings.integration_enabled
            and settings.background_enabled
            and settings.auto_start_discord
        ):
            return
        res = await self._launcher.start(settings)
        if not res.get("ok") and self._flatpak_installer is not None:
            if not await self._is_discord_flatpak_installed():
                self._logger.info(
                    "Flatpak Discord not installed; starting automatic resilient Flathub install."
                )
                await self._flatpak_installer.start()
        elif res.get("ok") and settings.presence_enabled:
            self._spawn_bg_task(
                self._delayed_presence_sync(), name="ddi-boot-delayed-sync"
            )
        await self._emit_status_update()

    # --- Decky Lifecycle Hooks ---

    async def _main(self) -> None:
        self._ensure_initialized()
        assert self._settings_mgr is not None
        assert self._launcher is not None
        assert self._notifications is not None

        self._running = True
        settings = self._settings_mgr.current
        session = self._detect_session()
        self._last_session = session
        if self._presence is not None:
            self._presence.set_session_mode(session.mode)

        self._logger.info(
            "Decky Discord Integration v%s loaded (distro=%s, hw=%s, session=%s/%s)",
            __version__,
            self._identity.distro_name if self._identity else "unknown",
            self._identity.hardware_hint if self._identity else "unknown",
            session.mode,
            session.desktop_env,
        )

        if session.is_desktop or not settings.integration_enabled:
            # Never keep headless Discord alive or own D-Bus notifications in Desktop Mode
            # or while the master integration switch is disabled
            if self._launcher.has_headless_instance():
                await self._launcher.stop_headless_only(settings)
        else:
            if settings.notifications_enabled:
                await self._notifications.start()
            if settings.background_enabled and settings.auto_start_discord:
                self._spawn_bg_task(
                    self._start_discord_after_notifications(),
                    name="ddi-boot-discord-start",
                )

        # Verify Flatpak Discord availability and auto-install/resume if missing
        if settings.integration_enabled:
            self._spawn_bg_task(
                self._check_and_autoinstall_discord_flatpak(),
                name="ddi-boot-flatpak-check",
            )

        # Warm Discord's official detectable games catalog in background (tracked task)
        if self._catalog is not None:
            self._spawn_bg_task(self._catalog.ensure_loaded(), name="ddi-catalog-warm")

        self._supervisor_task = asyncio.create_task(
            self._supervisor_loop(), name="ddi-supervisor"
        )

    async def _unload(self) -> None:
        self._running = False
        for task in list(self._background_tasks):
            task.cancel()
        if self._background_tasks:
            await asyncio.gather(*self._background_tasks, return_exceptions=True)
            self._background_tasks.clear()

        if self._app_change_task and not self._app_change_task.done():
            self._app_change_task.cancel()
            try:
                await self._app_change_task
            except asyncio.CancelledError:
                pass
            self._app_change_task = None
            self._pending_app_report = None

        if self._reconcile_task and not self._reconcile_task.done():
            self._reconcile_task.cancel()
            try:
                await self._reconcile_task
            except asyncio.CancelledError:
                pass
            self._reconcile_task = None

        if self._supervisor_task:
            self._supervisor_task.cancel()
            try:
                await self._supervisor_task
            except asyncio.CancelledError:
                pass
            self._supervisor_task = None

        if self._flatpak_installer:
            await self._flatpak_installer.cancel()
        if self._notifications:
            await self._notifications.stop()
        if self._presence:
            await self._presence.clear_game()
        if self._ipc:
            await self._ipc.close()
        if self._launcher and self._launcher.has_headless_instance():
            await self._launcher.stop_headless_only(
                self._settings_mgr.current if self._settings_mgr else None
            )
        self._logger.info("Decky Discord Integration unloaded cleanly.")

    async def _migration(self) -> None:
        self._logger.info("Decky Discord Integration migration check complete.")

    async def _uninstall(self) -> None:
        self._logger.info("Decky Discord Integration uninstalled.")

    # --- Frontend Callable Methods ---

    async def get_settings(self) -> Dict[str, Any]:
        self._ensure_initialized()
        assert self._settings_mgr is not None
        return self._settings_mgr.current.to_dict()

    async def _apply_settings_side_effects(self, prev: Any, updated: Any) -> None:
        """Reconcile all running modules cleanly after update_settings() or reset_settings()."""
        assert self._presence is not None
        assert self._notifications is not None
        assert self._launcher is not None

        session = self._detect_session()
        self._last_session = session
        if self._presence is not None:
            self._presence.set_session_mode(session.mode)

        # Master switch off: cleanly pause notifications, Rich Presence, and headless Discord
        if not updated.integration_enabled:
            if self._notifications.get_status()["enabled"]:
                await self._notifications.stop()
            await self._presence.clear_game(updated)
            if self._launcher.has_headless_instance():
                await self._launcher.stop_headless_only(updated)
            return

        self._notifications.set_rate_limit_ms(updated.notification_rate_limit_ms)
        if not session.is_desktop:
            if updated.notifications_enabled and not self._notifications.get_status()["enabled"]:
                await self._notifications.start()
                await self._notifications.wait_until_ready(timeout=1.5)
            elif not updated.notifications_enabled and self._notifications.get_status()["enabled"]:
                await self._notifications.stop()
        elif self._notifications.get_status()["enabled"]:
            await self._notifications.stop()

        if not updated.suppress_discord_sounds and prev.suppress_discord_sounds:
            await self._launcher.audio.apply_mute(muted=False, voice_active=False)

        if not updated.background_enabled and prev.background_enabled:
            if self._launcher.has_headless_instance():
                await self._launcher.stop_headless_only(updated)
        elif (
            not prev.integration_enabled
            and updated.integration_enabled
            and not session.is_desktop
            and updated.background_enabled
            and updated.auto_start_discord
        ):
            self._spawn_bg_task(
                self._start_discord_after_notifications(),
                name="ddi-integration-enable-start",
            )

        self._presence.icons.clear_cache()
        if updated.presence_enabled:
            await self._presence.ensure_connected(updated)
        await self._presence.sync(updated)

    def _schedule_reconcile(self, prev: Any, updated: Any) -> None:
        """
        Run slow IPC/network/Flatpak reconciliation in a coalesced background task
        so `update_settings()` returns immediately and NEVER freezes Steam GamepadUI
        (especially when changing dropdowns in Advanced Options).
        """
        if self._reconcile_task and not self._reconcile_task.done():
            self._reconcile_task.cancel()

        async def _worker() -> None:
            try:
                await self._apply_settings_side_effects(prev, updated)
                await self._emit_status_update()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._logger.debug("Background settings reconcile warning: %s", exc)

        self._reconcile_task = asyncio.create_task(_worker(), name="ddi-reconcile-settings")

    async def update_settings(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        self._ensure_initialized()
        assert self._settings_mgr is not None

        prev = self._settings_mgr.current
        updated = self._settings_mgr.update(patch)
        # In running Decky session, reconcile asynchronously so dropdown/toggle RPCs
        # return in <5ms; in standalone unit tests without supervisor loop, apply inline
        # when not running or schedule cleanly when running.
        if self._running:
            self._schedule_reconcile(prev, updated)
        else:
            await self._apply_settings_side_effects(prev, updated)
            await self._emit_status_update()
        return updated.to_dict()

    async def reset_settings(self) -> Dict[str, Any]:
        self._ensure_initialized()
        assert self._settings_mgr is not None

        prev = self._settings_mgr.current
        updated = self._settings_mgr.reset()
        if self._running:
            self._schedule_reconcile(prev, updated)
        else:
            await self._apply_settings_side_effects(prev, updated)
            await self._emit_status_update()
        return updated.to_dict()

    async def report_steam_account(self, logged_in: bool) -> Dict[str, Any]:
        self._ensure_initialized()
        self._steam_logged_in_frontend = bool(logged_in)
        await self._emit_status_update()
        return {"ok": True, "steam_logged_in": self._steam_logged_in_frontend}

    async def get_status(self) -> Dict[str, Any]:
        self._ensure_initialized()
        assert self._settings_mgr is not None
        assert self._identity is not None
        assert self._launcher is not None
        assert self._presence is not None
        assert self._notifications is not None

        settings = self._settings_mgr.current
        session = self._detect_session()
        self._last_session = session
        if self._presence is not None:
            self._presence.set_session_mode(session.mode)

        # Redact API keys from periodic status broadcasts (full settings are fetched via get_settings)
        safe_settings = settings.to_dict()
        has_sgdb_key = bool(safe_settings.get("steamgriddb_api_key"))
        safe_settings["steamgriddb_api_key"] = ""

        discord_status = await self._launcher.get_status(settings)
        if self._flatpak_installer is not None:
            discord_status["installer"] = self._flatpak_installer.get_status()

        presence_status = self._presence.get_status(settings)
        discord_logged_in = bool(presence_status.get("discord_logged_in"))
        now_mono = time.monotonic()
        if discord_status.get("running") and not discord_logged_in:
            if self._discord_unlogged_since <= 0.0:
                self._discord_unlogged_since = now_mono
        else:
            self._discord_unlogged_since = 0.0

        installer_needs_login = bool(
            (discord_status.get("installer") or {}).get("needs_first_login")
        )
        discord_login_required = bool(
            installer_needs_login
            or (
                discord_status.get("running")
                and not discord_logged_in
                and (
                    session.is_desktop
                    or (
                        self._discord_unlogged_since > 0.0
                        and (now_mono - self._discord_unlogged_since) >= 15.0
                    )
                )
            )
        )

        # Steam account login status: prefer live SteamUI signal, fall back to loginusers.vdf
        if self._steam_logged_in_frontend is not None:
            steam_logged_in = self._steam_logged_in_frontend
        elif self._steam_detector is not None:
            detected_steam = self._steam_detector.detect_steam_logged_in()
            steam_logged_in = True if detected_steam is None else detected_steam
        else:
            steam_logged_in = True

        return {
            "version": __version__,
            "system": self._identity.to_dict(),
            "session": session.to_dict(),
            "discord": discord_status,
            "presence": presence_status,
            "notifications": self._notifications.get_status(),
            "accounts": {
                "steam_logged_in": steam_logged_in,
                "discord_logged_in": discord_logged_in,
                "discord_login_required": discord_login_required,
            },
            "has_steamgriddb_api_key": has_sgdb_key,
            "settings": safe_settings,
        }

    async def start_discord(self) -> Dict[str, Any]:
        self._ensure_initialized()
        assert self._settings_mgr is not None
        assert self._launcher is not None
        assert self._presence is not None

        session = self._detect_session()
        self._last_session = session
        if self._presence is not None:
            self._presence.set_session_mode(session.mode)
        if session.is_desktop:
            return {
                "ok": False,
                "desktop_mode": True,
                "error": (
                    f"Modo Escritorio detectado ({session.desktop_env}): la apertura en segundo "
                    "plano está desactivada para que controles Discord normalmente. Rich Presence sigue activo."
                ),
            }

        settings = self._settings_mgr.current
        if settings.notifications_enabled and self._notifications is not None:
            if not self._notifications.get_status()["enabled"]:
                await self._notifications.start()
            await self._notifications.wait_until_ready(timeout=2.5)
        result = await self._launcher.start(settings)
        if result.get("ok") and settings.presence_enabled:
            # Electron Discord can take 10-25s to cold-boot and open discord-ipc-0
            self._spawn_bg_task(self._delayed_presence_sync(), name="ddi-delayed-sync")
        await self._emit_status_update()
        return result

    async def _delayed_presence_sync(self) -> None:
        for delay in (2.0, 3.0, 3.0, 4.0, 4.0, 5.0, 5.0, 5.0):
            await asyncio.sleep(delay)
            if not self._running or not self._presence or not self._settings_mgr:
                return
            settings = self._settings_mgr.current
            if not settings.integration_enabled or not settings.presence_enabled:
                return
            await self._reconcile_backend_game(settings)
            if self._presence.current_game is not None:
                ok = await self._presence.sync(settings)
            else:
                ok = await self._presence.ensure_connected(settings)
            if ok:
                await self._emit_status_update()
                return

    async def reconnect_ipc(self) -> Dict[str, Any]:
        """Force immediate IPC reconnect, backend game check, and Rich Presence push."""
        self._ensure_initialized()
        assert self._settings_mgr is not None
        assert self._presence is not None
        assert self._ipc is not None

        settings = self._settings_mgr.current
        self._presence.icons.clear_cache()
        await self._ipc.close()
        await self._reconcile_backend_game(settings)
        if self._presence.current_game is not None:
            ok = await self._presence.sync(settings)
        else:
            ok = await self._presence.ensure_connected(settings)
        if ok:
            self._last_presence_push_mono = time.monotonic()
        await self._emit_status_update()
        return {"ok": ok, "presence": self._presence.get_status(settings)}

    async def stop_discord(self) -> Dict[str, Any]:
        self._ensure_initialized()
        assert self._settings_mgr is not None
        assert self._launcher is not None
        assert self._presence is not None
        assert self._ipc is not None

        session = self._detect_session()
        self._last_session = session
        if self._presence is not None:
            self._presence.set_session_mode(session.mode)
        if session.is_desktop and not self._launcher.has_headless_instance():
            return {
                "ok": False,
                "desktop_mode": True,
                "error": (
                    f"Modo Escritorio detectado ({session.desktop_env}): puedes cerrar o gestionar "
                    "Discord directamente desde tu escritorio."
                ),
            }

        await self._presence.clear_game()
        await self._ipc.close()
        result = await self._launcher.stop(self._settings_mgr.current)
        await self._emit_status_update()
        return result

    async def _apply_app_report(
        self,
        app_id: str,
        title: str,
        is_steam_game: bool,
        icon_url: str,
        is_private: bool,
    ) -> bool:
        """Commit the settled running-app (or idle) state to PresenceManager."""
        assert self._settings_mgr is not None
        assert self._presence is not None

        settings = self._settings_mgr.current
        cur = self._presence.current_game
        if not app_id or not title:
            self._frontend_game_active = False
            # Trust live SteamUI's authoritative idle state instead of falling back
            # to potentially orphaned /proc processes.
            if cur is None and self._presence.last_sync_ok:
                if settings.report_home_menu and self._presence._last_payload is None:
                    ok = await self._presence.sync(settings)
                else:
                    return True
            else:
                ok = await self._presence.clear_game(settings)
                if settings.report_home_menu:
                    ok = await self._presence.sync(settings)
        else:
            self._frontend_game_active = True
            backend_hidden = (
                await asyncio.to_thread(self._steam_detector.is_app_hidden, str(app_id))
                if self._steam_detector
                else False
            )
            effective_private = bool(is_private) or backend_hidden
            # Deduplicate identical recursive state checks so Discord IPC is NEVER spammed
            if (
                cur is not None
                and cur.app_id == str(app_id).strip()
                and cur.title == str(title).strip()
                and cur.is_private == effective_private
                and self._presence.last_sync_ok
                and self._ipc is not None
                and self._ipc.connected
            ):
                return True
            ok = await self._presence.set_game(
                app_id=str(app_id),
                title=str(title),
                is_steam_game=bool(is_steam_game),
                settings=settings,
                explicit_icon_url=icon_url or None,
                source="steam_ui",
                is_private=effective_private,
            )
        if ok:
            self._last_presence_push_mono = time.monotonic()
        await self._emit_status_update()
        return ok

    async def report_running_game(
        self,
        app_id: str = "",
        title: str = "",
        is_steam_game: bool = True,
        icon_url: str = "",
        is_private: bool = False,
    ) -> Dict[str, Any]:
        self._ensure_initialized()
        assert self._settings_mgr is not None
        assert self._presence is not None

        settings = self._settings_mgr.current
        self._frontend_last_report_mono = time.monotonic()
        clean_id = str(app_id or "").strip()
        clean_title = str(title or "").strip()

        # Fast-path no-op when state already matches and no pending transition is open
        cur = self._presence.current_game
        if self._pending_app_report is None:
            if not clean_id or not clean_title:
                if (
                    cur is None
                    and self._presence.last_sync_ok
                    and (not settings.report_home_menu or self._presence._last_payload is not None)
                ):
                    return {"ok": True, "presence": self._presence.get_status(settings)}
            elif (
                cur is not None
                and cur.app_id == clean_id
                and cur.title == clean_title
                and cur.is_private == bool(is_private)
                and self._presence.last_sync_ok
                and self._ipc is not None
                and self._ipc.connected
            ):
                return {"ok": True, "presence": self._presence.get_status(settings)}

        # In live Decky sessions, coalesce rapid open/close/switch bursts inside a
        # fixed non-resetting window (default 5.0s) so spamming launches/closes can
        # never trigger IPC races or rate-limit bugs.
        if self._running and self._app_change_debounce_sec > 0.0:
            self._pending_app_report = {
                "app_id": clean_id,
                "title": clean_title,
                "is_steam_game": bool(is_steam_game),
                "icon_url": icon_url or "",
                "is_private": bool(is_private),
            }
            if self._app_change_task is None or self._app_change_task.done():
                delay = self._app_change_debounce_sec

                async def _flush_window() -> None:
                    try:
                        await asyncio.sleep(delay)
                        pending = self._pending_app_report
                        self._pending_app_report = None
                        if pending is not None and self._running:
                            await self._apply_app_report(**pending)
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        self._logger.debug("App change debounce flush warning: %s", exc)

                self._app_change_task = asyncio.create_task(
                    _flush_window(), name="ddi-app-change-window"
                )
            return {
                "ok": True,
                "pending": True,
                "presence": self._presence.get_status(settings),
            }

        ok = await self._apply_app_report(
            app_id=clean_id,
            title=clean_title,
            is_steam_game=bool(is_steam_game),
            icon_url=icon_url or "",
            is_private=bool(is_private),
        )
        return {"ok": ok, "presence": self._presence.get_status(settings)}

    async def send_test_notification(self) -> Dict[str, Any]:
        self._ensure_initialized()
        assert self._settings_mgr is not None
        settings = self._settings_mgr.current
        if not settings.notifications_enabled:
            return {
                "ok": False,
                "message": "Activa primero las notificaciones en Modo Juego.",
            }
        notif = DiscordNotification(
            id=int(time.time()) % 100000,
            title="Discord · Prueba silenciosa",
            body="Así aparecerán tus notificaciones de Discord en Modo Juego (sin sonido).",
            app_name="Discord",
            timestamp=int(time.time()),
        )
        await self._on_discord_notification(notif)
        return {"ok": True}

    # --- Flatpak Discord Auto-Installer Methods ---

    async def install_discord_flatpak(self) -> Dict[str, Any]:
        self._ensure_initialized()
        assert self._flatpak_installer is not None
        return await self._flatpak_installer.start()

    async def cancel_discord_flatpak_install(self) -> Dict[str, Any]:
        self._ensure_initialized()
        assert self._flatpak_installer is not None
        await self._flatpak_installer.cancel()
        return {"ok": True, "installer": self._flatpak_installer.get_status()}

    # --- GitHub Releases Self-Updater Methods ---

    async def check_for_updates(self, include_prereleases: Optional[bool] = None) -> Dict[str, Any]:
        self._ensure_initialized()
        assert self._updater is not None
        assert self._settings_mgr is not None
        use_pre = (
            self._settings_mgr.current.include_prereleases
            if include_prereleases is None
            else bool(include_prereleases)
        )
        return await self._updater.check_for_updates(include_prereleases=use_pre)

    async def install_latest_update(
        self, include_prereleases: Optional[bool] = None, force: bool = False
    ) -> Dict[str, Any]:
        self._ensure_initialized()
        assert self._updater is not None
        assert self._settings_mgr is not None
        use_pre = (
            self._settings_mgr.current.include_prereleases
            if include_prereleases is None
            else bool(include_prereleases)
        )
        return await self._updater.install_latest_update(
            include_prereleases=use_pre, force=bool(force)
        )
