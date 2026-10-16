# VELUM

VELUM — The Veiled Page — Redaction, Proof & Print. Version 0.2.0 is a personal, offline Windows ARM64 PDF utility.

Open PDFs or editable `.velum` sessions in separate tabs. Each tab keeps its own page, zoom, edits, Undo/Redo, saved baseline and in-memory PDF password. Use **Ctrl+Tab** / **Ctrl+Shift+Tab** to switch and **Ctrl+W** to close a tab. Closing a dirty tab prompts Save / Discard / Cancel; closing the window protects every dirty document.

The existing tools fill native forms, add multiline text, place handwritten-signature images, mark choices and apply actual redactions. Select / Edit supports selection, movement, resizing where available, deletion, copy/paste and duplication. Pages and Edits sidebars follow the active tab. Switching tabs clears object selection and exits Output Preview.

**Save PDF** creates finished output for the active tab. **Save VELUM Session** preserves that document's editable work; a `.velum` file remains a single-document session. Session loading verifies the source PDF's SHA-256. Keep the source PDF available. Source PDFs cannot be overwritten through Save PDF.

Encrypted PDFs prompt for a masked password. Passwords stay in memory for their tab and are never stored in `.velum` files. Reopening an encrypted session prompts again. Processing and printing respect the PDF permissions; saved encrypted output retains encryption.

Use **Preview Output** to inspect the processed result. **Print** uses the same processed document, with redactions applied last.

## Run

Installed: Start Menu → **VELUM**. Portable: extract the whole folder and double-click **VELUM.exe**. Keep the runtime files together; Python is not required.

Source, from the repository root:

```powershell
.\.venv\Scripts\python.exe -m velum
```

PDF and `.velum` paths may also be supplied as startup arguments; each opens in its own tab. Tabs are not restored across launches.

## Checks and releases

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe tools\verify_release.py
```

Checks use temporary synthetic PDFs. See [deployment/README.md](deployment/README.md) for the existing native ARM64 build, portable ZIP and per-user installer workflow. Release binaries and generated output remain untracked. The release is unsigned.
