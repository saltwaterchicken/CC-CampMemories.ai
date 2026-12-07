"""What the NAS has, reported to the Mac (the plan's "capability-aware agent").

This is information only. The server app never transcodes or runs AI, whatever it finds here.
"""

from __future__ import annotations

import os
import platform
from pathlib import Path


def _read(path: str) -> str:
    try:
        return Path(path).read_text(errors="ignore")
    except OSError:
        return ""


def capabilities() -> dict:
    cpu = ""
    for line in _read("/proc/cpuinfo").splitlines():
        if line.lower().startswith(("model name", "hardware", "processor")) and ":" in line:
            value = line.split(":", 1)[1].strip()
            if value and not value.isdigit():
                cpu = value
                break
    mem_kb = 0
    for line in _read("/proc/meminfo").splitlines():
        if line.startswith("MemTotal:"):
            mem_kb = int(line.split()[1])
    dri = Path("/dev/dri")
    return {
        "arch": platform.machine(),
        "cpu": cpu or platform.processor() or "unknown",
        "cores": os.cpu_count() or 0,
        "memory_gb": round(mem_kb / 1024 / 1024, 1) if mem_kb else None,
        # A graphics device is only visible if the user passed /dev/dri into the container
        "graphics_device": dri.exists() and any(dri.iterdir()),
        "transcodes": False,
        "runs_ai": False,
    }
