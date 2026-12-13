"""
Modal de Edición de Parámetros de Dispositivo (ui/views/modals/device_edit_modal.py)
KestrelWOL - CustomTkinter (Industrial Enterprise Dark Mode)
"""

import tkinter as tk
from tkinter import messagebox
from typing import Any, Callable, Dict, List, Optional
import customtkinter as ctk

from core.config import (
    ACCENT_EMERALD,
    BG_BORDER,
    BG_BORDER_BUTTON,
    BG_BTN_SECONDARY,
    BG_CARD,
    BG_DARK,
    BG_INPUT,
    BG_ROW,
    BUTTON_PRIMARY_TEXT,
    FONTS,
    HOVER_EMERALD,
    HOVER_SECONDARY,
    MODAL_SIZES,
    TEXT_DISABLED,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    UI_RADIUS,
)
from services.wol_service import WolService
from ui.components.icons import get_icon
from ui.components.zone_dropdown_input import ZoneDropdownInput


class DeviceEditModal(ctk.CTkToplevel):
    """
    Diálogo modal para editar Nombre, IP, MAC y reasignar Zona con selector desplegable.
    """

    def __init__(
        self,
        parent,
        machine: Dict[str, Any],
        get_zones_callback: Optional[Callable[[], List[str]]] = None,
        on_save: Optional[Callable[[Dict[str, Any]], None]] = None
    ):
        super().__init__(parent)
        self.machine = machine
        self.get_zones_callback = get_zones_callback
        self.on_save = on_save

        w, h = MODAL_SIZES["device_edit"]
        self.title(f"Editar Dispositivo: {machine.get('name')}")
        self.geometry(f"{w}x{h}")
        self.minsize(w, h)
        self.configure(fg_color=BG_DARK)

        self.transient(parent)
        self.grab_set()

        self._build_ui()

    def _build_ui(self) -> None:
        header = ctk.CTkFrame(
            self,
            fg_color=BG_CARD,
            border_width=1,
            border_color=BG_BORDER,
            corner_radius=UI_RADIUS
        )
        header.pack(fill=tk.X, padx=16, pady=(16, 10))

        ctk.CTkLabel(
            header,
            text="  Modificar Parámetros del Equipo",
            image=get_icon("edit", TEXT_PRIMARY, 15),
            compound="left",
            font=FONTS["title_section"],
            text_color=TEXT_PRIMARY,
            anchor="w"
        ).pack(anchor="w", padx=14, pady=(10, 2))

        ctk.CTkLabel(
            header,
            text=f"Puesto: {self.machine.get('name')}  |  IP: {self.machine.get('ip')}",
            font=FONTS["mono_log"],
            text_color=TEXT_MUTED,
            anchor="w"
        ).pack(anchor="w", padx=14, pady=(0, 10))

        # Pie de botones fijado abajo antes del formulario expandible para evitar recortes
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.pack(side=tk.BOTTOM, fill=tk.X, padx=16, pady=(0, 14))

        ctk.CTkButton(
            footer,
            text="Cancelar",
            font=FONTS["body_normal"],
            fg_color=BG_BTN_SECONDARY,
            hover_color=HOVER_SECONDARY,
            border_width=1,
            border_color=BG_BORDER_BUTTON,
            text_color=TEXT_SECONDARY,
            width=0,
            height=32,
            corner_radius=UI_RADIUS,
            command=self.destroy
        ).pack(side=tk.LEFT)

        ctk.CTkButton(
            footer,
            text="Guardar Cambios",
            image=get_icon("check", BUTTON_PRIMARY_TEXT, 14),
            compound="left",
            font=FONTS["body_bold"],
            fg_color=ACCENT_EMERALD,
            hover_color=HOVER_EMERALD,
            text_color=BUTTON_PRIMARY_TEXT,
            width=0,
            height=32,
            corner_radius=UI_RADIUS,
            command=self._save
        ).pack(side=tk.RIGHT)

        form = ctk.CTkFrame(
            self,
            fg_color=BG_CARD,
            border_width=1,
            border_color=BG_BORDER,
            corner_radius=UI_RADIUS
        )
        form.pack(fill=tk.BOTH, expand=True, padx=16, pady=(0, 12))

        entry_kwargs = {
            "height": 32,
            "fg_color": BG_INPUT,
            "border_color": BG_BORDER_BUTTON,
            "border_width": 1,
            "corner_radius": UI_RADIUS,
            "text_color": TEXT_PRIMARY,
        }

        # 1. Fila Nombre + Zona
        row_top = ctk.CTkFrame(form, fg_color="transparent")
        row_top.pack(fill=tk.X, padx=14, pady=(10, 6))
        row_top.columnconfigure(0, weight=3)
        row_top.columnconfigure(1, weight=2)

        ctk.CTkLabel(row_top, text="Nombre del Equipo", font=FONTS["caption_bold"], text_color=TEXT_DISABLED).grid(row=0, column=0, sticky="w", padx=(0, 8), pady=(0, 2))
        ctk.CTkLabel(row_top, text="Zona / Sala", font=FONTS["caption_bold"], text_color=TEXT_DISABLED).grid(row=0, column=1, sticky="w", pady=(0, 2))

        self.entry_name = ctk.CTkEntry(row_top, font=FONTS["body_normal"], **entry_kwargs)
        self.entry_name.insert(0, self.machine.get("name", ""))
        self.entry_name.grid(row=1, column=0, sticky="ew", padx=(0, 8))

        self.entry_zone = ZoneDropdownInput(row_top, get_zones_callback=self.get_zones_callback, height=32)
        self.entry_zone.set(self.machine.get("zone", "General"))
        self.entry_zone.grid(row=1, column=1, sticky="ew")

        # 2. Fila IP + Máscara de subred / CIDR
        row_net = ctk.CTkFrame(form, fg_color="transparent")
        row_net.pack(fill=tk.X, padx=14, pady=(0, 6))
        row_net.columnconfigure(0, weight=3)
        row_net.columnconfigure(1, weight=2)

        ctk.CTkLabel(row_net, text="Dirección IP", font=FONTS["caption_bold"], text_color=TEXT_DISABLED).grid(row=0, column=0, sticky="w", padx=(0, 8), pady=(0, 2))
        ctk.CTkLabel(row_net, text="Máscara / CIDR (opcional)", font=FONTS["caption_bold"], text_color=TEXT_DISABLED).grid(row=0, column=1, sticky="w", pady=(0, 2))

        self.entry_ip = ctk.CTkEntry(row_net, font=FONTS["mono_data"], **entry_kwargs)
        self.entry_ip.insert(0, self.machine.get("ip", ""))
        self.entry_ip.grid(row=1, column=0, sticky="ew", padx=(0, 8))

        self.entry_subnet = ctk.CTkEntry(row_net, font=FONTS["mono_data"], placeholder_text="Auto (ej. /23)", **entry_kwargs)
        if self.machine.get("subnet_mask"):
            self.entry_subnet.insert(0, self.machine.get("subnet_mask", ""))
        self.entry_subnet.grid(row=1, column=1, sticky="ew")

        # 3. MAC
        ctk.CTkLabel(form, text="Dirección MAC", font=FONTS["caption_bold"], text_color=TEXT_DISABLED).pack(anchor="w", padx=14, pady=(0, 2))
        self.entry_mac = ctk.CTkEntry(form, font=FONTS["mono_data"], **entry_kwargs)
        self.entry_mac.insert(0, self.machine.get("mac", ""))
        self.entry_mac.pack(fill=tk.X, padx=14, pady=(0, 6))

        # 5. Método de apagado remoto (RPC / SSH Linux / SSH Windows)
        self._method_to_label = {
            "rpc": "Windows RPC (shutdown /m)",
            "ssh_linux": "SSH Linux / SteamOS (shutdown -h now)",
            "ssh_windows": "SSH Windows (OpenSSH)",
        }
        self._label_to_method = {v: k for k, v in self._method_to_label.items()}
        curr_method = self.machine.get("shutdown_method", "rpc")
        curr_label = self._method_to_label.get(curr_method, self._method_to_label["rpc"])

        ctk.CTkLabel(form, text="Método de Apagado / Reinicio Remoto", font=FONTS["caption_bold"], text_color=TEXT_DISABLED).pack(anchor="w", padx=14, pady=(0, 2))
        self.opt_method = ctk.CTkOptionMenu(
            form,
            values=list(self._method_to_label.values()),
            font=FONTS["body_normal"],
            fg_color=BG_INPUT,
            button_color=BG_BTN_SECONDARY,
            button_hover_color=HOVER_SECONDARY,
            dropdown_fg_color=BG_CARD,
            dropdown_hover_color=BG_ROW,
            dropdown_text_color=TEXT_PRIMARY,
            text_color=TEXT_PRIMARY,
            height=32,
            corner_radius=UI_RADIUS,
        )
        self.opt_method.set(curr_label)
        self.opt_method.pack(fill=tk.X, padx=14, pady=(0, 8))

        # 6. Fila Usuario SSH + Llave privada SSH (opcional)
        row_ssh = ctk.CTkFrame(form, fg_color="transparent")
        row_ssh.pack(fill=tk.X, padx=14, pady=(0, 12))
        row_ssh.columnconfigure(0, weight=2)
        row_ssh.columnconfigure(1, weight=3)

        ctk.CTkLabel(row_ssh, text="Usuario SSH (opcional)", font=FONTS["caption_bold"], text_color=TEXT_DISABLED).grid(row=0, column=0, sticky="w", padx=(0, 8), pady=(0, 2))
        ctk.CTkLabel(row_ssh, text="Llave Privada SSH (opcional)", font=FONTS["caption_bold"], text_color=TEXT_DISABLED).grid(row=0, column=1, sticky="w", pady=(0, 2))

        self.entry_ssh_user = ctk.CTkEntry(row_ssh, font=FONTS["mono_data"], placeholder_text="ej. deck / root", **entry_kwargs)
        if self.machine.get("ssh_user"):
            self.entry_ssh_user.insert(0, self.machine.get("ssh_user", ""))
        self.entry_ssh_user.grid(row=1, column=0, sticky="ew", padx=(0, 8))

        self.entry_ssh_key = ctk.CTkEntry(row_ssh, font=FONTS["mono_data"], placeholder_text="ej. ~/.ssh/id_ed25519", **entry_kwargs)
        if self.machine.get("ssh_key"):
            self.entry_ssh_key.insert(0, self.machine.get("ssh_key", ""))
        self.entry_ssh_key.grid(row=1, column=1, sticky="ew")

    def _save(self) -> None:
        name = self.entry_name.get().strip()
        ip = self.entry_ip.get().strip()
        mac = self.entry_mac.get().strip()
        zone = self.entry_zone.get().strip() or "General"
        subnet_mask = self.entry_subnet.get().strip()
        shutdown_method = self._label_to_method.get(self.opt_method.get(), "rpc")
        ssh_user = self.entry_ssh_user.get().strip()
        ssh_key = self.entry_ssh_key.get().strip()

        if not name or not ip or not mac:
            messagebox.showwarning("Campos Requeridos", "Por favor completa Nombre, IP y MAC.", parent=self)
            return

        if not WolService.validate_ip(ip):
            messagebox.showerror("IP Inválida", f"La dirección IP '{ip}' no cumple con el formato IPv4 estándar.", parent=self)
            return

        if not WolService.validate_mac(mac):
            messagebox.showerror("MAC Inválida", f"La dirección MAC '{mac}' no tiene un formato válido.", parent=self)
            return

        if subnet_mask and not WolService.validate_subnet_mask(subnet_mask):
            messagebox.showerror("Máscara Inválida", f"La máscara o CIDR '{subnet_mask}' no es válida (ej. 255.255.255.0 o /24).", parent=self)
            return

        updated = dict(self.machine)
        updated["name"] = name
        updated["ip"] = ip
        updated["mac"] = mac
        updated["zone"] = zone
        updated["shutdown_method"] = shutdown_method
        if subnet_mask:
            updated["subnet_mask"] = subnet_mask
        else:
            updated.pop("subnet_mask", None)
        if ssh_user:
            updated["ssh_user"] = ssh_user
        else:
            updated.pop("ssh_user", None)
        if ssh_key:
            updated["ssh_key"] = ssh_key
        else:
            updated.pop("ssh_key", None)

        self.destroy()
        if self.on_save:
            self.on_save(updated)
