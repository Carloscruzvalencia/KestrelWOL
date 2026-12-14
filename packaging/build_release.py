"""
Script de empaquetado oficial de KestrelWOL (--onedir ZIP + SHA256SUMS.txt).
Reduce drásticamente los falsos positivos heurísticos de Defender/SmartScreen frente a --onefile.

Uso:
    python packaging/build_release.py
    python packaging/build_release.py --skip-tests
"""

import argparse
import hashlib
from pathlib import Path
import subprocess
import sys
import zipfile

from PIL import Image

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.config import APP_VERSION

BUILD_DIR = ROOT_DIR / "build"
DIST_DIR = ROOT_DIR / "dist"
SPEC_FILE = Path(__file__).resolve().parent / "KestrelWOL.spec"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _generate_ico() -> None:
    png_path = ROOT_DIR / "assets" / "logo-icon.png"
    ico_path = BUILD_DIR / "kestrelwol.ico"
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    if png_path.exists():
        img = Image.open(png_path).convert("RGBA")
        img.save(ico_path, format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (32, 32), (16, 16)])


def _zip_onedir(onedir_path: Path, zip_path: Path) -> None:
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for item in sorted(onedir_path.rglob("*")):
            if item.is_file():
                arcname = Path("KestrelWOL") / item.relative_to(onedir_path)
                zf.write(item, arcname=str(arcname))


def main() -> int:
    parser = argparse.ArgumentParser(description="Empaqueta KestrelWOL en modo --onedir + ZIP + SHA-256")
    parser.add_argument("--skip-tests", action="store_true", help="Omite la ejecución previa de tests")
    args = parser.parse_args()

    if not args.skip_tests:
        print("[*] Ejecutando suite de tests unitarios...")
        res_t = subprocess.run([sys.executable, str(ROOT_DIR / "tests" / "run_tests.py")], cwd=str(ROOT_DIR))
        if res_t.returncode != 0:
            print("[!] Suite de tests fallida. Empaquetado cancelado.")
            return res_t.returncode

    _generate_ico()

    print("[*] Compilando ejecutable con PyInstaller (--onedir, sin UPX)...")
    res_b = subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", str(SPEC_FILE)],
        cwd=str(ROOT_DIR),
    )
    if res_b.returncode != 0:
        print("[!] Error durante la compilación de PyInstaller.")
        return res_b.returncode

    onedir_path = DIST_DIR / "KestrelWOL"
    exe_path = onedir_path / "KestrelWOL.exe"
    if not exe_path.exists():
        print(f"[!] No se encontró el binario esperado en {exe_path}")
        return 1

    zip_name = f"KestrelWOL-v{APP_VERSION}-win64-onedir.zip"
    zip_path = DIST_DIR / zip_name
    print(f"[*] Empaquetando directorio en {zip_path}...")
    _zip_onedir(onedir_path, zip_path)

    zip_sha = _sha256_file(zip_path)
    exe_sha = _sha256_file(exe_path)

    sums_path = DIST_DIR / "SHA256SUMS.txt"
    sums_content = (
        f"# KestrelWOL v{APP_VERSION} (--onedir portable build, UPX disabled)\n"
        f"{zip_sha}  {zip_name}\n"
        f"{exe_sha}  KestrelWOL/KestrelWOL.exe\n"
    )
    sums_path.write_text(sums_content, encoding="utf-8")

    print("\n[+] Empaquetado completado satisfactoriamente:")
    print(f"    ZIP:     {zip_path}")
    print(f"    SHA-256: {zip_sha}")
    print(f"    EXE:     {exe_path}")
    print(f"    SHA-256: {exe_sha}")
    print(f"    SUMS:    {sums_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
