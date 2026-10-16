"""Create the portable ZIP, per-user installer and final SHA-256 manifest."""
import argparse
import hashlib
from importlib.metadata import distribution
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tomllib

from build_windows import ROOT, MACHINES, pe_machine


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iscc", type=Path)
    parser.add_argument("--arch", choices=MACHINES)
    args = parser.parse_args()
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    detected = next((name for name, machine in MACHINES.items() if pe_machine(Path(sys.executable)) == machine), None)
    arch = args.arch or detected
    if arch is None or arch != detected:
        raise RuntimeError("Unknown Python architecture")
    source = ROOT / f"dist/VELUM-{arch}.dist"
    if pe_machine(source / "VELUM.exe") != MACHINES[arch]:
        raise RuntimeError("Release executable architecture does not match the requested package")
    release = ROOT / "release"
    target = release / f"VELUM-{version}-windows-{arch}"
    if target.exists():
        raise SystemExit(f"Release directory already exists; inspect it before replacing: {target}")
    release.mkdir(exist_ok=True)
    shutil.copytree(source, target)
    forbidden = {".git", ".venv", ".venv-x64", "__pycache__", "build"}
    for path in target.rglob("*"):
        if path.name in forbidden or path.suffix.lower() in (".pdf", ".velum", ".py", ".pyc", ".pdb", ".obj"):
            raise RuntimeError(f"Unexpected release content: {path.relative_to(target)}")
    (target / "README.txt").write_text(
        f"VELUM {version} beta — Windows {arch}\nConcordant Atelier\n\n"
        "Extract the entire folder, then double-click VELUM.exe. No Python installation is required.\n"
        "Keep all supplied runtime files alongside the executable.\n"
        "Open PDFs or .velum sessions in independent tabs; Ctrl+Tab switches tabs and Ctrl+W closes one.\n"
        "Each tab has its own edits, Undo/Redo and unsaved-change protection.\n"
        "Local/offline PDF form filling: rich text, bullets/numbering, Quick Text, Highlight and Strikeout.\n"
        "Use mm rulers, Precision X/Y/W/H, guides, grid and Smart Snap for exact placement.\n"
        "Smart Snap uses page edges, guides, source vector form lines, objects and optional grid.\n"
        "Password-protected PDFs prompt for a password, kept only in memory for that tab.\n"
        "Save PDF produces a new output PDF; the source PDF is preserved.\n"
        "Restricted printable PDFs use Print Flattened Copy; Save PDF respects modification restrictions.\n"
        "Flattened printing replaces redacted pixels before sending a single opaque page image.\n"
        "Only one page is composed in memory at a time; no temporary modified source PDF is created.\n"
        "Print quality permissions are respected; printing-prohibited PDFs cannot be printed.\n"
        ".velum sessions preserve editable work and verify the source PDF using SHA-256.\n"
        "Keep the original source PDF with your editable session.\n"
        "New sessions use v2; existing v1 sessions remain readable. Passwords are never stored.\n"
        "Always visually inspect final redacted output before sending important documents.\n"
        "This beta does not support every PDF. Font appearance depends on installed fonts.\n"
        "The application and installer are unsigned.\n", encoding="utf-8")
    notices = target / "licenses"
    notices.mkdir(exist_ok=True)
    supplied_notices = []
    for name in ("PyMuPDF", "PySide6", "PySide6_Essentials", "PySide6_Addons", "shiboken6", "Nuitka", "Pillow"):
        package = distribution(name)
        for file in package.files or ():
            if any(token in file.name.lower() for token in ("license", "copying", "copyright", "notice")) and ".dist-info" in str(file):
                path = package.locate_file(file)
                if path.is_file():
                    destination = notices / name / file.name
                    destination.parent.mkdir(exist_ok=True)
                    shutil.copy2(path, destination)
                    supplied_notices.append(f"{name}: licenses/{name}/{file.name}")
    shutil.copy2(ROOT / "deployment/licenses/AGPL-3.0.txt", notices / "AGPL-3.0.txt")
    shutil.copy2(ROOT / "docs/DISTRIBUTION-READINESS.md", target / "DISTRIBUTION-READINESS.md")
    third_party = (
        "Includes CPython, Qt/PySide6/Shiboken and PyMuPDF/MuPDF.\n"
        "Their respective licenses and copyright notices apply.\n"
        "Python: https://docs.python.org/3/license.html\n"
        "Qt/PySide6: https://doc.qt.io/qtforpython-6/licenses.html\n"
        "PyMuPDF/MuPDF: https://pymupdf.readthedocs.io/en/latest/about.html#license-and-copyright\n"
        "Nuitka: https://nuitka.net/pages/overview.html\n"
        "License texts supplied by the installed distributions are included in licenses/.\n"
        "PyMuPDF's supplied COPYING identifies AGPL 3.0 or an Artifex commercial license.\n"
        "The official GNU AGPL v3 text is included in licenses/AGPL-3.0.txt.\n"
        "Public redistribution must meet the respective licenses; this build does not establish legal clearance.\n")
    third_party += "\nSupplied distribution notices:\n" + "\n".join(supplied_notices) + "\n"
    (target / "THIRD-PARTY-NOTICES.txt").write_text(third_party, encoding="utf-8")
    (notices / "THIRD-PARTY.txt").write_text(third_party, encoding="utf-8")
    python_license = Path(__import__("sys").base_prefix) / "LICENSE.txt"
    if python_license.is_file():
        shutil.copy2(python_license, notices / "Python-LICENSE.txt")
    inno_license = (args.iscc or Path(os.environ["LOCALAPPDATA"]) / "Programs/Inno Setup 6/ISCC.exe").parent / "license.txt"
    if inno_license.is_file():
        shutil.copy2(inno_license, notices / "Inno-Setup-LICENSE.txt")
    archive = Path(shutil.make_archive(str(target), "zip", release, target.name))
    compiler = args.iscc or Path(os.environ["LOCALAPPDATA"]) / "Programs/Inno Setup 6/ISCC.exe"
    subprocess.run([str(compiler), f"/DAppArch={arch}", f"/DAppVersion={version}", f"/DReleaseDir={target}",
                    f"/DOutputDir={release}", str(ROOT / "deployment/velum.iss")], check=True)
    installer = release / f"VELUM-{version}-Setup-windows-{arch}.exe"
    hashes = {}
    manifest = release / "SHA256SUMS.txt"
    if manifest.exists():
        hashes.update({name: digest for digest, name in (line.split('  ', 1) for line in manifest.read_text().splitlines())
                       if name.startswith(f"VELUM-{version}-") and (release / name).is_file()})
    for path in (archive, installer):
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        hashes[path.name] = digest
    lines = [f"{digest}  {name}" for name, digest in sorted(hashes.items())]
    manifest.write_text("\n".join(lines) + "\n", encoding="ascii")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
