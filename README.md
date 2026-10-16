# VELUM

VELUM — The Veiled Page — Redaction, Proof & Print. Version 0.4.0 is an offline Windows PDF editing beta, with ARM64 and x64 release targets. It does not support every PDF.

Open PDFs or editable `.velum` sessions in separate tabs. Each tab keeps its own page, zoom, edits, Undo/Redo, saved baseline and in-memory PDF password. Use **Ctrl+Tab** / **Ctrl+Shift+Tab** to switch and **Ctrl+W** to close a tab. Closing a dirty tab prompts Save / Discard / Cancel; closing the window protects every dirty document.

The tools fill native forms and forms that only look fillable:

- **Add Text:** draw a box, then format selected text with fonts, point sizes, bold/italic/underline, bullets/numbering, indentation and left/center/right alignment. Enter creates another line or paragraph. Expand Box can enlarge an area; VELUM never silently shrinks fonts or clips a rejected resize.
- **Quick Text:** click a starting point, type in the same compact rich-text dialog and accept. The text box sizes to its content without shrinking the font.
- **Highlight / Strikeout:** draw a region on original page content. Highlights use translucent yellow; strikeouts draw a line through the visible region's center. These are visual markup, not redaction.
- **Insert Signature / Mark Choice:** place a handwritten image or X/check/dot/square. Native Fill Form remains available for real PDF widgets.
- **Select Redaction:** draw areas for actual PDF redaction. Redactions remain the final content-processing operation.

Select / Edit supports selection, Shift multi-selection, marquee selection, movement, resizing where available, deletion, copy/paste and duplication. Arrow keys move 1 PDF point, Shift+Arrow 5 points, and Ctrl+Arrow 0.25 point while the canvas has focus. Pages and Edits follow the active tab. Switching tabs clears selection and exits Output Preview.

## Precision form filling

Rulers start at the visible page's top-left, including rotated pages. Millimetres are the default; choose mm, cm, in or pt on the **Precision** toolbar. Its X/Y/W/H controls position or resize one selected item. For groups, X/Y move all selected objects together; W/H are disabled. Text fit and signature aspect ratio are preserved.

Drag from the top ruler to create a horizontal guide, or from the left ruler for a vertical guide. Drag a guide in blank page space to move it; drag it off the page or right-click it to remove it. **Clear Page Guides** removes that page's guides. Guides remain local to the open document/page and are not stored in sessions.

**Show Grid** and **Snap to Grid** are separate. The grid starts off. **Smart Snap** uses a six-pixel tolerance with guide → source vector form line → page edge → other object edge/center → grid priority. Temporary alignment indicators show matches. Raster scans have no invented vector geometry; guides and grid still work. Snapping applies to mouse placement/movement/resizing, while keyboard nudges remain exact. Units and grid/snap preferences are remembered.

Rulers, grid, guides, selection outlines and handles never appear in PDF output. Font sizes and geometry use PDF points internally regardless of zoom.

**Save PDF** creates finished output for the active tab. **Save VELUM Session** preserves editable work in a single-document v2 `.velum` file, including rich text and page markup. Version 1 sessions still open and migrate. Older VELUM releases cannot read v2. Session loading verifies the source PDF's SHA-256. Keep the source PDF available. Save/Print output cannot overwrite any open source PDF.

Text uses a restricted Qt rich-text representation and a transparent 300-DPI image for matching canvas/PDF/print output. Installed font availability affects appearance. External clipboard paste into the text editor accepts plain text; VELUM's own rich-text/object copy preserves formatting. External resources, images, scripts, links and tables are not supported inside text.

Encrypted PDFs prompt for a masked password. Passwords stay in memory for their tab and are never stored in `.velum` files. Reopening an encrypted session prompts again. Processing and printing respect the PDF permissions; saved encrypted output retains encryption.

Use **Preview Output** to inspect the processed result. For editable PDFs, **Print** uses the same processed document, with redactions applied last. Always visually inspect final output before sending important documents.

## Restricted PDFs

VELUM checks the actual permissions after authentication, including PDFs that open without a password but restrict modification. If printing is allowed while modification is restricted, you can keep VELUM edits in a `.velum` session and inspect them in Output Preview. **Save PDF** explains the restriction and does not write a modified PDF.

**Print Flattened Copy** renders one source page at a time in memory, composites the pending edits and replaces redacted pixels last. Only the final opaque raster goes to the printer, including a PDF print destination. No modified source PDF or temporary raster file is created. High-quality permission permits 300–600 DPI according to printer resolution; ordinary printing is conservatively capped at 150 DPI. Printing-prohibited PDFs cannot use this path. Owner authentication follows the permissions actually exposed by PyMuPDF.

Source paper size and visible orientation are requested using tolerant Letter/A4 matching. If the driver rejects the source media, VELUM retains the selected paper and fits the final raster proportionally into its actual printable area, centered without cropping. Hardware margins therefore may reduce physical output size. Restricted native form appearances use basic Qt text/checkbox rendering; unusual fonts or complex widget appearances may differ. Unrestricted form processing is unchanged. Review print settings and final output.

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

Checks use temporary synthetic PDFs. See [deployment/README.md](deployment/README.md) for architecture-separated builds, portable ZIPs and per-user installers. x64 is tested under Windows x64 emulation on the ARM64 development host; final build outcomes are recorded in the generated build report. Release binaries remain untracked and unsigned. Packages include third-party notice material; copying notices does not establish public redistribution clearance.
