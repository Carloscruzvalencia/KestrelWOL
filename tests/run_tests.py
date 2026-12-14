#!/usr/bin/env python3
"""
KestrelWOL - Test Suite Runner (tests/run_tests.py)
Ejecuta toda la suite aislada en un directorio temporal (KESTRELWOL_DATA_DIR)
para no generar ni dejar archivos residuales en data/ del repositorio.
Salida mínima en tokens por defecto:
  - Si todo pasa: una sola línea compacta (ej. "OK 75/75 (1.20s)").
  - Si algo falla: únicamente el test afectado y la línea concreta del error.
  - Usa `-v` / `--verbose` si necesitas el detalle completo de unittest.
"""

import io
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

if sys.stdout is not None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def _extract_error_summary(tb_text: str) -> str:
    """Devuelve solo la última línea útil del traceback (tipo y mensaje del error)."""
    lines = [ln.strip() for ln in (tb_text or "").splitlines() if ln.strip()]
    return lines[-1] if lines else "Error sin detalle"


def _close_audit_handlers() -> None:
    """Cierra los manejadores de archivo de AuditService para liberar el TempDir en Windows."""
    mod = sys.modules.get("services.audit_service")
    if mod is None:
        return
    cls = getattr(mod, "AuditService", None)
    inst = getattr(cls, "_instance", None) if cls is not None else None
    logger = getattr(inst, "_logger", None) if inst is not None else None
    if logger is not None:
        for h in list(logger.handlers):
            try:
                h.flush()
                h.close()
            except Exception:
                pass
            try:
                logger.removeHandler(h)
            except Exception:
                pass


def main() -> None:
    verbose = "-v" in sys.argv or "--verbose" in sys.argv

    repo_root = Path(__file__).resolve().parent.parent
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))

    prev_data_dir = os.environ.get("KESTRELWOL_DATA_DIR")
    with tempfile.TemporaryDirectory(prefix="kestrelwol_tests_") as tmp_dir:
        os.environ["KESTRELWOL_DATA_DIR"] = tmp_dir
        try:
            start_time = time.time()
            tests_dir = Path(__file__).parent
            suite = unittest.TestLoader().discover(start_dir=str(tests_dir), pattern="test_*.py")

            if verbose:
                result = unittest.TextTestRunner(verbosity=2).run(suite)
                exit_code = 0 if result.wasSuccessful() else 1
            else:
                sink = io.StringIO()
                result = unittest.TextTestRunner(stream=sink, verbosity=0).run(suite)
                elapsed = time.time() - start_time

                if result.wasSuccessful():
                    print(f"OK {result.testsRun}/{result.testsRun} ({elapsed:.2f}s)")
                    exit_code = 0
                else:
                    bad_count = len(result.failures) + len(result.errors)
                    print(f"FAIL {bad_count}/{result.testsRun} ({elapsed:.2f}s)")
                    for test, tb in result.failures:
                        print(f"[FAIL] {test.id()}: {_extract_error_summary(tb)}")
                    for test, tb in result.errors:
                        print(f"[ERR] {test.id()}: {_extract_error_summary(tb)}")
                    exit_code = 1
        finally:
            _close_audit_handlers()
            if prev_data_dir is None:
                os.environ.pop("KESTRELWOL_DATA_DIR", None)
            else:
                os.environ["KESTRELWOL_DATA_DIR"] = prev_data_dir

    sys.exit(exit_code)


if __name__ == "__main__":
    main()
