"""
Vista de Barra de Presets de Zonas, Búsqueda, Filtros y Ordenación (ui/views/zone_toolbar_view.py)
KestrelWOL - CustomTkinter (Industrial Enterprise Dark Mode)
"""

import tkinter as tk
from typing import Any, Callable, Dict, List, Optional
import customtkinter as ctk

from core.config import (
    ACCENT_AMBER,
    ACCENT_EMERALD,
    ACCENT_ROSE,
    BG_BORDER,
    BG_BORDER_BUTTON,
    BG_BTN_SECONDARY,
    BG_CARD,
    BG_INPUT,
    BG_ROW,
    FONTS,
    HOVER_SECONDARY,
    TEXT_DISABLED,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    UI_RADIUS,
)
from ui.components.icons import get_icon, get_status_dot


class ZoneToolbarView(ctk.CTkFrame):
    """
    Barra de control sobre la cuadrícula:
    - Fila superior: Presets de zonas, política de bandeja al cerrar, visibilidad red y encendido de zona.
    - Fila inferior: Búsqueda instantánea (Ctrl+F), píldoras de estado (Todos/Online/Offline/Alerta) y ordenación.
    """

    def __init__(
        self,
        parent,
        on_zone_selected: Optional[Callable[[str], None]] = None,
        on_wake_zone: Optional[Callable[[str], None]] = None,
        on_toggle_network: Optional[Callable[[], bool]] = None,
        on_toggle_tray: Optional[Callable[[], bool]] = None,
        on_search_changed: Optional[Callable[[str], None]] = None,
        on_status_filter_changed: Optional[Callable[[str], None]] = None,
        on_sort_changed: Optional[Callable[[str], None]] = None,
        on_interface_changed: Optional[Callable[[Optional[str]], None]] = None,
        minimize_to_tray_enabled: bool = False,
        network_interfaces: Optional[List[Dict[str, Any]]] = None,
        selected_interface_ip: Optional[str] = None,
        **kwargs
    ):
        super().__init__(
            parent,
            fg_color="transparent",
            **kwargs
        )
        self.on_zone_selected = on_zone_selected
        self.on_wake_zone = on_wake_zone
        self.on_toggle_network = on_toggle_network
        self.on_toggle_tray = on_toggle_tray
        self.on_search_changed = on_search_changed
        self.on_status_filter_changed = on_status_filter_changed
        self.on_sort_changed = on_sort_changed
        self.on_interface_changed = on_interface_changed

        self._active_zone = "Todos"
        self._zone_counts: Dict[str, int] = {"Todos": 0}
        self._network_visible = False
        self._tray_on_close = minimize_to_tray_enabled
        self._kiosk_mode = False
        self._active_status_filter = "Todos"
        self._status_buttons: Dict[str, ctk.CTkButton] = {}
        self._nic_label_to_ip: Dict[str, Optional[str]] = {"Auto (Física)": None}
        self._nic_ip_to_label: Dict[Optional[str], str] = {None: "Auto (Física)"}
        self._initial_interfaces = network_interfaces or []
        self._selected_interface_ip = selected_interface_ip

        # 1. Fila superior (Zonas + acciones globales de barra)
        self.top_row = ctk.CTkFrame(self, fg_color="transparent")
        self.top_row.pack(fill=tk.X)

        self.left_box = ctk.CTkFrame(self.top_row, fg_color="transparent")
        self.left_box.pack(side=tk.LEFT, fill=tk.Y)

        self.right_box = ctk.CTkFrame(self.top_row, fg_color="transparent")
        self.right_box.pack(side=tk.RIGHT, fill=tk.Y)

        # 2. Fila inferior (Búsqueda Ctrl+F + píldoras de estado + ordenación)
        self._build_filter_bar()
        self.render_zones(["Todos"], {"Todos": 0}, "Todos")

    def _build_filter_bar(self) -> None:
        self.filter_row = ctk.CTkFrame(
            self,
            fg_color=BG_CARD,
            border_width=1,
            border_color=BG_BORDER,
            corner_radius=UI_RADIUS,
        )
        self.filter_row.pack(fill=tk.X, pady=(6, 0))

        # Búsqueda instantánea
        search_box = ctk.CTkFrame(self.filter_row, fg_color="transparent")
        search_box.pack(side=tk.LEFT, padx=(10, 8), pady=6)

        ctk.CTkLabel(
            search_box,
            text="",
            image=get_icon("search", TEXT_DISABLED, 13),
        ).pack(side=tk.LEFT, padx=(0, 6))

        self.search_var = tk.StringVar(value="")
        self.entry_search = ctk.CTkEntry(
            search_box,
            textvariable=self.search_var,
            placeholder_text="Buscar nombre, IP o MAC (Ctrl+F)",
            font=FONTS["caption_normal"],
            fg_color=BG_INPUT,
            border_width=1,
            border_color=BG_BORDER_BUTTON,
            text_color=TEXT_PRIMARY,
            width=220,
            height=26,
            corner_radius=UI_RADIUS,
        )
        self.entry_search.pack(side=tk.LEFT)
        self.entry_search.bind("<KeyRelease>", lambda _e: self._emit_search())

        self.btn_clear_search = ctk.CTkButton(
            search_box,
            text="",
            image=get_icon("close", TEXT_MUTED, 11),
            width=24,
            height=26,
            fg_color=BG_BTN_SECONDARY,
            hover_color=HOVER_SECONDARY,
            border_width=1,
            border_color=BG_BORDER_BUTTON,
            corner_radius=UI_RADIUS,
            command=self._clear_search,
        )
        self.btn_clear_search.pack(side=tk.LEFT, padx=(4, 0))

        # Píldoras de estado rápidas
        pills_box = ctk.CTkFrame(self.filter_row, fg_color="transparent")
        pills_box.pack(side=tk.LEFT, padx=(4, 8), pady=6)

        status_defs = [
            ("Todos", None),
            ("Online", ACCENT_EMERALD),
            ("Offline", ACCENT_ROSE),
            ("Alerta", ACCENT_AMBER),
        ]
        for label, dot_color in status_defs:
            btn = ctk.CTkButton(
                pills_box,
                text=f" {label}" if dot_color else label,
                image=get_status_dot(dot_color, 6) if dot_color else None,
                compound="left",
                font=FONTS["caption_bold"],
                fg_color=BG_ROW if label == "Todos" else BG_BTN_SECONDARY,
                hover_color=HOVER_SECONDARY,
                border_width=1,
                border_color=ACCENT_EMERALD if label == "Todos" else BG_BORDER,
                text_color=TEXT_PRIMARY if label == "Todos" else TEXT_MUTED,
                width=0,
                height=26,
                corner_radius=UI_RADIUS,
                command=lambda val=label: self._select_status_filter(val),
            )
            btn.pack(side=tk.LEFT, padx=(0, 5))
            self._status_buttons[label] = btn

        # Ordenación e interfaz NIC a la derecha
        sort_box = ctk.CTkFrame(self.filter_row, fg_color="transparent")
        sort_box.pack(side=tk.RIGHT, padx=(6, 10), pady=6)

        ctk.CTkLabel(
            sort_box,
            text="NIC",
            font=FONTS["micro"],
            text_color=TEXT_DISABLED,
        ).pack(side=tk.LEFT, padx=(0, 5))

        self.opt_nic = ctk.CTkOptionMenu(
            sort_box,
            values=["Auto (Física)"],
            font=FONTS["caption_bold"],
            fg_color=BG_INPUT,
            button_color=BG_BTN_SECONDARY,
            button_hover_color=HOVER_SECONDARY,
            dropdown_fg_color=BG_CARD,
            dropdown_hover_color=BG_ROW,
            dropdown_text_color=TEXT_PRIMARY,
            text_color=TEXT_SECONDARY,
            width=165,
            height=26,
            corner_radius=UI_RADIUS,
            command=self._handle_nic_changed,
        )
        self.opt_nic.pack(side=tk.LEFT, padx=(0, 10))
        self.set_network_interfaces(self._initial_interfaces, self._selected_interface_ip)

        ctk.CTkLabel(
            sort_box,
            text="ORDEN",
            font=FONTS["micro"],
            text_color=TEXT_DISABLED,
        ).pack(side=tk.LEFT, padx=(0, 6))

        self.opt_sort = ctk.CTkOptionMenu(
            sort_box,
            values=["Manual", "Nombre", "IP", "Estado"],
            font=FONTS["caption_bold"],
            fg_color=BG_INPUT,
            button_color=BG_BTN_SECONDARY,
            button_hover_color=HOVER_SECONDARY,
            dropdown_fg_color=BG_CARD,
            dropdown_hover_color=BG_ROW,
            dropdown_text_color=TEXT_PRIMARY,
            text_color=TEXT_SECONDARY,
            width=100,
            height=26,
            corner_radius=UI_RADIUS,
            command=self._handle_sort_changed,
        )
        self.opt_sort.set("Manual")
        self.opt_sort.pack(side=tk.LEFT)

    def focus_search(self) -> None:
        """Enfoca la barra de búsqueda y selecciona el texto actual (Ctrl+F)."""
        if self._kiosk_mode:
            return
        if hasattr(self, "entry_search"):
            self.entry_search.focus_set()
            try:
                self.entry_search.select_range(0, tk.END)
            except Exception:
                pass

    def set_kiosk_mode(self, enabled: bool) -> None:
        """Oculta controles de búsqueda/NIC/orden/red/bandeja en Modo Kiosco."""
        self._kiosk_mode = bool(enabled)
        if self._kiosk_mode:
            self._network_visible = False
            if hasattr(self, "filter_row") and self.filter_row.winfo_ismapped():
                self.filter_row.pack_forget()
        else:
            if hasattr(self, "filter_row") and not self.filter_row.winfo_ismapped():
                self.filter_row.pack(fill=tk.X, pady=(6, 0))
        zones = ["Todos"] + sorted([k for k in self._zone_counts if k != "Todos"], key=lambda s: s.lower())
        self.render_zones(zones, self._zone_counts, self._active_zone)

    def set_sort_mode(self, mode: str) -> None:
        if hasattr(self, "opt_sort") and mode in ("Manual", "Nombre", "IP", "Estado"):
            self.opt_sort.set(mode)

    def _emit_search(self) -> None:
        if self.on_search_changed:
            self.on_search_changed(self.search_var.get())

    def _clear_search(self) -> None:
        self.search_var.set("")
        self._emit_search()

    def _select_status_filter(self, status_name: str) -> None:
        self._active_status_filter = status_name
        for name, btn in self._status_buttons.items():
            is_sel = (name == status_name)
            btn.configure(
                fg_color=BG_ROW if is_sel else BG_BTN_SECONDARY,
                border_color=ACCENT_EMERALD if is_sel else BG_BORDER,
                text_color=TEXT_PRIMARY if is_sel else TEXT_MUTED,
            )
        if self.on_status_filter_changed:
            self.on_status_filter_changed(status_name)

    def _handle_sort_changed(self, value: str) -> None:
        if self._kiosk_mode:
            return
        if self.on_sort_changed:
            self.on_sort_changed(value)

    def set_network_interfaces(
        self,
        interfaces: List[Dict[str, Any]],
        selected_ip: Optional[str] = None,
    ) -> None:
        """Actualiza el selector de interfaz de salida WoL (NIC física / virtual)."""
        self._selected_interface_ip = selected_ip
        self._nic_label_to_ip = {"Auto (Física)": None}
        self._nic_ip_to_label = {None: "Auto (Física)"}
        values = ["Auto (Física)"]

        for nic in interfaces or []:
            ip_str = str(nic.get("ip", "")).strip()
            if not ip_str:
                continue
            name = str(nic.get("name") or nic.get("network") or "NIC").strip()
            tag = "Virtual" if nic.get("is_virtual") else "Física"
            short_name = name[:14] + "…" if len(name) > 15 else name
            label = f"{ip_str} ({short_name} · {tag})"
            self._nic_label_to_ip[label] = ip_str
            self._nic_ip_to_label[ip_str] = label
            values.append(label)

        if selected_ip and selected_ip not in self._nic_ip_to_label:
            custom_label = f"{selected_ip} (Guardada)"
            self._nic_label_to_ip[custom_label] = selected_ip
            self._nic_ip_to_label[selected_ip] = custom_label
            values.append(custom_label)

        if hasattr(self, "opt_nic"):
            self.opt_nic.configure(values=values)
            self.opt_nic.set(self._nic_ip_to_label.get(selected_ip, "Auto (Física)"))

    def _handle_nic_changed(self, label: str) -> None:
        if self._kiosk_mode:
            return
        selected_ip = self._nic_label_to_ip.get(label)
        self._selected_interface_ip = selected_ip
        if self.on_interface_changed:
            self.on_interface_changed(selected_ip)

    def render_zones(
        self,
        zones_list: List[str],
        zone_counts: Dict[str, int],
        selected_zone: str
    ) -> None:
        """Reconstruye los botones de zonas según la lista canónica calculada."""
        self._active_zone = selected_zone
        self._zone_counts = zone_counts

        for widget in self.left_box.winfo_children():
            widget.destroy()

        for widget in self.right_box.winfo_children():
            widget.destroy()

        # Etiqueta Presets
        ctk.CTkLabel(
            self.left_box,
            text="  ZONAS",
            image=get_icon("tag", TEXT_DISABLED, 13),
            compound="left",
            font=FONTS["micro"],
            text_color=TEXT_DISABLED
        ).pack(side=tk.LEFT, padx=(0, 8))

        # Botones de cada zona
        for z in zones_list:
            is_active = (z.lower() == selected_zone.lower())
            count = zone_counts.get(z, 0)
            btn_text = f"{z} ({count})"

            fg_col = BG_ROW if is_active else BG_BTN_SECONDARY
            border_col = ACCENT_EMERALD if is_active else BG_BORDER
            txt_col = TEXT_PRIMARY if is_active else TEXT_MUTED

            ctk.CTkButton(
                self.left_box,
                text=btn_text,
                font=FONTS["caption_bold"],
                fg_color=fg_col,
                hover_color=HOVER_SECONDARY,
                border_width=1,
                border_color=border_col,
                text_color=txt_col,
                width=0,
                height=28,
                corner_radius=UI_RADIUS,
                command=lambda val=z: self._select_zone(val)
            ).pack(side=tk.LEFT, padx=(0, 6))

        # Botón Encender Zona Activa
        act_count = zone_counts.get(selected_zone, 0)
        if selected_zone == "Todos":
            wake_text = f"Encender Todos ({act_count})"
        else:
            wake_text = f"Encender {selected_zone} ({act_count})"

        ctk.CTkButton(
            self.right_box,
            text=wake_text,
            image=get_icon("power", ACCENT_EMERALD, 14),
            compound="left",
            font=FONTS["body_bold"],
            fg_color="#102820",
            hover_color="#16382D",
            border_width=1,
            border_color="#1D4D3D",
            text_color=ACCENT_EMERALD,
            width=0,
            height=28,
            corner_radius=UI_RADIUS,
            command=lambda: self.on_wake_zone(self._active_zone) if self.on_wake_zone else None
        ).pack(side=tk.RIGHT)

        # Botón Mostrar/Ocultar Red (IP y MAC) Globalmente (oculto en Modo Kiosco)
        if not self._kiosk_mode:
            toggle_label = "Ocultar Red" if self._network_visible else "Ver Red"
            toggle_icon = "eye_off" if self._network_visible else "eye"
            self.btn_toggle_network = ctk.CTkButton(
                self.right_box,
                text=toggle_label,
                image=get_icon(toggle_icon, TEXT_SECONDARY, 14),
                compound="left",
                font=FONTS["caption_bold"],
                fg_color=BG_BTN_SECONDARY,
                hover_color=HOVER_SECONDARY,
                border_width=1,
                border_color=BG_BORDER_BUTTON,
                text_color=TEXT_SECONDARY,
                width=0,
                height=28,
                corner_radius=UI_RADIUS,
                command=self._handle_toggle_network
            )
            self.btn_toggle_network.pack(side=tk.RIGHT, padx=(0, 8))

            # Botón Toggle: Minimizar a bandeja al cerrar ('X')
            tray_label = "Bandeja al cerrar: ON" if self._tray_on_close else "Bandeja al cerrar: OFF"
            tray_dot = ACCENT_EMERALD if self._tray_on_close else TEXT_DISABLED
            tray_border = "#1D4D3D" if self._tray_on_close else BG_BORDER_BUTTON
            tray_text = ACCENT_EMERALD if self._tray_on_close else TEXT_MUTED
            self.btn_toggle_tray = ctk.CTkButton(
                self.right_box,
                text=tray_label,
                image=get_status_dot(tray_dot, 6),
                compound="left",
                font=FONTS["caption_bold"],
                fg_color=BG_BTN_SECONDARY,
                hover_color=HOVER_SECONDARY,
                border_width=1,
                border_color=tray_border,
                text_color=tray_text,
                width=0,
                height=28,
                corner_radius=UI_RADIUS,
                command=self._handle_toggle_tray
            )
            self.btn_toggle_tray.pack(side=tk.RIGHT, padx=(0, 8))

    def _handle_toggle_tray(self) -> None:
        if self._kiosk_mode:
            return
        if self.on_toggle_tray:
            new_state = bool(self.on_toggle_tray())
            self._tray_on_close = new_state
            if hasattr(self, "btn_toggle_tray") and self.btn_toggle_tray:
                self.btn_toggle_tray.configure(
                    text="Bandeja al cerrar: ON" if new_state else "Bandeja al cerrar: OFF",
                    image=get_status_dot(ACCENT_EMERALD if new_state else TEXT_DISABLED, 6),
                    border_color="#1D4D3D" if new_state else BG_BORDER_BUTTON,
                    text_color=ACCENT_EMERALD if new_state else TEXT_MUTED,
                )

    def _handle_toggle_network(self) -> None:
        if self._kiosk_mode:
            return
        if self.on_toggle_network:
            new_state = self.on_toggle_network()
            self._network_visible = bool(new_state)
            if hasattr(self, "btn_toggle_network") and self.btn_toggle_network:
                self.btn_toggle_network.configure(
                    text="Ocultar Red" if self._network_visible else "Ver Red",
                    image=get_icon("eye_off" if self._network_visible else "eye", TEXT_SECONDARY, 14)
                )

    def _select_zone(self, zone_name: str) -> None:
        self._active_zone = zone_name
        if self.on_zone_selected:
            self.on_zone_selected(zone_name)
