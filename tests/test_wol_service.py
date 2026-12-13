"""
Tests unitarios para WolService (Servicio de Wake-on-LAN y seguridad de red).
"""

import unittest
from unittest.mock import MagicMock, patch
from services.wol_service import WolService


class TestWolService(unittest.TestCase):
    def setUp(self):
        self.mock_audit = MagicMock()
        self.wol = WolService(audit_service=self.mock_audit)

    # ---------------------------------------------------------
    # Validación y Sanitización de IP
    # ---------------------------------------------------------
    def test_validate_ip_valid(self):
        valid_ips = [
            "192.0.2.1",
            "10.0.0.1",
            "172.16.254.1",
            "127.0.0.1",
            "255.255.255.255",
            "0.0.0.0",
        ]
        for ip in valid_ips:
            with self.subTest(ip=ip):
                self.assertTrue(self.wol.validate_ip(ip))

    def test_validate_ip_invalid(self):
        invalid_ips = [
            "256.1.1.1",
            "192.0.2",
            "192.0.2.1.1",
            "abc.def.ghi.jkl",
            "192.0.2.-1",
            "192.0.2.999",
            "",
            None,
        ]
        for ip in invalid_ips:
            with self.subTest(ip=ip):
                self.assertFalse(self.wol.validate_ip(ip))

    # ---------------------------------------------------------
    # Validación y Sanitización de MAC
    # ---------------------------------------------------------
    def test_validate_mac_valid(self):
        valid_macs = [
            "00:00:5E:00:53:01",
            "00-00-5E-00-53-01",
            "aa:bb:cc:dd:ee:ff",
            "AA:BB:CC:DD:EE:FF",
            "00005E005301",
            "AABBCCDDEEFF",
        ]
        for mac in valid_macs:
            with self.subTest(mac=mac):
                self.assertTrue(self.wol.validate_mac(mac))

    def test_validate_mac_invalid(self):
        invalid_macs = [
            "00:11:22:33:44",
            "00:11:22:33:44:55:66",
            "00:11:22:33:44:GG",
            "INVALID_MAC_ADDR",
            "",
            None,
        ]
        for mac in invalid_macs:
            with self.subTest(mac=mac):
                self.assertFalse(self.wol.validate_mac(mac))

    # ---------------------------------------------------------
    # Construcción canónica del Magic Packet (102 bytes)
    # ---------------------------------------------------------
    def test_create_magic_packet_structure(self):
        mac = "00:00:5E:00:53:01"
        packet = self.wol.create_magic_packet(mac)

        # Longitud total estricta: 6 bytes de 0xFF + 16 repeticiones de 6 bytes MAC = 102 bytes
        self.assertEqual(len(packet), 102)

        # Primeros 6 bytes deben ser 0xFF
        self.assertEqual(packet[:6], b"\xff" * 6)

        # Los siguientes 96 bytes deben ser 16 repeticiones del MAC
        mac_raw = bytes.fromhex("00005E005301")
        self.assertEqual(packet[6:], mac_raw * 16)

    def test_create_magic_packet_invalid_raises_value_error(self):
        with self.assertRaises(ValueError):
            self.wol.create_magic_packet("invalid-mac")

    # ---------------------------------------------------------
    # Envío y Sanitización en send_packet
    # ---------------------------------------------------------
    def test_send_packet_rejects_invalid_mac(self):
        success, msg = self.wol.send_packet("invalid-mac")
        self.assertFalse(success)
        self.assertIn("MAC", msg)
        self.mock_audit.log.assert_called_once()

    def test_send_packet_rejects_invalid_ip(self):
        success, msg = self.wol.send_packet("00:00:5E:00:53:01", ip="999.999.999.999")
        self.assertFalse(success)
        self.assertIn("IP", msg)
        self.mock_audit.log.assert_called_once()

    @patch("socket.socket")
    def test_send_packet_success_with_socket(self, mock_socket_cls):
        mock_sock_instance = MagicMock()
        mock_socket_cls.return_value = mock_sock_instance

        success, msg = self.wol.send_packet("00:00:5E:00:53:01", ip="192.0.2.50")
        self.assertTrue(success)
        self.assertTrue(mock_sock_instance.sendto.called)

    @patch("socket.socket")
    @patch("services.system_service.SystemService.get_local_ipv4_networks", return_value=[])
    def test_send_packet_uses_directed_subnet_broadcast(self, _mock_nets, mock_socket_cls):
        mock_sock_instance = MagicMock()
        mock_socket_cls.return_value = mock_sock_instance

        success, _ = self.wol.send_packet(
            "00:00:5E:00:53:01",
            ip="10.10.0.50",
            subnet_mask="255.255.254.0",
        )
        self.assertTrue(success)
        sent_targets = {call.args[1][0] for call in mock_sock_instance.sendto.call_args_list}
        self.assertIn("10.10.1.255", sent_targets)
        self.assertIn("10.10.0.50", sent_targets)
        self.assertIn("255.255.255.255", sent_targets)

    def test_validate_subnet_mask(self):
        self.assertTrue(self.wol.validate_subnet_mask("255.255.254.0"))
        self.assertTrue(self.wol.validate_subnet_mask("/23"))
        self.assertTrue(self.wol.validate_subnet_mask(""))
        self.assertFalse(self.wol.validate_subnet_mask("invalid-mask"))

    @patch("socket.socket")
    @patch("services.system_service.SystemService.get_local_ipv4_networks")
    def test_send_packet_binds_physical_nic_over_virtual_in_auto_mode(self, mock_nets, mock_socket_cls):
        mock_nets.return_value = [
            {
                "ip": "172.18.0.1",
                "mask": "255.255.0.0",
                "network": "172.18.0.0/16",
                "broadcast": "172.18.255.255",
                "prefixlen": "16",
                "name": "vEthernet (WSL)",
                "is_virtual": True,
            },
            {
                "ip": "192.168.1.25",
                "mask": "255.255.255.0",
                "network": "192.168.1.0/24",
                "broadcast": "192.168.1.255",
                "prefixlen": "24",
                "name": "Ethernet",
                "is_virtual": False,
            },
        ]
        mock_sock = MagicMock()
        mock_socket_cls.return_value = mock_sock

        ok, _ = self.wol.send_packet("00:00:5E:00:53:01", ip="192.168.1.50")
        self.assertTrue(ok)
        mock_sock.bind.assert_called_with(("192.168.1.25", 0))

    @patch("socket.socket")
    @patch("services.system_service.SystemService.get_local_ipv4_networks", return_value=[])
    def test_send_packet_binds_explicit_interface_and_rejects_invalid(self, _mock_nets, mock_socket_cls):
        mock_sock = MagicMock()
        mock_socket_cls.return_value = mock_sock

        ok_bad, msg_bad = self.wol.send_packet("00:00:5E:00:53:01", interface_ip="999.999.1.1")
        self.assertFalse(ok_bad)
        self.assertIn("Interfaz", msg_bad)

        ok, _ = self.wol.send_packet("00:00:5E:00:53:01", ip="10.20.0.50", interface_ip="10.20.0.5")
        self.assertTrue(ok)
        mock_sock.bind.assert_called_with(("10.20.0.5", 0))


if __name__ == "__main__":
    unittest.main()
