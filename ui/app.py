"""
Orquestador Principal de la Aplicación (ui/app.py)
KestrelWOL - CustomTkinter
"""

from pathlib import Path
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox
from typing import Any, Dict, List, Optional
import customtkinter as ctk

from core.config import (
    APP_TITLE,
    BASE_DIR,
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
from ui.views import (
    DeviceAddView,
    DeviceGridView,
    HeaderView,
    ZoneToolbarView,
)
from ui.views.modals import (
    AuditViewerModal,
    DeviceEditModal,
    IgnoredModal,
    LegalTermsModal,
    RemoteControlModal,
    SafetyConfirmModal,
    ScannerModal,
    ScheduleModal,
)


class WakeOnLanApp(ctk.CTk):
    """
    Ventana principal y orquestador del sistema:
    - Instancia e inyecta los servicios desacoplados.
    - Conecta las vistas mediante inversión de control (callbacks).
    - Despacha eventos multihilo hacia el Main Thread de forma segura.
    - Gestiona el ciclo de vida de los workers en segundo plano.
    """

    def __init__(self):
        super().__init__()

        # Configuración nativa de CustomTkinter
        ctk.set_appearance_mode("Dark")
        ctk.set_default_color_theme("blue")

        self.title(APP_TITLE)
        self.geometry(WINDOW_DEFAULT_SIZE)
        self.minsize(WINDOW_MIN_WIDTH, WINDOW_MIN_HEIGHT)
        self.configure(fg_color=BG_DARK)

        # 1. Inyección de Servicios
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
            on_quit=lambda: safe_gui_dispatch(self, self.on_close),
            app_title=APP_TITLE
        )

        # 2. Estado Operativo
        self.machines: List[Dict[str, Any]] = []
        self.selected_zone: str = "Todos"
        self._search_query: str = ""
        self._status_filter: str = "Todos"
        self._sort_mode: str = "Manual"
        self._machine_statuses: Dict[str, str] = {}
        self._is_closing: bool = False

        # 3. Construcción del Layout y Vistas
        self._build_layout()

        # Atajo Ctrl+F para enfocar búsqueda rápida
        self.bind("<Control-f>", lambda _e: self.zone_toolbar_view.focus_search())
        self.bind("<Control-F>", lambda _e: self.zone_toolbar_view.focus_search())

        # 4. Inicialización de Workers en Segundo Plano
        self._init_services()

        # 5. Protocolo al pulsar 'X' (minimiza a bandeja si está activado, o cierra todo)
        self.protocol("WM_DELETE_WINDOW", self._handle_window_close)

    def _build_layout(self) -> None:
        # A. Cabecera Superior
        self.header_view = HeaderView(
            self,
            on_open_terms=self.open_legal_terms,
            on_open_audit=self.open_audit_viewer,
            on_wake_all=self.handle_wake_all,
            on_import_csv=self.handle_import_csv,
            on_export_csv=self.handle_export_csv
        )
        self.header_view.pack(fill=tk.X, padx=16, pady=(12, 6))

        # B. Formulario de Alta
        self.device_add_view = DeviceAddView(
            self,
            get_zones_callback=self.storage_service.get_existing_zones,
            on_add_device=self.handle_add_device,
            on_open_scanner=self.open_network_scanner
        )
        self.device_add_view.pack(fill=tk.X, padx=16, pady=(0, 6))

        # C. Barra de Presets de Zonas, Búsqueda y Ordenación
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

        # D. Cuadrícula Scrollable de Dispositivos (Centro)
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
        )
        self.device_grid_view.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=16, pady=(0, 14))

    def _init_services(self) -> None:
        # Cargar máquinas iniciales de forma inmediata para permitir el encendido al instante
        self.machines = self.storage_service.load_machines()
        self.refresh_ui()

        # Comprobación de Primer Inicio (Términos)
        if not self.storage_service.is_terms_accepted():
            self.after(150, lambda: LegalTermsModal(self, is_first_run=True, on_accept=self._on_terms_accepted))

        # Configurar y arrancar Monitor Worker
        self.monitor_service = MonitorService(
            on_status_change=self._on_monitor_status_change,
            audit_service=self.audit_service,
        )
        self.monitor_service.set_machines(self.machines)
        self.monitor_service.start()

        # Configurar y arrancar Scheduler Worker
        self.scheduler_service = SchedulerService(
            on_trigger_wake=self.handle_wake_device,
            audit_service=self.audit_service
        )
        self.scheduler_service.set_machines(self.machines)
        self.scheduler_service.start()

        # Ejecutar comprobaciones del entorno en segundo plano sin bloquear el arranque
        threading.Thread(target=self._run_background_startup_checks, daemon=True).start()

    def _run_background_startup_checks(self) -> None:
        """Verifica privilegios y dependencias en segundo plano sin retrasar la GUI."""
        try:
            if SystemService.is_admin():
                self.audit_service.log(
                    "STARTUP",
                    status="WARNING",
                    details="App iniciada con privilegios de Administrador (se recomienda usuario estándar)"
                )
            else:
                self.audit_service.log(
                    "STARTUP",
                    status="SUCCESS",
                    details="App iniciada en espacio de usuario estándar (mínimo privilegio)"
                )
        except Exception:
            pass

        try:
            import wakeonlan  # noqa: F401
            import pystray  # noqa: F401
            import PIL  # noqa: F401
            import customtkinter  # noqa: F401
        except Exception as e:
            try:
                self.audit_service.log(
                    "DEPENDENCY_CHECK",
                    status="WARNING",
                    details=f"Dependencia faltante detectada en segundo plano: {e}"
                )
            except Exception:
                pass

    # --------------------------------------------------------------------------
    # GESTIÓN Y REFRESCADO DE LA INTERFAZ
    # --------------------------------------------------------------------------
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
        """Aplica zona, búsqueda instantánea, filtro de estado y ordenación a la cuadrícula."""
        query = self._search_query.strip().lower()
        status_filter = self._status_filter

        displayed: List[Dict[str, Any]] = []
        for m in self.machines:
            if self.selected_zone != "Todos" and m.get("zone", "").lower() != self.selected_zone.lower():
                continue

            if query:
                haystack = " ".join([
                    str(m.get("name", "")),
                    str(m.get("ip", "")),
                    str(m.get("mac", "")),
                    str(m.get("zone", "")),
                ]).lower()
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
                "online": 0,
                "booting": 1,
                "shutting_down": 2,
                "boot_failed": 3,
                "shutdown_failed": 3,
                "error": 3,
                "pending": 4,
                "offline": 5,
            }
            displayed.sort(
                key=lambda m: (
                    order_rank.get(self._machine_statuses.get(self._status_cache_key(m), "pending"), 4),
                    str(m.get("name", "")).lower(),
                )
            )

        self.device_grid_view.render_devices(displayed, status_map=self._machine_statuses)

    def refresh_ui(self) -> None:
        """Sincroniza todas las vistas con los datos actuales."""
        # 1. Contabilizar zonas con normalización canónica
        zone_counts: Dict[str, int] = {"Todos": len(self.machines)}
        for m in self.machines:
            c_zone = self.storage_service.canonicalize_zone(m.get("zone", "General"), self.machines)
            m["zone"] = c_zone
            zone_counts[c_zone] = zone_counts.get(c_zone, 0) + 1

        all_zones = ["Todos"] + sorted([k for k in zone_counts if k != "Todos"], key=lambda s: s.lower())

        # Validar selección actual
        if not any(z.lower() == self.selected_zone.lower() for z in all_zones):
            self.selected_zone = "Todos"

        # 2. Actualizar Barra de Presets
        self.zone_toolbar_view.render_zones(all_zones, zone_counts, self.selected_zone)

        # 3. Filtrar, ordenar y renderizar tarjetas
        self._render_filtered_grid()

        # 4. Sincronizar listas en los workers
        if hasattr(self, "monitor_service"):
            self.monitor_service.set_machines(self.machines)
        if hasattr(self, "scheduler_service"):
            self.scheduler_service.set_machines(self.machines)

    # --------------------------------------------------------------------------
    # EVENTOS DE USUARIO (ACTIONS)
    # --------------------------------------------------------------------------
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

    def handle_interface_changed(self, interface_ip: Optional[str]) -> None:
        """Actualiza y persiste la interfaz local (NIC) de salida para paquetes WoL."""
        self._preferred_interface_ip = interface_ip
        self.wol_service.set_default_interface(interface_ip)
        user = "admin" if SystemService.is_admin() else "operator"
        self.storage_service.set_preferred_interface(interface_ip, operator_user=user)
        self.audit_service.log(
            "NETWORK_INTERFACE_CHANGED",
            status="SUCCESS",
            details=f"Interfaz WoL configurada: {interface_ip or 'Auto (Física preferida)'}",
        )

    def handle_move_card(self, machine: Dict[str, Any], delta: int) -> None:
        """Mueve manualmente una tarjeta hacia adelante (-1) o atrás (+1) en machines.json."""
        idx = next((i for i, m in enumerate(self.machines) if m is machine), -1)
        if idx == -1:
            return
        new_idx = max(0, min(len(self.machines) - 1, idx + delta))
        if new_idx == idx:
            return
        item = self.machines.pop(idx)
        self.machines.insert(new_idx, item)
        self._sort_mode = "Manual"
        self.zone_toolbar_view.set_sort_mode("Manual")
        self.storage_service.save_machines(self.machines)
        self.refresh_ui()

    def handle_reorder_drop(self, source_machine: Dict[str, Any], target_machine: Dict[str, Any]) -> None:
        """Reordena tarjetas al soltar una cabecera arrastrada sobre otra tarjeta."""
        src_idx = next((i for i, m in enumerate(self.machines) if m is source_machine), -1)
        dst_idx = next((i for i, m in enumerate(self.machines) if m is target_machine), -1)
        if src_idx == -1 or dst_idx == -1 or src_idx == dst_idx:
            return
        item = self.machines.pop(src_idx)
        self.machines.insert(dst_idx, item)
        self._sort_mode = "Manual"
        self.zone_toolbar_view.set_sort_mode("Manual")
        self.storage_service.save_machines(self.machines)
        self.refresh_ui()

    def handle_add_device(self, device_data: Dict[str, str]) -> None:
        name = device_data["name"]
        ip = device_data["ip"]
        mac = device_data["mac"]
        raw_zone = device_data["zone"]

        if not name or not ip or not mac:
            messagebox.showwarning("Datos Incompletos", "Por favor completa Nombre, IP y MAC.", parent=self)
            return

        if not WolService.validate_ip(ip):
            messagebox.showerror("IP Inválida", f"La dirección IP '{ip}' no cumple con el formato IPv4 estándar.", parent=self)
            return

        if not WolService.validate_mac(mac):
            messagebox.showerror("MAC Inválida", f"La dirección MAC '{mac}' no tiene un formato válido.", parent=self)
            return

        canonical_zone = self.storage_service.canonicalize_zone(raw_zone, self.machines)
        new_device = {
            "name": name,
            "ip": ip,
            "mac": mac,
            "zone": canonical_zone
        }

        self.machines.append(new_device)
        self.storage_service.save_machines(self.machines)
        self.audit_service.log(
            "DEVICE_ADDED",
            target_name=name,
            ip=ip,
            mac=mac,
            status="SUCCESS",
            details=f"Zona: '{canonical_zone}'"
        )

        self.device_add_view.clear(keep_zone=canonical_zone)
        self.refresh_ui()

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
            on_skip_future=self._on_skip_safety_confirm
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
            on_skip_future=self._on_skip_safety_confirm
        )

    def _on_skip_safety_confirm(self) -> None:
        user = "admin" if SystemService.is_admin() else "operator"
        self.storage_service.set_safety_confirm_skipped(True, operator_user=user)
        self.audit_service.log(
            "SAFETY_CONFIRM_DISABLED",
            status="WARNING",
            details="El operador desactivó el aviso previo al encendido masivo ('No me avises más')"
        )

    def _on_restore_safety_confirm(self) -> None:
        user = "admin" if SystemService.is_admin() else "operator"
        self.storage_service.set_safety_confirm_skipped(False, operator_user=user)
        self.audit_service.log(
            "SAFETY_CONFIRM_RESTORED",
            status="SUCCESS",
            details="El operador reactivó el aviso previo al encendido masivo"
        )

    def _execute_staggered_wake(self, targets: List[Dict[str, Any]]) -> None:
        def _on_each_wake(_sent: int, _total: int, machine: Dict[str, Any]) -> None:
            if hasattr(self, "monitor_service"):
                self.monitor_service.track_power_transition(machine, expected_status="online")

        self.wol_service.wake_staggered_async(targets=targets, on_progress=_on_each_wake)

    def handle_power_action_sent(self, machine: Dict[str, Any], action_type: str) -> None:
        """Inicia la verificación post-acción tras ordenar apagado o reinicio."""
        if not hasattr(self, "monitor_service"):
            return
        if action_type == "shutdown":
            self.monitor_service.track_power_transition(machine, expected_status="offline")
        elif action_type == "reboot":
            self.monitor_service.track_power_transition(
                machine,
                expected_status="online",
                initial_delay_seconds=10.0,
            )

    def handle_edit_device(self, machine: Dict[str, Any]) -> None:
        idx = next((i for i, m in enumerate(self.machines) if m is machine), -1)
        if idx == -1:
            return

        def on_saved(updated_machine: Dict[str, Any]):
            updated_machine["zone"] = self.storage_service.canonicalize_zone(updated_machine["zone"], self.machines)
            self.machines[idx] = updated_machine
            self.storage_service.save_machines(self.machines)
            self.audit_service.log(
                "DEVICE_EDITED",
                target_name=updated_machine["name"],
                ip=updated_machine["ip"],
                mac=updated_machine["mac"],
                status="SUCCESS",
                details=f"Zona: '{updated_machine['zone']}'"
            )
            self.refresh_ui()

        DeviceEditModal(
            self,
            machine=machine,
            get_zones_callback=self.storage_service.get_existing_zones,
            on_save=on_saved
        )

    def handle_delete_device(self, machine: Dict[str, Any]) -> None:
        if messagebox.askyesno("Confirmar Eliminación", f"¿Eliminar el equipo '{machine.get('name')}'?", parent=self):
            self.audit_service.log(
                "DEVICE_DELETED",
                target_name=machine.get("name"),
                ip=machine.get("ip"),
                mac=machine.get("mac"),
                status="SUCCESS"
            )
            self.machines = [m for m in self.machines if m is not machine]
            self.storage_service.save_machines(self.machines)
            self.refresh_ui()

    def handle_schedule_device(self, machine: Dict[str, Any]) -> None:
        idx = next((i for i, m in enumerate(self.machines) if m is machine), -1)
        if idx == -1:
            return

        def on_saved(sched: Dict[str, Any]):
            self.machines[idx]["schedule"] = sched
            self.storage_service.save_machines(self.machines)
            self.refresh_ui()

        ScheduleModal(self, machine=machine, on_save_schedule=on_saved)

    # --------------------------------------------------------------------------
    # MODALES GENERALES
    # --------------------------------------------------------------------------
    def open_legal_terms(self) -> None:
        LegalTermsModal(
            self,
            is_first_run=False,
            safety_confirm_skipped=self.storage_service.is_safety_confirm_skipped(),
            on_restore_safety_prompt=self._on_restore_safety_confirm
        )

    def open_audit_viewer(self) -> None:
        AuditViewerModal(self, audit_service=self.audit_service)

    def open_network_scanner(self) -> None:
        ScannerModal(
            self,
            scanner_service=self.scanner_service,
            storage_service=self.storage_service,
            on_select_device=self.device_add_view.populate_from_scan,
            on_open_ignored=lambda: IgnoredModal(self, storage_service=self.storage_service)
        )

    def handle_remote_control_device(self, machine: Dict[str, Any]) -> None:
        RemoteControlModal(self, machine=machine, audit_service=self.audit_service)

    def handle_launch_rdp(self, machine: Dict[str, Any]) -> None:
        ip = machine.get("ip")
        if not ip:
            messagebox.showwarning("Aviso RDP", "El equipo no tiene una dirección IP asignada.")
            return
        ok, msg = SystemService.launch_rdp(ip)
        self.audit_service.log(
            "RDP_LAUNCH",
            host=machine.get("name"),
            ip=ip,
            mac=machine.get("mac"),
            status="SUCCESS" if ok else "ERROR",
            details=msg
        )
        if not ok:
            messagebox.showerror("Error RDP", msg)

    def handle_launch_ssh(self, machine: Dict[str, Any]) -> None:
        ip = machine.get("ip")
        if not ip:
            messagebox.showwarning("Aviso SSH", "El equipo no tiene una dirección IP asignada.")
            return
        ok, msg = SystemService.launch_ssh(
            ip,
            user=machine.get("ssh_user"),
            ssh_key=machine.get("ssh_key"),
        )
        self.audit_service.log(
            "SSH_LAUNCH",
            host=machine.get("name"),
            ip=ip,
            mac=machine.get("mac"),
            status="SUCCESS" if ok else "ERROR",
            details=msg
        )
        if not ok:
            messagebox.showerror("Error SSH", msg)

    def handle_import_csv(self) -> None:
        filepath_str = filedialog.askopenfilename(
            title="Seleccionar archivo CSV de inventario",
            filetypes=[("Archivos CSV (*.csv)", "*.csv"), ("Todos los archivos", "*.*")]
        )
        if not filepath_str:
            return
        added, updated, msg = self.storage_service.import_machines_from_csv(Path(filepath_str))
        self.audit_service.log(
            "CSV_IMPORT",
            status="SUCCESS" if (added > 0 or updated > 0) else "WARNING",
            details=f"{msg} (Archivo: {Path(filepath_str).name})"
        )
        if added > 0 or updated > 0:
            self.machines = self.storage_service.load_machines()
            if hasattr(self, "monitor_service"):
                self.monitor_service.set_machines(self.machines)
            if hasattr(self, "scheduler_service"):
                self.scheduler_service.set_machines(self.machines)
            self.refresh_ui()
            messagebox.showinfo("Importación Exitosa", msg)
        else:
            messagebox.showwarning("Aviso de Importación", msg)

    def handle_export_csv(self) -> None:
        filepath_str = filedialog.asksaveasfilename(
            title="Guardar inventario como CSV",
            defaultextension=".csv",
            initialfile="equipos_wol_export.csv",
            filetypes=[("Archivos CSV (*.csv)", "*.csv"), ("Todos los archivos", "*.*")]
        )
        if not filepath_str:
            return
        ok, msg = self.storage_service.export_machines_to_csv(Path(filepath_str))
        self.audit_service.log(
            "CSV_EXPORT",
            status="SUCCESS" if ok else "ERROR",
            details=f"{msg} (Archivo: {Path(filepath_str).name})"
        )
        if ok:
            messagebox.showinfo("Exportación Exitosa", msg)
        else:
            messagebox.showerror("Error al Exportar", msg)

    def handle_toggle_network(self) -> bool:
        """Alterna la visualización de IPs y MACs en toda la cuadrícula de dispositivos."""
        return self.device_grid_view.toggle_all_network_visibility()

    def handle_toggle_tray(self) -> bool:
        """Activa o desactiva la minimización a la bandeja al pulsar 'X'."""
        new_state = not self.storage_service.is_minimize_to_tray_on_close()
        user = "admin" if SystemService.is_admin() else "operator"
        self.storage_service.set_minimize_to_tray_on_close(new_state, operator_user=user)
        self.audit_service.log(
            "TRAY_CLOSE_POLICY",
            status="SUCCESS",
            details=f"Minimizar a bandeja al cerrar: {'ON' if new_state else 'OFF'}",
        )
        return new_state

    def _handle_window_close(self) -> None:
        """Distingue cerrar ventana hacia la bandeja vs. cierre completo de servicios."""
        if self.storage_service.is_minimize_to_tray_on_close():
            self.minimize_to_tray()
        else:
            self.on_close()

    def _on_terms_accepted(self) -> None:
        user = SystemService.is_admin() and "admin" or "operator"
        self.storage_service.save_terms_accepted(operator_user=user)
        self.audit_service.log("TERMS_ACCEPTED", status="SUCCESS")

    # --------------------------------------------------------------------------
    # DESPACHO DE WORKERS (THREAD-SAFE)
    # --------------------------------------------------------------------------
    def _on_monitor_status_change(self, machine: Dict[str, Any], status: str) -> None:
        self._machine_statuses[self._status_cache_key(machine)] = status
        safe_gui_dispatch(
            self,
            self._apply_monitor_status_ui,
            machine.get("ip"),
            machine.get("mac"),
            status
        )

    def _apply_monitor_status_ui(self, ip: Optional[str], mac: Optional[str], status: str) -> None:
        self.device_grid_view.update_device_status(ip, mac, status)
        if self._status_filter != "Todos" or self._sort_mode == "Estado":
            self._render_filtered_grid()

    def bring_to_front(self) -> None:
        """Trae la ventana al frente y retira el icono de la bandeja si estaba minimizado."""
        if hasattr(self, "tray_service"):
            self.tray_service.stop()
        safe_gui_dispatch(self, self._restore_window)

    def _restore_window(self) -> None:
        self.deiconify()
        self.state("normal")
        self.lift()
        self.focus_force()
        self.attributes("-topmost", True)
        self.after(200, lambda: self.attributes("-topmost", False))

    def minimize_to_tray(self) -> None:
        """Oculta la ventana y activa el icono en la bandeja para mantener activos los programadores."""
        self.withdraw()
        if hasattr(self, "tray_service"):
            self.tray_service.start()

    def on_close(self) -> None:
        """Detiene por completo todos los servicios, bandeja, tareas pendientes y cierra la app."""
        if self._is_closing:
            return
        self._is_closing = True

        if hasattr(self, "device_grid_view"):
            try:
                self.device_grid_view.cancel_pending_jobs()
            except Exception:
                pass

        if hasattr(self, "tray_service"):
            try:
                self.tray_service.stop()
            except Exception:
                pass

        if hasattr(self, "monitor_service"):
            try:
                self.monitor_service.stop()
            except Exception:
                pass

        if hasattr(self, "scheduler_service"):
            try:
                self.scheduler_service.stop()
            except Exception:
                pass

        try:
            self.quit()
        except Exception:
            pass

        try:
            self.destroy()
        except Exception:
            pass
