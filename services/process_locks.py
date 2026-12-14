"""
Bloqueos de Proceso, Instancia Única, Daemon Mutex y Permisos NTFS (services/process_locks.py)
KestrelWOL - Arquitectura Offline-First
"""

from contextlib import contextmanager
import os
from pathlib import Path
import platform
import socket
import subprocess
import threading
import time
from typing import Any, Callable, List, Optional, Tuple

from core.config import (
    APP_TITLE,
    DAEMON_LOCK_FILE,
    DAEMON_MUTEX_NAME,
    DATA_DIR,
    ENGINE_LOCK_FILE,
    SINGLE_INSTANCE_HOST,
    SINGLE_INSTANCE_MUTEX_NAME,
    SINGLE_INSTANCE_PORT,
    SINGLE_INSTANCE_PORT_FILE,
    SINGLE_INSTANCE_RESTORE_MSG,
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


def is_admin() -> bool:
    """Comprueba si la app se ejecuta con permisos de Administrador."""
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def secure_file_permissions(filepath: Path, platform_mod: Any = platform) -> None:
    """Aplica permisos NTFS restringidos en Windows (icacls) al usuario actual y Administradores."""
    if platform_mod.system().lower() != "windows" or not filepath.exists():
        return
    try:
        username = os.environ.get("USERNAME", "")
        if not username:
            return
        subprocess.run(
            [
                "icacls", str(filepath),
                "/inheritance:r",
                "/grant:r", f"{username}:(F)",
                "/grant:r", "*S-1-5-32-544:(F)",
            ],
            capture_output=True,
            text=True,
            errors="replace",
            creationflags=0x08000000,
            timeout=3.0,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        pass


def signal_existing_instance(
    port_file: Optional[Path] = None,
    platform_mod: Any = platform,
    socket_mod: Any = socket,
) -> None:
    """Envía señal de restauración a una instancia existente sin depender de un puerto fijo."""
    pf = port_file if port_file is not None else SINGLE_INSTANCE_PORT_FILE
    candidate_ports: List[int] = []
    try:
        if pf.exists():
            raw = pf.read_text(encoding="utf-8").strip()
            if raw.isdigit():
                candidate_ports.append(int(raw))
    except Exception:
        pass
    if SINGLE_INSTANCE_PORT not in candidate_ports:
        candidate_ports.append(SINGLE_INSTANCE_PORT)

    for port in candidate_ports:
        try:
            with socket_mod.socket(socket_mod.AF_INET, socket_mod.SOCK_STREAM) as s:
                s.settimeout(1.0)
                s.connect((SINGLE_INSTANCE_HOST, port))
                s.sendall(SINGLE_INSTANCE_RESTORE_MSG)
            return
        except Exception:
            continue

    if platform_mod.system().lower() == "windows":
        try:
            import ctypes
            hwnd = ctypes.windll.user32.FindWindowW(None, APP_TITLE)
            if hwnd:
                ctypes.windll.user32.ShowWindow(hwnd, 9)
                ctypes.windll.user32.SetForegroundWindow(hwnd)
        except Exception:
            pass


def setup_single_instance(
    on_restore_callback: Optional[Callable[[], None]] = None,
    data_dir: Optional[Path] = None,
    port_file: Optional[Path] = None,
    platform_mod: Any = platform,
    socket_mod: Any = socket,
    signal_fn: Optional[Callable[[], None]] = None,
) -> Tuple[bool, Optional[SingleInstanceGuard]]:
    """Garantiza instancia única usando CreateMutexW en Windows (o flock en POSIX) + IPC loopback."""
    dd = data_dir if data_dir is not None else DATA_DIR
    pf = port_file if port_file is not None else SINGLE_INSTANCE_PORT_FILE
    notify = signal_fn or (lambda: signal_existing_instance(pf, platform_mod, socket_mod))

    is_windows = platform_mod.system().lower() == "windows"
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
            if handle and last_err == 183:  # ERROR_ALREADY_EXISTS
                try:
                    ctypes.windll.kernel32.CloseHandle(handle)
                except Exception:
                    pass
                notify()
                return False, None
            if handle:
                mutex_handle = handle
        except Exception:
            mutex_handle = None
    else:
        try:
            import fcntl
            dd.mkdir(parents=True, exist_ok=True)
            fh = open(dd / "kestrelwol.lock", "w", encoding="utf-8")
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                posix_lock_file = fh
            except BlockingIOError:
                fh.close()
                notify()
                return False, None
        except Exception:
            pass

    lock_socket: Optional[socket.socket] = None
    port_file_used: Optional[Path] = None
    try:
        sock = socket_mod.socket(socket_mod.AF_INET, socket_mod.SOCK_STREAM)
        sock.bind((SINGLE_INSTANCE_HOST, 0))
        sock.listen(5)
        ephemeral_port = int(sock.getsockname()[1])
        lock_socket = sock
        try:
            dd.mkdir(parents=True, exist_ok=True)
            pf.write_text(str(ephemeral_port), encoding="utf-8")
            port_file_used = pf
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


def acquire_daemon_lock(
    daemon_lock_file: Optional[Path] = None,
    engine_lock_file: Optional[Path] = None,
    platform_mod: Any = platform,
) -> Optional[Any]:
    """Adquiere Mutex exclusivo para `--daemon` y crea daemon.lock / engine.lock."""
    dlf = daemon_lock_file if daemon_lock_file is not None else DAEMON_LOCK_FILE
    elf = engine_lock_file if engine_lock_file is not None else ENGINE_LOCK_FILE
    if platform_mod.system().lower() == "windows":
        import ctypes
        import ctypes.wintypes as wt

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
        kernel32.CreateMutexW.restype = wt.HANDLE
        kernel32.CloseHandle.argtypes = [wt.HANDLE]
        kernel32.CloseHandle.restype = wt.BOOL
        handle = kernel32.CreateMutexW(None, False, DAEMON_MUTEX_NAME)
        if not handle:
            return None
        if ctypes.get_last_error() == 183:
            kernel32.CloseHandle(handle)
            return None
        try:
            dlf.parent.mkdir(parents=True, exist_ok=True)
            dlf.write_text(str(os.getpid()), encoding="utf-8")
            elf.write_text(str(os.getpid()), encoding="utf-8")
        except Exception:
            pass
        return handle
    try:
        import fcntl
        dlf.parent.mkdir(parents=True, exist_ok=True)
        fh = open(dlf, "w", encoding="utf-8")
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        fh.write(str(os.getpid()))
        fh.flush()
        try:
            elf.write_text(str(os.getpid()), encoding="utf-8")
        except Exception:
            pass
        return fh
    except Exception:
        return None


def release_daemon_lock(
    handle: Any,
    daemon_lock_file: Optional[Path] = None,
    engine_lock_file: Optional[Path] = None,
    platform_mod: Any = platform,
) -> None:
    if not handle:
        return
    dlf = daemon_lock_file if daemon_lock_file is not None else DAEMON_LOCK_FILE
    elf = engine_lock_file if engine_lock_file is not None else ENGINE_LOCK_FILE
    if platform_mod.system().lower() == "windows":
        try:
            import ctypes
            import ctypes.wintypes as wt
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CloseHandle.argtypes = [wt.HANDLE]
            k32.CloseHandle.restype = wt.BOOL
            k32.CloseHandle(handle)
        except Exception:
            pass
    else:
        try:
            handle.close()
        except Exception:
            pass
    for lf in (dlf, elf):
        try:
            if lf.exists():
                lf.unlink()
        except Exception:
            pass


def is_daemon_running(
    daemon_lock_file: Optional[Path] = None,
    engine_lock_file: Optional[Path] = None,
    platform_mod: Any = platform,
) -> bool:
    """Comprueba sin bloquear si `--daemon` posee el mutex/lock exclusivo."""
    if platform_mod.system().lower() == "windows":
        try:
            import ctypes
            import ctypes.wintypes as wt
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenMutexW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
            kernel32.OpenMutexW.restype = wt.HANDLE
            kernel32.CloseHandle.argtypes = [wt.HANDLE]
            kernel32.CloseHandle.restype = wt.BOOL
            handle = kernel32.OpenMutexW(0x00100000, False, DAEMON_MUTEX_NAME)
            if handle:
                kernel32.CloseHandle(handle)
                return True
            return False
        except Exception:
            return False
    dlf = daemon_lock_file if daemon_lock_file is not None else DAEMON_LOCK_FILE
    elf = engine_lock_file if engine_lock_file is not None else ENGINE_LOCK_FILE
    return dlf.exists() or elf.exists()


def cleanup_stale_locks(
    data_dir: Optional[Path] = None,
    daemon_active: Optional[bool] = None,
    platform_mod: Any = platform,
) -> int:
    """Elimina archivos *.lock huérfanos en data/ que ningún proceso mantiene abiertos."""
    target_dir = data_dir if data_dir is not None else DATA_DIR
    if not target_dir.exists():
        return 0
    active = is_daemon_running(platform_mod=platform_mod) if daemon_active is None else daemon_active
    removed = 0
    is_win = platform_mod.system().lower() == "windows"
    for lock_file in list(target_dir.glob("*.lock")):
        if active and lock_file.name in ("daemon.lock", "engine.lock"):
            continue
        fh = None
        can_remove = False
        try:
            fh = open(lock_file, "a+b")
            fh.seek(0, os.SEEK_END)
            if fh.tell() == 0:
                fh.write(b"0")
                fh.flush()
            if is_win:
                import msvcrt
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                can_remove = True
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                can_remove = True
        except OSError:
            can_remove = False
        finally:
            if fh is not None:
                try:
                    fh.close()
                except Exception:
                    pass
        if can_remove:
            try:
                lock_file.unlink()
                removed += 1
            except OSError:
                pass
    return removed


@contextmanager
def interprocess_file_lock(lock_path: Path, timeout: float = 3.0, platform_mod: Any = platform):
    """Lock entre procesos (GUI <-> --daemon) usando msvcrt.locking o fcntl.flock."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = None
    locked = False
    try:
        fh = open(lock_path, "a+b")
        fh.seek(0, os.SEEK_END)
        if fh.tell() == 0:
            fh.write(b"0")
            fh.flush()
        deadline = time.monotonic() + max(0.2, float(timeout))
        is_win = platform_mod.system().lower() == "windows"
        while True:
            try:
                if is_win:
                    import msvcrt
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.05)
        yield locked
    finally:
        if fh is not None:
            if locked:
                try:
                    if platform_mod.system().lower() == "windows":
                        import msvcrt
                        fh.seek(0)
                        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except Exception:
                    pass
            try:
                fh.close()
            except Exception:
                pass
