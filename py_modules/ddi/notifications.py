"""
Zero-dependency D-Bus notification interceptor for Steam Gaming Mode.

Dual-channel pure-Python D-Bus architecture (SteamOS & Bazzite compatible):
  1. Owner connection (`_run_owner_loop`):
     - Fast boot retry (150ms during first 10s) so we claim
       `org.freedesktop.Notifications` immediately after `dbus-broker` starts
       (before `steam_notif_daemon` or Discord).
     - Uses `DBUS_NAME_FLAG_DO_NOT_QUEUE` so it NEVER fights KDE Plasma / GNOME
       in Desktop Mode.
     - Independently claims `org.kde.StatusNotifierWatcher` (`DO_NOT_QUEUE`) with
       full `Properties.Get` & `Properties.GetAll` responses so Electron Discord's
       `--start-minimized` hides its headless window and stays unfocused (ensuring
       Discord emits desktop notifications for every DM and server mention).
     - Subscribes to `NameOwnerChanged` so if `org.freedesktop.Notifications` was
       temporarily held (e.g. `plasmashell` exiting during Desktop -> Gaming),
       we automatically take ownership the instant it is released.
  2. Pure-Python `BecomeMonitor` connection (`_run_monitor_loop`):
     - Runs in parallel on a dedicated D-Bus socket using the standard
       `org.freedesktop.DBus.Monitoring.BecomeMonitor` interface (supported by
       both `dbus-broker` and `dbus-daemon`, zero external subprocesses, zero
       stdout buffering lag).
     - Always listens for `org.freedesktop.portal.Notification.AddNotification`
       (catches Discord Phoenix and any Flatpak build using XDG Portal).
     - Also listens for `org.freedesktop.Notifications.Notify` whenever another
       daemon (e.g. `steam_notif_daemon` if plugin was enabled mid-session) owns
       `org.freedesktop.Notifications`.
     - Falls back to `dbus-monitor` (with idle-flush) only if `BecomeMonitor`
       itself is rejected by the bus.

All forwarded notifications are strictly filtered to Discord, sanitized,
deduplicated, rate-limited, and marked silent & non-interactive for Steam
Gaming Mode toasts.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, asdict
import html
import logging
import os
import re
import shutil
import socket
import struct
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from . import __version__


DBUS_LITTLE_ENDIAN = ord("l")
DBUS_BIG_ENDIAN = ord("B")

MSG_TYPE_METHOD_CALL = 1
MSG_TYPE_METHOD_RETURN = 2
MSG_TYPE_ERROR = 3
MSG_TYPE_SIGNAL = 4

HDR_PATH = 1
HDR_INTERFACE = 2
HDR_MEMBER = 3
HDR_ERROR_NAME = 4
HDR_REPLY_SERIAL = 5
HDR_DESTINATION = 6
HDR_SENDER = 7
HDR_SIGNATURE = 8

REQUEST_NAME_FLAG_DO_NOT_QUEUE = 0x4
REQUEST_NAME_REPLY_PRIMARY_OWNER = 1
REQUEST_NAME_REPLY_EXISTS = 3
REQUEST_NAME_REPLY_ALREADY_OWNER = 4

MAX_DBUS_FIELDS_BYTES = 64 * 1024       # 64 KiB header cap
MAX_DBUS_BODY_BYTES = 2 * 1024 * 1024   # 2 MiB notification body cap
MAX_SENDER_CACHE_ENTRIES = 128

DISCORD_APP_TOKENS = (
    "discord",
    "com.discordapp.discord",
    "discordptb",
    "discordcanary",
    "discord phoenix",
)

_CALL_EXACT_PREFIX_RE = re.compile(
    r"^(?:incoming call|llamada entrante|llamando|calling|"
    r"chamada recebida|appel entrant|eingehender anruf|chiamata in arrivo)\b",
    re.IGNORECASE,
)
_CALL_PHRASE_RE = re.compile(
    r"\b(?:is calling|te est[aá] llamando|est[aá] llamando|"
    r"started a call|inici[oó] una llamada|ha iniciado una llamada|"
    r"est[aá] ligando|vous appelle|ruft (?:dich )?an|ti sta chiamando)\b",
    re.IGNORECASE,
)

NOTIFICATIONS_INTROSPECT_XML = """<!DOCTYPE node PUBLIC "-//freedesktop//DTD D-BUS Object Introspection 1.0//EN"
"http://www.freedesktop.org/standards/dbus/1.0/introspect.dtd">
<node>
  <interface name="org.freedesktop.Notifications">
    <method name="GetCapabilities"><arg name="capabilities" type="as" direction="out"/></method>
    <method name="Notify">
      <arg name="app_name" type="s" direction="in"/>
      <arg name="replaces_id" type="u" direction="in"/>
      <arg name="app_icon" type="s" direction="in"/>
      <arg name="summary" type="s" direction="in"/>
      <arg name="body" type="s" direction="in"/>
      <arg name="actions" type="as" direction="in"/>
      <arg name="hints" type="a{sv}" direction="in"/>
      <arg name="expire_timeout" type="i" direction="in"/>
      <arg name="id" type="u" direction="out"/>
    </method>
    <method name="CloseNotification"><arg name="id" type="u" direction="in"/></method>
    <method name="GetServerInformation">
      <arg name="name" type="s" direction="out"/>
      <arg name="vendor" type="s" direction="out"/>
      <arg name="version" type="s" direction="out"/>
      <arg name="spec_version" type="s" direction="out"/>
    </method>
  </interface>
</node>"""

SNI_WATCHER_INTROSPECT_XML = """<!DOCTYPE node PUBLIC "-//freedesktop//DTD D-BUS Object Introspection 1.0//EN"
"http://www.freedesktop.org/standards/dbus/1.0/introspect.dtd">
<node>
  <interface name="org.kde.StatusNotifierWatcher">
    <method name="RegisterStatusNotifierItem"><arg name="service" type="s" direction="in"/></method>
    <method name="RegisterStatusNotifierHost"><arg name="service" type="s" direction="in"/></method>
    <property name="RegisteredStatusNotifierItems" type="as" access="read"/>
    <property name="IsStatusNotifierHostRegistered" type="b" access="read"/>
    <property name="ProtocolVersion" type="i" access="read"/>
  </interface>
</node>"""


@dataclass
class DiscordNotification:
    id: int
    title: str
    body: str
    app_name: str
    timestamp: int
    is_call: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def is_incoming_call_notification(
    summary: str,
    body: str,
    hints: Optional[Dict[str, Any]] = None,
) -> bool:
    """
    Detect incoming Discord private or group call notifications across common
    locales so Gaming Mode clearly informs the user to check mobile or Desktop Mode.
    """
    if hints:
        category = str(hints.get("category", "")).strip().lower()
        if "call" in category:
            return True
    clean_summary = sanitize_notification_text(summary, max_len=120)
    clean_body = sanitize_notification_text(body, max_len=160)
    if _CALL_EXACT_PREFIX_RE.search(clean_body) or _CALL_EXACT_PREFIX_RE.search(clean_summary):
        return True
    # Discord's system call strings are short; avoid false positives on long chat messages
    if len(clean_body) <= 90 and _CALL_PHRASE_RE.search(clean_body):
        return True
    if len(clean_summary) <= 90 and _CALL_PHRASE_RE.search(clean_summary):
        return True
    return False


def is_discord_notification(
    app_name: str,
    hints: Optional[Dict[str, Any]] = None,
    app_icon: str = "",
) -> bool:
    """Strictly match notifications emitted by Discord (classic, Flatpak, or Phoenix)."""
    low_name = (app_name or "").strip().lower()
    if any(tok in low_name for tok in DISCORD_APP_TOKENS):
        return True
    low_icon = (app_icon or "").strip().lower()
    if any(tok in low_icon for tok in DISCORD_APP_TOKENS):
        return True
    if hints:
        for key in ("desktop-entry", "sender-pid", "category", "x-kde-originname"):
            val = str(hints.get(key, "")).strip().lower()
            if any(tok in val for tok in DISCORD_APP_TOKENS):
                return True
    return False


def is_pid_discord_process(pid: int, proc_root: str = "/proc") -> bool:
    """Inspect /proc/<pid> cmdline & cgroup to identify Discord or its Flatpak dbus proxy."""
    if pid <= 0:
        return False
    for filename in ("cmdline", "cgroup", "comm"):
        path = os.path.join(proc_root, str(pid), filename)
        try:
            with open(path, "rb") as fh:
                raw = fh.read(4096)
        except OSError:
            continue
        text = raw.replace(b"\x00", b" ").decode("utf-8", errors="ignore").lower()
        if any(tok in text for tok in DISCORD_APP_TOKENS):
            return True
    return False


def read_pid_comm(pid: int, proc_root: str = "/proc") -> str:
    """Read short process name from /proc/<pid>/comm for diagnostic logging."""
    if pid <= 0:
        return "unknown"
    try:
        with open(os.path.join(proc_root, str(pid), "comm"), "r", encoding="utf-8", errors="ignore") as fh:
            return fh.read().strip() or "unknown"
    except OSError:
        return "unknown"


def sanitize_notification_text(text: str, max_len: int = 180) -> str:
    """Strip HTML/Pango markup and control characters for clean Steam toasts."""
    cleaned = html.unescape(text or "")
    cleaned = re.sub(r"<[^>]+>", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 1].rstrip() + "…"
    return cleaned


def parse_dbus_session_address(address: str) -> Optional[Tuple[str, str]]:
    """
    Parse DBUS_SESSION_BUS_ADDRESS (e.g. 'unix:path=/run/user/1000/bus' or
    'unix:abstract=/tmp/dbus-xxxx'). Returns ('path'|'abstract', target).
    """
    if not address:
        return None
    for transport in address.split(";"):
        transport = transport.strip()
        if not transport.startswith("unix:"):
            continue
        params = {}
        for item in transport[5:].split(","):
            if "=" in item:
                k, v = item.split("=", 1)
                params[k.strip()] = v.strip()
        if "path" in params:
            return ("path", params["path"])
        if "abstract" in params:
            return ("abstract", "\x00" + params["abstract"])
    return None


# --- Minimal Pure-Python D-Bus Binary Wire Protocol Codec ---

def _pad_len(current: int, align: int) -> int:
    rem = current % align
    return 0 if rem == 0 else (align - rem)


class DBusWriter:
    """Little-endian D-Bus wire binary serializer."""

    def __init__(self) -> None:
        self.buf = bytearray()

    def align(self, boundary: int) -> None:
        pad = _pad_len(len(self.buf), boundary)
        if pad:
            self.buf.extend(b"\x00" * pad)

    def write_byte(self, val: int) -> None:
        self.buf.append(val & 0xFF)

    def write_uint32(self, val: int) -> None:
        self.align(4)
        self.buf.extend(struct.pack("<I", val))

    def write_string(self, text: str) -> None:
        raw = text.encode("utf-8")
        self.write_uint32(len(raw))
        self.buf.extend(raw)
        self.buf.append(0)

    def write_object_path(self, path: str) -> None:
        self.write_string(path)

    def write_signature(self, sig: str) -> None:
        raw = sig.encode("ascii")
        self.write_byte(len(raw))
        self.buf.extend(raw)
        self.buf.append(0)

    def write_bool(self, val: bool) -> None:
        self.write_uint32(1 if val else 0)

    def write_int32(self, val: int) -> None:
        self.align(4)
        self.buf.extend(struct.pack("<i", val))

    def write_string_array(self, items: List[str]) -> None:
        sub = DBusWriter()
        for item in items:
            sub.write_string(item)
        self.write_uint32(len(sub.buf))
        self.align(4)
        self.buf.extend(sub.buf)

    def write_variant(self, sig: str, value: Any) -> None:
        self.write_signature(sig)
        if sig == "b":
            self.write_bool(bool(value))
        elif sig == "i":
            self.write_int32(int(value))
        elif sig == "u":
            self.write_uint32(int(value))
        elif sig == "s":
            self.write_string(str(value))
        elif sig == "as":
            self.write_string_array(list(value))
        else:
            raise ValueError(f"Unsupported variant signature: {sig}")

    def write_variant_dict(self, entries: Dict[str, Tuple[str, Any]]) -> None:
        """Serialize a D-Bus `a{sv}` dictionary with proper 8-byte dict-entry alignment."""
        sub = DBusWriter()
        for key, (sig, val) in entries.items():
            sub.align(8)
            sub.write_string(key)
            sub.write_variant(sig, val)
        self.write_uint32(len(sub.buf))
        self.align(8)
        self.buf.extend(sub.buf)


class DBusReader:
    """Endian-aware D-Bus binary wire deserializer."""

    def __init__(self, data: bytes, endian: int = DBUS_LITTLE_ENDIAN) -> None:
        self.data = data
        self.pos = 0
        self.bo = "<" if endian == DBUS_LITTLE_ENDIAN else ">"

    def align(self, boundary: int) -> None:
        pad = _pad_len(self.pos, boundary)
        self.pos += pad

    def read_byte(self) -> int:
        val = self.data[self.pos]
        self.pos += 1
        return val

    def read_bool(self) -> bool:
        return bool(self.read_uint32())

    def read_int16(self) -> int:
        self.align(2)
        val = struct.unpack_from(f"{self.bo}h", self.data, self.pos)[0]
        self.pos += 2
        return val

    def read_uint16(self) -> int:
        self.align(2)
        val = struct.unpack_from(f"{self.bo}H", self.data, self.pos)[0]
        self.pos += 2
        return val

    def read_int32(self) -> int:
        self.align(4)
        val = struct.unpack_from(f"{self.bo}i", self.data, self.pos)[0]
        self.pos += 4
        return val

    def read_uint32(self) -> int:
        self.align(4)
        val = struct.unpack_from(f"{self.bo}I", self.data, self.pos)[0]
        self.pos += 4
        return val

    def read_int64(self) -> int:
        self.align(8)
        val = struct.unpack_from(f"{self.bo}q", self.data, self.pos)[0]
        self.pos += 8
        return val

    def read_uint64(self) -> int:
        self.align(8)
        val = struct.unpack_from(f"{self.bo}Q", self.data, self.pos)[0]
        self.pos += 8
        return val

    def read_double(self) -> float:
        self.align(8)
        val = struct.unpack_from(f"{self.bo}d", self.data, self.pos)[0]
        self.pos += 8
        return val

    def read_string(self) -> str:
        length = self.read_uint32()
        raw = self.data[self.pos : self.pos + length]
        self.pos += length + 1  # trailing NUL
        return raw.decode("utf-8", errors="replace")

    def read_signature(self) -> str:
        length = self.read_byte()
        raw = self.data[self.pos : self.pos + length]
        self.pos += length + 1
        return raw.decode("ascii", errors="replace")

    def _split_first_type(self, sig: str) -> Tuple[str, str]:
        ch = sig[0]
        if ch == "a":
            elem, rest = self._split_first_type(sig[1:])
            return ("a" + elem, rest)
        if ch in ("(", "{"):
            close = ")" if ch == "(" else "}"
            depth = 0
            for idx, c in enumerate(sig):
                if c == ch:
                    depth += 1
                elif c == close:
                    depth -= 1
                    if depth == 0:
                        return (sig[: idx + 1], sig[idx + 1 :])
        return (ch, sig[1:])

    def _alignment_of(self, single_sig: str) -> int:
        c = single_sig[0]
        if c in ("y", "g", "v"):
            return 1
        if c in ("n", "q"):
            return 2
        if c in ("b", "i", "u", "s", "o", "a", "h"):
            return 4
        if c in ("x", "t", "d", "(", "{"):
            return 8
        return 1

    def read_value(self, single_sig: str) -> Any:
        c = single_sig[0]
        if c == "y":
            return self.read_byte()
        if c == "b":
            return self.read_bool()
        if c == "n":
            return self.read_int16()
        if c == "q":
            return self.read_uint16()
        if c in ("i", "h"):
            return self.read_int32()
        if c == "u":
            return self.read_uint32()
        if c == "x":
            return self.read_int64()
        if c == "t":
            return self.read_uint64()
        if c == "d":
            return self.read_double()
        if c in ("s", "o"):
            return self.read_string()
        if c == "g":
            return self.read_signature()
        if c == "v":
            var_sig = self.read_signature()
            return self.read_value(var_sig)
        if c == "a":
            elem_sig = single_sig[1:]
            byte_len = self.read_uint32()
            self.align(self._alignment_of(elem_sig))
            end_pos = self.pos + byte_len
            if elem_sig == "y":
                # Fast O(1) slice for byte arrays (e.g. Discord avatar image-data)
                raw_bytes = self.data[self.pos : end_pos]
                self.pos = end_pos
                return raw_bytes
            if elem_sig.startswith("{") and elem_sig.endswith("}"):
                inner = elem_sig[1:-1]
                k_sig, v_sig = self._split_first_type(inner)
                result_dict: Dict[Any, Any] = {}
                while self.pos < end_pos:
                    self.align(8)
                    k = self.read_value(k_sig)
                    v = self.read_value(v_sig)
                    result_dict[k] = v
                return result_dict
            result_list: List[Any] = []
            while self.pos < end_pos:
                result_list.append(self.read_value(elem_sig))
            return result_list
        if c == "(" and single_sig.endswith(")"):
            self.align(8)
            inner = single_sig[1:-1]
            items = []
            while inner:
                part, inner = self._split_first_type(inner)
                items.append(self.read_value(part))
            return tuple(items)
        raise ValueError(f"Unsupported D-Bus type signature: {single_sig}")

    def read_signature_values(self, full_sig: str) -> List[Any]:
        values: List[Any] = []
        rest = full_sig
        while rest:
            part, rest = self._split_first_type(rest)
            values.append(self.read_value(part))
        return values


def build_dbus_message(
    msg_type: int,
    serial: int,
    headers: List[Tuple[int, str, Any]],
    body: bytes = b"",
    flags: int = 0,
) -> bytes:
    """Encode a complete D-Bus message frame (header + aligned body)."""
    hdr_fields = DBusWriter()
    for code, sig, value in headers:
        hdr_fields.align(8)
        hdr_fields.write_byte(code)
        hdr_fields.write_signature(sig)
        if sig in ("s", "o"):
            hdr_fields.write_string(str(value))
        elif sig == "g":
            hdr_fields.write_signature(str(value))
        elif sig == "u":
            hdr_fields.write_uint32(int(value))
        else:
            raise ValueError(f"Unsupported header variant signature: {sig}")

    out = DBusWriter()
    out.write_byte(DBUS_LITTLE_ENDIAN)
    out.write_byte(msg_type)
    out.write_byte(flags)
    out.write_byte(1)  # protocol version
    out.write_uint32(len(body))
    out.write_uint32(serial)
    out.write_uint32(len(hdr_fields.buf))
    out.buf.extend(hdr_fields.buf)
    out.align(8)
    out.buf.extend(body)
    return bytes(out.buf)


async def read_dbus_message(
    reader: asyncio.StreamReader,
) -> Tuple[int, int, Dict[int, Any], List[Any]]:
    """Read and parse one D-Bus message from an asyncio StreamReader with safety bounds."""
    fixed = await reader.readexactly(16)
    endian = fixed[0]
    if endian not in (DBUS_LITTLE_ENDIAN, DBUS_BIG_ENDIAN):
        raise ValueError(f"Invalid D-Bus endian marker: {endian!r}")
    bo = "<" if endian == DBUS_LITTLE_ENDIAN else ">"
    msg_type = fixed[1]
    body_len, serial, fields_len = struct.unpack_from(f"{bo}III", fixed, 4)

    if fields_len > MAX_DBUS_FIELDS_BYTES:
        raise ValueError(f"D-Bus header size {fields_len} exceeds safety bound")
    if body_len > MAX_DBUS_BODY_BYTES:
        raise ValueError(f"D-Bus body size {body_len} exceeds safety bound")

    header_pad = _pad_len(16 + fields_len, 8)
    fields_raw = await reader.readexactly(fields_len + header_pad)
    body_raw = await reader.readexactly(body_len) if body_len else b""

    hr = DBusReader(fields_raw[:fields_len], endian=endian)
    headers: Dict[int, Any] = {}
    while hr.pos < len(hr.data):
        hr.align(8)
        if hr.pos >= len(hr.data):
            break
        code = hr.read_byte()
        sig = hr.read_signature()
        headers[code] = hr.read_value(sig)

    body_values: List[Any] = []
    body_sig = headers.get(HDR_SIGNATURE, "")
    if body_raw and body_sig:
        try:
            br = DBusReader(body_raw, endian=endian)
            body_values = br.read_signature_values(body_sig)
        except Exception:
            body_values = []

    return (msg_type, serial, headers, body_values)


def parse_dbus_monitor_notify_block(block: str) -> Optional[Tuple[str, str, str]]:
    """
    Extract (app_name, summary, body) from a `dbus-monitor` captured block.
    Supports BOTH:
      - `org.freedesktop.Notifications.Notify` (positional strings)
      - `org.freedesktop.portal.Notification.AddNotification` (dict title/body)
    """
    unescape = lambda s: s.replace('\\"', '"').replace("\\n", "\n").replace("\\\\", "\\")

    if "member=AddNotification" in block:
        m_title = re.search(
            r'string\s+"title"\s+variant\s+string\s+"((?:\\.|[^"\\])*)"', block
        )
        m_body = re.search(
            r'string\s+"body"\s+variant\s+string\s+"((?:\\.|[^"\\])*)"', block
        )
        if not m_title and not m_body:
            return None
        title = unescape(m_title.group(1)) if m_title else "Discord"
        body = unescape(m_body.group(1)) if m_body else ""
        app_hint = "Discord" if any(t in block.lower() for t in DISCORD_APP_TOKENS) else ""
        return (app_hint, title, body)

    strings = re.findall(r'^\s*string\s+"((?:\\.|[^"\\])*)"', block, flags=re.MULTILINE)
    if len(strings) < 4:
        return None
    app_name = unescape(strings[0])
    app_icon = unescape(strings[1])
    if not app_name and any(t in app_icon.lower() for t in DISCORD_APP_TOKENS):
        app_name = "Discord"
    return (app_name, unescape(strings[2]), unescape(strings[3]))


NotificationCallback = Callable[[DiscordNotification], Awaitable[None]]


class NotificationBridge:
    """
    Bridges Discord D-Bus notifications into Steam Gaming Mode silent toasts
    with dual-channel reliability (direct owner + BecomeMonitor portal/fallback).
    """

    def __init__(
        self,
        on_notification: NotificationCallback,
        rate_limit_ms: int = 1200,
        bus_address: Optional[str] = None,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self._on_notification = on_notification
        self._rate_limit_ms = rate_limit_ms
        self._bus_address = bus_address
        self.logger = logger or logging.getLogger("ddi.notifications")

        self._enabled = False
        self._mode: str = "stopped"  # stopped | dbus_owner | dbus_monitor | unavailable
        self._owns_notifications = False
        self._owns_sni = False
        self._monitor_active = False

        self._owner_task: Optional[asyncio.Task[None]] = None
        self._monitor_task: Optional[asyncio.Task[None]] = None
        self._monitor_proc: Optional[asyncio.subprocess.Process] = None
        self._owner_writer: Optional[asyncio.StreamWriter] = None
        self._monitor_writer: Optional[asyncio.StreamWriter] = None
        self._ready_event: asyncio.Event = asyncio.Event()

        self._serial = 1
        self._next_notif_id = 1
        self._forwarded_count = 0
        self._last_emit_ts = 0.0
        self._last_fingerprint = ""
        self._last_error: Optional[str] = None
        self._started_mono: float = 0.0
        self._sender_discord_cache: Dict[str, bool] = {}

    def _next_serial(self) -> int:
        s = self._serial
        self._serial += 1
        return s

    def _update_mode(self) -> None:
        if not self._enabled:
            self._mode = "stopped"
        elif self._owns_notifications:
            self._mode = "dbus_owner"
            self._last_error = None
        elif self._monitor_active:
            self._mode = "dbus_monitor"
            self._last_error = None
        else:
            self._mode = "unavailable"

    def set_rate_limit_ms(self, rate_limit_ms: int) -> None:
        self._rate_limit_ms = max(250, int(rate_limit_ms))

    async def start(self) -> None:
        if self._enabled and self._owner_task and not self._owner_task.done():
            return
        self._enabled = True
        self._last_error = None
        self._owns_notifications = False
        self._owns_sni = False
        self._monitor_active = False
        self._started_mono = time.monotonic()
        self._ready_event = asyncio.Event()
        self._sender_discord_cache.clear()
        self._owner_task = asyncio.create_task(
            self._run_owner_loop(), name="ddi-notifications-owner"
        )
        self._monitor_task = asyncio.create_task(
            self._run_monitor_loop(), name="ddi-notifications-monitor"
        )

    async def wait_until_ready(self, timeout: float = 5.0) -> bool:
        """
        Wait until NotificationBridge completes its initial D-Bus claim/setup so
        Flatpak Discord starts with Notifications + StatusNotifierWatcher already active.
        """
        if not self._enabled:
            return False
        try:
            await asyncio.wait_for(self._ready_event.wait(), timeout=timeout)
            return True
        except asyncio.TimeoutError:
            return False

    async def stop(self) -> None:
        self._enabled = False
        monitor = self._monitor_proc
        if monitor and monitor.returncode is None:
            try:
                monitor.terminate()
            except OSError:
                pass
        for w in (self._owner_writer, self._monitor_writer):
            if w and not w.is_closing():
                try:
                    w.close()
                except Exception:
                    pass
        tasks = [t for t in (self._owner_task, self._monitor_task) if t is not None]
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._owner_task = None
        self._monitor_task = None

        if monitor and monitor.returncode is None:
            try:
                await asyncio.wait_for(monitor.wait(), timeout=1.0)
            except asyncio.TimeoutError:
                try:
                    monitor.kill()
                    await asyncio.wait_for(monitor.wait(), timeout=1.0)
                except Exception:
                    pass
        self._monitor_proc = None
        self._owner_writer = None
        self._monitor_writer = None
        self._owns_notifications = False
        self._owns_sni = False
        self._monitor_active = False
        self._sender_discord_cache.clear()
        self._mode = "stopped"

    async def _maybe_forward(
        self,
        app_name: str,
        summary: str,
        body: str,
        hints: Optional[Dict[str, Any]] = None,
        app_icon: str = "",
        force_discord: bool = False,
    ) -> bool:
        if not self._enabled:
            return False
        matched = force_discord or is_discord_notification(
            app_name, hints, app_icon=app_icon
        )
        self.logger.info(
            "D-Bus notification received (app=%r, icon=%r, matched_discord=%s)",
            app_name,
            app_icon[:48] if app_icon else "",
            matched,
        )
        if not matched:
            return False

        # Detect incoming Discord calls (private or group) and show a clear non-confusing notice
        incoming_call = is_incoming_call_notification(summary, body, hints)
        if incoming_call:
            caller = sanitize_notification_text(summary or "Discord", max_len=48)
            if not caller or _CALL_EXACT_PREFIX_RE.search(caller):
                clean_title = "Llamada entrante de Discord"
            else:
                clean_title = sanitize_notification_text(f"Llamada · {caller}", max_len=64)
            clean_body = (
                "No se puede contestar en Modo Juego. "
                "Revisa Discord en tu móvil o Modo Escritorio."
            )
        else:
            # Truncate cleanly so Steam's Gaming Mode toast never overflows or breaks UI
            clean_title = sanitize_notification_text(summary or "Discord", max_len=64)
            clean_body = sanitize_notification_text(body or "", max_len=110)
        if not clean_title and not clean_body:
            return False

        now = time.monotonic()
        fingerprint = f"{'call' if incoming_call else 'msg'}|{clean_title}|{clean_body}"
        if (
            fingerprint == self._last_fingerprint
            and (now - self._last_emit_ts) * 1000.0 < max(self._rate_limit_ms, 2500)
        ):
            return False
        if (now - self._last_emit_ts) * 1000.0 < self._rate_limit_ms:
            return False

        self._last_emit_ts = now
        self._last_fingerprint = fingerprint
        self._forwarded_count += 1
        notif_id = self._next_notif_id
        self._next_notif_id += 1

        notif = DiscordNotification(
            id=notif_id,
            title=clean_title or "Discord",
            body=clean_body,
            app_name=app_name or "Discord",
            timestamp=int(time.time()),
            is_call=incoming_call,
        )
        try:
            await self._on_notification(notif)
            return True
        except Exception as exc:
            self.logger.warning("Notification emit callback error: %s", exc)
            return False

    async def _open_session_bus(self) -> Tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        addr = self._bus_address or os.environ.get("DBUS_SESSION_BUS_ADDRESS")
        if not addr:
            addr = f"unix:path=/run/user/{os.getuid()}/bus"
        parsed = parse_dbus_session_address(addr)
        if not parsed:
            raise RuntimeError(f"Unsupported D-Bus session bus address: {addr}")
        kind, target = parsed
        if kind == "path":
            return await asyncio.open_unix_connection(target)
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.setblocking(False)
        loop = asyncio.get_running_loop()
        await loop.sock_connect(sock, target)
        return await asyncio.open_unix_connection(sock=sock)

    async def _sasl_auth(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        uid_hex = str(os.getuid()).encode("ascii").hex().encode("ascii")
        writer.write(b"\x00AUTH EXTERNAL " + uid_hex + b"\r\n")
        await writer.drain()
        line = await asyncio.wait_for(reader.readline(), timeout=5.0)
        if not line.startswith(b"OK "):
            raise RuntimeError(f"D-Bus SASL EXTERNAL auth failed: {line!r}")
        writer.write(b"BEGIN\r\n")
        await writer.drain()

    async def _call_dbus(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        member: str,
        sig: str = "",
        body: bytes = b"",
        interface: str = "org.freedesktop.DBus",
    ) -> List[Any]:
        serial = self._next_serial()
        headers: List[Tuple[int, str, Any]] = [
            (HDR_PATH, "o", "/org/freedesktop/DBus"),
            (HDR_INTERFACE, "s", interface),
            (HDR_MEMBER, "s", member),
            (HDR_DESTINATION, "s", "org.freedesktop.DBus"),
        ]
        if sig:
            headers.append((HDR_SIGNATURE, "g", sig))
        writer.write(build_dbus_message(MSG_TYPE_METHOD_CALL, serial, headers, body))
        await writer.drain()

        for _ in range(30):
            mtype, _, mhdrs, mbody = await asyncio.wait_for(
                read_dbus_message(reader), timeout=5.0
            )
            if mhdrs.get(HDR_REPLY_SERIAL) == serial:
                if mtype == MSG_TYPE_ERROR:
                    raise RuntimeError(f"D-Bus {member} error: {mhdrs.get(HDR_ERROR_NAME)}")
                return mbody
        raise RuntimeError(f"Timed out waiting for D-Bus {member} reply")

    async def _query_bus_name_pid(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        bus_name: str,
    ) -> Tuple[str, int]:
        """Resolve a bus name (well-known or unique) to (unique_owner, pid)."""
        try:
            owner = bus_name
            if not bus_name.startswith(":"):
                w_owner = DBusWriter()
                w_owner.write_string(bus_name)
                rep = await self._call_dbus(
                    reader, writer, "GetNameOwner", "s", bytes(w_owner.buf)
                )
                owner = str(rep[0]) if rep else ""
            if not owner:
                return ("", 0)
            w_pid = DBusWriter()
            w_pid.write_string(owner)
            rep_pid = await self._call_dbus(
                reader, writer, "GetConnectionUnixProcessID", "s", bytes(w_pid.buf)
            )
            pid = int(rep_pid[0]) if rep_pid else 0
            return (owner, pid)
        except Exception:
            return ("", 0)

    async def _is_sender_discord(self, sender: str) -> bool:
        """
        Verify whether a D-Bus unique sender (e.g. ':1.42') belongs to Discord or its
        Flatpak xdg-dbus-proxy via GetConnectionUnixProcessID + /proc inspection.
        """
        if not sender:
            return False
        cached = self._sender_discord_cache.get(sender)
        if cached is not None:
            return cached

        result = False
        writer: Optional[asyncio.StreamWriter] = None
        try:
            reader, writer = await self._open_session_bus()
            await self._sasl_auth(reader, writer)
            await self._call_dbus(reader, writer, "Hello")
            _, pid = await self._query_bus_name_pid(reader, writer, sender)
            if pid > 0:
                result = await asyncio.to_thread(is_pid_discord_process, pid)
        except Exception:
            result = False
        finally:
            if writer and not writer.is_closing():
                writer.close()

        if len(self._sender_discord_cache) >= MAX_SENDER_CACHE_ENTRIES:
            self._sender_discord_cache.clear()
        self._sender_discord_cache[sender] = result
        return result

    async def _send_method_return(
        self,
        writer: asyncio.StreamWriter,
        reply_serial: int,
        sender: str,
        sig: str = "",
        body: bytes = b"",
    ) -> None:
        hdrs: List[Tuple[int, str, Any]] = [(HDR_REPLY_SERIAL, "u", reply_serial)]
        if sig:
            hdrs.append((HDR_SIGNATURE, "g", sig))
        if sender:
            hdrs.append((HDR_DESTINATION, "s", sender))
        writer.write(
            build_dbus_message(MSG_TYPE_METHOD_RETURN, self._next_serial(), hdrs, body)
        )
        await writer.drain()

    async def _send_error_reply(
        self,
        writer: asyncio.StreamWriter,
        reply_serial: int,
        sender: str,
        error_name: str,
        message: str,
    ) -> None:
        body = DBusWriter()
        body.write_string(message)
        hdrs: List[Tuple[int, str, Any]] = [
            (HDR_ERROR_NAME, "s", error_name),
            (HDR_REPLY_SERIAL, "u", reply_serial),
            (HDR_SIGNATURE, "g", "s"),
        ]
        if sender:
            hdrs.append((HDR_DESTINATION, "s", sender))
        writer.write(
            build_dbus_message(
                MSG_TYPE_ERROR, self._next_serial(), hdrs, bytes(body.buf)
            )
        )
        await writer.drain()

    async def _request_name_async(
        self, writer: asyncio.StreamWriter, name: str
    ) -> int:
        """Send non-blocking RequestName (DO_NOT_QUEUE) inside an active read loop."""
        serial = self._next_serial()
        req = DBusWriter()
        req.write_string(name)
        req.write_uint32(REQUEST_NAME_FLAG_DO_NOT_QUEUE)
        headers: List[Tuple[int, str, Any]] = [
            (HDR_PATH, "o", "/org/freedesktop/DBus"),
            (HDR_INTERFACE, "s", "org.freedesktop.DBus"),
            (HDR_MEMBER, "s", "RequestName"),
            (HDR_DESTINATION, "s", "org.freedesktop.DBus"),
            (HDR_SIGNATURE, "g", "su"),
        ]
        writer.write(
            build_dbus_message(MSG_TYPE_METHOD_CALL, serial, headers, bytes(req.buf))
        )
        await writer.drain()
        return serial

    async def _run_owner_mode(self, exit_on_exists: bool = False) -> str:
        """
        Connect to the session D-Bus and claim:
          - `org.freedesktop.Notifications` (DO_NOT_QUEUE)
          - `org.kde.StatusNotifierWatcher` (DO_NOT_QUEUE) independently

        If `org.freedesktop.Notifications` is currently owned by another process
        (e.g. `plasmashell` shutting down or `steam_notif_daemon`), stays connected
        watching `NameOwnerChanged` to claim ownership as soon as it is released
        (unless `exit_on_exists=True`, used by unit tests).
        """
        reader, writer = await self._open_session_bus()
        self._owner_writer = writer
        pending_claims: Dict[int, str] = {}
        try:
            await self._sasl_auth(reader, writer)
            await self._call_dbus(reader, writer, "Hello")

            # Watch NameOwnerChanged for dynamic takeover after Desktop -> Gaming transitions
            for watched_name in (
                "org.freedesktop.Notifications",
                "org.kde.StatusNotifierWatcher",
            ):
                try:
                    match_body = DBusWriter()
                    match_body.write_string(
                        "type='signal',sender='org.freedesktop.DBus',"
                        "interface='org.freedesktop.DBus',member='NameOwnerChanged',"
                        f"arg0='{watched_name}'"
                    )
                    await self._call_dbus(
                        reader, writer, "AddMatch", "s", bytes(match_body.buf)
                    )
                except Exception as exc:
                    self.logger.debug("AddMatch(%s) skipped: %s", watched_name, exc)

            # 1) Claim org.freedesktop.Notifications (DO_NOT_QUEUE)
            req_body = DBusWriter()
            req_body.write_string("org.freedesktop.Notifications")
            req_body.write_uint32(REQUEST_NAME_FLAG_DO_NOT_QUEUE)
            reply = await self._call_dbus(
                reader, writer, "RequestName", "su", bytes(req_body.buf)
            )
            code = reply[0] if reply else REQUEST_NAME_REPLY_EXISTS
            if code in (
                REQUEST_NAME_REPLY_PRIMARY_OWNER,
                REQUEST_NAME_REPLY_ALREADY_OWNER,
            ):
                self._owns_notifications = True
                self.logger.info("Claimed org.freedesktop.Notifications for Gaming Mode")
            else:
                self._owns_notifications = False
                if exit_on_exists:
                    return "exists"
                owner_name, owner_pid = await self._query_bus_name_pid(
                    reader, writer, "org.freedesktop.Notifications"
                )
                owner_comm = (
                    await asyncio.to_thread(read_pid_comm, owner_pid)
                    if owner_pid > 0
                    else "unknown"
                )
                self.logger.info(
                    "org.freedesktop.Notifications currently owned by %s (pid=%d, comm=%s); "
                    "listening via BecomeMonitor and watching for release",
                    owner_name or "unknown",
                    owner_pid,
                    owner_comm,
                )

            # 2) Independently claim org.kde.StatusNotifierWatcher (DO_NOT_QUEUE) so
            #    Electron Discord's `--start-minimized` hides its headless window!
            try:
                sni_req = DBusWriter()
                sni_req.write_string("org.kde.StatusNotifierWatcher")
                sni_req.write_uint32(REQUEST_NAME_FLAG_DO_NOT_QUEUE)
                sni_rep = await self._call_dbus(
                    reader, writer, "RequestName", "su", bytes(sni_req.buf)
                )
                if sni_rep and sni_rep[0] in (
                    REQUEST_NAME_REPLY_PRIMARY_OWNER,
                    REQUEST_NAME_REPLY_ALREADY_OWNER,
                ):
                    self._owns_sni = True
                    self.logger.info(
                        "Claimed virtual org.kde.StatusNotifierWatcher for minimized Discord"
                    )
            except Exception as exc:
                self.logger.debug("Optional StatusNotifierWatcher claim skipped: %s", exc)

            self._update_mode()
            self._ready_event.set()

            while self._enabled:
                mtype, serial, headers, body = await read_dbus_message(reader)

                if mtype == MSG_TYPE_SIGNAL:
                    member = headers.get(HDR_MEMBER, "")
                    if member == "NameOwnerChanged" and len(body) >= 3:
                        changed_name = str(body[0])
                        new_owner = str(body[2])
                        if (
                            changed_name == "org.freedesktop.Notifications"
                            and new_owner == ""
                            and not self._owns_notifications
                        ):
                            req_ser = await self._request_name_async(
                                writer, "org.freedesktop.Notifications"
                            )
                            pending_claims[req_ser] = "org.freedesktop.Notifications"
                        elif (
                            changed_name == "org.kde.StatusNotifierWatcher"
                            and new_owner == ""
                            and not self._owns_sni
                        ):
                            req_ser = await self._request_name_async(
                                writer, "org.kde.StatusNotifierWatcher"
                            )
                            pending_claims[req_ser] = "org.kde.StatusNotifierWatcher"
                    elif member == "NameLost" and body:
                        lost = str(body[0])
                        if lost == "org.freedesktop.Notifications":
                            self._owns_notifications = False
                            self._update_mode()
                        elif lost == "org.kde.StatusNotifierWatcher":
                            self._owns_sni = False
                    continue

                if mtype == MSG_TYPE_METHOD_RETURN:
                    reply_ser = headers.get(HDR_REPLY_SERIAL)
                    if reply_ser in pending_claims:
                        claimed_name = pending_claims.pop(reply_ser)
                        rep_code = body[0] if body else REQUEST_NAME_REPLY_EXISTS
                        if rep_code in (
                            REQUEST_NAME_REPLY_PRIMARY_OWNER,
                            REQUEST_NAME_REPLY_ALREADY_OWNER,
                        ):
                            if claimed_name == "org.freedesktop.Notifications":
                                self._owns_notifications = True
                                self._update_mode()
                                self.logger.info(
                                    "Claimed org.freedesktop.Notifications after previous owner exited"
                                )
                            elif claimed_name == "org.kde.StatusNotifierWatcher":
                                self._owns_sni = True
                                self.logger.info(
                                    "Claimed virtual org.kde.StatusNotifierWatcher after release"
                                )
                    continue

                if mtype != MSG_TYPE_METHOD_CALL:
                    continue

                member = headers.get(HDR_MEMBER, "")
                iface = headers.get(HDR_INTERFACE, "")
                path = headers.get(HDR_PATH, "")
                sender = headers.get(HDR_SENDER, "")

                if member == "Notify":
                    app_name = str(body[0]) if len(body) > 0 else ""
                    replaces_id = int(body[1]) if len(body) > 1 else 0
                    app_icon = str(body[2]) if len(body) > 2 else ""
                    summary = str(body[3]) if len(body) > 3 else ""
                    msg_body = str(body[4]) if len(body) > 4 else ""
                    hints = body[6] if len(body) > 6 and isinstance(body[6], dict) else {}

                    await self._maybe_forward(
                        app_name, summary, msg_body, hints, app_icon=app_icon
                    )

                    assigned_id = replaces_id if replaces_id > 0 else self._next_notif_id
                    if replaces_id <= 0:
                        self._next_notif_id += 1
                    rep = DBusWriter()
                    rep.write_uint32(assigned_id)
                    await self._send_method_return(
                        writer, serial, sender, "u", bytes(rep.buf)
                    )

                elif member == "GetCapabilities":
                    rep = DBusWriter()
                    rep.write_string_array(["body", "body-markup"])
                    await self._send_method_return(
                        writer, serial, sender, "as", bytes(rep.buf)
                    )

                elif member == "GetServerInformation":
                    rep = DBusWriter()
                    rep.write_string("Decky Discord Integration")
                    rep.write_string("Decky")
                    rep.write_string(__version__)
                    rep.write_string("1.2")
                    await self._send_method_return(
                        writer, serial, sender, "ssss", bytes(rep.buf)
                    )

                elif member in (
                    "CloseNotification",
                    "RegisterStatusNotifierItem",
                    "RegisterStatusNotifierHost",
                    "Ping",
                ):
                    await self._send_method_return(writer, serial, sender)

                elif member == "GetMachineId":
                    rep = DBusWriter()
                    rep.write_string("decky-discord-integration")
                    await self._send_method_return(
                        writer, serial, sender, "s", bytes(rep.buf)
                    )

                elif member == "Introspect":
                    xml = (
                        SNI_WATCHER_INTROSPECT_XML
                        if "StatusNotifier" in path
                        else NOTIFICATIONS_INTROSPECT_XML
                    )
                    rep = DBusWriter()
                    rep.write_string(xml)
                    await self._send_method_return(
                        writer, serial, sender, "s", bytes(rep.buf)
                    )

                elif iface == "org.freedesktop.DBus.Properties" and member == "Get":
                    prop_name = str(body[1]) if len(body) > 1 else ""
                    rep = DBusWriter()
                    if prop_name == "IsStatusNotifierHostRegistered":
                        rep.write_variant("b", True)
                    elif prop_name == "ProtocolVersion":
                        rep.write_variant("i", 0)
                    elif prop_name == "RegisteredStatusNotifierItems":
                        rep.write_variant("as", [])
                    else:
                        rep.write_variant("s", "")
                    await self._send_method_return(
                        writer, serial, sender, "v", bytes(rep.buf)
                    )

                elif iface == "org.freedesktop.DBus.Properties" and member == "GetAll":
                    target_iface = str(body[0]) if len(body) > 0 else ""
                    rep = DBusWriter()
                    if target_iface in ("org.kde.StatusNotifierWatcher", ""):
                        rep.write_variant_dict(
                            {
                                "IsStatusNotifierHostRegistered": ("b", True),
                                "ProtocolVersion": ("i", 0),
                                "RegisteredStatusNotifierItems": ("as", []),
                            }
                        )
                    else:
                        rep.write_variant_dict({})
                    await self._send_method_return(
                        writer, serial, sender, "a{sv}", bytes(rep.buf)
                    )

                else:
                    # Always reply to unknown methods so callers never hang 25s
                    await self._send_error_reply(
                        writer,
                        serial,
                        sender,
                        "org.freedesktop.DBus.Error.UnknownMethod",
                        f"Unsupported method {iface}.{member}",
                    )
        finally:
            self._owns_notifications = False
            self._owns_sni = False
            self._update_mode()
            if not writer.is_closing():
                writer.close()
            self._owner_writer = None
        return "disconnected"

    def _retry_delay(self) -> float:
        """Fast 150ms boot retry during first 10s while dbus-broker initializes, then 2.0s."""
        if (time.monotonic() - self._started_mono) < 10.0:
            return 0.15
        return 2.0

    async def _run_owner_loop(self) -> None:
        last_warn_ts = 0.0
        while self._enabled:
            try:
                await self._run_owner_mode(exit_on_exists=False)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._last_error = str(exc)
                self._update_mode()
                now = time.monotonic()
                if now - last_warn_ts >= 10.0:
                    self.logger.warning("NotificationBridge D-Bus owner retry: %s", exc)
                    last_warn_ts = now
            if self._enabled:
                await asyncio.sleep(self._retry_delay())

    async def _handle_monitored_call(
        self, headers: Dict[int, Any], body: List[Any]
    ) -> None:
        """Process a binary D-Bus METHOD_CALL captured via BecomeMonitor."""
        member = headers.get(HDR_MEMBER, "")
        sender = str(headers.get(HDR_SENDER, ""))

        if member == "Notify":
            # Avoid duplicate work when our own owner connection already handles Notify
            if self._owns_notifications:
                return
            app_name = str(body[0]) if len(body) > 0 else ""
            app_icon = str(body[2]) if len(body) > 2 else ""
            summary = str(body[3]) if len(body) > 3 else ""
            msg_body = str(body[4]) if len(body) > 4 else ""
            hints = body[6] if len(body) > 6 and isinstance(body[6], dict) else {}
            force_discord = False
            if not is_discord_notification(app_name, hints, app_icon=app_icon):
                force_discord = await self._is_sender_discord(sender)
            await self._maybe_forward(
                app_name or ("Discord" if force_discord else ""),
                summary,
                msg_body,
                hints,
                app_icon=app_icon,
                force_discord=force_discord,
            )
        elif member == "AddNotification":
            # Portal signature: (s id, a{sv} notification)
            notif_id = str(body[0]) if len(body) > 0 else ""
            props = body[1] if len(body) > 1 and isinstance(body[1], dict) else {}
            title = str(props.get("title", ""))
            msg_body = str(props.get("body", ""))
            if not title and not msg_body:
                return
            is_disc = is_discord_notification(notif_id, props)
            if not is_disc:
                is_disc = await self._is_sender_discord(sender)
            if is_disc:
                await self._maybe_forward(
                    "Discord",
                    title or "Discord",
                    msg_body,
                    props,
                    force_discord=True,
                )

    async def _run_become_monitor_once(self) -> None:
        """
        Open a dedicated D-Bus monitor connection using the standard
        `org.freedesktop.DBus.Monitoring.BecomeMonitor` protocol.
        Zero subprocesses, zero buffering lag, full binary frames.
        """
        reader, writer = await self._open_session_bus()
        self._monitor_writer = writer
        try:
            await self._sasl_auth(reader, writer)
            await self._call_dbus(reader, writer, "Hello")

            bm_body = DBusWriter()
            bm_body.write_string_array(
                [
                    "type='method_call',interface='org.freedesktop.Notifications',member='Notify'",
                    "type='method_call',interface='org.freedesktop.portal.Notification',member='AddNotification'",
                ]
            )
            bm_body.write_uint32(0)  # flags (must be 0 per D-Bus spec)
            await self._call_dbus(
                reader,
                writer,
                "BecomeMonitor",
                "asu",
                bytes(bm_body.buf),
                interface="org.freedesktop.DBus.Monitoring",
            )

            self._monitor_active = True
            self._update_mode()
            self.logger.info(
                "D-Bus BecomeMonitor active (Notify + Portal AddNotification)"
            )

            while self._enabled:
                mtype, _, headers, body = await read_dbus_message(reader)
                if mtype == MSG_TYPE_METHOD_CALL:
                    await self._handle_monitored_call(headers, body)
        finally:
            self._monitor_active = False
            self._update_mode()
            if not writer.is_closing():
                writer.close()
            self._monitor_writer = None

    async def _run_monitor_fallback(self) -> None:
        """
        Last-resort `dbus-monitor` fallback ONLY if `BecomeMonitor` is unsupported.
        Flushes single-notification blocks after 150ms of stdout idle so the latest
        notification is never delayed waiting for a subsequent call.
        """
        if not shutil.which("dbus-monitor"):
            await asyncio.sleep(5.0)
            return

        env = dict(os.environ)
        if self._bus_address:
            env["DBUS_SESSION_BUS_ADDRESS"] = self._bus_address
        else:
            env.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path=/run/user/{os.getuid()}/bus")

        proc = await asyncio.create_subprocess_exec(
            "dbus-monitor",
            "--session",
            "type='method_call',interface='org.freedesktop.Notifications',member='Notify'",
            "type='method_call',interface='org.freedesktop.portal.Notification',member='AddNotification'",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=env,
        )
        self._monitor_proc = proc
        self._monitor_active = True
        self._update_mode()
        block_lines: List[str] = []

        async def _flush_block() -> None:
            nonlocal block_lines
            if not block_lines:
                return
            parsed = parse_dbus_monitor_notify_block("".join(block_lines))
            block_lines = []
            if parsed:
                await self._maybe_forward(parsed[0], parsed[1], parsed[2])

        try:
            assert proc.stdout is not None
            while self._enabled:
                try:
                    raw_line = await asyncio.wait_for(
                        proc.stdout.readline(),
                        timeout=0.15 if block_lines else 2.0,
                    )
                except asyncio.TimeoutError:
                    await _flush_block()
                    continue
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace")
                if line.startswith("method call ") and block_lines:
                    await _flush_block()
                    block_lines = [line]
                else:
                    block_lines.append(line)
            await _flush_block()
        finally:
            self._monitor_active = False
            self._update_mode()
            if proc.returncode is None:
                proc.terminate()
            self._monitor_proc = None

    async def _run_monitor_loop(self) -> None:
        last_warn_ts = 0.0
        while self._enabled:
            try:
                await self._run_become_monitor_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                err_msg = str(exc)
                now = time.monotonic()
                if now - last_warn_ts >= 10.0:
                    self.logger.warning("NotificationBridge BecomeMonitor warning: %s", err_msg)
                    last_warn_ts = now
                # Only fall back to external dbus-monitor if BecomeMonitor itself was rejected
                if "BecomeMonitor error" in err_msg and self._enabled:
                    try:
                        await self._run_monitor_fallback()
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        pass
            if self._enabled:
                await asyncio.sleep(self._retry_delay())

    def get_status(self) -> Dict[str, Any]:
        return {
            "enabled": self._enabled,
            "mode": self._mode,
            "owns_notifications": self._owns_notifications,
            "owns_sni": self._owns_sni,
            "monitor_active": self._monitor_active,
            "forwarded_count": self._forwarded_count,
            "last_error": self._last_error,
        }
