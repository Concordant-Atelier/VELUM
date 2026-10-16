"""Create the portable ZIP, per-user installer and final SHA-256 manifest."""
import argparse
import hashlib
from importlib.metadata import distribution
import os
from pathlib import Path
import shutil
import subprocess
import tomllib

from build_windows import ROOT, pe_machine


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iscc", type=Path)
    args = parser.parse_args()
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    source = ROOT / "dist/VELUM-arm64.dist"
    if pe_machine(source / "VELUM.exe") != 0xAA64:
        raise RuntimeError("Only verified native ARM64 builds may be packaged")
    release = ROOT / "release"
    target = release / f"VELUM-{version}-windows-arm64"
    if target.exists():
        raise SystemExit(f"Release directory already exists; inspect it before replacing: {target}")
    release.mkdir(exist_ok=True)
    shutil.copytree(source, target)
    forbidden = {".git", ".venv", "__pycache__", "build"}
    for path in target.rglob("*"):
        if path.name in forbidden or path.suffix.lower() in (".pdf", ".velum", ".py", ".pyc", ".pdb", ".obj"):
            raise RuntimeError(f"Unexpected release content: {path.relative_to(target)}")
    (target / "README.txt").write_text(
        f"VELUM {version} — Windows ARM64\nConcordant Atelier\n\n"
        "Extract the entire folder, then double-click VELUM.exe. No Python installation is required.\n"
        "Keep all supplied runtime files alongside the executable.\n"
        "Open PDFs or .velum sessions in independent tabs; Ctrl+Tab switches tabs and Ctrl+W closes one.\n"
        "Each tab has its own edits, Undo/Redo and unsaved-change protection.\n"
        "Password-protected PDFs prompt for a password, kept only in memory for that tab.\n"
        "Save PDF produces a new output PDF; the source PDF is preserved.\n"
        ".velum sessions preserve editable work and verify the source PDF using SHA-256.\n"
        "Keep the original source PDF with your editable session.\n"
        "The application and installer are unsigned.\n", encoding="utf-8")
    notices = target / "licenses"
    notices.mkdir(exist_ok=True)
    for name in ("PyMuPDF", "PySide6", "PySide6_Essentials", "PySide6_Addons", "shiboken6", "Nuitka", "Pillow"):
        package = distribution(name)
        for file in package.files or ():
            if any(token in file.name.lower() for token in ("license", "copying", "copyright", "notice")) and ".dist-info" in str(file):
                path = package.locate_file(file)
                if path.is_file():
                    destination = notices / name / file.name
                    destination.parent.mkdir(exist_ok=True)
                    shutil.copy2(path, destination)
    (notices / "THIRD-PARTY.txt").write_text(
        "Includes CPython, Qt/PySide6/Shiboken and PyMuPDF/MuPDF.\n"
        "Their respective licenses and copyright notices apply.\n"
        "Python: https://docs.python.org/3/license.html\n"
        "Qt/PySide6: https://doc.qt.io/qtforpython-6/licenses.html\n"
        "PyMuPDF/MuPDF: https://pymupdf.readthedocs.io/en/latest/about.html#license-and-copyright\n"
        "Nuitka: https://nuitka.net/pages/overview.html\n"
        "This release is for personal/internal use. Redistribution must meet the bundled components' licenses.\n", encoding="utf-8")
    python_license = Path(__import__("sys").base_prefix) / "LICENSE.txt"
    if python_license.is_file():
        shutil.copy2(python_license, notices / "Python-LICENSE.txt")
    archive = Path(shutil.make_archive(str(target), "zip", release, target.name))
    compiler = args.iscc or Path(os.environ["LOCALAPPDATA"]) / "Programs/Inno Setup 6/ISCC.exe"
    subprocess.run([str(compiler), f"/DAppVersion={version}", f"/DReleaseDir={target}",
                    f"/DOutputDir={release}", str(ROOT / "deployment/velum.iss")], check=True)
    installer = release / f"VELUM-{version}-Setup-windows-arm64.exe"
    hashes = []
    for path in (archive, installer):
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        hashes.append(f"{digest}  {path.name}")
    (release / "SHA256SUMS.txt").write_text("\n".join(hashes) + "\n", encoding="ascii")
    print("\n".join(hashes))


if __name__ == "__main__":
    main()
