"""RAW (JetDirect / port 9100) listener that receives Windows spool data.

The Windows print queue uses a Standard TCP/IP Port pointed at
``127.0.0.1:9100``. For every job the spooler opens a TCP connection, streams
the rendered page description language, and closes it. This server accepts that
stream, converts it, and forwards it to the printer over Bluetooth.

Jobs are serialised with a lock because there is only one physical printer.
"""

from __future__ import annotations

import datetime as _dt
import logging
import os
import socket
import socketserver
import threading
from typing import Callable

from . import pdl
from .config import Config
from .job import print_pages
from .transport import PrinterUnavailable

log = logging.getLogger(__name__)

_print_lock = threading.Lock()
_first_job = True


class _Handler(socketserver.BaseRequestHandler):
    config: Config
    on_job: Callable[[bytes], None] | None = None

    def handle(self) -> None:
        peer = f"{self.client_address[0]}:{self.client_address[1]}"
        log.info("job connection from %s", peer)
        data = self._receive()
        if not data:
            log.warning("empty job from %s - ignored", peer)
            return
        log.info("received %d bytes (%s)", len(data), pdl.sniff(data))
        self._spool_copy(data)
        try:
            handle_job(data, self.config)
        except PrinterUnavailable as exc:
            log.error("printer unavailable: %s", exc)
        except pdl.UnsupportedFormat as exc:
            log.error("cannot render job: %s", exc)
        except Exception:
            log.exception("job failed")

    def _receive(self) -> bytes:
        limit = self.config.server.max_job_bytes
        self.request.settimeout(self.config.server.idle_timeout_s)
        buffer = bytearray()
        while True:
            try:
                chunk = self.request.recv(65536)
            except socket.timeout:
                log.warning("job stream idle for %.0fs - closing", self.config.server.idle_timeout_s)
                break
            if not chunk:
                break
            buffer += chunk
            if len(buffer) > limit:
                log.error("job exceeded server.max_job_bytes (%d) - truncated", limit)
                break
        return bytes(buffer)

    def _spool_copy(self, data: bytes) -> None:
        directory = self.config.server.spool_dir
        if not directory:
            return
        os.makedirs(directory, exist_ok=True)
        stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        path = os.path.join(directory, f"job-{stamp}.prn")
        with open(path, "wb") as handle:
            handle.write(data)
        log.info("spool copy written to %s", path)


def handle_job(data: bytes, config: Config) -> None:
    """Render one spool blob and send it to the printer."""
    global _first_job
    pages = pdl.decode(data, target_width=config.printer.width_px, dpi=config.printer.dpi)
    with _print_lock:
        skip = _first_job and config.escpos.form_feed_skip_first
        if skip:
            # The roll is assumed to be sitting at a label edge already, so
            # searching for the next gap would only eject a blank label.
            log.info("first job of this session - skipping the top-of-form search")
        _first_job = False
        result = print_pages(pages, config, skip_first_form_feed=skip)
    log.info(
        "printed %d page(s), %d dot rows, %d bytes on the wire",
        result.pages,
        result.rows,
        result.bytes_sent,
    )


class RawPrintServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def serve(config: Config) -> None:
    """Run the listener until interrupted."""
    handler = type("_BoundHandler", (_Handler,), {"config": config})
    address = (config.server.host, config.server.port)
    with RawPrintServer(address, handler) as server:
        log.info("listening for print jobs on %s:%d", *address)
        log.info("printer port: %s @ %d baud", config.printer.port, config.printer.baud)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            log.info("stopping")
