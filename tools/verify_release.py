"""Synthetic source checks and real Windows executable launch/close checks.

No personal PDFs are used. Temporary fixtures are removed after the checks.
"""
import argparse
import base64
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import pymupdf
from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QAction, QImage
from PySide6.QtWidgets import QApplication, QMessageBox

from velum.app import VelumWindow, create_processed_document, session_state_data
from velum.windows import configure_application
from velum.richtext import normalized_html
from build_windows import MACHINES, pe_machine

ROOT = Path(__file__).resolve().parents[1]


def fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fixtures(folder):
    pdf = folder / "synthetic source.pdf"
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((50, 50), "VELUM_RELEASE_SECRET")
    widget = pymupdf.Widget()
    widget.field_name = "Synthetic Name"
    widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
    widget.rect = pymupdf.Rect(50, 80, 250, 110)
    widget.field_value = "Original"
    page.add_widget(widget)
    document.new_page().set_rotation(90)
    document.save(pdf)
    document.close()
    image = QImage(120, 40, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    # A synthetic image, not anybody's actual signature.
    for x in range(10, 110):
        image.setPixelColor(x, 20 + (x % 5), Qt.GlobalColor.black)
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer, "PNG")
    state = {
        "form_values": {"Synthetic Name": "Release Test"},
        "added_text": {"0": [{"rect": [50, 140, 270, 195], "text": "First line\nSecond line", "font_family": "Arial", "font_size": 12}]},
        "choice_marks": {"0": [{"rect": [50, 210, 80, 240], "style": "check", "size": 12}]},
        "signatures": {"0": [{"rect": [50, 260, 230, 320], "image": base64.b64encode(bytes(buffer.data())).decode("ascii")}]},
        "selections": {"0": [[45, 32, 270, 57]]},
        "markups": {"0": [{"rect": [300, 200, 380, 225], "style": "highlight"},
                            {"rect": [300, 250, 380, 265], "style": "strikeout"}]},
    }
    entry = state["added_text"]["0"][0]
    entry["html"] = normalized_html(entry["text"], entry["font_family"], entry["font_size"],
                                    '<p><b>First line</b></p><p><i>Second line</i></p>')
    payload = {"format": "VELUM", "version": 2, "source": {"path": str(pdf), "filename": pdf.name, "sha256": fingerprint(pdf)}, "page": 1, "state": state}
    session = folder / "synthetic session.velum"
    session.write_text(json.dumps(payload), encoding="utf-8")
    return pdf, session, payload


def source_checks(app, folder, pdf, session, payload):
    before = fingerprint(pdf)
    window = VelumWindow()
    window.load_pdf_path(pdf)
    assert window.document.page_count == 2
    assert not app.windowIcon().isNull()
    window.load_session_path(session)
    assert window.tabs.count() == 2
    session_context = window.context
    window.tabs.setCurrentIndex(0)
    assert window.source_path == pdf and not window.selections and not window.dirty
    window.tabs.setCurrentIndex(1)
    assert window.context is session_context
    assert window.session_path == session
    assert session_state_data(window.edit_state()) == payload["state"]
    assert window.history_index == 0 and len(window.history) == 1
    assert not window.dirty
    assert window.is_source_path(pdf)
    actions = [action.text().replace("&", "") for action in window.findChildren(QAction)]
    assert "Save PDF" in actions and "Print" in actions
    baseline = window.edit_state()
    window.selections[0].append(pymupdf.Rect(300, 300, 340, 340))
    window.update_dirty()
    assert window.dirty and window.undo_action.isEnabled()
    window.step_history(-1)
    assert window.edit_state() == baseline and not window.dirty
    window.step_history(1)
    assert window.dirty
    window.step_history(-1)
    errors = []
    original_critical = QMessageBox.critical
    try:
        QMessageBox.critical = lambda *args: errors.append(str(args[2]))
        bad = json.loads(json.dumps(payload))
        bad["source"]["sha256"] = "0" * 64
        wrong = folder / "wrong-source.velum"
        wrong.write_text(json.dumps(bad), encoding="utf-8")
        window.load_session_path(wrong)
        assert errors and "SHA-256" in errors[-1]
        assert window.edit_state() == baseline and window.session_path == session
        wrong.write_text("{malformed", encoding="utf-8")
        window.load_session_path(wrong)
        assert len(errors) == 2 and window.edit_state() == baseline
    finally:
        QMessageBox.critical = original_critical
    processed = create_processed_document(pdf, window.selections, window.form_values, window.added_text,
                                          window.choice_marks, window.signatures, markups=window.markups)
    output = folder / "synthetic_edited.pdf"
    processed.save(output, garbage=4, deflate=True)
    processed.close()
    with pymupdf.open(output) as saved:
        assert saved.page_count == 2
        assert "VELUM_RELEASE_SECRET" not in saved[0].get_text()
        assert "Release Test" in saved[0].get_text()
        assert saved[0].get_images()
        assert saved[0].get_pixmap().width > 0
    assert fingerprint(pdf) == before
    window.close()
    app.processEvents()
    return "Passed: independent PDF/session tabs, icon, Save/Print actions, history/dirty restore, malformed/hash-mismatch rejection, processed save/render, secret text removal, unchanged source SHA-256."


def launch_check(command, argument, folder, sanitized=True):
    arguments = list(argument) if isinstance(argument, (tuple, list)) else ([argument] if argument else [])
    expected_name = arguments[-1].name if arguments else None
    environment = os.environ.copy()
    if sanitized:
        for key in list(environment):
            if key.upper().startswith(("PYTHON", "QT_", "QML", "VIRTUAL_ENV")):
                environment.pop(key)
        environment["PATH"] = os.environ["SystemRoot"] + "\\System32;" + os.environ["SystemRoot"]
    user32 = ctypes.windll.user32
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    process = subprocess.Popen([*command, *map(str, arguments)], cwd=folder, env=environment)
    # The Windows venv redirector creates a child Python process owning the window.
    allowed_pids = {process.pid}
    matched = []
    try:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f"Application exited before its window loaded: {process.returncode}")
            windows = []
            if not sanitized and len(allowed_pids) == 1:
                shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
                child_ids = subprocess.check_output([str(shell), "-NoProfile", "-Command",
                    f"Get-CimInstance Win32_Process -Filter 'ParentProcessId = {process.pid}' | Select-Object -ExpandProperty ProcessId"], text=True)
                allowed_pids.update(int(line) for line in child_ids.splitlines() if line.strip().isdigit())
            @callback_type
            def collect(handle, unused):
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
                if pid.value in allowed_pids and user32.IsWindowVisible(handle):
                    title = ctypes.create_unicode_buffer(1024)
                    user32.GetWindowTextW(handle, title, 1024)
                    windows.append((handle, title.value))
                return True
            user32.EnumWindows(collect, 0)
            matched = [(handle, title) for handle, title in windows if title.startswith("VELUM") and (expected_name is None or expected_name in title)]
            if matched:
                break
            time.sleep(0.25)
        if not matched:
            raise RuntimeError(f"Expected loaded VELUM window not found; visible windows: {windows}")
        time.sleep(3)
        assert process.poll() is None, "Application exited after initialization"
        user32.SendMessageW.restype = ctypes.c_ssize_t
        user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        icon = user32.SendMessageW(matched[0][0], 0x007F, 1, 0)  # WM_GETICON / ICON_BIG
        assert icon, "VELUM window has no application icon"
        bundled_runtime = []
        if sanitized:
            shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            paths = subprocess.check_output([str(shell), "-NoProfile", "-Command",
                f"(Get-Process -Id {process.pid}).Modules | Select-Object -ExpandProperty FileName"], text=True)
            modules = [Path(line.strip()) for line in paths.splitlines() if line.strip()]
            assert not any(".venv" in path.parts for path in modules), "Executable loaded a DLL from the development venv"
            executable_directory = Path(command[0]).resolve().parent
            for name in ("python313.dll", "Qt6Core.dll", "Qt6PrintSupport.dll"):
                matching = [path for path in modules if path.name.lower() == name.lower()]
                assert matching and all(path.resolve().is_relative_to(executable_directory) for path in matching), f"Runtime dependency is not bundled: {name}"
                bundled_runtime.append(name)
        user32.PostMessageW(matched[0][0], 0x0010, 0, 0)  # Normal WM_CLOSE, not termination.
        code = process.wait(timeout=20)
        assert code == 0, f"Unclean application exit: {code}"
        return {"title": matched[0][1], "exit_code": code, "window_icon": bool(icon),
                "sanitized_environment": sanitized, "bundled_runtime": bundled_runtime}
    finally:
        if process.poll() is None:
            # On a failed check, stop only this test's process tree (including
            # the venv redirector's child), so temporary fixtures are released.
            taskkill = Path(os.environ["SystemRoot"]) / "System32/taskkill.exe"
            subprocess.run([str(taskkill), "/PID", str(process.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            process.wait(timeout=10)


def shell_session_check(session, exe, folder):
    script = folder / "verify-shell.ps1"
    script.write_text(r'''
param([string]$Session, [string]$ExpectedExe)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$p = Start-Process -FilePath $Session -PassThru
try {
    $deadline = [DateTime]::UtcNow.AddSeconds(45)
    do {
        Start-Sleep -Milliseconds 200
        $p.Refresh()
        if ($p.HasExited) { throw 'Associated application exited before loading.' }
    } until ($p.MainWindowTitle.Contains([IO.Path]::GetFileName($Session)) -or [DateTime]::UtcNow -gt $deadline)
    if (!$p.MainWindowTitle.Contains([IO.Path]::GetFileName($Session))) { throw 'Session association did not load the expected session.' }
    if ($p.Path -ne $ExpectedExe) { throw 'Session association launched a different executable.' }
    $title = $p.MainWindowTitle
    if (!$p.CloseMainWindow()) { throw 'Could not close the associated application normally.' }
    if (!$p.WaitForExit(20000) -or $p.ExitCode -ne 0) { throw 'Associated application did not exit cleanly.' }
    @{shell_association='passed'; title=$title; exit_code=$p.ExitCode} | ConvertTo-Json
} finally {
    if (!$p.HasExited) { $p.Kill(); $p.WaitForExit() }
}
''', encoding="utf-8")
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    output = subprocess.check_output([str(shell), "-NoProfile", "-File", str(script), str(session), str(exe)], encoding="utf-8")
    return json.loads(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path)
    parser.add_argument("--arch", choices=MACHINES)
    parser.add_argument("--shell-session", action="store_true", help="Also test an installed .velum shell association")
    parser.add_argument("--report", type=Path, default=ROOT / "build/verification.json")
    args = parser.parse_args()
    app = QApplication([])
    configure_application(app)
    (ROOT / "build").mkdir(exist_ok=True)
    results = {}
    with tempfile.TemporaryDirectory(prefix="verify-", dir=ROOT / "build") as temporary:
        folder = Path(temporary)
        pdf, session, payload = fixtures(folder)
        results["source_checks"] = source_checks(app, folder, pdf, session, payload)
        results["source_launch"] = launch_check([sys.executable, "-m", "velum"], pdf, folder, sanitized=False)
        results["source_multiple_documents"] = launch_check([sys.executable, "-m", "velum"], [pdf, session], folder, sanitized=False)
        if args.exe:
            exe = args.exe.resolve()
            arch = args.arch or next((name for name, machine in MACHINES.items() if pe_machine(exe) == machine), None)
            assert arch is not None and pe_machine(exe) == MACHINES[arch], "Wrong executable architecture"
            results["architecture"] = arch
            results["packaged_launches"] = [launch_check([str(exe)], argument, folder)
                                           for argument in (None, pdf, session, [pdf, session])]
            if args.shell_session:
                results["session_shell_open"] = shell_session_check(session, exe, folder)
        results["source_unchanged"] = fingerprint(pdf) == payload["source"]["sha256"]
        assert results["source_unchanged"]
    args.report.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
