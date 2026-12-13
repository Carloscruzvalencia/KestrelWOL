"""
Servicio de Resolución Offline de Fabricantes MAC / IEEE OUI (services/oui_service.py)
KestrelWOL - Arquitectura Offline-First

Carga bajo demanda el diccionario local comprimido (`services/oui_db.zlib`)
con prefijos IEEE MA-L (24 bits), MA-M (28 bits) y MA-S (36 bits) para
identificar fabricantes de tarjetas de red, placas base y visores VR al instante
sin depender de NetBIOS/mDNS ni conexión a Internet.
"""

import json
from pathlib import Path
import re
import sys
import threading
import zlib
from typing import Dict, Optional


class OuiService:
    """Resolución instantánea y 100% offline de fabricante por prefijo MAC (OUI)."""

    _lock = threading.Lock()
    _loaded = False
    _oui_24: Dict[str, str] = {}
    _oui_ext: Dict[int, Dict[str, str]] = {}

    @classmethod
    def _resolve_db_path(cls) -> Path:
        if getattr(sys, "frozen", False):
            meipass = getattr(sys, "_MEIPASS", None)
            if meipass:
                candidate = Path(meipass) / "services" / "oui_db.zlib"
                if candidate.exists():
                    return candidate
        return Path(__file__).resolve().parent / "oui_db.zlib"

    @classmethod
    def _ensure_loaded(cls) -> None:
        if cls._loaded:
            return
        with cls._lock:
            if cls._loaded:
                return
            db_path = cls._resolve_db_path()
            if db_path.exists():
                try:
                    raw = zlib.decompress(db_path.read_bytes()).decode("utf-8")
                    data = json.loads(raw)
                    cls._oui_24 = data.get("24", {})
                    ext_raw = data.get("ext", {})
                    cls._oui_ext = {int(bits): mapping for bits, mapping in ext_raw.items()}
                except Exception:
                    cls._oui_24 = {}
                    cls._oui_ext = {}
            cls._loaded = True

    @classmethod
    def lookup(cls, mac: Optional[str]) -> str:
        """
        Devuelve el fabricante IEEE correspondiente a una dirección MAC.
        Si no aparece en el registro IEEE y tiene el bit LAA activo, indica MAC aleatoria/local.
        """
        if not mac or not isinstance(mac, str):
            return "Desconocido"

        clean = re.sub(r"[^0-9a-fA-F]", "", mac).upper()
        if len(clean) < 6:
            return "Desconocido"

        cls._ensure_loaded()

        # 1. Comprobar bloques extendidos más específicos primero (36 bits, 28 bits, etc.)
        for bits in sorted(cls._oui_ext.keys(), reverse=True):
            nibbles = bits // 4
            if len(clean) >= nibbles:
                prefix = clean[:nibbles]
                vendor = cls._oui_ext[bits].get(prefix)
                if vendor:
                    return vendor

        # 2. Comprobar bloque estándar OUI de 24 bits (MA-L)
        vendor = cls._oui_24.get(clean[:6])
        if vendor:
            return vendor

        # 3. Detectar bit de Administración Local (LAA: 2º dígito hex en 2, 6, A, E)
        if clean[1] in ("2", "6", "A", "E"):
            return "MAC aleatoria (Local / LAA)"

        return "Desconocido"
