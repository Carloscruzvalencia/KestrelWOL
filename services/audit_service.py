"""
Servicio de Auditoría y Trazabilidad Forense (services/audit_service.py)
Cumplimiento: Directiva NIS 2 y Esquema Nacional de Seguridad (ENS)
"""

import getpass
import hashlib
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import threading
from typing import Any, Dict, List, Optional
from core.config import AUDIT_LOG_FILE, AUDIT_LOG_MAX_BYTES, AUDIT_LOG_BACKUP_COUNT, DATA_DIR
from services.system_service import SystemService

INTEGRITY_LINE_REGEX = re.compile(r"^(?P<msg>.+) \[INTEGRITY: (?P<sig>[0-9a-fA-F]{16})\]$")


class AuditService:
    """
    Servicio thread-safe para registro local inmutable y rotativo de auditoría.
    Implementa encadenamiento de integridad criptográfica (SHA-256) anti-tampering (NIS 2 / ENS).
    """
    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super(AuditService, cls).__new__(cls)
                cls._instance._initialized = False
                cls._instance._last_hash = "GENESIS_NODE_ROOT"
            return cls._instance

    def __init__(self):
        if self._initialized:
            return

        self._logger = logging.getLogger("WOL_AUDIT_SERVICE")
        self._logger.setLevel(logging.INFO)
        self._logger.propagate = False

        try:
            handler = RotatingFileHandler(
                str(AUDIT_LOG_FILE),
                maxBytes=AUDIT_LOG_MAX_BYTES,
                backupCount=AUDIT_LOG_BACKUP_COUNT,
                encoding="utf-8"
            )
            formatter = logging.Formatter(
                "%(asctime)s | %(message)s",
                datefmt="%Y-%m-%dT%H:%M:%S%z"
            )
            handler.setFormatter(formatter)
            self._logger.addHandler(handler)
            self._resume_chain_from_file(AUDIT_LOG_FILE)
            threading.Thread(
                target=SystemService.secure_file_permissions,
                args=(AUDIT_LOG_FILE,),
                daemon=True,
            ).start()
        except Exception:
            pass

        self._initialized = True

    def _resume_chain_from_file(self, log_path: Path) -> None:
        """Reanuda `_last_hash` desde la última firma válida del log existente."""
        if not log_path.exists():
            return
        try:
            with open(log_path, "r", encoding="utf-8", errors="replace") as f:
                lines = [ln.strip() for ln in f if ln.strip()]
            if not lines:
                return
            last_line = lines[-1]
            if " | " in last_line:
                _, body = last_line.split(" | ", 1)
                m = INTEGRITY_LINE_REGEX.match(body)
                if m:
                    self._last_hash = m.group("sig")
        except Exception:
            pass

    @staticmethod
    def _get_current_user() -> str:
        """Obtiene el nombre del usuario de la sesión del sistema operativo."""
        try:
            return getpass.getuser()
        except Exception:
            try:
                return os.getlogin()
            except Exception:
                return "unknown"

    def log(
        self,
        action: str,
        target_name: str = "N/A",
        ip: str = "N/A",
        mac: str = "N/A",
        status: str = "SUCCESS",
        details: str = "",
        host: str = None
    ) -> None:
        """
        Registra una entrada estructurada en audit.log con hash SHA-256 encadenado.
        """
        user = self._get_current_user()
        final_host = host if host is not None else (target_name or "N/A")
        msg = (
            f"[USER: {user}] "
            f"[ACTION: {action}] "
            f"[HOST: {final_host}] "
            f"[IP: {ip or 'N/A'}] "
            f"[MAC: {mac or 'N/A'}] "
            f"[STATUS: {status}]"
        )
        if details:
            msg += f" [INFO: {details}]"

        with self._lock:
            with SystemService.interprocess_file_lock(DATA_DIR / "audit.lock"):
                # Re-sincronizar último hash entre procesos (GUI <-> --daemon) antes de firmar
                self._resume_chain_from_file(AUDIT_LOG_FILE)
                payload = f"{self._last_hash}|{msg}".encode("utf-8")
                line_hash = hashlib.sha256(payload).hexdigest()[:16]
                self._last_hash = line_hash
                msg_with_sig = f"{msg} [INTEGRITY: {line_hash}]"
                self._logger.info(msg_with_sig)

    def read_last_entries(self, max_lines: int = 200) -> List[str]:
        """Lee de forma segura las últimas líneas de audit.log para visualización en GUI."""
        if not AUDIT_LOG_FILE.exists():
            return []
        try:
            with open(AUDIT_LOG_FILE, "r", encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
                return lines[-max_lines:]
        except Exception as e:
            return [f"Error al leer audit.log: {e}\n"]

    @staticmethod
    def verify_integrity(log_path: Optional[Path] = None) -> Dict[str, Any]:
        """
        Recorre el registro de auditoría recalculando la cadena SHA-256 línea a línea.
        Detecta manipulaciones manuales, líneas alteradas o truncamientos.
        """
        target = log_path or AUDIT_LOG_FILE
        if not target.exists():
            return {
                "valid": True,
                "total_lines": 0,
                "verified_lines": 0,
                "broken_line": None,
                "message": "El archivo de auditoría no existe todavía (sin entradas).",
            }

        try:
            with open(target, "r", encoding="utf-8", errors="replace") as f:
                raw_lines = f.readlines()
        except Exception as e:
            return {
                "valid": False,
                "total_lines": 0,
                "verified_lines": 0,
                "broken_line": 1,
                "message": f"No se pudo leer el archivo de auditoría: {e}",
            }

        prev_hash = "GENESIS_NODE_ROOT"
        total = 0
        verified = 0

        for idx, raw_line in enumerate(raw_lines, start=1):
            line = raw_line.strip()
            if not line:
                continue
            total += 1

            if " | " not in line:
                return {
                    "valid": False,
                    "total_lines": total,
                    "verified_lines": verified,
                    "broken_line": idx,
                    "message": f"CORRUPCIÓN EN LÍNEA {idx}: formato inválido o línea truncada.",
                }

            _, body = line.split(" | ", 1)
            match = INTEGRITY_LINE_REGEX.match(body)
            if not match:
                return {
                    "valid": False,
                    "total_lines": total,
                    "verified_lines": verified,
                    "broken_line": idx,
                    "message": f"CORRUPCIÓN EN LÍNEA {idx}: falta firma SHA-256 [INTEGRITY].",
                }

            msg = match.group("msg")
            found_sig = match.group("sig").lower()
            expected_sig = hashlib.sha256(f"{prev_hash}|{msg}".encode("utf-8")).hexdigest()[:16].lower()

            if found_sig != expected_sig:
                return {
                    "valid": False,
                    "total_lines": total,
                    "verified_lines": verified,
                    "broken_line": idx,
                    "message": (
                        f"CADENA ROTA EN LÍNEA {idx}: hash esperado '{expected_sig}', "
                        f"encontrado '{found_sig}'."
                    ),
                }

            prev_hash = found_sig
            verified += 1

        if total == 0:
            return {
                "valid": True,
                "total_lines": 0,
                "verified_lines": 0,
                "broken_line": None,
                "message": "El archivo de auditoría está vacío (0 entradas).",
            }

        return {
            "valid": True,
            "total_lines": total,
            "verified_lines": verified,
            "broken_line": None,
            "message": f"Integridad verificada: {verified}/{total} entradas SHA-256 válidas.",
        }
