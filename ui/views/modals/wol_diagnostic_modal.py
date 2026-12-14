"""
Modal de Diagnóstico WoL y Preparación de PC Destino (ui/views/modals/wol_diagnostic_modal.py)
KestrelWOL - CustomTkinter (Aplicación de Escritorio Windows, Offline-First)

Ayuda a eliminar "el muro invisible de BIOS/Windows" (Inicio Rápido, Wake on Magic Packet,
Energy Efficient Ethernet y ErP Ready en BIOS) con diagnóstico local y generador de script .ps1
auto-elevable de 1 clic.
"""

from pathlib import Path
import threading
import tkinter as tk
from tkinter import filedialog, messagebox
from typing import Any, Dict, Optional
import customtkinter as ctk

from core.config import (
    ACCENT_AMBER,
    ACCENT_BLUE,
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
from services.audit_service import AuditService
from services.wol_diagnostic_service import WolDiagnosticService
from ui.components.icons import get_icon
from ui.views.modals.wol_sniffer_modal import WolSnifferModal


_STATUS_STYLES: Dict[str, Dict[str, str]] = {
    "ok": {"badge": "OK", "color": ACCENT_EMERALD},
    "error": {"badge": "BLOQUEO", "color": ACCENT_ROSE},
    "warning": {"badge": "AVISO", "color": ACCENT_AMBER},
    "info": {"badge": "BIOS", "color": ACCENT_BLUE},
}


class WolDiagnosticModal(ctk.CTkToplevel):
    """
    Diálogo modal de diagnóstico WoL local y generación de script .ps1 de 1 clic
    para preparar cualquier ordenador destino Windows.
    """

    def __init__(self, parent, audit_service: Optional[AuditService] = None):
        super().__init__(parent)
        self.audit = audit_service or AuditService()
        self._preview_visible = False
        self._include_bat_var = tk.BooleanVar(value=True)

        w, h = MODAL_SIZES["wol_diagnostic"]
        self.title("Diagnosticar / Preparar PC Destino (BIOS y Windows WoL)")
        self.geometry(f"{w}x{h}")
        self.minsize(740, 560)
        self.configure(fg_color=BG_DARK)

        self.transient(parent)
        self.grab_set()

        self._build_ui()
        self.run_local_diagnostic()

    def _build_ui(self) -> None:
        # 1. Cabecera del Modal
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
            text="  Diagnosticar / Preparar PC Destino (Muro BIOS / Windows)",
            image=get_icon("sliders", TEXT_PRIMARY, 15),
            compound="left",
            font=FONTS["title_section"],
            text_color=TEXT_PRIMARY,
            anchor="w",
        ).pack(anchor="w")

        ctk.CTkLabel(
            title_wrap,
            text=(
                "El 80 % de fallos WoL se deben a Inicio Rápido de Windows (Fast Startup), "
                "EEE en el driver de red o ErP Ready activo en BIOS."
            ),
            font=FONTS["caption_normal"],
            text_color=TEXT_MUTED,
            anchor="w",
        ).pack(anchor="w", pady=(2, 0))

        self.btn_recheck = ctk.CTkButton(
            header,
            text="Re-analizar este PC",
            image=get_icon("refresh", TEXT_SECONDARY, 14),
            compound="left",
            font=FONTS["caption_bold"],
            fg_color=BG_BTN_SECONDARY,
            hover_color=HOVER_SECONDARY,
            border_width=1,
            border_color=BG_BORDER_BUTTON,
            text_color=TEXT_SECONDARY,
            width=0,
            height=30,
            corner_radius=UI_RADIUS,
            command=self.run_local_diagnostic,
        )
        self.btn_recheck.pack(side=tk.RIGHT, padx=(6, 14), pady=10)

        ctk.CTkButton(
            header,
            text="Sniffer UDP 7/9",
            image=get_icon("search", TEXT_SECONDARY, 14),
            compound="left",
            font=FONTS["caption_bold"],
            fg_color=BG_BTN_SECONDARY,
            hover_color=HOVER_SECONDARY,
            border_width=1,
            border_color=BG_BORDER_BUTTON,
            text_color=TEXT_SECONDARY,
            width=0,
            height=30,
            corner_radius=UI_RADIUS,
            command=lambda: WolSnifferModal(self),
        ).pack(side=tk.RIGHT, padx=(0, 6), pady=10)

        # 2. Banner de Resumen de Diagnóstico Local
        self.summary_banner = ctk.CTkFrame(
            self,
            fg_color=BG_ROW,
            border_width=1,
            border_color=BG_BORDER,
            corner_radius=UI_RADIUS,
        )
        self.summary_banner.pack(fill=tk.X, padx=16, pady=(0, 8))

        self.lbl_summary = ctk.CTkLabel(
            self.summary_banner,
            text="Analizando Fast Startup y adaptadores físicos de este equipo...",
            font=FONTS["body_bold"],
            text_color=TEXT_MUTED,
            anchor="w",
        )
        self.lbl_summary.pack(fill=tk.X, padx=12, pady=8)

        # 3. Resultados del Diagnóstico (Scrollable)
        self.results_scroll = ctk.CTkScrollableFrame(
            self,
            fg_color=BG_CONTAINER_DARK,
            border_width=1,
            border_color=BG_BORDER,
            corner_radius=UI_RADIUS,
            height=230,
        )
        self.results_scroll.pack(fill=tk.BOTH, expand=True, padx=16, pady=(0, 10))

        # Vista previa opcional del script .ps1 (oculta por defecto)
        self.preview_box = ctk.CTkTextbox(
            self,
            font=FONTS["mono_log"],
            fg_color=BG_CONTAINER_DARK,
            text_color=TEXT_SECONDARY,
            border_width=1,
            border_color=BG_BORDER,
            corner_radius=UI_RADIUS,
            height=150,
            wrap="none",
        )

        # 4. Panel de Generación de Script .ps1 de 1 Clic para el PC Destino
        export_card = ctk.CTkFrame(
            self,
            fg_color=BG_CARD,
            border_width=1,
            border_color=BG_BORDER,
            corner_radius=UI_RADIUS,
        )
        export_card.pack(fill=tk.X, padx=16, pady=(0, 16))

        ctk.CTkLabel(
            export_card,
            text="Preparar cualquier PC destino (Script PowerShell .ps1 de 1 clic)",
            font=FONTS["body_bold"],
            text_color=TEXT_PRIMARY,
            anchor="w",
        ).pack(fill=tk.X, padx=14, pady=(12, 2))

        ctk.CTkLabel(
            export_card,
            text=(
                "Genera un script auditable y 100 % offline para ejecutar en el ordenador destino: "
                "se eleva como Administrador, desactiva Fast Startup, activa Wake on Magic Packet, "
                "desactiva EEE y muestra su MAC e IPv4 listas para registrar en KestrelWOL."
            ),
            font=FONTS["caption_normal"],
            text_color=TEXT_MUTED,
            anchor="w",
            justify="left",
            wraplength=780,
        ).pack(fill=tk.X, padx=14, pady=(0, 8))

        controls_row = ctk.CTkFrame(export_card, fg_color="transparent")
        controls_row.pack(fill=tk.X, padx=14, pady=(0, 12))

        ctk.CTkCheckBox(
            controls_row,
            text="Incluir lanzador .bat de doble clic (recomendado en Windows)",
            variable=self._include_bat_var,
            font=FONTS["caption_normal"],
            text_color=TEXT_SECONDARY,
            fg_color=ACCENT_EMERALD,
            hover_color=HOVER_EMERALD,
            border_color=BG_BORDER_BUTTON,
            checkbox_width=16,
            checkbox_height=16,
        ).pack(side=tk.LEFT)

        ctk.CTkButton(
            controls_row,
            text="Generar setup_wol_client.ps1 (Zero-Touch)",
            image=get_icon("download", BUTTON_PRIMARY_TEXT, 14),
            compound="left",
            font=FONTS["body_bold"],
            fg_color=ACCENT_EMERALD,
            hover_color=HOVER_EMERALD,
            text_color=BUTTON_PRIMARY_TEXT,
            width=0,
            height=34,
            corner_radius=UI_RADIUS,
            command=self._handle_export_script,
        ).pack(side=tk.RIGHT)

        self.btn_preview = ctk.CTkButton(
            controls_row,
            text="Ver código .ps1",
            image=get_icon("terminal", TEXT_SECONDARY, 14),
            compound="left",
            font=FONTS["caption_bold"],
            fg_color=BG_BTN_SECONDARY,
            hover_color=HOVER_SECONDARY,
            border_width=1,
            border_color=BG_BORDER_BUTTON,
            text_color=TEXT_SECONDARY,
            width=0,
            height=34,
            corner_radius=UI_RADIUS,
            command=self._toggle_preview,
        )
        self.btn_preview.pack(side=tk.RIGHT, padx=(0, 8))

    def run_local_diagnostic(self) -> None:
        """Ejecuta el diagnóstico local en un hilo secundario para no bloquear la GUI."""
        self.btn_recheck.configure(state="disabled")
        self.lbl_summary.configure(
            text="Analizando Fast Startup y adaptadores físicos de este equipo...",
            text_color=ACCENT_BLUE,
        )

        def _worker() -> None:
            try:
                report = WolDiagnosticService.diagnose_local_pc()
            except Exception as exc:
                report = {
                    "overall": "warning",
                    "summary": "No se pudo completar el diagnóstico local.",
                    "checks": [
                        {
                            "id": "diag_exception",
                            "title": "Error en el diagnóstico local",
                            "status": "warning",
                            "value": "Error",
                            "detail": str(exc),
                        }
                    ],
                }
            safe_gui_dispatch(self, self._render_report, report)

        threading.Thread(target=_worker, daemon=True).start()

    def _render_report(self, report: Dict[str, Any]) -> None:
        if not self.winfo_exists():
            return
        self.btn_recheck.configure(state="normal")

        overall = report.get("overall", "info")
        style = _STATUS_STYLES.get(overall, _STATUS_STYLES["info"])
        self.lbl_summary.configure(
            text=f"[{style['badge']}] {report.get('summary', '')}",
            text_color=style["color"],
        )

        for widget in self.results_scroll.winfo_children():
            widget.destroy()

        for item in report.get("checks", []):
            item_style = _STATUS_STYLES.get(item.get("status", "info"), _STATUS_STYLES["info"])
            row = ctk.CTkFrame(
                self.results_scroll,
                fg_color=BG_CARD,
                border_width=1,
                border_color=BG_BORDER,
                corner_radius=UI_RADIUS,
            )
            row.pack(fill=tk.X, padx=6, pady=4)

            top_line = ctk.CTkFrame(row, fg_color="transparent")
            top_line.pack(fill=tk.X, padx=10, pady=(8, 2))

            ctk.CTkLabel(
                top_line,
                text=f" {item_style['badge']} ",
                font=FONTS["caption_bold"],
                text_color=item_style["color"],
                fg_color=BG_ROW,
                corner_radius=4,
            ).pack(side=tk.LEFT, padx=(0, 8))

            ctk.CTkLabel(
                top_line,
                text=item.get("title", ""),
                font=FONTS["body_bold"],
                text_color=TEXT_PRIMARY,
                anchor="w",
            ).pack(side=tk.LEFT, fill=tk.X, expand=True)

            ctk.CTkLabel(
                top_line,
                text=item.get("value", ""),
                font=FONTS["mono_log"],
                text_color=item_style["color"],
                anchor="e",
            ).pack(side=tk.RIGHT)

            ctk.CTkLabel(
                row,
                text=item.get("detail", ""),
                font=FONTS["caption_normal"],
                text_color=TEXT_MUTED,
                anchor="w",
                justify="left",
                wraplength=750,
            ).pack(fill=tk.X, padx=10, pady=(0, 8))

    def _toggle_preview(self) -> None:
        if self._preview_visible:
            self.preview_box.pack_forget()
            self._preview_visible = False
            self.btn_preview.configure(text="Ver código .ps1")
        else:
            self.preview_box.configure(state="normal")
            self.preview_box.delete("1.0", tk.END)
            self.preview_box.insert("1.0", WolDiagnosticService.generate_target_setup_script())
            self.preview_box.configure(state="disabled")
            self.preview_box.pack(fill=tk.X, padx=16, pady=(0, 10))
            self._preview_visible = True
            self.btn_preview.configure(text="Ocultar código .ps1")

    def _handle_export_script(self) -> None:
        filepath_str = filedialog.asksaveasfilename(
            parent=self,
            title="Guardar script de preparación Wake-on-LAN (.ps1)",
            defaultextension=".ps1",
            initialfile=WolDiagnosticService.DEFAULT_SCRIPT_FILENAME,
            filetypes=[("Script PowerShell (*.ps1)", "*.ps1"), ("Todos los archivos", "*.*")],
        )
        if not filepath_str:
            return

        include_bat = bool(self._include_bat_var.get())
        ok, msg = WolDiagnosticService.export_target_setup_script(
            Path(filepath_str),
            create_bat_launcher=include_bat,
        )
        try:
            self.audit.log(
                "WOL_PREP_SCRIPT_EXPORT",
                status="SUCCESS" if ok else "ERROR",
                details=f"Script .ps1 generado en {Path(filepath_str).name} (bat={include_bat})",
            )
        except Exception:
            pass
        if ok:
            messagebox.showinfo(
                "Script .ps1 generado",
                f"{msg}\n\nCopia el archivo al PC destino y ejecútalo para desactivar Fast Startup, "
                "activar Wake on Magic Packet y desactivar EEE en 1 clic.",
                parent=self,
            )
        else:
            messagebox.showerror("Error al generar script", msg, parent=self)
