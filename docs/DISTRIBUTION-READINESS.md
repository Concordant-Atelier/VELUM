# VELUM distribution readiness

VELUM 0.4.0 is a local Windows beta. Artifacts are prepared locally, unsigned, and have not been published. This inventory records observed metadata and unresolved decisions; it is not legal clearance or a security certification.

## Verified local license metadata

| Component | Observed material | Included notice |
|---|---|---|
| CPython 3.13.9 | Official Python installation license, including third-party sections | `licenses/Python-LICENSE.txt` |
| PySide6 6.12.0, Essentials/Addons, Shiboken6 | Installed distributions supply `LicenseRef-Qt-Commercial.txt` | Respective `licenses/<distribution>/` directories |
| Qt runtime | Core, Gui, Widgets, PrintSupport, Network, Pdf, Svg and required platform/image/style plugins observed in payload | Supplied Qt/PySide notices above; module-specific obligations require review |
| PyMuPDF 1.28.2 / MuPDF | COPYING identifies GNU AGPL v3 or Artifex commercial terms | `licenses/PyMuPDF/COPYING`, official `licenses/AGPL-3.0.txt` |
| Nuitka runtime | Installed runtime license, license and NOTICE files | `licenses/Nuitka/` |
| Pillow and bundled imaging libraries | Installed license with dependency notices | `licenses/Pillow/LICENSE` |
| OpenSSL, libffi and Python native modules | Bundled via the qualified CPython/runtime dependency closure | Python supplied license; completeness and redistribution obligations need independent review |
| Microsoft C/C++ runtime DLLs | MSVC runtime redistributables supplied by the qualified build toolchain | Rights/required notices must be confirmed against the toolchain's redistribution terms |
| Inno Setup 6.7.3 | Build-time installer compiler; generated installer includes its setup/uninstall runtime | Installed `license.txt` copied as `licenses/Inno-Setup-LICENSE.txt`; no entitlement inferred |

The root `THIRD-PARTY-NOTICES.txt` enumerates the notice files actually copied from each installed distribution. Build-only tools are not installed as user Python environments. No dependency license has been rewritten to appear more permissive.

## Owner decisions before public distribution

- **Resolve PyMuPDF/MuPDF licensing:** choose and satisfy the applicable AGPL route or obtain an appropriate Artifex commercial agreement. Merely including COPYING/AGPL text is insufficient.
- Establish the applicable Qt/PySide/Shiboken entitlements and module/plugin redistribution terms. Commercial notice metadata does not prove the owner holds a commercial license.
- Establish VELUM's own distribution license and any corresponding-source, notices or other obligations resulting from the selected dependency licensing route.
- Decide the supported beta audience, signing policy and acceptance criteria. Current binaries are unsigned; no trusted publisher identity is claimed.

## Independent review still required

Review the complete bundled dependency closure, Qt modules/plugins, Microsoft runtime redistribution, Python/OpenSSL/libffi/imaging notices, and generated installer obligations. Verify any required source offers/delivery, attribution and commercial agreements before unrestricted public or commercial sharing. This commission does not make those legal determinations.

## Technical release limits

Automated synthetic checks cover source hashes, permissions, sessions, normal redaction and restricted raster printing, including Qt print-to-PDF image extraction. Physical printer behavior, every possible PDF/widget appearance and every Windows machine are not certified. x64 smoke testing on ARM64 uses Windows emulation unless native x64 hardware is separately tested. Receiving machines need the chosen fonts when rebuilding editable-session text. Inspect final output before submitting important documents.
