import sys
import base64
import hashlib
import json
import os
import tempfile
from dataclasses import dataclass, field
from math import ceil, isfinite
from pathlib import Path

import pymupdf
from .richtext import PlainPasteTextEdit, RichControls, normalized_html, text_document
from .precision import PrecisionTools
from .printing import RasterOutputPreview, can_modify, print_dpi, render_flattened_page, source_page_size
from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAbstractTextDocumentLayout, QColor, QImage, QPainter, QPainterPath, QPalette, QPen,
    QIcon, QKeySequence, QPixmap,
)
from PySide6.QtPrintSupport import QAbstractPrintDialog, QPrintDialog, QPrinter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QDockWidget,
    QFileDialog,
    QFormLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabBar,
    QToolBar,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)


RESTRICTED_PDF_MESSAGE = (
    "This PDF restricts modification, so VELUM cannot save a modified PDF.\n\n"
    "If printing is permitted, use Print Flattened Copy to print your VELUM edits and "
    "redactions without changing the original. Save VELUM Session preserves editable work."
)


class TextFitError(ValueError):
    """Layout dimensions needed to fit text, expressed in unrotated PDF points."""

    def __init__(self, width, height, width_overflow):
        super().__init__("The text does not fit in the selected area at the chosen font size.")
        self.required_width = width
        self.required_height = height
        self.width_overflow = width_overflow


class PdfPasswordRequired(ValueError):
    """The PDF needs a password before its pages can be read."""


class PdfPasswordRejected(ValueError):
    """The supplied PDF password was not accepted."""


def open_authenticated_pdf(path, password=None):
    """Open a PDF and authenticate it without retaining credentials on disk."""
    document = pymupdf.open(str(path))
    try:
        if not document.is_pdf:
            raise ValueError("Choose a PDF document.")
        if document.needs_pass:
            if password is None:
                raise PdfPasswordRequired("This PDF requires a password.")
            if not document.authenticate(password):
                raise PdfPasswordRejected("The PDF password was not accepted.")
        if document.page_count < 1:
            raise ValueError("Choose a PDF with at least one page.")
        return document
    except Exception:
        document.close()
        raise


def render_text(text, family, font_size, rect, rotation, rich_html=None):
    """Validate the chosen point size, then cache a transparent 300-DPI PNG."""
    dpi = 300
    width_points, height_points = rect.width, rect.height
    if rotation % 180:
        width_points, height_points = height_points, width_points
    width = max(1, ceil(width_points * dpi / 72))
    height = max(1, ceil(height_points * dpi / 72))
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    if image.isNull():
        raise ValueError("The text rectangle is too large to render.")
    image.fill(Qt.GlobalColor.transparent)
    image.setDotsPerMeterX(round(dpi / 0.0254))
    image.setDotsPerMeterY(round(dpi / 0.0254))
    padding = 2  # Space for antialiasing at the raster edges, not a visible border.
    available_width = width - 2 * padding
    available_height = height - 2 * padding

    document = text_document(text, family, font_size, rich_html, image)
    document.setTextWidth(max(1, available_width))
    size = document.size()  # Includes separate blocks for explicit newlines.
    bounds = QRectF(0, 0, document.idealWidth(), size.height())
    block = document.begin()
    while block.isValid():
        layout = block.layout()
        for run in layout.glyphRuns():
            raw_font = run.rawFont()
            for glyph, position in zip(run.glyphIndexes(), run.positions()):
                ink = raw_font.boundingRect(glyph).translated(layout.position() + position)
                bounds = bounds.united(ink)
        block = block.next()
    if bounds.width() > available_width or bounds.height() > available_height:
        needed_width = (ceil(bounds.width()) + 2 * padding) * 72 / dpi
        needed_height = (ceil(bounds.height()) + 2 * padding) * 72 / dpi
        if rotation % 180:
            needed_width, needed_height = needed_height, needed_width
        raise TextFitError(needed_width, needed_height, bounds.width() > available_width)
    painter = QPainter(image)
    try:
        painter.setPen(QColor(0, 0, 0, 255))
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.translate(padding - bounds.left(), padding - bounds.top())
        context = QAbstractTextDocumentLayout.PaintContext()
        palette = QPalette()
        palette.setColor(QPalette.ColorGroup.All, QPalette.ColorRole.Text, QColor(0, 0, 0, 255))
        context.palette = palette
        document.documentLayout().draw(painter, context)
    finally:
        painter.end()
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise RuntimeError("The added text image could not be encoded.")
    return bytes(buffer.data())


class AddTextDialog(QDialog):
    def __init__(self, family, font_size, rect, rotation, page_bounds, parent=None, text="",
                 rich_html=None, quick_matrix=None):
        super().__init__(parent)
        self.pdf_rect = pymupdf.Rect(rect)
        self.page_rotation = rotation
        self.page_bounds = pymupdf.Rect(page_bounds)
        self.rendered_image = None
        self.rich_html = rich_html
        self.quick_matrix = quick_matrix
        self.setWindowTitle("Add Text")
        self.resize(900, 380)
        layout = QVBoxLayout(self)
        self.text_editor = PlainPasteTextEdit()
        editor_palette = self.text_editor.palette()
        editor_palette.setColor(QPalette.ColorGroup.All, QPalette.ColorRole.Base, QColor(255, 255, 255))
        editor_palette.setColor(QPalette.ColorGroup.All, QPalette.ColorRole.Text, QColor(0, 0, 0))
        self.text_editor.setPalette(editor_palette)
        document = text_document(text, family, font_size, rich_html)
        document.setParent(self.text_editor)
        self.text_editor.setDocument(document)
        self.formatting = RichControls(self.text_editor, family, font_size, self)
        self.font_family = self.formatting.family
        self.font_size = self.formatting.size
        layout.addWidget(self.formatting)
        layout.addWidget(self.text_editor)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.text_editor.setFocus()

    def update_editor_font(self):
        self.formatting.set_family(self.font_family.currentFont())
        self.formatting.set_size(self.font_size.value())

    def accept(self):
        text = self.text_editor.toPlainText()
        if not text.strip():
            QMessageBox.information(self, "Add Text", "Enter text, or Cancel. Use Delete to remove an existing item.")
            return
        family = self.font_family.currentFont().family()
        size = self.font_size.value()
        try:
            self.rich_html = normalized_html(text, family, size, self.text_editor.toHtml())
            if self.quick_matrix is not None:
                self.pdf_rect = quick_text_rectangle(
                    text, family, size, self.pdf_rect, self.page_bounds,
                    self.quick_matrix, self.rich_html,
                )
            self.rendered_image = render_text(
                text, family, size, self.pdf_rect, self.page_rotation, self.rich_html,
            )
        except TextFitError as error:
            warning = QMessageBox(self)
            warning.setIcon(QMessageBox.Icon.Warning)
            warning.setWindowTitle("Text does not fit")
            warning.setText(
                "The text does not fit in the selected area at the chosen font size. "
                "VELUM can enlarge the text box to fit it."
            )
            expand = warning.addButton("Expand Box", QMessageBox.ButtonRole.AcceptRole)
            edit = warning.addButton("Edit", QMessageBox.ButtonRole.ActionRole)
            cancel = warning.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
            warning.setDefaultButton(edit)
            warning.setEscapeButton(cancel)
            warning.exec()
            if warning.clickedButton() is cancel:
                self.reject()
                return
            if warning.clickedButton() is not expand:
                return
            try:
                rect, image = self.expand_text_box(text, family, size, error)
            except Exception as expansion_error:
                QMessageBox.warning(self, "Cannot expand text box", str(expansion_error))
                return
            self.pdf_rect = rect
            self.rendered_image = image
        except Exception as error:
            QMessageBox.warning(self, "Cannot place text", str(error))
            return  # Keep all entered text and controls open for correction.
        super().accept()

    def expand_text_box(self, text, family, size, error):
        original = self.pdf_rect
        candidate = pymupdf.Rect(original)
        bounds = self.page_bounds
        while True:
            width, height = candidate.width, candidate.height
            # Resolve horizontal glyph overflow first, then remeasure wrapping.
            # On rotated pages, layout axes map back to the opposite PDF axes.
            expand_width = error.width_overflow != bool(self.page_rotation % 180)
            if expand_width:
                width = max(width, error.required_width)
            else:
                height = max(height, error.required_height)
            if width > bounds.width or height > bounds.height:
                raise ValueError(
                    "The complete text cannot fit within the page at this width and font size. "
                    "Reduce the font size or text, or draw a different rectangle."
                )
            # Extend down/right first; use space above/left only at the boundary.
            left = max(bounds.x0, min(original.x0, bounds.x1 - width))
            top = max(bounds.y0, min(original.y0, bounds.y1 - height))
            enlarged = pymupdf.Rect(left, top, left + width, top + height)
            if enlarged == candidate:
                raise ValueError("The text cannot fit on the page. Edit the text or choose a smaller font size.")
            candidate = enlarged
            try:
                image = render_text(text, family, size, candidate, self.page_rotation, self.rich_html)
                return candidate, image
            except TextFitError as next_error:
                error = next_error


def quick_text_rectangle(text, family, size, available, bounds, matrix, rich_html=None):
    """Measure at output DPI; retain requested formatting and visible start position."""
    dpi = 300
    device = QImage(1, 1, QImage.Format.Format_ARGB32_Premultiplied)
    device.setDotsPerMeterX(round(dpi / 0.0254))
    device.setDotsPerMeterY(round(dpi / 0.0254))
    document = text_document(text, family, size, rich_html, device)
    document.setTextWidth(-1)
    visible, page = available * matrix, bounds * matrix
    width = min(max(6, (ceil(document.idealWidth()) + 6) * 72 / dpi), page.width)
    left = min(visible.x0, page.x1 - width)
    document.setTextWidth(max(1, ceil(width * dpi / 72) - 4))
    height = (ceil(document.size().height()) + 6) * 72 / dpi
    if height > page.height:
        raise ValueError("The text cannot fit on this page at the chosen font size.")
    top = max(page.y0, min(visible.y0, page.y1 - height))
    return pymupdf.Rect(left, top, left + width, top + max(6, height)) * ~matrix


def render_choice_mark(style, size, rect, rotation):
    """Paint a centered black mark at 300 DPI without relying on symbol fonts."""
    dpi = 300
    width_points, height_points = rect.width, rect.height
    if rotation % 180:
        width_points, height_points = height_points, width_points
    width = max(1, ceil(width_points * dpi / 72))
    height = max(1, ceil(height_points * dpi / 72))
    mark_size = size * dpi / 72
    if mark_size > min(width, height) - 4:
        raise ValueError(
            f"The mark does not fit in this rectangle at {size} pt. "
            "Reduce its size, or Cancel and draw a larger rectangle."
        )
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    if image.isNull():
        raise ValueError("The mark rectangle is too large to render.")
    image.fill(Qt.GlobalColor.transparent)
    image.setDotsPerMeterX(round(dpi / 0.0254))
    image.setDotsPerMeterY(round(dpi / 0.0254))
    target = QRectF((width - mark_size) / 2, (height - mark_size) / 2, mark_size, mark_size)
    painter = QPainter(image)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        black = QColor(0, 0, 0, 255)
        stroke = mark_size * 0.12
        painter.setPen(QPen(
            black, stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin
        ))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        # Inset stroke centers so the entire mark, including round caps, fits.
        inset = target.adjusted(stroke / 2, stroke / 2, -stroke / 2, -stroke / 2)
        if style == "x":
            painter.drawLine(inset.topLeft(), inset.bottomRight())
            painter.drawLine(inset.topRight(), inset.bottomLeft())
        elif style == "check":
            path = QPainterPath()
            path.moveTo(inset.left(), target.center().y())
            path.lineTo(target.left() + mark_size * 0.40, inset.bottom())
            path.lineTo(inset.topRight())
            painter.drawPath(path)
        elif style == "dot":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(black)
            painter.drawEllipse(target)
        elif style == "square":
            painter.fillRect(target, black)
        else:
            raise ValueError("Choose X, check mark, filled dot, or filled square.")
    finally:
        painter.end()
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise RuntimeError("The choice mark could not be encoded.")
    return bytes(buffer.data())


class MarkChoiceDialog(QDialog):
    def __init__(self, style, size, rect, rotation, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Mark Choice")
        self.pdf_rect = rect
        self.page_rotation = rotation
        self.rendered_image = None
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.mark_style = QComboBox()
        for label, value in (
            ("X", "x"), ("✓ Check mark", "check"), ("● Filled dot", "dot"), ("■ Filled square", "square"),
        ):
            self.mark_style.addItem(label, value)
        self.mark_style.setCurrentIndex(max(0, self.mark_style.findData(style)))
        form.addRow("Mark style", self.mark_style)
        self.mark_size = QSpinBox()
        self.mark_size.setRange(4, 72)
        self.mark_size.setSuffix(" pt")
        self.mark_size.setValue(size)
        form.addRow("Mark size", self.mark_size)
        layout.addLayout(form)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def accept(self):
        try:
            self.rendered_image = render_choice_mark(
                self.mark_style.currentData(), self.mark_size.value(),
                self.pdf_rect, self.page_rotation,
            )
        except Exception as error:
            QMessageBox.warning(self, "Cannot place mark", str(error))
            return
        super().accept()


def read_form_fields(document):
    fields = {}
    for page in document:
        for widget in page.widgets() or ():
            name = widget.field_name
            if name not in fields:
                fields[name] = {
                    "name": name,
                    "label": widget.field_label,
                    "page": page.number + 1,
                    "type": widget.field_type,
                    "type_name": widget.field_type_string,
                    "value": widget.field_value,
                    "flags": widget.field_flags,
                    "choices": widget.choice_values or [],
                    "max_length": widget.text_maxlen or 0,
                }
    return list(fields.values())


def apply_form_values(document, values):
    found = set()
    for page in document:
        changed = False
        for widget in page.widgets() or ():
            if widget.field_name not in values:
                continue
            value = values[widget.field_name]
            if widget.field_type == pymupdf.PDF_WIDGET_TYPE_CHECKBOX:
                widget.field_value = widget.on_state() if value else "Off"
            else:
                widget.field_value = value
            widget.update()
            found.add(widget.field_name)
            changed = True
        if changed:
            document.reload_page(page)
    if set(values) - found:
        raise ValueError("Form fields have changed in the source PDF. Reopen it and fill again.")


def create_processed_document(source_path, selections, form_values, added_text, choice_marks, signatures,
                              password=None, markups=None):
    """Return a fresh processed document; the caller must close it."""
    document = open_authenticated_pdf(source_path, password)
    try:
        if not can_modify(document):
            raise PermissionError("The supplied password does not permit editing this PDF.")
        apply_form_values(document, form_values)
        # Widget values and appearances must become page content before redaction.
        # Only the output/preview copy is flattened; the original remains fillable.
        if document.is_form_pdf:
            document.bake(annots=False, widgets=True)

        for page_index, entries in (markups or {}).items():
            page = document[page_index]
            for entry in entries:
                rect = entry["rect"]
                if entry["style"] == "highlight":
                    page.draw_rect(rect, color=None, fill=(1, 1, 0), fill_opacity=0.30, overlay=True)
                else:
                    visible = rect * page.rotation_matrix
                    first = pymupdf.Point(visible.x0, (visible.y0 + visible.y1) / 2) * page.derotation_matrix
                    last = pymupdf.Point(visible.x1, (visible.y0 + visible.y1) / 2) * page.derotation_matrix
                    page.draw_line(first, last, color=(0.15, 0.15, 0.15), width=0.8, overlay=True)

        for page_index, entries in added_text.items():
            page = document[page_index]
            for entry in entries:
                # Use the exact cached Qt rendering for preview, save and print.
                # Uniform image fitting avoids distortion from rounded raster dimensions.
                page.insert_image(
                    entry["rect"], stream=entry["image"], keep_proportion=True,
                    rotate=page.rotation, overlay=True,
                )

        for page_index, entries in choice_marks.items():
            page = document[page_index]
            for entry in entries:
                page.insert_image(
                    entry["rect"], stream=entry["image"], keep_proportion=True,
                    rotate=page.rotation, overlay=True,
                )

        for page_index, entries in signatures.items():
            page = document[page_index]
            for entry in entries:
                page.insert_image(
                    entry["rect"], stream=entry["image"], keep_proportion=True,
                    rotate=page.rotation, overlay=True,
                )

        # Redactions are always the final content operation, including over new edits.
        for page_index, rectangles in selections.items():
            if not rectangles:
                continue
            if not 0 <= page_index < document.page_count:
                raise ValueError("The source PDF has changed. Reopen it and select again.")
            page = document[page_index]
            for rect in rectangles:
                page.add_redact_annot(rect, fill=(0, 0, 0), cross_out=False)
            if not page.apply_redactions(
                images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
                graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED,
                text=pymupdf.PDF_REDACT_TEXT_REMOVE,
            ):
                raise RuntimeError(f"Redactions were not applied to page {page_index + 1}.")
        return document
    except Exception:
        document.close()
        raise


class FormDialog(QDialog):
    def __init__(self, fields, pending_values, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Fill Form")
        self.resize(650, 550)
        self.editors = {}
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Edit text, checkboxes and dropdowns. Changes stay pending until Save or Print."))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        contents = QWidget()
        form = QFormLayout(contents)
        for field in fields:
            name = field["name"]
            value = pending_values.get(name, field["value"])
            kind = field["type"]
            flags = field["flags"]
            if kind == pymupdf.PDF_WIDGET_TYPE_CHECKBOX:
                editor = QCheckBox()
                editor.setChecked(value not in (None, "", "Off", False, 0))
            elif kind == pymupdf.PDF_WIDGET_TYPE_TEXT:
                if flags & pymupdf.PDF_TX_FIELD_IS_MULTILINE:
                    editor = QPlainTextEdit(str(value or ""))
                    editor.setFixedHeight(80)
                else:
                    editor = QLineEdit(str(value or ""))
                    if field["max_length"] > 0:
                        editor.setMaxLength(field["max_length"])
            elif kind == pymupdf.PDF_WIDGET_TYPE_COMBOBOX:
                editor = QComboBox()
                editor.setEditable(bool(flags & pymupdf.PDF_CH_FIELD_IS_EDIT))
                for choice in field["choices"]:
                    if isinstance(choice, (list, tuple)) and len(choice) == 2:
                        export, label = choice
                    else:
                        export = label = choice
                    editor.addItem(str(label), str(export))
                current = str(value or "")
                index = editor.findData(current)
                if index < 0:
                    editor.insertItem(0, current, current)
                    index = 0
                editor.setCurrentIndex(index)
            else:
                editor = QLabel(f"{field['type_name']}: {value or ''} (not editable)")

            editable = (
                kind in (pymupdf.PDF_WIDGET_TYPE_TEXT, pymupdf.PDF_WIDGET_TYPE_CHECKBOX,
                         pymupdf.PDF_WIDGET_TYPE_COMBOBOX)
                and not flags & pymupdf.PDF_FIELD_IS_READ_ONLY
                and bool(name)
            )
            editor.setEnabled(editable)
            label = name or "Unnamed field"
            if field["label"] and field["label"] != name:
                label += f" — {field['label']}"
            label += f" (page {field['page']})"
            field_label = QLabel(label)
            field_label.setWordWrap(True)
            form.addRow(field_label, editor)
            if editable:
                self.editors[name] = editor
        scroll.setWidget(contents)
        layout.addWidget(scroll)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def values(self):
        values = {}
        for name, editor in self.editors.items():
            if isinstance(editor, QCheckBox):
                values[name] = editor.isChecked()
            elif isinstance(editor, QPlainTextEdit):
                values[name] = editor.toPlainText()
            elif isinstance(editor, QComboBox):
                if editor.currentText() == editor.itemText(editor.currentIndex()):
                    values[name] = editor.currentData() or ""
                else:
                    values[name] = editor.currentText()
            else:
                values[name] = editor.text()
        return values


def clamp_selection_delta(rects, bounds, dx, dy):
    """Clamp one PDF-coordinate translation for an entire selected group."""
    group = pymupdf.Rect(
        min(rect.x0 for rect in rects), min(rect.y0 for rect in rects),
        max(rect.x1 for rect in rects), max(rect.y1 for rect in rects),
    )
    if group.width > bounds.width or group.height > bounds.height:
        return 0, 0
    return (
        min(max(dx, bounds.x0 - group.x0), bounds.x1 - group.x1),
        min(max(dy, bounds.y0 - group.y0), bounds.y1 - group.y1),
    )


def clone_session_item(item):
    if isinstance(item, pymupdf.Rect):
        return pymupdf.Rect(item)
    return {**item, "rect": pymupdf.Rect(item["rect"])}


STATE_COLLECTIONS = ("added_text", "choice_marks", "signatures", "selections", "markups")


def snapshot_state(form_values, *collections):
    """Immutable editable state; cached image bytes can safely be shared."""
    pages_by_collection = []
    for collection in (*collections, *({} for _ in range(len(STATE_COLLECTIONS) - len(collections)))):
        pages = []
        for page, entries in sorted(collection.items()):
            if not entries:
                continue
            items = []
            for entry in entries:
                if isinstance(entry, pymupdf.Rect):
                    items.append(tuple(entry))
                else:
                    items.append(tuple(sorted(
                        (key, tuple(value) if key == "rect" else value)
                        for key, value in entry.items()
                    )))
            pages.append((page, tuple(items)))
        pages_by_collection.append(tuple(pages))
    return (tuple(sorted(form_values.items())), *pages_by_collection)


def state_values(state):
    """Reconstruct independent dictionaries and Rects, without any Qt objects."""
    values = {"form_values": dict(state[0])}
    for name, pages in zip(STATE_COLLECTIONS, state[1:]):
        collection = {}
        for page, items in pages:
            entries = []
            for item in items:
                if name == "selections":
                    entries.append(pymupdf.Rect(item))
                else:
                    entry = dict(item)
                    entry["rect"] = pymupdf.Rect(entry["rect"])
                    entries.append(entry)
            collection[page] = entries
        values[name] = collection
    return values


def source_fingerprint(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def session_state_data(state):
    values = state_values(state)
    result = {"form_values": values["form_values"]}
    for name in STATE_COLLECTIONS:
        pages = {}
        for page, entries in values[name].items():
            items = []
            for entry in entries:
                if name == "selections":
                    items.append(list(entry))
                else:
                    item = {key: value for key, value in entry.items() if key != "image"}
                    item["rect"] = list(entry["rect"])
                    if name == "signatures":
                        item["image"] = base64.b64encode(entry["image"]).decode("ascii")
                    items.append(item)
            pages[str(page)] = items
        result[name] = pages
    return result


def load_session_state(data, document, version=1):
    """Validate semantic edits and regenerate caches before touching active work."""
    if not isinstance(data, dict):
        raise ValueError("Invalid editable state.")
    forms = data.get("form_values")
    fields = {field["name"]: field for field in read_form_fields(document)}
    if not isinstance(forms, dict):
        raise ValueError("Invalid form values.")
    for name, value in forms.items():
        if name not in fields:
            raise ValueError(f"The source has no form field named {name}.")
        checkbox = fields[name]["type"] == pymupdf.PDF_WIDGET_TYPE_CHECKBOX
        if (checkbox and type(value) is not bool) or (not checkbox and not isinstance(value, str)):
            raise ValueError(f"Invalid value for form field {name}.")
    collections = []
    for name in STATE_COLLECTIONS:
        pages = data.get(name, {} if name == "markups" and version == 1 else None)
        if not isinstance(pages, dict):
            raise ValueError(f"Invalid {name} collection.")
        collection = {}
        for key, items in pages.items():
            if not isinstance(key, str) or not key.isdecimal() or str(int(key)) != key:
                raise ValueError("Invalid page index.")
            page_index = int(key)
            if not 0 <= page_index < document.page_count or not isinstance(items, list):
                raise ValueError("A session object refers to an invalid page.")
            page = document[page_index]
            bounds = page.rect * page.derotation_matrix
            entries = []
            for item in items:
                if name != "selections" and not isinstance(item, dict):
                    raise ValueError("Invalid session object.")
                coordinates = item if name == "selections" else item.get("rect")
                if (
                    not isinstance(coordinates, list) or len(coordinates) != 4
                    or any(type(value) not in (int, float) or not isfinite(value) for value in coordinates)
                ):
                    raise ValueError("Invalid rectangle coordinates.")
                rect = pymupdf.Rect(coordinates)
                if rect.is_empty or not rect.is_valid or not bounds.contains(rect):
                    raise ValueError("A session rectangle is outside its PDF page.")
                if name == "selections":
                    entries.append(rect)
                    continue
                entry = {"rect": rect}
                if name == "added_text":
                    text, family, size = item.get("text"), item.get("font_family"), item.get("font_size")
                    if (
                        not isinstance(text, str) or not text.strip() or not isinstance(family, str) or not family
                        or type(size) not in (int, float) or not isfinite(size) or not 4 <= size <= 1000
                    ):
                        raise ValueError("Invalid text or font settings.")
                    rich_html = normalized_html(text, family, size, item.get("html"))
                    entry.update(text=text, font_family=family, font_size=size, html=rich_html,
                                 image=render_text(text, family, size, rect, page.rotation, rich_html))
                elif name == "choice_marks":
                    style, size = item.get("style"), item.get("size")
                    if style not in ("x", "check", "dot", "square") or type(size) is not int or not 4 <= size <= 72:
                        raise ValueError("Invalid choice mark settings.")
                    entry.update(style=style, size=size, image=render_choice_mark(style, size, rect, page.rotation))
                elif name == "markups":
                    if item.get("style") not in ("highlight", "strikeout"):
                        raise ValueError("Invalid page markup style.")
                    entry["style"] = item["style"]
                else:
                    encoded = item.get("image")
                    if not isinstance(encoded, str):
                        raise ValueError("Invalid signature image.")
                    image = base64.b64decode(encoded, validate=True)
                    if not image.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8")) or QImage.fromData(image).isNull():
                        raise ValueError("Invalid PNG/JPEG signature image.")
                    entry["image"] = image
                entries.append(entry)
            collection[page_index] = entries
        collections.append(collection)
    return snapshot_state(forms, *collections)


class PageCanvas(QWidget):
    """Page image with selection drawing in PDF page coordinates."""

    object_selection_changed = Signal(bool)
    nudge_requested = Signal(float, float)
    signature_resize_requested = Signal(object, object)
    object_resize_requested = Signal(object, object)
    clipboard_requested = Signal(str)
    escape_requested = Signal()

    def __init__(self, selection_callback, move_callback, edit_callback, delete_callback, parent=None):
        super().__init__(parent)
        self.selection_callback = selection_callback
        self.move_callback = move_callback
        self.edit_callback = edit_callback
        self.delete_callback = delete_callback
        self.page = None
        self.pixmap = QPixmap()
        self.zoom = 1.0
        self.pixmap_origin = (0, 0)
        self.selections = []
        self.added_text = []
        self.choice_marks = []
        self.signatures = []
        self.markups = []
        self.selected_objects = []
        self.double_click_selection = []
        self.reset_object_gesture()
        self.active_tool = None
        self.output_preview = False
        self.drag_start = None
        self.drag_end = None
        self.setMinimumSize(640, 480)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def set_page(self, page, pixmap, zoom, selections, pixmap_origin, added_text, choice_marks, signatures,
                 markups=None):
        self.page = page
        self.pixmap = pixmap
        self.zoom = zoom
        self.pixmap_origin = pixmap_origin
        self.selections = selections
        self.added_text = added_text
        self.choice_marks = choice_marks
        self.signatures = signatures
        self.markups = markups or []
        collections = {
            "text": added_text, "mark": choice_marks, "signature": signatures, "redact": selections,
            "markup": self.markups,
        }
        if any(
            selected["page"] != page.number
            or not any(entry is selected["item"] for entry in collections[selected["type"]])
            for selected in self.selected_objects
        ):
            self.set_selected_objects([])
        self.double_click_selection = []
        self.reset_object_gesture()
        self.drag_start = None
        self.drag_end = None
        self.setFixedSize(pixmap.size())
        self.update()

    def set_tool(self, tool):
        self.active_tool = tool
        self.drag_start = None
        self.drag_end = None
        self.reset_object_gesture()
        if tool != "edit":
            self.set_selected_objects([])
        self.double_click_selection = []
        self.setCursor(
            Qt.CursorShape.CrossCursor if tool and tool != "edit" else Qt.CursorShape.ArrowCursor
        )
        self.update()

    def set_selected_objects(self, selected):
        self.selected_objects = list(selected)
        self.double_click_selection = []
        self.reset_object_gesture()
        self.drag_start = None
        self.drag_end = None
        self.object_selection_changed.emit(bool(selected))
        self.update()

    def reset_object_gesture(self):
        if hasattr(self, "precision"):
            self.precision.snap_lines = []
        self.move_start = None
        self.move_press_position = None
        self.move_delta = (0, 0)
        self.click_target = None
        self.resize_original = None
        self.resize_anchor = None
        self.resize_aspect = None
        self.resize_press_position = None
        self.resize_preview = None
        self.resize_corner = None
        self.marquee_selection = None

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.palette().color(QPalette.ColorRole.Base))
        if self.pixmap.isNull() or self.page is None:
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Open a PDF to view it")
            return

        painter.drawPixmap(0, 0, self.pixmap)
        if self.output_preview:
            return
        if hasattr(self, "precision"):
            self.precision.paint(painter)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(210, 30, 45), 2))
        painter.setBrush(QColor(210, 30, 45, 75))
        for rect in self.selections:
            painter.drawRect(self._pdf_rect_to_display(rect))
        if self.selected_objects:
            painter.setPen(QPen(QColor(30, 90, 200), 2, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for selected in self.selected_objects:
                rect = selected["item"] if selected["type"] == "redact" else selected["item"]["rect"]
                if self.resize_preview is not None:
                    rect = self.resize_preview
                elif self.move_start is not None:
                    dx, dy = self.move_delta
                    rect = pymupdf.Rect(rect.x0 + dx, rect.y0 + dy, rect.x1 + dx, rect.y1 + dy)
                painter.drawRect(self._pdf_rect_to_display(rect))
        for handle in self._resize_handles().values():
            painter.setPen(QPen(QColor(30, 90, 200), 1))
            painter.setBrush(QColor(255, 255, 255))
            painter.drawRect(handle)
        if self.drag_start is not None and self.drag_end is not None:
            if self.active_tool != "redact":
                painter.setPen(QPen(QColor(30, 90, 200), 2))
                painter.setBrush(QColor(30, 90, 200, 45))
            painter.drawRect(QRectF(self.drag_start, self.drag_end).normalized())

    def mousePressEvent(self, event):
        if self.output_preview:
            return super().mousePressEvent(event)
        precision = getattr(self, "precision", None)
        if precision is not None and self.active_tool in (None, "edit"):
            guide = precision.guide_hit(event.position())
            if self.active_tool == "edit" and self._object_at(event.position()) is not None:
                guide = None  # Visible objects/handles take precedence over a guide beneath them.
            if guide is not None and event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
                if event.button() == Qt.MouseButton.RightButton:
                    precision.guides()[guide[0]].pop(guide[1])
                    self.update()
                else:
                    precision.active_guide = guide
                event.accept()
                return
        if self.active_tool == "quick" and event.button() == Qt.MouseButton.LeftButton and self._inside_page(event.position()):
            point = self._display_point_to_pdf(event.position())
            if precision is not None:
                point = precision.snap_point(point)
            self.selection_callback("quick", point)
            event.accept()
            return
        if self.active_tool == "edit" and event.button() == Qt.MouseButton.LeftButton:
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            corner = next((
                name for name, handle in self._resize_handles().items() if handle.contains(event.position())
            ), None)
            if not shift and corner is not None:
                selected = self.selected_objects[0]
                entry = selected["item"]
                image = QImage.fromData(entry["image"]) if selected["type"] == "signature" else None
                if image is None or not image.isNull():
                    self.reset_object_gesture()
                    self.double_click_selection = []
                    rect = entry if selected["type"] == "redact" else entry["rect"]
                    self.resize_original = pymupdf.Rect(rect)
                    self.resize_corner = corner
                    display = self._pdf_rect_to_display(rect)
                    opposite = {"tl": display.bottomRight(), "tr": display.bottomLeft(),
                                "bl": display.topRight(), "br": display.topLeft()}
                    self.resize_anchor = self._display_point_to_pdf(opposite[corner])
                    self.resize_aspect = image.width() / image.height() if image is not None else None
                    self.resize_press_position = event.position()
                    event.accept()
                    return
            clicked = self._object_at(event.position())
            previous = self.selected_objects[:]
            if shift:
                selected = previous[:]
                if clicked is not None:
                    index = next((
                        index for index, entry in enumerate(selected)
                        if entry["type"] == clicked["type"] and entry["item"] is clicked["item"]
                    ), None)
                    if index is None:
                        selected.append(clicked)
                    else:
                        selected.pop(index)
                self.set_selected_objects(selected)
            else:
                member = clicked is not None and any(
                    ref["type"] == clicked["type"] and ref["item"] is clicked["item"] for ref in previous
                )
                if len(previous) > 1 and member:
                    # Defer normal-click collapse until release; a drag keeps the group.
                    self.reset_object_gesture()
                    self.click_target = clicked
                else:
                    self.set_selected_objects([clicked] if clicked is not None else [])
                # Qt delivers a normal press before a double-click; retain a group
                # so that double-clicking it can restore it without opening an editor.
                self.double_click_selection = previous if len(previous) > 1 else []
            if not shift and clicked is not None and self.selected_objects:
                self.move_start = self._display_point_to_pdf(event.position())
                self.move_press_position = event.position()
            elif clicked is None and self._inside_page(event.position()):
                self.drag_start = event.position()
                self.drag_end = self.drag_start
                self.marquee_selection = previous[:] if shift else []
            self.update()
            event.accept()
            return
        if (
            self.active_tool
            and event.button() == Qt.MouseButton.LeftButton
            and self._inside_page(event.position())
        ):
            self.drag_start = self._snapped_position(event.position())
            self.drag_end = self.drag_start
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        precision = getattr(self, "precision", None)
        if precision is not None:
            visible = (self._display_point_to_pdf(event.position()) * self.page.rotation_matrix
                       if self.page is not None and self._inside_page(event.position()) else None)
            precision.cursor_position(visible)
            if precision.active_guide is not None:
                precision.move_guide(event.position(), False)
                event.accept()
                return
        if self.resize_original is not None:
            if (event.position() - self.resize_press_position).manhattanLength() >= 5:
                self.resize_preview = self._resized_object_rect(event.position())
            else:
                self.resize_preview = None
            self.update()
            event.accept()
            return
        if self.move_start is not None:
            if (event.position() - self.move_press_position).manhattanLength() >= 5:
                self.move_delta = self._selection_drag_delta(event.position())
            else:
                self.move_delta = (0, 0)
            self.update()
            event.accept()
            return
        if self.drag_start is not None:
            self.drag_end = (self._clamp_to_page(event.position()) if self.marquee_selection is not None
                             else self._snapped_position(self._clamp_to_page(event.position())))
            self.update()
            event.accept()
            return
        if self.active_tool == "edit":
            corner = next((
                name for name, handle in self._resize_handles().items() if handle.contains(event.position())
            ), None)
            self.setCursor(
                (Qt.CursorShape.SizeFDiagCursor if corner in ("tl", "br") else Qt.CursorShape.SizeBDiagCursor)
                if corner is not None
                else Qt.CursorShape.ArrowCursor
            )
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        precision = getattr(self, "precision", None)
        if precision is not None and precision.active_guide is not None:
            precision.move_guide(event.position(), True)
            event.accept()
            return
        if self.marquee_selection is not None and event.button() == Qt.MouseButton.LeftButton:
            start = self.drag_start
            end = self._clamp_to_page(event.position())
            selected = self.marquee_selection[:]
            if (end - start).manhattanLength() >= 5:
                first, last = self._display_point_to_pdf(start), self._display_point_to_pdf(end)
                area = pymupdf.Rect(min(first.x, last.x), min(first.y, last.y),
                                    max(first.x, last.x), max(first.y, last.y))
                for kind, entries in (
                    ("text", self.added_text), ("mark", self.choice_marks),
                    ("signature", self.signatures), ("redact", self.selections),
                    ("markup", self.markups),
                ):
                    for entry in entries:
                        rect = entry if kind == "redact" else entry["rect"]
                        if area.contains(rect) and not any(ref["item"] is entry for ref in selected):
                            selected.append({"type": kind, "page": self.page.number, "item": entry})
            self.set_selected_objects(selected)
            event.accept()
            return
        if self.resize_original is not None and event.button() == Qt.MouseButton.LeftButton:
            rect = self._resized_object_rect(event.position())
            selected = self.selected_objects[0]
            entry = selected["item"]
            original = entry if selected["type"] == "redact" else entry["rect"]
            changed = (
                (event.position() - self.resize_press_position).manhattanLength() >= 5
                and rect != original
            )
            self.reset_object_gesture()
            if changed:
                if selected["type"] == "signature":
                    self.signature_resize_requested.emit(entry, rect)
                else:
                    self.object_resize_requested.emit(selected, rect)
            self.update()
            event.accept()
            return
        if (
            self.move_start is not None
            and event.button() == Qt.MouseButton.LeftButton
        ):
            dragged = (event.position() - self.move_press_position).manhattanLength() >= 5
            delta = self._selection_drag_delta(event.position())
            clicked = self.click_target
            previous = self.double_click_selection
            self.reset_object_gesture()
            if dragged:
                self.double_click_selection = []
                if delta != (0, 0):
                    self.move_callback(*delta)
            elif clicked is not None:
                self.set_selected_objects([clicked])
                self.double_click_selection = previous
            self.update()
            event.accept()
            return
        if self.drag_start is not None and event.button() == Qt.MouseButton.LeftButton:
            end = self._snapped_position(self._clamp_to_page(event.position()))
            start = self.drag_start
            self.drag_start = None
            self.drag_end = None
            if (end - start).manhattanLength() >= 5:
                start_pdf = self._display_point_to_pdf(start)
                end_pdf = self._display_point_to_pdf(end)
                rect = pymupdf.Rect(
                    min(start_pdf.x, end_pdf.x),
                    min(start_pdf.y, end_pdf.y),
                    max(start_pdf.x, end_pdf.x),
                    max(start_pdf.y, end_pdf.y),
                )
                if rect.width > 0 and rect.height > 0:
                    self.selection_callback(self.active_tool, rect)
            if precision is not None:
                precision.snap_lines = []
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event):
        if hasattr(self, "precision"):
            self.precision.cursor_position(None)
        super().leaveEvent(event)

    def _snapped_position(self, position):
        precision = getattr(self, "precision", None)
        if precision is None:
            return position
        point = precision.snap_point(self._display_point_to_pdf(position),
                                     {id(ref["item"]) for ref in self.selected_objects})
        visible = point * self.page.rotation_matrix
        return QPointF(visible.x * self.zoom - self.pixmap_origin[0],
                       visible.y * self.zoom - self.pixmap_origin[1])

    def mouseDoubleClickEvent(self, event):
        if self.output_preview:
            return super().mouseDoubleClickEvent(event)
        if self.active_tool == "edit" and event.button() == Qt.MouseButton.LeftButton:
            self.reset_object_gesture()
            if self.double_click_selection:
                self.set_selected_objects(self.double_click_selection)
            elif (
                len(self.selected_objects) == 1
                and not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
                and self.selected_objects[0]["type"] in ("text", "mark")
            ):
                self.edit_callback(self.selected_objects[0])
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self.update()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and QApplication.focusWidget() is self:
            self.escape_requested.emit()
            event.accept()
            return
        if self.output_preview:
            return super().keyPressEvent(event)
        clipboard_keys = {Qt.Key.Key_C: "copy", Qt.Key.Key_V: "paste", Qt.Key.Key_D: "duplicate"}
        if (
            self.active_tool == "edit" and event.key() in clipboard_keys
            and event.modifiers() == Qt.KeyboardModifier.ControlModifier
            and QApplication.focusWidget() is self and QApplication.activeModalWidget() is None
        ):
            self.reset_object_gesture()
            self.clipboard_requested.emit(clipboard_keys[event.key()])
            event.accept()
            return
        directions = {
            Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0),
            Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1),
        }
        if (
            self.active_tool == "edit" and self.selected_objects
            and event.key() in directions
            and QApplication.focusWidget() is self
            and QApplication.activeModalWidget() is None
            and not (event.modifiers() & (
                Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier
            ))
        ):
            step = (0.25 if event.modifiers() & Qt.KeyboardModifier.ControlModifier else
                    5 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1)
            dx, dy = directions[event.key()]
            self.reset_object_gesture()
            self.double_click_selection = []
            self.nudge_requested.emit(dx * step, dy * step)
            event.accept()
            return
        if (
            self.active_tool == "edit"
            and self.selected_objects
            and event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace)
        ):
            self.reset_object_gesture()
            self.delete_callback()
            self.update()
            event.accept()
            return
        super().keyPressEvent(event)

    def _object_at(self, position):
        if self.page is None or not self._inside_page(position):
            return None
        point = self._display_point_to_pdf(position)
        # Hit-test in the same top-to-bottom order as the preview's drawing layers.
        for kind, entries in (
            ("redact", self.selections), ("signature", self.signatures),
            ("mark", self.choice_marks), ("text", self.added_text),
            ("markup", self.markups),
        ):
            for entry in reversed(entries):
                rect = entry if kind == "redact" else entry["rect"]
                if point in rect:
                    return {"type": kind, "page": self.page.number, "item": entry}
        return None

    def _selection_drag_delta(self, position):
        point = self._display_point_to_pdf(position)
        rects = [
            ref["item"] if ref["type"] == "redact" else ref["item"]["rect"]
            for ref in self.selected_objects
        ]
        bounds = self.page.rect * self.page.derotation_matrix
        dx, dy = clamp_selection_delta(rects, bounds, point.x - self.move_start.x, point.y - self.move_start.y)
        if hasattr(self, "precision"):
            dx, dy = self.precision.snap_move(rects, dx, dy, self.selected_objects)
        return clamp_selection_delta(rects, bounds, dx, dy)

    def _resize_handles(self):
        if (
            self.active_tool != "edit" or len(self.selected_objects) != 1
            or self.selected_objects[0]["type"] not in ("signature", "text", "redact", "markup")
            or self.page is None or self.output_preview
        ):
            return {}
        selected = self.selected_objects[0]
        rect = self.resize_preview
        if rect is None:
            rect = selected["item"] if selected["type"] == "redact" else selected["item"]["rect"]
            if self.move_start is not None:
                dx, dy = self.move_delta
                rect = pymupdf.Rect(rect.x0 + dx, rect.y0 + dy, rect.x1 + dx, rect.y1 + dy)
        display = self._pdf_rect_to_display(rect)
        corners = {"br": display.bottomRight()}
        if selected["type"] != "signature":
            corners.update(tl=display.topLeft(), tr=display.topRight(), bl=display.bottomLeft())
        return {name: QRectF(point.x() - 5, point.y() - 5, 10, 10) for name, point in corners.items()}

    def _signature_handle(self):
        if len(self.selected_objects) == 1 and self.selected_objects[0]["type"] == "signature":
            return self._resize_handles().get("br")
        return None

    def _resized_object_rect(self, position):
        position = self._snapped_position(position)
        if self.resize_aspect is not None:
            return self._resized_signature_rect(position)
        anchor = self.resize_anchor * self.page.rotation_matrix
        point = self._display_point_to_pdf(position) * self.page.rotation_matrix
        bounds = self.page.rect
        # Keep each dragged corner on its original side of the fixed opposite corner.
        x = min(max(point.x, bounds.x0), anchor.x - 1) if "l" in self.resize_corner else (
            max(min(point.x, bounds.x1), anchor.x + 1)
        )
        y = min(max(point.y, bounds.y0), anchor.y - 1) if "t" in self.resize_corner else (
            max(min(point.y, bounds.y1), anchor.y + 1)
        )
        rect = pymupdf.Rect(min(x, anchor.x), min(y, anchor.y), max(x, anchor.x), max(y, anchor.y))
        if not bounds.contains(rect):
            return pymupdf.Rect(self.resize_original)
        return rect * self.page.derotation_matrix

    def _resized_signature_rect(self, position):
        # Resolve the visible corner using the existing PDF rotation matrices.
        anchor = self.resize_anchor * self.page.rotation_matrix
        point = self._display_point_to_pdf(position) * self.page.rotation_matrix
        ratio = self.resize_aspect
        width, height = point.x - anchor.x, point.y - anchor.y
        intended_height = (width * ratio + height) / (ratio * ratio + 1)
        minimum = max(6, 6 / ratio)  # Both sides are at least six PDF points.
        maximum = min(self.page.rect.y1 - anchor.y, (self.page.rect.x1 - anchor.x) / ratio)
        if maximum < minimum:
            return pymupdf.Rect(self.resize_original)
        height = min(max(intended_height, minimum), maximum)
        rotated = pymupdf.Rect(anchor.x, anchor.y, anchor.x + height * ratio, anchor.y + height)
        return rotated * self.page.derotation_matrix

    def _inside_page(self, point):
        return (
            not self.pixmap.isNull()
            and 0 <= point.x() < self.pixmap.width()
            and 0 <= point.y() < self.pixmap.height()
        )

    def _clamp_to_page(self, point):
        return QPointF(
            min(max(point.x(), 0), self.pixmap.width()),
            min(max(point.y(), 0), self.pixmap.height()),
        )

    def _display_point_to_pdf(self, point):
        # Display pixels -> rotated page coordinates -> unrotated PDF coordinates.
        rotated_point = pymupdf.Point(
            (point.x() + self.pixmap_origin[0]) / self.zoom,
            (point.y() + self.pixmap_origin[1]) / self.zoom,
        )
        return rotated_point * self.page.derotation_matrix

    def _pdf_rect_to_display(self, rect):
        rotated = rect * self.page.rotation_matrix
        return QRectF(
            rotated.x0 * self.zoom - self.pixmap_origin[0],
            rotated.y0 * self.zoom - self.pixmap_origin[1],
            rotated.width * self.zoom,
            rotated.height * self.zoom,
        )


class EditsTree(QTreeWidget):
    delete_requested = Signal()
    clipboard_requested = Signal(str)
    escape_requested = Signal()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.escape_requested.emit()
            event.accept()
            return
        clipboard_keys = {Qt.Key.Key_C: "copy", Qt.Key.Key_V: "paste", Qt.Key.Key_D: "duplicate"}
        if event.key() in clipboard_keys and event.modifiers() == Qt.KeyboardModifier.ControlModifier:
            self.clipboard_requested.emit(clipboard_keys[event.key()])
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.delete_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)


@dataclass
class DocumentContext:
    """One open document's editable state and resources; no editor widgets."""

    document: object = None
    source_path: Path | None = None
    source_hash: str | None = None
    source_password: str | None = None
    session_path: Path | None = None
    zoom: float = 1.25
    current_page: int = 1
    scroll: tuple = (0, 0)
    selections: dict = field(default_factory=dict)
    form_values: dict = field(default_factory=dict)
    original_form_values: dict = field(default_factory=dict)
    added_text: dict = field(default_factory=dict)
    choice_marks: dict = field(default_factory=dict)
    signatures: dict = field(default_factory=dict)
    markups: dict = field(default_factory=dict)
    guides: dict = field(default_factory=dict)
    vector_geometry: dict = field(default_factory=dict)
    signature_image: bytes | None = None
    preview_document: object = None
    output_document: object = None
    object_clipboard: list = field(default_factory=list)
    dirty: bool = False
    history_index: int = 0
    saved_state: tuple = field(init=False)
    history: list = field(init=False)

    def __post_init__(self):
        self.saved_state = snapshot_state(
            self.form_values, *(getattr(self, name) for name in STATE_COLLECTIONS)
        )
        self.history = [self.saved_state]

    def close(self):
        for name in ("output_document", "preview_document", "document"):
            document = getattr(self, name)
            if document is not None:
                document.close()
                setattr(self, name, None)
        self.source_password = None


def context_property(name):
    """Bind existing editor methods to the active document's state."""
    return property(lambda window: getattr(window.context, name),
                    lambda window, value: setattr(window.context, name, value))


class VelumWindow(QMainWindow):
    document = context_property("document")
    source_path = context_property("source_path")
    source_hash = context_property("source_hash")
    source_password = context_property("source_password")
    session_path = context_property("session_path")
    zoom = context_property("zoom")
    selections = context_property("selections")
    form_values = context_property("form_values")
    original_form_values = context_property("original_form_values")
    added_text = context_property("added_text")
    choice_marks = context_property("choice_marks")
    signatures = context_property("signatures")
    markups = context_property("markups")
    signature_image = context_property("signature_image")
    preview_document = context_property("preview_document")
    output_document = context_property("output_document")
    dirty = context_property("dirty")
    object_clipboard = context_property("object_clipboard")
    saved_state = context_property("saved_state")
    history = context_property("history")
    history_index = context_property("history_index")

    def __init__(self, settings=None):
        super().__init__()
        self.setWindowTitle("VELUM")
        self.resize(1000, 800)
        self.context = DocumentContext()
        self.documents = []
        self.last_font_family = QApplication.font().family()
        self.last_font_size = 12.0
        self.last_mark_style = "x"
        self.last_mark_size = 12
        self.preview_state = None
        self.active_tool = None
        self.tool_buttons = {}
        self.restoring_history = False
        self.document_actions = []

        file_menu = self.menuBar().addMenu("File")
        for label, shortcut, callback in (
            ("Open PDF", QKeySequence.StandardKey.Open, self.open_pdf),
            ("Save PDF", QKeySequence.StandardKey.Save, self.save_pdf),
            ("Print", QKeySequence.StandardKey.Print, self.print_pdf),
        ):
            action = file_menu.addAction(label)
            action.setShortcut(QKeySequence(shortcut))
            action.triggered.connect(callback)
            if callback != self.open_pdf:
                self.document_actions.append(action)
        file_menu.addSeparator()
        open_session = file_menu.addAction("Open VELUM Session…", self.open_session)
        open_session.setShortcut(QKeySequence("Ctrl+Shift+O"))
        open_session.setToolTip("Reopen editable work after verifying its source PDF.")
        save_session = file_menu.addAction("Save VELUM Session…", self.save_session)
        save_session.setShortcut(QKeySequence("Ctrl+Shift+S"))
        save_session.setToolTip("Preserve editable objects in a .velum file; Save PDF creates the finished PDF.")
        self.close_tab_action = file_menu.addAction("Close Tab", lambda: self.close_tab())
        self.close_tab_action.setShortcut(QKeySequence("Ctrl+W"))
        self.document_actions.extend([save_session, self.close_tab_action])
        for label, shortcut, delta in (("Next Tab", "Ctrl+Tab", 1),
                                       ("Previous Tab", "Ctrl+Shift+Tab", -1)):
            action = file_menu.addAction(label, lambda checked=False, step=delta: self.cycle_tab(step))
            action.setShortcut(QKeySequence(shortcut))

        toolbar = QToolBar("Document")
        self.addToolBar(toolbar)

        open_button = QPushButton("Open PDF")
        open_button.clicked.connect(self.open_pdf)
        toolbar.addWidget(open_button)
        toolbar.addSeparator()

        self.previous_button = QPushButton("Previous")
        self.previous_button.clicked.connect(self.previous_page)
        toolbar.addWidget(self.previous_button)

        self.page_number = QSpinBox()
        self.page_number.setPrefix("Page ")
        self.page_number.setMinimum(1)
        self.page_number.setEnabled(False)
        self.page_number.valueChanged.connect(self.show_page)
        toolbar.addWidget(self.page_number)

        self.page_total = QLabel("of 0")
        toolbar.addWidget(self.page_total)

        self.next_button = QPushButton("Next")
        self.next_button.clicked.connect(self.next_page)
        toolbar.addWidget(self.next_button)
        toolbar.addSeparator()

        zoom_out = QPushButton("−")
        zoom_out.setToolTip("Zoom out")
        zoom_out.clicked.connect(lambda: self.change_zoom(0.8))
        toolbar.addWidget(zoom_out)

        zoom_in = QPushButton("+")
        zoom_in.setToolTip("Zoom in")
        zoom_in.clicked.connect(lambda: self.change_zoom(1.25))
        toolbar.addWidget(zoom_in)

        fill_button = QPushButton("Fill Form")
        fill_button.clicked.connect(self.fill_form)
        toolbar.addWidget(fill_button)
        for tool, label in (
            ("edit", "Select / Edit"),
            ("text", "Add Text"),
            ("quick", "Quick Text"),
            ("mark", "Mark Choice"),
            ("signature", "Insert Signature"),
            ("highlight", "Highlight"),
            ("strikeout", "Strikeout"),
            ("redact", "Select Redaction"),
        ):
            button = QPushButton(label)
            button.setCheckable(True)
            button.toggled.connect(lambda checked, name=tool: self.toggle_tool(name, checked))
            self.tool_buttons[tool] = button
            toolbar.addWidget(button)

        self.addToolBarBreak()
        output_toolbar = QToolBar("Output")
        self.addToolBar(output_toolbar)
        self.delete_selected_button = QPushButton("Delete Selected")
        self.delete_selected_button.setEnabled(False)
        self.delete_selected_button.clicked.connect(self.delete_selected)
        output_toolbar.addWidget(self.delete_selected_button)
        save_button = QPushButton("Save PDF")
        save_button.clicked.connect(self.save_pdf)
        output_toolbar.addWidget(save_button)
        print_button = self.print_button = QPushButton("Print")
        print_button.clicked.connect(self.print_pdf)
        output_toolbar.addWidget(print_button)
        clear_button = QPushButton("Clear Redactions")
        clear_button.clicked.connect(self.clear_redactions)
        output_toolbar.addWidget(clear_button)
        clear_text_button = QPushButton("Clear Added Text")
        clear_text_button.clicked.connect(self.clear_added_text)
        output_toolbar.addWidget(clear_text_button)
        clear_signatures_button = QPushButton("Clear Signatures")
        clear_signatures_button.clicked.connect(self.clear_signatures)
        output_toolbar.addWidget(clear_signatures_button)
        self.editing_widgets = [
            fill_button, self.delete_selected_button, clear_button, clear_text_button,
            clear_signatures_button, *self.tool_buttons.values(),
        ]
        self.preview_button = QPushButton("Preview Output")
        self.preview_button.setCheckable(True)
        self.preview_button.toggled.connect(self.toggle_output_preview)
        output_toolbar.addWidget(self.preview_button)

        self.page_view = PageCanvas(
            self.place_region, self.nudge_selected, self.edit_selected_item, self.delete_selected
        )
        self.page_view.object_selection_changed.connect(self.delete_selected_button.setEnabled)
        self.page_view.nudge_requested.connect(self.nudge_selected)
        self.page_view.signature_resize_requested.connect(self.resize_signature)
        self.page_view.object_resize_requested.connect(self.resize_object)
        self.page_view.clipboard_requested.connect(self.clipboard_operation)
        self.page_view.escape_requested.connect(self.escape_editor)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidget(self.page_view)
        self.scroll_area.setWidgetResizable(False)
        self.tabs = QTabBar()
        self.tabs.setDocumentMode(True)
        self.tabs.setTabsClosable(True)
        self.tabs.setExpanding(False)
        self.tabs.currentChanged.connect(self.activate_document)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        central = QWidget()
        central_layout = QVBoxLayout(central)
        central_layout.setContentsMargins(0, 0, 0, 0)
        central_layout.addWidget(self.tabs)
        central_layout.addWidget(self.scroll_area)
        self.setCentralWidget(central)

        self.syncing_edits = False
        self.edits_rows = {}
        self.edits_tree = EditsTree()
        self.edits_tree.setHeaderHidden(True)
        self.edits_tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.edits_tree.itemSelectionChanged.connect(self.edits_selection_changed)
        self.edits_tree.itemDoubleClicked.connect(self.edit_sidebar_item)
        self.edits_tree.delete_requested.connect(self.delete_selected)
        self.edits_tree.clipboard_requested.connect(self.clipboard_operation)
        self.edits_tree.escape_requested.connect(self.escape_editor)
        self.edits_dock = QDockWidget("Edits", self)
        self.edits_dock.setObjectName("EditsDock")
        self.edits_dock.setWidget(self.edits_tree)
        self.edits_dock.setMinimumWidth(220)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.edits_dock)
        output_toolbar.addAction(self.edits_dock.toggleViewAction())
        self.page_view.object_selection_changed.connect(self.sync_edits_selection)
        self.page_view.object_selection_changed.connect(self.update_status)
        self.pages_list = QListWidget()
        self.pages_list.setIconSize(QSize(120, 160))
        self.pages_list.setUniformItemSizes(True)
        self.pages_list.currentRowChanged.connect(
            lambda row: self.page_number.setValue(row + 1) if row >= 0 else None
        )
        self.pages_dock = QDockWidget("Pages", self)
        self.pages_dock.setObjectName("PagesDock")
        self.pages_dock.setWidget(self.pages_list)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.pages_dock)
        self.thumbnail_page = 0
        self.thumbnail_timer = QTimer(self)
        self.thumbnail_timer.setInterval(10)
        self.thumbnail_timer.timeout.connect(self.render_next_thumbnail)
        view_menu = self.menuBar().addMenu("View")
        view_menu.addAction(self.pages_dock.toggleViewAction())
        view_menu.addAction(self.edits_dock.toggleViewAction())
        view_menu.addSeparator()
        self.document_actions.append(view_menu.addAction("Fit Page", lambda: self.fit_view(False)))
        self.document_actions.append(view_menu.addAction("Fit Width", lambda: self.fit_view(True)))
        edit_menu = self.menuBar().addMenu("Edit")
        self.undo_action = edit_menu.addAction("Undo", lambda: self.step_history(-1))
        self.undo_action.setShortcut(QKeySequence("Ctrl+Z"))
        self.undo_action.setToolTip("Undo the last completed document edit.")
        self.redo_action = edit_menu.addAction("Redo", lambda: self.step_history(1))
        self.redo_action.setShortcuts([QKeySequence("Ctrl+Y"), QKeySequence("Ctrl+Shift+Z")])
        self.redo_action.setToolTip("Restore the last undone document edit.")
        edit_menu.addSeparator()
        for label, operation in (
            ("Duplicate Selected\tCtrl+D", "duplicate"),
            ("Copy Selected\tCtrl+C", "copy"), ("Paste\tCtrl+V", "paste"),
        ):
            action = edit_menu.addAction(label, lambda checked=False, op=operation: self.clipboard_operation(op))
            self.editing_widgets.append(action)
        self.precision = PrecisionTools(self, settings)
        central_layout.addWidget(self.precision.frame)
        self.refresh_edits()

        self.previous_button.setEnabled(False)
        self.next_button.setEnabled(False)
        self.document_actions.extend([zoom_out, zoom_in, save_button, print_button, self.preview_button])
        self.update_document_actions()

    def update_document_actions(self):
        has_document = self.document is not None
        self.print_button.setText("Print Flattened Copy" if has_document and not can_modify(self.document) else "Print")
        for action in self.document_actions:
            action.setEnabled(has_document)
        for widget in self.editing_widgets:
            widget.setEnabled(has_document and self.output_document is None)
        self.delete_selected_button.setEnabled(
            has_document and self.output_document is None and bool(self.page_view.selected_objects)
        )
        self.page_number.setEnabled(has_document)
        self.update_history_actions()

    def cycle_tab(self, delta):
        if self.documents:
            self.tabs.setCurrentIndex((self.tabs.currentIndex() + delta) % len(self.documents))

    def activate_document(self, index):
        """Rebind the shared canvas and sidebars; no document state is copied."""
        target = self.documents[index] if 0 <= index < len(self.documents) else DocumentContext()
        if target is self.context:
            return
        self.thumbnail_timer.stop()
        self.exit_output_preview()
        self.context.current_page = self.page_number.value()
        self.context.scroll = (self.scroll_area.horizontalScrollBar().value(),
                               self.scroll_area.verticalScrollBar().value())
        self.set_tool(None)
        self.context = target
        blocked = self.tabs.blockSignals(True)
        self.tabs.setCurrentIndex(index)
        self.tabs.blockSignals(blocked)
        self.page_number.blockSignals(True)
        self.page_number.setRange(1, self.document.page_count if self.document is not None else 1)
        self.page_number.setValue(target.current_page)
        self.page_number.blockSignals(False)
        self.page_total.setText(f"of {self.document.page_count if self.document is not None else 0}")
        if self.document is not None:
            self.show_page(target.current_page)
        else:
            self.clear_canvas()
        self.rebuild_thumbnails()
        self.refresh_edits()
        self.update_document_actions()
        self.update_navigation()
        self.scroll_area.horizontalScrollBar().setValue(target.scroll[0])
        self.scroll_area.verticalScrollBar().setValue(target.scroll[1])

    def clear_canvas(self):
        self.page_view.page = None
        self.page_view.pixmap = QPixmap()
        self.page_view.selections = []
        self.page_view.added_text = []
        self.page_view.choice_marks = []
        self.page_view.signatures = []
        self.page_view.markups = []
        self.page_view.set_selected_objects([])
        self.page_view.setFixedSize(640, 480)
        self.page_view.update()
        if hasattr(self, "precision"):
            self.precision.page_changed()

    def close_tab(self, index=None):
        if not self.documents:
            return False
        index = self.tabs.currentIndex() if index is None else index
        if not 0 <= index < len(self.documents):
            return False
        self.activate_document(index)
        if not self.confirm_unsaved():
            return False
        closing = self.documents.pop(index)
        self.tabs.blockSignals(True)
        self.tabs.removeTab(index)
        self.tabs.blockSignals(False)
        self.activate_document(min(index, len(self.documents) - 1))
        closing.close()
        return True

    def refresh_edits(self):
        """Rebuild review rows from session state; keep real object references in Python."""
        scroll = self.edits_tree.verticalScrollBar().value()
        blocked = self.edits_tree.blockSignals(True)
        try:
            self.edits_tree.clear()
            self.edits_rows = {}
            collections = (
                ("text", self.added_text), ("mark", self.choice_marks),
                ("signature", self.signatures), ("redact", self.selections),
                ("markup", self.markups),
            )
            symbols = {"x": "X", "check": "✓", "dot": "●", "square": "■"}
            pages = sorted({page for _, collection in collections for page, entries in collection.items() if entries})
            for page in pages:
                group = QTreeWidgetItem(self.edits_tree, [f"Page {page + 1}"])
                group.setFlags(group.flags() & ~Qt.ItemFlag.ItemIsSelectable)
                for kind, collection in collections:
                    for entry in collection.get(page, []):
                        if kind == "text":
                            summary = " ".join(entry["text"].split())
                            label = "Added Text — " + (summary[:60] + "…" if len(summary) > 60 else summary)
                        elif kind == "mark":
                            label = "Mark Choice — " + symbols[entry["style"]]
                        elif kind == "markup":
                            label = "Highlight" if entry["style"] == "highlight" else "Strikeout"
                        else:
                            label = "Signature" if kind == "signature" else "Redaction"
                        row = QTreeWidgetItem(group, [label])
                        token = len(self.edits_rows)
                        row.setData(0, Qt.ItemDataRole.UserRole, token)
                        self.edits_rows[token] = (row, {"type": kind, "page": page, "item": entry})
                        if kind == "text":
                            row.setToolTip(0, entry["text"])
                group.setExpanded(True)
            changed_fields = [
                (name, value) for name, value in self.form_values.items()
                if name not in self.original_form_values or value != self.original_form_values[name]
            ]
            if changed_fields:
                group = QTreeWidgetItem(self.edits_tree, ["Form Fields"])
                group.setFlags(group.flags() & ~Qt.ItemFlag.ItemIsSelectable)
                for name, value in changed_fields:
                    summary = "Checked" if value is True else "Unchecked" if value is False else " ".join(str(value).split())
                    label = f"{name} — " + (summary[:60] + "…" if len(summary) > 60 else summary)
                    row = QTreeWidgetItem(group, [label])
                    row.setToolTip(0, f"{name} — {value}")
                    token = len(self.edits_rows)
                    row.setData(0, Qt.ItemDataRole.UserRole, token)
                    self.edits_rows[token] = (row, {"type": "form", "name": name})
                group.setExpanded(True)
        finally:
            self.edits_tree.blockSignals(blocked)
        self.sync_edits_selection()
        self.edits_tree.verticalScrollBar().setValue(scroll)
        self.update_dirty()

    def edit_state(self):
        return snapshot_state(self.form_values, *(getattr(self, name) for name in STATE_COLLECTIONS))

    def restore_editable_state(self, state):
        previous = {name: getattr(self, name) for name in ("form_values", *STATE_COLLECTIONS)}
        for name, value in state_values(state).items():
            setattr(self, name, value)
        try:
            self.refresh_preview()
        except Exception:
            for name, value in previous.items():
                setattr(self, name, value)
            raise
        self.page_view.set_selected_objects([])

    def reset_history(self):
        self.history = [self.edit_state()]
        self.history_index = 0

    def step_history(self, direction):
        target = self.history_index + direction
        if self.output_document is not None or self.document is None or not 0 <= target < len(self.history):
            return
        self.restoring_history = True
        try:
            self.restore_editable_state(self.history[target])
            self.history_index = target
        except Exception as error:
            QMessageBox.critical(self, "Cannot restore edit", str(error))
        finally:
            self.restoring_history = False
        self.update_dirty()

    def update_history_actions(self):
        editing = self.document is not None and self.output_document is None
        self.undo_action.setEnabled(editing and self.history_index > 0)
        self.redo_action.setEnabled(editing and self.history_index + 1 < len(self.history))

    def update_dirty(self):
        state = self.edit_state()
        if not self.restoring_history and state != self.history[self.history_index]:
            self.history = self.history[:self.history_index + 1] + [state]
            self.history = self.history[-75:]
            self.history_index = len(self.history) - 1
        self.dirty = state != self.saved_state
        self.update_history_actions()
        title = f"VELUM — {self.source_path.name}" if self.source_path else "VELUM"
        if self.session_path is not None:
            title += f" — {self.session_path.name}"
        self.setWindowTitle(title + (" *" if self.dirty else ""))
        for index, context in enumerate(self.documents):
            path = context.session_path or context.source_path
            self.tabs.setTabText(index, path.name + (" *" if context.dirty else ""))
            self.tabs.setTabToolTip(index, str(context.source_path))
        self.update_status()
        if hasattr(self, "precision"):
            self.precision.refresh()

    def update_status(self, selected=None):
        total = self.document.page_count if self.document is not None else 0
        page = self.page_number.value() if total else 0
        count = len(self.page_view.selected_objects)
        prefix = "Output preview | " if self.output_document is not None else ""
        cursor = self.precision.cursor_text() if hasattr(self, "precision") else ""
        self.statusBar().showMessage(f"{prefix}Page {page} / {total} | {self.zoom:.0%} | {count} selected{cursor}")

    def escape_editor(self):
        if self.output_document is not None:
            self.exit_output_preview()
            return
        self.page_view.set_selected_objects([])
        if self.active_tool != "edit":
            self.set_tool(None)

    def confirm_unsaved(self):
        if not self.dirty:
            return True
        answer = QMessageBox.warning(
            self, "Unsaved changes", f"Save changes to {self.source_path.name} before closing?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Save:
            return bool(self.save_pdf())
        return answer == QMessageBox.StandardButton.Discard

    def sync_edits_selection(self, selected=None):
        if self.syncing_edits:
            return
        identities = {
            (entry["type"], entry["page"], id(entry["item"]))
            for entry in self.page_view.selected_objects
        }
        blocked = self.edits_tree.blockSignals(True)
        try:
            matches = [
                row for row, ref in self.edits_rows.values()
                if ref["type"] != "form" and (ref["type"], ref["page"], id(ref["item"])) in identities
            ]
            if len(matches) == 1:
                self.edits_tree.setCurrentItem(matches[0])
            for row, ref in self.edits_rows.values():
                row.setSelected(
                    ref["type"] != "form" and (ref["type"], ref["page"], id(ref["item"])) in identities
                )
        finally:
            self.edits_tree.blockSignals(blocked)

    def sidebar_reference(self, item):
        if item is None:
            return None
        pair = self.edits_rows.get(item.data(0, Qt.ItemDataRole.UserRole))
        return pair[1] if pair is not None else None

    def edits_selection_changed(self):
        if self.syncing_edits:
            return
        refs = [self.sidebar_reference(row) for row in self.edits_tree.selectedItems()]
        objects = [ref for ref in refs if ref is not None and ref["type"] != "form"]
        self.syncing_edits = True
        try:
            if len({ref["page"] for ref in objects}) > 1:
                # Cross-page ranges have no hidden canvas selection.
                self.edits_tree.clearSelection()
                self.page_view.set_selected_objects([])
                return
            if not objects:
                self.page_view.set_selected_objects([])
                return
            page = objects[0]["page"] + 1
            if self.page_number.value() != page:
                self.page_number.setValue(page)
            self.set_tool("edit")
            self.page_view.set_selected_objects(objects)
            rects = [ref["item"] if ref["type"] == "redact" else ref["item"]["rect"] for ref in objects]
            group = pymupdf.Rect(
                min(rect.x0 for rect in rects), min(rect.y0 for rect in rects),
                max(rect.x1 for rect in rects), max(rect.y1 for rect in rects),
            )
            display = self.page_view._pdf_rect_to_display(group)
            self.scroll_area.ensureVisible(
                round(display.center().x()), round(display.center().y()),
                min(round(display.width() / 2) + 20, self.scroll_area.viewport().width() // 2),
                min(round(display.height() / 2) + 20, self.scroll_area.viewport().height() // 2),
            )
        finally:
            self.syncing_edits = False
        self.sync_edits_selection()

    def edit_sidebar_item(self, item, column):
        ref = self.sidebar_reference(item)
        if ref is None:
            return
        if ref["type"] == "form":
            self.fill_form()
            return
        if self.page_number.value() != ref["page"] + 1:
            self.page_number.setValue(ref["page"] + 1)
        self.set_tool("edit")
        self.page_view.set_selected_objects([ref])
        self.edit_selected_item(ref)

    def open_pdf(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Open PDF", "", "PDF documents (*.pdf)"
        )
        if not path:
            return
        self.load_pdf_path(path, confirm=False)

    def open_pdf_with_password_prompt(self, path):
        """Return (document, password), or None if password entry is cancelled."""
        try:
            return open_authenticated_pdf(path), None
        except PdfPasswordRequired:
            pass
        while True:
            password, accepted = QInputDialog.getText(
                self, "PDF password", f"Enter the password for {Path(path).name}:",
                QLineEdit.EchoMode.Password,
            )
            if not accepted:
                return None
            try:
                return open_authenticated_pdf(path, password), password
            except PdfPasswordRejected:
                QMessageBox.warning(self, "Incorrect PDF password", "The password was not accepted. Try again.")

    def load_pdf_path(self, path, confirm=True):
        try:
            opened = self.open_pdf_with_password_prompt(path)
            if opened is None:
                return
            document, password = opened
            try:
                fingerprint = source_fingerprint(path)
                document[0].get_pixmap(matrix=pymupdf.Matrix(self.zoom, self.zoom))
            except Exception:
                document.close()
                raise
        except Exception as error:
            QMessageBox.critical(self, "Cannot open PDF", str(error))
            return

        self.install_document(document, Path(path).resolve(), fingerprint,
                              snapshot_state({}, {}, {}, {}, {}), password=password)
        if not can_modify(document) and document.permissions & pymupdf.PDF_PERM_PRINT:
            QMessageBox.information(self, "Restricted PDF", RESTRICTED_PDF_MESSAGE)

    def install_document(self, document, path, fingerprint, state, preview=None, page_number=1,
                         session_path=None, password=None):
        """Add a fully validated document as a new, independent clean tab."""
        context = DocumentContext(
            document=document, source_path=path, source_hash=fingerprint,
            source_password=password, session_path=session_path, preview_document=preview,
            current_page=page_number, **state_values(state),
        )
        self.documents.append(context)
        self.tabs.blockSignals(True)
        index = self.tabs.addTab((session_path or path).name)
        self.tabs.blockSignals(False)
        self.activate_document(index)

    def save_session(self):
        if not self.require_document():
            return False
        suggested = self.session_path or self.source_path.with_suffix(".velum")
        dialog = QFileDialog(self, "Save VELUM Session")
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setNameFilter("VELUM sessions (*.velum)")
        dialog.setDefaultSuffix("velum")
        dialog.selectFile(str(suggested))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        target = Path(dialog.selectedFiles()[0]).resolve()
        temporary = None
        try:
            if self.is_source_path(target) or target.suffix.lower() != ".velum":
                raise ValueError("Choose a .velum file that is different from the source PDF.")
            fingerprint = source_fingerprint(self.source_path)
            if fingerprint != self.source_hash:
                raise ValueError("The source PDF has changed on disk. The session was not saved.")
            payload = {
                "format": "VELUM", "version": 2,
                "source": {"path": str(self.source_path), "filename": self.source_path.name,
                           "sha256": fingerprint},
                "page": self.page_number.value(), "state": session_state_data(self.edit_state()),
            }
            # Replace only after a complete write; a failed save leaves the previous session intact.
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent,
                                             prefix=".velum-", suffix=".tmp", delete=False) as stream:
                temporary = Path(stream.name)
                json.dump(payload, stream, ensure_ascii=False, allow_nan=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
            temporary = None
        except Exception as error:
            QMessageBox.critical(self, "Cannot save session", str(error))
            return False
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        self.session_path = target
        self.saved_state = self.edit_state()
        self.update_dirty()
        QMessageBox.information(self, "Session saved", f"Saved editable VELUM session to:\n{target}")
        return True

    def open_session(self):
        filename, _ = QFileDialog.getOpenFileName(self, "Open VELUM Session", "", "VELUM sessions (*.velum)")
        if not filename:
            return
        self.load_session_path(filename, confirm=False)

    def load_session_path(self, filename, confirm=True):
        document = preview = None
        try:
            session_path = Path(filename).resolve()
            payload = json.loads(session_path.read_text(encoding="utf-8"))
            if (
                not isinstance(payload, dict) or payload.get("format") != "VELUM"
                or type(payload.get("version")) is not int or payload["version"] not in (1, 2)
            ):
                raise ValueError("This is not a supported VELUM session version.")
            source = payload.get("source")
            if not isinstance(source, dict) or not isinstance(source.get("path"), str) or not source["path"]:
                raise ValueError("The session has no valid source PDF path.")
            expected = source.get("sha256")
            if not isinstance(expected, str) or len(expected) != 64 or any(c not in "0123456789abcdef" for c in expected):
                raise ValueError("The session has no valid source fingerprint.")
            path = Path(source["path"])
            if not path.is_absolute():
                raise ValueError("The session source path must be absolute.")
            if not path.exists():
                located, _ = QFileDialog.getOpenFileName(
                    self, f"Locate source PDF: {source.get('filename', path.name)}", "", "PDF documents (*.pdf)"
                )
                if not located:
                    return
                path = Path(located)
            path = path.resolve()
            if source_fingerprint(path) != expected:
                raise ValueError("The source PDF SHA-256 does not match this session. Current work was kept.")
            opened = self.open_pdf_with_password_prompt(path)
            if opened is None:
                return
            document, password = opened
            state = load_session_state(payload.get("state"), document, payload["version"])
            values = state_values(state)
            if can_modify(document):
                preview = create_processed_document(
                    path, {}, values["form_values"], values["added_text"], values["choice_marks"],
                    values["signatures"], password=password, markups=values["markups"],
                )
            page = payload.get("page", 1)
            if type(page) is not int or not 1 <= page <= document.page_count:
                raise ValueError("Invalid current page in session.")
            if preview is not None:
                preview[page - 1].get_pixmap(matrix=pymupdf.Matrix(self.zoom, self.zoom))
            else:
                render_flattened_page(document, page - 1, values, 72*self.zoom, redact=False)
            if source_fingerprint(path) != expected:
                raise ValueError("The source PDF changed while loading the session.")
            self.install_document(document, path, expected, state, preview, page, session_path,
                                  password=password)
            document = preview = None  # Ownership transferred to the window.
        except Exception as error:
            QMessageBox.critical(self, "Cannot open session", str(error))
        finally:
            if preview is not None:
                preview.close()
            if document is not None:
                document.close()

    def rebuild_thumbnails(self):
        self.thumbnail_timer.stop()
        self.pages_list.blockSignals(True)
        self.pages_list.clear()
        if self.document is not None:
            for index in range(self.document.page_count):
                item = QListWidgetItem(f"Page {index + 1}", self.pages_list)
                item.setSizeHint(QSize(170, 175))
            self.pages_list.setCurrentRow(self.page_number.value() - 1)
        self.pages_list.blockSignals(False)
        self.thumbnail_page = 0
        if self.document is not None:
            self.thumbnail_timer.start()

    def render_next_thumbnail(self):
        if self.document is None or self.thumbnail_page >= self.document.page_count:
            self.thumbnail_timer.stop()
            return
        index = self.thumbnail_page
        self.thumbnail_page += 1
        try:
            page = self.document[index]
            scale = min(120 / page.rect.width, 160 / page.rect.height)
            pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csRGB)
            image = QImage(
                pixmap.samples, pixmap.width, pixmap.height, pixmap.stride,
                QImage.Format.Format_RGB888,
            ).copy()
            self.pages_list.item(index).setIcon(QIcon(QPixmap.fromImage(image)))
        except Exception as error:
            self.pages_list.item(index).setToolTip(f"Thumbnail unavailable: {error}")

    def fit_view(self, width_only):
        if self.document is None:
            return
        page = self.document[self.page_number.value() - 1]
        viewport = self.scroll_area.viewport().size()
        scale = max(1, viewport.width() - 6) / page.rect.width
        if not width_only:
            scale = min(scale, max(1, viewport.height() - 6) / page.rect.height)
        self.zoom = max(0.01, min(10.0, scale))
        self.show_page(self.page_number.value())

    def show_page(self, page_number):
        if self.document is None:
            return
        self.context.current_page = page_number
        display_document = self.output_document if self.output_document is not None else (
            self.preview_document if self.preview_document is not None else self.document
        )
        if not can_modify(self.document):
            page = self.document[page_number - 1]
            image = render_flattened_page(self.document, page_number - 1,
                self.raster_state(), 72*self.zoom, redact=self.output_document is not None)
            origin = (0, 0)
        else:
            page = display_document[page_number - 1]
            pixmap = page.get_pixmap(matrix=pymupdf.Matrix(self.zoom, self.zoom), alpha=False)
            image = QImage(bytes(pixmap.samples), pixmap.width, pixmap.height, pixmap.stride,
                           QImage.Format.Format_RGB888).copy()
            origin = (pixmap.x, pixmap.y)
        self.page_view.set_page(
            page,
            QPixmap.fromImage(image),
            self.zoom,
            self.selections.get(page_number - 1, []),
            origin,
            self.added_text.get(page_number - 1, []),
            self.choice_marks.get(page_number - 1, []),
            self.signatures.get(page_number - 1, []),
            self.markups.get(page_number - 1, []),
        )
        self.precision.page_changed()
        self.update_navigation()

        self.pages_list.blockSignals(True)
        self.pages_list.setCurrentRow(page_number - 1)
        self.pages_list.blockSignals(False)

    def add_selection(self, rect):
        page_index = self.page_number.value() - 1
        selections = self.selections.setdefault(page_index, [])
        selections.append(rect)
        self.page_view.selections = selections
        self.page_view.update()
        self.refresh_edits()

    def set_tool(self, tool):
        self.active_tool = tool
        for name, button in self.tool_buttons.items():
            button.blockSignals(True)
            button.setChecked(name == tool)
            button.blockSignals(False)
        self.page_view.set_tool(tool)

    def toggle_tool(self, tool, checked):
        if not checked:
            if self.active_tool == tool:
                self.set_tool(None)
            return
        if not self.require_document():
            self.set_tool(None)
            return
        if tool == "signature":
            path, _ = QFileDialog.getOpenFileName(
                self, "Choose Signature Image", "", "Signature images (*.png *.jpg *.jpeg)"
            )
            if not path:
                self.set_tool(self.active_tool)
                return
            try:
                data = Path(path).read_bytes()
                if not data.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8")) or QImage.fromData(data).isNull():
                    raise ValueError("Choose a valid PNG or JPEG signature image.")
                self.signature_image = data
            except Exception as error:
                self.set_tool(self.active_tool)
                QMessageBox.critical(self, "Cannot load signature", str(error))
                return
        self.set_tool(tool)

    def place_region(self, tool, rect):
        if tool == "redact":
            self.add_selection(rect)
            return
        page_index = self.page_number.value() - 1
        if tool == "quick":
            page = self.document[page_index]
            visible = rect * page.rotation_matrix
            x = min(max(visible.x, 0), page.rect.width - 1)
            y = min(max(visible.y, 0), page.rect.height - 1)
            rect = pymupdf.Rect(x, y, page.rect.x1, page.rect.y1) * page.derotation_matrix
        if tool in ("highlight", "strikeout"):
            entries = self.markups.setdefault(page_index, [])
            entry = {"rect": pymupdf.Rect(rect), "style": tool}
        elif tool in ("text", "quick"):
            dialog = AddTextDialog(
                self.last_font_family, self.last_font_size, rect,
                self.document[page_index].rotation,
                self.document[page_index].rect * self.document[page_index].derotation_matrix, self,
                quick_matrix=self.document[page_index].rotation_matrix if tool == "quick" else None,
            )
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            text = dialog.text_editor.toPlainText()
            family = dialog.font_family.currentFont().family()
            font_size = dialog.font_size.value()
            self.last_font_family = family
            self.last_font_size = font_size
            entries = self.added_text.setdefault(page_index, [])
            entry = {
                "rect": dialog.pdf_rect, "text": text, "font_family": family,
                "font_size": font_size, "html": dialog.rich_html, "image": dialog.rendered_image,
            }
        elif tool == "mark":
            dialog = MarkChoiceDialog(
                self.last_mark_style, self.last_mark_size, rect,
                self.document[page_index].rotation, self,
            )
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            self.last_mark_style = dialog.mark_style.currentData()
            self.last_mark_size = dialog.mark_size.value()
            entries = self.choice_marks.setdefault(page_index, [])
            entry = {
                "rect": rect, "style": self.last_mark_style, "size": self.last_mark_size,
                "image": dialog.rendered_image,
            }
        elif tool == "signature" and self.signature_image is not None:
            entries = self.signatures.setdefault(page_index, [])
            entry = {"rect": rect, "image": self.signature_image}
        else:
            return
        entries.append(entry)
        try:
            self.refresh_preview()
        except Exception as error:
            entries.pop()
            QMessageBox.critical(self, "Cannot place content", str(error))

    def clipboard_operation(self, operation):
        if self.document is None or self.output_document is not None:
            return
        if operation in ("copy", "duplicate"):
            selected = self.page_view.selected_objects
            if not selected:
                return
            payload = [
                {"type": ref["type"], "item": clone_session_item(ref["item"]),
                 "rotation": self.document[ref["page"]].rotation}
                for ref in selected
            ]
            if operation == "copy":
                self.object_clipboard = payload
                return
        else:
            payload = self.object_clipboard
        if not payload:
            return
        page_index = self.page_number.value() - 1
        page = self.document[page_index]
        bounds = page.rect * page.derotation_matrix
        copies = [{**ref, "page": page_index, "item": clone_session_item(ref["item"])} for ref in payload]
        rects = [ref["item"] if ref["type"] == "redact" else ref["item"]["rect"] for ref in copies]
        width = max(rect.x1 for rect in rects) - min(rect.x0 for rect in rects)
        height = max(rect.y1 for rect in rects) - min(rect.y0 for rect in rects)
        if width > bounds.width or height > bounds.height:
            QMessageBox.information(self, "Cannot paste", "The selected group is too large for this page.")
            return
        dx, dy = clamp_selection_delta(rects, bounds, 12, 12)
        try:
            for ref, rect in zip(copies, rects):
                rect.x0, rect.y0, rect.x1, rect.y1 = rect.x0 + dx, rect.y0 + dy, rect.x1 + dx, rect.y1 + dy
                entry = ref["item"]
                if ref["rotation"] != page.rotation:
                    if ref["type"] == "text":
                        entry["image"] = render_text(
                            entry["text"], entry["font_family"], entry["font_size"], rect, page.rotation,
                            entry.get("html"),
                        )
                    elif ref["type"] == "mark":
                        entry["image"] = render_choice_mark(entry["style"], entry["size"], rect, page.rotation)
            collections = {"text": self.added_text, "signature": self.signatures,
                           "mark": self.choice_marks, "redact": self.selections, "markup": self.markups}
            for ref in copies:
                collections[ref["type"]].setdefault(page_index, []).append(ref["item"])
            try:
                self.refresh_preview()
            except Exception:
                for ref in copies:
                    entries = collections[ref["type"]][page_index]
                    entries[:] = [item for item in entries if item is not ref["item"]]
                raise
        except Exception as error:
            QMessageBox.warning(self, "Cannot paste", str(error))
            return
        self.set_tool("edit")
        self.page_view.set_selected_objects([
            {"type": ref["type"], "page": page_index, "item": ref["item"]} for ref in copies
        ])

    def resize_object(self, selected, rect):
        if self.active_tool != "edit" or len(self.page_view.selected_objects) != 1:
            return
        entry = selected["item"]
        kind = selected["type"]
        collection = self.added_text if kind == "text" else self.markups if kind == "markup" else self.selections
        if not any(item is entry for item in collection.get(selected["page"], [])):
            return
        image = None
        if kind == "text":
            try:
                image = render_text(
                    entry["text"], entry["font_family"], entry["font_size"], rect,
                    self.document[selected["page"]].rotation,
                    entry.get("html"),
                )
            except TextFitError:
                QMessageBox.information(
                    self, "Text does not fit", "The resize was not applied. Use a larger rectangle, "
                    "or double-click the text to change its text or font size."
                )
                return
            except Exception as error:
                QMessageBox.critical(self, "Cannot resize text", str(error))
                return
        stored = entry if kind == "redact" else entry["rect"]
        previous = pymupdf.Rect(stored)
        old_image = entry["image"] if kind == "text" else None
        stored.x0, stored.y0, stored.x1, stored.y1 = rect
        try:
            if kind != "redact":
                if kind == "text":
                    entry["image"] = image
                self.refresh_preview()
            else:
                self.page_view.update()
                self.refresh_edits()
        except Exception as error:
            stored.x0, stored.y0, stored.x1, stored.y1 = previous
            if kind == "text":
                entry["image"] = old_image
            self.page_view.update()
            QMessageBox.critical(self, "Cannot resize object", str(error))

    def resize_signature(self, entry, rect):
        selected = self.page_view.selected_objects
        if (
            self.active_tool != "edit" or len(selected) != 1
            or selected[0]["type"] != "signature" or selected[0]["item"] is not entry
            or not any(candidate is entry for candidate in self.signatures.get(selected[0]["page"], []))
        ):
            return
        stored = entry["rect"]
        previous = pymupdf.Rect(stored)
        stored.x0, stored.y0, stored.x1, stored.y1 = rect
        try:
            self.refresh_preview()
        except Exception as error:
            stored.x0, stored.y0, stored.x1, stored.y1 = previous
            self.page_view.update()
            QMessageBox.critical(self, "Cannot resize signature", str(error))

    def change_object_geometry(self, selected, rect):
        """Single-object precision edits use the same validated state and preview path."""
        self.set_tool("edit")
        kind, entry = selected["type"], selected["item"]
        if kind in ("text", "redact", "markup"):
            self.resize_object(selected, rect)
        elif kind == "signature":
            self.resize_signature(entry, rect)
        else:
            previous = pymupdf.Rect(entry["rect"])
            image = entry["image"]
            try:
                entry["image"] = render_choice_mark(entry["style"], entry["size"], rect,
                                                      self.document[selected["page"]].rotation)
                entry["rect"] = rect
                self.refresh_preview()
            except Exception as error:
                entry["rect"], entry["image"] = previous, image
                QMessageBox.warning(self, "Cannot resize mark", str(error))

    def nudge_selected(self, dx, dy):
        selected = self.page_view.selected_objects[:]
        if self.active_tool != "edit" or not selected or self.document is None:
            return
        page_index = self.page_number.value() - 1
        collections = {
            "text": self.added_text, "mark": self.choice_marks,
            "signature": self.signatures, "redact": self.selections,
            "markup": self.markups,
        }
        if any(
            entry["page"] != page_index
            or not any(
                candidate is entry["item"]
                for candidate in collections[entry["type"]].get(page_index, [])
            )
            for entry in selected
        ):
            self.page_view.set_selected_objects([])
            return
        rects = [
            entry["item"] if entry["type"] == "redact" else entry["item"]["rect"]
            for entry in selected
        ]
        page = self.document[page_index]
        bounds = page.rect * page.derotation_matrix
        # Clamp one common delta in unrotated PDF points, independent of zoom.
        dx, dy = clamp_selection_delta(rects, bounds, dx, dy)
        if dx == 0 and dy == 0:
            return
        previous = [(rect, pymupdf.Rect(rect)) for rect in rects]
        for rect, original in previous:
            # Keep rectangle identities stable, especially for redaction selections.
            rect.x0, rect.y0, rect.x1, rect.y1 = (
                original.x0 + dx, original.y0 + dy, original.x1 + dx, original.y1 + dy
            )
        try:
            if any(entry["type"] != "redact" for entry in selected):
                self.refresh_preview()
            else:
                self.page_view.update()
                self.refresh_edits()
        except Exception as error:
            for rect, original in previous:
                rect.x0, rect.y0, rect.x1, rect.y1 = original
            self.page_view.update()
            QMessageBox.critical(self, "Cannot move selection", str(error))

    def edit_selected_item(self, selected):
        if selected["type"] == "text":
            self.edit_added_text(selected["item"])
        elif selected["type"] == "mark":
            self.edit_choice_mark(selected["item"])

    def edit_choice_mark(self, entry):
        dialog = MarkChoiceDialog(
            entry["style"], entry["size"], entry["rect"],
            self.document[self.page_number.value() - 1].rotation, self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        previous = entry.copy()
        entry.update(
            style=dialog.mark_style.currentData(), size=dialog.mark_size.value(), image=dialog.rendered_image
        )
        try:
            self.refresh_preview()
        except Exception as error:
            entry.update(previous)
            QMessageBox.critical(self, "Cannot edit mark", str(error))
            return
        self.last_mark_style = entry["style"]
        self.last_mark_size = entry["size"]

    def edit_added_text(self, entry):
        dialog = AddTextDialog(
            entry["font_family"], entry["font_size"], entry["rect"],
            self.document[self.page_number.value() - 1].rotation,
            self.document[self.page_number.value() - 1].rect
            * self.document[self.page_number.value() - 1].derotation_matrix,
            self, text=entry["text"], rich_html=entry.get("html"),
        )
        dialog.setWindowTitle("Edit Added Text")
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        text = dialog.text_editor.toPlainText()
        family = dialog.font_family.currentFont().family()
        font_size = dialog.font_size.value()
        previous = entry.copy()
        entry.update(
            rect=dialog.pdf_rect, text=text, font_family=family,
            font_size=font_size, image=dialog.rendered_image,
            html=dialog.rich_html,
        )
        try:
            self.refresh_preview()
        except Exception as error:
            entry.update(previous)
            QMessageBox.critical(self, "Cannot edit text", str(error))
            return
        self.last_font_family = family
        self.last_font_size = font_size

    def delete_selected(self):
        selected = self.page_view.selected_objects[:]
        if not selected:
            return
        page_index = self.page_number.value() - 1
        collections = {
            "text": self.added_text, "mark": self.choice_marks,
            "signature": self.signatures, "redact": self.selections,
            "markup": self.markups,
        }
        if any(
            entry["page"] != page_index
            or not any(
                candidate is entry["item"]
                for candidate in collections[entry["type"]].get(page_index, [])
            )
            for entry in selected
        ):
            self.page_view.set_selected_objects([])
            return
        previous = []
        for kind, collection in collections.items():
            identities = {id(entry["item"]) for entry in selected if entry["type"] == kind}
            if not identities:
                continue
            entries = collection[page_index]
            previous.append((entries, entries[:]))
            # Preserve list references and remove by identity, avoiding index shifts.
            entries[:] = [entry for entry in entries if id(entry) not in identities]
        try:
            self.page_view.selections = self.selections.get(page_index, [])
            if any(entry["type"] != "redact" for entry in selected):
                self.refresh_preview()
        except Exception as error:
            for entries, original in previous:
                entries[:] = original
            self.page_view.set_selected_objects(selected)
            QMessageBox.critical(self, "Cannot delete selected objects", str(error))
            return
        self.page_view.set_selected_objects([])
        self.refresh_edits()

    def processed_document(self, redact=True):
        document = create_processed_document(
            self.source_path, self.selections if redact else {},
            self.form_values, self.added_text, self.choice_marks, self.signatures,
            password=self.source_password,
            markups=self.markups,
        )
        if document.page_count != self.document.page_count:
            document.close()
            raise ValueError("The source PDF has changed. Reopen it and select again.")
        return document

    def raster_state(self):
        return {"form_values": self.form_values,
                **{name: getattr(self, name) for name in STATE_COLLECTIONS}}

    def refresh_preview(self):
        # Cache a separate preview copy; never edit the viewer/source document.
        if not can_modify(self.document):
            self.show_page(self.page_number.value())
            self.refresh_edits()
            return
        preview = self.processed_document(redact=False)
        previous = self.preview_document
        horizontal = self.scroll_area.horizontalScrollBar().value()
        vertical = self.scroll_area.verticalScrollBar().value()
        self.preview_document = preview
        try:
            self.show_page(self.page_number.value())
        except Exception:
            self.preview_document = previous
            preview.close()
            raise
        if previous is not None:
            previous.close()
        self.scroll_area.horizontalScrollBar().setValue(horizontal)
        self.scroll_area.verticalScrollBar().setValue(vertical)
        self.refresh_edits()

    def toggle_output_preview(self, checked):
        if not checked:
            self.exit_output_preview()
            return
        if not self.require_document():
            self.preview_button.setChecked(False)
            return
        try:
            output = self.processed_document() if can_modify(self.document) else RasterOutputPreview()
        except Exception as error:
            self.preview_button.setChecked(False)
            QMessageBox.critical(self, "Cannot preview output", str(error))
            return
        docks = [self.edits_dock]
        if hasattr(self, "pages_dock"):
            docks.append(self.pages_dock)
        self.preview_state = {
            "page": self.page_number.value(), "zoom": self.zoom,
            "tool": self.active_tool, "selected": self.page_view.selected_objects[:],
            "scroll": (self.scroll_area.horizontalScrollBar().value(),
                       self.scroll_area.verticalScrollBar().value()),
            "docks": [(dock, not dock.isHidden()) for dock in docks],
            "widgets": [(widget, widget.isEnabled()) for widget in self.editing_widgets],
        }
        self.output_document = output
        self.update_history_actions()
        self.page_view.output_preview = True
        self.set_tool(None)
        for widget, _ in self.preview_state["widgets"]:
            widget.setEnabled(False)
        for dock, _ in self.preview_state["docks"]:
            dock.hide()
            dock.toggleViewAction().setEnabled(False)
        self.preview_button.setText("Exit Preview")
        try:
            self.show_page(self.page_number.value())
        except Exception as error:
            self.exit_output_preview()
            QMessageBox.critical(self, "Cannot preview output", str(error))

    def exit_output_preview(self):
        if self.preview_state is None:
            return
        state = self.preview_state
        self.preview_state = None
        output = self.output_document
        self.output_document = None
        self.update_history_actions()
        self.page_view.output_preview = False
        self.zoom = state["zoom"]
        self.page_number.blockSignals(True)
        self.page_number.setValue(state["page"])
        self.page_number.blockSignals(False)
        for dock, visible in state["docks"]:
            dock.toggleViewAction().setEnabled(True)
            dock.setVisible(visible)
        for widget, enabled in state["widgets"]:
            widget.setEnabled(enabled)
        self.show_page(state["page"])
        self.set_tool(state["tool"])
        self.page_view.set_selected_objects(state["selected"])
        self.scroll_area.horizontalScrollBar().setValue(state["scroll"][0])
        self.scroll_area.verticalScrollBar().setValue(state["scroll"][1])
        self.preview_button.blockSignals(True)
        self.preview_button.setChecked(False)
        self.preview_button.setText("Preview Output")
        self.preview_button.blockSignals(False)
        output.close()

    def fill_form(self):
        if not self.require_document():
            return
        try:
            fields = read_form_fields(self.document)
            self.original_form_values = {
                field["name"]: (
                    field["value"] not in (None, "", "Off", False, 0)
                    if field["type"] == pymupdf.PDF_WIDGET_TYPE_CHECKBOX else str(field["value"] or "")
                )
                for field in fields
            }
            if not fields:
                QMessageBox.information(
                    self, "Fill Form", "This PDF has no fillable form fields. Use Add Text instead."
                )
                return
            dialog = FormDialog(fields, self.form_values, self)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            previous = self.form_values
            self.form_values = {
                name: value for name, value in (self.form_values | dialog.values()).items()
                if name not in self.original_form_values or value != self.original_form_values[name]
            }
            try:
                self.refresh_preview()
            except Exception:
                self.form_values = previous
                raise
        except Exception as error:
            QMessageBox.critical(self, "Cannot fill form", str(error))

    def clear_added_text(self):
        if not self.require_document():
            return
        previous = self.added_text
        self.added_text = {}
        try:
            self.refresh_preview()
        except Exception as error:
            self.added_text = previous
            QMessageBox.critical(self, "Cannot clear added text", str(error))

    def clear_signatures(self):
        if not self.require_document():
            return
        previous = self.signatures
        self.signatures = {}
        try:
            self.refresh_preview()
        except Exception as error:
            self.signatures = previous
            QMessageBox.critical(self, "Cannot clear signatures", str(error))
            return
        self.signature_image = None
        if self.active_tool == "signature":
            self.set_tool(None)

    def clear_redactions(self):
        self.selections.clear()
        self.page_view.double_click_selection = []
        if any(entry["type"] == "redact" for entry in self.page_view.selected_objects):
            self.page_view.set_selected_objects([])
        self.page_view.selections = []
        self.page_view.drag_start = None
        self.page_view.drag_end = None
        self.page_view.update()
        self.refresh_edits()

    def require_document(self):
        if self.document is None or self.source_path is None:
            QMessageBox.information(self, "VELUM", "Open a PDF first.")
            return False
        return True

    def is_source_path(self, path):
        target = Path(path)
        return any(
            target.resolve() == context.source_path or (
                target.exists() and target.samefile(context.source_path)
            )
            for context in self.documents if context.source_path is not None
        )

    def save_pdf(self):
        if not self.require_document():
            return False
        if not can_modify(self.document):
            QMessageBox.warning(self, "Cannot save modified PDF", RESTRICTED_PDF_MESSAGE)
            return False
        suggested = self.source_path.with_name(f"{self.source_path.stem}_edited.pdf")
        dialog = QFileDialog(self, "Save PDF")
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setNameFilter("PDF documents (*.pdf)")
        dialog.setDefaultSuffix("pdf")
        dialog.selectFile(str(suggested))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        target = dialog.selectedFiles()[0]
        try:
            if self.is_source_path(target):
                raise ValueError("Choose a different filename. The source PDF cannot be overwritten.")
            with self.processed_document() as processed:
                processed.save(
                    target, incremental=False, garbage=4, deflate=True,
                    encryption=(pymupdf.PDF_ENCRYPT_KEEP if self.source_password is not None
                                else pymupdf.PDF_ENCRYPT_NONE),
                )
        except Exception as error:
            QMessageBox.critical(self, "Cannot save PDF", str(error))
            return False
        self.saved_state = self.edit_state()
        self.update_dirty()
        QMessageBox.information(self, "PDF saved", f"Saved edited PDF to:\n{target}")
        return True

    def print_pdf(self):
        if not self.require_document():
            return
        try:
            print_dpi(self.document)
            flattened = not can_modify(self.document)
            if flattened and source_fingerprint(self.source_path) != self.source_hash:
                raise ValueError("The source PDF has changed on disk. Reopen it before printing.")
            with (open_authenticated_pdf(self.source_path, self.source_password) if flattened
                  else self.processed_document()) as processed:
                print_dpi(processed)
                printer = QPrinter(QPrinter.PrinterMode.HighResolution)
                printer.setDocName(f"{self.source_path.stem}_edited")
                dialog = QPrintDialog(printer, self)
                if flattened and printer.isValid():
                    # The dialog may select a different device; enforce the final
                    # source size only after it is accepted.
                    try:
                        source_page_size(printer, processed[0])
                    except RuntimeError:
                        pass
                dialog.setWindowTitle("Print Flattened Copy" if flattened else "Print")
                dialog.setMinMax(1, processed.page_count)
                dialog.setOption(QAbstractPrintDialog.PrintDialogOption.PrintPageRange, True)
                dialog.setOption(QAbstractPrintDialog.PrintDialogOption.PrintSelection, False)
                dialog.setOption(QAbstractPrintDialog.PrintDialogOption.PrintCurrentPage, False)
                if dialog.exec() != QDialog.DialogCode.Accepted:
                    return
                if printer.outputFileName() and self.is_source_path(printer.outputFileName()):
                    raise ValueError("The source PDF cannot be used as the print output file.")

                # QPainter's origin is the printable area's top-left corner.
                printer.setFullPage(False)
                first, last = 1, processed.page_count
                if printer.printRange() == QPrinter.PrintRange.PageRange:
                    first = max(1, printer.fromPage())
                    last = min(processed.page_count, printer.toPage())
                if first > last:
                    raise ValueError("The selected print page range is empty.")
                pages = list(range(first - 1, last))
                if printer.pageOrder() == QPrinter.PageOrder.LastPageFirst:
                    pages.reverse()
                if flattened:
                    source_page_size(printer, processed[pages[0]])
                    area = printer.pageRect(QPrinter.Unit.Point)
                    size = processed[pages[0]].rect
                    if area.width() < size.width-1 or area.height() < size.height-1:
                        answer = QMessageBox.question(self, "Printer margins",
                            "This printer has non-printing margins. Fit the flattened page into its printable area?",
                            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                            QMessageBox.StandardButton.No)
                        if answer != QMessageBox.StandardButton.Yes:
                            return

                painter = QPainter()
                if not painter.begin(printer):
                    raise RuntimeError("The printer could not start the print job.")
                try:
                    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                    dpi = print_dpi(processed, printer.resolution())
                    for number, page_index in enumerate(pages):
                        if flattened:
                            source_page_size(printer, processed[page_index])
                        if number and not printer.newPage():
                            raise RuntimeError("The printer could not start the next page.")
                        # Render only the fresh document after all edits and redactions.
                        if flattened:
                            image = render_flattened_page(processed, page_index, self.raster_state(),
                                                          dpi, for_print=True)
                        else:
                            pixmap = processed[page_index].get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB, alpha=False)
                            image = QImage(bytes(pixmap.samples), pixmap.width, pixmap.height, pixmap.stride,
                                           QImage.Format.Format_RGB888).copy()
                        area = printer.pageRect(QPrinter.Unit.DevicePixel)
                        if area.width() <= 0 or area.height() <= 0:
                            raise RuntimeError("The printer has no valid printable area.")
                        scale = min(area.width() / image.width(), area.height() / image.height())
                        width, height = image.width() * scale, image.height() * scale
                        target = QRectF(
                            (area.width() - width) / 2,
                            (area.height() - height) / 2,
                            width,
                            height,
                        )
                        painter.drawImage(target, image)
                        del image  # Keep only one composed page alive, including multi-page jobs.
                    if not painter.end():
                        raise RuntimeError("The print job could not be completed.")
                except Exception:
                    printer.abort()
                    raise
                finally:
                    if painter.isActive():
                        painter.end()
        except Exception as error:
            QMessageBox.critical(self, "Cannot print PDF", str(error))

    def update_navigation(self):
        has_document = self.document is not None
        page = self.page_number.value()
        total = self.document.page_count if has_document else 0
        self.previous_button.setEnabled(has_document and page > 1)
        self.next_button.setEnabled(has_document and page < total)
        self.update_status()

    def previous_page(self):
        if self.document is not None:
            self.page_number.setValue(max(1, self.page_number.value() - 1))

    def next_page(self):
        if self.document is not None:
            self.page_number.setValue(
                min(self.document.page_count, self.page_number.value() + 1)
            )

    def change_zoom(self, factor):
        if self.document is None:
            return
        self.zoom = min(10.0, max(0.01, self.zoom * factor))
        self.show_page(self.page_number.value())

    def closeEvent(self, event):
        original = self.context
        # Ask about every dirty document before releasing any tab or document.
        for index in range(len(self.documents)):
            self.activate_document(index)
            if not self.confirm_unsaved():
                self.activate_document(next(i for i, context in enumerate(self.documents) if context is original))
                event.ignore()
                return
        self.thumbnail_timer.stop()
        self.exit_output_preview()
        self.clear_canvas()
        for context in self.documents:
            context.close()
        self.documents.clear()
        self.context = DocumentContext()
        self.tabs.blockSignals(True)
        while self.tabs.count():
            self.tabs.removeTab(0)
        self.tabs.blockSignals(False)
        event.accept()

    def load_startup_paths(self, paths):
        for argument in paths:
            path = Path(argument)
            if path.suffix.lower() == ".velum":
                self.load_session_path(path)
            elif path.suffix.lower() == ".pdf":
                self.load_pdf_path(path)


def main():
    from .windows import configure_application

    app = QApplication(sys.argv)
    configure_application(app)
    window = VelumWindow()
    window.show()
    arguments = app.arguments()[1:]
    if arguments:
        QTimer.singleShot(0, lambda: window.load_startup_paths(arguments))
    sys.exit(app.exec())
