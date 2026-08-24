from __future__ import annotations

import pytest

from d100.transport import PortInfo, PrinterUnavailable, _auto_select

OUTGOING = PortInfo(
    device="COM6",
    description="Standard Serial over Bluetooth link (COM6)",
    hwid=r"BTHENUM\{00001101-0000-1000-8000-00805F9B34FB}_VID&000205AC_PID&0239"
         r"\7&1370A6BF&0&0231B16D7116_C00000000",
)

INCOMING = PortInfo(
    device="COM5",
    description="Standard Serial over Bluetooth link (COM5)",
    hwid=r"BTHENUM\{00001101-0000-1000-8000-00805F9B34FB}_LOCALMFG&0000"
         r"\7&1370A6BF&0&000000000000_00000000",
)

WIRED = PortInfo(device="COM3", description="USB Serial Device", hwid=r"USB\VID_1A86&PID_7523\5&1")


def test_outgoing_port_is_recognised():
    assert OUTGOING.is_bluetooth
    assert OUTGOING.is_spp
    assert OUTGOING.bluetooth_address == "0231B16D7116"
    assert OUTGOING.is_outgoing


def test_local_incoming_port_is_not_outgoing():
    assert INCOMING.is_bluetooth
    assert INCOMING.bluetooth_address == "000000000000"
    assert not INCOMING.is_outgoing


def test_wired_port_is_not_bluetooth():
    assert not WIRED.is_bluetooth
    assert not WIRED.is_outgoing
    assert WIRED.bluetooth_address == ""


def test_auto_select_prefers_the_outgoing_port():
    assert _auto_select([WIRED, INCOMING, OUTGOING]) == "COM6"


def test_auto_select_explains_when_only_the_incoming_port_exists():
    with pytest.raises(PrinterUnavailable, match="incoming"):
        _auto_select([WIRED, INCOMING])
