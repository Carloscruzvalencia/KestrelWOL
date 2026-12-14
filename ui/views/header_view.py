"""
Vista de Cabecera y Barra de Acciones Globales (ui/views/header_view.py)
KestrelWOL - CustomTkinter (Industrial Enterprise Dark Mode)
"""

import tkinter as tk
from typing import Callable, Optional
import customtkinter as ctk

try:
    from PIL import Image
except ImportError:
    Image = None  # type: ignore[assignment]

from core.config import (
    ACCENT_EMERALD,
    APP_SUBTITLE,
    APP_TITLE,
    ASSETS_DIR,
    BG_BORDER,
    BG_BORDER_BUTTON,
    BG_BTN_SECONDARY,
    BG_CARD,
    BG_ROW,
    BUTTON_PRIMARY_TEXT,
    FONTS,
    HOVER_EMERALD,
    HOVER_SECONDARY,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    UI_RADIUS,
)
from ui.components.icons import get_icon, get_status_dot


class HeaderView(ctk.CTkFrame):
    """
    Cabecera superior:
    - Título y descripción operativa de la aplicación.
    - Acciones secundarias monocromas (#1A1E26) + CTA primario único (#10B981).
    - Totalmente desacoplada: notifica al orquestador a través de callbacks.
    """

    def __init__(
        self,
        parent,
        on_open_terms: Optional[Callable[[], None]] = None,
        on_open_audit: Optional[Callable[[], None]] = None,
        on_open_diagnostic: Optional[Callable[[], None]] = None,
        on_toggle_kiosk: Optional[Callable[[], None]] = None,
        on_wake_all: Optional[Callable[[], None]] = None,
        on_import_csv: Optional[Callable[[], None]] = None,
        on_export_csv: Optional[Callable[[], None]] = None,
        **kwargs
    ):
        super().__init__(
            parent,
            fg_color=BG_CARD,
            border_width=1,
            border_color=BG_BORDER,
            corner_radius=UI_RADIUS,
            **kwargs
        )
        self.on_open_terms = on_open_terms
        self.on_open_audit = on_open_audit
        self.on_open_diagnostic = on_open_diagnostic
        self.on_toggle_kiosk = on_toggle_kiosk
        self.on_wake_all = on_wake_all
        self.on_import_csv = on_import_csv
        self.on_export_csv = on_export_csv
        self._admin_buttons = []
        self._brand_logo_img = None

        self._build_ui()

    def _build_ui(self) -> None:
        title_box = ctk.CTkFrame(self, fg_color="transparent")
        title_box.pack(side=tk.LEFT, padx=16, pady=12)

        title_row = ctk.CTkFrame(title_box, fg_color="transparent")
        title_row.pack(anchor="w")

        logo_path = ASSETS_DIR / "logo-mark.png"
        if not logo_path.exists():
            logo_path = ASSETS_DIR / "logo-icon.png"
        if Image is not None and logo_path.exists():
            try:
                pil_logo = Image.open(logo_path).convert("RGBA")
                self._brand_logo_img = ctk.CTkImage(
                    light_image=pil_logo,
                    dark_image=pil_logo,
                    size=(34, 34),
                )
                lbl_logo = ctk.CTkLabel(
                    title_row,
                    text="",
                    image=self._brand_logo_img,
                )
                lbl_logo.pack(side=tk.LEFT, padx=(0, 10))
            except Exception:
                pass

        lbl_title = ctk.CTkLabel(
            title_row,
            text=APP_TITLE,
            font=FONTS["title_main"],
            text_color=TEXT_PRIMARY,
            anchor="w"
        )
        lbl_title.pack(side=tk.LEFT)

        self.lbl_daemon_badge = ctk.CTkLabel(
            title_row,
            text="  DAEMON ACTIVO",
            image=get_status_dot(ACCENT_EMERALD, 6),
            compound="left",
            font=FONTS["micro"],
            text_color=ACCENT_EMERALD,
            fg_color=BG_ROW,
            corner_radius=UI_RADIUS,
            padx=8,
            pady=2,
        )

        lbl_sub = ctk.CTkLabel(
            title_box,
            text=APP_SUBTITLE,
            font=FONTS["caption_normal"],
            text_color=TEXT_MUTED,
            anchor="w"
        )
        lbl_sub.pack(anchor="w")

        # Botonera derecha
        btn_box = ctk.CTkFrame(self, fg_color="transparent")
        btn_box.pack(side=tk.RIGHT, padx=16, pady=12)

        sec_btn_kwargs = {
            "font": FONTS["caption_bold"],
            "fg_color": BG_BTN_SECONDARY,
            "hover_color": HOVER_SECONDARY,
            "border_width": 1,
            "border_color": BG_BORDER_BUTTON,
            "text_color": TEXT_SECONDARY,
            "width": 0,
            "height": 32,
            "corner_radius": UI_RADIUS,
        }

        # Botón Diagnosticar / Preparar PC Destino (BIOS / Windows WoL)
        b_diag = ctk.CTkButton(
            btn_box,
            text="Diagnosticar / Preparar PC",
            image=get_icon("sliders", TEXT_SECONDARY, 14),
            compound="left",
            command=lambda: self.on_open_diagnostic() if self.on_open_diagnostic else None,
            **sec_btn_kwargs
        )
        b_diag.pack(side=tk.LEFT, padx=(0, 6))
        self._admin_buttons.append(b_diag)

        # Botón Importar CSV
        b_imp = ctk.CTkButton(
            btn_box,
            text="Importar CSV",
            image=get_icon("upload", TEXT_SECONDARY, 14),
            compound="left",
            command=lambda: self.on_import_csv() if self.on_import_csv else None,
            **sec_btn_kwargs
        )
        b_imp.pack(side=tk.LEFT, padx=(0, 6))
        self._admin_buttons.append(b_imp)

        # Botón Exportar CSV
        b_exp = ctk.CTkButton(
            btn_box,
            text="Exportar CSV",
            image=get_icon("download", TEXT_SECONDARY, 14),
            compound="left",
            command=lambda: self.on_export_csv() if self.on_export_csv else None,
            **sec_btn_kwargs
        )
        b_exp.pack(side=tk.LEFT, padx=(0, 6))
        self._admin_buttons.append(b_exp)

        # Botón Términos y Normativas
        b_terms = ctk.CTkButton(
            btn_box,
            text="Términos",
            image=get_icon("shield", TEXT_SECONDARY, 14),
            compound="left",
            command=lambda: self.on_open_terms() if self.on_open_terms else None,
            **sec_btn_kwargs
        )
        b_terms.pack(side=tk.LEFT, padx=(0, 6))
        self._admin_buttons.append(b_terms)

        # Botón Registro de Auditoría
        b_audit = ctk.CTkButton(
            btn_box,
            text="Auditoría",
            image=get_icon("file", TEXT_SECONDARY, 14),
            compound="left",
            command=lambda: self.on_open_audit() if self.on_open_audit else None,
            **sec_btn_kwargs
        )
        b_audit.pack(side=tk.LEFT, padx=(0, 6))
        self._admin_buttons.append(b_audit)

        # Botón Modo Kiosco (Solo Lectura con PIN)
        self.btn_kiosk = ctk.CTkButton(
            btn_box,
            text="Kiosco",
            image=get_icon("shield", TEXT_SECONDARY, 14),
            compound="left",
            command=lambda: self.on_toggle_kiosk() if self.on_toggle_kiosk else None,
            **sec_btn_kwargs
        )
        self.btn_kiosk.pack(side=tk.LEFT, padx=(0, 8))

        # Único botón CTA primario global (Verde Esmeralda)
        self.btn_wake_all = ctk.CTkButton(
            btn_box,
            text="ENCENDER TODOS",
            image=get_icon("power", BUTTON_PRIMARY_TEXT, 14),
            compound="left",
            font=FONTS["body_bold"],
            fg_color=ACCENT_EMERALD,
            hover_color=HOVER_EMERALD,
            text_color=BUTTON_PRIMARY_TEXT,
            width=0,
            height=32,
            corner_radius=UI_RADIUS,
            command=lambda: self.on_wake_all() if self.on_wake_all else None
        )
        self.btn_wake_all.pack(side=tk.LEFT)

    def set_kiosk_mode(self, enabled: bool) -> None:
        """En modo Kiosco oculta acciones administrativas y deja solo Encender y Desbloquear."""
        if enabled:
            for btn in self._admin_buttons:
                btn.pack_forget()
            self.btn_kiosk.configure(text="Desbloquear Kiosco")
        else:
            self.btn_kiosk.pack_forget()
            self.btn_wake_all.pack_forget()
            for btn in self._admin_buttons:
                btn.pack(side=tk.LEFT, padx=(0, 6))
            self.btn_kiosk.configure(text="Kiosco")
            self.btn_kiosk.pack(side=tk.LEFT, padx=(0, 8))
            self.btn_wake_all.pack(side=tk.LEFT)

    def set_daemon_mode(self, active: bool) -> None:
        """Muestra u oculta el indicador discreto DAEMON ACTIVO en la cabecera."""
        if active:
            if not self.lbl_daemon_badge.winfo_ismapped():
                self.lbl_daemon_badge.pack(side=tk.LEFT, padx=(10, 0))
        else:
            if self.lbl_daemon_badge.winfo_ismapped():
                self.lbl_daemon_badge.pack_forget()
