"""
Verificador Remoto de Salud WoL Pre-Apagado por SSH / WinRM (services/wol_remote_health.py)
KestrelWOL - Arquitectura Offline-First
"""

from pathlib import Path
import re
import subprocess
from typing import Any, Callable, Dict, List, Optional


def parse_win_health_output(out: str) -> Dict[str, Any]:
    """Interpreta la salida `FS=<0|1>;PM=<Enabled|Disabled>` de Windows remoto."""
    fs_match = re.search(r"FS=([01])", out)
    pm_match = re.search(r"PM=([^\r\n;]*)", out)
    fs_val = fs_match.group(1) if fs_match else ""
    pm_val = (pm_match.group(1) if pm_match else "").strip().lower()

    blockers: List[str] = []
    if fs_val == "1":
        blockers.append("Fast Startup ACTIVO")
    if pm_val and "disabled" in pm_val and "enabled" not in pm_val:
        blockers.append("WakeOnMagicPacket DESACTIVADO")

    if blockers:
        return {"status": "blocked", "label": "WoL BLOQUEADO", "detail": " | ".join(blockers)}
    if fs_val == "0" and ("enabled" in pm_val or not pm_val):
        return {"status": "ready", "label": "WoL READY", "detail": "Fast Startup OFF y Magic Packet habilitado"}
    return {"status": "unknown", "label": "", "detail": out}


def check_remote_wol_health(
    machine: Dict[str, Any],
    timeout: float = 5.0,
    resolve_ps: Optional[Callable[[], Optional[str]]] = None,
) -> Dict[str, Any]:
    """Consulta por SSH o WinRM si el equipo ONLINE tiene WoL habilitado antes de apagarlo."""
    ip = (machine.get("ip") or "").strip()
    if not ip or not re.match(r"^(?:(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\.){3}(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)$", ip):
        return {"status": "unknown", "label": "", "detail": "IP inválida"}

    method = (machine.get("shutdown_method") or "rpc").strip().lower()
    ssh_user = (machine.get("ssh_user") or "").strip()
    ssh_key = (machine.get("ssh_key") or "").strip()
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    if method in ("ssh_windows", "ssh_linux", "ssh"):
        if ssh_user and not re.match(r"^[a-zA-Z0-9._-]+$", ssh_user):
            return {"status": "unknown", "label": "", "detail": "Usuario SSH inválido"}
        target = f"{ssh_user}@{ip}" if ssh_user else ip
        cmd = ["ssh", "-o", "BatchMode=yes", "-o", f"ConnectTimeout={max(2, int(timeout - 1))}", "-o", "StrictHostKeyChecking=accept-new"]
        if ssh_key:
            kp = Path(ssh_key).expanduser()
            if kp.exists():
                cmd.extend(["-i", str(kp)])

        if method == "ssh_linux":
            remote_cmd = (
                "iface=$(ip route show default 2>/dev/null | awk '{print $5; exit}'); "
                "if [ -n \"$iface\" ]; then ethtool \"$iface\" 2>/dev/null | grep -i 'Wake-on:'; fi"
            )
        else:
            remote_cmd = (
                "powershell -NoProfile -NonInteractive -Command \""
                "$fs=(Get-ItemProperty 'HKLM:\\SYSTEM\\CurrentControlSet\\Control\\Session Manager\\Power' -Name HiberbootEnabled -EA SilentlyContinue).HiberbootEnabled; "
                "$pm=@(Get-NetAdapter -Physical -EA SilentlyContinue | Where-Object {$_.Status -eq 'Up' -and $_.InterfaceDescription -notmatch 'Wi-?Fi|Wireless|Bluetooth'} | "
                "ForEach-Object {(Get-NetAdapterPowerManagement -Name $_.Name -EA SilentlyContinue).WakeOnMagicPacket}); "
                "Write-Output ('FS='+$fs+';PM='+($pm -join ','))\""
            )
        cmd.extend([target, remote_cmd])
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout, creationflags=flags)
            out = (res.stdout or "").strip()
            if res.returncode != 0 or not out:
                return {"status": "unknown", "label": "", "detail": "Sin respuesta SSH para salud WoL"}
            if method == "ssh_linux":
                low = out.lower()
                if "wake-on:" in low and "g" in low.split("wake-on:")[-1]:
                    return {"status": "ready", "label": "WoL READY", "detail": "Linux ethtool Wake-on: g activo"}
                return {"status": "blocked", "label": "WoL BLOQUEADO", "detail": f"Linux ethtool sin modo 'g': {out}"}
            return parse_win_health_output(out)
        except FileNotFoundError:
            return {"status": "unknown", "label": "", "detail": "Cliente OpenSSH (ssh) no encontrado"}
        except subprocess.TimeoutExpired:
            return {"status": "unknown", "label": "", "detail": "Timeout SSH al consultar salud WoL"}
        except Exception:
            return {"status": "unknown", "label": "", "detail": "Error SSH al consultar salud WoL"}

    ps_exe = resolve_ps() if resolve_ps else None
    if not ps_exe:
        return {"status": "unknown", "label": "", "detail": "PowerShell no disponible"}
    ps_cmd = (
        f"Invoke-Command -ComputerName '{ip}' -ErrorAction Stop -ScriptBlock {{"
        "$fs=(Get-ItemProperty 'HKLM:\\SYSTEM\\CurrentControlSet\\Control\\Session Manager\\Power' -Name HiberbootEnabled -EA SilentlyContinue).HiberbootEnabled; "
        "$pm=@(Get-NetAdapter -Physical -EA SilentlyContinue | Where-Object {$_.Status -eq 'Up' -and $_.InterfaceDescription -notmatch 'Wi-?Fi|Wireless|Bluetooth'} | "
        "ForEach-Object {(Get-NetAdapterPowerManagement -Name $_.Name -EA SilentlyContinue).WakeOnMagicPacket}); "
        "Write-Output ('FS='+$fs+';PM='+($pm -join ','))}"
    )
    try:
        res = subprocess.run([ps_exe, "-NoProfile", "-NonInteractive", "-Command", ps_cmd], capture_output=True, text=True, errors="replace", timeout=timeout, creationflags=flags)
        out = (res.stdout or "").strip()
        if res.returncode != 0 or not out:
            return {"status": "unknown", "label": "", "detail": "WinRM no disponible en el destino"}
        return parse_win_health_output(out)
    except FileNotFoundError:
        return {"status": "unknown", "label": "", "detail": "PowerShell no encontrado"}
    except subprocess.TimeoutExpired:
        return {"status": "unknown", "label": "", "detail": "Timeout WinRM"}
    except Exception:
        return {"status": "unknown", "label": "", "detail": "WinRM no respondió"}
