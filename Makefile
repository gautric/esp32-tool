# Banc ESP32 : MicroPython / CircuitPython
# Usage: make help
#
# Variables (toutes optionnelles) :
#   PORT=/dev/cu.xxx     port série (défaut : détection auto si une seule carte)
#   DEVICE=nom|MAC       sélectionne un device de devices.yaml (retrouvé par n° de série USB)
#   FLAVOR=micropython   micropython | circuitpython
#   BOARD=...            force le board firmware (ESP32_GENERIC_S3, m5stack_atom_lite...)
#   VARIANT=...          variante MicroPython (SPIRAM, SPIRAM_OCT, UNICORE, OTA)
#   CHIP=ESP32-S3        famille pour `fetch` sans carte branchée
#   PREVIEW=1            build preview (MicroPython) / unstable (CircuitPython)
#   LANG_CP=en_US        langue CircuitPython
#   BAUD=460800          vitesse de flash (défaut: overrides.baud du device, sinon 460800)
#   MON_BAUD=115200      vitesse du moniteur
#   SRC=src              répertoire envoyé par `make upload`
#   NAME=... NOTES=...   pour `make devices-save`
#   YES=1                pas de confirmation avant flash/erase
#   FILE=...             fichier pour restore / run / rm / cat

PYTHON   ?= python3
VENV     ?= .venv
PY       := $(VENV)/bin/python
BENCH    := PYTHONPATH=$(CURDIR)/tools $(PY) -m espbench
STAMP    := $(VENV)/.installed

FLAVOR   ?= micropython
BAUD     ?=
MON_BAUD ?= 115200
SRC      ?= src
LANG_CP  ?= en_US

opt = $(if $(strip $(2)),$(1) $(2))
SEL      = $(call opt,--port,$(PORT)) $(call opt,--device,$(DEVICE))
FWOPTS   = $(call opt,--board,$(BOARD)) $(if $(filter-out undefined,$(origin VARIANT)),--variant "$(VARIANT)") \
           $(if $(PREVIEW),--preview) --lang $(LANG_CP)
YESOPT   = $(if $(YES),--yes)

.DEFAULT_GOAL := help
.PHONY: help setup ports detect fetch fetch-devices fetch-mp fetch-cp fetch-all flash flash-mp flash-cp erase \
        backup restore monitor monitor-ts log repl upload upload-force ls run rm cat reset info \
        devices-save devices-list devices-show devices-remove clean distclean

help: ## Affiche cette aide
	@awk 'BEGIN{FS=":.*## "} /^[a-zA-Z_-]+:.*## /{printf "  \033[36m%-16s\033[0m %s\n",$$1,$$2}' $(MAKEFILE_LIST)
	@echo ""
	@echo "  Exemples: make flash FLAVOR=circuitpython   make upload DEVICE=atom1   make monitor PORT=/dev/cu.usbserial-XXX"

# ---------------------------------------------------------------- environnement
$(STAMP): requirements.txt
	@if command -v uv >/dev/null 2>&1; then \
		uv venv --allow-existing $(VENV) && uv pip install --python $(PY) -r requirements.txt; \
	else \
		$(PYTHON) -m venv $(VENV) && $(PY) -m pip install -q --upgrade pip && $(PY) -m pip install -r requirements.txt; \
	fi
	@touch $@

setup: $(STAMP) ## Crée le venv (.venv) et installe esptool, mpremote, pyserial...

# ---------------------------------------------------------------- détection
ports: $(STAMP) ## Liste les ports série ESP32 connectés
	@$(BENCH) ports

detect: $(STAMP) ## Identifie la puce (type, révision, flash, PSRAM, MAC) et le firmware conseillé
	@$(BENCH) detect $(SEL)

info: $(STAMP) ## Affiche le firmware Python en cours d'exécution
	@$(BENCH) info $(SEL)

# ---------------------------------------------------------------- firmware
fetch: $(STAMP) ## Dernière MicroPython + CircuitPython pour les cartes branchées (ou PORT=, DEVICE=, CHIP=)
	@$(BENCH) fetch --flavor all $(SEL) $(FWOPTS) $(call opt,--chip,$(CHIP))

fetch-mp: $(STAMP) ## Idem, MicroPython seulement
	@$(BENCH) fetch --flavor micropython $(SEL) $(FWOPTS) $(call opt,--chip,$(CHIP))

fetch-cp: $(STAMP) ## Idem, CircuitPython seulement
	@$(BENCH) fetch --flavor circuitpython $(SEL) $(FWOPTS) $(call opt,--chip,$(CHIP))

fetch-devices: $(STAMP) ## Télécharge MicroPython + CircuitPython pour TOUTES les cartes branchées
	@$(BENCH) fetch --flavor all $(if $(PREVIEW),--preview) --lang $(LANG_CP)

fetch-all: $(STAMP) ## Télécharge les firmwares génériques de toutes les familles ESP32
	@$(BENCH) fetch --all --flavor all $(if $(PREVIEW),--preview) --lang $(LANG_CP)

flash: $(STAMP) ## Détecte la puce, télécharge et flashe le bon firmware (FLAVOR=micropython|circuitpython)
	@$(BENCH) flash --flavor $(FLAVOR) $(SEL) $(FWOPTS) $(call opt,--baud,$(BAUD)) $(YESOPT) $(call opt,--file,$(FILE))

flash-mp: ## Raccourci: make flash FLAVOR=micropython
	@$(MAKE) --no-print-directory flash FLAVOR=micropython

flash-cp: ## Raccourci: make flash FLAVOR=circuitpython
	@$(MAKE) --no-print-directory flash FLAVOR=circuitpython

erase: $(STAMP) ## Efface toute la flash
	@$(BENCH) erase $(SEL) $(call opt,--baud,$(BAUD)) $(YESOPT)

backup: $(STAMP) ## Sauvegarde toute la flash dans backups/<mac>-<date>.bin
	@$(BENCH) backup $(SEL) $(call opt,--baud,$(BAUD))

restore: $(STAMP) ## Restaure une sauvegarde (FILE=backups/xxx.bin)
	@test -n "$(FILE)" || (echo "FILE=backups/xxx.bin requis" && exit 1)
	@$(BENCH) restore "$(FILE)" $(SEL) $(call opt,--baud,$(BAUD)) $(YESOPT)

# ---------------------------------------------------------------- monitoring
monitor: $(STAMP) ## Moniteur série interactif + log dans logs/ (Ctrl-] quitter, Ctrl-T R reset)
	@$(BENCH) monitor $(SEL) --baud $(MON_BAUD)

monitor-ts: $(STAMP) ## Moniteur avec horodatage et reset au démarrage
	@$(BENCH) monitor $(SEL) --baud $(MON_BAUD) --timestamps --reset

log: $(STAMP) ## Capture en lecture seule (DURATION=secondes optionnel)
	@$(BENCH) monitor $(SEL) --baud $(MON_BAUD) --read-only --timestamps $(call opt,--duration,$(DURATION))

repl: $(STAMP) ## REPL MicroPython/CircuitPython (mpremote)
	@$(BENCH) repl $(SEL)

# ---------------------------------------------------------------- fichiers
upload: $(STAMP) ## Envoie SRC (défaut src/) sur le device (fichiers modifiés seulement) puis soft-reset
	@$(BENCH) upload $(SEL) --src $(SRC) --reset

upload-force: $(STAMP) ## Renvoie tous les fichiers de SRC
	@$(BENCH) upload $(SEL) --src $(SRC) --reset --force

ls: $(STAMP) ## Arborescence des fichiers du device
	@$(BENCH) ls $(SEL)

run: $(STAMP) ## Exécute un fichier local sans le copier (FILE=src/main.py)
	@$(BENCH) run "$(or $(FILE),$(SRC)/main.py)" $(SEL)

rm: $(STAMP) ## Supprime un fichier/répertoire du device (FILE=lib/foo.py)
	@$(BENCH) rm "$(FILE)" $(SEL)

cat: $(STAMP) ## Affiche un fichier du device (FILE=boot.py)
	@$(BENCH) cat "$(FILE)" $(SEL)

reset: $(STAMP) ## Soft-reset du device
	@$(BENCH) reset $(SEL)

# ---------------------------------------------------------------- registre
devices-save: $(STAMP) ## Enregistre les cartes connectées dans devices.yaml (NAME=, NOTES=)
	@$(BENCH) devices save $(SEL) $(call opt,--name,$(NAME)) $(if $(NOTES),--notes "$(NOTES)")

devices-list: $(STAMP) ## Liste les devices de devices.yaml
	@$(BENCH) devices list

devices-show: $(STAMP) ## Détail d'un device (ID=nom|MAC)
	@$(BENCH) devices show "$(ID)"

devices-remove: $(STAMP) ## Retire un device du registre (ID=nom|MAC)
	@$(BENCH) devices remove "$(ID)"

# ---------------------------------------------------------------- nettoyage
clean: ## Supprime caches Python et logs
	rm -rf logs tools/espbench/__pycache__

distclean: clean ## Supprime aussi le venv et les firmwares téléchargés
	rm -rf $(VENV) firmware
