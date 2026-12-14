"""
Pruebas Unitarias del Servicio de Diagnóstico WoL y Generador .ps1 (tests/test_wol_diagnostic_service.py)
"""

from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from services.wol_diagnostic_service import WolDiagnosticService, _is_enabled_value


class TestWolDiagnosticService(unittest.TestCase):
    def test_is_enabled_value_parsing(self):
        self.assertTrue(_is_enabled_value("Enabled", "1"))
        self.assertTrue(_is_enabled_value("Habilitado", ""))
        self.assertFalse(_is_enabled_value("Disabled", "0"))
        self.assertFalse(_is_enabled_value("Deshabilitado", ""))
        self.assertIsNone(_is_enabled_value("Auto", ""))

    def test_evaluate_adapter_checks_detects_blockers(self):
        adapters = [
            {
                "name": "Ethernet",
                "description": "Realtek PCIe GbE Family Controller",
                "media_type": "802.3",
                "status": "Up",
                "mac": "AA-BB-CC-DD-EE-FF",
                "ipv4": "192.168.1.50",
                "womp_prop_name": "Wake on Magic Packet",
                "womp_prop_value": "Disabled",
                "womp_reg_value": "0",
                "pm_wake_magic": "Disabled",
                "eee_prop_name": "Energy-Efficient Ethernet",
                "eee_prop_value": "Enabled",
                "eee_reg_value": "1",
            }
        ]
        checks = WolDiagnosticService.evaluate_adapter_checks(adapters, is_admin=True)
        self.assertEqual(len(checks), 2)
        self.assertEqual(checks[0]["status"], "error")
        self.assertEqual(checks[1]["status"], "error")

    def test_evaluate_adapter_checks_all_ok(self):
        adapters = [
            {
                "name": "Ethernet",
                "description": "Intel(R) Ethernet Connection",
                "media_type": "802.3",
                "status": "Up",
                "mac": "11-22-33-44-55-66",
                "ipv4": "192.168.1.20",
                "womp_prop_name": "Wake on Magic Packet",
                "womp_prop_value": "Enabled",
                "womp_reg_value": "1",
                "pm_wake_magic": "Enabled",
                "eee_prop_name": "Energy-Efficient Ethernet",
                "eee_prop_value": "Disabled",
                "eee_reg_value": "0",
            }
        ]
        checks = WolDiagnosticService.evaluate_adapter_checks(adapters, is_admin=True)
        self.assertEqual(len(checks), 2)
        self.assertEqual(checks[0]["status"], "ok")
        self.assertEqual(checks[1]["status"], "ok")

    def test_evaluate_adapter_checks_wifi_and_non_admin_hint(self):
        adapters = [
            {
                "name": "Wi-Fi",
                "description": "Intel(R) Wi-Fi 6 AX201",
                "media_type": "Native 802.11",
                "status": "Up",
                "mac": "AA-11-22-33-44-55",
                "ipv4": "192.168.1.90",
            },
            {
                "name": "Ethernet",
                "description": "Realtek PCIe GbE",
                "media_type": "802.3",
                "status": "Up",
                "mac": "BB-11-22-33-44-55",
                "ipv4": "192.168.1.91",
                "womp_prop_value": "",
                "pm_wake_magic": "",
            },
        ]
        checks = WolDiagnosticService.evaluate_adapter_checks(adapters, is_admin=False)
        self.assertEqual(checks[0]["status"], "info")
        self.assertIn("Wi-Fi", checks[0]["title"])
        self.assertEqual(checks[1]["status"], "warning")
        self.assertIn("cuenta estándar", checks[1]["detail"])

    def test_inspect_local_adapters_handles_missing_powershell(self):
        with patch("services.wol_diagnostic_service._resolve_powershell_exe", return_value=None):
            adapters, err = WolDiagnosticService.inspect_local_adapters()
            self.assertEqual(adapters, [])
            self.assertIn("powershell.exe", err or "")

    def test_inspect_local_adapters_handles_gpo_block_and_missing_netadapter(self):
        fake_blocked = MagicMock(returncode=1, stdout="", stderr="ExecutionPolicy blocked by GPO")
        with patch("services.wol_diagnostic_service._resolve_powershell_exe", return_value="powershell.exe"), patch(
            "subprocess.run", return_value=fake_blocked
        ):
            adapters, err = WolDiagnosticService.inspect_local_adapters()
            self.assertEqual(adapters, [])
            self.assertIn("políticas de seguridad", err or "")

        fake_no_mod = MagicMock(returncode=0, stdout="__KESTREL_NO_NETADAPTER__", stderr="")
        with patch("services.wol_diagnostic_service._resolve_powershell_exe", return_value="powershell.exe"), patch(
            "subprocess.run", return_value=fake_no_mod
        ):
            adapters, err = WolDiagnosticService.inspect_local_adapters()
            self.assertEqual(adapters, [])
            self.assertIn("NetAdapter", err or "")

    def test_diagnose_local_pc_aggregates_fast_startup_and_bios(self):
        fake_fast = {
            "id": "fast_startup",
            "title": "Inicio Rápido",
            "status": "error",
            "value": "ACTIVO",
            "detail": "Bloqueo",
        }
        with patch.object(WolDiagnosticService, "check_fast_startup", return_value=fake_fast), patch.object(
            WolDiagnosticService, "inspect_local_adapters", return_value=([], None)
        ):
            report = WolDiagnosticService.diagnose_local_pc()
            self.assertEqual(report["overall"], "error")
            ids = [c["id"] for c in report["checks"]]
            self.assertIn("fast_startup", ids)
            self.assertIn("bios_erp", ids)

    def test_generate_and_export_ps1_and_bat_and_permission_error(self):
        script = WolDiagnosticService.generate_target_setup_script()
        self.assertIn("HiberbootEnabled", script)
        self.assertIn("WakeOnMagicPacket", script)
        self.assertIn("Energy", script)
        self.assertIn("ErP Ready", script)
        self.assertIn("Verb RunAs", script)
        self.assertIn("-NoElevate", script)
        self.assertIn("MSPower_DeviceWakeEnable", script)

        with tempfile.TemporaryDirectory() as tmpdir:
            dest = Path(tmpdir) / "Preparar_WoL_PC_Destino.ps1"
            ok, msg = WolDiagnosticService.export_target_setup_script(dest, create_bat_launcher=True)
            self.assertTrue(ok, msg)
            self.assertTrue(dest.exists())
            bat_path = Path(tmpdir) / WolDiagnosticService.DEFAULT_BAT_FILENAME
            self.assertTrue(bat_path.exists())
            # Verificar UTF-8 BOM para PowerShell 5.1
            raw_bytes = dest.read_bytes()
            self.assertTrue(raw_bytes.startswith(b"\xef\xbb\xbf"))
            bat_text = bat_path.read_text(encoding="utf-8")
            self.assertIn("Preparar_WoL_PC_Destino.ps1", bat_text)
            self.assertIn("if not exist", bat_text)
            self.assertIn("pushd", bat_text)

        with patch.object(Path, "write_text", side_effect=PermissionError("denied")):
            ok, msg = WolDiagnosticService.export_target_setup_script(Path("C:/dummy/test.ps1"))
            self.assertFalse(ok)
            self.assertIn("Permiso denegado", msg)


if __name__ == "__main__":
    unittest.main()
