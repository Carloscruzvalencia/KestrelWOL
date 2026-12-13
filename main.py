"""
Punto de Entrada Principal (main.py)
KestrelWOL - Arquitectura Desacoplada Offline-First
"""

import os
import subprocess
import sys
from pathlib import Path
from services.system_service import SystemService

# Reconfigurar codificación de consola para compatibilidad con Windows cp1252 / UTF-8
if sys.stdout is not None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

if sys.stderr is not None:
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def log(msg: str) -> None:
    """Imprime mensajes de diagnóstico seguros en terminal si existe salida estándar."""
    if sys.stdout is not None:
        try:
            print(msg, flush=True)
        except Exception:
            pass


def _ensure_dependencies_if_missing() -> None:
    """
    Si falta algún paquete de requirements.txt al importar la GUI,
    los instala de forma silenciosa antes de reintentar el arranque.
    """
    if getattr(sys, "frozen", False):
        return
    req_file = Path(__file__).resolve().parent / "requirements.txt"
    if not req_file.exists():
        return
    creation_flags = 0x08000000 if os.name == "nt" else 0
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "-r", str(req_file), "--quiet"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creation_flags,
        check=False,
    )


def main():
    app_instance = None

    def on_restore_signal():
        if app_instance is not None:
            app_instance.bring_to_front()

    # Comprobar instancia única antes de cargar librerías gráficas pesadas
    is_first_instance, lock_socket = SystemService.setup_single_instance(
        on_restore_callback=on_restore_signal
    )

    if not is_first_instance:
        log("[i] La aplicacion ya esta en ejecucion en segundo plano.")
        sys.exit(0)

    try:
        try:
            from ui.app import WakeOnLanApp
        except ModuleNotFoundError:
            _ensure_dependencies_if_missing()
            from ui.app import WakeOnLanApp

        app_instance = WakeOnLanApp()
        app_instance.deiconify()
        app_instance.state("normal")
        app_instance.lift()
        app_instance.focus_force()
        log("[OK] KestrelWOL iniciado correctamente.")
        app_instance.mainloop()
    except Exception as e:
        import traceback
        err_msg = f"[!] Error critico durante la ejecucion: {e}"
        if sys.stderr is not None:
            try:
                print(err_msg, file=sys.stderr, flush=True)
                traceback.print_exc()
            except Exception:
                pass
        sys.exit(1)
    finally:
        if lock_socket:
            try:
                lock_socket.close()
            except Exception:
                pass


if __name__ == "__main__":
    main()
