"""Serial port discovery and selection."""

from __future__ import annotations

from serial.tools import list_ports

from . import BenchError

# USB-UART bridges and native USB commonly found on ESP32 boards.
KNOWN_VIDS = {
    0x10C4: "Silicon Labs CP210x",
    0x1A86: "WCH CH34x/CH9102",
    0x0403: "FTDI",
    0x303A: "Espressif native USB",
    0x239A: "Adafruit",
    0x0D28: "ARM mbed/DAPLink",
}
NAME_HINTS = ("usbserial", "usbmodem", "wchusbserial", "SLAB_USBtoUART", "ttyUSB", "ttyACM")


def port_info(p) -> dict:
    return {
        "port": p.device,
        "vid": f"0x{p.vid:04x}" if p.vid is not None else None,
        "pid": f"0x{p.pid:04x}" if p.pid is not None else None,
        "serial_number": p.serial_number,
        "manufacturer": p.manufacturer,
        "product": p.product,
        "location": p.location,
        "bridge": KNOWN_VIDS.get(p.vid),
    }


def candidate_ports() -> list[dict]:
    """Ports that look like an ESP32 board (known USB VID or typical device name)."""
    found = []
    for p in sorted(list_ports.comports(), key=lambda x: x.device):
        if p.device.startswith("/dev/tty."):
            continue  # macOS: prefer /dev/cu.* (does not block on DCD)
        if p.vid in KNOWN_VIDS or any(h in p.device for h in NAME_HINTS):
            found.append(port_info(p))
    return found


def find_port_by_usb(serial_number: str | None, location: str | None) -> str | None:
    for info in candidate_ports():
        if serial_number and info["serial_number"] == serial_number:
            return info["port"]
    for info in candidate_ports():
        if location and info["location"] == location:
            return info["port"]
    return None


def resolve_port(port: str | None = None, device: str | None = None) -> str:
    """Pick the serial port: explicit PORT > DEVICE from registry > single connected board."""
    if port:
        return port
    if device:
        from .devices import Registry

        rec = Registry.load().find(device)
        if rec is None:
            raise BenchError(f"Device '{device}' inconnu dans devices.yaml (make devices-list).")
        usb = rec.get("usb") or {}
        found = find_port_by_usb(usb.get("serial_number"), usb.get("location"))
        if found:
            return found
        if usb.get("port"):
            return usb["port"]
        raise BenchError(f"Device '{device}' enregistré mais non connecté.")
    ports = candidate_ports()
    if not ports:
        raise BenchError("Aucun ESP32 détecté sur USB. Branchez une carte ou passez PORT=/dev/...")
    if len(ports) > 1:
        listing = "\n".join(f"  - {p['port']} ({p['bridge'] or p['product'] or '?'})" for p in ports)
        raise BenchError(
            "Plusieurs ports candidats, précisez PORT=... ou DEVICE=...:\n" + listing
        )
    return ports[0]["port"]


def port_details(port: str) -> dict:
    for p in list_ports.comports():
        if p.device == port:
            return port_info(p)
    return {"port": port}
