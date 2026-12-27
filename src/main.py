# Exemple minimal compatible MicroPython et CircuitPython.
# CircuitPython exécute code.py (ou main.py) ; MicroPython exécute boot.py puis main.py.
import sys
import time

print("Hello from", sys.implementation.name, sys.platform)

n = 0
while True:
    print("tick", n)
    n += 1
    time.sleep(2)
