"""Architecture-qualified Windows standalone build using Qt's deployment wrapper."""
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
MACHINES = {"arm64": 0xAA64, "x64": 0x8664}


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
    parser.add_argument("--arch", choices=MACHINES)
    args = parser.parse_args()
    if sys.platform != "win32":
        raise SystemExit("Build requires Windows Python.")
    detected = next((arch for arch, machine in MACHINES.items() if pe_machine(sys.executable) == machine), None)
    arch = args.arch or detected
    if arch is None or detected != arch:
        raise SystemExit("The Python executable architecture must match --arch.")
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    parts = version.split(".")
    if len(parts) > 4 or not all(p.isdecimal() and int(p) <= 65535 for p in parts):
        raise SystemExit("Project version needs explicit Windows numeric normalization.")
    numeric_version = ".".join(parts + ["0"] * (4 - len(parts)))
    vswhere = Path(os.environ["ProgramFiles(x86)"]) / "Microsoft Visual Studio/Installer/vswhere.exe"
    component = "ARM64" if arch == "arm64" else "x86.x64"
    vsroot = subprocess.check_output([str(vswhere), "-latest", "-products", "*", "-requires",
                                     f"Microsoft.VisualStudio.Component.VC.Tools.{component}", "-property", "installationPath"], text=True).strip()
    if not vsroot:
        raise SystemExit(f"Install Visual Studio Build Tools with MSVC {arch} tools and a Windows SDK.")
    compilers = sorted((Path(vsroot) / "VC/Tools/MSVC").glob(f"*/bin/Hostarm64/{arch}"))
    if not compilers:
        compilers = sorted((Path(vsroot) / "VC/Tools/MSVC").glob(f"*/bin/Hostx64/{arch}"))
    if not compilers:
        raise SystemExit(f"MSVC compiler targeting {arch} was not found.")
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
    generated = ROOT / "deployment/.generated" / arch
    generated.mkdir(parents=True, exist_ok=True)
    # Qt deploy builds beside its entrypoint; isolate both intermediate trees.
    entrypoint = generated / "VELUM.py"
    shutil.copy2(ROOT / "deployment/VELUM.py", entrypoint)
    (ROOT / "build").mkdir(exist_ok=True)
    (ROOT / "dist").mkdir(exist_ok=True)
    for key, value in {
        "title": f"VELUM-{arch}", "project_dir": ROOT.as_posix(),
        "input_file": entrypoint.as_posix(),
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
        f"--report={(ROOT / f'build/compilation-report-{arch}.xml').as_posix()}",
    ])
    spec = generated / "pysidedeploy.spec"
    with spec.open("w", encoding="utf-8") as stream:
        config.write(stream)
    output = ROOT / f"dist/VELUM-{arch}.dist"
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
        if pe_machine(exe) != MACHINES[arch]:
            raise RuntimeError(f"Release executable does not match {arch}")
        print(f"Verified {arch} standalone: {exe}")


if __name__ == "__main__":
    main()
