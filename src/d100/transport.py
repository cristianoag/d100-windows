"""Bluetooth SPP transport.

The D100 exposes a Bluetooth Classic Serial Port Profile. Once the printer is
paired, Windows creates an *outgoing* virtual COM port for it; writing bytes to
that port sends them to the printer.

Data is written in small bursts with a short pause between them because the
printer has a very small receive buffer. When the buffer fills, the printer
sends a ``0xAE`` flow-control notification which this module honours.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from typing import Iterable, Iterator

import serial
from serial.tools import list_ports

from .config import PrinterConfig
from .protocol import FLOW_PAUSE, FLOW_RESUME, NOTIFY_BUFFER_FLOW, PacketDecoder

log = logging.getLogger(__name__)

# Bluetooth Classic COM ports are enumerated as
#   BTHENUM\{00001101-...}_VID&...\7&xxxxxxxx&0&<12-hex-address>_C00000000
# where the address is all zeros for the local (incoming) port.
_SPP_SERVICE_UUID = "00001101"
_ADDRESS_RE = re.compile(r"&0&([0-9A-Fa-f]{12})_", re.IGNORECASE)


class PrinterUnavailable(RuntimeError):
    """The COM port could not be opened or no suitable port was found."""


@dataclass(frozen=True)
class PortInfo:
    device: str
    description: str
    hwid: str

    @property
    def is_bluetooth(self) -> bool:
        blob = f"{self.description} {self.hwid}".upper()
        return "BTHENUM" in blob or "BLUETOOTH" in blob

    @property
    def is_spp(self) -> bool:
        return _SPP_SERVICE_UUID in self.hwid.lower()

    @property
    def bluetooth_address(self) -> str:
        match = _ADDRESS_RE.search(self.hwid)
        return match.group(1).upper() if match else ""

    @property
    def is_outgoing(self) -> bool:
        """True for a port that connects out to a remote device."""
        address = self.bluetooth_address
        return bool(address) and address != "000000000000"

    @property
    def device_name(self) -> str:
        """Friendly name of the paired Bluetooth device, when it can be resolved."""
        return _bluetooth_device_name(self.bluetooth_address)

    def __str__(self) -> str:
        name = self.device_name
        return f"{self.device}  {name or self.description}"


def _bluetooth_device_name(address: str) -> str:
    if not address or address == "000000000000":
        return ""
    try:
        import winreg
    except ImportError:  # pragma: no cover - non-Windows
        return ""
    path = rf"SYSTEM\CurrentControlSet\Enum\BTHENUM\DEV_{address}"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as parent:
            index = 0
            while True:
                child = winreg.EnumKey(parent, index)
                with winreg.OpenKey(parent, child) as node:
                    try:
                        return str(winreg.QueryValueEx(node, "FriendlyName")[0])
                    except FileNotFoundError:
                        index += 1
    except OSError:
        return ""


def list_serial_ports() -> list[PortInfo]:
    """All COM ports currently known to Windows."""
    return [
        PortInfo(device=p.device, description=p.description or "", hwid=p.hwid or "")
        for p in sorted(list_ports.comports(), key=lambda p: p.device)
    ]


def _auto_select(ports: list[PortInfo]) -> str:
    """Pick the most likely printer port.

    Only outgoing Bluetooth SPP ports can reach a remote device; the local
    incoming port (address 000000000000) never can. A port whose paired device
    is named like a printer wins over any other.
    """
    outgoing = [p for p in ports if p.is_bluetooth and p.is_outgoing]
    if not outgoing:
        incoming = [p for p in ports if p.is_bluetooth]
        hint = (
            f" Only the local incoming port ({', '.join(p.device for p in incoming)}) was found, "
            "which cannot reach the printer."
            if incoming
            else ""
        )
        raise PrinterUnavailable(
            "No outgoing Bluetooth serial port found." + hint + " Pair the D100, then add an "
            "outgoing port under Settings > Bluetooth & devices > More Bluetooth settings > "
            "COM Ports > Add."
        )

    preferred = [p for p in outgoing if p.device_name.upper().startswith(("D100", "D110", "D11"))]
    candidates = preferred or outgoing
    if len(candidates) > 1:
        log.warning(
            "Several outgoing Bluetooth ports found (%s); using %s. Set printer.port explicitly.",
            ", ".join(f"{p.device} = {p.device_name or p.description}" for p in candidates),
            candidates[0].device,
        )
    chosen = candidates[0]
    log.info("auto-selected %s (%s)", chosen.device, chosen.device_name or chosen.description)
    return chosen.device


def resolve_port(requested: str) -> str:
    """Turn a configured port value into a concrete COM port name.

    ``auto`` picks the outgoing Bluetooth SPP port of a D100-like device. A bare
    name such as ``COM7`` is returned unchanged. Any other value is matched
    against port names and descriptions.
    """
    ports = list_serial_ports()
    if requested and requested.lower() != "auto":
        for port in ports:
            if port.device.lower() == requested.lower():
                return port.device
        matches = [p for p in ports if requested.lower() in f"{p} {p.description}".lower()]
        if len(matches) == 1:
            return matches[0].device
        if len(matches) > 1:
            raise PrinterUnavailable(
                f"'{requested}' matches several ports: " + ", ".join(p.device for p in matches)
            )
        # Not in the list, but the user may know better (ports can be hidden).
        return requested

    return _auto_select(ports)


class PrinterLink:
    """An open SPP connection to the printer."""

    def __init__(self, cfg: PrinterConfig) -> None:
        self._cfg = cfg
        self.port_name = resolve_port(cfg.port)
        self._decoder = PacketDecoder()
        self._paused = False
        try:
            self._serial = serial.Serial(
                self.port_name,
                cfg.baud,
                timeout=0.05,
                write_timeout=cfg.write_timeout_s,
            )
        except serial.SerialException as exc:
            raise PrinterUnavailable(
                f"Could not open {self.port_name}: {exc}. "
                "Make sure the printer is on, paired, and not in use by another program."
            ) from exc
        self._serial.reset_input_buffer()
        self._serial.reset_output_buffer()
        if cfg.connect_delay_ms > 0:
            time.sleep(cfg.connect_delay_ms / 1000.0)
        log.debug("opened %s after a %d ms settle delay", self.port_name, cfg.connect_delay_ms)

    def __enter__(self) -> "PrinterLink":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        try:
            self._serial.flush()
        except Exception:  # pragma: no cover - best effort on teardown
            pass
        self._serial.close()

    # -- writing ---------------------------------------------------------- #

    def write(self, data: bytes) -> None:
        """Write one blob using the configured burst size and pacing."""
        delay = max(0.0, self._cfg.chunk_delay_ms / 1000.0)
        chunk_size = max(1, self._cfg.chunk_size)
        for offset in range(0, len(data), chunk_size):
            if self._cfg.flow_control:
                self._wait_while_paused()
            self._serial.write(data[offset : offset + chunk_size])
            if delay:
                time.sleep(delay)
            if self._cfg.flow_control:
                self._drain_input()
        self._serial.flush()

    def write_stream(self, chunks: Iterable[bytes]) -> int:
        """Write an iterable of packets, buffering them into transport bursts."""
        total = 0
        buffer = bytearray()
        limit = max(1, self._cfg.chunk_size) * 8
        for chunk in chunks:
            buffer += chunk
            if len(buffer) >= limit:
                self.write(bytes(buffer))
                total += len(buffer)
                buffer.clear()
        if buffer:
            self.write(bytes(buffer))
            total += len(buffer)
        return total

    # -- flow control ------------------------------------------------------ #

    def _drain_input(self) -> None:
        waiting = self._serial.in_waiting
        if not waiting:
            return
        for packet in self._decoder.feed(self._serial.read(waiting)):
            if packet.opcode != NOTIFY_BUFFER_FLOW or packet.flags != 1:
                continue
            if packet.payload == FLOW_PAUSE:
                self._paused = True
                log.debug("printer buffer full - pausing")
            elif packet.payload == FLOW_RESUME:
                self._paused = False
                log.debug("printer buffer drained - resuming")

    def _wait_while_paused(self) -> None:
        if not self._paused:
            return
        deadline = time.monotonic() + self._cfg.flow_timeout_s
        while self._paused and time.monotonic() < deadline:
            time.sleep(0.01)
            self._drain_input()
        if self._paused:
            log.warning("printer stayed paused for %.0fs - continuing anyway", self._cfg.flow_timeout_s)
            self._paused = False

    def read_replies(self, timeout_s: float = 1.0) -> Iterator[bytes]:
        """Yield raw reply packets received within ``timeout_s``."""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            waiting = self._serial.in_waiting
            if waiting:
                for packet in self._decoder.feed(self._serial.read(waiting)):
                    yield packet.raw
            else:
                time.sleep(0.02)
