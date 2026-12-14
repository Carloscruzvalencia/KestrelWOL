"""
Descubrimiento de Red Local, Tabla ARP, Subredes IPv4 y Sondeo de Estado (services/network_discovery.py)
KestrelWOL - Arquitectura Offline-First
"""

from concurrent.futures import ThreadPoolExecutor
import ipaddress
import platform
import re
import socket
import struct
import subprocess
import threading
import time
from typing import Any, Dict, List, Optional, Tuple


IPV4_SAFE_REGEX = re.compile(
    r"^(?:(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\.){3}(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)$"
)

VIRTUAL_NIC_KEYWORDS = (
    "hyper-v", "vethernet", "wsl", "vmware", "vmnet", "virtualbox", "vbox",
    "tailscale", "wireguard", "zerotier", "openvpn", "tap-", "wintun", "npcap",
    "loopback", "pseudo", "virtual", "radmin", "hamachi", "vpn",
)


class NetworkDiscoveryMixin:
    """Operaciones pasivas y activas sobre ARP, NICs IPv4 locales, broadcast dirigido y puertos."""

    _arp_cache: Dict[str, str] = {}
    _arp_cache_time: float = 0.0
    _arp_lock = threading.Lock()
    ARP_CACHE_TTL_SECONDS = 6.0

    @classmethod
    def get_arp_mac_for_ip(cls, ip: Optional[str], force_refresh: bool = False) -> Optional[str]:
        if not ip or not isinstance(ip, str):
            return None
        clean_ip = ip.strip()
        if not IPV4_SAFE_REGEX.match(clean_ip):
            return None
        table = cls.get_arp_table(force_refresh=force_refresh)
        raw_mac = table.get(clean_ip)
        if not raw_mac:
            return None
        norm = raw_mac.strip().replace("-", ":").upper()
        if norm in ("FF:FF:FF:FF:FF:FF", "00:00:00:00:00:00"):
            return None
        return norm

    @classmethod
    def get_arp_table(cls, force_refresh: bool = False) -> Dict[str, str]:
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
                    errors="replace",
                    creationflags=flags,
                    timeout=3.0,
                )
                for line in (res.stdout or "").splitlines():
                    parts = line.split()
                    if len(parts) >= 2 and "." in parts[0] and ("-" in parts[1] or ":" in parts[1]):
                        table[parts[0].strip()] = parts[1].strip().replace("-", ":").lower()
            except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
                pass

            cls._arp_cache = table
            cls._arp_cache_time = now
            return dict(cls._arp_cache)

    @classmethod
    def get_arp_devices(cls, ignored_ips: Optional[List[str]] = None) -> List[Dict[str, str]]:
        devices = []
        ignored = set(ignored_ips or [])
        for ip, mac in cls.get_arp_table(force_refresh=True).items():
            if ip.endswith(".255") or ip.startswith("224.") or ip.startswith("239.") or ip in ignored:
                continue
            devices.append({"ip": ip, "mac": mac, "host": "Dispositivo de red", "type": "Red LAN"})
        return devices

    @staticmethod
    def _is_virtual_adapter(name: str, description: str, if_type: int, ip_str: str = "") -> bool:
        if if_type in (23, 24, 53, 131):
            return True
        combined = f"{name} {description}".lower()
        if any(kw in combined for kw in VIRTUAL_NIC_KEYWORDS):
            return True
        try:
            if ip_str and ipaddress.IPv4Address(ip_str) in ipaddress.IPv4Network("100.64.0.0/10"):
                return True
        except Exception:
            pass
        return False

    @classmethod
    def get_local_ipv4_networks(cls) -> List[Dict[str, Any]]:
        networks: List[Dict[str, Any]] = []
        if platform.system().lower() != "windows":
            return networks
        try:
            import ctypes
            import ctypes.wintypes as wt

            class _MibIpAddrRow(ctypes.Structure):
                _fields_ = [
                    ("dwAddr", wt.DWORD), ("dwIndex", wt.DWORD), ("dwMask", wt.DWORD),
                    ("dwBCastAddr", wt.DWORD), ("dwReasmSize", wt.DWORD),
                    ("unused1", wt.USHORT), ("wType", wt.USHORT),
                ]

            class _MibIfRow(ctypes.Structure):
                _fields_ = [
                    ("wszName", wt.WCHAR * 256), ("dwIndex", wt.DWORD), ("dwType", wt.DWORD),
                    ("dwMtu", wt.DWORD), ("dwSpeed", wt.DWORD), ("dwPhysAddrLen", wt.DWORD),
                    ("bPhysAddr", ctypes.c_ubyte * 8), ("dwAdminStatus", wt.DWORD),
                    ("dwOperStatus", wt.DWORD), ("dwLastChange", wt.DWORD),
                    ("dwInOctets", wt.DWORD), ("dwInUcastPkts", wt.DWORD), ("dwInNUcastPkts", wt.DWORD),
                    ("dwInDiscards", wt.DWORD), ("dwInErrors", wt.DWORD), ("dwInUnknownProtos", wt.DWORD),
                    ("dwOutOctets", wt.DWORD), ("dwOutUcastPkts", wt.DWORD), ("dwOutNUcastPkts", wt.DWORD),
                    ("dwOutDiscards", wt.DWORD), ("dwOutErrors", wt.DWORD), ("dwOutQLen", wt.DWORD),
                    ("dwDescrLen", wt.DWORD), ("bDescr", ctypes.c_ubyte * 256),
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
            rows = ctypes.cast(ctypes.addressof(buf) + 4, ctypes.POINTER(_MibIpAddrRow * count)).contents

            seen = set()
            for r in rows:
                ip_str = socket.inet_ntoa(struct.pack("<I", r.dwAddr))
                mask_str = socket.inet_ntoa(struct.pack("<I", r.dwMask))
                if ip_str.startswith("127.") or ip_str == "0.0.0.0" or mask_str == "0.0.0.0":
                    continue
                if_name, if_descr, if_type, is_oper = "", "", 0, True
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
                    networks.append({
                        "ip": ip_str,
                        "mask": str(net.netmask),
                        "network": str(net),
                        "broadcast": str(net.broadcast_address),
                        "prefixlen": str(net.prefixlen),
                        "name": if_name or if_descr or f"NIC #{r.dwIndex}",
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
        broadcasts: List[str] = []
        seen = set()

        def _add(addr: str) -> None:
            if addr and addr not in seen:
                seen.add(addr)
                broadcasts.append(addr)

        local_nets = cls.get_local_ipv4_networks()
        if ip:
            clean_ip = ip.strip()
            if subnet_mask and str(subnet_mask).strip():
                clean_mask = str(subnet_mask).strip().lstrip("/")
                try:
                    net = ipaddress.IPv4Network(f"{clean_ip}/{clean_mask}", strict=False)
                    _add(str(net.broadcast_address))
                except Exception:
                    pass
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
            if not matched_local and not (subnet_mask and str(subnet_mask).strip()):
                try:
                    _add(str(ipaddress.IPv4Network(f"{clean_ip}/24", strict=False).broadcast_address))
                except Exception:
                    pass
        else:
            for nic in local_nets:
                _add(nic.get("broadcast", ""))
        return broadcasts

    @staticmethod
    def arp_probe_ip(ip: str) -> Optional[str]:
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
        ignored = set(ignored_ips or [])
        discovered: Dict[str, str] = {}
        local_nets = cls.get_local_ipv4_networks()
        probe_targets: List[str] = []
        seen_targets = set()

        for nic in local_nets:
            try:
                iface_ip = nic["ip"]
                net = ipaddress.IPv4Network(nic["network"], strict=False)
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

        for dev in cls.get_arp_devices(ignored_ips=ignored_ips):
            ip_str, mac_str = dev.get("ip", ""), dev.get("mac", "")
            if ip_str and mac_str and ip_str not in discovered:
                discovered[ip_str] = mac_str

        devices: List[Dict[str, str]] = []
        for ip_str in sorted(discovered.keys(), key=lambda x: tuple(int(p) for p in x.split(".")) if IPV4_SAFE_REGEX.match(x) else (999,)):
            mac_str = discovered[ip_str]
            if ip_str in ignored or ip_str.endswith(".255") or ip_str.startswith(("224.", "239.")) or mac_str == "ff:ff:ff:ff:ff:ff":
                continue
            devices.append({"ip": ip_str, "mac": mac_str, "host": "Dispositivo de red", "type": "Red LAN"})
        return devices

    @classmethod
    def check_machine_status(cls, ip: Optional[str], mac: Optional[str] = None) -> str:
        if not ip:
            return "error"
        clean_expected_mac = mac.replace("-", ":").lower() if mac else None
        is_responsive = False
        for port in (445, 135, 3389):
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                    s.settimeout(0.12)
                    if s.connect_ex((ip, port)) in (0, 10061, 10054):
                        is_responsive = True
                        break
            except Exception:
                pass

        arp_mac = cls.get_arp_table().get(ip)
        if arp_mac and clean_expected_mac:
            return "online" if arp_mac == clean_expected_mac else "offline"
        if is_responsive:
            return "online"

        try:
            is_win = platform.system().lower() == "windows"
            cmd = ["ping", "-n", "1", "-w", "200", ip] if is_win else ["ping", "-c", "1", "-W", "1", ip]
            flags = 0x08000000 if is_win else 0
            res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags, timeout=0.5)
            if res.returncode == 0:
                updated_mac = cls.get_arp_table(force_refresh=True).get(ip)
                if updated_mac and clean_expected_mac and updated_mac != clean_expected_mac:
                    return "offline"
                return "online"
        except Exception:
            pass
        return "offline"

    @classmethod
    def check_machine_services(cls, ip: str, timeout: float = 0.25) -> Dict[str, bool]:
        if not ip:
            return {"rdp": False, "ssh": False, "vnc": False, "web": False}
        results = {"rdp": False, "ssh": False, "vnc": False, "web": False}
        ports_map = {"rdp": [3389], "ssh": [22], "vnc": [5900], "web": [80, 443, 8080]}
        for srv, ports in ports_map.items():
            for port in ports:
                try:
                    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                        s.settimeout(timeout)
                        if s.connect_ex((ip, port)) == 0:
                            results[srv] = True
                            break
                except Exception:
                    pass
        return results
