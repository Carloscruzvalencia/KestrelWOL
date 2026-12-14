"""
Servicio Sniffer / Capturador de Magic Packets WoL (services/wol_sniffer_service.py)
KestrelWOL - Aplicación de Escritorio Windows (Offline-First)

Escucha pasivamente datagramas UDP en los puertos 7 y 9 para comprobar en tiempo real
si los Magic Packets (102 bytes: 6x 0xFF + 16x MAC) llegan realmente a la red local.
"""

from datetime import datetime
import socket
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple


class WolSnifferService:
    """
    Capturador local de Magic Packets Wake-on-LAN en puertos UDP 7 y 9.
    Permite aislar en segundos si un fallo WoL está en el router/switch o en el PC destino.
    """

    DEFAULT_PORTS: Tuple[int, ...] = (9, 7)

    def __init__(self) -> None:
        self._stop_event = threading.Event()
        self._threads: List[threading.Thread] = []
        self._sockets: List[socket.socket] = []
        self._lock = threading.Lock()
        self._running = False

    @property
    def is_running(self) -> bool:
        return self._running

    @staticmethod
    def parse_magic_packet(payload: bytes) -> Optional[str]:
        """
        Valida un payload UDP y extrae la MAC destino si contiene un Magic Packet válido
        (secuencia de sincronización 6x 0xFF seguida de 16 repeticiones idénticas de 6 bytes).
        """
        if not payload or len(payload) < 102:
            return None
        sync_idx = payload.find(b"\xff" * 6)
        if sync_idx == -1 or sync_idx + 102 > len(payload):
            return None
        mac_block = payload[sync_idx + 6 : sync_idx + 12]
        if len(mac_block) != 6:
            return None
        if payload[sync_idx + 6 : sync_idx + 102] != mac_block * 16:
            return None
        return ":".join(f"{b:02X}" for b in mac_block)

    def start(
        self,
        ports: Tuple[int, ...] = DEFAULT_PORTS,
        bind_ip: str = "0.0.0.0",
        on_packet: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_status: Optional[Callable[[str], None]] = None,
    ) -> Tuple[bool, str]:
        """Inicia la escucha UDP en los puertos solicitados en hilos daemon."""
        with self._lock:
            if self._running:
                return True, "Sniffer ya está activo."

            self._stop_event.clear()
            self._sockets.clear()
            self._threads.clear()
            bound_ports: List[int] = []
            bind_errors: List[str] = []

            for port in ports:
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                try:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    try:
                        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                    except OSError:
                        pass
                    sock.bind((bind_ip, int(port)))
                    sock.settimeout(0.4)
                    self._sockets.append(sock)
                    bound_ports.append(int(port))
                except OSError as exc:
                    try:
                        sock.close()
                    except Exception:
                        pass
                    bind_errors.append(f"UDP {port}: {exc}")

            if not bound_ports:
                msg = (
                    "No se pudo abrir ningún puerto UDP (" + "; ".join(bind_errors) + "). "
                    "Comprueba si otro programa ocupa los puertos 7/9 o el Firewall de Windows."
                )
                if on_status:
                    on_status(msg)
                return False, msg

            self._running = True
            for sock, port in zip(self._sockets, bound_ports):
                t = threading.Thread(
                    target=self._listen_loop,
                    args=(sock, port, on_packet),
                    daemon=True,
                )
                self._threads.append(t)
                t.start()

            ports_str = ", ".join(str(p) for p in bound_ports)
            status_msg = f"Escuchando Magic Packets en UDP {ports_str} ({bind_ip})."
            if bind_errors:
                status_msg += f" Aviso: {'; '.join(bind_errors)}"
            if on_status:
                on_status(status_msg)
            return True, status_msg

    def _listen_loop(
        self,
        sock: socket.socket,
        port: int,
        on_packet: Optional[Callable[[Dict[str, Any]], None]],
    ) -> None:
        while not self._stop_event.is_set():
            try:
                data, addr = sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break

            target_mac = self.parse_magic_packet(data)
            event = {
                "timestamp": datetime.now().strftime("%H:%M:%S"),
                "port": port,
                "source_ip": addr[0],
                "source_port": addr[1],
                "target_mac": target_mac or "NO-WOL",
                "is_valid_wol": target_mac is not None,
                "length": len(data),
            }
            if on_packet:
                try:
                    on_packet(event)
                except Exception:
                    pass

    def stop(self) -> None:
        """Detiene limpiamente todos los sockets e hilos de escucha."""
        with self._lock:
            self._stop_event.set()
            for sock in self._sockets:
                try:
                    sock.close()
                except Exception:
                    pass
            self._sockets.clear()
            threads = list(self._threads)
            self._threads.clear()
            self._running = False

        for t in threads:
            if t.is_alive():
                t.join(timeout=0.8)
