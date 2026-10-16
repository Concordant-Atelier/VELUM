# VELUM Windows ARM64 and x64 beta releases

The authoritative version is `pyproject.toml`. Packaging does not change the editor or its output-processing pipeline. `deployment/VELUM.py` calls the same `velum.app.main` used by source launches.

Version 0.4.0 retains the precision/rich-text/tab/password workflow and adds memory-only flattened printing for modification-restricted PDFs that permit printing. `.velum` v2 stores rich formatting and markup; v1 still loads. Sessions never contain passwords, guides or grid preferences. Both release targets use the same frozen source commit.

## Prerequisites

- ARM64: native Windows ARM64 Python 3.13, with the project installed in `.venv`.
- x64: separate CPython 3.13 x64 and `.venv-x64`. Never replace or reuse the ARM64 environment. Use the same runtime/build package versions from `requirements-build.txt`; verify PE architecture before compiling. Python 3.13.9 is available from [the official release](https://www.python.org/downloads/release/python-3139/) for parity with the qualified ARM64 environment.
- Visual Studio 2022 Build Tools: C++ Build Tools workload, MSVC ARM64 tools, and Windows 11 SDK. The qualified toolchain is MSVC 14.44.35207 / SDK 10.0.26100.0.
- Inno Setup 6.7.3 (per-user installation supported). Its installer bootstrap runs under Windows compatibility support; the VELUM payload is native ARM64.

From the repository root in PowerShell:

```powershell
.\.venv\Scripts\python.exe -m pip install -r deployment\requirements-build.txt
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe tools\make_icon.py
.\.venv\Scripts\python.exe tools\build_windows.py --arch arm64 --dry-run
.\.venv\Scripts\python.exe tools\build_windows.py --arch arm64
.\.venv\Scripts\python.exe tools\audit_release.py dist\VELUM-arm64.dist --arch arm64
.\.venv\Scripts\python.exe tools\verify_release.py --exe dist\VELUM-arm64.dist\VELUM.exe --arch arm64
.\.venv\Scripts\python.exe tools\package_windows.py --arch arm64
.\tools\verify_installer.ps1 -Installer release\VELUM-0.4.0-Setup-windows-arm64.exe -Arch arm64 -Isolated

# After ARM64 verification, build the same frozen source with the x64 environment:
.\.venv-x64\Scripts\python.exe -m pip install -r deployment\requirements-build.txt
.\.venv-x64\Scripts\python.exe -m pip install -e .
.\.venv-x64\Scripts\python.exe tools\build_windows.py --arch x64
.\.venv-x64\Scripts\python.exe tools\audit_release.py dist\VELUM-x64.dist --arch x64
.\.venv-x64\Scripts\python.exe tools\verify_release.py --exe dist\VELUM-x64.dist\VELUM.exe --arch x64
.\.venv-x64\Scripts\python.exe tools\package_windows.py --arch x64
.\tools\verify_installer.ps1 -Installer release\VELUM-0.4.0-Setup-windows-x64.exe -Arch x64 -Isolated
```

`build_windows.py` reuses MSVC discovery through `vswhere -products *` and requires the Python executable PE architecture to match the target. It stages the existing entrypoint/spec under ignored `deployment/.generated/<arch>/`, keeping intermediate trees, compiler targets and `dist/VELUM-<arch>.dist` separate. It invokes `pyside6-deploy` with Nuitka 4.2.2 in standalone mode. Both architectures retain two compiler jobs, `--lto=no` and MSVC `/Od` through Nuitka's `CCFLAGS` override. LTO and `/Ox` previously exhausted compiler memory. The release CRT and prebuilt optimized Qt/MuPDF libraries stay unchanged. Final PE checks require ARM64 (`0xAA64`) or AMD64 (`0x8664`) as selected. The audit rejects runtime binaries from the other architecture. Qt plugins and Windows runtime DLLs are included by Nuitka's existing PySide6 plugin. No one-file extraction, console or Python installation is required.

The build replaces only its fixed generated standalone output for the selected architecture. Packaging refuses to replace an existing versioned release directory. `--iscc` can select an alternate Inno compiler. The shared installer definition uses `arm64` or `x64compatible` as documented by [Inno Setup](https://jrsoftware.org/ishelp/topic_setup_architecturesallowed.htm); x64-compatible Windows includes supported x64 emulation on Windows ARM64. Distinct filenames and checksum-manifest entries are retained for both targets. Build output, environments, specifications, logs and releases are ignored.

Qt's deployment configuration reader follows Python's locale encoding. The build sets `PYTHONUTF8=1` and writes final Unicode version resources with the pinned Nuitka resource writer, avoiding mangled punctuation in Windows Properties. Version values still come from `pyproject.toml`.

## Verification and safety

Run `python -m unittest discover -s tests -v` in the project venv before building. Tests cover independent tabs, close guards, history, dirty state, sidebars, processing and encrypted sources. `verify_release.py` uses temporary synthetic PDFs and sessions. It checks source loading, strict source hashes, malformed-session failure safety, history initialization, dirty-state restoration, processed save/render, known-secret text removal, and unchanged source bytes. For an executable it additionally launches the actual GUI normally, with a PDF, with an editable session and with multiple document arguments; checks the window title/icon and continued process health; and closes through `WM_CLOSE`. Executable tests remove Python/Qt development environment variables and put only Windows system directories on PATH. These are automated initialization checks, not a full mouse/print acceptance test or comprehensive residual-data security audit. Source Qt tests inspect tab count and exercise tab switching; external executable checks do not inspect individual tab widgets.

`verify_installer.ps1` refuses to disturb an existing VELUM install/association. Use `-Isolated` when VELUM is installed: it compiles the same payload/definition with a distinct test AppId, Start Menu group and session ProgID. It preserves the default `.velum` association, verifies the test registration/quoted session command and session-path launch, runs executable checks, uninstalls, and confirms synthetic user files survive. It removes only its own test sentinels afterward. Test the real default shell association with `--shell-session` after installing the verified production installer. Without `-Isolated`, the lifecycle check requires no existing install/association and also tests default shell opening.

For an installed build, add `--shell-session` to `verify_release.py --exe <installed-path>` to also open a synthetic `.velum` document through Windows' registered file association and verify the loaded session and clean exit.

The installer uses HKCU and per-user application storage. Its optional `.velum` association passes a quoted path into the existing strict session loader. No PDF association or Windows UserChoice is changed. There are no recursive uninstall-delete rules. Source PDFs are never installation inputs.

The supplied artwork remains unchanged. Packages contain `THIRD-PARTY-NOTICES.txt`, the installed distributions' supplied license/notice files for PySide6/Shiboken, PyMuPDF and other bundled components, and the official GNU AGPL v3 text referenced by PyMuPDF's COPYING. The currently qualified Qt notices refer to commercial terms; no license entitlement or public redistribution clearance is inferred. Review applicable agreements before sharing beta artifacts. Signing is not configured; builds remain unsigned.

Source acceptance includes synthetic rich formatting, lists/alignment, v1 migration/v2 round-trip, page markup, redaction ordering, all four rotations, ruler/scroll alignment, exact geometry/nudges, guides/grid exclusion, snap priority/cache and Quick Text. Run the suite with `QT_QPA_PLATFORM=windows` for installed-font/native-DPI verification; headless offscreen checks supplement it. `verify_form_geometry.py <pdf> --report <path>` can inspect an authorized real form read-only and verify vector snap targets and unchanged source SHA-256. Do not bundle that PDF or its screenshots.

## Restricted-print verification

Version 0.4.0 distinguishes actual modification, print and high-quality-print permissions after authentication, including owner-only protection without an opening password. Restricted editing/Output Preview use a memory-only raster compositor; Save PDF remains prohibited, while .velum sidecars remain available. Only final opaque page pixels enter QPrinter, with redaction bytes replaced last. The source printing hotfix supports 300–600 DPI with high-quality permission and caps ordinary printing at 150 DPI. Source media/orientation requests are best effort, with tolerant Letter/A4 matching; rejected sizes and hardware margins fall back to centered proportional fitting on the actual printable area. No modified source PDF or temporary raster is used. Existing release binaries require rebuilding to include this source hotfix.

`tests/test_restricted_printing.py` verifies pixel burn-in across all rotations, actual Qt print-to-PDF image extraction, page sizes/orientation, quality limits, source non-overwrite, restricted session reconstruction and tab/history isolation. `tests/test_printing_fallback.py` adds rejected/rounded media reports, Letter portrait/landscape, A4/custom raster output, printable margins, proportional fitting and corner-preservation checks. Physical printer/driver acceptance is separate. See `docs/DISTRIBUTION-READINESS.md` for observed notices and unresolved public-distribution licensing decisions.

## Verified 0.4.0 beta release

Frozen application source: `ebea7b0`. All 36 source tests passed on ARM64 and x64 using native Windows Qt. One final build succeeded for each architecture with LTO disabled, two compiler jobs and `/Od`; each compiled 112 C files with 109 cache hits and three misses.

- ARM64: all 69 bundled PE binaries are ARM64; x64: all 71 are AMD64. Icon, GUI subsystem, required plugins and version 0.4.0.0 passed audit.
- Both standalone builds passed sanitized PDF/session/multiple-document launches. Both portable executables and the installed ARM64 executable also opened a complete synthetic modification-restricted session with all edit types, without development-runtime dependencies.
- Both isolated installer lifecycles passed installation, launch, session registration, uninstall and synthetic user-file preservation. The normal installation and default association were preserved during testing.
- The normal ARM64 installation is 0.4.0. Installed bytes, desktop/Start Menu launches and real `.velum` shell opening passed verification. The x64 test install was removed.
- Read-only real-form geometry checks and an authenticated real restricted-PDF temporary print-to-PDF check passed. Redaction pixels and image-only output were inspected programmatically; source hashes stayed unchanged and temporary output was removed. No password is recorded.

Both ZIPs passed CRC/content checks; final hashes are in `release/SHA256SUMS.txt`. `release/BUILD-REPORT.md` records executed checks and limits. Physical printing and native x64 hardware testing were not performed. Artifacts remain local and unsigned; public redistribution licensing is unresolved as described in `docs/DISTRIBUTION-READINESS.md`.

## Previous 0.3.0 beta qualification

Application source was frozen at `ca35ef6` before either architecture build. Both use CPython 3.13.9, PySide6 6.12.0, PyMuPDF 1.28.2 and Nuitka 4.2.2. The native Windows Qt suite passed 31 tests in each environment. One final full build succeeded per architecture with the existing low-memory settings.

| Target | Native payload audit | Runtime verification | Installer lifecycle |
|---|---|---|---|
| ARM64 | 69 PE binaries, all `0xAA64` | Sanitized launches passed | Isolated install/launch/uninstall passed |
| x64 | 71 PE binaries, all `0x8664` | Sanitized launches passed under Windows x64 emulation on ARM64 | Isolated install/launch/uninstall passed |

The separate x64 Python was installed from the official [CPython 3.13.9 release](https://www.python.org/downloads/release/python-3139/), preserving ARM64 Python and the original venv. The downloaded installer had a valid Python Software Foundation signature and matched the published MD5. On this ARM64 host, `platform.machine()` also reports ARM64 inside x64 Python; the scripts therefore qualify the interpreter and native dependencies by their actual PE headers.

The normal local installation at that release was ARM64 0.3.0. Start Menu, the existing desktop shortcut and default `.velum` shell opening were verified against that installed executable. The x64 test install was removed without altering the production association. Synthetic user files survived both isolated uninstalls. No ordinary PDF association was registered.

Final artifacts, SHA-256 values and verification details are recorded under ignored `release/` in `SHA256SUMS.txt` and `BUILD-REPORT.md`. They are unsigned beta artifacts; third-party notices do not establish public redistribution clearance. Physical printing, a complete manual feature pass and testing on native x64 hardware remain outside the checks performed here.

## References

- [Qt deployment wrapper](https://doc.qt.io/qtforpython-6/deployment/deployment-pyside6-deploy.html)
- [Nuitka manual](https://nuitka.net/user-documentation/user-manual.html)
- [Microsoft Build Tools components](https://learn.microsoft.com/en-us/visualstudio/install/workload-component-id-vs-build-tools?view=visualstudio)
- [Visual Studio on ARM](https://learn.microsoft.com/en-us/visualstudio/install/visual-studio-on-arm-devices?view=visualstudio)
- [Inno architecture restrictions](https://jrsoftware.org/ishelp/topic_setup_architecturesallowed.htm)
- [Inno 64-bit installation](https://jrsoftware.org/ishelp/topic_64bit.htm)

Source launch remains `.\.venv\Scripts\python.exe -m velum`. Standalone launch is a double-click on `VELUM.exe`; keep its runtime directory intact.
