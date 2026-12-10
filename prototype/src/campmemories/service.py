"""Run the worker in the background on a headless Mac: a launchd agent that starts at login, restarts it if it
stops, and logs to ~/Library/Logs/CampMemories/worker.log.

The Mac app (CC CampMemories.ai) builds that environment itself from the copy of the worker it carries, then runs
`campmemories service install --no-sync` from it. From a checkout,
`campmemories service install` copies the worker into its own environment in Application Support (from this
checkout, with the locked dependencies), so the background job never reads the Documents folder, which macOS
guards. Run install again after pulling new code. The token is copied into a private file there too.
"""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from .media import OLD_LABEL, move_old_folders

LABEL = "ai.campmemories.worker"
HOME = Path.home()
APP_DIR = HOME / "Library" / "Application Support" / "CampMemories" / "worker"
VENV = APP_DIR / "venv"
TOKEN = APP_DIR / "token"
PLIST = HOME / "Library" / "LaunchAgents" / f"{LABEL}.plist"
LOG = HOME / "Library" / "Logs" / "CampMemories" / "worker.log"
BIN = APP_DIR / "bin"  # the ffmpeg and ffprobe the Mac app carries, copied here; found before Homebrew's
PATH = f"{BIN}:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
PROJECT = Path(__file__).resolve().parents[2]  # the prototype folder of this checkout


def _domain() -> str:
    return f"gui/{os.getuid()}"


def _launchctl(*args: str, check: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True, check=check)


def worker_args(args) -> list[str]:
    out = ["worker", "--watch", "--server", args.server, "--token-file", str(TOKEN), "--season", args.season]
    for s in args.share:
        out += ["--share", s]
    if args.edits_out:
        out += ["--edits-out", args.edits_out]
    if args.name:
        out += ["--name", args.name]
    if args.no_transcribe:
        out.append("--no-transcribe")
    return out


def plist(args) -> dict:
    return {
        "Label": LABEL,
        "ProgramArguments": [str(VENV / "bin" / "campmemories"), *worker_args(args)],
        "RunAtLoad": True,
        "KeepAlive": True,          # restarted if it stops or crashes
        "ThrottleInterval": 30,     # at most one restart every 30 s
        "StandardOutPath": str(LOG),
        "StandardErrorPath": str(LOG),
        "EnvironmentVariables": {"PATH": PATH, "PYTHONUNBUFFERED": "1"},
        "WorkingDirectory": str(APP_DIR),
    }


def install(args) -> int:
    if not shutil.which("ffmpeg", path=PATH):
        print("campmemories service: ffmpeg isn't installed (the Mac app brings its own; from a checkout: "
              "brew install ffmpeg)", file=sys.stderr)
        return 2
    uv = shutil.which("uv") or shutil.which("uv", path=PATH)
    if not uv and not args.no_sync:
        print("campmemories service: needs uv (brew install uv)", file=sys.stderr)
        return 2
    # Before the rename to CampMemories.ai the worker was com.ccvideosherpa.worker in CCVideoSherpa folders:
    # stop and remove that one, then move its folders (cache, catalogs, log, saved token) to the new names.
    _launchctl("bootout", f"{_domain()}/{OLD_LABEL}")
    (PLIST.parent / f"{OLD_LABEL}.plist").unlink(missing_ok=True)
    for moved in move_old_folders():
        print(f"  moved to the new name: {moved}")
    token = ""
    if args.token_file:
        token = Path(args.token_file).expanduser().read_text().strip()
    elif TOKEN.exists():
        token = TOKEN.read_text().strip()  # reinstalling: keep the token already saved
    if not token:
        print("campmemories service: needs --token-file (the server's token.txt, or a file holding it)", file=sys.stderr)
        return 2
    for s in args.share:
        name, sep, path = s.partition("=")
        if not sep:
            print(f"campmemories service: --share needs NAME=FOLDER, not {s!r}", file=sys.stderr)
            return 2
        if not Path(path).expanduser().is_dir():
            print(f"  note: {path} isn't mounted right now; the worker waits for it")
    if args.edits_out and not Path(args.edits_out).expanduser().is_dir():
        print(f"  note: {args.edits_out} isn't there right now; the worker waits for it")

    APP_DIR.mkdir(parents=True, exist_ok=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    TOKEN.write_text(token + "\n")
    TOKEN.chmod(0o600)

    if not args.no_sync:
        print("Installing the worker into Application Support (first time: a few minutes)…", flush=True)
        extras = [] if args.core_only else ["--all-extras"]
        env = {**os.environ, "UV_PROJECT_ENVIRONMENT": str(VENV)}
        r = subprocess.run([uv, "sync", "--locked", "--no-dev", "--no-editable", *extras, "--project", str(PROJECT)],
                           env=env)
        if r.returncode:
            print("campmemories service: installing the worker failed (see above)", file=sys.stderr)
            return 1
    elif not (VENV / "bin" / "campmemories").exists():
        print(f"campmemories service: --no-sync, but there's no worker environment in {VENV}", file=sys.stderr)
        return 2

    _launchctl("bootout", f"{_domain()}/{LABEL}")  # an older copy, if loaded
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    with PLIST.open("wb") as fh:
        plistlib.dump(plist(args), fh)
    with LOG.open("a") as fh:
        fh.write(f"\n--- installed {datetime.now().isoformat(timespec='seconds')} ---\n")
    r = _launchctl("bootstrap", _domain(), str(PLIST))
    if r.returncode:
        print(f"campmemories service: launchctl couldn't start it: {r.stderr.strip()}", file=sys.stderr)
        return 1
    print(f"\nThe worker runs in the background now, and again at every login.\n"
          f"  Log:     {LOG}\n"
          f"  Status:  campmemories service status\n"
          f"  Stop:    campmemories service uninstall\n"
          f"After pulling new code, run the same install command again (the token is kept).")
    return 0


def uninstall(args) -> int:
    _launchctl("bootout", f"{_domain()}/{LABEL}")
    PLIST.unlink(missing_ok=True)
    print("The background worker is stopped and won't start at login. Its environment and log are kept in\n"
          f"  {APP_DIR}\n  {LOG}")
    return 0


def status(args) -> int:
    r = _launchctl("print", f"{_domain()}/{LABEL}")
    if r.returncode:
        print("Not installed (or not loaded). Install it with `campmemories service install ...`.")
    else:
        info = {k.strip(): v.strip() for k, _, v in (line.partition(" = ") for line in r.stdout.splitlines()) if v}
        print(f"Installed. State: {info.get('state', '?')}"
              + (f", pid {info['pid']}" if info.get("pid") else "")
              + (f", last exit: {info['last exit code']}" if info.get("last exit code") else ""))
    if LOG.exists():
        lines = LOG.read_text(errors="replace").splitlines()[-args.lines:]
        print(f"\nLast {len(lines)} line(s) of {LOG}:")
        print("\n".join("  " + x for x in lines))
        if any("Operation not permitted" in x for x in lines):
            print("\nmacOS is blocking it from a folder. See 'If macOS blocks the worker' in docs/install.md.")
    return 0


def add_parser(sub, common) -> None:
    from datetime import datetime as _dt
    s = sub.add_parser("service", help="run the worker in the background (launchd), from login on")
    ss = s.add_subparsers(dest="action", required=True)
    i = ss.add_parser("install", help="install or update the background worker and start it")
    i.add_argument("--server", required=True, help="e.g. http://nas.local:8750")
    i.add_argument("--token-file", help="the server's token.txt (or a file holding the token); kept on reinstall")
    i.add_argument("--share", action="append", default=[], required=True, metavar="NAME=FOLDER",
                   help="where a server share is mounted on this Mac, e.g. Footage=/Volumes/Footage (repeatable)")
    i.add_argument("--edits-out", help="make the queued edits into this folder, e.g. \"/Volumes/CampMemories Edits\"")
    i.add_argument("--season", default=str(_dt.now().year))
    i.add_argument("--name", help="this Mac's name on the server (default: its host name)")
    i.add_argument("--no-transcribe", action="store_true", help="skip speech-to-text")
    i.add_argument("--core-only", action="store_true", help="skip the speech, music and vision extras")
    i.add_argument("--no-sync", action="store_true",
                   help="the environment in Application Support is already built (the Mac app does this)")
    i.set_defaults(func=install)
    u = ss.add_parser("uninstall", help="stop it and don't start it at login")
    u.set_defaults(func=uninstall)
    st = ss.add_parser("status", help="is it running, and the end of its log")
    st.add_argument("--lines", type=int, default=20)
    st.set_defaults(func=status)
