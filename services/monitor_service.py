"""
Servicio de Monitorización de Estado de Equipos (services/monitor_service.py)
KestrelWOL - Arquitectura Offline-First
"""

from datetime import datetime
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from core.config import (
    ACTION_VERIFY_POLL_SECONDS,
    ACTION_VERIFY_TIMEOUT_SECONDS,
    MONITOR_INTERVAL_SECONDS,
    MONITOR_ITEM_SLEEP_SECONDS,
)
from services.audit_service import AuditService
from services.system_service import SystemService
from services.wol_diagnostic_service import WolDiagnosticService


class MonitorService:
    """
    Worker en segundo plano para monitorización no invasiva de conectividad de equipos
    y verificación post-acción (ARRANCANDO... / APAGANDO... / FALLO ARRANQUE / FALLO APAGADO).
    Totalmente desacoplado de la interfaz gráfica.
    """

    def __init__(
        self,
        on_status_change: Optional[Callable[[Dict[str, Any], str], None]] = None,
        audit_service: Optional[AuditService] = None,
        on_mac_mismatch: Optional[Callable[[Dict[str, Any], str], None]] = None,
        on_wol_health: Optional[Callable[[Dict[str, Any], Dict[str, Any]], None]] = None,
        on_watchdog_wake: Optional[Callable[[Dict[str, Any], int, int], None]] = None,
    ):
        self._on_status_change = on_status_change
        self._on_mac_mismatch = on_mac_mismatch
        self._on_wol_health = on_wol_health
        self._on_watchdog_wake = on_watchdog_wake
        self._audit = audit_service or AuditService()
        self._machines: List[Dict[str, Any]] = []
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None
        # Seguimiento de transiciones activas y fallos persistentes por key de máquina
        self._active_transitions: Dict[str, int] = {}
        self._sticky_failures: Dict[str, str] = {}
        self._transition_seq: int = 0
        # Estado del Watchdog inteligente y caché de salud WoL
        self._watchdog_attempts: Dict[str, int] = {}
        self._watchdog_last_try: Dict[str, float] = {}
        self._watchdog_exhausted: set = set()
        self._wol_health_last_check: Dict[str, float] = {}

    @staticmethod
    def is_in_quiet_window(
        start_hhmm: Optional[str],
        end_hhmm: Optional[str],
        now: Optional[datetime] = None,
    ) -> bool:
        """Devuelve True si `now` está dentro del horario de cierre configurado (soporta cruces de medianoche)."""
        if not start_hhmm or not end_hhmm:
            return False
        try:
            sh, sm = (int(x) for x in start_hhmm.strip().split(":"))
            eh, em = (int(x) for x in end_hhmm.strip().split(":"))
            cur = now or datetime.now()
            cur_min = cur.hour * 60 + cur.minute
            start_min = sh * 60 + sm
            end_min = eh * 60 + em
            if start_min == end_min:
                return False
            if start_min < end_min:
                return start_min <= cur_min < end_min
            return cur_min >= start_min or cur_min < end_min
        except Exception:
            return False

    def _evaluate_watchdog(self, key: str, machine: Dict[str, Any], status: str) -> None:
        """Reenvía hasta N Magic Packets si un equipo crítico con watchdog cae fuera de su horario de cierre."""
        if not machine.get("watchdog_enabled") or not self._on_watchdog_wake:
            return
        if status == "online":
            self._watchdog_attempts.pop(key, None)
            self._watchdog_last_try.pop(key, None)
            self._watchdog_exhausted.discard(key)
            return
        if status != "offline":
            return
        if self.is_in_quiet_window(machine.get("watchdog_quiet_start"), machine.get("watchdog_quiet_end")):
            return

        max_retries = max(1, min(int(machine.get("watchdog_max_retries") or 3), 10))
        cooldown = max(10.0, float(machine.get("watchdog_cooldown_sec") or 60.0))
        now_ts = time.monotonic()
        attempts = self._watchdog_attempts.get(key, 0)
        last_ts = self._watchdog_last_try.get(key, 0.0)

        if attempts >= max_retries:
            if key not in self._watchdog_exhausted:
                self._watchdog_exhausted.add(key)
                self._audit.log(
                    "WATCHDOG_EXHAUSTED",
                    target_name=machine.get("name", "N/A"),
                    ip=machine.get("ip") or "N/A",
                    mac=machine.get("mac") or "N/A",
                    status="FAILURE",
                    details=f"Watchdog agotado tras {max_retries} intentos sin recuperar estado ONLINE",
                )
            return

        if attempts > 0 and (now_ts - last_ts) < cooldown:
            return

        next_attempt = attempts + 1
        self._watchdog_attempts[key] = next_attempt
        self._watchdog_last_try[key] = now_ts
        self._audit.log(
            "WATCHDOG_WAKE",
            target_name=machine.get("name", "N/A"),
            ip=machine.get("ip") or "N/A",
            mac=machine.get("mac") or "N/A",
            status="WARNING",
            details=f"Caída inesperada detectada; intento automático {next_attempt}/{max_retries}",
        )
        self._on_watchdog_wake(machine, next_attempt, max_retries)

    @staticmethod
    def _machine_key(machine: Dict[str, Any]) -> str:
        mac = (machine.get("mac") or "").replace("-", ":").strip().lower()
        ip = (machine.get("ip") or "").strip()
        return mac or ip or machine.get("name", "unknown")

    def set_machines(self, machines: List[Dict[str, Any]]) -> None:
        """Actualiza la lista de máquinas a monitorizar de forma thread-safe."""
        with self._lock:
            self._machines = list(machines)

    def set_callback(self, callback: Callable[[Dict[str, Any], str], None]) -> None:
        """Asigna o actualiza el callback que recibirá las actualizaciones de estado."""
        self._on_status_change = callback

    def set_watchdog_callback(self, callback: Optional[Callable[[Dict[str, Any], int, int], None]]) -> None:
        """Activa o delega dinámicamente el Watchdog (None cuando --daemon está activo)."""
        with self._lock:
            self._on_watchdog_wake = callback

    def start(self) -> None:
        """Inicia el ciclo de monitorización en un hilo secundario daemon."""
        if self._worker_thread is not None and self._worker_thread.is_alive():
            return

        self._stop_event.clear()
        self._worker_thread = threading.Thread(target=self._loop, daemon=True)
        self._worker_thread.start()

    def stop(self) -> None:
        """Detiene de forma limpia el bucle de monitorización."""
        self._stop_event.set()
        if self._worker_thread and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=1.0)
            self._worker_thread = None

    def track_power_transition(
        self,
        machine: Dict[str, Any],
        expected_status: str = "online",
        timeout_seconds: float = ACTION_VERIFY_TIMEOUT_SECONDS,
        poll_seconds: float = ACTION_VERIFY_POLL_SECONDS,
        initial_delay_seconds: float = 0.0,
    ) -> None:
        """
        Inicia un seguimiento rápido post-acción tras pulsar Encender/Apagar/Reiniciar:
        - Muestra estado transitorio (`booting` -> ARRANCANDO... / `shutting_down` -> APAGANDO...).
        - Sondea cada `poll_seconds` hasta `timeout_seconds`.
        - Si no alcanza `expected_status` a tiempo, marca `boot_failed` (`FALLO ARRANQUE`) o
          `shutdown_failed` (`FALLO APAGADO`) en la tarjeta y en `audit.log`.
        """
        key = self._machine_key(machine)
        is_wake = (expected_status == "online")
        transient_status = "booting" if is_wake else "shutting_down"
        failure_status = "boot_failed" if is_wake else "shutdown_failed"

        with self._lock:
            self._transition_seq += 1
            token = self._transition_seq
            self._active_transitions[key] = token
            self._sticky_failures.pop(key, None)

        if self._on_status_change and not self._stop_event.is_set():
            self._on_status_change(machine, transient_status)

        def _verify_worker() -> None:
            ip = machine.get("ip")
            mac = machine.get("mac")
            name = machine.get("name", "N/A")

            if initial_delay_seconds > 0:
                if self._stop_event.wait(timeout=initial_delay_seconds):
                    return

            elapsed = 0.0
            confirmed = False

            while not self._stop_event.is_set():
                with self._lock:
                    if self._active_transitions.get(key) != token:
                        return  # Reemplazada por una acción más reciente

                current = SystemService.check_machine_status(ip, mac)
                if current == expected_status:
                    confirmed = True
                    break

                if elapsed >= timeout_seconds:
                    break

                step = min(poll_seconds, max(0.2, timeout_seconds - elapsed))
                if self._stop_event.wait(timeout=step):
                    return
                elapsed += step

            with self._lock:
                if self._active_transitions.get(key) != token:
                    return
                self._active_transitions.pop(key, None)
                if not confirmed:
                    self._sticky_failures[key] = failure_status

            if self._stop_event.is_set():
                return

            if confirmed:
                event_name = "WAKE_CONFIRMED" if is_wake else "SHUTDOWN_CONFIRMED"
                self._audit.log(
                    event_name,
                    target_name=name,
                    ip=ip or "N/A",
                    mac=mac or "N/A",
                    status="SUCCESS",
                    details=f"Confirmado estado '{expected_status}' en {elapsed:.1f}s",
                )
                if self._on_status_change:
                    self._on_status_change(machine, expected_status)
            else:
                event_name = "WAKE_TIMEOUT" if is_wake else "SHUTDOWN_TIMEOUT"
                label = "FALLO ARRANQUE" if is_wake else "FALLO APAGADO"
                self._audit.log(
                    event_name,
                    target_name=name,
                    ip=ip or "N/A",
                    mac=mac or "N/A",
                    status="FAILURE",
                    details=f"{label}: no alcanzó estado '{expected_status}' tras {int(timeout_seconds)}s",
                )
                if self._on_status_change:
                    self._on_status_change(machine, failure_status)

        threading.Thread(target=_verify_worker, daemon=True).start()

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            with self._lock:
                current_targets = list(self._machines)

            for machine in current_targets:
                if self._stop_event.is_set():
                    break

                key = self._machine_key(machine)
                with self._lock:
                    if key in self._active_transitions:
                        continue  # Transición post-acción en curso

                ip = machine.get("ip")
                mac = machine.get("mac")
                status = SystemService.check_machine_status(ip, mac)

                if self._stop_event.is_set():
                    break

                with self._lock:
                    if key in self._active_transitions:
                        continue
                    sticky = self._sticky_failures.get(key)
                    if sticky == "boot_failed":
                        if status == "online":
                            self._sticky_failures.pop(key, None)
                        else:
                            status = "boot_failed"
                    elif sticky == "shutdown_failed":
                        if status == "offline":
                            self._sticky_failures.pop(key, None)
                        else:
                            status = "shutdown_failed"

                if self._on_status_change:
                    self._on_status_change(machine, status)

                # Detección de cambio de MAC en ARP (ej. cambio de placa base o adaptador USB-Ethernet)
                if status == "online" and ip and mac and self._on_mac_mismatch:
                    detected_mac = SystemService.get_arp_mac_for_ip(ip)
                    stored_norm = mac.strip().replace("-", ":").upper()
                    if detected_mac and detected_mac != stored_norm:
                        self._on_mac_mismatch(machine, detected_mac)
                    elif detected_mac and detected_mac == stored_norm:
                        self._on_mac_mismatch(machine, "")

                # Verificador de Salud WoL pre-apagado (throttled cada 120s cuando está ONLINE)
                if status == "online" and ip and self._on_wol_health and machine.get("wol_health_check", True):
                    now_ts = time.monotonic()
                    if (now_ts - self._wol_health_last_check.get(key, 0.0)) >= 120.0:
                        self._wol_health_last_check[key] = now_ts
                        health = WolDiagnosticService.check_remote_wol_health(machine, timeout=3.5)
                        if health.get("status") in ("ready", "blocked"):
                            self._on_wol_health(machine, health)

                # Watchdog inteligente (despertar automático ante caída inesperada)
                self._evaluate_watchdog(key, machine, status)

                # Pausa interrumpible de 300 ms entre cada puesto para evitar picos de CPU
                if self._stop_event.wait(timeout=MONITOR_ITEM_SLEEP_SECONDS):
                    break

            # Espera no bloqueante entre ciclos completos respetando la parada inmediata
            self._stop_event.wait(timeout=MONITOR_INTERVAL_SECONDS)
