"""
Servicio de Persistencia y Normalización Canónica (services/storage_service.py)
KestrelWOL - Arquitectura Offline-First
"""

import datetime
import json
import os
from pathlib import Path
import shutil
import stat
import threading
import time
from typing import Any, Dict, List, Optional

from core.config import (
    APP_VERSION,
    IGNORED_FILE,
    KIOSK_PREFS_FILE,
    MACHINES_FILE,
    SAFETY_PREFS_FILE,
    TERMS_FILE,
)
from services.csv_inventory_io import CsvInventoryMixin
from services.kiosk_pin_store import KioskPinStoreMixin
from services.system_service import SystemService


class StorageService(KioskPinStoreMixin, CsvInventoryMixin):
    """
    Gestiona la persistencia de datos en archivos JSON locales de forma atómica y thread-safe.
    Delega PIN Kiosco en `KioskPinStoreMixin` e I/O CSV en `CsvInventoryMixin`.
    """
    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super(StorageService, cls).__new__(cls)
                cls._instance._initialized = False
            return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._file_lock = threading.RLock()
        self._initialized = True

    def _kiosk_prefs_path(self) -> Path:
        return KIOSK_PREFS_FILE

    def _machines_path(self) -> Path:
        return MACHINES_FILE

    # --------------------------------------------------------------------------
    # 1. NORMALIZACIÓN CANÓNICA DE ZONAS
    # --------------------------------------------------------------------------
    def canonicalize_zone(self, raw_zone: Optional[str], machines: Optional[List[Dict[str, Any]]] = None) -> str:
        """
        Normaliza de manera canónica e insensible a mayúsculas/minúsculas el nombre de zona.
        Si ya existe una zona con los mismos caracteres (ej. 'Zona A' frente a 'zona a' o 'A' frente a 'a'),
        se adopta la grafía existente para evitar presets duplicados.
        """
        if not raw_zone or not str(raw_zone).strip():
            return "General"

        cleaned = str(raw_zone).strip()
        cleaned_lower = cleaned.lower()

        current_machines = machines if machines is not None else self.load_machines()

        # Buscar coincidencia exacta case-insensitive en las máquinas registradas
        for m in current_machines:
            existing = (m.get("zone") or "General").strip()
            if existing.lower() == cleaned_lower:
                return existing

        # Si es nueva y tiene longitud 1 (ej: 'a' -> 'A')
        if len(cleaned) == 1:
            return cleaned.upper()

        # Si empieza por 'zona ' (ej: 'zona b' -> 'Zona B')
        if cleaned_lower.startswith("zona "):
            suffix = cleaned[5:].strip()
            if len(suffix) == 1:
                return f"Zona {suffix.upper()}"
            return f"Zona {suffix.title()}"

        # Capitalización estándar
        return cleaned[:1].upper() + cleaned[1:]

    def get_existing_zones(self, machines: Optional[List[Dict[str, Any]]] = None) -> List[str]:
        """Devuelve la lista alfabética de zonas únicas registradas."""
        current_machines = machines if machines is not None else self.load_machines()
        seen: Dict[str, str] = {}
        for m in current_machines:
            z = (m.get("zone") or "General").strip()
            if z:
                k = z.lower()
                if k not in seen:
                    seen[k] = z

        if not seen:
            return ["Zona A", "Zona B"]
        return sorted(list(seen.values()), key=lambda s: s.lower())

    # --------------------------------------------------------------------------
    # 2. PERSISTENCIA DE MÁQUINAS (machines.json + respaldos .bak rotativos)
    # --------------------------------------------------------------------------
    @staticmethod
    def _backup_paths(target: Path, max_backups: int = 3) -> List[Path]:
        return [target.with_name(f"{target.name}.bak{i}") for i in range(1, max_backups + 1)]

    @classmethod
    def _rotate_machine_backups(cls, target: Path, max_backups: int = 3) -> None:
        """Crea un respaldo rotativo (.bak1 .. .bak3) antes de sobrescribir machines.json."""
        if not target.exists():
            return
        try:
            backups = cls._backup_paths(target, max_backups=max_backups)
            for idx in range(len(backups) - 1, 0, -1):
                if backups[idx - 1].exists():
                    backups[idx - 1].replace(backups[idx])
            shutil.copy2(target, backups[0])
            SystemService.secure_file_permissions(backups[0])
        except Exception:
            pass

    def _try_parse_machines_file(self, path: Path) -> Optional[List[Dict[str, Any]]]:
        if not path.exists():
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                for item in data:
                    if isinstance(item, dict):
                        z = (item.get("zone") or "General").strip()
                        item["zone"] = self.canonicalize_zone(z, data)
                return data
        except Exception:
            return None
        return None

    def load_machines(self) -> List[Dict[str, Any]]:
        with self._file_lock:
            with SystemService.interprocess_file_lock(MACHINES_FILE.with_suffix(".lock")):
                for attempt in range(3):
                    parsed = self._try_parse_machines_file(MACHINES_FILE)
                    if parsed is not None:
                        return parsed
                    if not MACHINES_FILE.exists():
                        break
                    if attempt < 2:
                        time.sleep(0.05)

                # Recuperación automática desde el respaldo rotativo más reciente si hubo corrupción
                for bak in self._backup_paths(MACHINES_FILE):
                    recovered = self._try_parse_machines_file(bak)
                    if recovered is not None:
                        return recovered
                return []

    def save_machines(self, machines: List[Dict[str, Any]]) -> bool:
        from services.wol_service import WolService

        if WolService.detect_dependency_cycle(machines) is not None:
            return False

        with self._file_lock:
            with SystemService.interprocess_file_lock(MACHINES_FILE.with_suffix(".lock")):
                try:
                    # Normalizar zonas de todas las máquinas antes de escribir
                    for m in machines:
                        if isinstance(m, dict):
                            m["zone"] = self.canonicalize_zone(m.get("zone", "General"), machines)

                    if MACHINES_FILE.exists():
                        try:
                            os.chmod(MACHINES_FILE, stat.S_IREAD | stat.S_IWRITE)
                        except Exception:
                            pass
                    self._rotate_machine_backups(MACHINES_FILE)
                    temp_file = MACHINES_FILE.with_suffix(".tmp")
                    with open(temp_file, "w", encoding="utf-8") as f:
                        json.dump(machines, f, indent=4, ensure_ascii=False)
                    temp_file.replace(MACHINES_FILE)
                    SystemService.secure_file_permissions(MACHINES_FILE)
                    if self.is_kiosk_mode_enabled():
                        try:
                            os.chmod(MACHINES_FILE, stat.S_IREAD)
                        except Exception:
                            pass
                    return True
                except Exception:
                    return False

    # --------------------------------------------------------------------------
    # 3. TÉRMINOS LEGALES (terms_accepted.json)
    # --------------------------------------------------------------------------
    def is_terms_accepted(self) -> bool:
        with self._file_lock:
            if not TERMS_FILE.exists():
                return False
            try:
                with open(TERMS_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    return bool(data.get("accepted"))
            except Exception:
                return False

    def save_terms_accepted(self, operator_user: str) -> bool:
        with self._file_lock:
            try:
                payload = {
                    "accepted": True,
                    "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    "operator_user": operator_user,
                    "version": APP_VERSION,
                }
                temp_file = TERMS_FILE.with_suffix(".tmp")
                with open(temp_file, "w", encoding="utf-8") as f:
                    json.dump(payload, f, indent=4)
                temp_file.replace(TERMS_FILE)
                SystemService.secure_file_permissions(TERMS_FILE)
                return True
            except Exception:
                return False

    # --------------------------------------------------------------------------
    # 3b. PREFERENCIAS OPERATIVAS (safety_prefs.json)
    # --------------------------------------------------------------------------
    def _load_prefs_dict(self) -> Dict[str, Any]:
        if not SAFETY_PREFS_FILE.exists():
            return {}
        try:
            with open(SAFETY_PREFS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_prefs_dict(self, payload: Dict[str, Any]) -> bool:
        try:
            temp_file = SAFETY_PREFS_FILE.with_suffix(".tmp")
            with open(temp_file, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=4)
            temp_file.replace(SAFETY_PREFS_FILE)
            SystemService.secure_file_permissions(SAFETY_PREFS_FILE)
            return True
        except Exception:
            return False

    def is_safety_confirm_skipped(self) -> bool:
        """Indica si el usuario eligió omitir el aviso previo al encendido masivo."""
        with self._file_lock:
            return bool(self._load_prefs_dict().get("skip_safety_confirm"))

    def set_safety_confirm_skipped(self, skipped: bool, operator_user: str = "operator") -> bool:
        """Guarda si se debe omitir el modal de confirmación de seguridad en encendidos masivos."""
        with self._file_lock:
            payload = self._load_prefs_dict()
            payload.update({
                "skip_safety_confirm": bool(skipped),
                "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "operator_user": operator_user,
            })
            return self._save_prefs_dict(payload)

    def is_minimize_to_tray_on_close(self) -> bool:
        """Indica si pulsar 'X' debe minimizar a la bandeja manteniendo el programador activo."""
        with self._file_lock:
            return bool(self._load_prefs_dict().get("minimize_to_tray_on_close", False))

    def set_minimize_to_tray_on_close(self, enabled: bool, operator_user: str = "operator") -> bool:
        """Guarda si pulsar 'X' minimiza a la bandeja en lugar de cerrar los servicios."""
        with self._file_lock:
            payload = self._load_prefs_dict()
            payload.update({
                "minimize_to_tray_on_close": bool(enabled),
                "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "operator_user": operator_user,
            })
            return self._save_prefs_dict(payload)

    def get_preferred_interface(self) -> Optional[str]:
        """Devuelve la IP local de la NIC preferida para WoL o None si está en modo automático."""
        with self._file_lock:
            val = self._load_prefs_dict().get("preferred_interface")
            if isinstance(val, str):
                clean = val.strip()
                if clean and clean.lower() != "auto":
                    return clean
            return None

    def set_preferred_interface(self, interface_ip: Optional[str], operator_user: str = "operator") -> bool:
        """Persiste la IP de interfaz de red preferida (o None/'auto' para selección automática)."""
        with self._file_lock:
            payload = self._load_prefs_dict()
            clean = (interface_ip or "").strip()
            payload.update({
                "preferred_interface": clean if clean and clean.lower() != "auto" else "auto",
                "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "operator_user": operator_user,
            })
            return self._save_prefs_dict(payload)

    # --------------------------------------------------------------------------
    # 4. IPS IGNORADAS DEL ESCÁNER (ignored.json)
    # --------------------------------------------------------------------------
    def load_ignored_ips(self) -> List[str]:
        with self._file_lock:
            if not IGNORED_FILE.exists():
                return []
            try:
                with open(IGNORED_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    return data if isinstance(data, list) else []
            except Exception:
                return []

    def save_ignored_ips(self, ips: List[str]) -> bool:
        with self._file_lock:
            try:
                temp_file = IGNORED_FILE.with_suffix(".tmp")
                with open(temp_file, "w", encoding="utf-8") as f:
                    json.dump(ips, f, indent=4)
                temp_file.replace(IGNORED_FILE)
                SystemService.secure_file_permissions(IGNORED_FILE)
                return True
            except Exception:
                return False

    # --------------------------------------------------------------------------
