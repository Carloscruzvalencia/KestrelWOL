"""
Orquestador Principal de la Aplicación (ui/app.py)
KestrelWOL - CustomTkinter

Delega las responsabilidades por dominio en mixins especializados:
- `ui/app_kiosk_controller.py`: Modo Kiosco/Operador con PIN PBKDF2 y backoff.
- `ui/app_device_actions.py`: CRUD de equipos, CSV, RDP/SSH y diálogos modales.
- `ui/app_power_engine.py`: Encendido WoL, monitorización, Watchdog y polling del daemon.
"""

import threading
import tkinter as tk
from typing import Any, Dict, List, Optional
import customtkinter as ctk

from core.config import (
    APP_TITLE,
    ASSETS_DIR,
    BG_DARK,
    WINDOW_DEFAULT_SIZE,
    WINDOW_MIN_HEIGHT,
    WINDOW_MIN_WIDTH,
)
from core.events import safe_gui_dispatch
from services import (
    AuditService,
    MonitorService,
    ScannerService,
    SchedulerService,
    StorageService,
    SystemService,
    TrayService,
    WolService,
)
from ui.app_device_actions import DeviceActionsMixin
from ui.app_kiosk_controller import KioskControllerMixin
from ui.app_power_engine import PowerEngineMixin
from ui.views import (
    DeviceAddView,
    DeviceGridView,
    HeaderView,
    ZoneToolbarView,
)
from ui.views.modals import LegalTermsModal


class WakeOnLanApp(ctk.CTk, KioskControllerMixin, DeviceActionsMixin, PowerEngineMixin):
    """Ventana principal y orquestador de vistas y servicios."""

    def __init__(self):
        super().__init__()

        ctk.set_appearance_mode("Dark")
        ctk.set_default_color_theme("blue")

        self.title(APP_TITLE)
        self.geometry(WINDOW_DEFAULT_SIZE)
        self.minsize(WINDOW_MIN_WIDTH, WINDOW_MIN_HEIGHT)
        self.configure(fg_color=BG_DARK)
        self._apply_window_icon()

        self.storage_service = StorageService()
        self.audit_service = AuditService()
        self._preferred_interface_ip = self.storage_service.get_preferred_interface()
        self.wol_service = WolService(
            audit_service=self.audit_service,
            default_interface_ip=self._preferred_interface_ip,
        )
        self.scanner_service = ScannerService(storage_service=self.storage_service)
        self.tray_service = TrayService(
            on_restore=self.bring_to_front,
            on_quit=lambda: safe_gui_dispatch(self, self._handle_tray_quit),
            app_title=APP_TITLE,
        )

        self.machines: List[Dict[str, Any]] = []
        self.selected_zone: str = "Todos"
        self._search_query: str = ""
        self._status_filter: str = "Todos"
        self._sort_mode: str = "Manual"
        self._machine_statuses: Dict[str, str] = {}
        self._is_closing: bool = False
        self._topmost_job: Optional[str] = None
        self._daemon_poll_job: Optional[str] = None
        self._daemon_active: bool = False

        self._build_layout()

        self.bind("<Control-f>", self._on_shortcut_search)
        self.bind("<Control-F>", self._on_shortcut_search)
        self.bind("<Delete>", self._on_shortcut_delete)

        self._init_services()
        self.protocol("WM_DELETE_WINDOW", self._handle_window_close)

    def _apply_window_icon(self) -> None:
        ico_path = ASSETS_DIR / "kestrelwol.ico"
        if ico_path.exists():
            try:
                self.iconbitmap(default=str(ico_path))
            except Exception:
                try:
                    self.iconbitmap(str(ico_path))
                except Exception:
                    pass
        png_path = ASSETS_DIR / "logo-icon.png"
        if png_path.exists():
            try:
                self._window_icon_img = tk.PhotoImage(file=str(png_path))
                self.iconphoto(True, self._window_icon_img)
            except Exception:
                pass

    def _build_layout(self) -> None:
        self.header_view = HeaderView(
            self,
            on_open_terms=self.open_legal_terms,
            on_open_audit=self.open_audit_viewer,
            on_open_diagnostic=self.open_wol_diagnostic,
            on_toggle_kiosk=self.handle_toggle_kiosk,
            on_wake_all=self.handle_wake_all,
            on_import_csv=self.handle_import_csv,
            on_export_csv=self.handle_export_csv,
        )
        self.header_view.pack(fill=tk.X, padx=16, pady=(12, 6))

        self.device_add_view = DeviceAddView(
            self,
            get_zones_callback=self.storage_service.get_existing_zones,
            on_add_device=self.handle_add_device,
            on_open_scanner=self.open_network_scanner,
        )
        self.device_add_view.pack(fill=tk.X, padx=16, pady=(0, 6))

        self.zone_toolbar_view = ZoneToolbarView(
            self,
            on_zone_selected=self.handle_zone_selected,
            on_wake_zone=self.handle_wake_zone,
            on_toggle_network=self.handle_toggle_network,
            on_toggle_tray=self.handle_toggle_tray,
            on_search_changed=self.handle_search_changed,
            on_status_filter_changed=self.handle_status_filter_changed,
            on_sort_changed=self.handle_sort_changed,
            on_interface_changed=self.handle_interface_changed,
            minimize_to_tray_enabled=self.storage_service.is_minimize_to_tray_on_close(),
            network_interfaces=SystemService.get_network_interfaces(),
            selected_interface_ip=self._preferred_interface_ip,
        )
        self.zone_toolbar_view.pack(fill=tk.X, padx=16, pady=(0, 8))

        self.device_grid_view = DeviceGridView(
            self,
            on_wake_device=self.handle_wake_device,
            on_edit_device=self.handle_edit_device,
            on_delete_device=self.handle_delete_device,
            on_schedule_device=self.handle_schedule_device,
            on_remote_control_device=self.handle_remote_control_device,
            on_launch_rdp=self.handle_launch_rdp,
            on_launch_ssh=self.handle_launch_ssh,
            on_power_action=self.handle_power_action_sent,
            on_move_card=self.handle_move_card,
            on_reorder_drop=self.handle_reorder_drop,
            on_update_mac=self.handle_update_mac,
        )
        self.device_grid_view.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=16, pady=(0, 14))

    def _init_services(self) -> None:
        SystemService.cleanup_stale_locks()

        self.machines = self.storage_service.load_machines()
        self.refresh_ui()

        if not self.storage_service.is_terms_accepted():
            self.after(150, lambda: LegalTermsModal(self, is_first_run=True, on_accept=self._on_terms_accepted))

        daemon_active = SystemService.is_background_engine_active()
        self._daemon_active = daemon_active
        self.header_view.set_daemon_mode(daemon_active)

        self.monitor_service = MonitorService(
            on_status_change=self._on_monitor_status_change,
            audit_service=self.audit_service,
            on_mac_mismatch=self._on_monitor_mac_mismatch,
            on_wol_health=self._on_monitor_wol_health,
            on_watchdog_wake=None if daemon_active else self._on_watchdog_wake,
        )
        self.monitor_service.set_machines(self.machines)
        self.monitor_service.start()

        if self.storage_service.is_kiosk_mode_enabled():
            self._apply_kiosk_ui(True)

        self.scheduler_service = SchedulerService(
            on_trigger_wake=self.handle_wake_device,
            audit_service=self.audit_service,
        )
        self.scheduler_service.set_machines(self.machines)
        if daemon_active:
            self.audit_service.log(
                "GUI_DAEMON_CLIENT_MODE",
                status="INFO",
                details="Servicio --daemon activo detectado: GUI en modo cliente visual (Scheduler y Watchdog delegados al daemon)",
            )
        else:
            self.scheduler_service.start()

        self._schedule_daemon_poll()
        threading.Thread(target=self._run_background_startup_checks, daemon=True).start()

    def _run_background_startup_checks(self) -> None:
        try:
            if SystemService.is_admin():
                self.audit_service.log(
                    "STARTUP",
                    status="WARNING",
                    details="App iniciada con privilegios de Administrador (se recomienda usuario estándar)",
                )
            else:
                self.audit_service.log(
                    "STARTUP",
                    status="SUCCESS",
                    details="App iniciada correctamente en modo usuario estándar (Mínimo Privilegio)",
                )
        except Exception:
            pass

    @staticmethod
    def _status_cache_key(machine: Dict[str, Any]) -> str:
        mac = (machine.get("mac") or "").replace("-", ":").lower()
        return mac or machine.get("ip", "")

    @staticmethod
    def _ip_sort_key(ip_str: str) -> tuple:
        try:
            return tuple(int(p) for p in ip_str.strip().split("."))
        except Exception:
            return (999, 999, 999, 999)

    def _render_filtered_grid(self) -> None:
        query = self._search_query.strip().lower()
        status_filter = self._status_filter

        displayed: List[Dict[str, Any]] = []
        for m in self.machines:
            if self.selected_zone != "Todos" and m.get("zone", "").lower() != self.selected_zone.lower():
                continue
            if query:
                haystack = " ".join(str(m.get(k, "")) for k in ("name", "ip", "mac", "zone")).lower()
                if query not in haystack:
                    continue
            st = self._machine_statuses.get(self._status_cache_key(m), "pending")
            if status_filter == "Online" and st != "online":
                continue
            if status_filter == "Offline" and st != "offline":
                continue
            if status_filter == "Alerta" and st not in ("error", "boot_failed", "shutdown_failed", "shutting_down"):
                continue
            displayed.append(m)

        if self._sort_mode == "Nombre":
            displayed.sort(key=lambda m: str(m.get("name", "")).lower())
        elif self._sort_mode == "IP":
            displayed.sort(key=lambda m: self._ip_sort_key(str(m.get("ip", ""))))
        elif self._sort_mode == "Estado":
            order_rank = {
                "online": 0, "booting": 1, "shutting_down": 2,
                "boot_failed": 3, "shutdown_failed": 3, "error": 3, "pending": 4, "offline": 5,
            }
            displayed.sort(
                key=lambda m: (
                    order_rank.get(self._machine_statuses.get(self._status_cache_key(m), "pending"), 4),
                    str(m.get("name", "")).lower(),
                )
            )
        self.device_grid_view.render_devices(displayed, status_map=self._machine_statuses)

    def refresh_ui(self) -> None:
        zone_counts: Dict[str, int] = {"Todos": len(self.machines)}
        for m in self.machines:
            c_zone = self.storage_service.canonicalize_zone(m.get("zone", "General"), self.machines)
            m["zone"] = c_zone
            zone_counts[c_zone] = zone_counts.get(c_zone, 0) + 1

        all_zones = ["Todos"] + sorted([k for k in zone_counts if k != "Todos"], key=lambda s: s.lower())
        if not any(z.lower() == self.selected_zone.lower() for z in all_zones):
            self.selected_zone = "Todos"

        self.zone_toolbar_view.render_zones(all_zones, zone_counts, self.selected_zone)
        self._render_filtered_grid()

        if hasattr(self, "monitor_service"):
            self.monitor_service.set_machines(self.machines)
        if hasattr(self, "scheduler_service"):
            self.scheduler_service.set_machines(self.machines)

    def handle_zone_selected(self, zone_name: str) -> None:
        self.selected_zone = zone_name
        self.refresh_ui()

    def handle_search_changed(self, query: str) -> None:
        self._search_query = query
        self._render_filtered_grid()

    def handle_status_filter_changed(self, status_name: str) -> None:
        self._status_filter = status_name
        self._render_filtered_grid()

    def handle_sort_changed(self, sort_mode: str) -> None:
        self._sort_mode = sort_mode
        self._render_filtered_grid()

    def _on_terms_accepted(self) -> None:
        user = SystemService.is_admin() and "admin" or "operator"
        self.storage_service.save_terms_accepted(operator_user=user)
        self.audit_service.log("TERMS_ACCEPTED", status="SUCCESS")

    def bring_to_front(self) -> None:
        if hasattr(self, "tray_service"):
            self.tray_service.stop()
        safe_gui_dispatch(self, self._restore_window)

    def _restore_window(self) -> None:
        if not self.winfo_exists():
            return
        self.deiconify()
        self.state("normal")
        self.lift()
        self.focus_force()
        self.attributes("-topmost", True)
        if self._topmost_job is not None:
            try:
                self.after_cancel(self._topmost_job)
            except Exception:
                pass
        self._topmost_job = self.after(200, self._clear_topmost)

    def _clear_topmost(self) -> None:
        self._topmost_job = None
        if self.winfo_exists() and not self._is_closing:
            try:
                self.attributes("-topmost", False)
            except Exception:
                pass

    def minimize_to_tray(self) -> None:
        self.withdraw()
        if hasattr(self, "tray_service"):
            self.tray_service.start()

    def on_close(self) -> None:
        if self._is_closing:
            return
        self._is_closing = True

        for job_attr in ("_topmost_job", "_daemon_poll_job"):
            job_id = getattr(self, job_attr, None)
            if job_id is not None:
                try:
                    self.after_cancel(job_id)
                except Exception:
                    pass
                setattr(self, job_attr, None)

        for svc_attr in ("wol_service", "scanner_service", "tray_service", "monitor_service", "scheduler_service"):
            if hasattr(self, svc_attr):
                try:
                    getattr(self, svc_attr).stop()
                except Exception:
                    pass

        if hasattr(self, "device_grid_view"):
            try:
                self.device_grid_view.cancel_pending_jobs()
            except Exception:
                pass

        for fn in (self.quit, self.destroy):
            try:
                fn()
            except Exception:
                pass
