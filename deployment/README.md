# VELUM Windows ARM64 release

The authoritative version is `pyproject.toml`. Packaging does not change the editor or its output-processing pipeline. `deployment/VELUM.py` calls the same `velum.app.main` used by source launches.

Version 0.2.0 adds independent PDF/session tabs, document-local Undo/Redo, tab-close protection and multiple startup paths. Password-protected PDFs retain their passwords only in the owning tab's memory. Pages/Edits follow the active tab; switching clears object selection and exits Output Preview. `.velum` remains a single-document format and never stores passwords.

## Prerequisites

- Native Windows ARM64 Python 3.13, with the project installed in `.venv`.
- Visual Studio 2022 Build Tools: C++ Build Tools workload, MSVC ARM64 tools, and Windows 11 SDK. The qualified toolchain is MSVC 14.44.35207 / SDK 10.0.26100.0.
- Inno Setup 6.7.3 (per-user installation supported). Its installer bootstrap runs under Windows compatibility support; the VELUM payload is native ARM64.

From the repository root in PowerShell:

```powershell
.\.venv\Scripts\python.exe -m pip install -r deployment\requirements-build.txt
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe tools\make_icon.py
.\.venv\Scripts\python.exe tools\build_windows.py --dry-run
.\.venv\Scripts\python.exe tools\build_windows.py
.\.venv\Scripts\python.exe tools\verify_release.py --exe dist\VELUM-arm64.dist\VELUM.exe
.\.venv\Scripts\python.exe tools\package_windows.py
.\tools\verify_installer.ps1 -Installer release\VELUM-0.2.0-Setup-windows-arm64.exe -Isolated
```

`build_windows.py` discovers MSVC using `vswhere -products *`, checks native Python architecture, generates an ignored machine-local Qt deployment spec, and invokes `pyside6-deploy` with Nuitka 4.2.2 in standalone mode. It uses two compiler jobs, `--lto=no`, and MSVC `/Od` through Nuitka's supported `CCFLAGS` override. Both LTO and `/Ox` optimization of PyMuPDF's generated wrapper exceeded 52 GB of committed memory on the qualified 16 GB machine. This retains the release CRT and the prebuilt optimized Qt/MuPDF libraries; it disables optional optimization of generated wrapper code. It checks the resulting PE machine field for ARM64 (`0xAA64`). Qt platform/image/icon/style plugins and Windows runtime DLLs are included by Nuitka's PySide6 plugin. There is no one-file extraction, console window, or runtime Python installation requirement.

The build replaces only its fixed generated standalone output. Packaging refuses to replace an existing versioned release directory: inspect/archive the previous output first. `--iscc` can select an alternate Inno compiler location. Build output, generated specifications, logs and releases are ignored by Git.

Qt's deployment configuration reader follows Python's locale encoding. The build sets `PYTHONUTF8=1` and writes final Unicode version resources with the pinned Nuitka resource writer, avoiding mangled punctuation in Windows Properties. Version values still come from `pyproject.toml`.

## Verification and safety

Run `python -m unittest discover -s tests -v` in the project venv before building. Tests cover independent tabs, close guards, history, dirty state, sidebars, processing and encrypted sources. `verify_release.py` uses temporary synthetic PDFs and sessions. It checks source loading, strict source hashes, malformed-session failure safety, history initialization, dirty-state restoration, processed save/render, known-secret text removal, and unchanged source bytes. For an executable it additionally launches the actual GUI normally, with a PDF, with an editable session and with multiple document arguments; checks the window title/icon and continued process health; and closes through `WM_CLOSE`. Executable tests remove Python/Qt development environment variables and put only Windows system directories on PATH. These are automated initialization checks, not a full mouse/print acceptance test or comprehensive residual-data security audit. Source Qt tests inspect tab count and exercise tab switching; external executable checks do not inspect individual tab widgets.

`verify_installer.ps1` refuses to disturb an existing VELUM install/association. Use `-Isolated` when VELUM is installed: it compiles the same payload/definition with a distinct test AppId, Start Menu group and session ProgID. It preserves the default `.velum` association, verifies the test registration/quoted session command and session-path launch, runs executable checks, uninstalls, and confirms synthetic user files survive. It removes only its own test sentinels afterward. Test the real default shell association with `--shell-session` after installing the verified production installer. Without `-Isolated`, the lifecycle check requires no existing install/association and also tests default shell opening.

For an installed build, add `--shell-session` to `verify_release.py --exe <installed-path>` to also open a synthetic `.velum` document through Windows' registered file association and verify the loaded session and clean exit.

The installer uses HKCU and per-user application storage. Its optional `.velum` association passes a quoted path into the existing strict session loader. No PDF association or Windows UserChoice is changed. There are no recursive uninstall-delete rules. Source PDFs are never installation inputs.

The supplied artwork is retained unchanged in `assets/velum_icon_source.png`; `make_icon.py` derives PNG/ICO files without a runtime Pillow requirement. Nuitka also includes Pillow if PyMuPDF imports its optional image helpers. Bundled third-party license notices remain applicable; this personal/internal release does not establish redistribution rights or trusted code-signing identity. Signing is not configured.

## References

- [Qt deployment wrapper](https://doc.qt.io/qtforpython-6/deployment/deployment-pyside6-deploy.html)
- [Nuitka manual](https://nuitka.net/user-documentation/user-manual.html)
- [Microsoft Build Tools components](https://learn.microsoft.com/en-us/visualstudio/install/workload-component-id-vs-build-tools?view=visualstudio)
- [Visual Studio on ARM](https://learn.microsoft.com/en-us/visualstudio/install/visual-studio-on-arm-devices?view=visualstudio)
- [Inno architecture restrictions](https://jrsoftware.org/ishelp/topic_setup_architecturesallowed.htm)
- [Inno 64-bit installation](https://jrsoftware.org/ishelp/topic_64bit.htm)

Source launch remains `.\.venv\Scripts\python.exe -m velum`. Standalone launch is a double-click on `VELUM.exe`; keep its runtime directory intact.
