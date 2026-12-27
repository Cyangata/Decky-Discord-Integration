"""End-to-end tests for pure-Python dual-channel D-Bus notification bridge."""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from typing import Dict, List, Optional, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "py_modules"))

from ddi.notifications import (
    DBusReader,
    DBusWriter,
    DiscordNotification,
    HDR_DESTINATION,
    HDR_ERROR_NAME,
    HDR_INTERFACE,
    HDR_MEMBER,
    HDR_PATH,
    HDR_REPLY_SERIAL,
    HDR_SENDER,
    HDR_SIGNATURE,
    MSG_TYPE_ERROR,
    MSG_TYPE_METHOD_CALL,
    MSG_TYPE_METHOD_RETURN,
    MSG_TYPE_SIGNAL,
    NotificationBridge,
    REQUEST_NAME_REPLY_EXISTS,
    REQUEST_NAME_REPLY_PRIMARY_OWNER,
    build_dbus_message,
    is_discord_notification,
    is_incoming_call_notification,
    parse_dbus_monitor_notify_block,
    read_dbus_message,
    sanitize_notification_text,
)


def _encode_notify_body(
    app_name: str,
    replaces_id: int,
    icon: str,
    summary: str,
    body: str,
    desktop_entry: str = "",
) -> bytes:
    w = DBusWriter()
    w.write_string(app_name)
    w.write_uint32(replaces_id)
    w.write_string(icon)
    w.write_string(summary)
    w.write_string(body)
    w.write_string_array([])  # actions: as

    hints: Dict[str, Tuple[str, object]] = {}
    if desktop_entry:
        hints["desktop-entry"] = ("s", desktop_entry)
    w.write_variant_dict(hints)

    # expire_timeout: i
    w.write_int32(5000)
    return bytes(w.buf)


def _encode_portal_add_notification_body(
    notif_id: str, title: str, body: str
) -> bytes:
    w = DBusWriter()
    w.write_string(notif_id)
    w.write_variant_dict({"title": ("s", title), "body": ("s", body)})
    return bytes(w.buf)


class MockDBusBroker:
    """
    Multi-connection mock D-Bus broker supporting:
      - Hello, AddMatch, RequestName, GetNameOwner, GetConnectionUnixProcessID
      - org.freedesktop.DBus.Monitoring.BecomeMonitor
      - NameOwnerChanged signal injection
      - Forwarding Notify / AddNotification / Properties.GetAll / UnknownMethod calls
    """

    def __init__(
        self,
        socket_path: str,
        notif_reply: int = REQUEST_NAME_REPLY_PRIMARY_OWNER,
        sni_reply: int = REQUEST_NAME_REPLY_PRIMARY_OWNER,
    ) -> None:
        self.socket_path = socket_path
        self.notif_reply = notif_reply
        self.sni_reply = sni_reply
        self.server: Optional[asyncio.AbstractServer] = None
        self.owner_writer: Optional[asyncio.StreamWriter] = None
        self.monitor_writer: Optional[asyncio.StreamWriter] = None
        self.writers: List[asyncio.StreamWriter] = []
        self.owner_ready = asyncio.Event()
        self.monitor_ready = asyncio.Event()
        self.replies: List[tuple] = []
        self.claimed_names: List[str] = []
        self._conn_counter = 0

    async def start(self) -> None:
        if os.path.exists(self.socket_path):
            os.unlink(self.socket_path)
        self.server = await asyncio.start_unix_server(self._handle, path=self.socket_path)

    async def stop(self) -> None:
        for w in self.writers:
            if not w.is_closing():
                w.close()
        if self.server:
            self.server.close()
            await self.server.wait_closed()
        if os.path.exists(self.socket_path):
            try:
                os.unlink(self.socket_path)
            except OSError:
                pass

    async def _handle(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self.writers.append(writer)
        self._conn_counter += 1
        conn_id = f":1.{40 + self._conn_counter}"
        try:
            nul = await reader.readexactly(1)
            assert nul == b"\x00"
            auth_line = await reader.readline()
            assert auth_line.startswith(b"AUTH EXTERNAL ")
            writer.write(b"OK 1234567890abcdef\r\n")
            await writer.drain()
            begin = await reader.readline()
            assert begin == b"BEGIN\r\n"

            while True:
                mtype, serial, hdrs, req_body = await read_dbus_message(reader)
                if mtype == MSG_TYPE_METHOD_CALL and hdrs.get(HDR_DESTINATION) == "org.freedesktop.DBus":
                    member = hdrs[HDR_MEMBER]
                    if member == "Hello":
                        rep = DBusWriter()
                        rep.write_string(conn_id)
                        writer.write(
                            build_dbus_message(
                                MSG_TYPE_METHOD_RETURN,
                                10,
                                [(HDR_REPLY_SERIAL, "u", serial), (HDR_SIGNATURE, "g", "s")],
                                bytes(rep.buf),
                            )
                        )
                        await writer.drain()
                    elif member == "AddMatch":
                        writer.write(
                            build_dbus_message(
                                MSG_TYPE_METHOD_RETURN,
                                11,
                                [(HDR_REPLY_SERIAL, "u", serial)],
                            )
                        )
                        await writer.drain()
                    elif member == "GetNameOwner":
                        rep = DBusWriter()
                        rep.write_string(":1.5")
                        writer.write(
                            build_dbus_message(
                                MSG_TYPE_METHOD_RETURN,
                                12,
                                [(HDR_REPLY_SERIAL, "u", serial), (HDR_SIGNATURE, "g", "s")],
                                bytes(rep.buf),
                            )
                        )
                        await writer.drain()
                    elif member == "GetConnectionUnixProcessID":
                        rep = DBusWriter()
                        rep.write_uint32(os.getpid())
                        writer.write(
                            build_dbus_message(
                                MSG_TYPE_METHOD_RETURN,
                                13,
                                [(HDR_REPLY_SERIAL, "u", serial), (HDR_SIGNATURE, "g", "u")],
                                bytes(rep.buf),
                            )
                        )
                        await writer.drain()
                    elif member == "RequestName":
                        self.owner_writer = writer
                        name = str(req_body[0]) if req_body else ""
                        code = (
                            self.notif_reply
                            if name == "org.freedesktop.Notifications"
                            else self.sni_reply
                        )
                        if code == REQUEST_NAME_REPLY_PRIMARY_OWNER:
                            self.claimed_names.append(name)
                        rep = DBusWriter()
                        rep.write_uint32(code)
                        writer.write(
                            build_dbus_message(
                                MSG_TYPE_METHOD_RETURN,
                                14,
                                [(HDR_REPLY_SERIAL, "u", serial), (HDR_SIGNATURE, "g", "u")],
                                bytes(rep.buf),
                            )
                        )
                        await writer.drain()
                        if name == "org.kde.StatusNotifierWatcher":
                            self.owner_ready.set()
                    elif member == "BecomeMonitor":
                        self.monitor_writer = writer
                        writer.write(
                            build_dbus_message(
                                MSG_TYPE_METHOD_RETURN,
                                15,
                                [(HDR_REPLY_SERIAL, "u", serial)],
                            )
                        )
                        await writer.drain()
                        self.monitor_ready.set()
                    continue
                self.replies.append((mtype, serial, hdrs, req_body))
        except (asyncio.IncompleteReadError, ConnectionError):
            pass

    async def send_notify(
        self,
        serial: int,
        app_name: str,
        summary: str,
        body: str,
        desktop_entry: str = "",
        to_monitor: bool = False,
    ) -> None:
        target = self.monitor_writer if to_monitor else self.owner_writer
        assert target is not None
        body_bytes = _encode_notify_body(app_name, 0, "", summary, body, desktop_entry)
        msg = build_dbus_message(
            MSG_TYPE_METHOD_CALL,
            serial,
            [
                (HDR_PATH, "o", "/org/freedesktop/Notifications"),
                (HDR_INTERFACE, "s", "org.freedesktop.Notifications"),
                (HDR_MEMBER, "s", "Notify"),
                (HDR_SENDER, "s", ":1.99"),
                (HDR_DESTINATION, "s", "org.freedesktop.Notifications"),
                (HDR_SIGNATURE, "g", "susssasa{sv}i"),
            ],
            body_bytes,
        )
        target.write(msg)
        await target.drain()

    async def send_portal_add_notification(
        self, serial: int, notif_id: str, title: str, body: str
    ) -> None:
        assert self.monitor_writer is not None
        body_bytes = _encode_portal_add_notification_body(notif_id, title, body)
        msg = build_dbus_message(
            MSG_TYPE_METHOD_CALL,
            serial,
            [
                (HDR_PATH, "o", "/org/freedesktop/portal/desktop"),
                (HDR_INTERFACE, "s", "org.freedesktop.portal.Notification"),
                (HDR_MEMBER, "s", "AddNotification"),
                (HDR_SENDER, "s", ":1.77"),
                (HDR_DESTINATION, "s", "org.freedesktop.portal.Desktop"),
                (HDR_SIGNATURE, "g", "sa{sv}"),
            ],
            body_bytes,
        )
        self.monitor_writer.write(msg)
        await self.monitor_writer.drain()

    async def send_name_owner_changed(
        self, name: str, old_owner: str, new_owner: str
    ) -> None:
        assert self.owner_writer is not None
        body = DBusWriter()
        body.write_string(name)
        body.write_string(old_owner)
        body.write_string(new_owner)
        msg = build_dbus_message(
            MSG_TYPE_SIGNAL,
            200,
            [
                (HDR_PATH, "o", "/org/freedesktop/DBus"),
                (HDR_INTERFACE, "s", "org.freedesktop.DBus"),
                (HDR_MEMBER, "s", "NameOwnerChanged"),
                (HDR_SENDER, "s", "org.freedesktop.DBus"),
                (HDR_SIGNATURE, "g", "sss"),
            ],
            bytes(body.buf),
        )
        self.owner_writer.write(msg)
        await self.owner_writer.drain()

    async def send_properties_get_all(self, serial: int, iface: str) -> None:
        assert self.owner_writer is not None
        body = DBusWriter()
        body.write_string(iface)
        msg = build_dbus_message(
            MSG_TYPE_METHOD_CALL,
            serial,
            [
                (HDR_PATH, "o", "/StatusNotifierWatcher"),
                (HDR_INTERFACE, "s", "org.freedesktop.DBus.Properties"),
                (HDR_MEMBER, "s", "GetAll"),
                (HDR_SENDER, "s", ":1.88"),
                (HDR_DESTINATION, "s", "org.kde.StatusNotifierWatcher"),
                (HDR_SIGNATURE, "g", "s"),
            ],
            bytes(body.buf),
        )
        self.owner_writer.write(msg)
        await self.owner_writer.drain()

    async def send_unknown_method(self, serial: int) -> None:
        assert self.owner_writer is not None
        msg = build_dbus_message(
            MSG_TYPE_METHOD_CALL,
            serial,
            [
                (HDR_PATH, "o", "/org/freedesktop/Notifications"),
                (HDR_INTERFACE, "s", "org.example.Unknown"),
                (HDR_MEMBER, "s", "NoSuchMethod"),
                (HDR_SENDER, "s", ":1.88"),
            ],
        )
        self.owner_writer.write(msg)
        await self.owner_writer.drain()


class TestNotificationsDBus(unittest.IsolatedAsyncioTestCase):
    def test_helpers_and_dbus_codecs(self) -> None:
        self.assertTrue(is_discord_notification("Discord"))
        self.assertTrue(is_discord_notification("Discord Phoenix"))
        self.assertTrue(
            is_discord_notification("Electron", {"desktop-entry": "com.discordapp.Discord"})
        )
        self.assertTrue(
            is_discord_notification("", {}, app_icon="/tmp/com.discordapp.Discord/avatar.png")
        )
        self.assertFalse(is_discord_notification("Steam"))

        self.assertEqual(
            sanitize_notification_text("<b>Alex</b>: Hola &amp; bienvenido\n\n"),
            "Alex: Hola & bienvenido",
        )

        # Incoming call detection (Spanish, English, group calls, D-Bus category, no false positives)
        self.assertTrue(is_incoming_call_notification("Luna", "Llamada entrante..."))
        self.assertTrue(is_incoming_call_notification("Luna", "Luna te está llamando..."))
        self.assertTrue(is_incoming_call_notification("Alex", "Incoming Call..."))
        self.assertTrue(is_incoming_call_notification("Coop Group", "Sam started a call"))
        self.assertTrue(is_incoming_call_notification("Sam", "Hola", {"category": "call.incoming"}))
        self.assertFalse(is_incoming_call_notification("Alex (#general)", "¿Jugamos hoy?"))
        self.assertFalse(
            is_incoming_call_notification(
                "Alex",
                "Estaba contando una historia muy larga sobre alguien que is calling más tarde cuando termine de cenar con sus amigos.",
            )
        )

        # Round-trip variant dict (a{sv}) serialization & deserialization
        w = DBusWriter()
        w.write_variant_dict(
            {
                "IsStatusNotifierHostRegistered": ("b", True),
                "ProtocolVersion": ("i", 0),
                "RegisteredStatusNotifierItems": ("as", ["item1"]),
            }
        )
        parsed_dict = DBusReader(bytes(w.buf)).read_value("a{sv}")
        self.assertEqual(
            parsed_dict,
            {
                "IsStatusNotifierHostRegistered": True,
                "ProtocolVersion": 0,
                "RegisteredStatusNotifierItems": ["item1"],
            },
        )

        # Fast byte-array (`ay`) slicing in DBusReader
        wb = DBusWriter()
        wb.write_uint32(4)
        wb.buf.extend(b"\xde\xad\xbe\xef")
        self.assertEqual(DBusReader(bytes(wb.buf)).read_value("ay"), b"\xde\xad\xbe\xef")

        block = """
method call time=1700000.1 sender=:1.88 -> destination=org.freedesktop.Notifications serial=7 path=/org/freedesktop/Notifications; interface=org.freedesktop.Notifications; member=Notify
   string "Discord"
   uint32 0
   string "/tmp/avatar.png"
   string "Alex (#general)"
   string "¿Jugamos hoy?"
"""
        self.assertEqual(
            parse_dbus_monitor_notify_block(block),
            ("Discord", "Alex (#general)", "¿Jugamos hoy?"),
        )

        portal_block = """
method call time=1700000.2 sender=:1.88 -> destination=org.freedesktop.portal.Desktop serial=9 path=/org/freedesktop/portal/desktop; interface=org.freedesktop.portal.Notification; member=AddNotification
   string "com.discordapp.Discord-123"
   array [
      dict entry(
         string "title"
         variant             string "Luna (MD)"
      )
      dict entry(
         string "body"
         variant             string "¿Entras a Fields of Mistria?"
      )
   ]
"""
        self.assertEqual(
            parse_dbus_monitor_notify_block(portal_block),
            ("Discord", "Luna (MD)", "¿Entras a Fields of Mistria?"),
        )

    async def test_dbus_owner_mode_filters_forwards_and_replies_to_properties(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sock = os.path.join(tmp, "session-bus")
            broker = MockDBusBroker(sock, REQUEST_NAME_REPLY_PRIMARY_OWNER)
            await broker.start()
            received: List[DiscordNotification] = []

            async def _cb(notif: DiscordNotification) -> None:
                received.append(notif)

            bridge = NotificationBridge(
                on_notification=_cb,
                rate_limit_ms=250,
                bus_address=f"unix:path={sock}",
            )
            try:
                await bridge.start()
                ready = await bridge.wait_until_ready(timeout=3.0)
                self.assertTrue(ready)
                await asyncio.wait_for(broker.monitor_ready.wait(), timeout=3.0)

                # Non-Discord notification -> ignored
                await broker.send_notify(100, "Firefox", "Download", "Finished")
                # Discord notification with HTML -> forwarded & sanitized
                await broker.send_notify(
                    101,
                    "Discord",
                    "Alex (#coop)",
                    "<i>¿Entras a Fields of Mistria?</i>",
                    desktop_entry="com.discordapp.Discord",
                )
                # Immediate duplicate -> deduplicated
                await broker.send_notify(
                    102,
                    "Discord",
                    "Alex (#coop)",
                    "<i>¿Entras a Fields of Mistria?</i>",
                )
                # Properties.GetAll on StatusNotifierWatcher returns IsStatusNotifierHostRegistered=True
                await broker.send_properties_get_all(103, "org.kde.StatusNotifierWatcher")
                # Unknown method gets an immediate error reply (never hangs caller 25s!)
                await broker.send_unknown_method(104)

                await asyncio.sleep(0.3)
                # Incoming call notification -> rewritten with clear non-confusing notice
                await broker.send_notify(
                    105,
                    "Discord",
                    "Luna",
                    "Llamada entrante...",
                    desktop_entry="com.discordapp.Discord",
                )

                await asyncio.sleep(0.15)
                self.assertEqual(len(received), 2)
                self.assertEqual(received[0].title, "Alex (#coop)")
                self.assertEqual(received[0].body, "¿Entras a Fields of Mistria?")
                self.assertFalse(received[0].is_call)
                self.assertEqual(received[1].title, "Llamada · Luna")
                self.assertIn("No se puede contestar en Modo Juego", received[1].body)
                self.assertTrue(received[1].is_call)
                self.assertEqual(bridge.get_status()["mode"], "dbus_owner")
                self.assertTrue(bridge.get_status()["owns_sni"])

                prop_replies = [r for r in broker.replies if r[2].get(HDR_REPLY_SERIAL) == 103]
                self.assertEqual(len(prop_replies), 1)
                self.assertTrue(prop_replies[0][3][0]["IsStatusNotifierHostRegistered"])

                err_replies = [r for r in broker.replies if r[2].get(HDR_REPLY_SERIAL) == 104]
                self.assertEqual(len(err_replies), 1)
                self.assertEqual(err_replies[0][0], MSG_TYPE_ERROR)
                self.assertEqual(
                    err_replies[0][2].get(HDR_ERROR_NAME),
                    "org.freedesktop.DBus.Error.UnknownMethod",
                )
            finally:
                await bridge.stop()
                await broker.stop()

    async def test_become_monitor_captures_single_notify_and_portal_when_exists_and_reclaims(self) -> None:
        """
        Simulate steam_notif_daemon (or exiting plasmashell) already owning
        org.freedesktop.Notifications:
          1. Bridge MUST still claim org.kde.StatusNotifierWatcher independently
          2. Bridge MUST immediately capture a single Notify via BecomeMonitor (zero lag!)
          3. Bridge MUST capture Portal AddNotification (Discord Phoenix / Flatpak portal)
          4. When previous owner exits (NameOwnerChanged), Bridge MUST auto-claim ownership!
        """
        with tempfile.TemporaryDirectory() as tmp:
            sock = os.path.join(tmp, "session-bus")
            broker = MockDBusBroker(
                sock,
                notif_reply=REQUEST_NAME_REPLY_EXISTS,
                sni_reply=REQUEST_NAME_REPLY_PRIMARY_OWNER,
            )
            await broker.start()
            received: List[DiscordNotification] = []

            async def _cb(notif: DiscordNotification) -> None:
                received.append(notif)

            bridge = NotificationBridge(
                on_notification=_cb,
                rate_limit_ms=250,
                bus_address=f"unix:path={sock}",
            )
            try:
                await bridge.start()
                self.assertTrue(await bridge.wait_until_ready(timeout=3.0))
                await asyncio.wait_for(broker.monitor_ready.wait(), timeout=3.0)
                await asyncio.sleep(0.05)

                st = bridge.get_status()
                self.assertEqual(st["mode"], "dbus_monitor")
                self.assertFalse(st["owns_notifications"])
                self.assertTrue(st["owns_sni"])
                self.assertTrue(st["monitor_active"])

                # Single Notify captured IMMEDIATELY via BecomeMonitor (no waiting for 2nd msg!)
                await broker.send_notify(
                    301, "discord", "Luna (MD)", "¡Hola en Modo Juego!", to_monitor=True
                )
                await asyncio.sleep(0.1)
                self.assertEqual(len(received), 1)
                self.assertEqual(received[0].title, "Luna (MD)")

                # Wait past rate limit, then test Portal AddNotification capture
                await asyncio.sleep(0.3)
                await broker.send_portal_add_notification(
                    302,
                    "libnotify-flatpak.com.discordapp.Discord-discord-1",
                    "Alex (#coop)",
                    "@catra ¿listo?",
                )
                await asyncio.sleep(0.1)
                self.assertEqual(len(received), 2)
                self.assertEqual(received[1].title, "Alex (#coop)")
                self.assertEqual(received[1].body, "@catra ¿listo?")

                # Now simulate previous daemon exiting -> bridge auto-claims org.freedesktop.Notifications!
                broker.notif_reply = REQUEST_NAME_REPLY_PRIMARY_OWNER
                await broker.send_name_owner_changed(
                    "org.freedesktop.Notifications", ":1.5", ""
                )
                await asyncio.sleep(0.15)
                self.assertEqual(bridge.get_status()["mode"], "dbus_owner")
                self.assertTrue(bridge.get_status()["owns_notifications"])
            finally:
                await bridge.stop()
                await broker.stop()

    async def test_dbus_exists_does_not_steal_desktop_daemon(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sock = os.path.join(tmp, "session-bus")
            broker = MockDBusBroker(sock, REQUEST_NAME_REPLY_EXISTS)
            await broker.start()

            async def _cb(_notif: DiscordNotification) -> None:
                pass

            bridge = NotificationBridge(
                on_notification=_cb, bus_address=f"unix:path={sock}"
            )
            try:
                outcome = await bridge._run_owner_mode(exit_on_exists=True)
                self.assertEqual(outcome, "exists")
            finally:
                await bridge.stop()
                await broker.stop()


if __name__ == "__main__":
    unittest.main()
