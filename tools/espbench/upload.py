"""File transfer and REPL helpers (mpremote over serial, or CIRCUITPY USB drive)."""

from __future__ import annotations

import filecmp
import getpass
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import BenchError

EXCLUDE = ("__pycache__", ".DS_Store", "*.pyc", ".git", ".gitignore", "*.swp", "._*")
PROBE = (
    "import sys,os\n"
    "u=os.uname()\n"
    "print('ESPBENCH', sys.implementation.name, '.'.join(str(x) for x in sys.implementation.version[:3]),"
    " getattr(u,'machine',''), sep='|')"
)


def mpremote(port: str, *args: str, capture: bool = False, timeout: float | None = None, check: bool = True):
    cmd = [sys.executable, "-m", "mpremote", "connect", port, *args]
    try:
        res = subprocess.run(cmd, capture_output=capture, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise BenchError(f"mpremote sans réponse ({timeout}s): le device tourne-t-il MicroPython/CircuitPython ?") from e
    if check and res.returncode != 0:
        detail = (res.stdout or "") + (res.stderr or "") if capture else ""
        raise BenchError(f"mpremote a échoué: {' '.join(args)}\n{detail}".rstrip())
    return res


def probe_runtime(port: str, timeout: float = 20, attempts: int = 2) -> dict | None:
    """Return {'flavor','version','machine'} of the running Python firmware, or None.

    Retries because the board may still be booting (e.g. right after an esptool reset).
    """
    for i in range(attempts):
        if i:
            time.sleep(2)
        try:
            res = mpremote(port, "exec", PROBE, capture=True, timeout=timeout, check=False)
        except BenchError:
            continue
        for line in (res.stdout or "").splitlines():
            if line.startswith("ESPBENCH|"):
                _, name, version, machine = (line.split("|") + ["", "", ""])[:4]
                return {"flavor": name, "version": version, "machine": machine.strip()}
    return None


def circuitpy_drive() -> Path | None:
    user = getpass.getuser()
    for p in (Path("/Volumes/CIRCUITPY"), Path(f"/media/{user}/CIRCUITPY"), Path(f"/run/media/{user}/CIRCUITPY")):
        if p.is_dir():
            return p
    return None


def _stage(src: Path) -> Path:
    """Copy src into a temp dir without junk files (mpremote has no exclude option)."""
    tmp = Path(tempfile.mkdtemp(prefix="espbench-"))
    dst = tmp / "root"
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns(*EXCLUDE))
    return dst


def upload_mpremote(port: str, src: Path, dest: str, force: bool, reset: bool) -> None:
    staged = _stage(src)
    try:
        entries = sorted(staged.iterdir())
        if not entries:
            raise BenchError(f"Rien à envoyer: {src} est vide.")
        target = ":" if dest in ("", "/") else f":{dest.rstrip('/')}/"
        args = ["fs", "cp", "-r"]
        if force:
            args.append("-f")  # mpremote skips unchanged files (sha256) unless forced
        args += [str(e) for e in entries] + [target]
        parts = [p for p in dest.strip("/").split("/") if p]
        if parts:
            # create the remote destination idempotently (fs mkdir fails if it exists)
            dirs = ["/" + "/".join(parts[: i + 1]) for i in range(len(parts))]
            code = f"import os\nfor d in {dirs!r}:\n try: os.mkdir(d)\n except OSError: pass"
            args = ["exec", code, "+", *args]
        if reset:
            args += ["+", "reset"]
        print(f"→ envoi de {src}/ vers {port}{target}")
        mpremote(port, *args)
    finally:
        shutil.rmtree(staged.parent, ignore_errors=True)


def upload_drive(drive: Path, src: Path, dest: str) -> None:
    root = drive / dest.strip("/")
    count = 0
    for f in sorted(src.rglob("*")):
        rel = f.relative_to(src)
        if any(part in ("__pycache__", ".git") for part in rel.parts) or f.name.startswith("._"):
            continue
        if f.name in (".DS_Store", ".gitignore") or f.suffix == ".pyc":
            continue
        target = root / rel
        if f.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        if target.exists() and filecmp.cmp(f, target, shallow=False):
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(f, target)
        print(f"  {rel}")
        count += 1
    subprocess.run(["sync"], check=False)
    print(f"→ {count} fichier(s) copié(s) sur {root}")


def upload(port: str | None, src: Path, dest: str = "/", method: str = "auto", force: bool = False, reset: bool = False) -> None:
    if not src.is_dir():
        raise BenchError(f"Répertoire source introuvable: {src}")
    drive = circuitpy_drive() if method in ("auto", "drive") else None
    if method == "drive" and not drive:
        raise BenchError("Lecteur CIRCUITPY non monté.")
    if drive:
        upload_drive(drive, src, dest)
        return
    if not port:
        raise BenchError("Port série requis pour mpremote.")
    upload_mpremote(port, src, dest, force, reset)
