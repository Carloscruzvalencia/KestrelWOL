"""
Modal Sniffer / Capturador de Magic Packets WoL (ui/views/modals/wol_sniffer_modal.py)
KestrelWOL - CustomTkinter (Aplicación de Escritorio Windows, Offline-First)

Escucha en puertos UDP 7 y 9 para confirmar en tiempo real si los Magic Packets llegan
realmente a la red local y aislar fallos de router/switch frente a tarjeta de red destino.
"""

import tkinter as tk
from typing import Any, Dict
import customtkinter as ctk

from core.config import (
    ACCENT_AMBER,
    ACCENT_EMERALD,
    ACCENT_ROSE,
    BG_BORDER,
    BG_BORDER_BUTTON,
    BG_BTN_SECONDARY,
    BG_CARD,
    BG_CONTAINER_DARK,
    BG_DARK,
    BG_ROW,
    BUTTON_PRIMARY_TEXT,
    FONTS,
    HOVER_EMERALD,
    HOVER_SECONDARY,
    MODAL_SIZES,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    UI_RADIUS,
)
from core.events import safe_gui_dispatch
from services.wol_sniffer_service import WolSnifferService
from ui.components.icons import get_icon


class WolSnifferModal(ctk.CTkToplevel):
    """Ventana modal para capturar en vivo paquetes Wake-on-LAN en UDP 7 y 9."""

    def __init__(self, parent):
        super().__init__(parent)
        self.sniffer = WolSnifferService()
        self._packet_count = 0

        w, h = MODAL_SIZES.get("wol_sniffer", (760, 520))
        self.title("Sniffer / Capturador de Magic Packets (UDP 7 y 9)")
        self.geometry(f"{w}x{h}")
        self.minsize(680, 440)
        self.configure(fg_color=BG_DARK)

        self.transient(parent)
        self.grab_set()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self._build_ui()
        self._start_sniffer()

    def _build_ui(self) -> None:
        header = ctk.CTkFrame(
            self,
            fg_color=BG_CARD,
            border_width=1,
            border_color=BG_BORDER,
            corner_radius=UI_RADIUS,
        )
        header.pack(fill=tk.X, padx=16, pady=(16, 10))

        title_wrap = ctk.CTkFrame(header, fg_color="transparent")
        title_wrap.pack(side=tk.LEFT, padx=14, pady=10, fill=tk.X, expand=True)

        ctk.CTkLabel(
            title_wrap,
            text="  Sniffer de Magic Packets WoL (UDP 7 y 9)",
            image=get_icon("search", TEXT_PRIMARY, 15),
            compound="left",
            font=FONTS["title_section"],
            text_color=TEXT_PRIMARY,
            anchor="w",
        ).pack(anchor="w")

        ctk.CTkLabel(
            title_wrap,
            text="Confirma si el paquete mágico llega a la red (depura router/switch vs tarjeta destino).",
            font=FONTS["caption_normal"],
            text_color=TEXT_MUTED,
            anchor="w",
        ).pack(anchor="w", pady=(2, 0))

        self.btn_toggle = ctk.CTkButton(
            header,
            text="Detener",
            font=FONTS["caption_bold"],
            fg_color=BG_BTN_SECONDARY,
            hover_color=HOVER_SECONDARY,
            border_width=1,
            border_color=BG_BORDER_BUTTON,
            text_color=TEXT_SECONDARY,
            width=0,
            height=30,
            corner_radius=UI_RADIUS,
            command=self._toggle_sniffer,
        )
        self.btn_toggle.pack(side=tk.RIGHT, padx=(6, 14), pady=10)

        ctk.CTkButton(
            header,
            text="Limpiar",
            font=FONTS["caption_bold"],
            fg_color=BG_BTN_SECONDARY,
            hover_color=HOVER_SECONDARY,
            border_width=1,
            border_color=BG_BORDER_BUTTON,
            text_color=TEXT_SECONDARY,
            width=0,
            height=30,
            corner_radius=UI_RADIUS,
            command=self._clear_log,
        ).pack(side=tk.RIGHT, padx=(0, 6), pady=10)

        banner = ctk.CTkFrame(
            self,
            fg_color=BG_ROW,
            border_width=1,
            border_color=BG_BORDER,
            corner_radius=UI_RADIUS,
        )
        banner.pack(fill=tk.X, padx=16, pady=(0, 8))

        self.lbl_status = ctk.CTkLabel(
            banner,
            text="Iniciando escucha UDP 7 y 9...",
            font=FONTS["mono_log"],
            text_color=TEXT_MUTED,
            anchor="w",
        )
        self.lbl_status.pack(fill=tk.X, padx=12, pady=8)

        self.log_box = ctk.CTkTextbox(
            self,
            font=FONTS["mono_log"],
            fg_color=BG_CONTAINER_DARK,
            text_color=TEXT_SECONDARY,
            border_width=1,
            border_color=BG_BORDER,
            corner_radius=UI_RADIUS,
            wrap="none",
        )
        self.log_box.pack(fill=tk.BOTH, expand=True, padx=16, pady=(0, 16))
        self.log_box.insert(
            "1.0",
            "Esperando Magic Packets en UDP 7 y 9...\n"
            "Consejo: pulsa 'Encender' desde otro equipo o desde KestrelWOL para verificar su llegada.\n"
            + "-" * 84
            + "\n",
        )
        self.log_box.configure(state="disabled")

    def _start_sniffer(self) -> None:
        ok, msg = self.sniffer.start(
            on_packet=lambda ev: safe_gui_dispatch(self, self._append_packet, ev),
            on_status=lambda st: safe_gui_dispatch(self, self._set_status, st, True),
        )
        if ok:
            self.btn_toggle.configure(text="Detener", fg_color=BG_BTN_SECONDARY, text_color=TEXT_SECONDARY)
            self._set_status(msg, True)
        else:
            self.btn_toggle.configure(text="Reintentar", fg_color=ACCENT_EMERALD, hover_color=HOVER_EMERALD, text_color=BUTTON_PRIMARY_TEXT)
            self._set_status(msg, False)

    def _toggle_sniffer(self) -> None:
        if self.sniffer.is_running:
            self.sniffer.stop()
            self.btn_toggle.configure(text="Iniciar", fg_color=ACCENT_EMERALD, hover_color=HOVER_EMERALD, text_color=BUTTON_PRIMARY_TEXT)
            self._set_status("Sniffer detenido por el usuario.", False)
        else:
            self._start_sniffer()

    def _set_status(self, text: str, ok: bool) -> None:
        if not self.winfo_exists():
            return
        color = ACCENT_EMERALD if ok else ACCENT_AMBER
        if "No se pudo abrir" in text:
            color = ACCENT_ROSE
        self.lbl_status.configure(text=text, text_color=color)

    def _append_packet(self, ev: Dict[str, Any]) -> None:
        if not self.winfo_exists():
            return
        self._packet_count += 1
        tag = "MAGIC PACKET OK" if ev["is_valid_wol"] else "DATAGRAMA NO-WOL"
        line = (
            f"[{ev['timestamp']}] #{self._packet_count:03d} | UDP:{ev['port']} | "
            f"Origen: {ev['source_ip']}:{ev['source_port']} | "
            f"MAC destino: {ev['target_mac']} | {ev['length']}B | {tag}\n"
        )
        self.log_box.configure(state="normal")
        self.log_box.insert(tk.END, line)
        self.log_box.see(tk.END)
        self.log_box.configure(state="disabled")

    def _clear_log(self) -> None:
        self._packet_count = 0
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", tk.END)
        self.log_box.configure(state="disabled")

    def _on_close(self) -> None:
        self.sniffer.stop()
        self.destroy()
