"""
Acciones de Gestión de Dispositivos, CSV, Modales y Conexiones Remotas (ui/app_device_actions.py)
KestrelWOL - CustomTkinter
"""

from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any, Dict, Optional

from services import SystemService, WolService
from ui.views.modals import (
    AuditViewerModal,
    DeviceEditModal,
    IgnoredModal,
    LegalTermsModal,
    RemoteControlModal,
    ScannerModal,
    ScheduleModal,
    WolDiagnosticModal,
)


class DeviceActionsMixin:
    """Agrupa altas, edición/renombrado en cascada, borrado, horarios, CSV, RDP/SSH y modales."""

    def handle_interface_changed(self, interface_ip: Optional[str]) -> None:
        if self.storage_service.is_kiosk_mode_enabled():
            return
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
        if self.storage_service.is_kiosk_mode_enabled():
            return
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
        if self.storage_service.is_kiosk_mode_enabled():
            return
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
        if self.storage_service.is_kiosk_mode_enabled():
            return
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
        new_device = {"name": name, "ip": ip, "mac": mac, "zone": canonical_zone}
        self.machines.append(new_device)
        self.storage_service.save_machines(self.machines)
        self.audit_service.log(
            "DEVICE_ADDED", target_name=name, ip=ip, mac=mac, status="SUCCESS", details=f"Zona: '{canonical_zone}'"
        )
        self.device_add_view.clear(keep_zone=canonical_zone)
        self.refresh_ui()

    def handle_edit_device(self, machine: Dict[str, Any]) -> None:
        if self.storage_service.is_kiosk_mode_enabled():
            return
        idx = next((i for i, m in enumerate(self.machines) if m is machine), -1)
        if idx == -1:
            return

        def on_saved(updated_machine: Dict[str, Any]):
            old_name = (machine.get("name") or "").strip()
            updated_machine["zone"] = self.storage_service.canonicalize_zone(updated_machine["zone"], self.machines)
            self.machines[idx] = updated_machine
            cascaded = 0
            if old_name and updated_machine["name"] != old_name:
                cascaded = WolService.cascade_rename_dependency(self.machines, old_name, updated_machine["name"])
            cycle = WolService.detect_dependency_cycle(self.machines)
            if cycle:
                self.machines[idx] = machine
                messagebox.showerror(
                    "Dependencia Circular",
                    f"Operación cancelada: ciclo de dependencias detectado ({' → '.join(cycle)}).",
                    parent=self,
                )
                return
            self.storage_service.save_machines(self.machines)
            detail_msg = f"Zona: '{updated_machine['zone']}'"
            if cascaded > 0:
                detail_msg += f" | {cascaded} hijo(s) re-enlazados en depends_on"
            self.audit_service.log(
                "DEVICE_EDITED",
                target_name=updated_machine["name"],
                ip=updated_machine["ip"],
                mac=updated_machine["mac"],
                status="SUCCESS",
                details=detail_msg,
            )
            self.refresh_ui()

        DeviceEditModal(
            self,
            machine=machine,
            get_zones_callback=self.storage_service.get_existing_zones,
            on_save=on_saved,
            all_machines=self.machines,
        )

    def handle_delete_device(self, machine: Dict[str, Any]) -> None:
        if self.storage_service.is_kiosk_mode_enabled():
            return
        if messagebox.askyesno("Confirmar Eliminación", f"¿Eliminar el equipo '{machine.get('name')}'?", parent=self):
            self.audit_service.log(
                "DEVICE_DELETED", target_name=machine.get("name"), ip=machine.get("ip"), mac=machine.get("mac"), status="SUCCESS"
            )
            self.machines = [m for m in self.machines if m is not machine]
            self.storage_service.save_machines(self.machines)
            self.refresh_ui()

    def handle_schedule_device(self, machine: Dict[str, Any]) -> None:
        if self.storage_service.is_kiosk_mode_enabled():
            return
        idx = next((i for i, m in enumerate(self.machines) if m is machine), -1)
        if idx == -1:
            return

        def on_saved(sched: Dict[str, Any]):
            self.machines[idx]["schedule"] = sched
            self.storage_service.save_machines(self.machines)
            self.refresh_ui()

        ScheduleModal(self, machine=machine, on_save_schedule=on_saved)

    def handle_update_mac(self, machine: Dict[str, Any], new_mac: str) -> None:
        if self.storage_service.is_kiosk_mode_enabled():
            return
        old_mac = machine.get("mac", "N/A")
        machine["mac"] = new_mac.strip().upper()
        self.storage_service.save_machines(self.machines)
        self.audit_service.log(
            "MAC_UPDATED_ARP",
            target_name=machine.get("name", "N/A"),
            ip=machine.get("ip", "N/A"),
            mac=machine["mac"],
            status="SUCCESS",
            details=f"MAC actualizada en 1 clic desde tabla ARP ({old_mac} -> {machine['mac']})",
        )
        if hasattr(self, "monitor_service"):
            self.monitor_service.set_machines(self.machines)
        if hasattr(self, "scheduler_service"):
            self.scheduler_service.set_machines(self.machines)
        self.refresh_ui()

    def open_legal_terms(self) -> None:
        if self.storage_service.is_kiosk_mode_enabled():
            return
        LegalTermsModal(
            self,
            is_first_run=False,
            safety_confirm_skipped=self.storage_service.is_safety_confirm_skipped(),
            on_restore_safety_prompt=self._on_restore_safety_confirm,
        )

    def open_audit_viewer(self) -> None:
        if self.storage_service.is_kiosk_mode_enabled():
            return
        AuditViewerModal(self, audit_service=self.audit_service)

    def open_wol_diagnostic(self) -> None:
        if self.storage_service.is_kiosk_mode_enabled():
            return
        WolDiagnosticModal(self, audit_service=self.audit_service)

    def open_network_scanner(self) -> None:
        if self.storage_service.is_kiosk_mode_enabled():
            return
        ScannerModal(
            self,
            scanner_service=self.scanner_service,
            storage_service=self.storage_service,
            on_select_device=self.device_add_view.populate_from_scan,
            on_open_ignored=lambda: IgnoredModal(self, storage_service=self.storage_service),
        )

    def handle_remote_control_device(self, machine: Dict[str, Any]) -> None:
        if self.storage_service.is_kiosk_mode_enabled():
            return
        RemoteControlModal(self, machine=machine, audit_service=self.audit_service)

    def handle_launch_rdp(self, machine: Dict[str, Any]) -> None:
        if self.storage_service.is_kiosk_mode_enabled():
            return
        ip = machine.get("ip")
        if not ip:
            messagebox.showwarning("Aviso RDP", "El equipo no tiene una dirección IP asignada.")
            return
        ok, msg = SystemService.launch_rdp(ip)
        self.audit_service.log(
            "RDP_LAUNCH", host=machine.get("name"), ip=ip, mac=machine.get("mac"), status="SUCCESS" if ok else "ERROR", details=msg
        )
        if not ok:
            messagebox.showerror("Error RDP", msg)

    def handle_launch_ssh(self, machine: Dict[str, Any]) -> None:
        if self.storage_service.is_kiosk_mode_enabled():
            return
        ip = machine.get("ip")
        if not ip:
            messagebox.showwarning("Aviso SSH", "El equipo no tiene una dirección IP asignada.")
            return
        ok, msg = SystemService.launch_ssh(ip, user=machine.get("ssh_user"), ssh_key=machine.get("ssh_key"))
        self.audit_service.log(
            "SSH_LAUNCH", host=machine.get("name"), ip=ip, mac=machine.get("mac"), status="SUCCESS" if ok else "ERROR", details=msg
        )
        if not ok:
            messagebox.showerror("Error SSH", msg)

    def handle_import_csv(self) -> None:
        if self.storage_service.is_kiosk_mode_enabled():
            return
        filepath_str = filedialog.askopenfilename(
            title="Seleccionar archivo CSV de inventario",
            filetypes=[("Archivos CSV (*.csv)", "*.csv"), ("Todos los archivos", "*.*")],
        )
        if not filepath_str:
            return
        added, updated, msg = self.storage_service.import_machines_from_csv(Path(filepath_str))
        self.audit_service.log(
            "CSV_IMPORT",
            status="SUCCESS" if (added > 0 or updated > 0) else "WARNING",
            details=f"{msg} (Archivo: {Path(filepath_str).name})",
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
        if self.storage_service.is_kiosk_mode_enabled():
            return
        filepath_str = filedialog.asksaveasfilename(
            title="Guardar inventario como CSV",
            defaultextension=".csv",
            initialfile="equipos_wol_export.csv",
            filetypes=[("Archivos CSV (*.csv)", "*.csv"), ("Todos los archivos", "*.*")],
        )
        if not filepath_str:
            return
        ok, msg = self.storage_service.export_machines_to_csv(Path(filepath_str))
        self.audit_service.log("CSV_EXPORT", status="SUCCESS" if ok else "ERROR", details=f"{msg} (Archivo: {Path(filepath_str).name})")
        if ok:
            messagebox.showinfo("Exportación Exitosa", msg)
        else:
            messagebox.showerror("Error al Exportar", msg)

    def handle_toggle_network(self) -> bool:
        if self.storage_service.is_kiosk_mode_enabled():
            return False
        return self.device_grid_view.toggle_all_network_visibility()

    def handle_toggle_tray(self) -> bool:
        if self.storage_service.is_kiosk_mode_enabled():
            return True
        new_state = not self.storage_service.is_minimize_to_tray_on_close()
        user = "admin" if SystemService.is_admin() else "operator"
        self.storage_service.set_minimize_to_tray_on_close(new_state, operator_user=user)
        self.audit_service.log(
            "TRAY_CLOSE_POLICY", status="SUCCESS", details=f"Minimizar a bandeja al cerrar: {'ON' if new_state else 'OFF'}"
        )
        return new_state
