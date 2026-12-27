"""Device registry stored in devices.yaml (keyed by MAC address).

Fields `name`, `notes` and `overrides` are user-owned: they are kept on every update.
`overrides` lets you pin the firmware choice for one device, e.g.:

    overrides:
      micropython_board: ESP32_GENERIC
      micropython_variant: SPIRAM
      circuitpython_board: m5stack_atom_matrix
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import yaml

from . import DEVICES_FILE, BenchError

HEADER = (
    "# Registre des ESP32 du banc (généré par `make devices-save`).\n"
    "# Clé = adresse MAC. Champs éditables à la main: name, notes, overrides.\n"
)
USER_FIELDS = ("name", "notes", "overrides")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Registry:
    def __init__(self, path: Path, devices: dict[str, dict]):
        self.path = path
        self.devices = devices

    @classmethod
    def load(cls, path: Path = DEVICES_FILE) -> "Registry":
        if not path.exists():
            return cls(path, {})
        data = yaml.safe_load(path.read_text()) or {}
        return cls(path, data.get("devices") or {})

    def save(self) -> None:
        body = yaml.safe_dump(
            {"devices": self.devices}, sort_keys=False, allow_unicode=True, default_flow_style=False
        )
        tmp = self.path.with_suffix(".yaml.tmp")
        tmp.write_text(HEADER + body)
        tmp.replace(self.path)

    def find(self, ident: str) -> dict | None:
        """Lookup by MAC (any case, with/without ':') or by name."""
        norm = ident.lower().replace("-", ":")
        for mac, rec in self.devices.items():
            if mac.lower() == norm or mac.replace(":", "").lower() == norm.replace(":", ""):
                return rec
            if rec.get("name") == ident:
                return rec
        return None

    def upsert(self, mac: str, data: dict, name: str | None = None, notes: str | None = None) -> dict:
        if not mac:
            raise BenchError("MAC introuvable: impossible d'enregistrer le device.")
        mac = mac.lower()
        old = self.devices.get(mac, {})
        rec: dict = {"name": name or old.get("name") or f"esp-{mac.replace(':', '')[-6:]}", "mac": mac}
        rec.update({k: v for k, v in data.items() if k not in (*USER_FIELDS, "mac")})
        # keep previous firmware info when not re-probed
        if "firmware" not in data and "firmware" in old:
            rec["firmware"] = old["firmware"]
        rec["notes"] = notes if notes is not None else old.get("notes", "")
        rec["overrides"] = old.get("overrides") or {}
        rec["first_seen"] = old.get("first_seen") or _now()
        rec["last_seen"] = _now()
        self.devices[mac] = rec
        return rec

    def set_firmware(self, mac: str | None, fw: dict) -> bool:
        if not mac or mac.lower() not in self.devices:
            return False
        self.devices[mac.lower()]["firmware"] = fw
        self.devices[mac.lower()]["last_seen"] = _now()
        return True

    def remove(self, ident: str) -> bool:
        rec = self.find(ident)
        if rec is None:
            return False
        del self.devices[rec["mac"]]
        return True

    def overrides_for(self, mac: str | None) -> dict:
        if not mac:
            return {}
        rec = self.devices.get(mac.lower())
        return (rec or {}).get("overrides") or {}
