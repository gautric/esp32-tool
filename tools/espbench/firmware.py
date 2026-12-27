"""Resolve and download the latest MicroPython / CircuitPython firmware for a chip."""

from __future__ import annotations

import hashlib
import json
import re
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

import requests

from . import FIRMWARE_DIR, BenchError
from .chip import ChipInfo

FLAVORS = ("micropython", "circuitpython")
UA = {"User-Agent": "espbench/0.1 (+https://github.com)"}

# ---------------------------------------------------------------- MicroPython
MP_BASE = "https://micropython.org"
MP_BOARDS = {
    "ESP32": "ESP32_GENERIC",
    "ESP32-S2": "ESP32_GENERIC_S2",
    "ESP32-S3": "ESP32_GENERIC_S3",
    "ESP32-C2": "ESP32_GENERIC_C2",
    "ESP32-C3": "ESP32_GENERIC_C3",
    "ESP32-C5": "ESP32_GENERIC_C5",
    "ESP32-C6": "ESP32_GENERIC_C6",
    "ESP32-H2": "ESP32_GENERIC_H2",
    "ESP32-P4": "ESP32_GENERIC_P4",
}
# Bootloader offset of the MicroPython .bin image (fallback if the board page can't be parsed).
MP_OFFSETS = {
    "ESP32": 0x1000,
    "ESP32-S2": 0x1000,
    "ESP32-S3": 0x0,
    "ESP32-C2": 0x0,
    "ESP32-C3": 0x0,
    "ESP32-C5": 0x2000,
    "ESP32-C6": 0x0,
    "ESP32-H2": 0x0,
    "ESP32-P4": 0x2000,
}

# -------------------------------------------------------------- CircuitPython
CP_FILES_JSON = "https://raw.githubusercontent.com/adafruit/circuitpython-org/main/_data/files.json"
CP_DOWNLOAD = "https://downloads.circuitpython.org/bin/{board}/{lang}/adafruit-circuitpython-{board}-{lang}-{version}.bin"
CP_OFFSET = 0x0  # CircuitPython .bin images are full (merged) images for every ESP chip


@dataclass
class Firmware:
    flavor: str
    family: str
    board: str
    variant: str | None
    version: str
    url: str
    filename: str
    offset: int
    path: str | None = None
    sha256: str | None = None
    downloaded_at: str | None = None

    @property
    def key(self) -> str:
        return f"{self.board}-{self.variant}" if self.variant else self.board

    def to_dict(self) -> dict:
        d = asdict(self)
        d["offset"] = hex(self.offset)
        return d


def _get(url: str, **kw) -> requests.Response:
    try:
        r = requests.get(url, headers=UA, timeout=kw.pop("timeout", 30), **kw)
        r.raise_for_status()
        return r
    except requests.RequestException as e:
        raise BenchError(f"Téléchargement impossible: {url}\n{e}") from e


# ------------------------------------------------------------ board selection
def mp_board_for(chip: ChipInfo) -> tuple[str, str | None]:
    board = MP_BOARDS.get(chip.family)
    if not board:
        raise BenchError(f"Pas de firmware MicroPython générique connu pour {chip.family}.")
    variant = None
    if chip.family == "ESP32":
        if "D2WD" in chip.description:
            variant = "D2WD"
        elif chip.psram_mb:
            variant = "SPIRAM"
        elif chip.single_core:
            variant = "UNICORE"
    elif chip.family == "ESP32-S3" and (chip.psram_mb or 0) >= 8:
        variant = "SPIRAM_OCT"  # S3 N8R8/N16R8 modules use octal PSRAM
    return board, variant


def cp_board_candidates(chip: ChipInfo) -> list[str]:
    f, r = chip.flash_mb or 4, chip.psram_mb
    fam = chip.family
    if fam == "ESP32":
        if "PICO" in chip.description:
            # ESP32-PICO-D4 boards (M5Stack Atom/StickC...). Override per device if needed.
            return ["m5stack_atom_lite", "espressif_esp32_devkitc_v4_wroom_32e"]
        if r:
            return ["espressif_esp32_devkitc_v4_wrover", "espressif_esp32_devkitc_v4_wroom_32e"]
        return ["espressif_esp32_devkitc_v4_wroom_32e"]
    if fam == "ESP32-S2":
        name = f"espressif_esp32s2_devkitc_1_n{f}" + (f"r{r}" if r else "")
        return [name, "espressif_esp32s2_devkitc_1_n4r2" if r else "espressif_esp32s2_devkitc_1_n4"]
    if fam == "ESP32-S3":
        name = f"espressif_esp32s3_devkitc_1_n{f}" + (f"r{r}" if r else "")
        return [name, "espressif_esp32s3_devkitc_1_n8r8" if r else "espressif_esp32s3_devkitc_1_n8"]
    if fam == "ESP32-C6":
        return ["espressif_esp32c6_devkitc_1_n8"] if f >= 8 else ["espressif_esp32c6_devkitm_1_n4"]
    if fam == "ESP32-P4":
        rev_major = int(chip.revision[1:].split(".")[0]) if chip.revision else 0
        boards = ["espressif_esp32p4_function_ev", "espressif_esp32p4x_function_ev"]
        return boards[::-1] if rev_major >= 3 else boards
    simple = {
        "ESP32-C2": "espressif_esp8684_devkitc_02_n4",
        "ESP32-C3": "espressif_esp32c3_devkitm_1_n4",
        "ESP32-C5": "espressif_esp32c5_devkitc_1_n8r8",
        "ESP32-C61": "espressif_esp32c61_devkitc_1_n8r2",
        "ESP32-H2": "espressif_esp32h2_devkitm_1_n4",
    }
    if fam in simple:
        return [simple[fam]]
    raise BenchError(f"Pas de firmware CircuitPython générique connu pour {fam}.")


# ------------------------------------------------------------ latest versions
def mp_latest(board: str, variant: str | None, family: str, preview: bool = False) -> Firmware:
    url = f"{MP_BASE}/download/{board}/"
    html = _get(url).text
    prefix = f"{board}-{variant}-" if variant else f"{board}-"
    rx = re.compile(r'href="/resources/firmware/(' + re.escape(prefix) + r'(\d{8})-(v[^"]+?)\.bin)"')
    builds = []
    for m in rx.finditer(html):
        fname, date, version = m.groups()
        is_preview = "preview" in version
        if is_preview == preview:
            builds.append((date, version, fname))
    if not builds:
        kind = "preview" if preview else "release"
        raise BenchError(f"Aucun build MicroPython {kind} trouvé pour {prefix.rstrip('-')} sur {url}")
    date, version, fname = max(builds)
    off = re.search(r"write[_-]flash\s+(0x[0-9a-fA-F]+|0)\s", html)
    offset = int(off.group(1), 16) if off else MP_OFFSETS.get(family, 0x1000)
    return Firmware(
        flavor="micropython",
        family=family,
        board=board,
        variant=variant,
        version=version.lstrip("v"),
        url=f"{MP_BASE}/resources/firmware/{fname}",
        filename=fname,
        offset=offset,
    )


def _cp_version_key(v: str):
    m = re.match(r"(\d+)\.(\d+)\.(\d+)(?:-(alpha|beta|rc)\.(\d+))?", v)
    if not m:
        return (0, 0, 0, 0, 0)
    pre = {"alpha": 0, "beta": 1, "rc": 2}.get(m.group(4), 3)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), pre, int(m.group(5) or 0))


def cp_index(refresh: bool = False, max_age_s: int = 6 * 3600) -> dict[str, dict]:
    cache = FIRMWARE_DIR / "circuitpython" / "files.json"
    if refresh or not cache.exists() or time.time() - cache.stat().st_mtime > max_age_s:
        cache.parent.mkdir(parents=True, exist_ok=True)
        try:
            data = _get(CP_FILES_JSON, timeout=60).content
            cache.write_bytes(data)
        except BenchError:
            if not cache.exists():
                raise
            print("! Index CircuitPython non rafraîchi, utilisation du cache local.")
    return {b["id"]: b for b in json.loads(cache.read_text())}


def cp_latest(
    board: str | list[str], family: str, preview: bool = False, lang: str = "en_US", refresh: bool = False
) -> Firmware:
    index = cp_index(refresh)
    candidates = [board] if isinstance(board, str) else board
    chosen = next((b for b in candidates if b in index), None)
    if not chosen:
        raise BenchError(f"Board(s) CircuitPython introuvable(s): {', '.join(candidates)}")
    versions = [
        v for v in index[chosen]["versions"] if "bin" in v.get("extensions", []) and (preview or v.get("stable"))
    ]
    if not versions:
        raise BenchError(f"Aucune version .bin CircuitPython pour {chosen}.")
    best = max(versions, key=lambda v: _cp_version_key(v["version"]))
    if lang not in best.get("languages", [lang]):
        raise BenchError(f"Langue {lang} indisponible pour {chosen} (dispo: {', '.join(best['languages'])}).")
    version = best["version"]
    url = CP_DOWNLOAD.format(board=chosen, lang=lang, version=version)
    return Firmware(
        flavor="circuitpython",
        family=family,
        board=chosen,
        variant=None if lang == "en_US" else lang,
        version=version,
        url=url,
        filename=url.rsplit("/", 1)[1],
        offset=CP_OFFSET,
    )


def resolve(
    flavor: str,
    chip: ChipInfo | None = None,
    family: str | None = None,
    board: str | None = None,
    variant: str | None = None,
    preview: bool = False,
    lang: str = "en_US",
) -> Firmware:
    """Find the latest firmware for a detected chip (or a bare family name)."""
    if chip is None:
        if not family:
            raise BenchError("Puce inconnue: branchez une carte ou passez CHIP=ESP32-S3 / BOARD=...")
        chip = ChipInfo(port="", family=family.upper(), description=family.upper(), revision=None)
    if flavor == "micropython":
        auto_board, auto_variant = mp_board_for(chip)
        b = board or auto_board
        v = variant if variant is not None else (auto_variant if not board else None)
        return mp_latest(b, v or None, chip.family, preview)
    if flavor == "circuitpython":
        return cp_latest(board or cp_board_candidates(chip), chip.family, preview, lang)
    raise BenchError(f"Flavor inconnue: {flavor} (micropython|circuitpython)")


# ------------------------------------------------------------------- download
def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def download(fw: Firmware, force: bool = False) -> Firmware:
    dest_dir = FIRMWARE_DIR / fw.flavor / fw.key
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / fw.filename
    if dest.exists() and not force:
        print(f"= déjà présent: {dest.relative_to(FIRMWARE_DIR.parent)}")
    else:
        print(f"↓ {fw.url}")
        tmp = dest.with_suffix(".part")
        with requests.get(fw.url, headers=UA, stream=True, timeout=60) as r:
            if r.status_code != 200:
                raise BenchError(f"HTTP {r.status_code} sur {fw.url}")
            total = int(r.headers.get("content-length", 0))
            done = 0
            with tmp.open("wb") as fh:
                for chunk in r.iter_content(1 << 16):
                    fh.write(chunk)
                    done += len(chunk)
                    if total and sys.stdout.isatty():
                        print(f"\r  {done * 100 // total:3d}% ({done // 1024} KiB)", end="", flush=True)
            print(f"\r  {done // 1024} KiB" + " " * 12)
        tmp.rename(dest)
    fw.path = str(dest)
    fw.sha256 = _sha256(dest)
    fw.downloaded_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    (dest_dir / "latest.json").write_text(json.dumps(fw.to_dict(), indent=2) + "\n")
    return fw


def cached_latest(flavor: str, key: str) -> Firmware | None:
    """Last downloaded firmware for a board key (offline fallback)."""
    manifest = FIRMWARE_DIR / flavor / key / "latest.json"
    if not manifest.exists():
        return None
    d = json.loads(manifest.read_text())
    d["offset"] = int(d["offset"], 16)
    fw = Firmware(**d)
    return fw if fw.path and Path(fw.path).exists() else None


def all_families() -> list[str]:
    return [*MP_BOARDS, "ESP32-C61"]  # C61: CircuitPython only for now
