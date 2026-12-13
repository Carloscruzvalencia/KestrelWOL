"""
Servicio de Wake On LAN y Seguridad Eléctrica (services/wol_service.py)
Cumplimiento: REBT / UNE-EN 62040 (Staggered Wake)
"""

import ipaddress
import re
import socket
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.config import STAGGERED_WAKE_DELAY_SECONDS
from services.audit_service import AuditService
from services.system_service import SystemService

IP_REGEX = re.compile(
    r"^(?:(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\.){3}(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)$"
)
MAC_REGEX = re.compile(
    r"^([0-9a-fA-F]{2}[:-]){5}([0-9a-fA-F]{2})$|^[0-9a-fA-F]{12}$"
)


class WolService:
    """
    Servicio de red de bajo nivel para emisión de paquetes mágicos WOL.
    Garantiza:
    - Sanitización regex estricta antes de abrir sockets.
    - Despacho escalonado desacoplado multihilo anti-inrush.
    """

    def __init__(
        self,
        audit_service: Optional[AuditService] = None,
        default_interface_ip: Optional[str] = None,
    ):
        self.audit = audit_service or AuditService()
        self.default_interface_ip: Optional[str] = self._normalize_interface(default_interface_ip)

    @staticmethod
    def _normalize_interface(interface_ip: Optional[str]) -> Optional[str]:
        if not interface_ip or not isinstance(interface_ip, str):
            return None
        clean = interface_ip.strip()
        if not clean or clean.lower() == "auto" or clean == "0.0.0.0":
            return None
        return clean

    def set_default_interface(self, interface_ip: Optional[str]) -> None:
        """Actualiza la interfaz IPv4 local por defecto para enlazar sockets UDP."""
        self.default_interface_ip = self._normalize_interface(interface_ip)

    def _resolve_bind_ip(
        self,
        target_ip: Optional[str],
        explicit_interface_ip: Optional[str],
        local_nets: List[Dict[str, Any]],
    ) -> Tuple[Optional[str], bool]:
        """
        Determina la IP local de salida (`sock.bind((bind_ip, 0))`) y si es fijada por el usuario:
        1. Si hay interfaz explícita o predeterminada, devuelve (ip, True).
        2. En modo automático, selecciona la NIC física local cuya subred contenga `target_ip`
           (o la primera NIC física operativa disponible) evitando adaptadores virtuales (Docker/WSL/VPN).
        """
        chosen = self._normalize_interface(explicit_interface_ip) or self.default_interface_ip
        if chosen:
            return chosen, True

        if not local_nets:
            return None, False

        if target_ip:
            try:
                addr = ipaddress.IPv4Address(target_ip.strip())
                matching = []
                for nic in local_nets:
                    try:
                        net = ipaddress.IPv4Network(nic["network"], strict=False)
                        if addr in net and nic.get("ip"):
                            matching.append(nic)
                    except Exception:
                        continue
                if matching:
                    matching.sort(key=lambda n: bool(n.get("is_virtual")))
                    return str(matching[0]["ip"]), False
            except Exception:
                pass

        # Sin coincidencia directa de subred: priorizar la interfaz física activa sobre virtuales
        physical = [n for n in local_nets if n.get("ip") and not n.get("is_virtual")]
        if physical:
            return str(physical[0]["ip"]), False
        return None, False

    @staticmethod
    def validate_ip(ip: str) -> bool:
        """Sanitización estricta por regex de dirección IPv4."""
        if not ip or not isinstance(ip, str):
            return False
        return bool(IP_REGEX.match(ip.strip()))

    @staticmethod
    def validate_mac(mac: str) -> bool:
        """Sanitización estricta por regex de dirección MAC física."""
        if not mac or not isinstance(mac, str):
            return False
        return bool(MAC_REGEX.match(mac.strip()))

    @staticmethod
    def validate_subnet_mask(mask: Optional[str]) -> bool:
        """Valida una máscara de subred IPv4 ('255.255.254.0') o prefijo CIDR ('/23' o '23')."""
        if not mask or not str(mask).strip():
            return True
        clean = str(mask).strip().lstrip("/")
        try:
            ipaddress.IPv4Network(f"0.0.0.0/{clean}", strict=False)
            return True
        except Exception:
            return False

    @staticmethod
    def create_magic_packet(mac_address: str) -> bytes:
        """Construye los 102 bytes del payload Magic Packet (6x0xFF + 16xMAC)."""
        clean_mac = re.sub(r"[^0-9a-fA-F]", "", mac_address)
        if len(clean_mac) != 12:
            raise ValueError(f"MAC inválida para Magic Packet: {mac_address}")
        mac_bytes = bytes.fromhex(clean_mac)
        return b"\xff" * 6 + mac_bytes * 16

    def send_packet(
        self,
        mac: str,
        ip: Optional[str] = None,
        host_name: str = "N/A",
        subnet_mask: Optional[str] = None,
        interface_ip: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """
        Emite un Magic Packet UDP robusto usando broadcast dirigido calculado
        dinámicamente por subred/VLAN y enlazando explícitamente la interfaz local (NIC)
        para evitar que Docker/Hyper-V/WSL/VPN secuestren la salida UDP.
        Retorna (éxito, mensaje).
        """
        if not self.validate_mac(mac):
            self.audit.log(
                "WOL_VALIDATION_ERROR",
                target_name=host_name,
                ip=ip or "N/A",
                mac=mac,
                status="ERROR",
                details="MAC rechazada por regex de sanitización"
            )
            return False, "Dirección MAC con formato no válido."

        if ip and not self.validate_ip(ip):
            self.audit.log(
                "WOL_VALIDATION_ERROR",
                target_name=host_name,
                ip=ip,
                mac=mac,
                status="ERROR",
                details="IP rechazada por regex de sanitización"
            )
            return False, "Dirección IP con formato no válido."

        raw_iface = interface_ip if interface_ip is not None else self.default_interface_ip
        if raw_iface and str(raw_iface).strip().lower() != "auto" and not self.validate_ip(str(raw_iface)):
            self.audit.log(
                "WOL_VALIDATION_ERROR",
                target_name=host_name,
                ip=ip or "N/A",
                mac=mac,
                status="ERROR",
                details=f"IP de interfaz de red inválida: {raw_iface}"
            )
            return False, "Interfaz de red (IP local) con formato no válido."

        if subnet_mask and not self.validate_subnet_mask(subnet_mask):
            self.audit.log(
                "WOL_VALIDATION_ERROR",
                target_name=host_name,
                ip=ip or "N/A",
                mac=mac,
                status="ERROR",
                details=f"Máscara de subred inválida: {subnet_mask}"
            )
            return False, "Máscara de subred o prefijo CIDR no válido."

        try:
            packet = self.create_magic_packet(mac)
        except Exception as e:
            return False, f"Error al generar paquete mágico: {e}"

        local_nets = SystemService.get_local_ipv4_networks()
        bind_ip, is_pinned = self._resolve_bind_ip(ip, interface_ip, local_nets)

        if bind_ip and not ip:
            matched = [n.get("broadcast") for n in local_nets if n.get("ip") == bind_ip and n.get("broadcast")]
            directed_broadcasts = matched or SystemService.resolve_subnet_broadcasts(ip=ip, subnet_mask=subnet_mask)
        else:
            directed_broadcasts = SystemService.resolve_subnet_broadcasts(
                ip=ip,
                subnet_mask=subnet_mask
            )

        targets = list(directed_broadcasts)
        if ip:
            targets.append(ip.strip())
        targets.append("255.255.255.255")

        # Preservar orden eliminando duplicados
        unique_targets = list(dict.fromkeys(targets))

        ports = [9, 7]
        success_count = 0

        for target in unique_targets:
            for port in ports:
                sock = None
                try:
                    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                    sock.settimeout(1.0)
                    if bind_ip:
                        try:
                            sock.bind((bind_ip, 0))
                        except OSError:
                            if is_pinned:
                                raise
                    sock.sendto(packet, (target, port))
                    success_count += 1
                except Exception:
                    pass
                finally:
                    if sock:
                        try:
                            sock.close()
                        except Exception:
                            pass

        if success_count > 0:
            self.audit.log(
                "WAKE_ROBUST",
                target_name=host_name,
                ip=ip or "N/A",
                mac=mac,
                status="SUCCESS",
                details=f"Emitido datagrama UDP ({success_count} sockets; nic={bind_ip or 'OS-default'}; broadcasts={directed_broadcasts})"
            )
            return True, f"Paquete enviado exitosamente a {host_name} ({mac})."
        else:
            self.audit.log(
                "WAKE_ROBUST",
                target_name=host_name,
                ip=ip or "N/A",
                mac=mac,
                status="FAILURE",
                details=f"No se pudo emitir en ninguno de los sockets UDP (nic={bind_ip or 'OS-default'})"
            )
            return False, "Fallo al emitir sockets UDP en la red local."

    def wake_single(self, machine: Dict[str, Any]) -> Tuple[bool, str]:
        """
        Intenta encender un equipo individual enviando los paquetes Magic Packet.
        """
        return self.send_packet(
            mac=machine.get("mac", ""),
            ip=machine.get("ip"),
            host_name=machine.get("name", "N/A"),
            subnet_mask=machine.get("subnet_mask"),
            interface_ip=machine.get("interface_ip"),
        )

    def wake_staggered_async(
        self,
        targets: List[Dict[str, Any]],
        on_progress: Optional[Callable[[int, int, Dict[str, Any]], None]] = None,
        on_complete: Optional[Callable[[int, int], None]] = None
    ) -> None:
        """
        Ejecuta un encendido escalonado en un hilo desacoplado en segundo plano.
        Aplica un retardo obligatorio de 250 ms entre paquetes UDP (REBT / UNE-EN 62040).
        """
        def worker():
            total = len(targets)
            sent = 0

            self.audit.log(
                "MASS_WAKE_START",
                status="IN_PROGRESS",
                details=f"Iniciando encendido escalonado de {total} puestos"
            )

            for idx, m in enumerate(targets):
                self.send_packet(
                    mac=m.get("mac", ""),
                    ip=m.get("ip"),
                    host_name=m.get("name", "N/A"),
                    subnet_mask=m.get("subnet_mask"),
                    interface_ip=m.get("interface_ip"),
                )
                sent += 1
                if on_progress:
                    on_progress(sent, total, m)

                if idx < total - 1:
                    time.sleep(STAGGERED_WAKE_DELAY_SECONDS)

            self.audit.log(
                "MASS_WAKE_COMPLETED",
                status="SUCCESS",
                details=f"Finalizado encendido escalonado de {sent}/{total} puestos"
            )

            if on_complete:
                on_complete(sent, total)

        threading.Thread(target=worker, daemon=True).start()

    def wake_all_sync(
        self,
        targets: List[Dict[str, Any]],
        staggered_delay: float = STAGGERED_WAKE_DELAY_SECONDS
    ) -> int:
        """
        Ejecuta un encendido escalonado de forma síncrona (ideal para scripts CLI o automatizaciones).
        Aplica retardo anti-inrush entre envíos.
        Retorna la cantidad de paquetes enviados.
        """
        sent = 0
        total = len(targets)

        for idx, m in enumerate(targets):
            self.send_packet(
                mac=m.get("mac", ""),
                ip=m.get("ip"),
                host_name=m.get("name", "N/A"),
                subnet_mask=m.get("subnet_mask"),
                interface_ip=m.get("interface_ip"),
            )
            sent += 1
            if idx < total - 1 and staggered_delay > 0:
                time.sleep(staggered_delay)

        return sent
