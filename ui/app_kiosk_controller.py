"""
Controlador de Modo Kiosco / Operador con PIN y Backoff (ui/app_kiosk_controller.py)
KestrelWOL - CustomTkinter
"""

import tkinter as tk
from tkinter import messagebox, simpledialog


class KioskControllerMixin:
    """Gestiona bloqueo/desbloqueo por PIN, atajos restringidos y cierre a bandeja en Modo Kiosco."""

    def _on_shortcut_search(self, _event=None):
        if self.storage_service.is_kiosk_mode_enabled():
            return "break"
        self.zone_toolbar_view.focus_search()
        return None

    def _on_shortcut_delete(self, _event=None):
        if self.storage_service.is_kiosk_mode_enabled():
            return "break"
        return None

    def _apply_kiosk_ui(self, enabled: bool) -> None:
        self.header_view.set_kiosk_mode(enabled)
        self.zone_toolbar_view.set_kiosk_mode(enabled)
        if enabled:
            self._search_query = ""
            if self.device_add_view.winfo_ismapped():
                self.device_add_view.pack_forget()
        else:
            if not self.device_add_view.winfo_ismapped():
                self.device_add_view.pack(fill=tk.X, padx=16, pady=(0, 6), after=self.header_view)
        self.device_grid_view.set_kiosk_mode(enabled)

    def handle_toggle_kiosk(self) -> None:
        """Activa o desbloquea con PIN el Modo Kiosco (Solo Lectura / Encender Zona)."""
        is_locked = self.storage_service.is_kiosk_mode_enabled()
        if not is_locked:
            if not self.storage_service.has_kiosk_pin():
                pin = simpledialog.askstring(
                    "Configurar PIN de Kiosco",
                    "Introduce un PIN (mínimo 4 caracteres) para bloquear el Modo Kiosco:",
                    show="*",
                    parent=self,
                )
                if not pin:
                    return
                if len(pin.strip()) < 4:
                    messagebox.showwarning("PIN demasiado corto", "El PIN debe tener al menos 4 caracteres.", parent=self)
                    return
                self.storage_service.set_kiosk_pin(pin)
            self.storage_service.set_kiosk_mode_enabled(True)
            self._apply_kiosk_ui(True)
            self.audit_service.log("KIOSK_LOCKED", status="SUCCESS", details="Modo Kiosco (Solo Lectura) activado")
        else:
            remaining = self.storage_service.get_kiosk_lockout_remaining()
            if remaining > 0:
                self.audit_service.log(
                    "KIOSK_UNLOCK_FAILED",
                    status="WARNING",
                    details=f"Desbloqueo Kiosco rechazado por enfriamiento activo ({remaining}s)",
                )
                messagebox.showwarning(
                    "Bloqueo temporal",
                    f"Demasiados intentos fallidos. Espera {remaining}s antes de volver a intentarlo.",
                    parent=self,
                )
                return
            pin = simpledialog.askstring(
                "Desbloquear Modo Kiosco",
                "Introduce el PIN de administrador para desbloquear KestrelWOL:",
                show="*",
                parent=self,
            )
            if not pin:
                return
            ok, attempts, lockout = self.storage_service.verify_kiosk_pin_with_backoff(pin)
            if ok:
                self.storage_service.set_kiosk_mode_enabled(False)
                self._apply_kiosk_ui(False)
                self.audit_service.log("KIOSK_UNLOCKED", status="SUCCESS", details="Modo Kiosco desbloqueado")
            else:
                extra = f" — bloqueo {lockout}s" if lockout > 0 else ""
                self.audit_service.log(
                    "KIOSK_UNLOCK_FAILED",
                    status="WARNING",
                    details=f"Intento fallido de desbloqueo Kiosco (intento #{attempts}{extra})",
                )
                msg = "El PIN introducido no es válido."
                if lockout > 0:
                    msg += f"\nDemasiados intentos fallidos: enfriamiento de {lockout}s."
                messagebox.showerror("PIN incorrecto", msg, parent=self)

    def _handle_window_close(self) -> None:
        if self.storage_service.is_kiosk_mode_enabled():
            self.minimize_to_tray()
            return
        if self.storage_service.is_minimize_to_tray_on_close():
            self.minimize_to_tray()
        else:
            self.on_close()

    def _handle_tray_quit(self) -> None:
        """Exige PIN al salir desde la bandeja si el Modo Kiosco está activo (con backoff)."""
        if self.storage_service.is_kiosk_mode_enabled():
            self._restore_window()
            remaining = self.storage_service.get_kiosk_lockout_remaining()
            if remaining > 0:
                self.audit_service.log(
                    "KIOSK_UNLOCK_FAILED",
                    status="WARNING",
                    details=f"Cierre desde bandeja rechazado: enfriamiento activo ({remaining}s)",
                )
                messagebox.showwarning(
                    "Bloqueo temporal",
                    f"Demasiados intentos fallidos. Espera {remaining}s antes de volver a intentarlo.",
                    parent=self,
                )
                self.minimize_to_tray()
                return
            pin = simpledialog.askstring(
                "Salir (Modo Kiosco Activo)",
                "Introduce el PIN de administrador para cerrar KestrelWOL y detener el programador:",
                show="*",
                parent=self,
            )
            if not pin:
                self.minimize_to_tray()
                return
            ok, attempts, lockout = self.storage_service.verify_kiosk_pin_with_backoff(pin)
            if not ok:
                extra = f" — bloqueo {lockout}s" if lockout > 0 else ""
                self.audit_service.log(
                    "KIOSK_UNLOCK_FAILED",
                    status="WARNING",
                    details=f"Intento de cierre desde bandeja fallido (intento #{attempts}{extra})",
                )
                msg = "PIN inválido. KestrelWOL seguirá en bandeja."
                if lockout > 0:
                    msg += f"\nEnfriamiento activado durante {lockout}s."
                messagebox.showerror("PIN incorrecto", msg, parent=self)
                self.minimize_to_tray()
                return
            self.audit_service.log("KIOSK_EXIT_AUTHORIZED", status="SUCCESS", details="Cierre autorizado con PIN")
        self.on_close()
