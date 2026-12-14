"""
Importación y Exportación CSV Segura Anti-Fórmulas (services/csv_inventory_io.py)
KestrelWOL - Arquitectura Offline-First (CWE-1236)
"""

import csv
from pathlib import Path
import re
from typing import Any, List, Tuple


class CsvInventoryMixin:
    """Exportación e importación CSV con neutralización de fórmulas (CWE-1236)."""

    @staticmethod
    def _sanitize_csv_cell(val: Any) -> str:
        s = str(val if val is not None else "")
        if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
            return f"'{s}"
        return s

    @staticmethod
    def _desanitize_csv_cell(val: str) -> str:
        s = str(val or "").strip()
        if s.startswith("'") and len(s) > 1 and s[1] in ("=", "+", "-", "@", "\t", "\r"):
            return s[1:]
        return s

    def export_machines_to_csv(self, filepath: Path) -> Tuple[bool, str]:
        machines = self.load_machines()
        try:
            with open(filepath, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.writer(f)
                writer.writerow([
                    "name", "ip", "mac", "zone",
                    "schedule_enabled", "schedule_time", "schedule_days",
                    "subnet_mask", "shutdown_method", "ssh_user", "ssh_key",
                ])
                for m in machines:
                    sched = m.get("schedule") or {}
                    days_str = ";".join(str(d) for d in sched.get("days", []))
                    writer.writerow([
                        self._sanitize_csv_cell(m.get("name", "")),
                        self._sanitize_csv_cell(m.get("ip", "")),
                        self._sanitize_csv_cell(m.get("mac", "")),
                        self._sanitize_csv_cell(m.get("zone", "General")),
                        "true" if sched.get("enabled") else "false",
                        self._sanitize_csv_cell(sched.get("time", "")),
                        self._sanitize_csv_cell(days_str),
                        self._sanitize_csv_cell(m.get("subnet_mask", "")),
                        self._sanitize_csv_cell(m.get("shutdown_method", "")),
                        self._sanitize_csv_cell(m.get("ssh_user", "")),
                        self._sanitize_csv_cell(m.get("ssh_key", "")),
                    ])
            return True, f"Inventario exportado exitosamente ({len(machines)} equipos)."
        except Exception as e:
            return False, f"Error al exportar archivo CSV: {e}"

    def import_machines_from_csv(self, filepath: Path) -> Tuple[int, int, str]:
        if not filepath.exists():
            return 0, 0, "El archivo especificado no existe."

        mac_regex = re.compile(r"^([0-9A-Fa-f]{2}[:-]){5}([0-9A-Fa-f]{2})$")
        ip_regex = re.compile(r"^(?:(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\.){3}(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)$")

        current_machines = self.load_machines()
        machines_by_mac = {m.get("mac", "").replace("-", ":").lower(): m for m in current_machines if m.get("mac")}
        added, updated, invalid_rows = 0, 0, 0

        try:
            with open(filepath, "r", encoding="utf-8-sig") as f:
                reader = csv.DictReader(f)
                if not reader.fieldnames:
                    return 0, 0, "El archivo CSV está vacío o no tiene encabezados válidos."
                col_map = {c.strip().lower(): c for c in reader.fieldnames}

                for row in reader:
                    raw_name = (row.get(col_map.get("name", "")) or row.get("nombre") or "").strip()
                    raw_ip = (row.get(col_map.get("ip", "")) or "").strip()
                    raw_mac = (row.get(col_map.get("mac", "")) or "").strip()
                    raw_zone = (row.get(col_map.get("zone", "")) or row.get("zona") or "General").strip()

                    name = re.sub(r"[\x00-\x1f\x7f]", "", self._desanitize_csv_cell(raw_name))[:64].strip()
                    ip = self._desanitize_csv_cell(raw_ip)
                    mac = self._desanitize_csv_cell(raw_mac)
                    zone = re.sub(r"[\x00-\x1f\x7f]", "", self._desanitize_csv_cell(raw_zone))[:40].strip() or "General"

                    if not name or not ip or not mac or not ip_regex.match(ip) or not mac_regex.match(mac):
                        invalid_rows += 1
                        continue

                    norm_mac = mac.replace("-", ":").lower()
                    sched_en = (row.get(col_map.get("schedule_enabled", "")) or "").strip().lower() in ("1", "true", "yes", "si", "sí")
                    sched_time = (row.get(col_map.get("schedule_time", "")) or "").strip()
                    days_raw = (row.get(col_map.get("schedule_days", "")) or "").strip()
                    days_list: List[int] = [int(t) for t in re.split(r"[,;|\s]+", days_raw) if t.isdigit() and 0 <= int(t) <= 6] if days_raw else []

                    raw_subnet = (row.get(col_map.get("subnet_mask", "")) or "").strip()
                    subnet_mask = re.sub(r"[^0-9./]", "", self._desanitize_csv_cell(raw_subnet))[:18].strip()
                    raw_method = (row.get(col_map.get("shutdown_method", "")) or "").strip().lower()
                    shutdown_method = raw_method if raw_method in ("rpc", "ssh_linux", "ssh_windows") else ""
                    ssh_user = re.sub(r"[^a-zA-Z0-9._-]", "", self._desanitize_csv_cell((row.get(col_map.get("ssh_user", "")) or "").strip()))[:64]
                    ssh_key = re.sub(r"[\x00-\x1f\x7f]", "", self._desanitize_csv_cell((row.get(col_map.get("ssh_key", "")) or "").strip()))[:260]
                    depends_on = re.sub(r"[\x00-\x1f\x7f]", "", self._desanitize_csv_cell((row.get(col_map.get("depends_on", "")) or "").strip()))[:64]

                    machine_data = {
                        "name": name,
                        "ip": ip,
                        "mac": norm_mac,
                        "zone": self.canonicalize_zone(zone, current_machines),
                        "schedule": {
                            "enabled": sched_en,
                            "time": sched_time or "08:00",
                            "days": sorted(list(set(days_list))) if days_list else [0, 1, 2, 3, 4],
                        },
                    }
                    if subnet_mask:
                        machine_data["subnet_mask"] = subnet_mask
                    if shutdown_method:
                        machine_data["shutdown_method"] = shutdown_method
                    if ssh_user:
                        machine_data["ssh_user"] = ssh_user
                    if ssh_key:
                        machine_data["ssh_key"] = ssh_key
                    if depends_on:
                        machine_data["depends_on"] = depends_on

                    if norm_mac in machines_by_mac:
                        machines_by_mac[norm_mac].update(machine_data)
                        updated += 1
                    else:
                        machines_by_mac[norm_mac] = machine_data
                        current_machines.append(machine_data)
                        added += 1

            cycle_warning = ""
            if added > 0 or updated > 0:
                from services.wol_service import WolService
                cycle = WolService.detect_dependency_cycle(current_machines)
                if cycle:
                    for item in current_machines:
                        if isinstance(item, dict) and item.get("name") in cycle:
                            item.pop("depends_on", None)
                    cycle_warning = f" Ciclo de dependencias eliminado ({' -> '.join(cycle)})."
                self.save_machines(current_machines)

            msg = f"Importación completada: {added} nuevos añadidos, {updated} actualizados."
            if invalid_rows > 0:
                msg += f" ({invalid_rows} filas omitidas por formato inválido)."
            if cycle_warning:
                msg += cycle_warning
            return added, updated, msg
        except Exception as e:
            return 0, 0, f"Error al procesar el archivo CSV: {e}"
