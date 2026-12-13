"""
Tests unitarios para AuditService (Auditoría Forense y Hash Chaining SHA-256).
"""

import hashlib
from pathlib import Path
import tempfile
import unittest
from services.audit_service import AuditService


class TestAuditService(unittest.TestCase):
    def setUp(self):
        self.audit = AuditService()

    def test_singleton_instance(self):
        audit2 = AuditService()
        self.assertIs(self.audit, audit2)

    def test_hash_chaining_progression(self):
        initial_hash = self.audit._last_hash

        # Disparar un log
        self.audit.log(
            action="TEST_ACTION_1",
            target_name="Host-Alpha",
            ip="192.0.2.10",
            mac="00:00:5E:00:53:01",
            status="SUCCESS",
            details="Test verification"
        )
        hash_1 = self.audit._last_hash
        self.assertNotEqual(initial_hash, hash_1)

        # Disparar un segundo log
        self.audit.log(
            action="TEST_ACTION_2",
            target_name="Host-Beta",
            ip="192.0.2.20",
            mac="00:00:5E:00:53:02",
            status="SUCCESS",
            details="Second verification"
        )
        hash_2 = self.audit._last_hash
        self.assertNotEqual(hash_1, hash_2)

    def test_log_chain_cryptographic_verification(self):
        previous_hash = self.audit._last_hash
        action = "CRYPTO_VERIFY"
        target_name = "Host-Gamma"
        ip = "192.0.2.30"
        mac = "00:00:5E:00:53:03"
        status = "SUCCESS"
        details = "Testing exact sha256 output"

        user = self.audit._get_current_user()
        expected_msg = (
            f"[USER: {user}] "
            f"[ACTION: {action}] "
            f"[HOST: {target_name}] "
            f"[IP: {ip}] "
            f"[MAC: {mac}] "
            f"[STATUS: {status}] "
            f"[INFO: {details}]"
        )

        expected_payload = f"{previous_hash}|{expected_msg}".encode("utf-8")
        expected_hash = hashlib.sha256(expected_payload).hexdigest()[:16]

        self.audit.log(
            action=action,
            target_name=target_name,
            ip=ip,
            mac=mac,
            status=status,
            details=details
        )

        self.assertEqual(self.audit._last_hash, expected_hash)

    def test_verify_integrity_detects_valid_and_tampered_chains(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            log_path = Path(tmp_dir) / "audit.log"
            prev = "GENESIS_NODE_ROOT"
            lines = []
            for idx in (1, 2):
                msg = f"[USER: op] [ACTION: WAKE] [HOST: PC-{idx}] [IP: 10.0.0.{idx}] [MAC: 00:11:22:33:44:0{idx}] [STATUS: SUCCESS]"
                sig = hashlib.sha256(f"{prev}|{msg}".encode("utf-8")).hexdigest()[:16]
                prev = sig
                lines.append(f"2026-12-13T20:00:0{idx}+0100 | {msg} [INTEGRITY: {sig}]\n")

            log_path.write_text("".join(lines), encoding="utf-8")
            ok_res = AuditService.verify_integrity(log_path)
            self.assertTrue(ok_res["valid"])
            self.assertEqual(ok_res["verified_lines"], 2)

            # Manipular la primera línea manteniendo la firma original
            tampered = [lines[0].replace("PC-1", "PC-FAKE"), lines[1]]
            log_path.write_text("".join(tampered), encoding="utf-8")
            bad_res = AuditService.verify_integrity(log_path)
            self.assertFalse(bad_res["valid"])
            self.assertEqual(bad_res["broken_line"], 1)

            # Truncar firma en la segunda línea
            truncated = [lines[0], lines[1].split("[INTEGRITY:")[0] + "\n"]
            log_path.write_text("".join(truncated), encoding="utf-8")
            trunc_res = AuditService.verify_integrity(log_path)
            self.assertFalse(trunc_res["valid"])
            self.assertEqual(trunc_res["broken_line"], 2)


if __name__ == "__main__":
    unittest.main()
