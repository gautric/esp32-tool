"""Command line entry point: python -m espbench <command> (see `make help`)."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import BACKUP_DIR, LOG_DIR, ROOT, BenchError, chip as chipmod, firmware as fwmod
from .devices import Registry
from .ports import candidate_ports, port_details, resolve_port
from .upload import circuitpy_drive, mpremote, probe_runtime, upload

NATIVE_USB_VIDS = ("0x303a", "0x239a")
DEFAULT_FLASH_BAUD = 460800


# ------------------------------------------------------------------- helpers
def _port(args) -> str:
    return resolve_port(getattr(args, "port", None), getattr(args, "device", None))


def _detect(args) -> chipmod.ChipInfo:
    port = _port(args)
    print(f"… détection de la puce sur {port}")
    info = chipmod.detect(port)
    print(f"  {info.description} rev {info.revision} | flash {info.flash_size} | "
          f"PSRAM {str(info.psram_mb) + 'MB' if info.psram_mb else 'non détectée'} | MAC {info.mac}")
    return info


def _print_fw(fw: fwmod.Firmware) -> None:
    print(f"  {fw.flavor} {fw.version} | board {fw.key} | offset {hex(fw.offset)}")


def _resolve_fw(args, info: chipmod.ChipInfo | None, flavor: str) -> fwmod.Firmware:
    ov = Registry.load().overrides_for(info.mac if info else None)
    board = args.board or ov.get(f"{flavor}_board")
    variant = args.variant if args.variant is not None else ov.get(f"{flavor}_variant")
    if board and not args.board and ov:
        print(f"  (override devices.yaml: {flavor}_board={board})")
    return fwmod.resolve(
        flavor, chip=info, family=getattr(args, "chip", None), board=board, variant=variant,
        preview=args.preview, lang=args.lang,
    )


def _flash_baud(args, mac: str | None) -> int:
    """--baud > overrides.baud in devices.yaml > 460800."""
    if args.baud:
        return args.baud
    return int(Registry.load().overrides_for(mac).get("baud") or DEFAULT_FLASH_BAUD)


def _mac_for_port(port: str) -> str | None:
    sn = port_details(port).get("serial_number")
    for mac, rec in Registry.load().devices.items():
        if sn and (rec.get("usb") or {}).get("serial_number") == sn:
            return mac
    return None


def _confirm(msg: str, yes: bool) -> None:
    if yes:
        return
    if not sys.stdin.isatty():
        raise BenchError(f"{msg}\nConfirmation impossible sans terminal: relancez avec YES=1 (--yes).")
    if input(f"{msg} [o/N] ").strip().lower() not in ("o", "oui", "y", "yes"):
        raise BenchError("Annulé.")


# ------------------------------------------------------------------ commands
def cmd_ports(args) -> None:
    ports = candidate_ports()
    if args.json:
        print(json.dumps(ports, indent=2))
        return
    if not ports:
        print("Aucun port ESP32 candidat.")
    for p in ports:
        print(f"{p['port']:40} {p['vid'] or '':7}:{p['pid'] or '':7} sn={p['serial_number']}  {p['bridge'] or p['product'] or ''}")


def cmd_detect(args) -> None:
    info = _detect(args)
    data = info.to_dict()
    data["usb"] = port_details(info.port)
    data["recommended"] = {}
    for flavor in fwmod.FLAVORS:
        try:
            if flavor == "micropython":
                b, v = fwmod.mp_board_for(info)
                data["recommended"][flavor] = f"{b}-{v}" if v else b
            else:
                data["recommended"][flavor] = fwmod.cp_board_candidates(info)[0]
        except BenchError as e:
            data["recommended"][flavor] = f"n/a ({e})"
    if args.json:
        print(json.dumps(data, indent=2))
    else:
        for k in ("family", "description", "revision", "mac", "crystal_mhz", "flash_size", "psram_mb"):
            print(f"  {k:12}: {data[k]}")
        print(f"  {'features':12}: {', '.join(info.features)}")
        for flavor, board in data["recommended"].items():
            print(f"  {flavor:12}: {board}")


def cmd_fetch(args) -> None:
    flavors = fwmod.FLAVORS if args.flavor == "all" else (args.flavor,)
    # (detected chip, family name): connected board by default, or bare families without hardware
    if args.all:
        targets = [(None, fam) for fam in fwmod.all_families()]
    elif args.chip:
        targets = [(None, args.chip.upper())]
    elif args.port or args.device:
        targets = [(_detect(args), None)]
    else:
        # every connected board (overrides from devices.yaml apply per MAC)
        ports = [p["port"] for p in candidate_ports()]
        if not ports:
            raise BenchError("Aucun ESP32 détecté sur USB. Branchez une carte ou passez CHIP=...")
        targets = []
        for port in ports:
            try:
                targets.append((_detect(argparse.Namespace(port=port, device=None)), None))
            except BenchError as e:
                print(f"! {port}: {e}", file=sys.stderr)
    reg = Registry.load()
    errors, seen, summary = 0, {}, []
    for info, fam in targets:
        rec = reg.devices.get(info.mac.lower()) if info and info.mac else None
        label = fam or (rec or {}).get("name") or info.family
        for flavor in flavors:
            try:
                fw = _resolve_fw(argparse.Namespace(**{**vars(args), "chip": fam}), info, flavor)
                print(f"[{label}]", end="")
                _print_fw(fw)
                if fw.url not in seen:  # same board twice: download once
                    seen[fw.url] = fwmod.download(fw, force=args.force)
                summary.append((label, flavor, seen[fw.url]))
            except BenchError as e:
                errors += 1
                print(f"! [{label}] {flavor}: {e}", file=sys.stderr)
    if summary:
        print("\nRésumé:")
        for label, flavor, fw in summary:
            print(f"  {label:16} {flavor:13} {fw.version:10} {Path(fw.path).relative_to(ROOT)}")
    if errors and not args.all:
        raise BenchError(f"{errors} téléchargement(s) en échec")


def cmd_flash(args) -> None:
    port = _port(args)
    args.port = port
    info = _detect(args)
    if args.file:
        path = Path(args.file)
        if not path.exists():
            raise BenchError(f"Fichier introuvable: {path}")
        offset = int(args.offset, 0) if args.offset else (
            fwmod.CP_OFFSET if args.flavor == "circuitpython" else fwmod.MP_OFFSETS.get(info.family, 0x1000)
        )
        fw = fwmod.Firmware(args.flavor, info.family, path.stem, None, "custom", "", path.name, offset, str(path))
    else:
        try:
            fw = fwmod.download(_resolve_fw(args, info, args.flavor))
        except BenchError as e:
            # offline fallback: last downloaded build for the auto-selected board
            key = args.board
            if not key and args.flavor == "micropython":
                b, v = fwmod.mp_board_for(info)
                key = f"{b}-{v}" if v else b
            elif not key:
                key = fwmod.cp_board_candidates(info)[0]
            fw = fwmod.cached_latest(args.flavor, key)
            if not fw:
                raise
            print(f"! {e}\n  → utilisation du firmware en cache {fw.filename}")
    _print_fw(fw)
    _confirm(f"Flasher {fw.filename} sur {info.description} ({port}) ? Le contenu actuel sera effacé.", args.yes)
    baud = _flash_baud(args, info.mac)
    if not args.no_erase:
        baud = chipmod.esptool_fast(port, baud, ["erase-flash"])
    chipmod.esptool_fast(port, baud, ["write-flash", hex(fw.offset), fw.path])
    reg = Registry.load()
    fw_rec = {"flavor": fw.flavor, "version": fw.version, "board": fw.key, "file": fw.filename,
              "flashed_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if reg.set_firmware(info.mac, fw_rec):
        reg.save()
        print(f"  devices.yaml mis à jour ({info.mac})")
    print("✓ flash terminé. `make monitor` ou `make repl` pour vérifier.")


def cmd_erase(args) -> None:
    info = _detect(args)
    _confirm(f"Effacer toute la flash de {info.description} ({info.port}) ?", args.yes)
    chipmod.esptool_fast(info.port, _flash_baud(args, info.mac), ["erase-flash"])


def cmd_backup(args) -> None:
    info = _detect(args)
    if not info.flash_mb:
        raise BenchError(f"Taille de flash inconnue ({info.flash_size}).")
    BACKUP_DIR.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = Path(args.out) if args.out else BACKUP_DIR / f"{(info.mac or 'unknown').replace(':', '')}-{stamp}.bin"
    print(f"… lecture de {info.flash_size} vers {out}")
    size = str(info.flash_mb * 1024 * 1024)
    chipmod.esptool_fast(info.port, _flash_baud(args, info.mac), ["read-flash", "0", size, str(out)])
    print(f"✓ sauvegarde: {out}  (restauration: make restore FILE={out.relative_to(ROOT) if out.is_relative_to(ROOT) else out})")


def cmd_restore(args) -> None:
    port = _port(args)
    _confirm(f"Restaurer {args.file} sur {port} ?", args.yes)
    chipmod.esptool_fast(port, _flash_baud(args, _mac_for_port(port)), ["write-flash", "0", args.file])


def cmd_monitor(args) -> None:
    from .monitor import run_monitor

    port = _port(args)
    log = None
    if not args.no_log:
        LOG_DIR.mkdir(exist_ok=True)
        name = Path(port).name.replace("cu.", "")
        log = Path(args.log) if args.log else LOG_DIR / f"{name}-{datetime.now():%Y%m%d-%H%M%S}.log"
    run_monitor(port, args.baud, log, args.timestamps, args.reset, args.read_only, args.duration)


def cmd_upload(args) -> None:
    src = (ROOT / args.src) if not Path(args.src).is_absolute() else Path(args.src)
    method = args.method
    port = None
    if method != "drive":
        try:
            port = _port(args)
        except BenchError:
            if not circuitpy_drive():
                raise
    if method == "auto" and port and circuitpy_drive():
        # Use the CIRCUITPY drive only for native-USB boards, otherwise go through the serial REPL.
        method = "drive" if port_details(port).get("vid") in NATIVE_USB_VIDS else "mpremote"
    upload(port, src, args.dest, method, args.force, args.reset)
    print("✓ upload terminé")


def cmd_mp(args) -> None:
    """Passthrough to mpremote for ls / repl / reset / run / rm."""
    port = _port(args)
    sub = {
        "repl": ["repl"],
        "reset": ["reset"],
        "ls": ["fs", "tree"] if not args.path else ["fs", "ls", f":{args.path}"],
        "run": ["run", args.path or ""],
        "rm": ["fs", "rm", "-r", f":{args.path}"],
        "cat": ["fs", "cat", f":{args.path}"],
    }[args.cmd]
    if args.cmd in ("run", "rm", "cat") and not args.path:
        raise BenchError(f"{args.cmd}: chemin requis (FILE=...)")
    mpremote(port, *sub)


def cmd_info(args) -> None:
    port = _port(args)
    rt = probe_runtime(port)
    if not rt:
        raise BenchError("Pas de REPL Python détecté (firmware non MicroPython/CircuitPython ?)")
    print(f"  {rt['flavor']} {rt['version']} | {rt['machine']}")


def cmd_devices(args) -> None:
    reg = Registry.load()
    if args.action == "list":
        if not reg.devices:
            print("devices.yaml vide. `make devices-save` avec une carte branchée.")
        for mac, d in reg.devices.items():
            fw = d.get("firmware") or {}
            print(f"{d.get('name', ''):16} {mac}  {d.get('chip', ''):18} {d.get('flash_size') or '':5} "
                  f"{fw.get('flavor', '-')} {fw.get('version', '')}  last={d.get('last_seen', '')}")
        return
    if args.action == "show":
        rec = reg.find(args.id) if args.id else None
        if rec is None:
            raise BenchError("Device introuvable (ID=nom ou MAC).")
        import yaml

        print(yaml.safe_dump(rec, sort_keys=False, allow_unicode=True))
        return
    if args.action == "remove":
        if not args.id or not reg.remove(args.id):
            raise BenchError("Device introuvable (ID=nom ou MAC).")
        reg.save()
        print(f"✓ {args.id} supprimé")
        return
    # save: detect every connected board (or the selected one)
    ports = [_port(args)] if (args.port or args.device) else [p["port"] for p in candidate_ports()]
    if not ports:
        raise BenchError("Aucun ESP32 connecté.")
    if args.name and len(ports) > 1:
        raise BenchError("NAME= ne s'applique qu'à un seul device: précisez PORT=...")
    for port in ports:
        try:
            info = chipmod.detect(port)
        except BenchError as e:
            print(f"! {port}: {e}", file=sys.stderr)
            continue
        usb = port_details(port)
        data = {
            "chip": info.description,
            "family": info.family,
            "revision": info.revision,
            "features": info.features,
            "crystal_mhz": info.crystal_mhz,
            "flash_size": info.flash_size,
            "flash_id": f"{info.flash_manufacturer}:{info.flash_device}" if info.flash_manufacturer else None,
            "psram_mb": info.psram_mb,
            "usb": {k: usb.get(k) for k in ("port", "vid", "pid", "serial_number", "manufacturer", "product", "location", "bridge")},
        }
        if not args.no_probe:
            import time

            time.sleep(1.5)  # let the firmware boot after esptool's hard reset
            rt = probe_runtime(port)
            if rt:
                data["firmware"] = {**(reg.devices.get(info.mac, {}).get("firmware") or {}), **rt}
        rec = reg.upsert(info.mac, data, name=args.name, notes=args.notes)
        fw = rec.get("firmware") or {}
        print(f"✓ {rec['name']} {info.mac} {info.description} {fw.get('flavor', '')} {fw.get('version', '')}")
    reg.save()
    print(f"  → {reg.path.relative_to(ROOT)}")


# -------------------------------------------------------------------- parser
def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--port", "-p", help="port série (défaut: auto)")
    common.add_argument("--device", "-d", help="nom ou MAC d'un device de devices.yaml")

    fwopts = argparse.ArgumentParser(add_help=False)
    fwopts.add_argument("--board", help="forcer le board (ex: ESP32_GENERIC_S3, m5stack_atom_lite)")
    fwopts.add_argument("--variant", help="variante MicroPython (SPIRAM, SPIRAM_OCT, UNICORE, OTA...), '' = aucune")
    fwopts.add_argument("--preview", action="store_true", help="build preview/unstable au lieu de la release")
    fwopts.add_argument("--lang", default="en_US", help="langue CircuitPython (en_US, fr...)")

    p = argparse.ArgumentParser(prog="espbench", description="Banc ESP32 MicroPython / CircuitPython")
    sp = p.add_subparsers(dest="command", required=True)

    s = sp.add_parser("ports", help="lister les ports série ESP32")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_ports)

    s = sp.add_parser("detect", parents=[common], help="identifier la puce connectée")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_detect)

    s = sp.add_parser("fetch", parents=[common, fwopts], help="télécharger le dernier firmware")
    s.add_argument("--flavor", choices=[*fwmod.FLAVORS, "all"], default="all")
    s.add_argument("--chip", help="famille sans device branché (ESP32, ESP32-S3, ESP32-C3...)")
    s.add_argument("--all", action="store_true", help="toutes les familles ESP32 génériques")
    s.add_argument("--force", action="store_true", help="re-télécharger même si présent")
    s.set_defaults(func=cmd_fetch)

    s = sp.add_parser("flash", parents=[common, fwopts], help="flasher le firmware adapté")
    s.add_argument("--flavor", choices=fwmod.FLAVORS, default="micropython")
    s.add_argument("--file", help="flasher un .bin local au lieu du dernier firmware")
    s.add_argument("--offset", help="offset pour --file (défaut selon puce/flavor)")
    s.add_argument("--baud", type=int, help="défaut: overrides.baud ou 460800")
    s.add_argument("--no-erase", action="store_true")
    s.add_argument("--yes", "-y", action="store_true", help="pas de confirmation")
    s.set_defaults(func=cmd_flash, chip=None)

    s = sp.add_parser("erase", parents=[common], help="effacer la flash")
    s.add_argument("--baud", type=int, help="défaut: overrides.baud ou 460800")
    s.add_argument("--yes", "-y", action="store_true")
    s.set_defaults(func=cmd_erase)

    s = sp.add_parser("backup", parents=[common], help="sauvegarder toute la flash dans backups/")
    s.add_argument("--baud", type=int, help="défaut: overrides.baud ou 460800")
    s.add_argument("--out")
    s.set_defaults(func=cmd_backup)

    s = sp.add_parser("restore", parents=[common], help="restaurer une sauvegarde à l'offset 0")
    s.add_argument("file")
    s.add_argument("--baud", type=int, help="défaut: overrides.baud ou 460800")
    s.add_argument("--yes", "-y", action="store_true")
    s.set_defaults(func=cmd_restore)

    s = sp.add_parser("monitor", parents=[common], help="moniteur série (logs dans logs/)")
    s.add_argument("--baud", type=int, default=115200)
    s.add_argument("--timestamps", "-t", action="store_true", help="horodater l'affichage")
    s.add_argument("--reset", "-r", action="store_true", help="reset la carte à l'ouverture")
    s.add_argument("--read-only", action="store_true", help="ne pas transmettre le clavier")
    s.add_argument("--duration", type=float, help="arrêter après N secondes (lecture seule)")
    s.add_argument("--log", help="fichier de log (défaut: logs/<port>-<date>.log)")
    s.add_argument("--no-log", action="store_true")
    s.set_defaults(func=cmd_monitor)

    s = sp.add_parser("upload", parents=[common], help="envoyer les fichiers .py vers le device")
    s.add_argument("--src", default="src", help="répertoire local (défaut: src)")
    s.add_argument("--dest", default="/", help="répertoire distant (défaut: /)")
    s.add_argument("--method", choices=["auto", "mpremote", "drive"], default="auto")
    s.add_argument("--force", action="store_true", help="tout renvoyer, même inchangé")
    s.add_argument("--reset", action="store_true", help="soft-reset après envoi")
    s.set_defaults(func=cmd_upload)

    for name, hlp in (("repl", "REPL interactif"), ("reset", "reset du device"), ("ls", "lister les fichiers"),
                      ("run", "exécuter un fichier local sans l'envoyer"), ("rm", "supprimer un fichier/répertoire"),
                      ("cat", "afficher un fichier distant")):
        s = sp.add_parser(name, parents=[common], help=hlp)
        s.add_argument("path", nargs="?")
        s.set_defaults(func=cmd_mp, cmd=name)

    s = sp.add_parser("info", parents=[common], help="firmware Python en cours d'exécution")
    s.set_defaults(func=cmd_info)

    s = sp.add_parser("devices", parents=[common], help="registre devices.yaml")
    s.add_argument("action", choices=["save", "list", "show", "remove"])
    s.add_argument("id", nargs="?", help="nom ou MAC (show/remove)")
    s.add_argument("--name", help="nom lisible (save)")
    s.add_argument("--notes", help="notes libres (save)")
    s.add_argument("--no-probe", action="store_true", help="ne pas interroger le firmware (save)")
    s.set_defaults(func=cmd_devices)
    return p


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(line_buffering=True)  # keep our lines ordered with esptool/mpremote output
    args = build_parser().parse_args(argv)
    try:
        args.func(args)
    except BenchError as e:
        print(f"✗ {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0
