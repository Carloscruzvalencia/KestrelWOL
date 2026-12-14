"""
Servicio de Diagnóstico WoL y Preparación de PC Destino (services/wol_diagnostic_service.py)
KestrelWOL - Aplicación de Escritorio Windows (Offline-First)

Resuelve las causas más frecuentes por las que un equipo Windows no responde a
Magic Packets Wake-on-LAN ("el muro invisible de BIOS/Windows"):
  1. Inicio Rápido de Windows (Fast Startup / HiberbootEnabled = 1)
  2. Wake on Magic Packet desactivado en el driver o administración de energía de la NIC
  3. Ahorro de energía EEE (Energy Efficient Ethernet) / Green Ethernet en el adaptador
  4. ErP Ready / Deep Sleep activado en BIOS/UEFI (guía verificable por el operador)

Diseñado con tolerancia a fallos para entornos corporativos y usuarios estándar (no-admin):
  - Resolución robusta de powershell.exe / powercfg.exe aunque falle el PATH.
  - Detección de bloqueos por GPO / ExecutionPolicy / usuario secundario sin privilegios.
  - Protección contra bucle infinito de elevación UAC (-NoElevate).
  - Verificación de existencia del .ps1 y soporte de rutas UNC / espacios en el .bat.
"""

import ctypes
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple


from services import wol_client_script_generator as _script_gen
from services import wol_remote_health as _remote_health

_FAST_STARTUP_REG_PATH = r"SYSTEM\CurrentControlSet\Control\Session Manager\Power"
_FAST_STARTUP_REG_NAME = "HiberbootEnabled"

_WIFI_PATTERN = re.compile(r"(wi-?fi|wireless|wlan|802\.11|inal[aá]mbric)", re.IGNORECASE)

_PS_DIAGNOSTIC_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
$WarningPreference = 'SilentlyContinue'
$ProgressPreference = 'SilentlyContinue'
if (-not (Get-Command Get-NetAdapter -ErrorAction SilentlyContinue)) {
    Write-Output '__KESTREL_NO_NETADAPTER__'
    exit 0
}
$adapters = @(Get-NetAdapter -Physical | Where-Object { $_.Status -ne 'Not Present' -and $_.InterfaceDescription -notmatch 'Bluetooth' })
$result = @()
foreach ($nic in $adapters) {
    $props = @(Get-NetAdapterAdvancedProperty -Name $nic.Name)
    $pm = Get-NetAdapterPowerManagement -Name $nic.Name
    $ipv4 = (Get-NetIPAddress -InterfaceIndex $nic.ifIndex -AddressFamily IPv4 | Select-Object -First 1).IPAddress

    $wompProp = $props | Where-Object { $_.RegistryKeyword -match 'WakeOnMagicPacket|EnablePME' -or $_.DisplayName -match 'Wake on Magic Packet|Activar en Magic Packet' } | Select-Object -First 1
    $eeeProp = $props | Where-Object { $_.RegistryKeyword -match '^\*?EEE$|EEELinkAdvertisement|GreenEthernet' -or $_.DisplayName -match 'Energy[- ]Efficient Ethernet|EEE|Green Ethernet' } | Select-Object -First 1

    $result += [PSCustomObject]@{
        name = [string]$nic.Name
        description = [string]$nic.InterfaceDescription
        media_type = [string]$nic.PhysicalMediaType
        status = [string]$nic.Status
        mac = [string]$nic.MacAddress
        ipv4 = [string]$ipv4
        womp_prop_name = if ($wompProp) { [string]$wompProp.DisplayName } else { '' }
        womp_prop_value = if ($wompProp) { [string]$wompProp.DisplayValue } else { '' }
        womp_reg_value = if ($wompProp) { [string]$wompProp.RegistryValue } else { '' }
        pm_wake_magic = if ($pm) { [string]$pm.WakeOnMagicPacket } else { '' }
        pm_sleep_disconnect = if ($pm) { [string]$pm.DeviceSleepOnDisconnect } else { '' }
        eee_prop_name = if ($eeeProp) { [string]$eeeProp.DisplayName } else { '' }
        eee_prop_value = if ($eeeProp) { [string]$eeeProp.DisplayValue } else { '' }
        eee_reg_value = if ($eeeProp) { [string]$eeeProp.RegistryValue } else { '' }
    }
}
if ($result.Count -eq 0) { '[]' } else { $result | ConvertTo-Json -Depth 3 -Compress }
"""


def _is_enabled_value(display_val: str, reg_val: str) -> Optional[bool]:
    """Interpreta valores de propiedades avanzadas de drivers Windows en ES/EN."""
    dv = (display_val or "").strip().lower()
    rv = (reg_val or "").strip().lower()
    if dv in ("disabled", "deshabilitado", "desactivado", "off", "no", "0"):
        return False
    if dv in ("enabled", "habilitado", "activado", "on", "yes", "1"):
        return True
    if "disabled" in dv or "deshabilit" in dv or "desactiv" in dv:
        return False
    if "enabled" in dv or "habilit" in dv or "activ" in dv:
        return True
    if rv in ("0", "{0}"):
        return False
    if rv in ("1", "{1}"):
        return True
    return None


def _is_wifi_adapter(nic: Dict[str, Any]) -> bool:
    """Detecta si un adaptador físico es Wi-Fi (donde WoL rara vez funciona)."""
    haystack = " ".join(
        str(nic.get(k, "") or "") for k in ("name", "description", "media_type")
    )
    return bool(_WIFI_PATTERN.search(haystack))


def _resolve_powershell_exe() -> Optional[str]:
    """
    Localiza powershell.exe de forma segura incluso si el PATH del sistema está
    dañado o recortado (muy común en entornos corporativos o ejecutables congelados).
    """
    if sys.platform == "win32":
        sys_root = os.environ.get("SystemRoot") or r"C:\Windows"
        win_ps = Path(sys_root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        if win_ps.exists():
            return str(win_ps)
    for candidate in ("powershell.exe", "pwsh.exe"):
        found = shutil.which(candidate)
        if found:
            return found
    return None


def _is_current_user_admin() -> bool:
    """Devuelve True si el proceso actual tiene privilegios de Administrador en Windows."""
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


class WolDiagnosticService:
    """
    Servicio desacoplado de diagnóstico local y generación de script .ps1 de 1 clic
    para preparar cualquier equipo Windows destino para Wake-on-LAN.
    """

    DEFAULT_SCRIPT_FILENAME: str = _script_gen.DEFAULT_SCRIPT_FILENAME
    DEFAULT_BAT_FILENAME: str = _script_gen.DEFAULT_BAT_FILENAME

    @staticmethod
    def check_fast_startup() -> Dict[str, Any]:
        """
        Comprueba si el Inicio Rápido de Windows (HiberbootEnabled) está activo.
        No requiere privilegios de Administrador (solo lectura en HKLM).
        """
        if sys.platform != "win32":
            return {
                "id": "fast_startup",
                "title": "Inicio Rápido de Windows (Fast Startup)",
                "status": "info",
                "value": "N/A",
                "detail": "Comprobación disponible únicamente en equipos Windows.",
            }

        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _FAST_STARTUP_REG_PATH, 0, winreg.KEY_READ) as key:
                val, _ = winreg.QueryValueEx(key, _FAST_STARTUP_REG_NAME)
            enabled = int(val) != 0
            if enabled:
                return {
                    "id": "fast_startup",
                    "title": "Inicio Rápido de Windows (Fast Startup)",
                    "status": "error",
                    "value": "ACTIVO (HiberbootEnabled=1)",
                    "detail": (
                        "BLOQUEO DETECTADO: Windows entra en estado S4 híbrido al apagar e impide "
                        "que la tarjeta de red responda a Magic Packets. Desactívalo con el script .ps1."
                    ),
                }
            return {
                "id": "fast_startup",
                "title": "Inicio Rápido de Windows (Fast Startup)",
                "status": "ok",
                "value": "Desactivado (HiberbootEnabled=0)",
                "detail": "Correcto: Windows realiza apagado S5 real compatible con Wake-on-LAN.",
            }
        except FileNotFoundError:
            return {
                "id": "fast_startup",
                "title": "Inicio Rápido de Windows (Fast Startup)",
                "status": "warning",
                "value": "Clave no encontrada",
                "detail": "No existe la clave HiberbootEnabled; ejecute el script .ps1 para fijarla en 0.",
            }
        except PermissionError:
            return {
                "id": "fast_startup",
                "title": "Inicio Rápido de Windows (Fast Startup)",
                "status": "warning",
                "value": "Sin permisos de lectura",
                "detail": (
                    "Esta cuenta de usuario tiene restringido el acceso a la clave de energía del Registro. "
                    "Ejecuta el script .ps1 como Administrador o revisa Panel de Control > Opciones de energía."
                ),
            }
        except Exception as e:
            return {
                "id": "fast_startup",
                "title": "Inicio Rápido de Windows (Fast Startup)",
                "status": "warning",
                "value": "No verificable",
                "detail": f"No se pudo leer el Registro de Windows: {e}",
            }

    @staticmethod
    def inspect_local_adapters(timeout: float = 10.0) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """
        Consulta las propiedades Wake on Magic Packet, administración de energía y EEE
        de los adaptadores físicos de red mediante PowerShell (solo lectura).
        Tolera falta de PowerShell, bloqueos por GPO/AppLocker y salidas corruptas.
        """
        if sys.platform != "win32":
            return [], "Inspección de adaptadores solo disponible en Windows."

        ps_exe = _resolve_powershell_exe()
        if not ps_exe:
            return [], (
                "No se encontró powershell.exe en el sistema. Comprueba que Windows PowerShell "
                "esté instalado o revisa manualmente el Administrador de dispositivos."
            )

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.run(
                [
                    ps_exe,
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-Command",
                    _PS_DIAGNOSTIC_SCRIPT,
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=creationflags,
            )
            raw = (proc.stdout or "").strip()
            stderr_low = (proc.stderr or "").strip().lower()

            if "__KESTREL_NO_NETADAPTER__" in raw:
                return [], (
                    "Este equipo no dispone del módulo NetAdapter de Windows PowerShell "
                    "(edición recortada o WMI dañado). Revisa el adaptador en Administrador de dispositivos."
                )

            if proc.returncode != 0 and not raw:
                if any(k in stderr_low for k in ("policy", "applocker", "blocked", "bloquead", "restricted", "denegad", "denied")):
                    return [], (
                        "Las políticas de seguridad del sistema (GPO / AppLocker / Antivirus) han bloqueado "
                        "la consulta de PowerShell con este usuario. Ejecuta el script .ps1 con una cuenta Administrador."
                    )
                return [], (
                    f"PowerShell devolvió código {proc.returncode} al consultar adaptadores de red."
                )

            if not raw:
                return [], None

            # Extraer bloque JSON incluso si algún perfil/módulo imprimió texto previo
            json_start = min(
                (i for i in (raw.find("["), raw.find("{")) if i != -1),
                default=-1,
            )
            if json_start == -1:
                return [], "La respuesta de PowerShell no contenía datos estructurados de adaptadores."

            parsed = json.loads(raw[json_start:])
            if isinstance(parsed, dict):
                return [parsed], None
            if isinstance(parsed, list):
                return parsed, None
            return [], None
        except FileNotFoundError:
            return [], "No se pudo ejecutar powershell.exe (archivo no encontrado o bloqueado)."
        except PermissionError:
            return [], "Permiso denegado por el sistema al intentar ejecutar powershell.exe."
        except subprocess.TimeoutExpired:
            return [], "Tiempo de espera agotado al consultar adaptadores de red (WMI/CIM lento)."
        except json.JSONDecodeError:
            return [], "No se pudo interpretar la salida de adaptadores de red de PowerShell."
        except Exception as e:
            return [], f"No se pudieron consultar los adaptadores de red: {e}"

    @classmethod
    def evaluate_adapter_checks(
        cls,
        adapters: List[Dict[str, Any]],
        is_admin: Optional[bool] = None,
    ) -> List[Dict[str, Any]]:
        """Transforma los datos crudos de adaptadores en hallazgos legibles para GUI/CLI."""
        checks: List[Dict[str, Any]] = []
        if is_admin is None:
            is_admin = _is_current_user_admin()

        if not adapters:
            checks.append(
                {
                    "id": "adapters_none",
                    "title": "Adaptadores de red físicos",
                    "status": "warning",
                    "value": "No detectados",
                    "detail": (
                        "No se detectaron adaptadores Ethernet/físicos accesibles. "
                        "Recuerda que WoL funciona de forma fiable sobre cable Ethernet (RJ-45)."
                    ),
                }
            )
            return checks

        for idx, nic in enumerate(adapters):
            name = nic.get("name") or f"Adaptador #{idx + 1}"
            desc = nic.get("description") or ""
            status_nic = nic.get("status") or ""
            mac = (nic.get("mac") or "N/D").replace("-", ":")
            ipv4 = nic.get("ipv4") or "Sin IPv4"

            # Separar Wi-Fi para no generar falsos errores críticos
            if _is_wifi_adapter(nic):
                checks.append(
                    {
                        "id": f"nic_wifi_{idx}",
                        "title": f"NIC [{name}] — Adaptador Wi-Fi",
                        "status": "info",
                        "value": f"Wi-Fi ({status_nic or 'N/D'})",
                        "detail": (
                            f"{desc} · MAC: {mac} · IP: {ipv4}. "
                            "Aviso: Wake-on-LAN sobre Wi-Fi (WoWLAN) no suele funcionar con el PC apagado; "
                            "utiliza siempre cable Ethernet (RJ-45)."
                        ),
                    }
                )
                continue

            # 1. Wake on Magic Packet (driver + power management)
            womp_driver = _is_enabled_value(nic.get("womp_prop_value", ""), nic.get("womp_reg_value", ""))
            womp_pm = _is_enabled_value(nic.get("pm_wake_magic", ""), "")

            if womp_driver is False or womp_pm is False:
                womp_status = "error"
                womp_val = (
                    f"Driver: {nic.get('womp_prop_value') or 'N/D'} | "
                    f"Energía: {nic.get('pm_wake_magic') or 'N/D'}"
                )
                womp_detail = (
                    f"{desc} ({mac} · {ipv4}) — Wake on Magic Packet está DESACTIVADO. "
                    "Aplica el script .ps1 para habilitarlo en el driver y en la administración de energía."
                )
            elif womp_driver is True and (womp_pm is True or womp_pm is None):
                womp_status = "ok"
                womp_val = f"Habilitado ({status_nic})"
                womp_detail = f"{desc} · MAC: {mac} · IP: {ipv4}"
            else:
                womp_status = "warning"
                womp_val = "No confirmado"
                if not is_admin:
                    womp_detail = (
                        f"{desc} ({mac} · {ipv4}) — Estás con una cuenta estándar (sin Administrador): "
                        "Windows puede ocultar las propiedades avanzadas del driver. Ejecuta el script .ps1 "
                        "con credenciales de Administrador para verificarlo y aplicarlo."
                    )
                else:
                    womp_detail = (
                        f"{desc} ({mac} · {ipv4}) — El driver no expone la propiedad estándar "
                        "'Wake on Magic Packet'. Comprueba que tienes el driver oficial del fabricante."
                    )

            checks.append(
                {
                    "id": f"nic_womp_{idx}",
                    "title": f"NIC [{name}] — Wake on Magic Packet",
                    "status": womp_status,
                    "value": womp_val,
                    "detail": womp_detail,
                }
            )

            # 2. EEE (Energy Efficient Ethernet) / Green Ethernet
            eee_name = nic.get("eee_prop_name") or ""
            eee_val = nic.get("eee_prop_value") or ""
            eee_enabled = _is_enabled_value(eee_val, nic.get("eee_reg_value", ""))
            if eee_name:
                if eee_enabled is True:
                    checks.append(
                        {
                            "id": f"nic_eee_{idx}",
                            "title": f"NIC [{name}] — Ahorro de energía EEE",
                            "status": "error",
                            "value": f"ACTIVO ({eee_val})",
                            "detail": (
                                f"Propiedad '{eee_name}' activa: puede dormir el enlace físico Ethernet al apagar "
                                "e impedir la recepción del Magic Packet. El script .ps1 lo desactiva."
                            ),
                        }
                    )
                elif eee_enabled is False:
                    checks.append(
                        {
                            "id": f"nic_eee_{idx}",
                            "title": f"NIC [{name}] — Ahorro de energía EEE",
                            "status": "ok",
                            "value": f"Desactivado ({eee_val})",
                            "detail": f"Propiedad '{eee_name}' desactivada correctamente.",
                        }
                    )
                else:
                    checks.append(
                        {
                            "id": f"nic_eee_{idx}",
                            "title": f"NIC [{name}] — Ahorro de energía EEE",
                            "status": "warning",
                            "value": eee_val or "Desconocido",
                            "detail": f"Propiedad '{eee_name}' detectada con valor '{eee_val}'.",
                        }
                    )

        return checks

    @classmethod
    def diagnose_local_pc(cls) -> Dict[str, Any]:
        """
        Ejecuta un diagnóstico completo (solo lectura) en el equipo local:
        - Permisos de la sesión actual (usuario estándar vs Administrador)
        - Fast Startup (Registro)
        - Adaptadores de red físicos (Wake on Magic Packet, Power Management, EEE y Wi-Fi)
        - Checklist obligatorio de BIOS/UEFI (ErP Ready / PME)
        """
        is_admin = _is_current_user_admin()
        checks: List[Dict[str, Any]] = [cls.check_fast_startup()]
        adapters, err = cls.inspect_local_adapters()
        if err:
            checks.append(
                {
                    "id": "adapters_error",
                    "title": "Adaptadores de red físicos",
                    "status": "warning",
                    "value": "Aviso",
                    "detail": err,
                }
            )
        else:
            checks.extend(cls.evaluate_adapter_checks(adapters, is_admin=is_admin))

        checks.append(
            {
                "id": "bios_erp",
                "title": "BIOS / UEFI — ErP Ready y Wake on PCI-E (Revisión manual)",
                "status": "info",
                "value": "Verificar en BIOS",
                "detail": (
                    "Windows no puede cambiar la BIOS. En el PC destino entra en BIOS/UEFI y verifica: "
                    "1) ErP Ready / Deep Sleep / S5 Power Saving = DISABLED  |  "
                    "2) Power On By PCI-E / PME / Wake on LAN = ENABLED  |  "
                    "3) El LED del puerto Ethernet (RJ-45) debe quedar encendido tras apagar."
                ),
            }
        )

        error_count = sum(1 for c in checks if c["status"] == "error")
        warn_count = sum(1 for c in checks if c["status"] == "warning")
        ok_count = sum(1 for c in checks if c["status"] == "ok")

        if error_count > 0:
            summary = f"Se detectaron {error_count} bloqueo(s) crítico(s) para Wake-on-LAN en este equipo."
            overall = "error"
        elif warn_count > 0:
            summary = f"Sin bloqueos críticos, pero hay {warn_count} aviso(s) por verificar."
            overall = "warning"
        else:
            summary = "Configuración de Windows correcta. Recuerda verificar ErP Ready en BIOS."
            overall = "ok"

        return {
            "overall": overall,
            "summary": summary,
            "is_admin": is_admin,
            "counts": {"ok": ok_count, "warning": warn_count, "error": error_count},
            "checks": checks,
            "adapters": adapters,
        }

    @staticmethod
    def generate_target_setup_script() -> str:
        return _script_gen.generate_target_setup_script()

    @staticmethod
    def generate_bat_launcher(ps1_filename: str) -> str:
        return _script_gen.generate_bat_launcher(ps1_filename)

    @classmethod
    def export_target_setup_script(cls, destination_path: Path, create_bat_launcher: bool = True) -> Tuple[bool, str]:
        return _script_gen.export_target_setup_script(destination_path, create_bat_launcher=create_bat_launcher)

    @staticmethod
    def check_remote_wol_health(machine: Dict[str, Any], timeout: float = 5.0) -> Dict[str, Any]:
        return _remote_health.check_remote_wol_health(machine, timeout=timeout, resolve_ps=_resolve_powershell_exe)

    @staticmethod
    def _parse_win_health_output(out: str) -> Dict[str, Any]:
        return _remote_health.parse_win_health_output(out)
