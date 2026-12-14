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
from services import wake_dependency_graph as _dep_graph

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
        self._stop_event = threading.Event()

    def stop(self) -> None:
        """Cancela inmediatamente esperas de dependencia o envíos escalonados pendientes."""
        self._stop_event.set()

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
    def validate_broadcast_target(target: Optional[str]) -> bool:
        """Valida una IP de broadcast remoto (ej. 192.168.2.255) o un host DDNS/público."""
        if not target or not str(target).strip():
            return True
        clean = str(target).strip()
        if IP_REGEX.match(clean):
            return True
        return bool(re.match(r"^(?=.{1,253}$)(?!-)[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+$", clean))

    @staticmethod
    def resolve_broadcast_target(target: Optional[str]) -> Optional[str]:
        """Devuelve la IPv4 directamente o resuelve un dominio DDNS a IPv4."""
        if not target or not str(target).strip():
            return None
        clean = str(target).strip()
        if IP_REGEX.match(clean):
            return clean
        try:
            infos = socket.getaddrinfo(clean, None, socket.AF_INET, socket.SOCK_DGRAM)
            if infos:
                return str(infos[0][4][0])
        except Exception:
            return None
        return None

    @staticmethod
    def detect_dependency_cycle(machines: List[Dict[str, Any]]) -> Optional[List[str]]:
        return _dep_graph.detect_dependency_cycle(machines)

    @staticmethod
    def cascade_rename_dependency(machines: List[Dict[str, Any]], old_name: str, new_name: str) -> int:
        return _dep_graph.cascade_rename_dependency(machines, old_name, new_name)

    @staticmethod
    def sort_targets_by_dependency(targets: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        return _dep_graph.sort_targets_by_dependency(targets)

    @staticmethod
    def wait_for_dependency(
        dep_machine: Dict[str, Any],
        port: int = 445,
        timeout_seconds: float = 90.0,
        poll_seconds: float = 1.5,
        stop_event: Optional[threading.Event] = None,
    ) -> bool:
        return _dep_graph.wait_for_dependency(
            dep_machine,
            port=port,
            timeout_seconds=timeout_seconds,
            poll_seconds=poll_seconds,
            stop_event=stop_event,
        )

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
        broadcast_target: Optional[str] = None,
        wol_port: Optional[int] = None,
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

        if broadcast_target and not self.validate_broadcast_target(broadcast_target):
            self.audit.log(
                "WOL_VALIDATION_ERROR",
                target_name=host_name,
                ip=ip or "N/A",
                mac=mac,
                status="ERROR",
                details=f"Destino de broadcast/DDNS inválido: {broadcast_target}"
            )
            return False, "Destino de broadcast remoto / DDNS no válido."

        resolved_remote_target: Optional[str] = None
        if broadcast_target and str(broadcast_target).strip():
            resolved_remote_target = self.resolve_broadcast_target(broadcast_target)
            if not resolved_remote_target:
                self.audit.log(
                    "WOL_VALIDATION_ERROR",
                    target_name=host_name,
                    ip=ip or "N/A",
                    mac=mac,
                    status="ERROR",
                    details=f"No se pudo resolver el dominio DDNS/remoto: {broadcast_target}"
                )
                return False, f"No se pudo resolver '{broadcast_target}' a una dirección IPv4."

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

        targets = []
        if resolved_remote_target:
            targets.append(resolved_remote_target)
        targets.extend(directed_broadcasts)
        if ip:
            targets.append(ip.strip())
        targets.append("255.255.255.255")

        # Preservar orden eliminando duplicados
        unique_targets = list(dict.fromkeys(targets))

        if wol_port and isinstance(wol_port, int) and 1 <= wol_port <= 65535:
            ports = [wol_port]
        else:
            ports = [9, 7]
        success_count = 0

        for target in unique_targets:
            for port in ports:
                sock = None
                try:
                    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                    sock.settimeout(1.0)
                    # Para destinos VPN/remotos no forzamos bind LAN salvo interfaz fijada explícitamente
                    should_bind = bool(bind_ip) and (is_pinned or target != resolved_remote_target)
                    if should_bind:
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
            remote_info = f"; remote={broadcast_target}->{resolved_remote_target}" if resolved_remote_target else ""
            self.audit.log(
                "WAKE_ROBUST",
                target_name=host_name,
                ip=ip or "N/A",
                mac=mac,
                status="SUCCESS",
                details=f"Emitido datagrama UDP ({success_count} sockets; nic={bind_ip or 'OS-default'}; broadcasts={directed_broadcasts}{remote_info})"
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
            broadcast_target=machine.get("broadcast_target"),
            wol_port=machine.get("wol_port"),
        )

    def _find_dependency_machine(
        self,
        machine: Dict[str, Any],
        pool: List[Dict[str, Any]],
    ) -> Optional[Dict[str, Any]]:
        return _dep_graph.find_dependency_machine(machine, pool)

    def _wait_if_needed(
        self,
        machine: Dict[str, Any],
        pool: List[Dict[str, Any]],
        ready_keys: set,
        stop_event: Optional[threading.Event] = None,
    ) -> None:
        dep = self._find_dependency_machine(machine, pool)
        if not dep:
            return
        dep_port = int(machine.get("depends_port") if machine.get("depends_port") is not None else 445)
        dep_timeout = float(machine.get("depends_timeout") if machine.get("depends_timeout") is not None else 90.0)
        cache_key = (dep.get("ip") or dep.get("name"), dep_port)
        if cache_key in ready_keys:
            return

        self.audit.log(
            "WAKE_DEPENDENCY_WAIT",
            target_name=machine.get("name", "N/A"),
            ip=dep.get("ip") or "N/A",
            mac=dep.get("mac") or "N/A",
            status="IN_PROGRESS",
            details=f"Esperando a '{dep.get('name')}' en puerto TCP {dep_port} (máx. {int(dep_timeout)}s)",
        )
        ok = self.wait_for_dependency(dep, port=dep_port, timeout_seconds=dep_timeout, stop_event=stop_event)
        if ok:
            ready_keys.add(cache_key)
            self.audit.log(
                "WAKE_DEPENDENCY_READY",
                target_name=machine.get("name", "N/A"),
                ip=dep.get("ip") or "N/A",
                mac=dep.get("mac") or "N/A",
                status="SUCCESS",
                details=f"Dependencia '{dep.get('name')}' lista en puerto {dep_port}",
            )
        else:
            self.audit.log(
                "WAKE_DEPENDENCY_TIMEOUT",
                target_name=machine.get("name", "N/A"),
                ip=dep.get("ip") or "N/A",
                mac=dep.get("mac") or "N/A",
                status="WARNING",
                details=f"Tiempo agotado ({int(dep_timeout)}s) esperando a '{dep.get('name')}' puerto {dep_port}; continuando arranque",
            )

    def wake_staggered_async(
        self,
        targets: List[Dict[str, Any]],
        on_progress: Optional[Callable[[int, int, Dict[str, Any]], None]] = None,
        on_complete: Optional[Callable[[int, int], None]] = None,
        all_machines: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        """
        Ejecuta un encendido escalonado en un hilo desacoplado en segundo plano.
        Respeta dependencias de arranque (`depends_on` + `depends_port`) y retardo 250 ms anti-inrush.
        """
        def worker():
            ordered = self.sort_targets_by_dependency(targets)
            pool = list(all_machines) if all_machines else ordered
            ready_keys: set = set()
            total = len(ordered)
            sent = 0

            self.audit.log(
                "MASS_WAKE_START",
                status="IN_PROGRESS",
                details=f"Iniciando encendido escalonado de {total} puestos"
            )

            for idx, m in enumerate(ordered):
                if self._stop_event.is_set():
                    break
                self._wait_if_needed(m, pool, ready_keys, stop_event=self._stop_event)
                if self._stop_event.is_set():
                    break
                self.wake_single(m)
                sent += 1
                if on_progress:
                    on_progress(sent, total, m)

                if idx < total - 1:
                    if self._stop_event.wait(timeout=STAGGERED_WAKE_DELAY_SECONDS):
                        break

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
        staggered_delay: float = STAGGERED_WAKE_DELAY_SECONDS,
        all_machines: Optional[List[Dict[str, Any]]] = None,
    ) -> int:
        """
        Ejecuta un encendido escalonado de forma síncrona respetando dependencias de arranque
        y retardo anti-inrush entre envíos.
        """
        ordered = self.sort_targets_by_dependency(targets)
        pool = list(all_machines) if all_machines else ordered
        ready_keys: set = set()
        sent = 0
        total = len(ordered)

        for idx, m in enumerate(ordered):
            self._wait_if_needed(m, pool, ready_keys)
            self.wake_single(m)
            sent += 1
            if idx < total - 1 and staggered_delay > 0:
                time.sleep(staggered_delay)

        return sent
