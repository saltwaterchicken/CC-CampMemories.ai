"""CampMemories.ai server app.

Runs in plain Docker on the NAS (Synology DSM, UGREEN UGOS, Unraid or any Linux box). It stores, indexes,
queues and wakes the Mac. It never transcodes, never runs AI, and only ever reads the footage.
"""

__version__ = "0.1.0"
API_VERSION = 1


def code_id() -> str:
    """A fingerprint of this server's code (its .py files and pages). The Mac app's build records the fingerprint
    of the server code from the same commit, so the pages can tell whether the NAS runs that code. Nothing else
    may change it: no clock, no paths."""
    import hashlib
    from pathlib import Path

    root = Path(__file__).resolve().parent
    h = hashlib.sha256()
    for f in sorted(root.rglob("*")):
        if f.is_file() and f.suffix in (".py", ".html", ".js", ".css") and "__pycache__" not in f.parts:
            h.update(f.relative_to(root).as_posix().encode() + b"\0" + f.read_bytes())
    return h.hexdigest()[:8]
