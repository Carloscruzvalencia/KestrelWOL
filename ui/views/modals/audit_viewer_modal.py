"""
Modal de Registro de Auditoría Forense (ui/views/modals/audit_viewer_modal.py)
Cumplimiento: Directiva NIS 2 y Esquema Nacional de Seguridad (ENS)
"""

import tkinter as tk
from typing import Optional
import customtkinter as ctk

from core.config import (
    ACCENT_EMERALD,
    ACCENT_ROSE,
    AUDIT_LOG_FILE,
    BG_BORDER,
    BG_BORDER_BUTTON,
    BG_BTN_SECONDARY,
    BG_CARD,
    BG_CONTAINER_DARK,
    BG_DARK,
    BG_ROW,
    FONTS,
    HOVER_SECONDARY,
    MODAL_SIZES,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    UI_RADIUS,
)
from services.audit_service import AuditService
from ui.components.icons import get_icon


class AuditViewerModal(ctk.CTkToplevel):
    """
    Visor interactivo del registro local audit.log:
    - Lectura inmutable protegida contra bloqueos.
    - Botón de refresco instantáneo.
    - Cumplimiento de trazabilidad NIS 2 / ENS.
    """

    def __init__(self, parent, audit_service: Optional[AuditService] = None):
        super().__init__(parent)
        self.audit = audit_service or AuditService()

        w, h = MODAL_SIZES["audit_viewer"]
        self.title("Registro de Auditoría y Trazabilidad (NIS 2 / ENS)")
        self.geometry(f"{w}x{h}")
        self.minsize(w, h)
        self.configure(fg_color=BG_DARK)

        self.transient(parent)
        self.grab_set()

        self._build_ui()
        self.load_log()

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
            text="  Registro Local de Auditoría (audit.log)",
            image=get_icon("file", TEXT_PRIMARY, 15),
            compound="left",
            font=FONTS["title_section"],
            text_color=TEXT_PRIMARY
        ).pack(side=tk.LEFT, padx=14, pady=10)

        ctk.CTkButton(
            header,
            text="Refrescar",
            image=get_icon("refresh", TEXT_SECONDARY, 14),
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
            command=self.load_log
        ).pack(side=tk.RIGHT, padx=(6, 14), pady=10)

        ctk.CTkButton(
            header,
            text="Verificar Integridad",
            image=get_icon("shield", TEXT_SECONDARY, 14),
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
            command=self.verify_integrity
        ).pack(side=tk.RIGHT, padx=(0, 6), pady=10)

        self.integrity_banner = ctk.CTkFrame(
            self,
            fg_color=BG_ROW,
            border_width=1,
            border_color=BG_BORDER,
            corner_radius=UI_RADIUS,
        )
        self.integrity_banner.pack(fill=tk.X, padx=16, pady=(0, 8))

        self.lbl_integrity = ctk.CTkLabel(
            self.integrity_banner,
            text="Pulsa 'Verificar Integridad' para validar la cadena criptográfica SHA-256.",
            font=FONTS["caption_bold"],
            text_color=TEXT_MUTED,
            anchor="w",
        )
        self.lbl_integrity.pack(fill=tk.X, padx=12, pady=6)

        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.pack(side=tk.BOTTOM, fill=tk.X, padx=16, pady=(0, 14))

        ctk.CTkLabel(
            footer,
            text=f"Ruta: {AUDIT_LOG_FILE}",
            font=FONTS["mono_log"],
            text_color=TEXT_MUTED
        ).pack(side=tk.LEFT)

        ctk.CTkButton(
            footer,
            text="Cerrar",
            font=FONTS["body_normal"],
            fg_color=BG_BTN_SECONDARY,
            hover_color=HOVER_SECONDARY,
            border_width=1,
            border_color=BG_BORDER_BUTTON,
            text_color=TEXT_SECONDARY,
            width=0,
            height=30,
            corner_radius=UI_RADIUS,
            command=self.destroy
        ).pack(side=tk.RIGHT)

        self.txt_log = ctk.CTkTextbox(
            self,
            font=FONTS["mono_log"],
            fg_color=BG_CONTAINER_DARK,
            border_width=1,
            border_color=BG_BORDER,
            text_color=TEXT_SECONDARY,
            corner_radius=UI_RADIUS
        )
        self.txt_log.pack(fill=tk.BOTH, expand=True, padx=16, pady=(0, 10))

    def load_log(self) -> None:
        lines = self.audit.read_last_entries(max_lines=200)
        self.txt_log.configure(state="normal")
        self.txt_log.delete("1.0", tk.END)
        if lines:
            self.txt_log.insert(tk.END, "".join(lines))
            self.txt_log.see(tk.END)
        else:
            self.txt_log.insert(tk.END, "El archivo audit.log aún no contiene registros.\n")
        self.txt_log.configure(state="disabled")

    def verify_integrity(self) -> None:
        """Verifica toda la cadena SHA-256 de audit.log y alerta en rojo si está rota."""
        res = self.audit.verify_integrity()
        if res.get("valid"):
            self.integrity_banner.configure(fg_color="#0D1F18", border_color=ACCENT_EMERALD)
            self.lbl_integrity.configure(text=res["message"], text_color=ACCENT_EMERALD)
        else:
            self.integrity_banner.configure(fg_color="#2A1114", border_color=ACCENT_ROSE)
            self.lbl_integrity.configure(text=res["message"], text_color=ACCENT_ROSE)
