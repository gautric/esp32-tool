"""Interactive serial monitor with optional timestamps and log file.

Keys: Ctrl-] quit, Ctrl-T then R = reset board, Ctrl-T then T = toggle timestamps.
Everything else (Ctrl-C, Ctrl-D, ...) is forwarded to the board.
"""

from __future__ import annotations

import os
import select
import sys
import termios
import threading
import time
import tty
from datetime import datetime
from pathlib import Path

import serial

from . import BenchError

CTRL_RBRACKET = b"\x1d"
CTRL_T = b"\x14"


def open_serial(port: str, baud: int) -> serial.Serial:
    s = serial.Serial()
    s.port, s.baudrate, s.timeout = port, baud, 0.1
    # Keep EN/IO0 released when opening (avoid holding the ESP32 in reset/bootloader).
    s.dtr = False
    s.rts = False
    try:
        s.open()
    except serial.SerialException as e:
        raise BenchError(f"Impossible d'ouvrir {port}: {e}") from e
    return s


def hard_reset(s: serial.Serial) -> None:
    s.dtr = False
    s.rts = True  # EN low
    time.sleep(0.1)
    s.rts = False


class Monitor:
    def __init__(self, port: str, baud: int, log_path: Path | None, timestamps: bool, interactive: bool):
        self.ser = open_serial(port, baud)
        self.log = log_path.open("a", buffering=1, encoding="utf-8") if log_path else None
        self.timestamps = timestamps
        self.interactive = interactive
        self.alive = True
        self._bol = True  # at beginning of line (for timestamps)

    def _stamp(self) -> str:
        return datetime.now().strftime("%H:%M:%S.%f")[:-3]

    def _emit(self, text: str) -> None:
        out, logged = [], []
        for ch in text:
            if self._bol and ch not in "\r\n":
                stamp = f"[{self._stamp()}] "
                logged.append(stamp)
                if self.timestamps:
                    out.append(f"\x1b[2m{stamp}\x1b[0m")
                self._bol = False
            out.append(ch)
            logged.append(ch)
            if ch == "\n":
                self._bol = True
        sys.stdout.write("".join(out).replace("\n", "\r\n") if self.interactive else "".join(out))
        sys.stdout.flush()
        if self.log:
            self.log.write("".join(logged).replace("\r", ""))

    def reader(self) -> None:
        while self.alive:
            try:
                data = self.ser.read(self.ser.in_waiting or 1)
            except serial.SerialException as e:
                self._emit(f"\n--- port perdu: {e}\n")
                self.alive = False
                break
            if data:
                self._emit(data.decode("utf-8", errors="replace"))

    def run(self, reset: bool, duration: float | None = None) -> None:
        mode = "interactif, Ctrl-] pour quitter, Ctrl-T R reset" if self.interactive else "lecture seule, Ctrl-C pour quitter"
        print(f"--- moniteur {self.ser.port} @ {self.ser.baudrate} ({mode})")
        if self.log:
            print(f"--- log: {self.log.name}")
        if reset:
            hard_reset(self.ser)
        t = threading.Thread(target=self.reader, daemon=True)
        t.start()
        try:
            if self.interactive:
                self._interactive_loop()
            else:
                end = time.monotonic() + duration if duration else None
                while self.alive and (end is None or time.monotonic() < end):
                    time.sleep(0.2)
        except KeyboardInterrupt:
            pass
        finally:
            self.alive = False
            t.join(timeout=1)
            self.ser.close()
            if self.log:
                self.log.close()
            print("\r\n--- fin du moniteur")

    def _interactive_loop(self) -> None:
        fd = sys.stdin.fileno()
        old = termios.tcgetattr(fd)
        try:
            tty.setraw(fd)
            menu = False
            while self.alive:
                r, _, _ = select.select([fd], [], [], 0.2)
                if not r:
                    continue
                ch = os.read(fd, 1)
                if menu:
                    menu = False
                    if ch.lower() == b"r":
                        self._emit("\n--- reset\n")
                        hard_reset(self.ser)
                    elif ch.lower() == b"t":
                        self.timestamps = not self.timestamps
                    elif ch == CTRL_T:
                        self.ser.write(CTRL_T)
                    continue
                if ch == CTRL_RBRACKET:
                    break
                if ch == CTRL_T:
                    menu = True
                    continue
                self.ser.write(ch)
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)


def run_monitor(
    port: str,
    baud: int,
    log_path: Path | None,
    timestamps: bool,
    reset: bool,
    read_only: bool,
    duration: float | None = None,
) -> None:
    interactive = not read_only and not duration and sys.stdin.isatty()
    if log_path:
        log_path.parent.mkdir(parents=True, exist_ok=True)
    Monitor(port, baud, log_path, timestamps, interactive).run(reset, duration)
