"""
Vista de Cuadrícula Responsiva de Dispositivos (ui/views/device_grid_view.py)
KestrelWOL - CustomTkinter
"""

import tkinter as tk
from typing import Any, Callable, Dict, List, Optional
import customtkinter as ctk

from core.config import (
    BG_BORDER,
    BG_BORDER_HOVER,
    BG_DARK,
    BREAKPOINT_THREE_COLUMNS,
    FONTS,
    TEXT_MUTED,
)
from ui.components.device_card import DeviceCardComponent


class DeviceGridView(ctk.CTkScrollableFrame):
    """
    Contenedor con scroll vertical que organiza las tarjetas de equipos en una
    cuadrícula responsiva (2 o 3 columnas según el ancho disponible).
    """

    def __init__(
        self,
        parent,
        on_wake_device: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_edit_device: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_delete_device: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_schedule_device: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_remote_control_device: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_launch_rdp: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_launch_ssh: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_power_action: Optional[Callable[[Dict[str, Any], str], None]] = None,
        on_move_card: Optional[Callable[[Dict[str, Any], int], None]] = None,
        on_reorder_drop: Optional[Callable[[Dict[str, Any], Dict[str, Any]], None]] = None,
        on_update_mac: Optional[Callable[[Dict[str, Any], str], None]] = None,
        **kwargs
    ):
        super().__init__(
            parent,
            fg_color=BG_DARK,
            scrollbar_button_color=BG_BORDER,
            scrollbar_button_hover_color=BG_BORDER_HOVER,
            corner_radius=0,
            **kwargs
        )
        self.on_wake_device = on_wake_device
        self.on_edit_device = on_edit_device
        self.on_delete_device = on_delete_device
        self.on_schedule_device = on_schedule_device
        self.on_remote_control_device = on_remote_control_device
        self.on_launch_rdp = on_launch_rdp
        self.on_launch_ssh = on_launch_ssh
        self.on_power_action = on_power_action
        self.on_move_card = on_move_card
        self.on_reorder_drop = on_reorder_drop
        self.on_update_mac = on_update_mac

        self._cards: List[DeviceCardComponent] = []
        self._current_cols = 2
        self._last_devices: List[Dict[str, Any]] = []
        self._last_status_map: Dict[str, str] = {}
        self._show_network_info = False
        self._kiosk_mode = False
        self._resize_job: Optional[str] = None

        # En CTkScrollableFrame, enlazar al contenedor padre para leer el ancho real de ventana
        # y evitar bucles infinitos de <Configure> cuando cambia la cuadrícula interna.
        parent_frame = getattr(self, "_parent_frame", self)
        parent_frame.bind("<Configure>", self._on_configure)

    def render_devices(
        self,
        devices: List[Dict[str, Any]],
        status_map: Optional[Dict[str, str]] = None,
    ) -> None:
        """Limpia y reconstruye la cuadrícula con los dispositivos recibidos."""
        self._last_devices = list(devices)
        if status_map is not None:
            self._last_status_map = dict(status_map)

        # Destruir únicamente las tarjetas previas y el mensaje de vacío
        for card in self._cards:
            try:
                card.destroy()
            except Exception:
                pass
        self._cards.clear()

        if hasattr(self, "_empty_frame") and self._empty_frame:
            try:
                self._empty_frame.destroy()
            except Exception:
                pass
            self._empty_frame = None

        if not devices:
            self._empty_frame = ctk.CTkFrame(self, fg_color="transparent")
            self._empty_frame.grid(row=0, column=0, columnspan=self._current_cols, sticky="nsew", pady=40)
            ctk.CTkLabel(
                self._empty_frame,
                text="No hay dispositivos registrados en esta selección.",
                font=FONTS["title_section"],
                text_color=TEXT_MUTED
            ).pack()
            return

        for c in range(self._current_cols):
            self.columnconfigure(c, weight=1)

        for idx, machine in enumerate(devices):
            row = idx // self._current_cols
            col = idx % self._current_cols

            card = DeviceCardComponent(
                self,
                machine=machine,
                on_wake=self.on_wake_device,
                on_edit=self.on_edit_device,
                on_delete=self.on_delete_device,
                on_schedule=self.on_schedule_device,
                on_remote_control=self.on_remote_control_device,
                on_launch_rdp=self.on_launch_rdp,
                on_launch_ssh=self.on_launch_ssh,
                on_power_action=self.on_power_action,
                on_move_card=self.on_move_card,
                on_reorder_drop=self.on_reorder_drop,
                on_update_mac=self.on_update_mac,
                show_network_info=False if self._kiosk_mode else self._show_network_info,
                kiosk_mode=self._kiosk_mode,
            )
            c_key = (machine.get("mac") or "").replace("-", ":").lower() or machine.get("ip", "")
            cached_st = self._last_status_map.get(c_key)
            if cached_st:
                card.update_status(cached_st)
            card.grid(row=row, column=col, padx=8, pady=8, sticky="nsew")
            self._cards.append(card)

    def toggle_all_network_visibility(self) -> bool:
        """Alterna la visibilidad de la IP y MAC en todas las tarjetas de la cuadrícula."""
        if self._kiosk_mode:
            return False
        self._show_network_info = not self._show_network_info
        for card in self._cards:
            card.set_network_visibility(self._show_network_info)
        return self._show_network_info

    def set_kiosk_mode(self, enabled: bool) -> None:
        """Activa o desactiva el modo Kiosco (Solo Lectura) reconstruyendo las tarjetas."""
        self._kiosk_mode = bool(enabled)
        if self._kiosk_mode:
            self._show_network_info = False
        if self._last_devices:
            self.render_devices(self._last_devices, status_map=self._last_status_map)

    def update_device_wol_health(self, ip: Optional[str], mac: Optional[str], health: Dict[str, Any]) -> None:
        """Actualiza la insignia WoL READY / WoL BLOQUEADO en la tarjeta correspondiente."""
        for card in self._cards:
            c_mac = card.machine.get("mac", "")
            c_ip = card.machine.get("ip", "")
            if (mac and c_mac.lower() == mac.lower()) or (ip and c_ip == ip):
                card.set_wol_health(health)

    def update_device_status(self, ip: Optional[str], mac: Optional[str], status: str) -> None:
        """Actualiza el estado gráfico de una tarjeta específica de forma thread-safe."""
        for card in self._cards:
            c_mac = card.machine.get("mac", "")
            c_ip = card.machine.get("ip", "")
            if (mac and c_mac.lower() == mac.lower()) or (ip and c_ip == ip):
                card.update_status(status)

    def update_device_mac_mismatch(self, ip: Optional[str], mac: Optional[str], detected_mac: str) -> None:
        """Muestra u oculta el aviso 'MAC cambiada — Actualizar' en la tarjeta correspondiente."""
        for card in self._cards:
            c_mac = card.machine.get("mac", "")
            c_ip = card.machine.get("ip", "")
            if (mac and c_mac.lower() == mac.lower()) or (ip and c_ip == ip):
                card.set_mac_mismatch(detected_mac)

    def _on_configure(self, event) -> None:
        if self._resize_job is not None:
            try:
                self.after_cancel(self._resize_job)
            except Exception:
                pass
        width = event.width
        self._resize_job = self.after(60, lambda w=width: self._apply_responsive_cols(w))

    def _apply_responsive_cols(self, width: int) -> None:
        self._resize_job = None
        new_cols = 3 if width >= BREAKPOINT_THREE_COLUMNS else 2
        if new_cols != self._current_cols:
            self._current_cols = new_cols
            if self._last_devices:
                self.render_devices(self._last_devices, status_map=self._last_status_map)

    def cancel_pending_jobs(self) -> None:
        """Cancela temporizadores pendientes antes de destruir la vista."""
        if self._resize_job is not None:
            try:
                self.after_cancel(self._resize_job)
            except Exception:
                pass
            self._resize_job = None
