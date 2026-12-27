"""Chip detection through esptool (works whatever firmware is on the board)."""

from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field

from . import BenchError


@dataclass
class ChipInfo:
    port: str
    family: str  # ESP32, ESP32-S3, ESP32-C3, ...
    description: str  # e.g. "ESP32-PICO-D4", "ESP32-S3 (QFN56)"
    revision: str | None
    features: list[str] = field(default_factory=list)
    mac: str | None = None
    crystal_mhz: int | None = None
    flash_size: str | None = None  # "4MB"
    flash_mb: int | None = None
    psram_mb: int | None = None  # embedded PSRAM only (external PSRAM is not visible)
    flash_manufacturer: str | None = None
    flash_device: str | None = None

    @property
    def single_core(self) -> bool:
        return any("Single Core" in f for f in self.features)

    def to_dict(self) -> dict:
        return asdict(self)


def esptool(args: list[str], capture: bool = False, check: bool = True):
    cmd = [sys.executable, "-m", "esptool", *args]
    if capture:
        res = subprocess.run(cmd, capture_output=True, text=True)
        if check and res.returncode != 0:
            raise BenchError(f"esptool a échoué ({' '.join(args)}):\n{res.stdout}\n{res.stderr}")
        return res
    res = subprocess.run(cmd)
    if check and res.returncode != 0:
        raise BenchError(f"esptool a échoué ({' '.join(args)})")
    return res


SAFE_BAUD = 115200


def esptool_fast(port: str, baud: int, args: list[str]) -> int:
    """Run a flash/read command at `baud`, retry at 115200 if the USB-UART bridge can't keep up.

    Returns the baud rate that worked.
    """
    res = esptool(["--port", port, "--baud", str(baud), *args], check=False)
    if res.returncode == 0:
        return baud
    if baud <= SAFE_BAUD:
        raise BenchError(f"esptool a échoué ({' '.join(args)})")
    print(f"! échec à {baud} bauds, nouvelle tentative à {SAFE_BAUD}"
          " (astuce: overrides.baud: 115200 dans devices.yaml)", flush=True)
    esptool(["--port", port, "--baud", str(SAFE_BAUD), *args])
    return SAFE_BAUD


def _search(pattern: str, text: str) -> str | None:
    m = re.search(pattern, text, re.MULTILINE)
    return m.group(1).strip() if m else None


def parse_esptool_output(port: str, out: str) -> ChipInfo:
    family = _search(r"Detecting chip type\.\.\.\s*(\S+)", out)
    m = re.search(r"^(?:Chip type:|Chip is)\s*(.+?)\s*\(revision (v[\d.]+)\)", out, re.MULTILINE)
    description, revision = (m.group(1), m.group(2)) if m else (family, None)
    if not family:
        raise BenchError("Impossible d'identifier la puce (sortie esptool inattendue).")
    feats = _search(r"^Features:\s*(.+)$", out)
    features = [f.strip() for f in feats.split(",")] if feats else []
    crystal = _search(r"Crystal(?: frequency| is)?:?\s*(\d+)\s*MHz", out)
    flash_size = _search(r"Detected flash size:\s*(\S+)", out)
    flash_mb = None
    if flash_size and flash_size.upper().endswith("MB"):
        flash_mb = int(flash_size[:-2])
    psram_mb = None
    for f in features:
        pm = re.search(r"(?:Embedded )?PSRAM(?: (\d+)MB)?", f)
        if pm and "PSRAM" in f:
            psram_mb = int(pm.group(1)) if pm.group(1) else 2
    return ChipInfo(
        port=port,
        family=family.upper(),
        description=description,
        revision=revision,
        features=features,
        mac=_search(r"^MAC:\s*([0-9a-fA-F:]{17})", out),
        crystal_mhz=int(crystal) if crystal else None,
        flash_size=flash_size,
        flash_mb=flash_mb,
        psram_mb=psram_mb,
        flash_manufacturer=_search(r"^Manufacturer:\s*(\S+)", out),
        flash_device=_search(r"^Device:\s*(\S+)", out),
    )


def detect(port: str, baud: int = 115200) -> ChipInfo:
    """Query the chip in ROM bootloader mode, then hard-reset it back to its firmware."""
    res = esptool(["--port", port, "--baud", str(baud), "flash-id"], capture=True, check=False)
    out = res.stdout + res.stderr
    if res.returncode != 0:
        raise BenchError(
            f"esptool n'a pas pu se connecter à {port}.\n"
            "Port occupé (moniteur ouvert ?) ou carte à mettre en mode boot (BOOT + RESET).\n"
            + out[-800:]
        )
    return parse_esptool_output(port, out)
