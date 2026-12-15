"""
Pruebas Unitarias de Funcionalidades Avanzadas (tests/test_advanced_wol_features.py):
- Detección de cambio de MAC en ARP (MonitorService + SystemService)
- Sniffer / Capturador de Magic Packets (WolSnifferService)
- Encendido vía VPN / Subred remota / DDNS (WolService)
- Suspensión e Hibernación remota (SystemService)
- Secuencias y dependencias de arranque (WolService)
"""

import socket
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

from services.monitor_service import MonitorService
from services.system_service import SystemService
from services.wol_service import WolService
from services.wol_sniffer_service import WolSnifferService


class TestAdvancedWolFeatures(unittest.TestCase):
    def test_sniffer_parses_magic_packet_and_rejects_noise(self):
        pkt = WolService.create_magic_packet("AA:BB:CC:11:22:33")
        self.assertEqual(WolSnifferService.parse_magic_packet(pkt), "AA:BB:CC:11:22:33")
        self.assertIsNone(WolSnifferService.parse_magic_packet(b"not a magic packet"))
        self.assertIsNone(WolSnifferService.parse_magic_packet(b"\xff" * 6 + bytes(range(96))))

    def test_sniffer_captures_live_udp_packet_on_loopback(self):
        # Reservar un puerto UDP efímero libre para no colisionar con puertos 7/9 del sistema
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.bind(("127.0.0.1", 0))
        free_port = probe.getsockname()[1]
        probe.close()

        captured = []
        done = threading.Event()

        def _on_pkt(ev):
            captured.append(ev)
            done.set()

        sniffer = WolSnifferService()
        ok, msg = sniffer.start(ports=(free_port,), bind_ip="127.0.0.1", on_packet=_on_pkt)
        self.assertTrue(ok, msg)
        try:
            sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sender.sendto(WolService.create_magic_packet("DE:AD:BE:EF:01:02"), ("127.0.0.1", free_port))
            sender.close()
            self.assertTrue(done.wait(timeout=2.0))
            self.assertEqual(captured[0]["target_mac"], "DE:AD:BE:EF:01:02")
            self.assertTrue(captured[0]["is_valid_wol"])
        finally:
            sniffer.stop()

    def test_vpn_broadcast_target_validation_and_send(self):
        self.assertTrue(WolService.validate_broadcast_target("192.168.2.255"))
        self.assertTrue(WolService.validate_broadcast_target("oficina.duckdns.org"))
        self.assertFalse(WolService.validate_broadcast_target("invalid host; rm -rf /"))

        fake_sock = MagicMock()
        wol = WolService(audit_service=MagicMock())
        with patch("socket.socket", return_value=fake_sock), patch.object(
            SystemService, "get_local_ipv4_networks", return_value=[]
        ), patch.object(
            SystemService, "resolve_subnet_broadcasts", return_value=[]
        ):
            ok, _ = wol.send_packet(
                mac="AA:BB:CC:DD:EE:FF",
                ip="192.168.2.15",
                broadcast_target="192.168.2.255",
                wol_port=9,
            )
            self.assertTrue(ok)
            sent_targets = [call.args[1] for call in fake_sock.sendto.call_args_list]
            self.assertIn(("192.168.2.255", 9), sent_targets)

    def test_remote_suspend_and_hibernate_methods(self):
        fake_ok = MagicMock(returncode=0, stdout="", stderr="")
        with patch("subprocess.run", return_value=fake_ok) as mock_run:
            ok, _ = SystemService.remote_power_action("192.168.1.50", action="suspend", method="ssh_windows")
            self.assertTrue(ok)
            cmd_str = " ".join(mock_run.call_args.args[0])
            self.assertIn("SetSuspendState", cmd_str)

            ok2, _ = SystemService.remote_power_action("192.168.1.50", action="hibernate", method="ssh_linux")
            self.assertTrue(ok2)
            cmd_str2 = " ".join(mock_run.call_args.args[0])
            self.assertIn("systemctl hibernate", cmd_str2)

        with patch("shutil.which", return_value=r"C:\Tools\psshutdown.exe"), patch(
            "subprocess.run", return_value=fake_ok
        ) as mock_ps:
            ok3, _ = SystemService.remote_power_action("192.168.1.50", action="suspend", method="rpc")
            self.assertTrue(ok3)
            self.assertIn("-d", mock_ps.call_args.args[0])

    def test_wake_sequence_orders_dependencies_and_waits(self):
        nas = {"name": "SRV-NAS", "ip": "192.168.1.10", "mac": "00:11:22:33:44:55"}
        client = {
            "name": "PC-01",
            "ip": "192.168.1.50",
            "mac": "AA:BB:CC:DD:EE:01",
            "depends_on": "SRV-NAS",
            "depends_port": 445,
            "depends_timeout": 5,
        }
        ordered = WolService.sort_targets_by_dependency([client, nas])
        self.assertEqual([m["name"] for m in ordered], ["SRV-NAS", "PC-01"])

        wake_order = []
        wol = WolService(audit_service=MagicMock())
        with patch.object(wol, "wake_single", side_effect=lambda m: (wake_order.append(m["name"]) or (True, "ok"))), patch.object(
            wol, "wait_for_dependency", return_value=True
        ) as mock_wait:
            count = wol.wake_all_sync([client, nas], staggered_delay=0.0)
            self.assertEqual(count, 2)
            self.assertEqual(wake_order, ["SRV-NAS", "PC-01"])
            mock_wait.assert_called_once()

    def test_mac_mismatch_detection_via_arp(self):
        with patch.object(SystemService, "get_arp_table", return_value={"192.168.1.50": "aa:bb:cc:dd:ee:99"}):
            self.assertEqual(SystemService.get_arp_mac_for_ip("192.168.1.50"), "AA:BB:CC:DD:EE:99")

        mismatches = []
        machine = {"name": "PC-USB", "ip": "192.168.1.50", "mac": "AA:BB:CC:DD:EE:01"}
        mon = MonitorService(
            on_status_change=lambda _m, _s: None,
            audit_service=MagicMock(),
            on_mac_mismatch=lambda m, new_mac: mismatches.append((m["name"], new_mac)),
        )
        mon.set_machines([machine])
        with patch.object(SystemService, "check_machine_status", return_value="online"), patch.object(
            SystemService, "get_arp_mac_for_ip", return_value="AA:BB:CC:DD:EE:99"
        ):
            mon._stop_event.clear()
            t = threading.Thread(target=mon._loop, daemon=True)
            t.start()
            time.sleep(0.15)
            mon.stop()
        self.assertIn(("PC-USB", "AA:BB:CC:DD:EE:99"), mismatches)

    def test_remote_wol_health_parser_ready_and_blocked(self):
        from services.wol_diagnostic_service import WolDiagnosticService

        ok_res = WolDiagnosticService._parse_win_health_output("FS=0;PM=Enabled")
        self.assertEqual(ok_res["status"], "ready")
        self.assertEqual(ok_res["label"], "WoL READY")

        blk_res = WolDiagnosticService._parse_win_health_output("FS=1;PM=Disabled")
        self.assertEqual(blk_res["status"], "blocked")
        self.assertEqual(blk_res["label"], "WoL BLOQUEADO")

    def test_watchdog_retries_quiet_window_and_reset(self):
        from datetime import datetime

        self.assertTrue(MonitorService.is_in_quiet_window("22:00", "07:00", now=datetime(2026, 12, 14, 23, 30)))
        self.assertTrue(MonitorService.is_in_quiet_window("22:00", "07:00", now=datetime(2026, 12, 14, 3, 15)))
        self.assertFalse(MonitorService.is_in_quiet_window("22:00", "07:00", now=datetime(2026, 12, 14, 14, 0)))

        wakes = []
        mon = MonitorService(
            audit_service=MagicMock(),
            on_watchdog_wake=lambda m, att, mx: wakes.append((m["name"], att, mx)),
        )
        m = {"name": "SRV-RENDER", "ip": "192.168.1.20", "mac": "AA:BB:CC:DD:EE:20", "watchdog_enabled": True, "watchdog_max_retries": 2, "watchdog_cooldown_sec": 10}
        key = mon._machine_key(m)
        mon._evaluate_watchdog(key, m, "offline")
        self.assertEqual(len(wakes), 1)
        # Cooldown activo -> no reenvía inmediatamente
        mon._evaluate_watchdog(key, m, "offline")
        self.assertEqual(len(wakes), 1)
        # Simular cooldown vencido -> intento 2/2 y luego agotado
        mon._watchdog_last_try[key] -= 15.0
        mon._evaluate_watchdog(key, m, "offline")
        mon._watchdog_last_try[key] -= 15.0
        mon._evaluate_watchdog(key, m, "offline")
        self.assertEqual(len(wakes), 2)
        # Vuelve ONLINE -> resetea contador
        mon._evaluate_watchdog(key, m, "online")
        self.assertNotIn(key, mon._watchdog_attempts)

    def test_zero_touch_script_contains_firewall_and_csv_json(self):
        from services.wol_diagnostic_service import WolDiagnosticService

        self.assertEqual(WolDiagnosticService.DEFAULT_SCRIPT_FILENAME, "setup_wol_client.ps1")
        script = WolDiagnosticService.generate_target_setup_script()
        self.assertIn("KestrelWOL-ICMPv4-Ping", script)
        self.assertIn("New-NetFirewallRule", script)
        self.assertIn("name,ip,mac,zone", script)
        self.assertIn("ConvertTo-Json", script)

    def test_kiosk_pin_hash_and_persistence(self):
        import tempfile
        from pathlib import Path
        import services.storage_service as ss_mod
        from services.storage_service import StorageService

        with tempfile.TemporaryDirectory() as tmp:
            fake_file = Path(tmp) / "kiosk_prefs.json"
            with patch.object(ss_mod, "KIOSK_PREFS_FILE", fake_file):
                st = StorageService()
                self.assertFalse(st.is_kiosk_mode_enabled())
                self.assertFalse(st.set_kiosk_pin("12"))
                self.assertTrue(st.set_kiosk_pin("4829"))
                self.assertTrue(st.verify_kiosk_pin("4829"))
                self.assertFalse(st.verify_kiosk_pin("0000"))
                st.set_kiosk_mode_enabled(True)
                self.assertTrue(st.is_kiosk_mode_enabled())

    def test_audit_sha256_detects_single_char_tampering_in_middle(self):
        import hashlib
        import tempfile
        from pathlib import Path
        from services.audit_service import AuditService

        with tempfile.TemporaryDirectory() as tmp:
            log_file = Path(tmp) / "audit.log"
            prev = "GENESIS_NODE_ROOT"
            lines = []
            for i in range(1, 5):
                msg = f"[USER: admin] [ACTION: WAKE_ROBUST] [HOST: PC-0{i}] [IP: 192.168.1.{i}] [MAC: AA:BB:CC:DD:EE:0{i}] [STATUS: SUCCESS]"
                sig = hashlib.sha256(f"{prev}|{msg}".encode("utf-8")).hexdigest()[:16]
                prev = sig
                lines.append(f"2026-12-14T10:00:0{i}+0100 | {msg} [INTEGRITY: {sig}]\n")
            log_file.write_text("".join(lines), encoding="utf-8")
            self.assertTrue(AuditService.verify_integrity(log_file)["valid"])

            # Alterar 1 carácter en la línea 2 (en medio del log)
            lines[1] = lines[1].replace("PC-02", "PC-92")
            log_file.write_text("".join(lines), encoding="utf-8")
            res = AuditService.verify_integrity(log_file)
            self.assertFalse(res["valid"])
            self.assertEqual(res["broken_line"], 2)

    def test_kiosk_blocks_cli_shutdown_without_pin_and_sets_readonly(self):
        import os
        import stat
        import sys
        import tempfile
        from pathlib import Path
        import cli
        import services.storage_service as ss_mod
        from services.storage_service import StorageService

        with tempfile.TemporaryDirectory() as tmp:
            fake_kiosk = Path(tmp) / "kiosk_prefs.json"
            fake_machines = Path(tmp) / "machines.json"
            fake_machines.write_text("[]", encoding="utf-8")
            with patch.object(ss_mod, "KIOSK_PREFS_FILE", fake_kiosk), patch.object(
                ss_mod, "MACHINES_FILE", fake_machines
            ):
                st = StorageService()
                st.set_kiosk_pin("9876")
                st.set_kiosk_mode_enabled(True)
                # machines.json marcado como solo lectura
                self.assertFalse(bool(os.stat(fake_machines).st_mode & stat.S_IWRITE))

                # CLI --shutdown sin --pin debe abortar con sys.exit(1)
                with patch.object(sys, "argv", ["cli.py", "--shutdown", "192.168.1.50"]), patch.object(
                    SystemService, "remote_power_action"
                ) as mock_power:
                    with self.assertRaises(SystemExit) as cm:
                        cli.main()
                    self.assertEqual(cm.exception.code, 1)
                    mock_power.assert_not_called()

                # Con --pin válido sí ejecuta
                with patch.object(sys, "argv", ["cli.py", "--shutdown", "192.168.1.50", "--pin", "9876"]), patch.object(
                    SystemService, "remote_power_action", return_value=(True, "ok")
                ) as mock_power:
                    cli.main()
                    mock_power.assert_called_once()

                st.set_kiosk_mode_enabled(False)
                self.assertTrue(bool(os.stat(fake_machines).st_mode & stat.S_IWRITE))

    def test_oui_offline_and_daemon_lock_and_ps1_virtual_filter(self):
        from services.oui_service import OuiService
        from services.wol_diagnostic_service import WolDiagnosticService

        # 1. OUI offline
        vendor = OuiService.lookup("00:50:56:11:22:33")
        self.assertIsInstance(vendor, str)
        self.assertTrue(len(vendor) > 0)

        # 2. Daemon lock evita duplicados y permite detección desde GUI
        handle = SystemService.acquire_daemon_lock()
        self.assertIsNotNone(handle)
        try:
            self.assertTrue(SystemService.is_daemon_running())
            self.assertIsNone(SystemService.acquire_daemon_lock())
        finally:
            SystemService.release_daemon_lock(handle)
        self.assertFalse(SystemService.is_daemon_running())

        # 3. setup_wol_client.ps1 filtra adaptadores virtuales antes de configurar WoL
        script = WolDiagnosticService.generate_target_setup_script()
        for kw in ("Hyper-V", "TAP-Windows", "VMware", "VirtualBox", "Bluetooth", "Get-NetAdapter -Physical"):
            self.assertIn(kw, script)

    def test_pbkdf2_pin_salts_legacy_fallback_and_ntfs_permissions(self):
        import hashlib
        import json
        import tempfile
        from pathlib import Path
        import services.storage_service as ss_mod
        from services.storage_service import StorageService

        h1 = StorageService.hash_kiosk_pin("4829")
        h2 = StorageService.hash_kiosk_pin("4829")
        self.assertTrue(h1.startswith(f"pbkdf2_sha256${StorageService.KIOSK_PBKDF2_ITERATIONS}$"))
        self.assertNotEqual(h1, h2)

        with tempfile.TemporaryDirectory() as tmp:
            fake_kiosk = Path(tmp) / "kiosk_prefs.json"
            with patch.object(ss_mod, "KIOSK_PREFS_FILE", fake_kiosk), patch.object(
                SystemService, "secure_file_permissions"
            ) as mock_sec:
                st = StorageService()
                self.assertTrue(st.set_kiosk_pin("4829"))
                mock_sec.assert_called()
                self.assertTrue(st.verify_kiosk_pin("4829"))
                self.assertFalse(st.verify_kiosk_pin("9999"))

                # Compatibilidad con hash heredado
                legacy = hashlib.sha256(b"kestrelwol-kiosk-v1:1234").hexdigest()
                fake_kiosk.write_text(json.dumps({"pin_hash": legacy}), encoding="utf-8")
                self.assertTrue(st.verify_kiosk_pin("1234"))
                self.assertFalse(st.verify_kiosk_pin("0000"))

    def test_subprocess_spanish_oem_chars_timeout_and_file_not_found(self):
        import subprocess

        spanish_arp = (
            "\nInterfaz: 192.168.1.10 --- 0x6\n"
            "  Dirección de Internet          Dirección física      Tipo\n"
            "  192.168.1.50          aa-bb-cc-dd-ee-50     dinámico\n"
        )
        with patch("subprocess.run", return_value=MagicMock(stdout=spanish_arp, returncode=0)):
            table = SystemService.get_arp_table(force_refresh=True)
            self.assertEqual(table.get("192.168.1.50"), "aa:bb:cc:dd:ee:50")

        with patch("subprocess.run", side_effect=FileNotFoundError("no ssh")):
            ok, msg = SystemService.remote_power_action("192.168.1.50", action="shutdown", method="ssh_linux")
            self.assertFalse(ok)
            self.assertIn("ssh", msg.lower())

        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired(cmd="shutdown", timeout=3.0)):
            ok2, msg2 = SystemService.remote_power_action("192.168.1.50", action="reboot", method="rpc")
            self.assertFalse(ok2)
            self.assertIn("tiempo de espera", msg2.lower())

    def test_pyinstaller_meipass_resource_resolution(self):
        import sys
        import tempfile
        from pathlib import Path
        import core.config as cfg
        from services.oui_service import OuiService

        with tempfile.TemporaryDirectory() as tmp:
            meipass_dir = Path(tmp)
            oui_file = meipass_dir / "services" / "oui_db.zlib"
            oui_file.parent.mkdir(parents=True, exist_ok=True)
            oui_file.write_bytes(b"test")

            with patch.object(sys, "frozen", True, create=True), patch.object(
                sys, "_MEIPASS", str(meipass_dir), create=True
            ):
                resolved = cfg.resolve_resource_path("services/oui_db.zlib")
                self.assertEqual(resolved, oui_file)
                self.assertEqual(OuiService._resolve_db_path(), oui_file)

    def test_safe_gui_dispatch_destroyed_widget_and_wol_stop(self):
        from core.events import safe_gui_dispatch

        destroyed_root = MagicMock()
        destroyed_root.winfo_exists.return_value = False
        called = []
        safe_gui_dispatch(destroyed_root, lambda: called.append(True))
        destroyed_root.after.assert_not_called()
        self.assertEqual(called, [])

        # WolService.stop() cancela de inmediato wait_for_dependency
        wol = WolService(audit_service=MagicMock())
        wol.stop()
        t0 = time.monotonic()
        ok = wol.wait_for_dependency({"name": "NAS", "ip": "192.0.2.1"}, port=445, timeout_seconds=30.0, stop_event=wol._stop_event)
        self.assertFalse(ok)
        self.assertLess(time.monotonic() - t0, 1.0)

    def test_dependency_cycle_detection_and_cascade_rename(self):
        import tempfile
        from pathlib import Path
        import services.storage_service as ss_mod
        from services.storage_service import StorageService

        # 1. Auto-referencia (A -> A)
        self.assertIsNotNone(WolService.detect_dependency_cycle([{"name": "A", "depends_on": "A"}]))
        # 2. Ciclo de 2 nodos (A -> B -> A)
        self.assertIsNotNone(
            WolService.detect_dependency_cycle([
                {"name": "A", "depends_on": "B"},
                {"name": "B", "depends_on": "A"},
            ])
        )
        # 3. Ciclo de 3 nodos (A -> B -> C -> A)
        cyc = WolService.detect_dependency_cycle([
            {"name": "A", "depends_on": "B"},
            {"name": "B", "depends_on": "C"},
            {"name": "C", "depends_on": "A"},
        ])
        self.assertIsNotNone(cyc)
        # 4. Grafo acíclico válido
        machines = [
            {"name": "SRV-NAS", "ip": "192.168.1.10", "mac": "00:11:22:33:44:55", "zone": "Core"},
            {"name": "PC-01", "ip": "192.168.1.20", "mac": "00:11:22:33:44:56", "zone": "Sala", "depends_on": "SRV-NAS"},
            {"name": "PC-02", "ip": "192.168.1.21", "mac": "00:11:22:33:44:57", "zone": "Sala", "depends_on": "srv-nas"},
        ]
        self.assertIsNone(WolService.detect_dependency_cycle(machines))

        # 5. Renombrar equipo padre actualiza en cascada a todos los hijos
        changed = WolService.cascade_rename_dependency(machines, "SRV-NAS", "NAS-PRINCIPAL")
        self.assertEqual(changed, 2)
        self.assertEqual(machines[1]["depends_on"], "NAS-PRINCIPAL")
        self.assertEqual(machines[2]["depends_on"], "NAS-PRINCIPAL")

        # 6. StorageService.save_machines rechaza grafos con ciclos
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(ss_mod, "MACHINES_FILE", Path(tmp) / "machines.json"):
                st = StorageService()
                self.assertFalse(st.save_machines([
                    {"name": "A", "ip": "10.0.0.1", "mac": "AA:BB:CC:DD:EE:01", "depends_on": "B"},
                    {"name": "B", "ip": "10.0.0.2", "mac": "AA:BB:CC:DD:EE:02", "depends_on": "A"},
                ]))

    def test_daemon_engine_coordination_and_stale_lock_cleanup(self):
        import tempfile
        from pathlib import Path
        import services.system_service as sys_mod

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            engine_lock = tmp_dir / "engine.lock"
            daemon_lock = tmp_dir / "daemon.lock"
            stale_lock = tmp_dir / "orphan_audit.lock"
            stale_lock.write_text("stale", encoding="utf-8")

            with patch.object(sys_mod, "DATA_DIR", tmp_dir), patch.object(
                sys_mod, "ENGINE_LOCK_FILE", engine_lock
            ), patch.object(sys_mod, "DAEMON_LOCK_FILE", daemon_lock):
                handle = SystemService.acquire_daemon_lock()
                self.assertIsNotNone(handle)
                try:
                    self.assertTrue(SystemService.is_background_engine_active())
                    self.assertTrue(engine_lock.exists())
                    removed = SystemService.cleanup_stale_locks(tmp_dir)
                    self.assertGreaterEqual(removed, 1)
                    self.assertFalse(stale_lock.exists())
                    # Mientras el daemon está activo, no borra engine.lock ni daemon.lock
                    self.assertTrue(engine_lock.exists())
                finally:
                    SystemService.release_daemon_lock(handle)
                self.assertFalse(SystemService.is_background_engine_active())
                self.assertFalse(engine_lock.exists())

    def test_kiosk_pin_exponential_backoff_and_audit(self):
        import tempfile
        from pathlib import Path
        import services.storage_service as ss_mod
        from services.storage_service import StorageService

        StorageService.reset_kiosk_backoff_state()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                fake_kiosk = Path(tmp) / "kiosk_prefs.json"
                with patch.object(ss_mod, "KIOSK_PREFS_FILE", fake_kiosk), patch.object(
                    SystemService, "secure_file_permissions"
                ):
                    st = StorageService()
                    self.assertTrue(st.set_kiosk_pin("4829"))

                    # 4 intentos fallidos -> aún sin lockout
                    for idx in range(1, 5):
                        ok, attempts, lockout = st.verify_kiosk_pin_with_backoff("0000")
                        self.assertFalse(ok)
                        self.assertEqual(attempts, idx)
                        self.assertEqual(lockout, 0)

                    # 5º intento fallido -> activa bloqueo de 30s
                    ok5, attempts5, lockout5 = st.verify_kiosk_pin_with_backoff("0000")
                    self.assertFalse(ok5)
                    self.assertEqual(attempts5, 5)
                    self.assertEqual(lockout5, 30)
                    self.assertGreater(st.get_kiosk_lockout_remaining(), 0)

                    # Intento durante enfriamiento -> rechazado incluso con PIN correcto
                    ok_during, _, rem = st.verify_kiosk_pin_with_backoff("4829")
                    self.assertFalse(ok_during)
                    self.assertGreater(rem, 0)

                    # Simular fin de enfriamiento -> 6º fallo duplica a 60s
                    StorageService._kiosk_mem_lockout_until = 0.0
                    prefs = st._load_kiosk_prefs()
                    prefs["lockout_until"] = 0.0
                    st._save_kiosk_prefs(prefs)

                    ok6, attempts6, lockout6 = st.verify_kiosk_pin_with_backoff("0000")
                    self.assertFalse(ok6)
                    self.assertEqual(attempts6, 6)
                    self.assertEqual(lockout6, 60)

                    # Simular fin de enfriamiento -> PIN correcto resetea contador a 0
                    StorageService._kiosk_mem_lockout_until = 0.0
                    prefs = st._load_kiosk_prefs()
                    prefs["lockout_until"] = 0.0
                    st._save_kiosk_prefs(prefs)

                    ok_good, attempts_good, lockout_good = st.verify_kiosk_pin_with_backoff("4829")
                    self.assertTrue(ok_good)
                    self.assertEqual(attempts_good, 0)
                    self.assertEqual(lockout_good, 0)
        finally:
            StorageService.reset_kiosk_backoff_state()

    def test_setup_wol_client_ps1_virtual_property_localization_and_idempotent_firewall(self):
        from services.wol_diagnostic_service import WolDiagnosticService

        script = WolDiagnosticService.generate_target_setup_script()
        for token in (
            "$_.Virtual -ne $true",
            "WSL",
            "Docker",
            "Reactivar con Magic Packet",
            "'Habilitado'",
            "'Activado'",
            "Get-NetFirewallRule -DisplayName",
            "show rule name='KestrelWOL-ICMPv4-Ping'",
        ):
            self.assertIn(token, script)

    def test_requirements_and_spec_no_wakeonlan(self):
        from pathlib import Path

        root = Path(__file__).resolve().parent.parent
        reqs = (root / "requirements.txt").read_text(encoding="utf-8")
        spec = (root / "packaging" / "KestrelWOL.spec").read_text(encoding="utf-8")
        self.assertNotIn("wakeonlan", reqs.lower())
        self.assertNotIn("wakeonlan", spec.lower())
        self.assertIn("services/oui_db.zlib", spec)

    def test_main_windowed_none_streams_safe(self):
        import importlib
        import sys
        import main as main_mod

        orig_out, orig_err = sys.stdout, sys.stderr
        try:
            sys.stdout = None
            sys.stderr = None
            importlib.reload(main_mod)
            self.assertIsNotNone(sys.stdout)
            self.assertIsNotNone(sys.stderr)
            sys.stderr.write("test\n")
            self.assertFalse(main_mod._HAS_REAL_STDERR)
        finally:
            if sys.stdout is not orig_out and sys.stdout is not None:
                try:
                    sys.stdout.close()
                except Exception:
                    pass
            if sys.stderr is not orig_err and sys.stderr is not None:
                try:
                    sys.stderr.close()
                except Exception:
                    pass
            sys.stdout, sys.stderr = orig_out, orig_err
            importlib.reload(main_mod)


if __name__ == "__main__":
    unittest.main()
