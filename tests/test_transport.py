"""Port-enumeration and import-isolation pins (plan V22, §1.1 seam).

Evidence: Microcontroller.getPortList:141-179 keeps ports whose
descriptive name *contains* "USB Serial Port" (first match wins);
old driver's FT231X-only filter (STRATAVAC.py:212) is CONTRADICTED
(REPORT.md:57). Binding spec adds an FTDI/FT231X *fallback* when no
USB Serial Port entry exists -- pinned here; primary-match behaviour
is unaffected (mixed list must still pick the USB Serial Port entry).
"""

import os
import subprocess
import sys

import pytest

from fakes import empty_enumerator, make_enumerator, mixed_enumerator
from stratavac.errors import PortNotFoundError
from stratavac.transport import PortInfo, find_stratavac_port


def _device(result):
    """find_stratavac_port may return a device str or a PortInfo."""
    return result.device if isinstance(result, PortInfo) or hasattr(result, "device") else result


def test_find_stratavac_port_picks_usb_serial_port_among_decoys():
    # Decoys first, match in the middle: first *matching* entry wins,
    # and the primary vendor filter beats the FT231X fallback entry.
    assert _device(find_stratavac_port(mixed_enumerator())) == "COM7"


def test_find_stratavac_port_first_usb_serial_match_wins():
    enum = make_enumerator(
        [
            ("COM5", "USB Serial Port (COM5)"),
            ("COM7", "USB Serial Port (COM7)"),
        ]
    )
    assert _device(find_stratavac_port(enum)) == "COM5"


def test_find_stratavac_port_contains_match_not_equality():
    enum = make_enumerator([("COM11", "Some USB Serial Port device")])
    assert _device(find_stratavac_port(enum)) == "COM11"


@pytest.mark.parametrize("description", ["FT231X USB UART", "FTDI USB Serial Converter"])
def test_find_stratavac_port_ftdi_fallback(description):
    enum = make_enumerator([("COM9", description)])
    assert _device(find_stratavac_port(enum)) == "COM9"


def test_find_stratavac_port_none_raises():
    with pytest.raises(PortNotFoundError):
        find_stratavac_port(empty_enumerator())


def test_find_stratavac_port_no_match_raises():
    enum = make_enumerator([("COM3", "Bluetooth Serial Port"), ("COM4", "PCI Serial Port")])
    with pytest.raises(PortNotFoundError):
        find_stratavac_port(enum)


def test_portinfo_fields():
    p = PortInfo(device="COM7", description="USB Serial Port (COM7)")
    assert p.device == "COM7"
    assert p.description == "USB Serial Port (COM7)"


def test_package_imports_without_pyserial():
    """Core must import with ``serial`` blocked (absent by design here).

    Runs a subprocess with a meta_path blocker that makes any
    ``import serial`` fail, then imports stratavac and its core
    submodules. Exit code 0 + marker proves lazy serial importing.
    """
    src = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
    code = (
        "import sys\n"
        "class Blocker:\n"
        "    def find_spec(self, fullname, path=None, target=None):\n"
        "        if fullname == 'serial' or fullname.startswith('serial.'):\n"
        "            raise ImportError('serial blocked by test')\n"
        "        return None\n"
        "sys.meta_path.insert(0, Blocker())\n"
        "sys.modules.pop('serial', None)\n"
        "import stratavac\n"
        "import stratavac.protocol, stratavac.pressure, stratavac.transport, stratavac.errors\n"
        "print('IMPORT_OK')\n"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert "IMPORT_OK" in proc.stdout
