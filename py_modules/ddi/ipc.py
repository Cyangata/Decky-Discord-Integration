"""
Zero-dependency asyncio Discord Local IPC client.

Supports Flatpak sandbox sockets (Discover / Bazaar), native Linux sockets,
Snap sockets, and future Discord Phoenix socket layouts.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import pwd
import stat
import struct
import uuid
from typing import Any, Dict, List, Optional, Tuple

from .settings import is_safe_ipc_socket_path


OP_HANDSHAKE = 0
OP_FRAME = 1
OP_CLOSE = 2
OP_PING = 3
OP_PONG = 4

MAX_FRAME_BYTES = 1024 * 1024  # 1 MiB defensive bound against corrupted frames


class DiscordIPCError(Exception):
    """Raised when Discord Local IPC communication fails."""


def discover_ipc_sockets(
    custom_path: str = "",
    xdg_runtime_dir: Optional[str] = None,
    tmp_dir: str = "/tmp",
) -> List[str]:
    """
    Return existing Unix domain sockets matching Discord Local IPC conventions.

    Search priority:
      1. Explicit user/Phoenix custom override path (if configured)
      2. Flatpak sandbox runtime directories (Stable, PTB, Canary)
      3. Standard XDG_RUNTIME_DIR (native & Discord Phoenix / RPC bridges)
      4. Snap runtime directory
      5. /tmp fallback
    """
    candidates: List[str] = []
    seen = set()

    def _add(path: str) -> None:
        if path and path not in seen:
            seen.add(path)
            candidates.append(path)

    if custom_path and is_safe_ipc_socket_path(custom_path):
        _add(os.path.abspath(os.path.expanduser(custom_path)))

    runtime_dirs: List[str] = []

    def _add_rdir(d: Optional[str]) -> None:
        if d and d not in runtime_dirs:
            runtime_dirs.append(d)

    if xdg_runtime_dir is not None:
        _add_rdir(xdg_runtime_dir)
    else:
        _add_rdir(os.environ.get("XDG_RUNTIME_DIR"))
        _add_rdir(f"/run/user/{os.getuid()}")
        decky_user = os.environ.get("DECKY_USER", "").strip()
        if decky_user:
            try:
                _add_rdir(f"/run/user/{pwd.getpwnam(decky_user).pw_uid}")
            except KeyError:
                pass
        _add_rdir("/run/user/1000")

    search_dirs: List[str] = []
    for runtime_dir in runtime_dirs:
        search_dirs.extend(
            [
                os.path.join(runtime_dir, "app", "com.discordapp.Discord"),
                os.path.join(runtime_dir, "app", "com.discordapp.DiscordPTB"),
                os.path.join(runtime_dir, "app", "com.discordapp.DiscordCanary"),
                runtime_dir,
                os.path.join(runtime_dir, "snap.discord"),
            ]
        )
    if tmp_dir:
        search_dirs.append(tmp_dir)

    for directory in search_dirs:
        if not os.path.isdir(directory):
            continue
        for idx in range(10):
            _add(os.path.join(directory, f"discord-ipc-{idx}"))

    existing: List[str] = []
    for path in candidates:
        try:
            st = os.stat(path)
            if stat.S_ISSOCK(st.st_mode):
                existing.append(path)
        except OSError:
            continue
    return existing


class DiscordIPCClient:
    """Asyncio Unix-socket client for Discord's local IPC protocol (v1)."""

    def __init__(
        self,
        client_id: str,
        custom_socket_path: str = "",
        timeout: float = 5.0,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self.client_id = str(client_id)
        self.custom_socket_path = custom_socket_path
        self.timeout = timeout
        self.logger = logger or logging.getLogger("ddi.ipc")

        self._reader: Optional[asyncio.StreamReader] = None
        self._writer: Optional[asyncio.StreamWriter] = None
        self._socket_path: Optional[str] = None
        self._lock = asyncio.Lock()
        self._connected = False
        self._last_error: Optional[str] = None
        self._user_info: Optional[Dict[str, Any]] = None

    @property
    def connected(self) -> bool:
        return self._connected and self._writer is not None and not self._writer.is_closing()

    @property
    def socket_path(self) -> Optional[str]:
        return self._socket_path

    @property
    def last_error(self) -> Optional[str]:
        return self._last_error

    @property
    def user_info(self) -> Optional[Dict[str, Any]]:
        return self._user_info

    def update_config(self, client_id: str, custom_socket_path: str = "") -> bool:
        """Update client_id or socket override; returns True if reconnect is needed."""
        changed = (
            str(client_id) != self.client_id
            or custom_socket_path != self.custom_socket_path
        )
        self.client_id = str(client_id)
        self.custom_socket_path = custom_socket_path
        return changed

    @staticmethod
    def encode_frame(opcode: int, payload: Dict[str, Any]) -> bytes:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        return struct.pack("<II", opcode, len(body)) + body

    async def _read_frame(self) -> Tuple[int, Dict[str, Any]]:
        if self._reader is None:
            raise DiscordIPCError("IPC reader not initialized")
        header = await asyncio.wait_for(self._reader.readexactly(8), timeout=self.timeout)
        opcode, length = struct.unpack("<II", header)
        if length > MAX_FRAME_BYTES:
            raise DiscordIPCError(f"Frame length {length} exceeds safety bound")
        raw = await asyncio.wait_for(self._reader.readexactly(length), timeout=self.timeout)
        try:
            data = json.loads(raw.decode("utf-8")) if raw else {}
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise DiscordIPCError(f"Malformed IPC JSON frame: {exc}") from exc
        return opcode, data

    async def _write_frame(self, opcode: int, payload: Dict[str, Any]) -> None:
        if self._writer is None or self._writer.is_closing():
            raise DiscordIPCError("IPC writer not connected")
        self._writer.write(self.encode_frame(opcode, payload))
        await asyncio.wait_for(self._writer.drain(), timeout=self.timeout)

    async def connect(
        self,
        xdg_runtime_dir: Optional[str] = None,
        tmp_dir: str = "/tmp",
    ) -> bool:
        async with self._lock:
            if self.connected:
                return True
            await self._close_unlocked()

            if not self.client_id or not self.client_id.isdigit():
                self._last_error = (
                    "Falta configurar tu Discord Application Client ID en Ajustes avanzados "
                    "(crea una app gratis en discord.com/developers/applications)."
                )
                return False

            sockets = discover_ipc_sockets(
                custom_path=self.custom_socket_path,
                xdg_runtime_dir=xdg_runtime_dir,
                tmp_dir=tmp_dir,
            )
            if not sockets:
                self._last_error = (
                    "Asegúrate de haber iniciado sesión en Discord en Modo Escritorio "
                    "y espera unos segundos tras abrirlo."
                )
                return False

            for path in sockets:
                try:
                    reader, writer = await asyncio.wait_for(
                        asyncio.open_unix_connection(path),
                        timeout=self.timeout,
                    )
                    self._reader = reader
                    self._writer = writer
                    self._socket_path = path

                    await self._write_frame(
                        OP_HANDSHAKE, {"v": 1, "client_id": self.client_id}
                    )
                    op, response = await self._read_frame()
                    if op == OP_CLOSE:
                        code = response.get("code")
                        msg = response.get("message", "Handshake rejected by Discord")
                        if code == 4000 or "invalid client id" in str(msg).lower():
                            self._last_error = (
                                "Client ID inválido (código 4000). Configura un Discord Application ID "
                                "real en Ajustes avanzados (discord.com/developers/applications)."
                            )
                            await self._close_unlocked()
                            return False
                        raise DiscordIPCError(f"Discord cerró IPC ({code}): {msg}")
                    if op != OP_FRAME or response.get("evt") == "ERROR":
                        err_data = response.get("data", {})
                        msg = (
                            err_data.get("message")
                            if isinstance(err_data, dict)
                            else str(response)
                        )
                        raise DiscordIPCError(msg or "Unexpected handshake response")

                    data = response.get("data", {})
                    if isinstance(data, dict) and isinstance(data.get("user"), dict):
                        self._user_info = data["user"]
                    self._connected = True
                    self._last_error = None
                    self.logger.info("Connected to Discord IPC at %s", path)
                    return True
                except Exception as exc:
                    self._last_error = f"{exc}"
                    self.logger.debug("IPC connect failed on %s: %s", path, exc)
                    await self._close_unlocked()

            return False

    async def _close_unlocked(self) -> None:
        self._connected = False
        self._socket_path = None
        if self._writer is not None:
            try:
                if not self._writer.is_closing():
                    self._writer.close()
                await asyncio.wait_for(self._writer.wait_closed(), timeout=1.0)
            except Exception:
                try:
                    self._writer.transport.abort()
                except Exception:
                    pass
        self._reader = None
        self._writer = None

    async def close(self) -> None:
        async with self._lock:
            if self._writer is not None and not self._writer.is_closing():
                try:
                    await self._write_frame(OP_CLOSE, {})
                except Exception:
                    pass
            await self._close_unlocked()

    async def request(self, cmd: str, args: Dict[str, Any]) -> Dict[str, Any]:
        """Send a framed RPC command and wait for its matching nonce response."""
        async with self._lock:
            if not self.connected:
                raise DiscordIPCError("Not connected to Discord IPC")

            nonce = str(uuid.uuid4())
            payload = {"cmd": cmd, "args": args, "nonce": nonce}
            try:
                await self._write_frame(OP_FRAME, payload)
                # Read frames until matching nonce (handling unsolicited PINGs safely)
                for _ in range(10):
                    op, resp = await self._read_frame()
                    if op == OP_PING:
                        await self._write_frame(OP_PONG, resp)
                        continue
                    if op == OP_CLOSE:
                        await self._close_unlocked()
                        raise DiscordIPCError(resp.get("message", "Discord closed IPC"))
                    if resp.get("nonce") == nonce:
                        if resp.get("evt") == "ERROR":
                            err = resp.get("data", {})
                            msg = err.get("message") if isinstance(err, dict) else str(err)
                            raise DiscordIPCError(f"{cmd} error: {msg}")
                        return resp
                raise DiscordIPCError(f"Timed out waiting for response to {cmd}")
            except Exception as exc:
                self._last_error = str(exc)
                await self._close_unlocked()
                raise DiscordIPCError(str(exc)) from exc

    async def set_activity(
        self, activity: Optional[Dict[str, Any]], pid: Optional[int] = None
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {"pid": pid or os.getpid()}
        if activity is not None:
            args["activity"] = activity
        return await self.request("SET_ACTIVITY", args)

    async def ping(self) -> bool:
        """Lightweight liveness check over the existing socket."""
        async with self._lock:
            if not self.connected:
                return False
            try:
                nonce = str(uuid.uuid4())
                await self._write_frame(OP_PING, {"nonce": nonce})
                op, _ = await self._read_frame()
                if op in (OP_PONG, OP_FRAME):
                    return True
                if op == OP_CLOSE:
                    await self._close_unlocked()
                    return False
                return True
            except Exception as exc:
                self._last_error = str(exc)
                await self._close_unlocked()
                return False
