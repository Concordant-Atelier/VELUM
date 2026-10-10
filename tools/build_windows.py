"""Native ARM64 standalone build using Qt's pyside6-deploy wrapper."""
import argparse
import configparser
import os
from pathlib import Path
import platform
import shlex
import shutil
import struct
import subprocess
import sys
import tomllib

import PySide6

ROOT = Path(__file__).resolve().parents[1]
DESCRIPTION = "VELUM — The Veiled Page — Redaction, Proof & Print"


def apply_metadata(exe, numeric_version):
    """Write Unicode resources directly, independent of wrapper locale decoding."""
    import ctypes.wintypes  # Initialize the Windows types expected by Nuitka's writer.
    from nuitka.Tracing import postprocessing_logger
    from nuitka.utils.WindowsResources import addVersionInfoResource

    version = tuple(map(int, numeric_version.split(".")))
    addVersionInfoResource(
        string_values={"CompanyName": "Concordant Atelier", "ProductName": "VELUM",
                       "FileDescription": DESCRIPTION},
        product_version=version, file_version=version, file_date=(0, 0),
        is_exe=True, result_filename=str(exe), logger=postprocessing_logger,
    )


def pe_machine(path):
    with Path(path).open("rb") as stream:
        stream.seek(0x3C)
        offset = struct.unpack("<I", stream.read(4))[0]
        stream.seek(offset)
        if stream.read(4) != b"PE\0\0":
            raise ValueError(f"Not a PE executable: {path}")
        return struct.unpack("<H", stream.read(2))[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if sys.platform != "win32" or platform.machine().lower() != "arm64" or pe_machine(sys.executable) != 0xAA64:
        raise SystemExit("Build requires native Windows ARM64 Python.")
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    parts = version.split(".")
    if len(parts) > 4 or not all(p.isdecimal() and int(p) <= 65535 for p in parts):
        raise SystemExit("Project version needs explicit Windows numeric normalization.")
    numeric_version = ".".join(parts + ["0"] * (4 - len(parts)))
    vswhere = Path(os.environ["ProgramFiles(x86)"]) / "Microsoft Visual Studio/Installer/vswhere.exe"
    vsroot = subprocess.check_output([str(vswhere), "-latest", "-products", "*", "-requires",
                                     "Microsoft.VisualStudio.Component.VC.Tools.ARM64", "-property", "installationPath"], text=True).strip()
    if not vsroot:
        raise SystemExit("Install Visual Studio Build Tools with MSVC ARM64 tools and a Windows SDK.")
    compilers = sorted((Path(vsroot) / "VC/Tools/MSVC").glob("*/bin/Hostarm64/arm64"))
    if not compilers:
        raise SystemExit("Native Hostarm64/arm64 compiler not found.")
    env = os.environ.copy()
    env["PATH"] = str(compilers[-1]) + os.pathsep + env["PATH"]
    env["PYTHONPATH"] = str(ROOT / "src")
    env["PYTHONUTF8"] = "1"
    # MSVC /Ox exhausts memory on PyMuPDF's large generated Python wrapper.
    # Keep the release CRT and prebuilt, optimized Qt/MuPDF libraries; only
    # disable optional optimization of Nuitka-generated wrapper code.
    env["CCFLAGS"] = (env.get("CCFLAGS", "") + " /Od").strip()
    config = configparser.ConfigParser(interpolation=None)
    config.read(Path(PySide6.__file__).parent / "scripts/deploy_lib/default.spec", encoding="utf-8")
    generated = ROOT / "deployment/.generated"
    generated.mkdir(exist_ok=True)
    (ROOT / "build").mkdir(exist_ok=True)
    (ROOT / "dist").mkdir(exist_ok=True)
    for key, value in {
        "title": "VELUM-arm64", "project_dir": ROOT.as_posix(),
        "input_file": (ROOT / "deployment/VELUM.py").as_posix(),
        "exec_directory": (ROOT / "dist").as_posix(), "project_file": "",
        "icon": (ROOT / "assets/velum.ico").as_posix(),
    }.items():
        config["app"][key] = value
    config["python"]["packages"] = "Nuitka==4.2.2"
    config["qt"]["modules"] = "Core,Gui,Widgets,PrintSupport"
    config["qt"]["plugins"] = "platforms,imageformats,iconengines,styles"
    config["nuitka"]["mode"] = "standalone"
    config["nuitka"]["extra_args"] = shlex.join([
        "--windows-console-mode=disable", "--msvc=latest", "--jobs=2", "--lto=no",
        "--assume-yes-for-downloads", "--noinclude-qt-translations",
        "--output-filename=VELUM.exe", "--company-name=Concordant Atelier",
        "--product-name=VELUM", f"--file-description={DESCRIPTION}",
        f"--file-version={numeric_version}", f"--product-version={numeric_version}",
        "--include-package=pymupdf",
        f"--include-data-files={(ROOT / 'assets/velum.ico').as_posix()}=velum/assets/velum.ico",
        f"--report={(ROOT / 'build/compilation-report.xml').as_posix()}",
    ])
    spec = generated / "pysidedeploy.spec"
    with spec.open("w", encoding="utf-8") as stream:
        config.write(stream)
    output = ROOT / "dist/VELUM-arm64.dist"
    if output.exists() and not args.dry_run:
        # Only this fixed, generated directory can be removed. Never clean the venv or source.
        if output.resolve().parent != (ROOT / "dist").resolve() or output.is_symlink():
            raise RuntimeError("Unsafe build output path")
        shutil.rmtree(output)
    command = [str(Path(sys.executable).parent / "pyside6-deploy.exe"), "-c", str(spec),
               "--no-install", "--nuitka-version", "4.2.2", "--keep-deployment-files", "-f"]
    if args.dry_run:
        command.append("--dry-run")
    subprocess.run(command, cwd=ROOT, env=env, check=True)
    if not args.dry_run:
        exe = output / "VELUM.exe"
        apply_metadata(exe, numeric_version)
        if pe_machine(exe) != 0xAA64:
            raise RuntimeError("Release executable is not ARM64")
        print(f"Verified ARM64 standalone: {exe}")


if __name__ == "__main__":
    main()
