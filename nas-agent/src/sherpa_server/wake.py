"""Wake-on-LAN for the Mac, and the daily wake time."""

from __future__ import annotations

import re
import socket
from datetime import datetime, timedelta


def parse_mac(mac: str) -> bytes:
    hexes = re.sub(r"[^0-9a-fA-F]", "", mac)
    if len(hexes) != 12:
        raise ValueError(f"not a MAC address: {mac!r}")
    return bytes.fromhex(hexes)


def magic_packet(mac: str) -> bytes:
    return b"\xff" * 6 + parse_mac(mac) * 16


def send_wake(mac: str, broadcast: str = "255.255.255.255", port: int = 9) -> None:
    """Broadcast a magic packet. From Docker this needs host networking, or the packet never leaves
    the container's own network."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.sendto(magic_packet(mac), (broadcast, port))


def next_wake(at: str, after: datetime) -> datetime:
    """The next local time matching "HH:MM" strictly after `after`."""
    h, m = (int(x) for x in at.split(":"))
    t = after.replace(hour=h, minute=m, second=0, microsecond=0)
    return t if t > after else t + timedelta(days=1)
