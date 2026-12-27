"""ESP32 bench: firmware download/flash, monitor, file upload, device registry."""

from pathlib import Path

__version__ = "0.1.0"

# Project root = parent of tools/
ROOT = Path(__file__).resolve().parents[2]
FIRMWARE_DIR = ROOT / "firmware"
BACKUP_DIR = ROOT / "backups"
LOG_DIR = ROOT / "logs"
DEVICES_FILE = ROOT / "devices.yaml"


class BenchError(Exception):
    """User-facing error (printed without traceback)."""
