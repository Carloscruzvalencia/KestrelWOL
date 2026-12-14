"""
Almacén de PIN PBKDF2-HMAC y Anti-Fuerza Bruta para Modo Kiosco (services/kiosk_pin_store.py)
KestrelWOL - Arquitectura Offline-First
"""

import hashlib
import hmac
import json
import os
from pathlib import Path
import stat
import time
from typing import Any, Dict, Optional, Tuple

from services.system_service import SystemService


class KioskPinStoreMixin:
    """Gestiona hash PBKDF2-HMAC del PIN, enfriamiento exponencial y bloqueo solo-lectura."""

    KIOSK_PBKDF2_ITERATIONS: int = 200_000
    KIOSK_MAX_FAILED_ATTEMPTS: int = 5
    KIOSK_BASE_LOCKOUT_SECONDS: float = 30.0
    KIOSK_MAX_LOCKOUT_SECONDS: float = 900.0
    _kiosk_mem_failures: int = 0
    _kiosk_mem_lockout_until: float = 0.0

    def _kiosk_prefs_path(self) -> Path:
        raise NotImplementedError

    def _machines_path(self) -> Path:
        raise NotImplementedError

    @classmethod
    def reset_kiosk_backoff_state(cls) -> None:
        cls._kiosk_mem_failures = 0
        cls._kiosk_mem_lockout_until = 0.0

    @classmethod
    def hash_kiosk_pin(cls, pin: str, salt: Optional[bytes] = None) -> str:
        """Deriva un hash seguro con salt aleatorio usando PBKDF2-HMAC-SHA256."""
        clean = (pin or "").strip()
        raw_salt = salt if salt is not None else os.urandom(16)
        dk = hashlib.pbkdf2_hmac("sha256", clean.encode("utf-8"), raw_salt, cls.KIOSK_PBKDF2_ITERATIONS)
        return f"pbkdf2_sha256${cls.KIOSK_PBKDF2_ITERATIONS}${raw_salt.hex()}${dk.hex()}"

    def _load_kiosk_prefs(self) -> Dict[str, Any]:
        kiosk_path = self._kiosk_prefs_path()
        with self._file_lock:
            if not kiosk_path.exists():
                return {}
            try:
                with open(kiosk_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    return data if isinstance(data, dict) else {}
            except Exception:
                return {}

    def _save_kiosk_prefs(self, prefs: Dict[str, Any]) -> bool:
        kiosk_path = self._kiosk_prefs_path()
        with self._file_lock:
            with SystemService.interprocess_file_lock(kiosk_path.with_suffix(".lock")):
                try:
                    temp_file = kiosk_path.with_suffix(".tmp")
                    with open(temp_file, "w", encoding="utf-8") as f:
                        json.dump(prefs, f, indent=4)
                    temp_file.replace(kiosk_path)
                    SystemService.secure_file_permissions(kiosk_path)
                    return True
                except Exception:
                    return False

    def is_kiosk_mode_enabled(self) -> bool:
        return bool(self._load_kiosk_prefs().get("enabled", False))

    def has_kiosk_pin(self) -> bool:
        return bool(self._load_kiosk_prefs().get("pin_hash"))

    def set_kiosk_pin(self, pin: str) -> bool:
        if not pin or len(pin.strip()) < 4:
            return False
        prefs = self._load_kiosk_prefs()
        prefs["pin_hash"] = self.hash_kiosk_pin(pin)
        return self._save_kiosk_prefs(prefs)

    def verify_kiosk_pin(self, pin: str) -> bool:
        stored = self._load_kiosk_prefs().get("pin_hash")
        if not stored or not isinstance(stored, str):
            return False
        clean = (pin or "").strip()
        if stored.startswith("pbkdf2_sha256$"):
            try:
                _, iter_str, salt_hex, expected_hex = stored.split("$", 3)
                dk = hashlib.pbkdf2_hmac("sha256", clean.encode("utf-8"), bytes.fromhex(salt_hex), int(iter_str)).hex()
                return hmac.compare_digest(dk, expected_hex)
            except Exception:
                return False
        legacy = hashlib.sha256(f"kestrelwol-kiosk-v1:{clean}".encode("utf-8")).hexdigest()
        return hmac.compare_digest(legacy, stored)

    def get_kiosk_lockout_remaining(self) -> int:
        prefs = self._load_kiosk_prefs()
        now = time.time()
        until = max(float(prefs.get("lockout_until") or 0.0), float(type(self)._kiosk_mem_lockout_until))
        return max(1, int(until - now + 0.999)) if until > now else 0

    def verify_kiosk_pin_with_backoff(self, pin: str) -> Tuple[bool, int, int]:
        """Verifica PIN con enfriamiento exponencial tras 5 intentos fallidos."""
        with self._file_lock:
            prefs = self._load_kiosk_prefs()
            now = time.time()
            until = max(float(prefs.get("lockout_until") or 0.0), float(type(self)._kiosk_mem_lockout_until))
            failures = max(int(prefs.get("failed_attempts") or 0), int(type(self)._kiosk_mem_failures))

            if until > now:
                return False, failures, max(1, int(until - now + 0.999))

            if self.verify_kiosk_pin(pin):
                type(self)._kiosk_mem_failures = 0
                type(self)._kiosk_mem_lockout_until = 0.0
                if prefs.get("failed_attempts") or prefs.get("lockout_until"):
                    prefs["failed_attempts"] = 0
                    prefs["lockout_until"] = 0.0
                    self._save_kiosk_prefs(prefs)
                return True, 0, 0

            failures += 1
            lockout_sec = 0
            if failures >= self.KIOSK_MAX_FAILED_ATTEMPTS:
                exponent = failures - self.KIOSK_MAX_FAILED_ATTEMPTS
                lockout_sec = int(min(self.KIOSK_MAX_LOCKOUT_SECONDS, self.KIOSK_BASE_LOCKOUT_SECONDS * (2 ** exponent)))
                until = now + lockout_sec
            else:
                until = 0.0

            type(self)._kiosk_mem_failures = failures
            type(self)._kiosk_mem_lockout_until = until
            prefs["failed_attempts"] = failures
            prefs["lockout_until"] = until
            self._save_kiosk_prefs(prefs)
            return False, failures, lockout_sec

    def set_kiosk_mode_enabled(self, enabled: bool) -> bool:
        prefs = self._load_kiosk_prefs()
        prefs["enabled"] = bool(enabled)
        ok = self._save_kiosk_prefs(prefs)
        machines_path = self._machines_path()
        if ok and machines_path.exists():
            try:
                os.chmod(machines_path, stat.S_IREAD if enabled else (stat.S_IREAD | stat.S_IWRITE))
            except Exception:
                pass
        return ok
