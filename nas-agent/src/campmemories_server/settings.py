"""Settings come from environment variables, the one thing every NAS's Docker screen can set."""

from __future__ import annotations

import os
import re
import secrets
from dataclasses import dataclass, field
from pathlib import Path

from .wake import parse_mac, wake_times
from .matching import DEFAULT_INDEX_NEEDS, parse_needs

VIDEO_EXT = {".mp4", ".mov", ".mxf", ".m4v", ".mts", ".avi", ".mkv"}

# Folders NAS systems create for their own use. Never index inside them.
SKIP_DIRS = {"@eaDir", "@Recycle", "#recycle", "#snapshot", "$RECYCLE.BIN", "lost+found", ".Trash", ".Trashes",
             ".snapshots", ".@__thumb", "@Recently-Snapshot", ".DocumentRevisions-V100", ".Spotlight-V100"}


def with_old_names(env) -> dict[str, str]:
    """The settings were called SHERPA_* before the rename to CampMemories.ai. An existing compose.yaml keeps
    working: each SHERPA_X counts as CAMPMEMORIES_X unless that is set too."""
    old = {"CAMPMEMORIES_" + k[7:]: v for k, v in env.items() if k.startswith("SHERPA_")}
    return {**old, **env}


@dataclass
class Settings:
    footage: list[Path] = field(default_factory=lambda: [Path("/footage")])
    data: Path = Path("/data")
    port: int = 8750
    token: str = ""
    scan_interval_s: float = 60.0
    settle_s: float = 30.0            # a file must stay the same size this long before it's indexed (copies in progress)
    lease_s: float = 600.0            # a claimed job returns to the queue if the Mac stops checking in for this long
    stall_s: float = 900.0            # ... or if it checks in but reports no progress for this long (0 = never)
    max_attempts: int = 2             # the plan: failed jobs retry once, then wait for review
    mac_address: str = ""             # the Macs' Ethernet MAC addresses, for Wake-on-LAN (comma-separated)
    wake_at: str = ""                 # "23:00" or "23:00, 11:00": wake the Macs daily at these local times if jobs are waiting
    wake_broadcast: str = "255.255.255.255"
    cooldown_videos: int = 5          # moments used by the last N other videos are lowered in a new edit (0 = off)
    edits: Path | None = None         # the edits share, mounted read-only, for the Videos page's Save MP4 links
    view_port: int = 0                # the view-only live page for a Cloudflare tunnel (0 = off)
    view_host: str = "127.0.0.1"      # only this NAS can reach it unless changed
    index_needs: tuple = DEFAULT_INDEX_NEEDS  # what a worker must have to index (see matching.py)

    def roots(self) -> list[Path]:
        """The footage folders to watch. An entry ending in /* means each folder inside it, so the Docker
        image's default (/footage/*) watches every share mapped under /footage. Checked at each scan."""
        out: list[Path] = []
        for p in self.footage:
            if p.name == "*":
                out += sorted(q for q in p.parent.glob("*") if q.is_dir() and q.name not in SKIP_DIRS
                              and not q.name.startswith("."))
            else:
                out.append(p)
        return out

    def mac_addresses(self) -> list[str]:
        """Every Mac to wake: CAMPMEMORIES_MAC_ADDRESS may list several, separated by commas or spaces."""
        return [m for m in re.split(r"[,\s;]+", self.mac_address) if m]

    @property
    def db_path(self) -> Path:
        return self.data / "catalog.sqlite"

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Settings":
        e = with_old_names(os.environ if env is None else env)
        s = cls()
        if e.get("CAMPMEMORIES_FOOTAGE"):
            s.footage = [Path(p.strip()) for p in re.split(r"[,:]", e["CAMPMEMORIES_FOOTAGE"]) if p.strip()]
        s.data = Path(e.get("CAMPMEMORIES_DATA", str(s.data)))
        s.port = int(e.get("CAMPMEMORIES_PORT", s.port))
        s.token = e.get("CAMPMEMORIES_TOKEN", "").strip()
        s.scan_interval_s = float(e.get("CAMPMEMORIES_SCAN_INTERVAL", s.scan_interval_s))
        s.settle_s = float(e.get("CAMPMEMORIES_SETTLE", s.settle_s))
        s.lease_s = float(e.get("CAMPMEMORIES_LEASE", s.lease_s))
        s.stall_s = float(e.get("CAMPMEMORIES_STALL", s.stall_s))
        s.mac_address = e.get("CAMPMEMORIES_MAC_ADDRESS", "").strip()
        s.wake_at = e.get("CAMPMEMORIES_WAKE_AT", "").strip()
        s.wake_broadcast = e.get("CAMPMEMORIES_WAKE_BROADCAST", s.wake_broadcast).strip()
        s.cooldown_videos = int(e.get("CAMPMEMORIES_COOLDOWN_VIDEOS") or s.cooldown_videos)
        s.edits = Path(e["CAMPMEMORIES_EDITS"]) if e.get("CAMPMEMORIES_EDITS", "").strip() else None
        s.view_port = int(e.get("CAMPMEMORIES_VIEW_PORT") or 0)
        s.view_host = e.get("CAMPMEMORIES_VIEW_HOST", s.view_host).strip() or s.view_host
        s.index_needs = parse_needs(e.get("CAMPMEMORIES_INDEX_NEEDS"))
        for m in s.mac_addresses():
            parse_mac(m)  # a typo fails at start, not silently at 23:00
        if s.view_port and s.view_port == s.port:
            raise ValueError("CAMPMEMORIES_VIEW_PORT must differ from CAMPMEMORIES_PORT")
        if s.wake_at:
            s.wake_at = ", ".join(wake_times(s.wake_at))  # a typo fails at start; shown as "23:00, 11:00"
        return s

    def ensure_token(self) -> str:
        """Use CAMPMEMORIES_TOKEN if set; otherwise make one on first start and keep it in the data folder,
        so the user can copy it into the Mac app from the NAS's file browser."""
        if self.token:
            return self.token
        f = self.data / "token.txt"
        if f.exists() and f.read_text().strip():
            self.token = f.read_text().strip()
        else:
            self.data.mkdir(parents=True, exist_ok=True)
            self.token = secrets.token_urlsafe(24)
            f.write_text(self.token + "\n")
            try:
                f.chmod(0o600)
            except OSError:
                pass
        return self.token
