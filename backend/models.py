from dataclasses import dataclass, fields
from enum import Enum
from typing import Any, Literal


class Serializable:
    """Mixin giving dataclasses a to_dict() that serializes enums to their .name."""

    def to_dict(self) -> dict[str, Any]:
        return {f.name: _encode(getattr(self, f.name)) for f in fields(self)}


def _encode(value: Any) -> Any:
    return value.name if isinstance(value, Enum) else value


class DeviceKind(Enum):
    FLIPPER = "FLIPPER"
    ESP = "ESP"
    PICO = "PICO"
    MARAUDER = "MARAUDER"


class DeviceState(Enum):
    DISCONNECTED = "DISCONNECTED"
    UNAVAILABLE = "UNAVAILABLE"
    READY = "READY"
    BUSY = "BUSY"


@dataclass
class DeviceStatus(Serializable):
    kind: DeviceKind
    port: str | None
    state: DeviceState
    firmware: str | None


@dataclass
class ApSighting(Serializable):
    ssid: str
    bssid: str
    channel: int
    rssi: int
    enc: str
    clients: int


@dataclass
class MonitorEvent(Serializable):
    source: DeviceKind
    kind: str
    label: str
    detail: str
    ts: float


@dataclass
class PowerStatus(Serializable):
    source: Literal["WALL", "PACK"]
    throttled: bool
    undervolt: bool
    flags: int
