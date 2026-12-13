"""
Servicio del Sistema Operativo y Red Local (services/system_service.py)
KestrelWOL - Arquitectura Offline-First

Gestiona:
- Instancia única de la aplicación mediante socket local.
- Detección de privilegios de Administrador.
- Inspección pasiva y ultraligera de la tabla ARP (0% consumo de CPU).
- Verificación de estado online/offline sin falsos positivos ni procesos pesados.
"""

from concurrent.futures import ThreadPoolExecutor
import ipaddress
import os
from pathlib import Path
import platform
import re
import socket
import struct
import subprocess
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.config import (
    APP_TITLE,
    DATA_DIR,
    SINGLE_INSTANCE_HOST,
    SINGLE_INSTANCE_MUTEX_NAME,
    SINGLE_INSTANCE_PORT,
    SINGLE_INSTANCE_PORT_FILE,
    SINGLE_INSTANCE_RESTORE_MSG,
)

IPV4_SAFE_REGEX = re.compile(
    r"^(?:(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\.){3}(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)$"
)

VIRTUAL_NIC_KEYWORDS = (
    "vethernet",
    "hyper-v",
    "docker",
    "wsl",
    "vmware",
    "vmnet",
    "virtualbox",
    "vbox",
    "tailscale",
    "wireguard",
    "zerotier",
    "openvpn",
    "tap-",
    "wintun",
    "npcap",
    "loopback",
    "pseudo",
    "virtual",
    "radmin",
    "hamachi",
    "vpn",
)


class SingleInstanceGuard:
    """Mantiene vivo el Mutex nativo de Windows y el socket opcional de foco hasta el cierre."""

    def __init__(
        self,
        mutex_handle: Optional[int] = None,
        lock_socket: Optional[socket.socket] = None,
        port_file: Optional[Path] = None,
        posix_lock_file: Optional[Any] = None,
    ):
        self._mutex_handle = mutex_handle
        self._lock_socket = lock_socket
        self._port_file = port_file
        self._posix_lock_file = posix_lock_file
        self._closed = False

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True

        if self._lock_socket:
            try:
                self._lock_socket.close()
            except Exception:
                pass
            self._lock_socket = None

        if self._port_file:
            try:
                if self._port_file.exists():
                    self._port_file.unlink()
            except Exception:
                pass

        if self._mutex_handle:
            try:
                import ctypes
                ctypes.windll.kernel32.CloseHandle(self._mutex_handle)
            except Exception:
                pass
            self._mutex_handle = None

        if self._posix_lock_file:
            try:
                self._posix_lock_file.close()
            except Exception:
                pass
            self._posix_lock_file = None


class SystemService:
    # Caché compartida de la tabla ARP para evitar llamadas repetidas al sistema
    _arp_cache: Dict[str, str] = {}
    _arp_cache_time: float = 0.0
    _arp_lock = threading.Lock()
    ARP_CACHE_TTL_SECONDS = 6.0

    @staticmethod
    def is_admin() -> bool:
        """Comprueba si la app se ejecuta con permisos de Administrador."""
        try:
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False

    @staticmethod
    def secure_file_permissions(filepath: Path) -> None:
        """
        Aplica permisos NTFS restringidos en Windows (icacls) para que solo el
        usuario actual y Administradores tengan acceso de lectura/escritura (CWE-732).
        """
        if platform.system().lower() != "windows" or not filepath.exists():
            return
        try:
            username = os.environ.get("USERNAME", "")
            if not username:
                return
            # Elimina permisos heredados e impone acceso exclusivo al usuario y Administradores
            subprocess.run(
                [
                    "icacls", str(filepath),
                    "/inheritance:r",
                    "/grant:r", f"{username}:(F)",
                    "/grant:r", "*S-1-5-32-544:(F)"
                ],
                capture_output=True,
                creationflags=0x08000000,
                timeout=3.0
            )
        except Exception:
            pass

    @staticmethod
    def _signal_existing_instance() -> None:
        """Envía señal de restauración a una instancia existente sin depender de un puerto fijo."""
        candidate_ports: List[int] = []
        try:
            if SINGLE_INSTANCE_PORT_FILE.exists():
                raw = SINGLE_INSTANCE_PORT_FILE.read_text(encoding="utf-8").strip()
                if raw.isdigit():
                    candidate_ports.append(int(raw))
        except Exception:
            pass
        if SINGLE_INSTANCE_PORT not in candidate_ports:
            candidate_ports.append(SINGLE_INSTANCE_PORT)

        for port in candidate_ports:
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                    s.settimeout(1.0)
                    s.connect((SINGLE_INSTANCE_HOST, port))
                    s.sendall(SINGLE_INSTANCE_RESTORE_MSG)
                return
            except Exception:
                continue

        # Fallback nativo Windows si el firewall bloquea loopback
        if platform.system().lower() == "windows":
            try:
                import ctypes
                hwnd = ctypes.windll.user32.FindWindowW(None, APP_TITLE)
                if hwnd:
                    ctypes.windll.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                    ctypes.windll.user32.SetForegroundWindow(hwnd)
            except Exception:
                pass

    @staticmethod
    def setup_single_instance(
        on_restore_callback: Optional[Callable[[], None]] = None
    ) -> Tuple[bool, Optional[SingleInstanceGuard]]:
        """
        Garantiza instancia única usando Mutex nativo de Windows (`CreateMutexW`)
        como bloqueo primario (inmune a colisiones de puerto o firewall).
        El socket loopback se usa únicamente en segundo plano para traer la ventana al frente.
        """
        is_windows = platform.system().lower() == "windows"
        mutex_handle: Optional[int] = None
        posix_lock_file: Optional[Any] = None

        if is_windows:
            try:
                import ctypes
                import ctypes.wintypes as wt

                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel32.CreateMutexW.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
                kernel32.CreateMutexW.restype = wt.HANDLE

                handle = kernel32.CreateMutexW(None, False, SINGLE_INSTANCE_MUTEX_NAME)
                last_err = ctypes.get_last_error()
                ERROR_ALREADY_EXISTS = 183

                if handle and last_err == ERROR_ALREADY_EXISTS:
                    try:
                        ctypes.windll.kernel32.CloseHandle(handle)
                    except Exception:
                        pass
                    SystemService._signal_existing_instance()
                    return False, None
                if handle:
                    mutex_handle = handle
            except Exception:
                mutex_handle = None
        else:
            try:
                import fcntl
                DATA_DIR.mkdir(parents=True, exist_ok=True)
                lock_path = DATA_DIR / "kestrelwol.lock"
                fh = open(lock_path, "w", encoding="utf-8")
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    posix_lock_file = fh
                except BlockingIOError:
                    fh.close()
                    SystemService._signal_existing_instance()
                    return False, None
            except Exception:
                pass

        # Canal IPC opcional en puerto efímero loopback (sin puerto fijo bloqueante)
        lock_socket: Optional[socket.socket] = None
        port_file_used: Optional[Path] = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.bind((SINGLE_INSTANCE_HOST, 0))
            sock.listen(5)
            ephemeral_port = int(sock.getsockname()[1])
            lock_socket = sock
            try:
                DATA_DIR.mkdir(parents=True, exist_ok=True)
                SINGLE_INSTANCE_PORT_FILE.write_text(str(ephemeral_port), encoding="utf-8")
                port_file_used = SINGLE_INSTANCE_PORT_FILE
            except Exception:
                pass
        except OSError:
            lock_socket = None

        if lock_socket and on_restore_callback:
            def listener():
                while True:
                    try:
                        conn, addr = lock_socket.accept()
                        if addr[0] not in ("127.0.0.1", "localhost"):
                            conn.close()
                            continue
                        data = conn.recv(16)
                        conn.close()
                        if SINGLE_INSTANCE_RESTORE_MSG in data:
                            on_restore_callback()
                    except Exception:
                        break

            threading.Thread(target=listener, daemon=True).start()

        guard = SingleInstanceGuard(
            mutex_handle=mutex_handle,
            lock_socket=lock_socket,
            port_file=port_file_used,
            posix_lock_file=posix_lock_file,
        )
        return True, guard

    @classmethod
    def get_arp_table(cls, force_refresh: bool = False) -> Dict[str, str]:
        """
        Obtiene un mapa {ip: mac} de la tabla ARP del sistema con caché de 6 segundos
        y timeout estricto de 3 segundos para no bloquear hilos en redes congestionadas.
        """
        with cls._arp_lock:
            now = time.time()
            if not force_refresh and (now - cls._arp_cache_time) < cls.ARP_CACHE_TTL_SECONDS:
                return dict(cls._arp_cache)

            table: Dict[str, str] = {}
            try:
                flags = 0x08000000 if platform.system().lower() == "windows" else 0
                res = subprocess.run(
                    ["arp", "-a"],
                    capture_output=True,
                    text=True,
                    creationflags=flags,
                    timeout=3.0,
                )
                output = res.stdout or ""
                for line in output.splitlines():
                    parts = line.split()
                    if len(parts) >= 2 and "." in parts[0] and ("-" in parts[1] or ":" in parts[1]):
                        ip = parts[0].strip()
                        mac = parts[1].strip().replace("-", ":").lower()
                        table[ip] = mac
            except Exception:
                pass

            cls._arp_cache = table
            cls._arp_cache_time = now
            return dict(cls._arp_cache)

    @classmethod
    def get_arp_devices(cls, ignored_ips: Optional[List[str]] = None) -> List[Dict[str, str]]:
        """
        Devuelve la lista de dispositivos activos en la red LAN local leídos de la tabla ARP.
        Filtra automáticamente IPs de broadcast e IPs marcadas como ignoradas.
        """
        devices = []
        ignored = set(ignored_ips or [])
        arp_map = cls.get_arp_table(force_refresh=True)

        for ip, mac in arp_map.items():
            if ip.endswith(".255") or ip.startswith("224.") or ip.startswith("239.") or ip in ignored:
                continue
            devices.append({
                "ip": ip,
                "mac": mac,
                "host": "Dispositivo de red",
                "type": "Red LAN"
            })
        return devices

    # --------------------------------------------------------------------------
    # 3b. DETECCIÓN DINÁMICA DE SUBREDES, BROADCAST DIRIGIDO Y ARP ACTIVO
    # --------------------------------------------------------------------------
    @staticmethod
    def _is_virtual_adapter(name: str, description: str, if_type: int, ip_str: str = "") -> bool:
        """Detecta adaptadores virtuales (Docker, Hyper-V, WSL, VMware, VPN, Loopback)."""
        if if_type in (23, 24, 53, 131):  # PPP, Loopback, PropVirtual, Tunnel
            return True
        combined = f"{name} {description}".lower()
        if any(kw in combined for kw in VIRTUAL_NIC_KEYWORDS):
            return True
        # Rango CGNAT clásico de Tailscale (100.64.0.0/10)
        try:
            if ip_str and ipaddress.IPv4Address(ip_str) in ipaddress.IPv4Network("100.64.0.0/10"):
                return True
        except Exception:
            pass
        return False

    @classmethod
    def get_local_ipv4_networks(cls) -> List[Dict[str, Any]]:
        """
        Obtiene dinámicamente las interfaces IPv4 activas del sistema con su IP,
        máscara real, red CIDR, broadcast dirigido, nombre de adaptador y si es virtual.
        Ordena primero las interfaces físicas operativas y después las virtuales.
        """
        networks: List[Dict[str, Any]] = []
        if platform.system().lower() != "windows":
            return networks

        try:
            import ctypes
            import ctypes.wintypes as wt

            class _MibIpAddrRow(ctypes.Structure):
                _fields_ = [
                    ("dwAddr", wt.DWORD),
                    ("dwIndex", wt.DWORD),
                    ("dwMask", wt.DWORD),
                    ("dwBCastAddr", wt.DWORD),
                    ("dwReasmSize", wt.DWORD),
                    ("unused1", wt.USHORT),
                    ("wType", wt.USHORT),
                ]

            class _MibIfRow(ctypes.Structure):
                _fields_ = [
                    ("wszName", wt.WCHAR * 256),
                    ("dwIndex", wt.DWORD),
                    ("dwType", wt.DWORD),
                    ("dwMtu", wt.DWORD),
                    ("dwSpeed", wt.DWORD),
                    ("dwPhysAddrLen", wt.DWORD),
                    ("bPhysAddr", ctypes.c_ubyte * 8),
                    ("dwAdminStatus", wt.DWORD),
                    ("dwOperStatus", wt.DWORD),
                    ("dwLastChange", wt.DWORD),
                    ("dwInOctets", wt.DWORD),
                    ("dwInUcastPkts", wt.DWORD),
                    ("dwInNUcastPkts", wt.DWORD),
                    ("dwInDiscards", wt.DWORD),
                    ("dwInErrors", wt.DWORD),
                    ("dwInUnknownProtos", wt.DWORD),
                    ("dwOutOctets", wt.DWORD),
                    ("dwOutUcastPkts", wt.DWORD),
                    ("dwOutNUcastPkts", wt.DWORD),
                    ("dwOutDiscards", wt.DWORD),
                    ("dwOutErrors", wt.DWORD),
                    ("dwOutQLen", wt.DWORD),
                    ("dwDescrLen", wt.DWORD),
                    ("bDescr", ctypes.c_ubyte * 256),
                ]

            iphlpapi = ctypes.WinDLL("iphlpapi")
            size = wt.ULONG(0)
            iphlpapi.GetIpAddrTable(None, ctypes.byref(size), False)
            if size.value <= 4:
                return networks

            buf = (ctypes.c_ubyte * size.value)()
            if iphlpapi.GetIpAddrTable(buf, ctypes.byref(size), False) != 0:
                return networks

            count = ctypes.cast(buf, ctypes.POINTER(wt.DWORD)).contents.value
            rows = ctypes.cast(
                ctypes.addressof(buf) + 4,
                ctypes.POINTER(_MibIpAddrRow * count),
            ).contents

            seen = set()
            for r in rows:
                ip_str = socket.inet_ntoa(struct.pack("<I", r.dwAddr))
                mask_str = socket.inet_ntoa(struct.pack("<I", r.dwMask))
                if ip_str.startswith("127.") or ip_str == "0.0.0.0" or mask_str == "0.0.0.0":
                    continue

                if_name = ""
                if_descr = ""
                if_type = 0
                is_oper = True
                try:
                    ifrow = _MibIfRow()
                    ifrow.dwIndex = r.dwIndex
                    if iphlpapi.GetIfEntry(ctypes.byref(ifrow)) == 0:
                        if_type = int(ifrow.dwType)
                        is_oper = (int(ifrow.dwOperStatus) == 5)
                        dlen = min(int(ifrow.dwDescrLen), 256)
                        if_descr = bytes(ifrow.bDescr[:dlen]).decode("mbcs", errors="replace").rstrip("\x00").strip()
                    luid = ctypes.c_uint64(0)
                    if iphlpapi.ConvertInterfaceIndexToLuid(wt.DWORD(r.dwIndex), ctypes.byref(luid)) == 0:
                        abuf = ctypes.create_unicode_buffer(256)
                        if iphlpapi.ConvertInterfaceLuidToAlias(ctypes.byref(luid), abuf, 256) == 0:
                            if_name = abuf.value.strip()
                except Exception:
                    pass

                is_virtual = cls._is_virtual_adapter(if_name, if_descr, if_type, ip_str)

                try:
                    iface = ipaddress.IPv4Interface(f"{ip_str}/{mask_str}")
                    net = iface.network
                    key = (ip_str, str(net))
                    if key in seen:
                        continue
                    seen.add(key)
                    display_name = if_name or if_descr or f"NIC #{r.dwIndex}"
                    networks.append({
                        "ip": ip_str,
                        "mask": str(net.netmask),
                        "network": str(net),
                        "broadcast": str(net.broadcast_address),
                        "prefixlen": str(net.prefixlen),
                        "name": display_name,
                        "description": if_descr,
                        "is_virtual": is_virtual,
                        "operational": is_oper,
                    })
                except Exception:
                    continue

            networks.sort(
                key=lambda n: (
                    bool(n.get("is_virtual")),
                    not bool(n.get("operational", True)),
                    str(n.get("name", "")).lower(),
                )
            )
        except Exception:
            pass

        return networks

    @classmethod
    def get_network_interfaces(cls) -> List[Dict[str, Any]]:
        """Devuelve la lista formateada de interfaces IPv4 disponibles para enlazar sockets WoL."""
        result: List[Dict[str, Any]] = []
        for nic in cls.get_local_ipv4_networks():
            ip_str = nic.get("ip", "")
            name = nic.get("name") or nic.get("network") or "NIC"
            tag = "Virtual" if nic.get("is_virtual") else "Física"
            item = dict(nic)
            item["label"] = f"{ip_str} · {name} [{tag}]"
            result.append(item)
        return result

    @classmethod
    def resolve_subnet_broadcasts(
        cls,
        ip: Optional[str] = None,
        subnet_mask: Optional[str] = None,
    ) -> List[str]:
        """
        Calcula dinámicamente las direcciones de broadcast dirigida para Wake-on-LAN:
        - Si se especifica `subnet_mask` (ej. '255.255.254.0' o '/23'), calcula la
          dirección de broadcast exacta de esa subred/VLAN remota.
        - Si `ip` pertenece a una o más interfaces locales activas, usa la máscara real
          de dichas interfaces para obtener su broadcast dirigido exacto.
        - Para `ip` en VLAN remota sin máscara explícita, añade el fallback `/24` y
          mantiene los broadcasts de subredes locales cuando no hay IP de destino.
        """
        broadcasts: List[str] = []
        seen = set()

        def _add(addr: str) -> None:
            if addr and addr not in seen:
                seen.add(addr)
                broadcasts.append(addr)

        local_nets = cls.get_local_ipv4_networks()

        if ip:
            clean_ip = ip.strip()
            # 1. Máscara explícita (soporta redes/VLANs remotas con cualquier CIDR)
            if subnet_mask and str(subnet_mask).strip():
                clean_mask = str(subnet_mask).strip().lstrip("/")
                try:
                    net = ipaddress.IPv4Network(f"{clean_ip}/{clean_mask}", strict=False)
                    _add(str(net.broadcast_address))
                except Exception:
                    pass

            # 2. Subred(es) de interfaces locales donde encaje la IP destino
            matched_local = False
            try:
                target_addr = ipaddress.IPv4Address(clean_ip)
                for nic in local_nets:
                    try:
                        net = ipaddress.IPv4Network(nic["network"], strict=False)
                        if target_addr in net:
                            _add(str(net.broadcast_address))
                            matched_local = True
                    except Exception:
                        continue
            except Exception:
                pass

            # 3. Fallback /24 únicamente si no hubo coincidencia local ni máscara explícita
            if not matched_local and not (subnet_mask and str(subnet_mask).strip()):
                try:
                    net_24 = ipaddress.IPv4Network(f"{clean_ip}/24", strict=False)
                    _add(str(net_24.broadcast_address))
                except Exception:
                    pass
        else:
            for nic in local_nets:
                _add(nic.get("broadcast", ""))

        return broadcasts

    @staticmethod
    def arp_probe_ip(ip: str) -> Optional[str]:
        """
        Envía una petición ARP directa de Capa 2 (SendARP en Windows) para refrescar
        la caché ARP incluso cuando el host bloquea ICMP ping o puertos TCP.
        """
        if platform.system().lower() != "windows" or not ip:
            return None
        try:
            import ctypes
            import ctypes.wintypes as wt

            iphlpapi = ctypes.WinDLL("iphlpapi")
            iphlpapi.SendARP.argtypes = [wt.DWORD, wt.DWORD, ctypes.c_void_p, ctypes.POINTER(wt.ULONG)]
            iphlpapi.SendARP.restype = wt.DWORD

            dest_ip = struct.unpack("<I", socket.inet_aton(ip))[0]
            mac_buf = (ctypes.c_ubyte * 6)()
            mac_len = wt.ULONG(6)
            if iphlpapi.SendARP(dest_ip, 0, ctypes.byref(mac_buf), ctypes.byref(mac_len)) == 0 and mac_len.value == 6:
                mac = ":".join(f"{b:02x}" for b in mac_buf)
                if mac != "00:00:00:00:00:00":
                    return mac
        except Exception:
            pass
        return None

    @classmethod
    def active_arp_scan(cls, ignored_ips: Optional[List[str]] = None) -> List[Dict[str, str]]:
        """
        Realiza un barrido ARP activo en paralelo sobre las subredes IPv4 locales
        detectadas (hasta /22; en redes más amplias escanea el /24 de cada interfaz)
        y lo combina con la tabla `arp -a` actualizada.
        """
        ignored = set(ignored_ips or [])
        discovered: Dict[str, str] = {}

        local_nets = cls.get_local_ipv4_networks()
        probe_targets: List[str] = []
        seen_targets = set()

        for nic in local_nets:
            try:
                iface_ip = nic["ip"]
                net = ipaddress.IPv4Network(nic["network"], strict=False)
                # Limitar el barrido a un máximo razonable (<= 1022 hosts, /22)
                if net.prefixlen < 22:
                    net = ipaddress.IPv4Network(f"{iface_ip}/24", strict=False)

                for host_ip in net.hosts():
                    ip_str = str(host_ip)
                    if ip_str == iface_ip or ip_str in ignored or ip_str in seen_targets:
                        continue
                    seen_targets.add(ip_str)
                    probe_targets.append(ip_str)
            except Exception:
                continue

        if probe_targets and platform.system().lower() == "windows":
            def _probe(ip_str: str) -> Optional[Tuple[str, str]]:
                mac = cls.arp_probe_ip(ip_str)
                return (ip_str, mac) if mac else None

            workers = min(64, max(8, len(probe_targets)))
            with ThreadPoolExecutor(max_workers=workers) as executor:
                for res in executor.map(_probe, probe_targets):
                    if res:
                        discovered[res[0]] = res[1]

        # Combinar con arp -a (por si el equipo es Windows/Linux o hay entradas válidas adicionales)
        for dev in cls.get_arp_devices(ignored_ips=ignored_ips):
            ip_str = dev.get("ip", "")
            mac_str = dev.get("mac", "")
            if ip_str and mac_str and ip_str not in discovered:
                discovered[ip_str] = mac_str

        devices: List[Dict[str, str]] = []
        for ip_str in sorted(discovered.keys(), key=lambda x: tuple(int(p) for p in x.split(".")) if IPV4_SAFE_REGEX.match(x) else (999,)):
            mac_str = discovered[ip_str]
            if (
                ip_str in ignored
                or ip_str.endswith(".255")
                or ip_str.startswith("224.")
                or ip_str.startswith("239.")
                or mac_str == "ff:ff:ff:ff:ff:ff"
            ):
                continue
            devices.append({
                "ip": ip_str,
                "mac": mac_str,
                "host": "Dispositivo de red",
                "type": "Red LAN",
            })
        return devices

    @classmethod
    def check_machine_status(cls, ip: Optional[str], mac: Optional[str] = None) -> str:
        """
        Verificación de estado ultrarrápida (0% CPU, sin procesos continuos de ping):
        1. Comprueba si el host responde en puertos TCP comunes (445 SMB, 135 RPC, 3389 RDP).
           Un ACK o RST inmediato confirma que la máquina está encendida en < 20 ms.
        2. Valida contra la tabla ARP para evitar falsos positivos por IP duplicada.
        3. Si la MAC de la IP no coincide con la esperada, se marca como 'offline'.
        """
        if not ip:
            return "error"

        clean_expected_mac = mac.replace("-", ":").lower() if mac else None

        # 1. Comprobación rápida por sockets TCP (0 subprocesos creados)
        is_responsive = False
        for port in (445, 135, 3389):
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                    s.settimeout(0.12)  # 120 ms máximo
                    res = s.connect_ex((ip, port))
                # 0 = Conexión aceptada | 10061/ECONNREFUSED = Máquina encendida rechazó el puerto
                if res in (0, 10061, 10054):
                    is_responsive = True
                    break
            except Exception:
                pass

        # 2. Validación cruzada con la tabla ARP para descartar falsos positivos
        arp_table = cls.get_arp_table()
        arp_mac = arp_table.get(ip)

        if arp_mac and clean_expected_mac:
            # Si la IP respondió pero la MAC pertenece a otro equipo, es un falso positivo
            if arp_mac != clean_expected_mac:
                return "offline"
            return "online"

        if is_responsive:
            return "online"

        # 3. Si no respondió por TCP ni está en ARP, hacemos un ping ligero único de sondeo
        try:
            is_win = platform.system().lower() == "windows"
            cmd = ["ping", "-n", "1", "-w", "200", ip] if is_win else ["ping", "-c", "1", "-W", "1", ip]
            flags = 0x08000000 if is_win else 0
            res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags, timeout=0.5)
            if res.returncode == 0:
                # Comprobar ARP una vez más tras el ping
                updated_arp = cls.get_arp_table(force_refresh=True)
                updated_mac = updated_arp.get(ip)
                if updated_mac and clean_expected_mac and updated_mac != clean_expected_mac:
                    return "offline"
                return "online"
        except Exception:
            pass

        return "offline"

    # --------------------------------------------------------------------------
    # 4. COMPROBACIÓN DE SERVICIOS REMOTOS ESPECÍFICOS (RDP, SSH, VNC, WEB)
    # --------------------------------------------------------------------------
    @classmethod
    def check_machine_services(cls, ip: str, timeout: float = 0.25) -> Dict[str, bool]:
        """
        Escanea puertos de servicios estándar en una máquina encendida:
        - RDP: 3389
        - SSH: 22
        - VNC: 5900
        - WEB: 80 / 443 / 8080
        Retorna un diccionario indicando la disponibilidad de cada servicio.
        """
        if not ip:
            return {"rdp": False, "ssh": False, "vnc": False, "web": False}

        results = {"rdp": False, "ssh": False, "vnc": False, "web": False}
        ports_map = {
            "rdp": [3389],
            "ssh": [22],
            "vnc": [5900],
            "web": [80, 443, 8080],
        }

        for srv, ports in ports_map.items():
            for port in ports:
                try:
                    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                        s.settimeout(timeout)
                        code = s.connect_ex((ip, port))
                    if code == 0:
                        results[srv] = True
                        break
                except Exception:
                    pass

        return results

    # --------------------------------------------------------------------------
    # 5. CONEXIÓN RÁPIDA REMOTA (RDP / SSH / VNC / NAVEGADOR) - HARDENED
    # --------------------------------------------------------------------------
    @staticmethod
    def launch_rdp(ip: str) -> Tuple[bool, str]:
        """Lanza el cliente nativo de Escritorio Remoto con validación estricta de IP."""
        if not ip or not isinstance(ip, str):
            return False, "Dirección IP no válida."
        clean_ip = ip.strip()
        if not IPV4_SAFE_REGEX.match(clean_ip):
            return False, f"IP '{clean_ip}' rechazada: formato IPv4 inseguro o inválido."
        try:
            cmd = ["mstsc", f"/v:{clean_ip}"]
            subprocess.Popen(cmd)
            return True, f"Iniciando sesión RDP hacia {clean_ip}..."
        except Exception as e:
            return False, f"Error al abrir cliente RDP: {e}"

    @staticmethod
    def launch_ssh(ip: str, user: Optional[str] = None, ssh_key: Optional[str] = None) -> Tuple[bool, str]:
        """
        Abre una consola interactiva para SSH de forma segura:
        - Sanitización anti-Command Injection (CWE-78): 0% shell=True.
        - Validación estricta de IPv4 y caracteres alfanuméricos de usuario.
        """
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
            # CREATE_NEW_CONSOLE (0x00000010) abre una ventana de terminal independiente
            # sin requerir 'start' ni shell=True, eliminando cualquier vector de inyección
            creation_flags = 0x00000010 if platform.system().lower() == "windows" else 0
            cmd = ["cmd.exe", "/k", *ssh_args] if platform.system().lower() == "windows" else ssh_args
            subprocess.Popen(cmd, creationflags=creation_flags)
            return True, f"Abriendo consola SSH hacia {target}..."
        except Exception as e:
            return False, f"Error al iniciar consola SSH: {e}"

    # --------------------------------------------------------------------------
    # 6. APAGADO Y REINICIO REMOTO MULTIPLATAFORMA (RPC / SSH LINUX / SSH WIN)
    # --------------------------------------------------------------------------
    @staticmethod
    def remote_power_action(
        ip: str,
        action: str = "shutdown",
        timeout_sec: int = 30,
        method: str = "rpc",
        ssh_user: Optional[str] = None,
        ssh_key: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """
        Ejecuta apagado o reinicio remoto controlado:
        - 'rpc': comando nativo Windows `shutdown /m \\IP` (por defecto).
        - 'ssh_linux': SSH no interactivo (BatchMode) para Linux / SteamOS (`shutdown -h now` / `reboot`).
        - 'ssh_windows': SSH no interactivo (BatchMode) para OpenSSH en Windows (`shutdown /s /t N`).
        """
        if not ip or not isinstance(ip, str):
            return False, "Dirección IP no válida."
        clean_ip = ip.strip()
        if not IPV4_SAFE_REGEX.match(clean_ip):
            return False, f"IP '{clean_ip}' rechazada: formato IPv4 inseguro o inválido."

        is_reboot = (action.lower() == "reboot")
        action_name = "Reinicio" if is_reboot else "Apagado"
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
            cmd = [
                "ssh",
                "-o", "BatchMode=yes",
                "-o", "ConnectTimeout=3",
                "-o", "StrictHostKeyChecking=accept-new",
            ]
            if ssh_key and str(ssh_key).strip():
                key_path = Path(str(ssh_key).strip()).expanduser()
                if not key_path.exists():
                    return False, f"Llave privada SSH no encontrada: {key_path}"
                cmd.extend(["-i", str(key_path)])

            if norm_method == "ssh_windows":
                win_flag = "/r" if is_reboot else "/s"
                remote_cmd = f"shutdown {win_flag} /t {safe_timeout} /f"
            else:
                # Linux / SteamOS (permite sudo sin contraseña o ejecución directa como root)
                if is_reboot:
                    remote_cmd = "sudo -n reboot || sudo -n systemctl reboot || reboot"
                else:
                    remote_cmd = "sudo -n shutdown -h now || sudo -n systemctl poweroff || shutdown -h now"

            cmd.extend([target, remote_cmd])

            try:
                res = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    creationflags=flags,
                    timeout=4.0,
                )
                if res.returncode == 0:
                    return True, f"{action_name} ordenado por SSH ({norm_method}) hacia {target}."
                err_text = res.stderr.strip() or res.stdout.strip() or f"Código SSH {res.returncode}"
                return False, f"Error SSH al comunicar con {target}: {err_text}"
            except subprocess.TimeoutExpired:
                return False, f"Tiempo de espera agotado (4s) al ejecutar {action_name.lower()} por SSH hacia {target}."
            except Exception as e:
                return False, f"Excepción al ejecutar {action_name.lower()} por SSH: {e}"

        # Método por defecto: Windows RPC (`shutdown /m`)
        flag = "/r" if is_reboot else "/s"
        comment = (
            "Reinicio remoto programado desde KestrelWOL"
            if is_reboot
            else "Apagado remoto solicitado desde KestrelWOL"
        )
        cmd = [
            "shutdown",
            "/m", f"\\\\{clean_ip}",
            flag,
            "/t", str(safe_timeout),
            "/c", comment,
            "/f",
        ]

        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                creationflags=flags,
                timeout=3.0,
            )
            if res.returncode == 0:
                return True, f"{action_name} ordenado correctamente para {clean_ip} ({safe_timeout}s de margen)."
            err_text = res.stderr.strip() or res.stdout.strip() or f"Código de error {res.returncode}"
            return False, f"Error al comunicar con {clean_ip}: {err_text}"
        except subprocess.TimeoutExpired:
            return False, f"Tiempo de espera agotado (3s) esperando respuesta RPC de {clean_ip}."
        except Exception as e:
            return False, f"Excepción al ejecutar comando de energía remoto: {e}"

    # --------------------------------------------------------------------------
    # 7. SERVICIO DE SEGUNDO PLANO EN WINDOWS (NSSM / TASK SCHEDULER SYSTEM)
    # --------------------------------------------------------------------------
    @staticmethod
    def _build_daemon_command() -> Tuple[str, str]:
        """Devuelve (ejecutable, argumentos) para correr `--daemon` sin sesión GUI."""
        import sys
        from core.config import BASE_DIR

        if getattr(sys, "frozen", False):
            return str(Path(sys.executable).resolve()), "--daemon"

        cli_path = BASE_DIR / "cli.py"
        py_exec = Path(sys.executable).resolve()
        pyw_exec = py_exec.with_name("pythonw.exe")
        runner = str(pyw_exec if pyw_exec.exists() else py_exec)
        return runner, f'"{cli_path}" --daemon'

    @classmethod
    def install_background_service(cls) -> Tuple[bool, str]:
        """
        Instala el daemon de horarios y monitorización para que se ejecute al inicio
        del sistema sin sesión de usuario:
        - Si `nssm.exe` está disponible en PATH, crea el servicio Windows `KestrelWOLService`.
        - En su defecto, registra una tarea del sistema `KestrelWOLDaemon` (`ONSTART`, `SYSTEM`).
        """
        if platform.system().lower() != "windows":
            return False, "La instalación de servicio de Windows solo está disponible en Windows."

        import shutil
        from core.config import BASE_DIR

        exe_path, args_str = cls._build_daemon_command()
        flags = 0x08000000
        nssm = shutil.which("nssm")

        if nssm:
            svc = "KestrelWOLService"
            try:
                subprocess.run([nssm, "install", svc, exe_path, args_str], capture_output=True, text=True, creationflags=flags, timeout=8.0)
                subprocess.run([nssm, "set", svc, "AppDirectory", str(BASE_DIR)], capture_output=True, text=True, creationflags=flags, timeout=5.0)
                subprocess.run([nssm, "set", svc, "DisplayName", "KestrelWOL Background Scheduler"], capture_output=True, text=True, creationflags=flags, timeout=5.0)
                subprocess.run([nssm, "set", svc, "Start", "SERVICE_AUTO_START"], capture_output=True, text=True, creationflags=flags, timeout=5.0)
                res = subprocess.run(["sc", "start", svc], capture_output=True, text=True, creationflags=flags, timeout=8.0)
                if res.returncode == 0:
                    return True, f"Servicio Windows '{svc}' instalado e iniciado vía NSSM."
                return True, f"Servicio Windows '{svc}' registrado vía NSSM (inicia con Windows o con 'sc start {svc}')."
            except Exception as e:
                return False, f"Error instalando servicio con NSSM: {e}"

        # Fallback nativo sin binarios externos: Tarea programada al arranque como SYSTEM
        task_name = "KestrelWOLDaemon"
        tr_cmd = f'"{exe_path}" {args_str}'
        try:
            res = subprocess.run(
                ["schtasks", "/Create", "/TN", task_name, "/TR", tr_cmd, "/SC", "ONSTART", "/RU", "SYSTEM", "/RL", "HIGHEST", "/F"],
                capture_output=True,
                text=True,
                creationflags=flags,
                timeout=8.0,
            )
            if res.returncode == 0:
                subprocess.run(["schtasks", "/Run", "/TN", task_name], capture_output=True, text=True, creationflags=flags, timeout=5.0)
                return True, f"Daemon '{task_name}' registrado al arranque de Windows (SYSTEM, sin requerir sesión de usuario)."
            err = res.stderr.strip() or res.stdout.strip() or f"Código {res.returncode}"
            return False, f"No se pudo registrar el servicio/tarea (¿requiere permisos de Administrador?): {err}"
        except Exception as e:
            return False, f"Error al registrar el daemon del sistema: {e}"

    @staticmethod
    def uninstall_background_service() -> Tuple[bool, str]:
        """Desinstala el servicio NSSM `KestrelWOLService` o la tarea `KestrelWOLDaemon`."""
        if platform.system().lower() != "windows":
            return False, "Solo disponible en Windows."

        import shutil
        flags = 0x08000000
        msgs: List[str] = []

        nssm = shutil.which("nssm")
        svc = "KestrelWOLService"
        try:
            subprocess.run(["sc", "stop", svc], capture_output=True, text=True, creationflags=flags, timeout=3.0)
            if nssm:
                r = subprocess.run([nssm, "remove", svc, "confirm"], capture_output=True, text=True, creationflags=flags, timeout=4.0)
                if r.returncode == 0:
                    msgs.append(f"Servicio '{svc}' eliminado (NSSM).")
            else:
                r = subprocess.run(["sc", "delete", svc], capture_output=True, text=True, creationflags=flags, timeout=3.0)
                if r.returncode == 0:
                    msgs.append(f"Servicio '{svc}' eliminado (sc.exe).")
        except Exception:
            pass

        try:
            subprocess.run(["schtasks", "/End", "/TN", "KestrelWOLDaemon"], capture_output=True, text=True, creationflags=flags, timeout=3.0)
            r_task = subprocess.run(["schtasks", "/Delete", "/TN", "KestrelWOLDaemon", "/F"], capture_output=True, text=True, creationflags=flags, timeout=4.0)
            if r_task.returncode == 0:
                msgs.append("Tarea de arranque 'KestrelWOLDaemon' eliminada.")
        except Exception:
            pass

        if msgs:
            return True, " ".join(msgs)
        return False, "No se encontró ningún servicio o tarea de KestrelWOL instalada."

    @staticmethod
    def get_background_service_status() -> str:
        """Consulta el estado del servicio `KestrelWOLService` o la tarea `KestrelWOLDaemon`."""
        if platform.system().lower() != "windows":
            return "No disponible fuera de Windows."
        flags = 0x08000000
        try:
            r_sc = subprocess.run(["sc", "query", "KestrelWOLService"], capture_output=True, text=True, creationflags=flags, timeout=3.0)
            if r_sc.returncode == 0:
                return r_sc.stdout.strip()
        except Exception:
            pass
        try:
            r_task = subprocess.run(["schtasks", "/Query", "/TN", "KestrelWOLDaemon", "/FO", "LIST"], capture_output=True, text=True, creationflags=flags, timeout=3.0)
            if r_task.returncode == 0:
                return r_task.stdout.strip()
        except Exception:
            pass
        return "No instalado."
