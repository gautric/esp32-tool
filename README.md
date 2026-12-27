# Banc ESP32 : MicroPython / CircuitPython

Outils pour identifier un ESP32 branché, télécharger et flasher le dernier firmware adapté,
surveiller la console série, envoyer les fichiers `.py` et tenir un registre des cartes.

## Installation

```sh
make setup        # crée .venv (via uv si présent) avec esptool, mpremote, pyserial, PyYAML, requests
make help         # liste des cibles
```

## Utilisation courante

```sh
make ports                         # ports série ESP32 visibles
make detect                        # puce, révision, flash, PSRAM, MAC + firmware conseillé
make devices-save NAME=atom1       # enregistre la carte dans devices.yaml
make fetch-devices                 # dernière MicroPython + CircuitPython pour toutes les cartes branchées
make flash                         # détecte, télécharge, efface et flashe MicroPython
make flash FLAVOR=circuitpython    # idem en CircuitPython
make upload                        # envoie src/ (fichiers modifiés seulement) puis soft-reset
make monitor                       # console interactive, log dans logs/
make repl                          # REPL via mpremote
```

Avec plusieurs cartes branchées, choisissez la cible avec `PORT=/dev/cu.xxx` ou `DEVICE=<nom|MAC>`.
`DEVICE` retrouve le port grâce au numéro de série USB stocké dans `devices.yaml`.

## Choix automatique du firmware

`esptool flash-id` fournit la famille de puce, la taille de flash et la PSRAM intégrée.

| Puce       | MicroPython (offset)                                   | CircuitPython (offset 0x0)                    |
|------------|--------------------------------------------------------|-----------------------------------------------|
| ESP32      | `ESP32_GENERIC` (0x1000), variante `SPIRAM`/`UNICORE`/`D2WD` | `espressif_esp32_devkitc_v4_wroom_32e` / `_wrover`, PICO-D4 → `m5stack_atom_lite` |
| ESP32-S2   | `ESP32_GENERIC_S2` (0x1000)                            | `espressif_esp32s2_devkitc_1_n<flash>[r<psram>]` |
| ESP32-S3   | `ESP32_GENERIC_S3` (0x0), `SPIRAM_OCT` si PSRAM ≥ 8 MB | `espressif_esp32s3_devkitc_1_n<flash>[r<psram>]`, repli n8 / n8r8 |
| ESP32-C2/C3/C6/H2 | `ESP32_GENERIC_Cx` (0x0)                        | devkit Espressif correspondant                |
| ESP32-C5/P4 | `ESP32_GENERIC_C5` / `_P4` (0x2000)                   | devkit Espressif correspondant                |

Sources :
- MicroPython : page `https://micropython.org/download/<BOARD>/` (dernière release, ou preview avec `PREVIEW=1`).
  L'offset est lu sur la page, avec la table ci-dessus en secours.
- CircuitPython : index `circuitpython-org/_data/files.json` (mis en cache 6 h), puis `downloads.circuitpython.org`.

Les firmwares sont rangés dans `firmware/<flavor>/<board>/` avec un `latest.json` (version, URL, sha256, offset).
Sans réseau, `make flash` réutilise le dernier firmware téléchargé.

Autres options : `BOARD=...` et `VARIANT=...` forcent le choix, `CHIP=ESP32-C3 make fetch` télécharge sans carte,
`make fetch-all` télécharge les firmwares génériques de toutes les familles, `LANG_CP=fr` change la langue CircuitPython.

## Registre `devices.yaml`

`make devices-save` détecte chaque carte branchée et enregistre sous sa MAC : puce, révision, features, quartz,
taille et ID de flash, PSRAM, infos USB (VID/PID, n° de série, port) et le firmware Python en cours
(`micropython 1.28.0`, etc.). Un flash réussi met aussi à jour `firmware`.

Les champs `name`, `notes` et `overrides` sont à vous et sont conservés à chaque mise à jour :

```yaml
overrides:
  baud: 115200                          # vitesse de flash pour ce device
  micropython_board: ESP32_GENERIC
  micropython_variant: SPIRAM
  circuitpython_board: m5stack_atom_matrix
```

`make devices-list`, `make devices-show ID=atom1`, `make devices-remove ID=atom1`.

## Moniteur

- `make monitor` : interactif. `Ctrl-]` quitte, `Ctrl-T R` reset la carte, `Ctrl-T T` active/désactive l'horodatage.
  Les autres touches (Ctrl-C, Ctrl-D...) partent vers la carte.
- `make monitor-ts` : horodaté, avec reset au démarrage.
- `make log DURATION=30` : capture en lecture seule.

Chaque session est enregistrée, horodatée, dans `logs/<port>-<date>.log`.

## Fichiers

- `make upload` : copie `src/` (ou `SRC=...`) via mpremote, en sautant les fichiers identiques (sha256).
  `__pycache__`, `.DS_Store` et `*.pyc` sont exclus. Si un lecteur `CIRCUITPY` est monté et que la carte est en USB natif,
  la copie se fait directement sur le lecteur.
- `make upload-force`, `make ls`, `make cat FILE=boot.py`, `make rm FILE=lib/x.py`, `make run FILE=src/test.py`, `make reset`.

## Sécurité

- `make flash` et `make erase` demandent confirmation (`YES=1` pour passer outre).
- `make backup` sauvegarde toute la flash dans `backups/<mac>-<date>.bin`, `make restore FILE=...` la réécrit.
  Les sauvegardes peuvent contenir des secrets (identifiants Wi-Fi) : `backups/` est dans `.gitignore`.
- Si l'écriture échoue à 460800 bauds, l'outil relance à 115200 (fréquent avec les ponts FTDI des M5Stack Atom).

## Arborescence

```
Makefile               cibles génériques
requirements.txt       dépendances Python
tools/espbench/        CLI (python -m espbench) : ports, chip, firmware, devices, monitor, upload
src/                   code envoyé sur la carte
devices.yaml           registre des cartes
firmware/ backups/ logs/   générés (ignorés par git)
```
