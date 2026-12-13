"""
Tests unitarios para SystemService (Utilidades de Sistema, ARP e Instancia Única).
"""

import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from services.oui_service import OuiService
from services.scanner_service import ScannerService
from services.system_service import IPV4_SAFE_REGEX, SystemService


class TestSystemService(unittest.TestCase):
    def test_ipv4_safe_regex(self):
        self.assertTrue(IPV4_SAFE_REGEX.match("192.0.2.1"))
        self.assertTrue(IPV4_SAFE_REGEX.match("10.0.0.254"))
        self.assertFalse(IPV4_SAFE_REGEX.match("192.0.2.300"))
        self.assertFalse(IPV4_SAFE_REGEX.match("malicious;rm -rf /"))

    @patch.object(SystemService, "get_arp_table")
    def test_get_arp_devices_filters_broadcast_and_ignored(self, mock_get_arp_table):
        # Simular tabla ARP del sistema
        mock_get_arp_table.return_value = {
            "192.0.2.1": "00:00:5E:00:53:01",
            "192.0.2.50": "00:00:5E:00:53:02",
            "192.0.2.255": "ff:ff:ff:ff:ff:ff",  # Broadcast -> debe filtrarse
            "224.0.0.22": "01:00:5e:00:00:16",   # Multicast -> debe filtrarse
            "192.0.2.99": "00:00:5E:00:53:99",   # Ignorada -> debe filtrarse
        }

        devices = SystemService.get_arp_devices(ignored_ips=["192.0.2.99"])
        ips_found = [d["ip"] for d in devices]

        self.assertIn("192.0.2.1", ips_found)
        self.assertIn("192.0.2.50", ips_found)
        self.assertNotIn("192.0.2.255", ips_found)
        self.assertNotIn("224.0.0.22", ips_found)
        self.assertNotIn("192.0.2.99", ips_found)

    @patch.object(SystemService, "get_local_ipv4_networks")
    def test_resolve_subnet_broadcasts_dynamic_vlans(self, mock_local_nets):
        mock_local_nets.return_value = [
            {
                "ip": "10.20.0.10",
                "mask": "255.255.254.0",
                "network": "10.20.0.0/23",
                "broadcast": "10.20.1.255",
                "prefixlen": "23",
            },
            {
                "ip": "192.168.10.5",
                "mask": "255.255.255.128",
                "network": "192.168.10.0/25",
                "broadcast": "192.168.10.127",
                "prefixlen": "25",
            },
        ]

        # IP dentro de subred /23 local debe usar 10.20.1.255 (no .0.255)
        b_23 = SystemService.resolve_subnet_broadcasts("10.20.0.45")
        self.assertEqual(b_23, ["10.20.1.255"])

        # IP dentro de subred /25 local debe usar 192.168.10.127
        b_25 = SystemService.resolve_subnet_broadcasts("192.168.10.42")
        self.assertEqual(b_25, ["192.168.10.127"])

        # VLAN remota con máscara explícita /22
        b_remote = SystemService.resolve_subnet_broadcasts("172.16.2.80", subnet_mask="/22")
        self.assertEqual(b_remote, ["172.16.3.255"])

    @patch.object(SystemService, "get_arp_devices", return_value=[{"ip": "192.168.50.1", "mac": "aa:bb:cc:dd:ee:01", "host": "Dispositivo de red", "type": "Red LAN"}])
    @patch.object(SystemService, "arp_probe_ip")
    @patch.object(SystemService, "get_local_ipv4_networks")
    def test_active_arp_scan_sweeps_subnet_and_merges(self, mock_nets, mock_probe, _mock_arp_devs):
        mock_nets.return_value = [
            {
                "ip": "192.168.50.10",
                "mask": "255.255.255.248",
                "network": "192.168.50.8/29",
                "broadcast": "192.168.50.15",
                "prefixlen": "29",
            }
        ]
        mock_probe.side_effect = lambda ip: "78:c4:fa:00:00:01" if ip == "192.168.50.11" else None

        devices = SystemService.active_arp_scan(ignored_ips=["192.168.50.12"])
        by_ip = {d["ip"]: d["mac"] for d in devices}
        self.assertEqual(by_ip.get("192.168.50.11"), "78:c4:fa:00:00:01")
        self.assertEqual(by_ip.get("192.168.50.1"), "aa:bb:cc:dd:ee:01")

    def test_oui_offline_lookup(self):
        self.assertIn("Oculus", OuiService.lookup("2C:26:17:11:22:33"))
        self.assertIn("Meta", OuiService.lookup("78:C4:FA:00:00:01"))
        self.assertIn("Bytedance", OuiService.lookup("E4:05:F8:00:00:01"))
        self.assertIn("ASUSTek", OuiService.lookup("00:0C:6E:00:00:01"))
        self.assertIn("Intel", OuiService.lookup("00:02:B3:00:00:01"))
        self.assertIn("Realtek", OuiService.lookup("00:E0:4C:00:00:01"))
        self.assertIn("LAA", OuiService.lookup("02:11:22:33:44:55"))

    @patch("subprocess.run")
    def test_remote_power_action_ssh_linux_and_windows(self, mock_run):
        mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")

        ok, msg = SystemService.remote_power_action(
            "10.20.0.50",
            action="shutdown",
            method="ssh_linux",
            ssh_user="deck",
        )
        self.assertTrue(ok)
        self.assertIn("SSH", msg)
        cmd = mock_run.call_args[0][0]
        self.assertEqual(cmd[0], "ssh")
        self.assertIn("deck@10.20.0.50", cmd)
        self.assertIn("shutdown -h now", cmd[-1])

        ok_win, _ = SystemService.remote_power_action(
            "10.20.0.51",
            action="reboot",
            timeout_sec=15,
            method="ssh_windows",
            ssh_user="admin",
        )
        self.assertTrue(ok_win)
        cmd_win = mock_run.call_args[0][0]
        self.assertIn("admin@10.20.0.51", cmd_win)
        self.assertEqual(cmd_win[-1], "shutdown /r /t 15 /f")

        bad_ok, bad_msg = SystemService.remote_power_action(
            "10.20.0.50",
            method="ssh_linux",
            ssh_user="root;rm -rf /",
        )
        self.assertFalse(bad_ok)
        self.assertIn("inválido", bad_msg.lower())

    @patch("subprocess.run", side_effect=subprocess.TimeoutExpired(cmd="shutdown", timeout=3.0))
    def test_remote_power_action_rpc_enforces_strict_timeout(self, mock_run):
        ok, msg = SystemService.remote_power_action("192.168.1.99", action="shutdown", method="rpc")
        self.assertFalse(ok)
        self.assertIn("3s", msg)
        self.assertEqual(mock_run.call_args.kwargs.get("timeout"), 3.0)

    @patch("subprocess.run", side_effect=subprocess.TimeoutExpired(cmd="arp", timeout=3.0))
    def test_get_arp_table_enforces_strict_timeout(self, mock_run):
        table = SystemService.get_arp_table(force_refresh=True)
        self.assertEqual(table, {})
        self.assertEqual(mock_run.call_args.kwargs.get("timeout"), 3.0)

    @patch("services.system_service.platform.system", return_value="Windows")
    def test_single_instance_mutex_allows_startup_even_if_socket_blocked(self, _mock_sys):
        fake_kernel32 = MagicMock()
        fake_kernel32.CreateMutexW.return_value = 12345

        fake_ctypes = MagicMock()
        fake_ctypes.WinDLL.return_value = fake_kernel32
        fake_ctypes.get_last_error.return_value = 0

        with patch.dict("sys.modules", {"ctypes": fake_ctypes, "ctypes.wintypes": MagicMock()}), \
             patch("services.system_service.socket.socket") as mock_sock_cls, \
             patch("services.system_service.SINGLE_INSTANCE_PORT_FILE", new=MagicMock()):
            mock_sock = MagicMock()
            mock_sock.bind.side_effect = OSError("Port blocked by firewall")
            mock_sock_cls.return_value = mock_sock

            ok, guard = SystemService.setup_single_instance()
            self.assertTrue(ok)
            self.assertIsNotNone(guard)
            guard.close()
            fake_ctypes.windll.kernel32.CloseHandle.assert_called_with(12345)

    @patch("services.system_service.platform.system", return_value="Windows")
    def test_single_instance_mutex_rejects_duplicate_instance(self, _mock_sys):
        fake_kernel32 = MagicMock()
        fake_kernel32.CreateMutexW.return_value = 54321

        fake_ctypes = MagicMock()
        fake_ctypes.WinDLL.return_value = fake_kernel32
        fake_ctypes.get_last_error.return_value = 183  # ERROR_ALREADY_EXISTS

        with patch.dict("sys.modules", {"ctypes": fake_ctypes, "ctypes.wintypes": MagicMock()}), \
             patch.object(SystemService, "_signal_existing_instance") as mock_signal:
            ok, guard = SystemService.setup_single_instance()
            self.assertFalse(ok)
            self.assertIsNone(guard)
            mock_signal.assert_called_once()

    def test_scanner_service_bounds_hung_reverse_dns(self):
        import threading
        import time

        done_evt = threading.Event()
        result_holder = []

        def slow_gethostbyaddr(_ip):
            time.sleep(1.5)
            raise OSError("DNS timeout")

        mock_storage = MagicMock()
        mock_storage.load_ignored_ips.return_value = []
        scanner = ScannerService(storage_service=mock_storage)
        scanner.DNS_RESOLVE_TIMEOUT_SECONDS = 0.15

        t0 = time.monotonic()
        with patch.object(SystemService, "active_arp_scan", return_value=[{"ip": "192.168.1.77", "mac": "aa:bb:cc:dd:ee:77", "host": "Dispositivo de red", "type": "Red LAN"}]), \
             patch("services.scanner_service.socket.gethostbyaddr", side_effect=slow_gethostbyaddr):
            scanner.scan_arp_async(
                on_complete=lambda devs: (result_holder.extend(devs), done_evt.set()),
            )
            finished = done_evt.wait(timeout=1.0)
        elapsed = time.monotonic() - t0

        self.assertTrue(finished)
        self.assertLess(elapsed, 0.8)
        self.assertEqual(len(result_holder), 1)


if __name__ == "__main__":
    unittest.main()
