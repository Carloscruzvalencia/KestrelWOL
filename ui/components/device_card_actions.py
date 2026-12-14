"""
Acciones Contextuales, Drag-and-Drop y Comandos Remotos de Tarjeta (ui/components/device_card_actions.py)
KestrelWOL - CustomTkinter
"""

import threading
import tkinter as tk
from tkinter import messagebox
from typing import Dict

from core.config import (
    ACCENT_EMERALD,
    ACCENT_ROSE,
    BG_BORDER,
    BG_CARD,
    BG_ROW,
    TEXT_DISABLED,
    TEXT_PRIMARY,
)
from services.system_service import SystemService
from ui.components.icons import get_status_dot


class DeviceCardActionsMixin:
    """Menú contextual, reordenación por arrastre, sondeo RDP/SSH y acciones remotas por tarjeta."""

    def _show_context_menu(self) -> None:
        if self._kiosk_mode:
            return
        menu = tk.Menu(
            self,
            tearoff=0,
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
            activebackground=BG_ROW,
            activeforeground=ACCENT_EMERALD,
            bd=1,
            relief="solid",
            font=("Segoe UI", 9),
        )
        menu.add_command(label="  Editar dispositivo", command=lambda: self.on_edit(self.machine) if self.on_edit else None)
        menu.add_command(label="  Programar horario", command=lambda: self.on_schedule(self.machine) if self.on_schedule else None)
        if self.on_move_card:
            menu.add_separator()
            menu.add_command(label="  Mover antes", command=lambda: self.on_move_card(self.machine, -1))
            menu.add_command(label="  Mover atrás", command=lambda: self.on_move_card(self.machine, 1))
        menu.add_separator()
        menu.add_command(
            label="  Eliminar dispositivo",
            foreground=ACCENT_ROSE,
            activeforeground=ACCENT_ROSE,
            command=lambda: self.on_delete(self.machine) if self.on_delete else None,
        )
        try:
            x = self.btn_more.winfo_rootx()
            y = self.btn_more.winfo_rooty() + self.btn_more.winfo_height()
            menu.tk_popup(x, y)
        except Exception:
            pass

    def _bind_drag_handle(self, widget) -> None:
        widget.bind("<ButtonPress-1>", self._on_drag_start, add="+")
        widget.bind("<B1-Motion>", self._on_drag_motion, add="+")
        widget.bind("<ButtonRelease-1>", self._on_drag_release, add="+")

    def _on_drag_start(self, _event) -> None:
        if self._kiosk_mode:
            return
        self._drag_active = True

    def _on_drag_motion(self, _event) -> None:
        if self._kiosk_mode or not self._drag_active:
            return
        try:
            self.configure(border_color=ACCENT_EMERALD)
        except Exception:
            pass

    def _on_drag_release(self, event) -> None:
        if self._kiosk_mode or not self._drag_active:
            self._drag_active = False
            return
        self._drag_active = False
        try:
            self.configure(border_color=BG_BORDER)
        except Exception:
            pass

        if not self.on_reorder_drop:
            return
        try:
            target = self.winfo_containing(event.x_root, event.y_root)
            while target is not None and not isinstance(target, type(self)):
                target = getattr(target, "master", None)
            if target is not None and target is not self and target.machine is not self.machine:
                self.on_reorder_drop(self.machine, target.machine)
        except Exception:
            pass

    def _start_diag_check(self) -> None:
        ip = self.machine.get("ip")
        if not ip:
            return

        def _worker():
            res = SystemService.check_machine_services(ip)
            try:
                if self.winfo_exists():
                    self.after(0, lambda: self._apply_diag_results(res))
            except (tk.TclError, RuntimeError):
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_diag_results(self, res: Dict[str, bool]) -> None:
        if not self.winfo_exists():
            return
        for key, lbl, text in (("rdp", self.lbl_rdp_diag, "  RDP"), ("ssh", self.lbl_ssh_diag, "  SSH")):
            active = bool(res.get(key))
            lbl.configure(
                text=text,
                image=get_status_dot(ACCENT_EMERALD if active else TEXT_DISABLED, 6),
                fg_color=BG_ROW,
                text_color=ACCENT_EMERALD if active else TEXT_DISABLED,
            )

    def _handle_rdp(self) -> None:
        if self.on_launch_rdp:
            self.on_launch_rdp(self.machine)
        else:
            SystemService.launch_rdp(self.machine.get("ip"))

    def _handle_ssh(self) -> None:
        if self.on_launch_ssh:
            self.on_launch_ssh(self.machine)
        else:
            SystemService.launch_ssh(
                self.machine.get("ip"),
                user=self.machine.get("ssh_user"),
                ssh_key=self.machine.get("ssh_key"),
            )

    def _execute_power_action_async(self, action: str) -> None:
        name = self.machine.get("name", "el equipo")
        ip = self.machine.get("ip")
        if not ip:
            messagebox.showwarning("Aviso", "El equipo no tiene una IP configurada.")
            return

        is_reboot = (action == "reboot")
        act_upper = "REINICIO" if is_reboot else "APAGADO"
        act_title = "Reinicio" if is_reboot else "Apagado"
        audit_event = "REMOTE_REBOOT" if is_reboot else "REMOTE_SHUTDOWN"

        method = self.machine.get("shutdown_method", "rpc")
        ssh_user = self.machine.get("ssh_user")
        ssh_key = self.machine.get("ssh_key")
        method_label = {"ssh_linux": "SSH Linux/SteamOS", "ssh_windows": "SSH Windows"}.get(method, "Windows RPC")

        if not messagebox.askyesno(
            f"Confirmar {act_title} Remoto",
            f"¿Deseas ordenar el {act_upper} remoto de '{name}' ({ip}) mediante {method_label}?",
            icon="warning",
        ):
            return

        def _worker() -> None:
            ok, msg = SystemService.remote_power_action(
                ip, action=action, timeout_sec=30, method=method, ssh_user=ssh_user, ssh_key=ssh_key
            )
            self.audit.log(
                audit_event, host=name, ip=ip, mac=self.machine.get("mac"), status="SUCCESS" if ok else "ERROR", details=msg
            )

            def _notify_ui() -> None:
                if not self.winfo_exists():
                    return
                if ok:
                    if self.on_power_action:
                        self.on_power_action(self.machine, action)
                    messagebox.showinfo(f"{act_title} Ordenado", msg)
                else:
                    messagebox.showerror("Error de Comunicación", msg)

            try:
                if self.winfo_exists():
                    self.after(0, _notify_ui)
            except (tk.TclError, RuntimeError):
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _handle_shutdown(self) -> None:
        if self._kiosk_mode:
            return
        self._execute_power_action_async("shutdown")

    def _handle_reboot(self) -> None:
        if self._kiosk_mode:
            return
        self._execute_power_action_async("reboot")

    def _handle_update_mac_click(self) -> None:
        if self._detected_mac and self.on_update_mac:
            self.on_update_mac(self.machine, self._detected_mac)
