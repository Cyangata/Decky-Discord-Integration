"""
Voice channel controller interface & v1.1.0 architecture scaffold (TBA).

Designed upfront so joining server voice channels, toggling microphone mute,
toggling voice audio deafen, and toggling Krisp noise suppression can drop into
v1.1.0 cleanly across both classic Electron Discord and Discord Phoenix.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, asdict, field
from typing import Any, Dict, List, Optional


@dataclass
class VoiceGuild:
    guild_id: str
    name: str
    icon_url: Optional[str] = None


@dataclass
class VoiceChannel:
    channel_id: str
    guild_id: str
    name: str
    user_count: int = 0


@dataclass
class VoiceState:
    available: bool = False
    target_version: str = "1.1.0"
    enabled_in_settings: bool = False
    connected: bool = False
    guild_id: Optional[str] = None
    guild_name: Optional[str] = None
    channel_id: Optional[str] = None
    channel_name: Optional[str] = None
    mic_muted: bool = False
    audio_deafened: bool = False
    krisp_enabled: bool = True
    krisp_supported: bool = False
    backend_protocol: str = "discord_rpc_v1_planned"
    status_message: str = (
        "TBA para la versión 1.1.0: soporte de canales de voz, silenciar micrófono, "
        "silenciar audio del canal y control de Krisp."
    )
    guilds: List[VoiceGuild] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class VoiceControllerInterface(ABC):
    """Contract that v1.1.0 RPC/Social-SDK/Phoenix voice adapters will implement."""

    @abstractmethod
    async def get_state(self) -> VoiceState:
        ...

    @abstractmethod
    async def list_guilds(self) -> List[VoiceGuild]:
        ...

    @abstractmethod
    async def list_voice_channels(self, guild_id: str) -> List[VoiceChannel]:
        ...

    @abstractmethod
    async def join_channel(self, channel_id: str) -> Dict[str, Any]:
        ...

    @abstractmethod
    async def leave_channel(self) -> Dict[str, Any]:
        ...

    @abstractmethod
    async def set_mic_muted(self, muted: bool) -> Dict[str, Any]:
        ...

    @abstractmethod
    async def set_audio_deafened(self, deafened: bool) -> Dict[str, Any]:
        ...

    @abstractmethod
    async def set_krisp_enabled(self, enabled: bool) -> Dict[str, Any]:
        ...


class PlannedVoiceController(VoiceControllerInterface):
    """v1.0.0 safe non-destructive implementation exposing v1.1.0 capability metadata."""

    def __init__(self, enabled_in_settings: bool = False, krisp_preferred: bool = True) -> None:
        self._enabled = enabled_in_settings
        self._krisp_preferred = krisp_preferred

    def configure(self, enabled_in_settings: bool, krisp_preferred: bool) -> None:
        self._enabled = enabled_in_settings
        self._krisp_preferred = krisp_preferred

    def is_voice_session_active(self) -> bool:
        """Used by the notification sound suppressor so voice calls are never muted."""
        return False

    async def get_state(self) -> VoiceState:
        return VoiceState(
            available=False,
            target_version="1.1.0",
            enabled_in_settings=self._enabled,
            krisp_enabled=self._krisp_preferred,
            krisp_supported=False,
        )

    async def list_guilds(self) -> List[VoiceGuild]:
        return []

    async def list_voice_channels(self, guild_id: str) -> List[VoiceChannel]:
        return []

    def _tba_response(self, action: str) -> Dict[str, Any]:
        return {
            "ok": False,
            "tba": True,
            "target_version": "1.1.0",
            "action": action,
            "message": "Los controles de canales de voz y Krisp llegarán en la versión 1.1.0.",
        }

    async def join_channel(self, channel_id: str) -> Dict[str, Any]:
        return self._tba_response("join_channel")

    async def leave_channel(self) -> Dict[str, Any]:
        return self._tba_response("leave_channel")

    async def set_mic_muted(self, muted: bool) -> Dict[str, Any]:
        return self._tba_response("set_mic_muted")

    async def set_audio_deafened(self, deafened: bool) -> Dict[str, Any]:
        return self._tba_response("set_audio_deafened")

    async def set_krisp_enabled(self, enabled: bool) -> Dict[str, Any]:
        self._krisp_preferred = bool(enabled)
        resp = self._tba_response("set_krisp_enabled")
        resp["krisp_preferred"] = self._krisp_preferred
        return resp
