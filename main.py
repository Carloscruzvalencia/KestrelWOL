"""
Punto de Entrada Principal (main.py)
KestrelWOL - Arquitectura Desacoplada Offline-First
"""

import os
import sys
from services.system_service import SystemService

# En pythonw / PyInstaller (--noconsole) sys.stdout y sys.stderr son None; evitar NoneType.write en librerías GUI
_HAS_REAL_STDERR: bool = sys.stderr is not None

if sys.stdout is None:
    try:
        sys.stdout = open(os.devnull, "w", encoding="utf-8", errors="replace")
    except Exception:
        pass
else:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

if sys.stderr is None:
    try:
        sys.stderr = open(os.devnull, "w", encoding="utf-8", errors="replace")
    except Exception:
        pass
else:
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


def _fail_missing_dependency(err: ModuleNotFoundError) -> None:
    """
    Falla rápido y de forma explícita indicando el paquete faltante
    sin ejecutar instalaciones automáticas de pip en segundo plano.
    """
    missing = getattr(err, "name", None) or str(err)
    msg = (
        f"No se pudo iniciar KestrelWOL porque falta el módulo requerido: '{missing}'.\n\n"
        "Instala las dependencias declaradas en requirements.txt antes de ejecutar:\n"
        "    pip install -r requirements.txt"
    )
    if _HAS_REAL_STDERR and sys.stderr is not None:
        try:
            print(f"[!] {msg}", file=sys.stderr, flush=True)
        except Exception:
            pass

    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, msg, "KestrelWOL - Dependencia faltante", 0x10)
        except Exception:
            pass
    sys.exit(1)


def main():
    extra_args = [arg for arg in sys.argv[1:] if arg.strip()]
    if extra_args == ["--daemon"]:
        from cli import run_daemon
        run_daemon()
        return

    # Descartar argumentos inesperados en modo gráfico (especialmente si Modo Kiosco está activo)
    if extra_args:
        sys.argv = [sys.argv[0]]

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
        except ModuleNotFoundError as dep_err:
            _fail_missing_dependency(dep_err)
            return

        app_instance = WakeOnLanApp()
        app_instance.deiconify()
        app_instance.state("normal")
        app_instance.lift()
        app_instance.focus_force()
        log("[OK] KestrelWOL iniciado correctamente.")
        app_instance.mainloop()
    except Exception as e:
        import traceback
        from core.config import DATA_DIR

        tb_text = traceback.format_exc()
        err_msg = f"[!] Error critico durante la ejecucion: {e}"
        try:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            (DATA_DIR / "startup_crash.log").write_text(f"{err_msg}\n{tb_text}", encoding="utf-8")
        except Exception:
            pass
        if _HAS_REAL_STDERR and sys.stderr is not None:
            try:
                print(err_msg, file=sys.stderr, flush=True)
                traceback.print_exc()
            except Exception:
                pass
        elif os.name == "nt" and os.environ.get("KESTRELWOL_NO_CRASH_DIALOG") != "1":
            try:
                import ctypes
                ctypes.windll.user32.MessageBoxW(
                    0,
                    f"No se pudo iniciar KestrelWOL:\n{e}\n\nDetalle guardado en data\\startup_crash.log",
                    "KestrelWOL - Error de inicio",
                    0x10,
                )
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
