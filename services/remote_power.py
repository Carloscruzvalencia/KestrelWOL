"""
Conexión Remota (RDP/SSH) y Acciones de Energía Remota (services/remote_power.py)
KestrelWOL - Arquitectura Offline-First
"""

from pathlib import Path
import platform
import re
import shutil
import subprocess
from typing import Optional, Tuple

from core.config import BASE_DIR
from services.network_discovery import IPV4_SAFE_REGEX


def launch_rdp(ip: str) -> Tuple[bool, str]:
    """Lanza mstsc.exe con validación estricta de IPv4."""
    if not ip or not isinstance(ip, str):
        return False, "Dirección IP no válida."
    clean_ip = ip.strip()
    if not IPV4_SAFE_REGEX.match(clean_ip):
        return False, f"IP '{clean_ip}' rechazada: formato IPv4 inseguro o inválido."
    try:
        creation_flags = 0x08000000 if platform.system().lower() == "windows" else 0
        subprocess.Popen(["mstsc", f"/v:{clean_ip}"], creationflags=creation_flags)
        return True, f"Iniciando sesión RDP hacia {clean_ip}..."
    except FileNotFoundError:
        return False, "Cliente RDP (mstsc.exe) no encontrado en el sistema."
    except Exception as e:
        return False, f"Error al abrir cliente RDP: {e}"


def launch_ssh(ip: str, user: Optional[str] = None, ssh_key: Optional[str] = None) -> Tuple[bool, str]:
    """Abre consola SSH interactiva sin shell=True."""
    if not ip or not isinstance(ip, str):
        return False, "Dirección IP no válida."
    clean_ip = ip.strip()
    if not IPV4_SAFE_REGEX.match(clean_ip):
        return False, f"IP '{clean_ip}' rechazada: formato IPv4 inseguro o inválido."

    clean_user = None
    if user:
        clean_user = str(user).strip()
        if not re.match(r"^[a-zA-Z0-9._-]+$", clean_user):
            return False, "Nombre de usuario SSH rechazado: contiene caracteres no permitidos."

    target = f"{clean_user}@{clean_ip}" if clean_user else clean_ip
    ssh_args = ["ssh"]
    if ssh_key and str(ssh_key).strip():
        key_path = Path(str(ssh_key).strip()).expanduser()
        if not key_path.exists():
            return False, f"Llave privada SSH no encontrada: {key_path}"
        ssh_args.extend(["-i", str(key_path)])
    ssh_args.append(target)

    try:
        creation_flags = 0x00000010 if platform.system().lower() == "windows" else 0
        cmd = ["cmd.exe", "/k", *ssh_args] if platform.system().lower() == "windows" else ssh_args
        subprocess.Popen(cmd, creationflags=creation_flags)
        return True, f"Abriendo consola SSH hacia {target}..."
    except FileNotFoundError:
        return False, "Cliente OpenSSH (ssh) no encontrado en el sistema."
    except Exception as e:
        return False, f"Error al iniciar consola SSH: {e}"


def remote_power_action(
    ip: str,
    action: str = "shutdown",
    timeout_sec: int = 30,
    method: str = "rpc",
    ssh_user: Optional[str] = None,
    ssh_key: Optional[str] = None,
) -> Tuple[bool, str]:
    """Ejecuta apagado, reinicio, suspensión o hibernación remota (RPC / psshutdown / SSH)."""
    if not ip or not isinstance(ip, str):
        return False, "Dirección IP no válida."
    clean_ip = ip.strip()
    if not IPV4_SAFE_REGEX.match(clean_ip):
        return False, f"IP '{clean_ip}' rechazada: formato IPv4 inseguro o inválido."

    act = (action or "shutdown").strip().lower()
    if act not in ("shutdown", "reboot", "suspend", "hibernate"):
        return False, f"Acción de energía no soportada: '{action}'."

    action_labels = {
        "shutdown": "Apagado",
        "reboot": "Reinicio",
        "suspend": "Suspensión",
        "hibernate": "Hibernación",
    }
    action_name = action_labels[act]
    is_reboot = (act == "reboot")
    safe_timeout = max(0, min(int(timeout_sec), 300))
    norm_method = (method or "rpc").strip().lower()
    flags = 0x08000000 if platform.system().lower() == "windows" else 0

    if norm_method in ("ssh_linux", "ssh_windows", "ssh"):
        clean_user = None
        if ssh_user and str(ssh_user).strip():
            clean_user = str(ssh_user).strip()
            if not re.match(r"^[a-zA-Z0-9._-]+$", clean_user):
                return False, "Usuario SSH inválido: contiene caracteres no permitidos."

        target = f"{clean_user}@{clean_ip}" if clean_user else clean_ip
        cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=3", "-o", "StrictHostKeyChecking=accept-new"]
        if ssh_key and str(ssh_key).strip():
            key_path = Path(str(ssh_key).strip()).expanduser()
            if not key_path.exists():
                return False, f"Llave privada SSH no encontrada: {key_path}"
            cmd.extend(["-i", str(key_path)])

        if norm_method == "ssh_windows":
            if act == "suspend":
                remote_cmd = "rundll32.exe powrprof.dll,SetSuspendState 0,1,0"
            elif act == "hibernate":
                remote_cmd = "shutdown /h"
            else:
                win_flag = "/r" if is_reboot else "/s"
                remote_cmd = f"shutdown {win_flag} /t {safe_timeout} /f"
        else:
            if act == "suspend":
                remote_cmd = "sudo -n systemctl suspend || systemctl suspend"
            elif act == "hibernate":
                remote_cmd = "sudo -n systemctl hibernate || systemctl hibernate"
            elif is_reboot:
                remote_cmd = "sudo -n reboot || sudo -n systemctl reboot || reboot"
            else:
                remote_cmd = "sudo -n shutdown -h now || sudo -n systemctl poweroff || shutdown -h now"

        cmd.extend([target, remote_cmd])
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, errors="replace", creationflags=flags, timeout=4.0)
            if res.returncode == 0:
                return True, f"{action_name} ordenada por SSH ({norm_method}) hacia {target}."
            err_text = res.stderr.strip() or res.stdout.strip() or f"Código SSH {res.returncode}"
            return False, f"Error SSH al comunicar con {target}: {err_text}"
        except FileNotFoundError:
            return False, "Cliente OpenSSH (ssh) no encontrado en el sistema."
        except subprocess.TimeoutExpired:
            return False, f"Tiempo de espera agotado (4s) al ejecutar {action_name.lower()} por SSH hacia {target}."
        except Exception as e:
            return False, f"Excepción al ejecutar {action_name.lower()} por SSH: {e}"

    if act in ("suspend", "hibernate"):
        psshut = shutil.which("psshutdown.exe") or shutil.which("psshutdown64.exe") or shutil.which("psshutdown")
        if not psshut:
            for cand in (BASE_DIR / "psshutdown.exe", BASE_DIR / "psshutdown64.exe"):
                if cand.exists():
                    psshut = str(cand)
                    break
        if not psshut:
            return (
                False,
                f"Windows `shutdown /m` no soporta {action_name.lower()} remota por RPC. "
                "Coloca `psshutdown.exe` (Sysinternals) en la carpeta de KestrelWOL o en el PATH, "
                "o cambia el método del equipo a 'SSH Windows' (usa rundll32 powrprof.dll,SetSuspendState).",
            )
        ps_flag = "-d" if act == "suspend" else "-h"
        cmd = [psshut, "-accepteula", ps_flag, "-t", str(min(safe_timeout, 15)), f"\\\\{clean_ip}"]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, errors="replace", creationflags=flags, timeout=5.0)
            if res.returncode == 0:
                return True, f"{action_name} ordenada mediante psshutdown hacia {clean_ip}."
            err_text = res.stderr.strip() or res.stdout.strip() or f"Código {res.returncode}"
            return False, f"Error de psshutdown hacia {clean_ip}: {err_text}"
        except FileNotFoundError:
            return False, "Ejecutable psshutdown.exe no encontrado."
        except subprocess.TimeoutExpired:
            return False, f"Tiempo de espera agotado (5s) al ejecutar psshutdown hacia {clean_ip}."
        except Exception as e:
            return False, f"Excepción al ejecutar psshutdown: {e}"

    flag = "/r" if is_reboot else "/s"
    comment = "Reinicio remoto programado desde KestrelWOL" if is_reboot else "Apagado remoto solicitado desde KestrelWOL"
    cmd = ["shutdown", "/m", f"\\\\{clean_ip}", flag, "/t", str(safe_timeout), "/c", comment, "/f"]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, errors="replace", creationflags=flags, timeout=3.0)
        if res.returncode == 0:
            return True, f"{action_name} ordenado correctamente para {clean_ip} ({safe_timeout}s de margen)."
        err_text = res.stderr.strip() or res.stdout.strip() or f"Código de error {res.returncode}"
        return False, f"Error al comunicar con {clean_ip}: {err_text}"
    except FileNotFoundError:
        return False, "Comando shutdown.exe no encontrado en el sistema."
    except subprocess.TimeoutExpired:
        return False, f"Tiempo de espera agotado (3s) esperando respuesta RPC de {clean_ip}."
    except Exception as e:
        return False, f"Excepción al ejecutar comando de energía remoto: {e}"
