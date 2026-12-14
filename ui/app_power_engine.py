"""
Motor de Encendido, Watchdog, Monitorización y Coordinación Daemon (ui/app_power_engine.py)
KestrelWOL - CustomTkinter
"""

from tkinter import messagebox
from typing import Any, Dict, List, Optional

from core.events import safe_gui_dispatch
from services import SystemService
from ui.views.modals import SafetyConfirmModal


class PowerEngineMixin:
    """Gestiona envíos WoL individuales/escalonados, eventos del monitor, salud WoL y daemon polling."""

    def handle_wake_device(self, machine: Dict[str, Any]) -> None:
        ok, _ = self.wol_service.wake_single(machine)
        if ok and hasattr(self, "monitor_service"):
            self.monitor_service.track_power_transition(machine, expected_status="online")

    def handle_wake_all(self) -> None:
        if not self.machines:
            messagebox.showinfo("Wake on LAN", "No hay dispositivos registrados en el panel.", parent=self)
            return
        targets = list(self.machines)
        if self.storage_service.is_safety_confirm_skipped():
            self._execute_staggered_wake(targets)
            return
        SafetyConfirmModal(
            self,
            targets=targets,
            scope_title=f"todos los equipos ({len(targets)})",
            on_confirm=self._execute_staggered_wake,
            on_skip_future=self._on_skip_safety_confirm,
        )

    def handle_wake_zone(self, zone_name: str) -> None:
        if zone_name == "Todos":
            targets = list(self.machines)
        else:
            targets = [m for m in self.machines if m.get("zone", "").lower() == zone_name.lower()]
        if not targets:
            messagebox.showinfo("Wake on LAN", "No hay dispositivos en esta selección.", parent=self)
            return
        if self.storage_service.is_safety_confirm_skipped():
            self._execute_staggered_wake(targets)
            return
        SafetyConfirmModal(
            self,
            targets=targets,
            scope_title=f"los equipos de '{zone_name}' ({len(targets)})",
            on_confirm=self._execute_staggered_wake,
            on_skip_future=self._on_skip_safety_confirm,
        )

    def _on_skip_safety_confirm(self) -> None:
        user = "admin" if SystemService.is_admin() else "operator"
        self.storage_service.set_safety_confirm_skipped(True, operator_user=user)
        self.audit_service.log(
            "SAFETY_CONFIRM_DISABLED",
            status="WARNING",
            details="El operador desactivó el aviso previo al encendido masivo ('No me avises más')",
        )

    def _on_restore_safety_confirm(self) -> None:
        user = "admin" if SystemService.is_admin() else "operator"
        self.storage_service.set_safety_confirm_skipped(False, operator_user=user)
        self.audit_service.log(
            "SAFETY_CONFIRM_RESTORED", status="SUCCESS", details="El operador reactivó el aviso previo al encendido masivo"
        )

    def _execute_staggered_wake(self, targets: List[Dict[str, Any]]) -> None:
        def _on_each_wake(_sent: int, _total: int, machine: Dict[str, Any]) -> None:
            if hasattr(self, "monitor_service"):
                self.monitor_service.track_power_transition(machine, expected_status="online")

        self.wol_service.wake_staggered_async(
            targets=targets,
            on_progress=_on_each_wake,
            all_machines=self.machines,
        )

    def handle_power_action_sent(self, machine: Dict[str, Any], action_type: str) -> None:
        if not hasattr(self, "monitor_service"):
            return
        if action_type == "shutdown":
            self.monitor_service.track_power_transition(machine, expected_status="offline")
        elif action_type == "reboot":
            self.monitor_service.track_power_transition(machine, expected_status="online", initial_delay_seconds=10.0)

    def _on_monitor_status_change(self, machine: Dict[str, Any], status: str) -> None:
        self._machine_statuses[self._status_cache_key(machine)] = status
        safe_gui_dispatch(self, self._apply_monitor_status_ui, machine.get("ip"), machine.get("mac"), status)

    def _apply_monitor_status_ui(self, ip: Optional[str], mac: Optional[str], status: str) -> None:
        self.device_grid_view.update_device_status(ip, mac, status)
        if self._status_filter != "Todos" or self._sort_mode == "Estado":
            self._render_filtered_grid()

    def _on_monitor_mac_mismatch(self, machine: Dict[str, Any], detected_mac: str) -> None:
        safe_gui_dispatch(self, self.device_grid_view.update_device_mac_mismatch, machine.get("ip"), machine.get("mac"), detected_mac)

    def _on_monitor_wol_health(self, machine: Dict[str, Any], health: Dict[str, Any]) -> None:
        safe_gui_dispatch(self, self.device_grid_view.update_device_wol_health, machine.get("ip"), machine.get("mac"), health)

    def _on_watchdog_wake(self, machine: Dict[str, Any], attempt: int, max_retries: int) -> None:
        ok, _ = self.wol_service.wake_single(machine)
        if ok and hasattr(self, "monitor_service"):
            self.monitor_service.track_power_transition(machine, expected_status="online")

    def _schedule_daemon_poll(self) -> None:
        if self._is_closing:
            return
        self._daemon_poll_job = self.after(15000, self._poll_daemon_state)

    def _poll_daemon_state(self) -> None:
        self._daemon_poll_job = None
        if self._is_closing or not self.winfo_exists():
            return
        active = SystemService.is_background_engine_active()
        if active != self._daemon_active:
            self._daemon_active = active
            self.header_view.set_daemon_mode(active)
            if active:
                self.scheduler_service.stop()
                self.monitor_service.set_watchdog_callback(None)
                self.audit_service.log(
                    "GUI_DAEMON_CLIENT_MODE",
                    status="INFO",
                    details="Daemon detectado en ejecución: Scheduler y Watchdog delegados al servicio",
                )
            else:
                self.monitor_service.set_watchdog_callback(self._on_watchdog_wake)
                self.scheduler_service.start()
                self.audit_service.log(
                    "GUI_LOCAL_ENGINE_ACTIVE",
                    status="INFO",
                    details="Daemon detenido: la GUI reasume Scheduler y Watchdog locales",
                )
        self._schedule_daemon_poll()
