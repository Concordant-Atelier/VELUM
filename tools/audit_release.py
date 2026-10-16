"""Inspect standalone PE metadata, resources, architecture and packaged content."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import struct
import tomllib

import pefile

from build_windows import DESCRIPTION, ROOT, MACHINES, pe_machine


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--arch", choices=MACHINES)
    args = parser.parse_args()
    folder = args.directory.resolve()
    arch = args.arch or next((name for name, machine in MACHINES.items() if pe_machine(folder / "VELUM.exe") == machine), None)
    if arch is None:
        raise RuntimeError("Unknown executable architecture")
    files = [path for path in folder.rglob("*") if path.is_file()]
    machines = Counter()
    for path in files:
        assert path.suffix.lower() not in (".pdf", ".velum", ".py", ".pyc", ".pdb", ".obj"), path
        assert not {".venv", ".venv-x64", ".git", "__pycache__"}.intersection(path.relative_to(folder).parts), path
        if path.suffix.lower() in (".exe", ".dll", ".pyd"):
            with pefile.PE(str(path), fast_load=True) as pe:
                machines[hex(pe.FILE_HEADER.Machine)] += 1
                # ARM64EC/ARM64X system runtime DLLs are compatible with native ARM64.
                allowed = (0xAA64, 0xA641, 0xA64E) if arch == "arm64" else (0x8664,)
                assert pe.FILE_HEADER.Machine in allowed, (path, hex(pe.FILE_HEADER.Machine))
    with pefile.PE(str(folder / "VELUM.exe")) as pe:
        assert pe.FILE_HEADER.Machine == MACHINES[arch]
        assert pe.OPTIONAL_HEADER.Subsystem == 2, "Executable must use the Windows GUI subsystem"
        resources = [entry.id for entry in pe.DIRECTORY_ENTRY_RESOURCE.entries]
        assert 3 in resources and 14 in resources and 16 in resources, "Missing icon/version resources"
        artwork = (ROOT / "assets/velum.ico").read_bytes()
        count = struct.unpack_from("<H", artwork, 4)[0]
        expected_icons = []
        for index in range(count):
            length, offset = struct.unpack_from("<II", artwork, 6 + index * 16 + 8)
            expected_icons.append(artwork[offset:offset + length])
        embedded_icons = []
        for resource in pe.DIRECTORY_ENTRY_RESOURCE.entries:
            if resource.id == 3:
                for entry in resource.directory.entries:
                    for language in entry.directory.entries:
                        data = language.data.struct
                        embedded_icons.append(pe.get_data(data.OffsetToData, data.Size))
        assert all(icon in embedded_icons for icon in expected_icons), "Executable icon does not match supplied artwork"
        strings = {}
        for groups in pe.FileInfo:
            for group in groups:
                for table in getattr(group, "StringTable", ()):
                    strings.update({key.decode(): value.decode() for key, value in table.entries.items()})
        assert strings["CompanyName"] == "Concordant Atelier"
        assert strings["ProductName"] == "VELUM"
        assert strings["FileDescription"] == DESCRIPTION
        assert strings["OriginalFilename"] == "VELUM.exe"
        version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
        numeric = ".".join(version.split(".") + ["0"] * (4 - len(version.split("."))))
        assert strings["FileVersion"] == numeric and strings["ProductVersion"] == numeric
    for name in ("qwindows.dll", "qjpeg.dll", "qico.dll", "Qt6PrintSupport.dll", "python313.dll", "_mupdf.pyd"):
        assert any(path.name.lower() == name.lower() for path in files), f"Missing runtime component: {name}"
    assert (folder / "velum/assets/velum.ico").read_bytes() == artwork
    result = {"architecture": arch, "files": len(files), "bytes": sum(path.stat().st_size for path in files),
              "pe_machines": dict(machines), "gui_subsystem": True, "metadata": strings,
              "icon_and_required_plugins": True, "no_source_or_personal_documents": True,
              "executable_sha256": hashlib.sha256((folder / "VELUM.exe").read_bytes()).hexdigest()}
    (ROOT / f"build/release-audit-{arch}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
