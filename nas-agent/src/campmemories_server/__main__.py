"""Starts the server app: the folder scanner, the daily wake-up, and the HTTP API."""

from __future__ import annotations

import logging
import os
import signal
import threading
from datetime import datetime

from . import __version__
from .api import App, make_server
from .notify import Notifier
from .hardware import capabilities
from .library import Library
from .scan import Scanner
from .settings import Settings, with_old_names
from .store import INDEX_LAYER, INDEX_LAYERS, Store, now
from .wake import next_wake, send_wake

log = logging.getLogger("campmemories")


class Service:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.settings.data.mkdir(parents=True, exist_ok=True)
        self.token = settings.ensure_token()
        # Describing is part of indexing unless CAMPMEMORIES_INDEX_NEEDS leaves it out.
        self.store = Store(settings.db_path, INDEX_LAYERS if "describe" in settings.index_needs else (INDEX_LAYER,))
        self.library = Library(self.store, settings)
        self.scanner = Scanner(self.store, settings, self.library.adopt)
        self.stop = threading.Event()
        self.scan_now = threading.Event()
        self.last_scan: dict = {}
        self.last_wake: str | None = None
        self.caps = capabilities()
        waker = self.wake if settings.mac_address else None
        self.app = App(self.store, settings, self.scan_now.set, self.status_extra, waker, self.library)
        self.notifier = Notifier(self.store)

    def status_extra(self) -> dict:
        s = self.settings
        nxt = next_wake(s.wake_at, datetime.now()).isoformat(timespec="minutes") if s.wake_at and s.mac_address else None
        return {"last_scan": self.last_scan, "wake": {"mac_address_set": bool(s.mac_address), "macs": len(s.mac_addresses()), "daily_at": s.wake_at or None,
                                                       "next": nxt, "last_sent": self.last_wake},
                "nas": self.caps}

    def wake(self) -> None:
        # Every Mac: one that wakes and finds nothing it can do goes back to sleep on its own.
        failed = None
        for mac in self.settings.mac_addresses():
            try:
                send_wake(mac, self.settings.wake_broadcast)
                log.info("sent Wake-on-LAN to %s", mac)
            except OSError as e:
                failed = e
                log.warning("Wake-on-LAN to %s failed: %s", mac, e)
        self.last_wake = datetime.now().isoformat(timespec="seconds")
        if failed:
            raise failed

    def scan_loop(self) -> None:
        first = True
        while not self.stop.is_set():
            t = now()
            try:
                reports = self.scanner.scan_all(t)
                self.last_scan = {"at": datetime.fromtimestamp(t).isoformat(timespec="seconds"),
                                  "seconds": round(now() - t, 1), "folders": [r.__dict__ for r in reports]}
                added = sum(r.new_clips for r in reports)
                if added:
                    log.info("scan: %d new clip(s)", added)
                if first:
                    adopted = self.library.adopt_all(now())
                    if adopted:
                        log.info(".cc-index: took results for %d clip(s) from their .cc-index folders", adopted)
                    first = False
                queued = self.store.queue_pooled(now())
                if queued:
                    log.info("pool: %d clip(s) queued for indexing", queued)
                filled = self.library.fill_sidecars(now())
                if filled:
                    log.info(".cc-index: wrote %d missing file(s) from the catalog", filled)
            except Exception:  # noqa: BLE001 - keep scanning on the next tick
                log.exception("scan failed")
            self.scan_now.wait(self.settings.scan_interval_s)
            self.scan_now.clear()

    def wake_loop(self) -> None:
        if not (self.settings.wake_at and self.settings.mac_address):
            return
        while not self.stop.is_set():
            target = next_wake(self.settings.wake_at, datetime.now())
            if self.stop.wait((target - datetime.now()).total_seconds()):
                return
            if self.store.waiting_jobs(now()):
                try:
                    self.wake()
                except OSError:
                    log.exception("Wake-on-LAN failed")
            else:
                log.info("wake time: no jobs waiting, letting the Mac sleep")

    def notify_loop(self) -> None:
        """Phone alerts (ntfy): every 20 s, what changed since the last look. Nothing is sent while no topic is set."""
        while not self.stop.wait(20):
            try:
                self.notifier.check(self.app.live({}, {}))
            except Exception:  # noqa: BLE001 - alerts never stop the server
                log.exception("alert check failed")

    def run(self) -> None:
        srv = make_server(self.app, self.token, port=self.settings.port)
        servers = [srv]
        threads = [threading.Thread(target=self.scan_loop, daemon=True, name="scan"),
                   threading.Thread(target=self.wake_loop, daemon=True, name="wake"),
                   threading.Thread(target=self.notify_loop, daemon=True, name="alerts"),
                   threading.Thread(target=srv.serve_forever, daemon=True, name="http")]
        if self.settings.view_port:
            view = make_server(self.app, self.token, self.settings.view_host, self.settings.view_port, view_only=True)
            servers.append(view)
            threads.append(threading.Thread(target=view.serve_forever, daemon=True, name="view"))
            log.info("view-only live page on %s:%d (for a Cloudflare tunnel; keep Access in front of it)",
                     self.settings.view_host, self.settings.view_port)
        for t in threads:
            t.start()
        log.info("CampMemories.ai server %s on port %d, watching %s", __version__, self.settings.port,
                 ", ".join(str(p) for p in self.settings.roots()) or "nothing yet")
        if not os.environ.get("CAMPMEMORIES_TOKEN"):
            log.info("access token: in %s", self.settings.data / "token.txt")

        def shutdown(*_):
            self.stop.set()
            self.scan_now.set()

        signal.signal(signal.SIGTERM, shutdown)
        signal.signal(signal.SIGINT, shutdown)
        self.stop.wait()
        for x in servers:
            x.shutdown()
        log.info("stopped")


def main() -> None:
    os.environ.update(with_old_names(dict(os.environ)))   # an older compose.yaml's SHERPA_* settings
    logging.basicConfig(level=os.environ.get("CAMPMEMORIES_LOG", "INFO").upper(),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    Service(Settings.from_env()).run()


if __name__ == "__main__":
    main()
