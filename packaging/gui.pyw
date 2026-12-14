"""
KestrelWOL - Lanzador sin Consola (gui.pyw)
Punto de entrada nativo de Windows (.pyw) que ejecuta la arquitectura
modular desacoplada (core/, services/, ui/).
"""

from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
from main import main

if __name__ == "__main__":
    main()
