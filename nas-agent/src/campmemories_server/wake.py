"""Wake-on-LAN for the Macs, and the daily wake times."""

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


TIME = re.compile(r"([01]?\d|2[0-3]):[0-5]\d")


def wake_times(at: str) -> list[str]:
    """The daily wake times in "23:00, 11:00" (commas or spaces between), each checked; ValueError on a typo."""
    times = [t for t in re.split(r"[,\s;]+", at.strip()) if t]
    bad = [t for t in times if not TIME.fullmatch(t)]
    if bad:
        raise ValueError(f"CAMPMEMORIES_WAKE_AT must look like 23:00 or \"23:00, 11:00\", not {at!r}")
    return times


def next_wake(at: str, after: datetime) -> datetime:
    """The next local time matching one of the "HH:MM" times in `at`, strictly after `after`."""
    out = []
    for one in wake_times(at):
        h, m = (int(x) for x in one.split(":"))
        t = after.replace(hour=h, minute=m, second=0, microsecond=0)
        out.append(t if t > after else t + timedelta(days=1))
    return min(out)
