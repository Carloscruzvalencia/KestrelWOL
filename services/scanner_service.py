"""
Servicio de Escaneo y Descubrimiento de Red Local (services/scanner_service.py)
KestrelWOL - Arquitectura Offline-First

Gestiona:
- Barrido ARP activo en subredes locales (SendARP + tabla ARP del kernel) para
  descubrir equipos aunque no haya habido comunicación reciente o la caché ARP haya expirado.
- Identificación instantánea y 100% offline del fabricante mediante prefijos MAC (IEEE OUI).
- Resolución paralela y no bloqueante de nombres de host locales.
"""

from concurrent.futures import ThreadPoolExecutor, wait as wait_futures
import socket
import threading
from typing import Callable, Dict, List, Optional

from services.oui_service import OuiService
from services.storage_service import StorageService
from services.system_service import SystemService


class ScannerService:
    DNS_RESOLVE_TIMEOUT_SECONDS = 3.0

    def __init__(self, storage_service: Optional[StorageService] = None):
        self.storage = storage_service or StorageService()
        self._stop_event = threading.Event()

    def stop(self) -> None:
        """Señaliza parada inmediata para evitar callbacks sobre la UI cerrada."""
        self._stop_event.set()

    def scan_arp_async(
        self,
        on_complete: Callable[[List[Dict[str, str]]], None],
        on_error: Optional[Callable[[str], None]] = None
    ) -> None:
        """
        Escanea activamente la subred local en segundo plano sin congelar la ventana.
        Devuelve la lista de equipos con su IP, MAC, fabricante (OUI) y nombre de host.
        """
        self._stop_event.clear()

        def worker():
            try:
                if self._stop_event.is_set():
                    return
                ignored_ips = self.storage.load_ignored_ips()
                devices = SystemService.active_arp_scan(ignored_ips=ignored_ips)
                if self._stop_event.is_set():
                    return

                # Enriquecimiento instantáneo 100% offline con diccionario IEEE OUI
                for dev in devices:
                    dev["vendor"] = OuiService.lookup(dev.get("mac"))

                def resolve_name(dev: Dict[str, str]):
                    if self._stop_event.is_set():
                        return
                    ip = dev.get("ip")
                    if ip:
                        try:
                            host_name = socket.gethostbyaddr(ip)[0]
                            if host_name:
                                dev["host"] = host_name
                        except Exception:
                            dev["host"] = "Dispositivo de red"

                # Resolver nombres en paralelo con límite estricto (evita bloqueos NetBIOS/DNS)
                if devices and not self._stop_event.is_set():
                    executor = ThreadPoolExecutor(max_workers=16)
                    try:
                        futures = [executor.submit(resolve_name, d) for d in devices]
                        wait_futures(futures, timeout=self.DNS_RESOLVE_TIMEOUT_SECONDS)
                    finally:
                        executor.shutdown(wait=False, cancel_futures=True)

                if not self._stop_event.is_set():
                    on_complete(devices)
            except Exception as e:
                if on_error and not self._stop_event.is_set():
                    on_error(str(e))

        threading.Thread(target=worker, daemon=True).start()
