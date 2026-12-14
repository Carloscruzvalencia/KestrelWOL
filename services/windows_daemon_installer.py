"""
Instalador de Servicio/Daemon en Segundo Plano de Windows (services/windows_daemon_installer.py)
KestrelWOL - Arquitectura Offline-First
"""

from pathlib import Path
import platform
import shutil
import subprocess
import sys
from typing import List, Tuple

from core.config import BASE_DIR


def build_daemon_command() -> Tuple[str, str]:
    """Devuelve (ejecutable, argumentos) para correr `--daemon` sin sesión GUI."""
    if getattr(sys, "frozen", False):
        return str(Path(sys.executable).resolve()), "--daemon"
    cli_path = BASE_DIR / "cli.py"
    py_exec = Path(sys.executable).resolve()
    pyw_exec = py_exec.with_name("pythonw.exe")
    runner = str(pyw_exec if pyw_exec.exists() else py_exec)
    return runner, f'"{cli_path}" --daemon'


def install_background_service() -> Tuple[bool, str]:
    """Instala el daemon al arranque vía NSSM (`KestrelWOLService`) o Task Scheduler (`KestrelWOLDaemon`)."""
    if platform.system().lower() != "windows":
        return False, "La instalación de servicio de Windows solo está disponible en Windows."

    exe_path, args_str = build_daemon_command()
    flags = 0x08000000
    nssm = shutil.which("nssm")

    if nssm:
        svc = "KestrelWOLService"
        try:
            subprocess.run([nssm, "install", svc, exe_path, args_str], capture_output=True, text=True, errors="replace", creationflags=flags, timeout=8.0)
            subprocess.run([nssm, "set", svc, "AppDirectory", str(BASE_DIR)], capture_output=True, text=True, errors="replace", creationflags=flags, timeout=5.0)
            subprocess.run([nssm, "set", svc, "DisplayName", "KestrelWOL Background Scheduler"], capture_output=True, text=True, errors="replace", creationflags=flags, timeout=5.0)
            subprocess.run([nssm, "set", svc, "Start", "SERVICE_AUTO_START"], capture_output=True, text=True, errors="replace", creationflags=flags, timeout=5.0)
            res = subprocess.run(["sc", "start", svc], capture_output=True, text=True, errors="replace", creationflags=flags, timeout=8.0)
            if res.returncode == 0:
                return True, f"Servicio Windows '{svc}' instalado e iniciado vía NSSM."
            return True, f"Servicio Windows '{svc}' registrado vía NSSM (inicia con Windows o con 'sc start {svc}')."
        except (subprocess.TimeoutExpired, FileNotFoundError, OSError) as e:
            return False, f"Error instalando servicio con NSSM: {e}"

    task_name = "KestrelWOLDaemon"
    tr_cmd = f'"{exe_path}" {args_str}'
    try:
        res = subprocess.run(
            ["schtasks", "/Create", "/TN", task_name, "/TR", tr_cmd, "/SC", "ONSTART", "/RU", "SYSTEM", "/RL", "HIGHEST", "/F"],
            capture_output=True, text=True, errors="replace", creationflags=flags, timeout=8.0,
        )
        if res.returncode == 0:
            subprocess.run(["schtasks", "/Run", "/TN", task_name], capture_output=True, text=True, errors="replace", creationflags=flags, timeout=5.0)
            return True, f"Daemon '{task_name}' registrado al arranque de Windows (SYSTEM, sin requerir sesión de usuario)."
        err = res.stderr.strip() or res.stdout.strip() or f"Código {res.returncode}"
        return False, f"No se pudo registrar el servicio/tarea (¿requiere permisos de Administrador?): {err}"
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError) as e:
        return False, f"Error al registrar el daemon del sistema: {e}"


def uninstall_background_service() -> Tuple[bool, str]:
    """Desinstala el servicio NSSM `KestrelWOLService` o la tarea `KestrelWOLDaemon`."""
    if platform.system().lower() != "windows":
        return False, "Solo disponible en Windows."

    flags = 0x08000000
    msgs: List[str] = []
    nssm = shutil.which("nssm")
    svc = "KestrelWOLService"
    try:
        subprocess.run(["sc", "stop", svc], capture_output=True, text=True, errors="replace", creationflags=flags, timeout=3.0)
        if nssm:
            r = subprocess.run([nssm, "remove", svc, "confirm"], capture_output=True, text=True, errors="replace", creationflags=flags, timeout=4.0)
            if r.returncode == 0:
                msgs.append(f"Servicio '{svc}' eliminado (NSSM).")
        else:
            r = subprocess.run(["sc", "delete", svc], capture_output=True, text=True, errors="replace", creationflags=flags, timeout=3.0)
            if r.returncode == 0:
                msgs.append(f"Servicio '{svc}' eliminado (sc.exe).")
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        pass

    try:
        subprocess.run(["schtasks", "/End", "/TN", "KestrelWOLDaemon"], capture_output=True, text=True, errors="replace", creationflags=flags, timeout=3.0)
        r_task = subprocess.run(["schtasks", "/Delete", "/TN", "KestrelWOLDaemon", "/F"], capture_output=True, text=True, errors="replace", creationflags=flags, timeout=4.0)
        if r_task.returncode == 0:
            msgs.append("Tarea de arranque 'KestrelWOLDaemon' eliminada.")
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        pass

    if msgs:
        return True, " ".join(msgs)
    return False, "No se encontró ningún servicio o tarea de KestrelWOL instalada."


def get_background_service_status() -> str:
    """Consulta el estado del servicio `KestrelWOLService` o la tarea `KestrelWOLDaemon`."""
    if platform.system().lower() != "windows":
        return "No disponible fuera de Windows."
    flags = 0x08000000
    try:
        r_sc = subprocess.run(["sc", "query", "KestrelWOLService"], capture_output=True, text=True, errors="replace", creationflags=flags, timeout=3.0)
        if r_sc.returncode == 0:
            return r_sc.stdout.strip()
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        pass
    try:
        r_task = subprocess.run(["schtasks", "/Query", "/TN", "KestrelWOLDaemon", "/FO", "LIST"], capture_output=True, text=True, errors="replace", creationflags=flags, timeout=3.0)
        if r_task.returncode == 0:
            return r_task.stdout.strip()
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        pass
    return "No instalado."
