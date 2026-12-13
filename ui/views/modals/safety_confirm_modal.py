"""
Modal de Confirmación de Seguridad Laboral (ui/views/modals/safety_confirm_modal.py)
Cumplimiento: Directiva 2006/42/CE & RD 1215/1997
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
    BG_CONTAINER_DARK,
    BG_DARK,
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
from ui.components.icons import get_icon


class SafetyConfirmModal(ctk.CTkToplevel):
    """
    Diálogo modal de confirmación obligatoria previa a encendidos masivos:
    - Informa sobre los puestos que se van a encender.
    - Recuerda el retardo escalonado de 250 ms (REBT).
    - Exige certificación del operador de que la zona está despejada.
    """

    def __init__(
        self,
        parent,
        targets: List[Dict[str, Any]],
        scope_title: str,
        on_confirm: Optional[Callable[[List[Dict[str, Any]]], None]] = None,
        on_skip_future: Optional[Callable[[], None]] = None
    ):
        super().__init__(parent)
        self.targets = targets
        self.scope_title = scope_title
        self.on_confirm = on_confirm
        self.on_skip_future = on_skip_future

        w, h = MODAL_SIZES["safety_confirm"]
        self.title("Confirmación de Seguridad Operativa")
        self.geometry(f"{w}x{h}")
        self.minsize(w, h)
        self.configure(fg_color=BG_DARK)

        self.transient(parent)
        self.grab_set()

        self._build_ui()

    def _build_ui(self) -> None:
        card = ctk.CTkFrame(
            self,
            fg_color=BG_CARD,
            border_width=1,
            border_color=BG_BORDER,
            corner_radius=UI_RADIUS
        )
        card.pack(fill=tk.BOTH, expand=True, padx=16, pady=16)

        ctk.CTkLabel(
            card,
            text="  PREVENCIÓN DE RIESGOS LABORALES (RD 1215/1997)",
            image=get_icon("alert", ACCENT_AMBER, 15),
            compound="left",
            font=FONTS["title_section"],
            text_color=ACCENT_AMBER,
            anchor="w"
        ).pack(anchor="w", padx=16, pady=(16, 6))

        ctk.CTkLabel(
            card,
            text=f"Va a enviar una señal de encendido masivo para: {self.scope_title}",
            font=FONTS["body_bold"],
            text_color=TEXT_PRIMARY,
            anchor="w"
        ).pack(anchor="w", padx=16, pady=(0, 10))

        # Desglose de puestos
        breakdown = ctk.CTkFrame(
            card,
            fg_color=BG_CONTAINER_DARK,
            border_width=1,
            border_color=BG_BORDER,
            corner_radius=UI_RADIUS
        )
        breakdown.pack(fill=tk.X, padx=16, pady=(0, 10))

        ctk.CTkLabel(
            breakdown,
            text=f"Total de equipos a encender: {len(self.targets)} equipo(s)",
            font=FONTS["mono_data"],
            text_color=ACCENT_EMERALD,
            anchor="w"
        ).pack(anchor="w", padx=12, pady=(10, 10))

        # Aviso REBT
        elec_box = ctk.CTkFrame(card, fg_color="transparent")
        elec_box.pack(fill=tk.X, padx=16, pady=(0, 12))

        ctk.CTkLabel(
            elec_box,
            text="REBT / UNE-EN 62040: El encendido se ejecutará con retardo escalonado de 250 ms\n"
                 "entre paquetes para proteger contra picos de corriente (inrush current) en SAIs.",
            font=FONTS["caption_normal"],
            text_color=TEXT_MUTED,
            justify="left",
            anchor="w"
        ).pack(anchor="w")

        if not self.targets:
            ctk.CTkLabel(
                card,
                text="No hay equipos en la lista seleccionada.",
                font=FONTS["body_bold"],
                text_color=ACCENT_ROSE
            ).pack(pady=10)

            ctk.CTkButton(
                card,
                text="Entendido",
                font=FONTS["body_normal"],
                fg_color=BG_BTN_SECONDARY,
                hover_color=HOVER_SECONDARY,
                border_width=1,
                border_color=BG_BORDER_BUTTON,
                text_color=TEXT_SECONDARY,
                height=30,
                corner_radius=UI_RADIUS,
                command=self.destroy
            ).pack(side=tk.RIGHT, padx=16, pady=10)
        else:
            self.chk_safe = ctk.BooleanVar(value=False)
            chk = ctk.CTkCheckBox(
                card,
                text=" Certifico que el área física y periféricos están despejados sin operarios en riesgo",
                variable=self.chk_safe,
                font=FONTS["body_bold"],
                text_color=TEXT_PRIMARY,
                fg_color=ACCENT_EMERALD,
                hover_color=HOVER_EMERALD,
                border_color=BG_BORDER_BUTTON,
                corner_radius=4,
                command=self._on_check_toggle
            )
            chk.pack(anchor="w", padx=16, pady=(0, 16))

            btn_box = ctk.CTkFrame(card, fg_color="transparent")
            btn_box.pack(fill=tk.X, padx=16, pady=(0, 12))

            ctk.CTkButton(
                btn_box,
                text="Cancelar",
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
            ).pack(side=tk.LEFT)

            self.btn_confirm = ctk.CTkButton(
                btn_box,
                text="Confirmar y Encender",
                image=get_icon("power", TEXT_MUTED, 14),
                compound="left",
                font=FONTS["body_bold"],
                fg_color=BG_BTN_SECONDARY,
                hover_color=HOVER_EMERALD,
                border_width=1,
                border_color=BG_BORDER_BUTTON,
                text_color=TEXT_MUTED,
                width=0,
                height=30,
                corner_radius=UI_RADIUS,
                state="disabled",
                command=self._confirm
            )
            self.btn_confirm.pack(side=tk.RIGHT)

            if self.on_skip_future:
                ctk.CTkButton(
                    btn_box,
                    text="No me avises más",
                    font=FONTS["caption_bold"],
                    fg_color=BG_BTN_SECONDARY,
                    hover_color=HOVER_SECONDARY,
                    border_width=1,
                    border_color=BG_BORDER_BUTTON,
                    text_color=TEXT_SECONDARY,
                    width=0,
                    height=30,
                    corner_radius=UI_RADIUS,
                    command=self._skip_and_confirm
                ).pack(side=tk.RIGHT, padx=(0, 8))

    def _on_check_toggle(self) -> None:
        if hasattr(self, "btn_confirm"):
            if self.chk_safe.get():
                self.btn_confirm.configure(
                    state="normal",
                    fg_color=ACCENT_EMERALD,
                    border_color=ACCENT_EMERALD,
                    text_color=BUTTON_PRIMARY_TEXT,
                    image=get_icon("power", BUTTON_PRIMARY_TEXT, 14)
                )
            else:
                self.btn_confirm.configure(
                    state="disabled",
                    fg_color=BG_BTN_SECONDARY,
                    border_color=BG_BORDER_BUTTON,
                    text_color=TEXT_MUTED,
                    image=get_icon("power", TEXT_MUTED, 14)
                )

    def _confirm(self) -> None:
        self.destroy()
        if self.on_confirm:
            self.on_confirm(self.targets)

    def _skip_and_confirm(self) -> None:
        """Guarda la preferencia de no volver a avisar y ejecuta el encendido."""
        if self.on_skip_future:
            self.on_skip_future()
        self.destroy()
        if self.on_confirm:
            self.on_confirm(self.targets)
