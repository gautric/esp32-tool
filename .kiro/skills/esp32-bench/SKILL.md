---
name: esp32-bench
description: Drive this repository's ESP32 bench (Makefile + espbench CLI) for MicroPython and CircuitPython. Use to detect an ESP32 board plugged in over USB (chip, flash, PSRAM, MAC), download or flash MicroPython/CircuitPython firmware, upload the files in src/ to the board, read the serial console, run a script, manage the devices.yaml registry, or back up and restore the flash. Triggers: "flash the ESP32", "which board is plugged in", "upload to the board", "serial logs", "make flash", "make upload", "devices.yaml", "M5Stack Atom", "ESP32-S3/C3/C6".
---

# ESP32 bench (MicroPython / CircuitPython)

Run every command from the repository root (the folder that contains `Makefile`, `devices.yaml` and `tools/espbench/`).
The Makefile calls `PYTHONPATH=tools .venv/bin/python -m espbench <command>`. Both forms are equivalent;
calling the CLI directly gives access to `--json`.

```sh
make setup                                             # once: creates .venv (esptool, mpremote, pyserial, PyYAML, requests)
make help                                              # list of make targets
PYTHONPATH=tools .venv/bin/python -m espbench --help   # CLI help
```

The CLI prints its messages in French. Error lines start with `✗`, warnings with `!`, success with `✓`.

## Rules for the agent

1. **The agent's shell has no terminal (no TTY).** Never run `make monitor`, `make monitor-ts` or `make repl`:
   they wait for keyboard input and hang. Instead:
   - serial console: `make log DURATION=10` (read-only, timestamped, stops by itself, logged to `logs/`);
   - run code: `make run FILE=src/test.py` or `.venv/bin/mpremote connect <port> exec "print(1+1)"`.
   Suggest `make monitor` / `make repl` to the user if they want an interactive session in their own terminal.
2. **Destructive actions: ask first.** `flash`, `erase` and `restore` wipe the board. Without a TTY the CLI refuses
   to proceed unless `YES=1` is set. Add `YES=1` only after the user explicitly agrees, and tell them which board
   (name, chip, port) and which firmware will be written. If the board has no backup in `backups/` yet, offer `make backup` first.
3. **Several boards plugged in:** always target one with `DEVICE=<name|MAC>` (resolved through the USB serial number
   stored in `devices.yaml`) or `PORT=/dev/cu.xxx`. Without a target, the CLI fails when more than one port is a candidate.
4. **Secrets:** files in `backups/` may contain Wi-Fi credentials. Do not print their contents or copy them out of the repository.
   `backups/`, `firmware/` and `logs/` are git-ignored.
5. **`devices.yaml`:** prefer `make devices-save` over manual edits. Only `name`, `notes` and `overrides`
   may be edited by hand; every other field is rewritten on each detection.

## Getting started: which board is plugged in?

```sh
PYTHONPATH=tools .venv/bin/python -m espbench ports --json                          # ESP32 ports (vid/pid, serial number, USB bridge type)
make devices-list                                                                    # boards known to the registry
PYTHONPATH=tools .venv/bin/python -m espbench detect --json --device atom-matrix   # or --port <port>
make detect DEVICE=atom-matrix                                                       # chip, revision, flash, PSRAM, MAC + recommended firmware
make info DEVICE=atom-matrix                                                         # running Python firmware (micropython 1.28.0...)
```

`detect` hard-resets the board through esptool: the running program restarts.

## Common tasks

| Need | Command |
|---|---|
| Register a new board | `make devices-save NAME=atom1 NOTES="..."` (one board plugged in, otherwise add `PORT=`) |
| Download firmware for the plugged-in boards | `make fetch-devices` |
| Download without a board | `CHIP=ESP32-C3 make fetch` or `make fetch-all` |
| Flash MicroPython | `make flash DEVICE=atom1` (+ `YES=1` after the user agrees) |
| Flash CircuitPython | `make flash FLAVOR=circuitpython DEVICE=atom1` |
| Flash a local .bin | `make flash FILE=path.bin DEVICE=atom1` |
| Upload `src/` (changed files only) + soft reset | `make upload DEVICE=atom1` |
| Re-upload everything | `make upload-force DEVICE=atom1` |
| Upload another source folder | `make upload SRC=examples/blink DEVICE=atom1` |
| List / read / delete on the board | `make ls`, `make cat FILE=boot.py`, `make rm FILE=lib/x.py` |
| Run a local file without copying it | `make run FILE=src/test.py` |
| Read the console | `make log DURATION=15 DEVICE=atom1` |
| Soft reset | `make reset DEVICE=atom1` |
| Back up / restore the flash | `make backup DEVICE=atom1`, `make restore FILE=backups/xxx.bin DEVICE=atom1` |

Useful options: `BOARD=` and `VARIANT=` force the firmware, `PREVIEW=1` picks the preview/unstable build,
`LANG_CP=fr` changes the CircuitPython language, `BAUD=115200` forces the flash speed.

## Typical development loop

1. Edit the code in `src/` (`main.py` runs at boot).
2. `make upload DEVICE=<name>`: copies the files whose sha256 changed, then soft-resets.
3. `make log DURATION=10 DEVICE=<name>`: read the output and tracebacks.
4. To try a snippet without touching the board's filesystem: `make run FILE=src/try.py DEVICE=<name>`.

`__pycache__`, `.DS_Store` and `*.pyc` are never uploaded. If a `CIRCUITPY` drive is mounted and the board uses
native USB (VID 0x303a or 0x239a), files are copied to the drive instead of going through mpremote.

## Firmware selection

The CLI picks the board from the detected chip (family, flash size, PSRAM): for example
`ESP32_GENERIC_S3-SPIRAM_OCT` for an S3 with 8 MB of PSRAM, or `m5stack_atom_lite` in CircuitPython for an ESP32-PICO-D4.
The full table is in `README.md`, section "Choix automatique du firmware".
To pin the choice for a specific board, set it once in `devices.yaml`:

```yaml
overrides:
  baud: 115200                       # flash speed
  micropython_board: ESP32_GENERIC
  micropython_variant: SPIRAM
  circuitpython_board: m5stack_atom_matrix
```

Firmware files are stored in `firmware/<flavor>/<board>/` with a `latest.json` (version, URL, sha256, offset).
Offline, `make flash` reuses the last firmware downloaded for that board.

## Troubleshooting

The quoted messages are the CLI's exact French output.

- **"Aucun ESP32 détecté"** (no ESP32 detected): check the cable (data, not charge-only) and run `make ports`.
  Some boards need bootloader mode: hold BOOT, press RESET, release BOOT.
- **Several candidate ports**: add `DEVICE=` or `PORT=`.
- **Write fails at 460800 baud**: the CLI retries at 115200 on its own (common with the FTDI bridges of M5Stack Atom boards).
  To skip the failed attempt, set `overrides.baud: 115200` in `devices.yaml`.
- **The port changes after flashing** (ESP32-S2/S3/C3/C6 on native USB, `/dev/cu.usbmodem*`): prefer `DEVICE=<name>`,
  which finds the port by serial number, over a hard-coded `PORT=`.
- **"mpremote sans réponse"** (mpremote not responding): the board is not running MicroPython/CircuitPython, or a program
  is blocking the REPL. Try `make reset`, otherwise reflash.
- **"Confirmation impossible sans terminal"** (cannot confirm without a terminal): expected in the agent's shell;
  ask the user for approval, then rerun with `YES=1`.
- **"Device 'x' enregistré mais non connecté"** (registered but not connected): that registry board is not plugged in;
  run `make ports` to see what is.
