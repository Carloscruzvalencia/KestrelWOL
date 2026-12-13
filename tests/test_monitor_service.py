"""
Tests unitarios para MonitorService (Verificación post-acción y estados transitorios).
"""

import time
import unittest
from unittest.mock import MagicMock, patch

from services.monitor_service import MonitorService


class TestMonitorService(unittest.TestCase):
    def test_track_power_transition_wake_confirmed(self):
        events = []
        mock_audit = MagicMock()
        monitor = MonitorService(
            on_status_change=lambda m, st: events.append((m["name"], st)),
            audit_service=mock_audit,
        )
        machine = {"name": "VR-01", "ip": "10.20.0.50", "mac": "78:C4:FA:00:00:01"}

        calls = iter(["offline", "online"])
        with patch("services.system_service.SystemService.check_machine_status", side_effect=lambda *_a: next(calls, "online")):
            monitor.track_power_transition(
                machine,
                expected_status="online",
                timeout_seconds=1.0,
                poll_seconds=0.05,
            )
            deadline = time.time() + 1.5
            while len(events) < 2 and time.time() < deadline:
                time.sleep(0.02)

        monitor.stop()
        self.assertEqual(events[0], ("VR-01", "booting"))
        self.assertEqual(events[-1], ("VR-01", "online"))
        mock_audit.log.assert_called()
        self.assertEqual(mock_audit.log.call_args[0][0], "WAKE_CONFIRMED")

    def test_track_power_transition_wake_timeout_logs_failure(self):
        events = []
        mock_audit = MagicMock()
        monitor = MonitorService(
            on_status_change=lambda m, st: events.append((m["name"], st)),
            audit_service=mock_audit,
        )
        machine = {"name": "VR-02", "ip": "10.20.0.51", "mac": "78:C4:FA:00:00:02"}

        with patch("services.system_service.SystemService.check_machine_status", return_value="offline"):
            monitor.track_power_transition(
                machine,
                expected_status="online",
                timeout_seconds=0.15,
                poll_seconds=0.05,
            )
            deadline = time.time() + 1.5
            while ("VR-02", "boot_failed") not in events and time.time() < deadline:
                time.sleep(0.02)

        monitor.stop()
        self.assertEqual(events[0], ("VR-02", "booting"))
        self.assertIn(("VR-02", "boot_failed"), events)
        self.assertEqual(mock_audit.log.call_args[0][0], "WAKE_TIMEOUT")
        self.assertEqual(mock_audit.log.call_args[1]["status"], "FAILURE")

    def test_track_power_transition_shutdown_timeout(self):
        events = []
        mock_audit = MagicMock()
        monitor = MonitorService(
            on_status_change=lambda m, st: events.append((m["name"], st)),
            audit_service=mock_audit,
        )
        machine = {"name": "VR-03", "ip": "10.20.0.52", "mac": "78:C4:FA:00:00:03"}

        with patch("services.system_service.SystemService.check_machine_status", return_value="online"):
            monitor.track_power_transition(
                machine,
                expected_status="offline",
                timeout_seconds=0.15,
                poll_seconds=0.05,
            )
            deadline = time.time() + 1.5
            while ("VR-03", "shutdown_failed") not in events and time.time() < deadline:
                time.sleep(0.02)

        monitor.stop()
        self.assertEqual(events[0], ("VR-03", "shutting_down"))
        self.assertIn(("VR-03", "shutdown_failed"), events)
        self.assertEqual(mock_audit.log.call_args[0][0], "SHUTDOWN_TIMEOUT")


if __name__ == "__main__":
    unittest.main()
