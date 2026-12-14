"""
Fachada Unificada de Servicios del Sistema (services/system_service.py)
KestrelWOL - Arquitectura Offline-First

Delega en módulos especializados manteniendo compatibilidad completa de API y mocks:
- `process_locks.py`: Mutex de instancia única, daemon lock, limpieza de locks y `icacls`.
- `network_discovery.py`: Tabla ARP, NICs IPv4 locales, broadcast dirigido y sondeo.
- `remote_power.py`: RDP, SSH y apagado/reinicio/suspensión/hibernación remota.
- `windows_daemon_installer.py`: Instalación de servicio NSSM / Task Scheduler SYSTEM.
"""

from pathlib import Path
import platform
import socket
from typing import Any, Callable, Optional, Tuple

from core.config import (
    DAEMON_LOCK_FILE,
    DATA_DIR,
    ENGINE_LOCK_FILE,
    SINGLE_INSTANCE_PORT_FILE,
)
from services.network_discovery import IPV4_SAFE_REGEX, NetworkDiscoveryMixin
from services import process_locks as _locks
from services import remote_power as _power
from services import windows_daemon_installer as _daemon
from services.process_locks import SingleInstanceGuard


class SystemService(NetworkDiscoveryMixin):
    """Fachada estática compatible para bloqueos, red, control remoto y daemon."""

    @staticmethod
    def is_admin() -> bool:
        return _locks.is_admin()

    @staticmethod
    def secure_file_permissions(filepath: Path) -> None:
        _locks.secure_file_permissions(filepath, platform_mod=platform)

    @staticmethod
    def _signal_existing_instance() -> None:
        _locks.signal_existing_instance(
            port_file=SINGLE_INSTANCE_PORT_FILE,
            platform_mod=platform,
            socket_mod=socket,
        )

    @classmethod
    def setup_single_instance(
        cls,
        on_restore_callback: Optional[Callable[[], None]] = None,
    ) -> Tuple[bool, Optional[SingleInstanceGuard]]:
        return _locks.setup_single_instance(
            on_restore_callback=on_restore_callback,
            data_dir=DATA_DIR,
            port_file=SINGLE_INSTANCE_PORT_FILE,
            platform_mod=platform,
            socket_mod=socket,
            signal_fn=cls._signal_existing_instance,
        )

    @staticmethod
    def acquire_daemon_lock() -> Optional[Any]:
        return _locks.acquire_daemon_lock(
            daemon_lock_file=DAEMON_LOCK_FILE,
            engine_lock_file=ENGINE_LOCK_FILE,
            platform_mod=platform,
        )

    @staticmethod
    def release_daemon_lock(handle: Any) -> None:
        _locks.release_daemon_lock(
            handle,
            daemon_lock_file=DAEMON_LOCK_FILE,
            engine_lock_file=ENGINE_LOCK_FILE,
            platform_mod=platform,
        )

    @staticmethod
    def is_daemon_running() -> bool:
        return _locks.is_daemon_running(
            daemon_lock_file=DAEMON_LOCK_FILE,
            engine_lock_file=ENGINE_LOCK_FILE,
            platform_mod=platform,
        )

    @classmethod
    def is_background_engine_active(cls) -> bool:
        return cls.is_daemon_running()

    @classmethod
    def cleanup_stale_locks(cls, data_dir: Optional[Path] = None) -> int:
        return _locks.cleanup_stale_locks(
            data_dir=data_dir if data_dir is not None else DATA_DIR,
            daemon_active=cls.is_background_engine_active(),
            platform_mod=platform,
        )

    @staticmethod
    def interprocess_file_lock(lock_path: Path, timeout: float = 3.0):
        return _locks.interprocess_file_lock(lock_path, timeout=timeout, platform_mod=platform)

    @staticmethod
    def launch_rdp(ip: str) -> Tuple[bool, str]:
        return _power.launch_rdp(ip)

    @staticmethod
    def launch_ssh(ip: str, user: Optional[str] = None, ssh_key: Optional[str] = None) -> Tuple[bool, str]:
        return _power.launch_ssh(ip, user=user, ssh_key=ssh_key)

    @staticmethod
    def remote_power_action(
        ip: str,
        action: str = "shutdown",
        timeout_sec: int = 30,
        method: str = "rpc",
        ssh_user: Optional[str] = None,
        ssh_key: Optional[str] = None,
    ) -> Tuple[bool, str]:
        return _power.remote_power_action(
            ip,
            action=action,
            timeout_sec=timeout_sec,
            method=method,
            ssh_user=ssh_user,
            ssh_key=ssh_key,
        )

    @staticmethod
    def _build_daemon_command() -> Tuple[str, str]:
        return _daemon.build_daemon_command()

    @classmethod
    def install_background_service(cls) -> Tuple[bool, str]:
        return _daemon.install_background_service()

    @staticmethod
    def uninstall_background_service() -> Tuple[bool, str]:
        return _daemon.uninstall_background_service()

    @staticmethod
    def get_background_service_status() -> str:
        return _daemon.get_background_service_status()


__all__ = ["SystemService", "SingleInstanceGuard", "IPV4_SAFE_REGEX"]
